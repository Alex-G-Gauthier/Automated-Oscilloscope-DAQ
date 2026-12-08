"""Pulse-edge extraction, coincidence histograms and g2(tau).

Designed to run incrementally during a collection (one capture at a time) and
also on a finished folder of CSV files.
"""
from __future__ import annotations

import csv
import glob
import json
import os
from dataclasses import dataclass, field, asdict
from math import exp, lgamma, log, sqrt

import numpy as np


# --------------------------------------------------------------------------
# edges
# --------------------------------------------------------------------------
def rising_edges(v: np.ndarray, t: np.ndarray, threshold: float, falling: bool = False,
                 hysteresis: float | None = None) -> np.ndarray:
    """Threshold-crossing times, linearly interpolated between samples.

    With hysteresis, an edge counts only if the signal fell clearly below the threshold
    (threshold - hysteresis) since the previous counted edge, so noise on a slow edge is one
    edge, not several. The default is 10 % of the threshold, and at least two digitizer steps."""
    v = np.asarray(v, dtype=np.float32)
    if falling:
        v = -v
        threshold = -threshold
    above = v >= threshold
    idx = np.flatnonzero(~above[:-1] & above[1:]) + 1
    if idx.size == 0:
        return np.empty(0)
    if hysteresis is None:
        u = np.unique(v[: 4000])
        step = float(np.diff(u)[np.diff(u) > 0].min()) if u.size > 1 else 0.0
        hysteresis = max(0.1 * abs(threshold), 2 * step)
    if hysteresis > 0 and idx.size > 1:
        armed = np.cumsum(v < threshold - hysteresis)      # how many "clearly low" samples so far
        keep, last = [], -1
        for i in idx:
            if last < 0 or armed[i - 1] > armed[last]:       # fell clearly low since the last edge
                keep.append(i)
                last = i
        idx = np.asarray(keep)
    lo, hi = v[idx - 1], v[idx]
    frac = (threshold - lo) / np.where(hi > lo, hi - lo, 1.0)
    dt = t[1] - t[0] if t.size > 1 else 0.0
    return t[idx - 1] + frac * dt


def poisson_tail(n: int, mu: float) -> float:
    """P(X >= n) for X ~ Poisson(mu)."""
    if n <= 0:
        return 1.0
    if mu <= 0:
        return 0.0
    if n > mu + 40 * sqrt(mu) + 40:
        return 0.0
    return max(0.0, 1.0 - sum(exp(-mu + i * log(mu) - lgamma(i + 1)) for i in range(n)))


# --------------------------------------------------------------------------
# coincidence histogram
# --------------------------------------------------------------------------
@dataclass
class CoincidenceSettings:
    start_channel: int = 3          # "reference" channel
    stop_channel: int = 1
    range_ns: float = 100.0         # histogram spans +-range
    bin_ns: float = 0.5
    window_ns: float = 1.5          # half-width of the coincidence window
    center_ns: float = 0.0          # where real coincidences are expected
    falling_edges: bool = False


@dataclass
class CoincidenceAccumulator:
    """Accumulates the stop-minus-start time differences over many captures."""
    s: CoincidenceSettings
    record_s: float = 0.0
    n_captures: int = 0
    n_start: int = 0
    n_stop: int = 0
    pair_weight: float = 0.0        # sum over captures of n_start * n_stop
    counts: np.ndarray = field(default=None)
    edges: np.ndarray = field(default=None)
    singles_by_capture: list = field(default_factory=list)

    def __post_init__(self):
        r, b = self.s.range_ns, self.s.bin_ns
        nb = max(1, int(round(2 * r / b)))
        self.edges = np.linspace(-r, r, nb + 1)
        self.counts = np.zeros(nb, dtype=np.int64)

    def add(self, t_start: np.ndarray, t_stop: np.ndarray, record_s: float, pc_time: float = 0.0):
        """t_start / t_stop: edge times in seconds within one record."""
        self.n_captures += 1
        self.record_s = record_s
        same = self.s.start_channel == self.s.stop_channel
        self.n_start += t_start.size
        self.n_stop += t_stop.size
        self.pair_weight += t_start.size * (t_start.size - 1 if same else t_stop.size)
        self.singles_by_capture.append((pc_time, t_start.size, t_stop.size))
        if t_start.size == 0 or t_stop.size == 0:
            return
        r = self.s.range_ns * 1e-9
        ts = np.sort(t_stop)
        for t0 in t_start:
            lo, hi = np.searchsorted(ts, [t0 - r, t0 + r])
            d = (ts[lo:hi] - t0) * 1e9
            if same:
                d = d[np.abs(d) > 1e-6]          # drop the self-pair
            if d.size:
                self.counts += np.histogram(d, self.edges)[0]

    # results -----------------------------------------------------------
    @property
    def centers(self) -> np.ndarray:
        return 0.5 * (self.edges[1:] + self.edges[:-1])

    def expected_random(self) -> np.ndarray:
        """Accidental counts per bin for uncorrelated pulses uniform in each record."""
        T = self.record_s * 1e9
        if T <= 0 or self.pair_weight == 0:
            return np.zeros_like(self.counts, dtype=float)
        tau = np.abs(self.centers)
        frac = np.clip(T - tau, 0, None) / T ** 2
        return self.pair_weight * frac * self.s.bin_ns

    def g2(self) -> tuple[np.ndarray, np.ndarray]:
        exp_ = self.expected_random()
        with np.errstate(divide="ignore", invalid="ignore"):
            g = np.where(exp_ > 0, self.counts / exp_, np.nan)
            err = np.where(exp_ > 0, np.sqrt(np.maximum(self.counts, 1)) / exp_, np.nan)
        return g, err

    def window_stats(self) -> dict:
        c, w = self.s.center_ns, self.s.window_ns
        m = (self.centers >= c - w) & (self.centers < c + w)
        k = int(self.counts[m].sum())
        mu = float(self.expected_random()[m].sum())
        g = k / mu if mu > 0 else float("nan")
        ge = sqrt(max(k, 1)) / mu if mu > 0 else float("nan")
        p = poisson_tail(k, mu) if mu > 0 else float("nan")
        excess = k - mu
        per_start = excess / self.n_start if self.n_start else float("nan")
        ul = (max(excess, 0) + 1.645 * sqrt(max(k, 1))) / self.n_start if self.n_start else float("nan")
        # best cluster anywhere (look-elsewhere corrected)
        nwin = max(1, int(round(2 * w / self.s.bin_ns)))
        s = np.convolve(self.counts, np.ones(nwin), "valid")
        e = np.convolve(self.expected_random(), np.ones(nwin), "valid")
        if s.size:
            j = int(np.argmax(s - e))
            best = (float(self.edges[j] + w), int(s[j]), float(e[j]))
            trials = max(1, s.size / nwin)
            p_best = min(1.0, poisson_tail(int(s[j]), float(e[j])) * trials) if e[j] > 0 else float("nan")
        else:
            best, p_best = (float("nan"), 0, 0.0), float("nan")
        T = self.record_s * self.n_captures
        return dict(captures=self.n_captures, start_edges=self.n_start, stop_edges=self.n_stop,
                    start_rate_cps=self.n_start / T if T else float("nan"),
                    stop_rate_cps=self.n_stop / T if T else float("nan"),
                    window=f"{c - w:+.2f} .. {c + w:+.2f} ns", counts=k, expected=mu,
                    g2=g, g2_err=ge, p_value=p, excess_per_start=per_start,
                    upper_limit_95_per_start=ul,
                    best_cluster_ns=best[0], best_cluster_counts=best[1],
                    best_cluster_expected=best[2], best_cluster_global_p=p_best)

    def save(self, folder: str, prefix: str = "coincidence", names=("start", "stop")):
        os.makedirs(folder, exist_ok=True)
        g, ge = self.g2()
        exp_ = self.expected_random()
        with open(os.path.join(folder, f"{prefix}_histogram.csv"), "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["tau_ns", "counts", "expected_random", "g2", "g2_err"])
            for row in zip(self.centers, self.counts, exp_, g, ge):
                wr.writerow([f"{row[0]:.4f}", int(row[1]), f"{row[2]:.4f}", f"{row[3]:.5f}", f"{row[4]:.5f}"])
        st = self.window_stats()
        st["settings"] = asdict(self.s)
        st["channel_names"] = list(names)
        with open(os.path.join(folder, f"{prefix}_summary.json"), "w") as f:
            json.dump(st, f, indent=2, default=float)
        return st


# --------------------------------------------------------------------------
# plotting (matplotlib Figure objects; usable inside Tk or saved to PNG)
# --------------------------------------------------------------------------
def plot_histogram(fig, acc: CoincidenceAccumulator, names=("start", "stop"), show_g2=True, colors=None):
    c1, c2, ink = (colors or ("#257de0", "#f47230", "#222222"))
    fig.clear()
    st = acc.window_stats()
    axs = fig.subplots(2, 1, sharex=True) if show_g2 else [fig.subplots(1, 1)]
    ax = axs[0]
    ax.bar(acc.centers, acc.counts, width=acc.s.bin_ns * 0.9, color=c1, label="Counts")
    ax.plot(acc.centers, acc.expected_random(), color=ink, lw=1, ls="--", label="Expected Random")
    c, w = acc.s.center_ns, acc.s.window_ns
    ax.axvspan(c - w, c + w, color=c2, alpha=0.18, lw=0, label="Coincidence Window")
    ax.set_ylabel("Counts per Bin")
    if show_g2:
        ax.set_title(f"{names[1]} − {names[0]}  ·  {st['captures']:,} captures\n"
                     f"Window {st['counts']} vs {st['expected']:.1f} expected  ·  "
                     + (f"g²(0) = {st['g2']:.2f} ± {st['g2_err']:.2f}" if np.isfinite(st['g2'])
                        else "no pulses found on one channel"), fontsize=8.5, loc="left")
    ax.legend(fontsize=8 if show_g2 else 7, loc="upper right", frameon=False)
    ax.grid(alpha=0.3)
    if show_g2:
        g, ge = acc.g2()
        a2 = axs[1]
        a2.axhline(1, color=ink, lw=0.8, alpha=0.6)
        a2.step(acc.centers, g, where="mid", color=c1, lw=1.2)
        a2.set_ylabel("g²(τ)")
        a2.grid(alpha=0.3)
        finite = g[np.isfinite(g)]
        if finite.size:
            a2.set_ylim(0, max(2.0, float(np.nanpercentile(finite, 99.5)) * 1.15))
    axs[-1].set_xlabel("τ = t(stop) − t(start) (ns)")
    fig.tight_layout()
    return fig


def plot_singles(fig, acc: CoincidenceAccumulator, names=("start", "stop"), block=200, colors=None):
    c1, c2, _ink = (colors or ("#257de0", "#f47230", "#222222"))
    fig.clear()
    ax = fig.subplots(1, 1)
    data = np.array(acc.singles_by_capture, dtype=float)
    if data.size == 0 or acc.record_s <= 0:
        return fig
    n = data.shape[0] // block
    if n < 1:
        block, n = data.shape[0], 1
    for col, name, color in ((1, names[0], c1), (2, names[1], c2)):
        r = data[: n * block, col].reshape(n, block).mean(axis=1) / acc.record_s
        x = np.arange(n) * block
        ax.plot(x, r / 1e3, "-", lw=1.6, color=color, label=name)
    ax.set_xlabel("Capture Number")
    ax.set_ylabel("Rate (kcps)")
    ax.legend(fontsize=8, frameon=False, ncol=2, loc="lower right", bbox_to_anchor=(1, 1.0), borderaxespad=0.2)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    return fig


# --------------------------------------------------------------------------
# offline: analyse a folder of saved CSV captures
# --------------------------------------------------------------------------
def read_capture_csv(path: str):
    """Return (t, {column_name: volts}, header_dict) from a capture CSV written by this app."""
    header = {}
    with open(path, "r", newline="") as f:
        lines = []
        for line in f:
            if line.startswith("#"):
                if ":" in line:
                    k, v = line[1:].split(":", 1)
                    header[k.strip()] = v.strip()
                continue
            lines.append(line)
            break
        cols = [c.strip() for c in lines[0].split(",")]
        data = np.loadtxt(f, delimiter=",", ndmin=2)
    t = data[:, 0]
    return t, {c: data[:, i] for i, c in enumerate(cols) if i > 0}, header


def analyze_folder(folder: str, start_col: str, stop_col: str, s: CoincidenceSettings,
                   thr_start: float, thr_stop: float, progress=None, stop_flag=None):
    files = sorted(glob.glob(os.path.join(folder, "**", "*.csv"), recursive=True))
    files = [f for f in files if os.path.basename(f).startswith("cap_")]
    acc = CoincidenceAccumulator(s)
    for i, fp in enumerate(files):
        if stop_flag is not None and stop_flag():
            break
        try:
            t, cols, _ = read_capture_csv(fp)
        except Exception:
            continue
        if start_col not in cols or stop_col not in cols:
            continue
        e1 = rising_edges(cols[start_col], t, thr_start, s.falling_edges)
        e2 = e1 if start_col == stop_col else rising_edges(cols[stop_col], t, thr_stop, s.falling_edges)
        acc.add(e1, e2, float(t[-1] - t[0] + (t[1] - t[0])))
        if progress and i % 50 == 0:
            progress(i + 1, len(files))
    if progress:
        progress(len(files), len(files))
    return acc
