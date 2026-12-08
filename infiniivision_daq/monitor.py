"""Live coincidence monitor.

The scope triggers only when two chosen channels are both high (pattern trigger),
so every capture holds a candidate coincidence. For each capture the delay
between the two pulses that overlap at the trigger is recorded. Uncorrelated
pulses fill a flat plateau about +-(pulse width); correlated pulses pile up
at one fixed delay.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from .analysis import poisson_tail, rising_edges
from .scope import AcquisitionConfig, ChannelConfig, TriggerConfig, codes_to_volts, time_axis


@dataclass
class MonitorSettings:
    ch_a: int = 3                  # reference ("start")
    ch_b: int = 1                  # delay = t(b) - t(a)
    level_a: float = 1.0
    level_b: float = 1.0
    points: int = 2000
    target_rate: float = 4e9
    bin_ns: float = 0.5
    window_ns: float = 1.5         # half-width used to look for a peak
    rolling_s: float = 60.0        # "recent" histogram length
    save_folder: str = ""          # optional: delays saved to monitor_delays.csv


class LiveMonitor:
    def __init__(self, scope, chans: list[ChannelConfig], ms: MonitorSettings, log=print):
        self.scope, self.ms, self.log = scope, ms, log
        self.chans = [ChannelConfig(**{**c.__dict__}) for c in chans]
        for c in self.chans:
            c.enabled = c.number in (ms.ch_a, ms.ch_b)
        self.trig = TriggerConfig(type="Pattern", sweep="NORMal",
                                  pattern={1: "X", 2: "X", 3: "X", 4: "X", ms.ch_a: "H", ms.ch_b: "H"},
                                  pattern_levels={ms.ch_a: ms.level_a, ms.ch_b: ms.level_b})
        self.acq = AcquisitionConfig(points=ms.points, target_rate=ms.target_rate, pretrigger=0.5,
                                     timeout_s=3.0)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.delays: list[tuple[float, float]] = []    # (pc_time, delay_ns)
        self.recent = deque()
        self.widths = deque(maxlen=500)
        self.timeouts = 0
        self.checked = 0
        self.both_high = 0
        self.thread = None
        self.t0 = None
        self._csv = None

    def start(self):
        errs = self.scope.configure(self.chans, self.trig, self.acq)
        if errs:
            self.log("Scope reported: " + "; ".join(errs))
        try:
            self.log("Trigger: " + self.scope.trigger_readback())
        except Exception:
            pass
        if self.ms.save_folder:
            os.makedirs(self.ms.save_folder, exist_ok=True)
            p = os.path.join(self.ms.save_folder, "monitor_delays.csv")
            new = not os.path.exists(p)
            self._csv = open(p, "a", newline="")
            if new:
                self._csv.write("pc_time,delay_ns\n")
        self.t0 = time.time()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _loop(self):
        thr = {self.ms.ch_a: self.ms.level_a, self.ms.ch_b: self.ms.level_b}
        try:
            while not self.stop_event.is_set():
                try:
                    wf = self.scope.acquire()
                except Exception:
                    self.timeouts += 1
                    self.scope.recover()
                    continue
                now = time.time()
                res = {}
                high = True
                for ch in (self.ms.ch_a, self.ms.ch_b):
                    codes, pre = wf[ch]
                    v = codes_to_volts(codes, pre)
                    t = time_axis(codes.size, pre)
                    i0 = int(np.argmin(np.abs(t)))
                    high &= bool(v[max(i0 - 2, 0):i0 + 3].max() > thr[ch])
                    e = rising_edges(v, t, thr[ch])
                    e = e[e <= 1e-9]
                    if e.size == 0:
                        high = False
                        break
                    # width of that pulse
                    # (with the same hysteresis as edge finding, so noise on the top does not end it early)
                    low = thr[ch] - max(0.1 * abs(thr[ch]), 2 * float(pre.get("yinc", 0.0)))
                    j = np.searchsorted(t, e[-1])
                    below = np.flatnonzero(v[j:] < low)
                    k = j + int(below[0]) - 1 if below.size else v.size - 1
                    res[ch] = (e[-1], (t[k] - e[-1]) * 1e9)
                self.checked += 1
                if not high:
                    continue
                self.both_high += 1
                d = (res[self.ms.ch_b][0] - res[self.ms.ch_a][0]) * 1e9
                with self.lock:
                    self.delays.append((now, d))
                    self.recent.append((now, d))
                    while self.recent and now - self.recent[0][0] > self.ms.rolling_s:
                        self.recent.popleft()
                    self.widths.append((res[self.ms.ch_a][1], res[self.ms.ch_b][1]))
                if self._csv:
                    self._csv.write(f"{now:.3f},{d:.4f}\n")
        finally:
            if self._csv:
                self._csv.close()
            try:
                self.scope.run()
            except Exception:
                pass

    # ------------------------------------------------------------------
    def snapshot(self, recent_only=False) -> dict:
        with self.lock:
            data = np.array([d for _, d in (self.recent if recent_only else self.delays)], float)
            w = np.array(self.widths) if self.widths else np.zeros((0, 2))
            n_recent = len(self.recent)
        span = (float(np.percentile(np.abs(data), 95)) if data.size > 20 else 10.0)
        lim = max(5.0, np.ceil(span + 3))
        edges = np.arange(-lim, lim + self.ms.bin_ns, self.ms.bin_ns)
        h = np.histogram(data, edges)[0] if data.size else np.zeros(edges.size - 1, int)
        ctr = 0.5 * (edges[1:] + edges[:-1])
        plat = np.abs(ctr) < lim - self.ms.bin_ns      # everything but the outermost bins
        nwin = max(1, int(round(2 * self.ms.window_ns / self.ms.bin_ns)))
        s = np.convolve(h, np.ones(nwin), "same")
        base = 0.0
        if plat.any() and data.size:
            # background per bin: the average away from the strongest cluster (a median runs low when
            # bins hold only a few counts, which made random bumps look significant)
            away = plat.copy()
            jm = int(np.argmax(np.where(plat, s, -1)))
            away[max(jm - 2 * nwin, 0): jm + 2 * nwin + 1] = False
            base = float(h[away].mean()) if away.any() else 0.0
            if base == 0:
                # no random background at all (e.g. two copies of one signal): compare with an even spread
                base = data.size / max(int(plat.sum()), 1) * 0.1
        out = dict(n=int(data.size), edges=edges, counts=h, baseline=base, verdict="waiting for data",
                   rate=n_recent / self.ms.rolling_s if self.t0 and time.time() - self.t0 > self.ms.rolling_s
                   else (n_recent / max(time.time() - self.t0, 1e-9) if self.t0 else 0.0),
                   width_a=float(np.median(w[:, 0])) if w.size else float("nan"),
                   width_b=float(np.median(w[:, 1])) if w.size else float("nan"),
                   timeouts=self.timeouts)
        if data.size >= 30 and plat.any() and base > 0:
            cand = np.where(plat, s, -1)
            j = int(np.argmax(cand))
            k, mu = int(s[j]), base * nwin
            trials = max(1, 3 * plat.sum() / nwin)   # overlapping sliding windows: ~3x more chances than disjoint ones
            p = min(1.0, poisson_tail(k, mu) * trials)
            lo, hi = max(j - nwin // 2, 0), min(j - nwin // 2 + nwin, h.size)
            wts = np.clip(h[lo:hi] - base, 0, None)
            best_ns = float((ctr[lo:hi] * wts).sum() / wts.sum()) if wts.sum() > 0 else float(ctr[j])
            out.update(best_ns=best_ns, best_counts=k, expected=mu, p=p,
                       excess_frac=(k - mu) / data.size,
                       verdict="PEAK" if p < 1e-3 else ("maybe" if p < 0.05 else "no peak"))
        return out
