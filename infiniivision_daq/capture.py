"""Collection engine: acquire -> queue -> writer threads -> CSV files (+ optional analysis)."""
from __future__ import annotations

import datetime as dt
import json
import os
import queue
import re
import shutil
import threading
import time
from collections import deque
from dataclasses import dataclass, asdict

import numpy as np

from . import __version__
from .analysis import CoincidenceAccumulator, CoincidenceSettings, rising_edges
from .scope import (AcquisitionConfig, ChannelConfig, TriggerConfig, codes_to_volts, time_axis)

TOKENS = {
    "{date}": "start date, YYYY-MM-DD",
    "{time}": "start time, HHMMSS",
    "{run}": "run name",
    "{batch}": "batch number (a new subfolder every N files)",
    "{points}": "points per file",
    "{trigger}": "trigger type",
}


@dataclass
class OutputConfig:
    base_dir: str = ""
    folder_template: str = "{date}/{run}/batch_{batch}"
    run_name: str = "run1"
    batch_size: int = 1000           # files per {batch} subfolder
    file_prefix: str = "cap_"
    decimals: int = 4                # volts decimals in CSV
    max_files: int = 10000           # 0 = no limit
    max_seconds: float = 0.0         # 0 = no limit
    write_index: bool = True         # captures.csv with timestamp + edge counts per file


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"\\|?*]', "_", s.strip())
    return s or "run"


def csv_safe(s: str) -> str:
    """Column names must not break the CSV: no commas, quotes or line breaks."""
    return re.sub(r'[,"\r\n]', "_", str(s)).strip() or "CH"


def expand_template(out: OutputConfig, trig: TriggerConfig, acq: AcquisitionConfig,
                    start: dt.datetime, batch: int) -> str:
    rel = out.folder_template or ""
    rep = {
        "{date}": start.strftime("%Y-%m-%d"),
        "{time}": start.strftime("%H%M%S"),
        "{run}": safe_name(out.run_name),
        "{batch}": f"{batch:04d}",
        "{points}": str(acq.points),
        "{trigger}": safe_name(trig.type.replace(" ", "_").replace("/", "_")),
    }
    for k, v in rep.items():
        rel = rel.replace(k, v)
    parts = [safe_name(p) for p in re.split(r"[\\/]+", rel) if p.strip() and p not in (".", "..")]
    return os.path.join(out.base_dir, *parts)


def run_root(out: OutputConfig, trig, acq, start) -> str:
    """Folder that holds run_info.json etc: the template path with any {batch} part removed."""
    tmpl = out.folder_template
    parts = re.split(r"[\\/]+", tmpl)
    keep = []
    for p in parts:
        if "{batch}" in p:
            break
        keep.append(p)
    o2 = OutputConfig(**{**asdict(out), "folder_template": "/".join(keep)})
    return expand_template(o2, trig, acq, start, 0)


class CsvFormatter:
    """Fast CSV text from 8-bit records: per-channel lookup tables of the 256 voltage strings."""

    def __init__(self, decimals: int):
        self.decimals = decimals
        self._t_cache = {}
        self._lut_cache = {}

    def _times(self, n, pre):
        key = (n, pre["xinc"], pre["xorig"], pre["xref"])
        s = self._t_cache.get(key)
        if s is None:
            t = time_axis(n, pre)
            s = np.array([f"{x:.6e}" for x in t], dtype=object)
            self._t_cache = {key: s}
        return s

    def _lut(self, pre):
        key = (pre["yinc"], pre["yorig"], pre["yref"])
        lut = self._lut_cache.get(key)
        if lut is None:
            v = codes_to_volts(np.arange(256, dtype=np.uint8), pre)
            lut = np.array([f"{x:.{self.decimals}f}" for x in v], dtype=object)
            if len(self._lut_cache) > 16:
                self._lut_cache.clear()
            self._lut_cache[key] = lut
        return lut

    def text(self, wf: dict, order: list[int]) -> str:
        n = min(wf[c][0].size for c in order)
        pre0 = wf[order[0]][1]
        cols = [self._times(n, pre0)]
        for c in order:
            codes, pre = wf[c]
            if codes.dtype == np.uint8:
                cols.append(self._lut(pre)[codes[:n]])
            else:                         # 16-bit averaged data: format directly (records are short)
                v = codes_to_volts(codes[:n], pre)
                cols.append([f"{x:.{self.decimals + 2}f}" for x in v])
        return "\n".join(map(",".join, zip(*cols))) + "\n"


class Collector:
    """Runs a collection in background threads. The GUI polls `stats()`."""

    def __init__(self, scope, chans: list[ChannelConfig], trig: TriggerConfig,
                 acq: AcquisitionConfig, out: OutputConfig,
                 coinc: CoincidenceSettings | None = None, log=print, writers: int = 2):
        self.scope, self.chans, self.trig, self.acq, self.out = scope, chans, trig, acq, out
        self.coinc_settings = coinc
        self.log = log
        self.n_writers = max(1, writers)
        self.q: queue.Queue = queue.Queue(maxsize=64)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.acc: CoincidenceAccumulator | None = None
        self.captured = 0
        self.written = 0
        self.errors = 0
        self.consec_errors = 0
        self.last_error = ""
        self.t_start = None
        self.t_end = None
        self.recent = deque(maxlen=400)       # write timestamps for files/s
        self.state = "idle"
        self.stop_reason = ""
        self.root = ""
        self.index_path = ""
        self.bytes_written = 0
        self.actual_rate = None
        self._rate_logged = False
        self.save_channels: list[int] = []
        self._threads: list[threading.Thread] = []
        self._index_lock = threading.Lock()
        self.last_wf = None          # (pc_time, {channel: (t_s, volts)}) decimated, for the live preview

    # ------------------------------------------------------------------
    def start(self):
        if not self.out.base_dir:
            raise ValueError("Choose an output folder first.")
        errs = self.scope.configure(self.chans, self.trig, self.acq)
        try:
            self.actual_rate = self.scope.sample_rate()
        except Exception:
            self.actual_rate = None
        self.save_channels = [c.number for c in self.chans if c.enabled]
        if not self.save_channels:
            raise ValueError("Enable at least one channel to save.")
        self.start_dt = dt.datetime.now()
        self.root = run_root(self.out, self.trig, self.acq, self.start_dt)
        os.makedirs(self.root, exist_ok=True)
        info = dict(app=f"InfiniiVision-DAQ {__version__}", scope=self.scope.idn,
                    resource=getattr(self.scope, "resource", ""), started=self.start_dt.isoformat(),
                    sample_rate_reported=self.actual_rate, scope_errors_at_setup=errs,
                    trigger_readback=self._safe(self.scope.trigger_readback),
                    channels=[asdict(c) for c in self.chans], trigger=asdict(self.trig),
                    acquisition=asdict(self.acq), output=asdict(self.out),
                    coincidence=asdict(self.coinc_settings) if self.coinc_settings else None)
        with open(os.path.join(self.root, "run_info.json"), "w") as f:
            json.dump(info, f, indent=2, default=str)
        if errs:
            self.log("Scope reported during setup: " + "; ".join(errs))
        self.log(f"Trigger: {info['trigger_readback']}")
        if self.coinc_settings:
            self.acc = CoincidenceAccumulator(self.coinc_settings)
        if self.out.write_index:
            self.index_path = os.path.join(self.root, "captures.csv")
            new = not os.path.exists(self.index_path)
            with open(self.index_path, "a") as f:
                if new:
                    f.write("capture,pc_time,file," + ",".join(f"edges_{self._label(c)}" for c in self.save_channels) + "\n")
        self.state = "running"
        self.t_start = time.time()
        self._threads = [threading.Thread(target=self._acquire_loop, daemon=True)]
        self._threads += [threading.Thread(target=self._writer_loop, daemon=True) for _ in range(self.n_writers)]
        self._writers_left = self.n_writers
        for t in self._threads:
            t.start()

    def _safe(self, fn):
        try:
            return fn()
        except Exception as e:
            return f"(unavailable: {e})"

    def _label(self, ch):
        for c in self.chans:
            if c.number == ch:
                return csv_safe(c.label)
        return f"CH{ch}"

    def _checkpoint(self, force=False):
        """Keep run_info.json current during long runs, so a crash or power loss still leaves a record."""
        now = time.time()
        if not force and now - getattr(self, "_last_ckpt", 0) < 30:
            return
        self._last_ckpt = now
        try:
            with self._index_lock:
                p = os.path.join(self.root, "run_info.json")
                with open(p) as f:
                    info = json.load(f)
                info.update(last_update=dt.datetime.now().isoformat(), files_written=self.written,
                            sample_rate=round(self.actual_rate, 3) if self.actual_rate else None,
                            captures=self.captured, errors=self.errors)
                with open(p + ".tmp", "w") as f:
                    json.dump(info, f, indent=2, default=str)
                os.replace(p + ".tmp", p)
        except Exception:
            pass

    def stop(self, reason="Stopped by user"):
        if not self.stop_event.is_set():
            self.stop_reason = reason
            self.stop_event.set()

    def wait(self, timeout=None):
        for t in self._threads:
            t.join(timeout)

    # ------------------------------------------------------------------
    def _limits_reached(self) -> str:
        if self.out.max_files and self.captured >= self.out.max_files:
            return f"Reached {self.out.max_files:,} files"
        if self.out.max_seconds and time.time() - self.t_start >= self.out.max_seconds:
            return "Reached the time limit"
        return ""

    def _acquire_loop(self):
        try:
            while not self.stop_event.is_set():
                why = self._limits_reached()
                if why:
                    self.stop(why)
                    break
                try:
                    wf = self.scope.acquire()
                    self.consec_errors = 0
                except Exception as e:
                    self.errors += 1
                    self.consec_errors += 1
                    self.last_error = f"{type(e).__name__}: {e}"
                    self.scope.recover()
                    if self.consec_errors in (10, 20):
                        self.log(f"{self.consec_errors} errors in a row; re-applying scope settings")
                        try:
                            self.scope.configure(self.chans, self.trig, self.acq)
                        except Exception as e2:
                            self.last_error = f"reconfigure failed: {e2}"
                    if self.consec_errors >= 30:
                        self.stop("Stopped: 30 scope errors in a row (check cable / trigger)")
                        break
                    continue
                if not self._rate_logged:   # the record itself gives the true sample rate
                    self._rate_logged = True
                    pre = next(iter(wf.values()))[1]
                    if pre.get("xinc"):
                        self.actual_rate = 1.0 / pre["xinc"]
                        r = self.actual_rate
                        self.log("Sample rate: " + (f"{r / 1e9:.3g} GSa/s" if r >= 1e9 else
                                                    f"{r / 1e6:.3g} MSa/s" if r >= 1e6 else f"{r / 1e3:.3g} kSa/s")
                                 + f", {next(iter(wf.values()))[0].size:,} points per channel")
                idx = self.captured
                self.captured += 1
                self.q.put((idx, time.time(), wf))
        finally:
            for _ in range(self.n_writers):
                self.q.put(None)

    def _writer_loop(self):
        fmt = CsvFormatter(self.out.decimals)
        order = self.save_channels
        header_cols = "time_s," + ",".join(self._label(c) for c in order)
        trig_desc = self.trig.type
        while True:
            item = self.q.get()
            if item is None:
                break
            idx, pc_time, wf = item
            try:
                batch = idx // max(1, self.out.batch_size)
                folder = expand_template(self.out, self.trig, self.acq, self.start_dt, batch)
                os.makedirs(folder, exist_ok=True)
                name = f"{safe_name(self.out.file_prefix).replace('/', '_')}{idx:07d}.csv"
                path = os.path.join(folder, name)
                pre = wf[order[0]][1]
                head = (f"# InfiniiVision-DAQ {__version__}\n# capture: {idx}\n"
                        f"# pc_time: {dt.datetime.fromtimestamp(pc_time).isoformat()}\n"
                        f"# sample_interval_s: {pre['xinc']:.6e}\n# points: {int(pre['points'])}\n"
                        f"# trigger: {trig_desc}\n"
                        f"# channels: {', '.join(f'{self._label(c)}=CH{c}' for c in order)}\n")
                body = fmt.text({c: wf[c] for c in order}, order)
                with open(path, "w", newline="") as f:
                    f.write(head)
                    f.write(header_cols + "\n")
                    f.write(body)
                edges = {}
                need = set(order)
                if self.acc is not None:
                    need |= {self.acc.s.start_channel, self.acc.s.stop_channel}
                for c in need:
                    if c not in wf:
                        continue
                    codes, p = wf[c]
                    thr = next((x.threshold for x in self.chans if x.number == c), 1.0)
                    t = time_axis(codes.size, p)
                    edges[c] = rising_edges(codes_to_volts(codes, p), t, thr,
                                            self.acc.s.falling_edges if self.acc else False)
                if idx % 3 == 0 or self.last_wf is None:
                    prev = {}
                    for c in order:
                        codes, p = wf[c]
                        step = max(1, codes.size // 1500)
                        n = (codes.size // step) * step
                        blk = codes[:n].reshape(-1, step)
                        lo, hi = blk.min(axis=1), blk.max(axis=1)          # min/max keeps narrow pulses
                        tt = time_axis(codes.size, p)[:n:step]
                        prev[c] = (np.repeat(tt, 2), codes_to_volts(np.column_stack([lo, hi]).ravel(), p))
                    self.last_wf = (pc_time, prev)
                if self.acc is not None:
                    a, b = self.acc.s.start_channel, self.acc.s.stop_channel
                    if a in edges and b in edges:
                        rec = wf[a][1]["xinc"] * wf[a][0].size
                        with self.lock:
                            self.acc.add(edges[a], edges[b], rec, pc_time)
                if self.index_path:
                    line = f"{idx},{pc_time:.3f},{os.path.relpath(path, self.root)}," + \
                           ",".join(str(edges.get(c, np.empty(0)).size) for c in order) + "\n"
                    with self._index_lock:
                        with open(self.index_path, "a") as f:
                            f.write(line)
                with self.lock:
                    self.written += 1
                    self.bytes_written += len(head) + len(body)
                    self.recent.append(time.time())
                self._checkpoint()
            except Exception as e:
                self.errors += 1
                self.last_error = f"write failed: {e}"
                if isinstance(e, OSError) and "space" in str(e).lower():
                    self.stop("Stopped: disk full")
        with self.lock:                     # the last writer to stop finishes the run (no race between writers)
            self._writers_left -= 1
            last = self._writers_left == 0
        if last:
            self._finish()

    def _finish(self):
        if self.state == "finished":
            return
        self.state = "finished"
        self.t_end = time.time()
        if self.acc is not None and self.acc.n_captures:
            try:
                names = (self._label(self.acc.s.start_channel), self._label(self.acc.s.stop_channel))
                self.acc.save(self.root, names=names)
            except Exception as e:
                self.log(f"Could not save coincidence results: {e}")
        try:
            with open(os.path.join(self.root, "run_info.json")) as f:
                info = json.load(f)
            info.update(finished=dt.datetime.now().isoformat(), files_written=self.written,
                        captures=self.captured, errors=self.errors, stop_reason=self.stop_reason)
            with open(os.path.join(self.root, "run_info.json"), "w") as f:
                json.dump(info, f, indent=2, default=str)
        except Exception:
            pass
        try:
            self.scope.run()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def stats(self) -> dict:
        now = time.time()
        with self.lock:
            rec = list(self.recent)
            written = self.written
        win = [t for t in rec if now - t <= 10]
        fps = (len(win) - 1) / (win[-1] - win[0]) if len(win) > 2 and win[-1] > win[0] else 0.0
        elapsed = (self.t_end or now) - self.t_start if self.t_start else 0.0
        eta = None
        if fps > 0:
            cands = []
            if self.out.max_files:
                cands.append(max(self.out.max_files - written, 0) / fps)
            if self.out.max_seconds:
                cands.append(max(self.out.max_seconds - elapsed, 0))
            eta = min(cands) if cands else None
        elif self.out.max_seconds:
            eta = max(self.out.max_seconds - elapsed, 0)
        try:
            free = shutil.disk_usage(self.root or self.out.base_dir).free
        except Exception:
            free = None
        avg = written / elapsed if elapsed > 0 else 0.0
        return dict(state=self.state, captured=self.captured, written=written, fps=fps, avg_fps=avg,
                    elapsed=elapsed, eta=eta, errors=self.errors, last_error=self.last_error,
                    queue=self.q.qsize(), free_bytes=free, bytes=self.bytes_written,
                    stop_reason=self.stop_reason, root=self.root)
