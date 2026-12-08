"""Rubidium absorption spectroscopy from saved laser sweeps.

Each capture holds one sweep of the laser: a photodiode signal and (optionally) the ramp
voltage driving the laser. Sweeps are binned against the ramp, averaged, cleared of the
Doppler background, and searched for hyperfine lines and crossovers. A known hyperfine
spacing turns the ramp axis into MHz, and a field-off sweep can be compared with a
field-on sweep to estimate Zeeman broadening.
"""
from __future__ import annotations

import glob
import json
import os
from dataclasses import dataclass, field

import numpy as np

from .analysis import read_capture_csv

# Excited-state (5P3/2) hyperfine splittings in MHz, D2 line (D. A. Steck, Rubidium 85/87 D Line Data).
_RB87_E = {0: 0.0, 1: 72.2180, 2: 72.2180 + 156.9470, 3: 72.2180 + 156.9470 + 266.6500}
_RB85_E = {1: 0.0, 2: 29.372, 3: 29.372 + 63.401, 4: 29.372 + 63.401 + 120.640}

# ground level -> (isotope label, excited levels reachable with ΔF = 0, ±1)
GROUPS = {
    "Rb-87 F=2 → F′": ("87", 2, _RB87_E, (1, 2, 3)),
    "Rb-87 F=1 → F′": ("87", 1, _RB87_E, (0, 1, 2)),
    "Rb-85 F=3 → F′": ("85", 3, _RB85_E, (2, 3, 4)),
    "Rb-85 F=2 → F′": ("85", 2, _RB85_E, (1, 2, 3)),
}
CALIBRATIONS = ["Ramp Volts", "Manual MHz/V"] + list(GROUPS)
MHZ_PER_GAUSS = 1.3996  # Bohr magneton / h
NOISE_SIGMAS = 5.0      # a line must be this many noise standard deviations tall


def expected_lines(group: str):
    """[(label, MHz)] for the transitions and crossovers of one hyperfine group, lowest F′ at 0 MHz."""
    _iso, _fg, lev, ups = GROUPS[group]
    base = lev[ups[0]]
    lines = [(f"F′={u}", lev[u] - base) for u in ups]
    for i, a in enumerate(ups):
        for b in ups[i + 1:]:
            lines.append((f"CO {a}-{b}", (lev[a] + lev[b]) / 2 - base))
    return sorted(lines, key=lambda x: x[1])


def group_span(group: str) -> float:
    _iso, _fg, lev, ups = GROUPS[group]
    return lev[ups[-1]] - lev[ups[0]]


@dataclass
class SpecSettings:
    signal: str = "CH1"
    ramp: str = ""              # column name, or "" to use the capture time axis
    reference: str = ""         # second photodiode (probe without pump) for Doppler subtraction
    rising_only: bool = True
    bins: int = 1500
    background: str = "Polynomial"   # None | Reference | Polynomial
    smooth: int = 5
    threshold_pct: float = 8.0
    calibration: str = "Ramp Volts"
    mhz_per_v: float = 100.0
    reverse: bool = False


@dataclass
class Spectrum:
    x: np.ndarray               # ramp volts (or seconds)
    y: np.ndarray               # averaged photodiode volts
    ref: np.ndarray | None
    n_files: int
    x_label: str
    folder: str = ""
    note: str = ""                # why the analysis fell short, in plain words
    lsb: float = 0.0              # digitizer step of the photodiode channel (V)
    # filled by process()
    resid: np.ndarray | None = None
    bg: np.ndarray | None = None
    f: np.ndarray | None = None   # calibrated axis
    f_label: str = ""
    peaks: list = field(default_factory=list)


def _rising_mask(r: np.ndarray) -> np.ndarray:
    """Samples in the longest stretch where the ramp increases."""
    k = max(5, len(r) // 200)
    rs = np.convolve(r, np.ones(k) / k, mode="same")
    up = np.gradient(rs) > 0
    best, start, bs, be = 0, None, 0, len(r)
    for i, u in enumerate(np.append(up, False)):
        if u and start is None:
            start = i
        elif not u and start is not None:
            if i - start > best:
                best, bs, be = i - start, start, i
            start = None
    m = np.zeros(len(r), bool)
    m[bs:be] = True
    return m


def _pick(cols: dict, name: str, what: str) -> np.ndarray:
    if name in cols:
        return cols[name]
    raise KeyError(f"No column '{name}' for the {what}. Columns in the files: {', '.join(cols)}")


def load_folder(folder: str, s: SpecSettings, progress=None) -> Spectrum:
    files = sorted(glob.glob(os.path.join(folder, "**", "cap_*.csv"), recursive=True))
    if not files:
        raise FileNotFoundError("That folder has no cap_*.csv capture files.")
    edges = None
    acc_y = acc_r = cnt = None
    used = 0
    for i, fp in enumerate(files):
        t, cols, _ = read_capture_csv(fp)
        y = _pick(cols, s.signal, "photodiode")
        x = _pick(cols, s.ramp, "ramp") if s.ramp else t
        ref = _pick(cols, s.reference, "reference photodiode") if s.reference else None
        m = _rising_mask(x) if (s.ramp and s.rising_only) else np.ones(len(x), bool)
        x, y = x[m], y[m]
        ref = ref[m] if ref is not None else None
        if edges is None:
            u = np.unique(y[: 5000])
            d = np.diff(u)
            lsb = float(d[d > 0].min()) if (d > 0).any() else 0.0
            lo, hi = np.percentile(x, [0.5, 99.5])
            if not hi > lo:
                raise ValueError("The ramp column does not change; check the ramp channel.")
            edges = np.linspace(lo, hi, s.bins + 1)
            acc_y, cnt = np.zeros(s.bins), np.zeros(s.bins)
            acc_r = np.zeros(s.bins) if ref is not None else None
        idx = np.digitize(x, edges) - 1
        ok = (idx >= 0) & (idx < s.bins)
        acc_y += np.bincount(idx[ok], y[ok], s.bins)
        if acc_r is not None:
            acc_r += np.bincount(idx[ok], ref[ok], s.bins)
        cnt += np.bincount(idx[ok], minlength=s.bins)
        used += 1
        if progress and i % 20 == 0:
            progress(i + 1, len(files))
    good = cnt > 0
    xc = 0.5 * (edges[:-1] + edges[1:])
    ref = (acc_r[good] / cnt[good]) if acc_r is not None else None
    return Spectrum(xc[good], acc_y[good] / cnt[good], ref, used, "Ramp (V)" if s.ramp else "Time (s)", folder,
                    lsb=lsb)


def _smooth(y, k):
    k = int(k)
    if k <= 1:
        return y
    pad = np.pad(y, k, mode="edge")
    return np.convolve(pad, np.ones(k) / k, mode="same")[k:-k]


def _background(sp: Spectrum, s: SpecSettings) -> np.ndarray:
    y = sp.y
    if s.background == "Reference" and sp.ref is not None:
        r = sp.ref - sp.ref.mean()
        k = float(np.dot(y - y.mean(), r) / max(np.dot(r, r), 1e-30))
        return y.mean() + k * r
    if s.background == "Polynomial":
        u = (sp.x - sp.x.mean()) / (np.ptp(sp.x) or 1)
        fit = np.polyval(np.polyfit(u, y, 6), u)
        sign = 1.0 if (y - fit).max() > -(y - fit).min() else -1.0
        w = y.copy()
        for _ in range(12):          # features are pulled down to the fit so it follows the Doppler profile only
            fit = np.polyval(np.polyfit(u, w, 6), u)
            w = np.where(sign * (w - fit) > 0, fit, w)
        return fit
    return np.full_like(y, np.median(y))


def find_peaks(x, y, threshold_frac=0.08, min_sep=None, min_abs=0.0):
    """Peaks of y (pointing up) with prominence above threshold_frac of the full range, plus FWHM."""
    n = len(y)
    rng = float(np.ptp(y)) or 1.0
    # point-to-point noise (robust): a real line must stand well above it, not just above a share of the range
    # measured in short blocks; the quieter blocks are baseline, wherever the lines happen to be
    m = max(8, n // 60)
    blocks = y[: (n // m) * m].reshape(-1, m) if n >= 2 * m else y[None, :]
    noise = float(np.percentile(blocks.std(axis=1), 20)) if n > 2 else 0.0
    floor = max(threshold_frac * rng, NOISE_SIGMAS * noise, min_abs)
    min_sep = min_sep or max(3, n // 150)
    cand = np.where((y[1:-1] > y[:-2]) & (y[1:-1] >= y[2:]))[0] + 1
    cand = cand[np.argsort(-y[cand])]
    taken, out = np.zeros(n, bool), []
    for i in cand:
        if taken[max(0, i - min_sep):i + min_sep + 1].any():
            continue
        # prominence: drop to the lowest point before reaching a higher sample on each side
        lmin = y[i]
        j = i
        while j > 0 and y[j - 1] <= y[i]:
            j -= 1
            lmin = min(lmin, y[j])
        rmin = y[i]
        j = i
        while j < n - 1 and y[j + 1] <= y[i]:
            j += 1
            rmin = min(rmin, y[j])
        prom = y[i] - max(lmin, rmin)
        if prom < floor:
            continue
        half = y[i] - prom / 2
        a = i
        while a > 0 and y[a] > half:
            a -= 1
        b = i
        while b < n - 1 and y[b] > half:
            b += 1
        xa = np.interp(half, [y[a], y[a + 1]], [x[a], x[a + 1]]) if y[a + 1] != y[a] else x[a]
        xb = np.interp(half, [y[b], y[b - 1]], [x[b], x[b - 1]]) if y[b - 1] != y[b] else x[b]
        taken[i] = True
        out.append(dict(i=int(i), x=float(x[i]), height=float(y[i]), prominence=float(prom),
                        fwhm=float(abs(xb - xa))))
    return sorted(out, key=lambda p: p["x"])


def process(sp: Spectrum, s: SpecSettings, calib=None):
    """Background, smoothing, peaks and frequency axis. `calib` = (MHz per unit, x0) reuses another sweep's scale."""
    sp.bg = _background(sp, s)
    r = sp.y - sp.bg
    if -r.min() > r.max():        # make features point up whether they are dips or peaks
        r = -r
    sp.resid = _smooth(r, s.smooth)
    # a line must also be at least one digitizer step tall: smaller "lines" are the scope's own patterns
    pk = find_peaks(sp.x, sp.resid, s.threshold_pct / 100, min_abs=sp.lsb)
    scale, x0, done = 1.0, 0.0, False
    sp.f_label = sp.x_label
    sp.note = ""
    if calib is not None:
        (scale, x0), done = calib, True
    elif s.calibration == "Manual MHz/V":
        scale = s.mhz_per_v * (-1 if s.reverse else 1)
        x0 = pk[0]["x"] if pk else sp.x[0]
        done = True
    elif s.calibration in GROUPS and len(pk) < 2:
        sp.note = (f"Found {len(pk)} line(s); the {s.calibration} calibration needs at least 2, so the axis "
                   "stays in ramp units. Check the photodiode channel and V/div, or lower the peak threshold.")
    elif s.calibration in GROUPS:
        done = True
        strongest = sorted(pk, key=lambda p: -p["prominence"])[:6]
        lo = min(strongest, key=lambda p: p["x"])["x"]
        hi = max(strongest, key=lambda p: p["x"])["x"]
        scale = group_span(s.calibration) / (hi - lo) * (-1 if s.reverse else 1)
        x0 = hi if s.reverse else lo
    if done:
        sp.f_label = "Detuning (MHz)"
    else:
        scale, x0 = 1.0, 0.0
    sp.f = (sp.x - x0) * scale
    for p in pk:
        p["f"] = (p["x"] - x0) * scale
        p["fwhm_f"] = p["fwhm"] * abs(scale)
    sp.peaks = pk
    return (scale, x0) if sp.f_label == "Detuning (MHz)" else None


def match_lines(peaks, group):
    """Name each peak after the nearest expected transition or crossover (within 15 MHz)."""
    if group not in GROUPS:
        return
    lines = expected_lines(group)
    for p in peaks:
        lab, f = min(lines, key=lambda L: abs(L[1] - p["f"]))
        p["line"] = lab if abs(f - p["f"]) < 15 else ""


def compare(off: Spectrum, on: Spectrum):
    """Pair each field-off line with the nearest field-on line: shift, width change, rough field."""
    rows = []
    for p in off.peaks:
        if not on.peaks:
            break
        q = min(on.peaks, key=lambda q: abs(q["f"] - p["f"]))
        if abs(q["f"] - p["f"]) > 2 * max(p["fwhm_f"], 1e-12):
            continue
        broad = np.sqrt(max(q["fwhm_f"] ** 2 - p["fwhm_f"] ** 2, 0.0))
        rows.append(dict(f_off=p["f"], f_on=q["f"], shift=q["f"] - p["f"], fwhm_off=p["fwhm_f"],
                         fwhm_on=q["fwhm_f"], broadening=broad, line=p.get("line", "")))
    return rows


def field_estimate(rows):
    """Rough |B| in gauss from the added width, assuming an effective g of about 1 (splitting ≈ ±1.4 MHz/G)."""
    b = [r["broadening"] for r in rows if r["broadening"] > 0]
    return float(np.median(b)) / (2 * MHZ_PER_GAUSS) if b else 0.0


def save_results(folder, off: Spectrum | None, on: Spectrum | None, rows, b_est):
    os.makedirs(folder, exist_ok=True)
    for tag, sp in (("field_off", off), ("field_on", on)):
        if sp is None:
            continue
        cols = [sp.x, sp.f, sp.y, sp.bg, sp.resid]
        head = f"{sp.x_label},{sp.f_label},signal_V,background_V,features_V"
        np.savetxt(os.path.join(folder, f"rb_spectrum_{tag}.csv"), np.column_stack(cols), delimiter=",",
                   header=head, comments="", fmt="%.7g")
    summary = {
        "field_off": {"folder": off.folder, "files": off.n_files, "peaks": off.peaks} if off else None,
        "field_on": {"folder": on.folder, "files": on.n_files, "peaks": on.peaks} if on else None,
        "comparison": rows, "field_estimate_gauss": b_est,
        "note": "Field estimate assumes an effective g of about 1; treat it as an order of magnitude.",
    }
    with open(os.path.join(folder, "rb_spectroscopy_summary.json"), "w") as f:
        json.dump(summary, f, indent=2, default=float)
