"""Instrument layer for Keysight / Agilent InfiniiVision 6000-series oscilloscopes.

Everything that talks SCPI lives here. The rest of the app only uses the
`Scope` interface (`InfiniiVision` for hardware, `SimulatedScope` for testing).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

PRE_FIELDS = ["format", "type", "points", "count", "xinc", "xorig", "xref",
              "yinc", "yorig", "yref"]

# Record lengths the 6000 series accepts for :WAVeform:POINts in RAW mode.
VALID_POINTS = [100, 250, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000,
                200000, 500000, 1000000, 2000000, 4000000, 8000000]

# Target sample rates offered in the app (the scope picks the real one).
SAMPLE_RATES = [4e9, 2e9, 1e9, 500e6, 250e6, 100e6, 50e6, 10e6, 1e6, 100e3, 10e3]

KEYSIGHT_VENDOR = "0X0957"


# --------------------------------------------------------------------------
# configuration objects
# --------------------------------------------------------------------------
@dataclass
class ChannelConfig:
    number: int
    enabled: bool = False          # displayed on the scope and saved to file
    name: str = ""                 # column name in the CSV (defaults to CH<n>)
    scale: float = 0.5             # V/div
    offset: float = 0.0            # V
    coupling: str = "DC"           # DC | AC
    impedance: str = "FIFTy"       # FIFTy | ONEMeg
    bw_limit: bool = False
    threshold: float = 1.0         # edge-finding threshold for analysis [V]

    @property
    def label(self) -> str:
        return self.name.strip() or f"CH{self.number}"


@dataclass
class TriggerConfig:
    type: str = "Edge"             # Edge | Pattern | Pulse width | Free-run
    sweep: str = "NORMal"          # NORMal | AUTO
    # edge
    edge_source: int = 1
    edge_slope: str = "POSitive"   # POSitive | NEGative | EITHer
    edge_level: float = 1.0
    # pattern: per channel "H", "L" or "X"
    pattern: dict = field(default_factory=lambda: {1: "H", 2: "X", 3: "H", 4: "X"})
    pattern_levels: dict = field(default_factory=lambda: {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0})
    # pulse width / glitch
    pw_source: int = 1
    pw_polarity: str = "POSitive"  # POSitive | NEGative
    pw_qualifier: str = "LESSthan"  # LESSthan | GREaterthan | RANGe
    pw_less: float = 20e-9         # s
    pw_greater: float = 5e-9       # s
    pw_level: float = 1.0
    holdoff: float = 0.0           # s (0 = scope minimum)


@dataclass
class AcquisitionConfig:
    points: int = 20000
    target_rate: float = 4e9
    pretrigger: float = 0.5        # fraction of the record before the trigger
    timeout_s: float = 10.0        # max wait for one trigger
    average: int = 1               # >1: the scope averages this many triggers into each capture

    @property
    def window_s(self) -> float:
        return self.points / self.target_rate


AVG_MAX_POINTS = 1000      # 6000-series: averaged records are returned at screen resolution
LEVEL_DIVS = 6             # trigger levels may sit up to 6 divisions from the channel's center

_ERR_TEXT = {"-222": "a setting was out of range, so the scope used the nearest allowed value",
             "-221": "two settings conflicted, so the scope adjusted one of them",
             "-113": "the scope did not recognize a command"}


def explain(err: str) -> str:
    code = err.split(",")[0].strip()
    return f"{err} ({_ERR_TEXT[code]})" if code in _ERR_TEXT else err


def parse_preamble(text: str) -> dict:
    vals = [float(v) for v in text.strip().split(",")[:10]]
    return dict(zip(PRE_FIELDS, vals))


def codes_to_volts(codes: np.ndarray, pre: dict) -> np.ndarray:
    return (codes.astype(np.float32) - pre["yref"]) * pre["yinc"] + pre["yorig"]


def time_axis(n: int, pre: dict) -> np.ndarray:
    return (np.arange(n) - pre["xref"]) * pre["xinc"] + pre["xorig"]


def max_rate_for(channels: list[int], scope_max: float = 4e9) -> float:
    """6000 series: full rate only when at most one channel of each pair (1/2, 3/4) is on."""
    pairs = {(c - 1) // 2 for c in channels}
    per_pair = [sum(1 for c in channels if (c - 1) // 2 == p) for p in pairs]
    return scope_max if all(n <= 1 for n in per_pair) else scope_max / 2


# --------------------------------------------------------------------------
# VISA helpers
# --------------------------------------------------------------------------
def get_resource_manager(backend: str = ""):
    """Keysight/NI VISA if installed, otherwise the pure-Python pyvisa-py backend."""
    import pyvisa
    if backend:
        return pyvisa.ResourceManager(backend)
    try:
        return pyvisa.ResourceManager()
    except (OSError, ValueError):
        return pyvisa.ResourceManager("@py")


def list_resources(backend: str = "") -> list[str]:
    try:
        rm = get_resource_manager(backend)
        return list(rm.list_resources())
    except Exception:
        return []


def find_keysight_usb(resources: list[str]) -> str | None:
    for r in resources:
        if r.upper().startswith("USB") and KEYSIGHT_VENDOR in r.upper():
            return r
    return None


def normalize_resource(r: str) -> str:
    r = r.strip().strip('"')
    if r and "::" not in r:                     # bare IP / hostname
        return f"TCPIP0::{r}::inst0::INSTR"
    return r


class ScopeError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# real instrument
# --------------------------------------------------------------------------
class InfiniiVision:
    simulated = False

    def __init__(self, resource: str, backend: str = "", timeout_s: float = 10.0):
        self.rm = get_resource_manager(backend)
        if not resource or resource.lower() == "auto":
            found = find_keysight_usb(list(self.rm.list_resources()))
            if not found:
                raise ScopeError(
                    "No Keysight/Agilent scope found on USB. Check that the scope is on, the USB "
                    "cable is in the square USB 'device' port on the back of the scope, and that "
                    "Keysight IO Libraries Suite (or NI-VISA) is installed.")
            resource = found
        self.resource = normalize_resource(resource)
        self.inst = self.rm.open_resource(self.resource)
        self.inst.timeout = int(timeout_s * 1000)
        self.inst.read_termination = "\n"
        self.inst.write_termination = "\n"
        self.inst.chunk_size = 4 * 1024 * 1024
        self.idn = self.q("*IDN?")
        self.channels_on: list[int] = []
        self.pattern_ok: bool | None = None

    # basic I/O ------------------------------------------------------------
    def w(self, cmd: str):
        self.inst.write(cmd)

    def q(self, cmd: str) -> str:
        return self.inst.query(cmd).strip()

    def errors(self) -> list[str]:
        out = []
        for _ in range(30):
            e = self.q(":SYSTem:ERRor?")
            if e.startswith("+0") or e.startswith("0,"):
                break
            out.append(e)
        return out

    def set_timeout(self, seconds: float):
        self.inst.timeout = int(seconds * 1000)

    # configuration -------------------------------------------------------
    def configure(self, chans: list[ChannelConfig], trig: TriggerConfig,
                  acq: AcquisitionConfig) -> list[str]:
        """Apply all settings. Returns any errors the scope reported."""
        w = self.w
        w("*CLS")
        w(":STOP")
        self.channels_on = [c.number for c in chans if c.enabled]
        # a pattern trigger needs its channels displayed
        if trig.type == "Pattern":
            extra = [n for n, s in trig.pattern.items() if s in ("H", "L")]
            self.channels_on = sorted(set(self.channels_on) | set(extra))
        if not self.channels_on:
            raise ScopeError("Enable at least one channel.")
        for c in chans:
            on = c.number in self.channels_on
            w(f":CHANnel{c.number}:DISPlay {'ON' if on else 'OFF'}")
            if on:
                w(f":CHANnel{c.number}:IMPedance {c.impedance}")
                w(f":CHANnel{c.number}:COUPling {c.coupling}")
                w(f":CHANnel{c.number}:BWLimit {'ON' if c.bw_limit else 'OFF'}")
                w(f":CHANnel{c.number}:SCALe {c.scale:.6g}")
                w(f":CHANnel{c.number}:OFFSet {c.offset:.6g}")
        notes = self._level_notes(chans, trig)
        self._configure_trigger(trig, chans)
        # acquisition type first: switching straight from averaging to real-time mode is a settings conflict
        if acq.average > 1:            # averaging (laser sweeps, spectroscopy): one saved file = N triggers
            w(":ACQuire:TYPE AVERage")
            w(f":ACQuire:COUNt {int(acq.average)}")
        else:
            w(":ACQuire:TYPE NORMal")
            w(":ACQuire:MODE RTIMe")   # (the scope rejects real-time mode while averaging)
        w(":TIMebase:MODE MAIN")
        w(":TIMebase:REFerence CENTer")
        window = acq.points / acq.target_rate
        w(f":TIMebase:RANGe {window:.6e}")
        w(f":TIMebase:POSition {(0.5 - acq.pretrigger) * window:.6e}")
        self.word = acq.average > 1    # averaged data has more than 8 bits: read 16-bit words
        w(":WAVeform:FORMat " + ("WORD" if self.word else "BYTE"))
        w(":WAVeform:UNSigned ON")
        w(":WAVeform:BYTeorder LSBFirst")
        # the record length is requested after each capture (see acquire): right after averaging, the
        # full-length record only exists once the scope has captured in normal mode again
        self._points = (("MAXimum" if self.word else "RAW"),
                        min(acq.points, AVG_MAX_POINTS) if self.word else acq.points)
        if self.word and acq.points > AVG_MAX_POINTS:
            notes.append(f"With averaging the scope returns at most {AVG_MAX_POINTS:,} points per channel, "
                         f"so each file holds {AVG_MAX_POINTS:,} points instead of {acq.points:,}.")
        self.set_timeout(acq.timeout_s)
        return [explain(e) for e in self.errors()] + notes

    @staticmethod
    def _level_notes(chans, trig):
        """Plain-language warnings for trigger levels the scope cannot reach (it clamps them)."""
        by = {c.number: c for c in chans}
        want = []
        if trig.type == "Edge":
            want.append((trig.edge_source, trig.edge_level, "Trigger level"))
        elif trig.type == "Pulse width":
            want.append((trig.pw_source, trig.pw_level, "Pulse-width trigger level"))
        elif trig.type == "Pattern":
            want += [(ch, trig.pattern_levels.get(ch, 1.0), "Pattern level")
                     for ch, s in trig.pattern.items() if s in ("H", "L")]
        out = []
        for ch, lvl, what in want:
            c = by.get(ch)
            if c is None:
                continue
            lo, hi = c.offset - LEVEL_DIVS * c.scale, c.offset + LEVEL_DIVS * c.scale
            if not lo - 1e-12 <= lvl <= hi + 1e-12:
                out.append(f"{what} {lvl:g} V on channel {ch} is outside what the scope allows at "
                           f"{c.scale:g} V/div ({lo:g} to {hi:g} V), so the scope used "
                           f"{min(max(lvl, lo), hi):g} V. Raise V/div or move the level.")
        return out

    def _configure_trigger(self, t: TriggerConfig, chans=()):
        w = self.w
        if t.type == "Pattern":
            # each analog channel keeps its own trigger level: set them in edge mode first
            w(":TRIGger:MODE EDGE")
            for ch, s in t.pattern.items():
                if s in ("H", "L"):
                    w(f":TRIGger:EDGE:SOURce CHANnel{ch}")
                    w(f":TRIGger:EDGE:LEVel {t.pattern_levels.get(ch, 1.0):.6g}")
            w(":TRIGger:MODE PATTern")
            value = sum(1 << (ch - 1) for ch, s in t.pattern.items() if s == "H")
            mask = sum(1 << (ch - 1) for ch, s in t.pattern.items() if s in ("H", "L"))
            if mask == 0:
                raise ScopeError("Pattern trigger needs at least one channel set to H or L.")
            w(f':TRIGger:PATTern "0x{value:X}","0x{mask:X}"')
        elif t.type == "Pulse width":
            w(":TRIGger:MODE EDGE")
            w(f":TRIGger:EDGE:SOURce CHANnel{t.pw_source}")
            w(f":TRIGger:EDGE:LEVel {t.pw_level:.6g}")
            w(":TRIGger:MODE GLITch")
            w(f":TRIGger:GLITch:SOURce CHANnel{t.pw_source}")
            w(f":TRIGger:GLITch:POLarity {t.pw_polarity}")
            w(f":TRIGger:GLITch:LEVel {t.pw_level:.6g}")
            w(f":TRIGger:GLITch:QUALifier {t.pw_qualifier}")
            if t.pw_qualifier == "LESSthan":
                w(f":TRIGger:GLITch:LESSthan {t.pw_less:.6e}")
            elif t.pw_qualifier == "GREaterthan":
                w(f":TRIGger:GLITch:GREaterthan {t.pw_greater:.6e}")
            else:
                w(f":TRIGger:GLITch:RANGe {t.pw_less:.6e},{t.pw_greater:.6e}")
        else:  # Edge, or Free-run (edge trigger + AUTO sweep)
            w(":TRIGger:MODE EDGE")
            w(f":TRIGger:EDGE:SOURce CHANnel{t.edge_source}")
            w(f":TRIGger:EDGE:SLOPe {t.edge_slope}")
            level = t.edge_level
            if t.type == "Free-run":      # level is irrelevant: keep it on screen so the scope raises no error
                level = next((c.offset for c in chans if c.number == t.edge_source), 0.0)
            w(f":TRIGger:EDGE:LEVel {level:.6g}")
        sweep = "AUTO" if t.type == "Free-run" else t.sweep
        w(f":TRIGger:SWEep {sweep}")
        if t.holdoff > 0:
            w(f":TRIGger:HOLDoff {t.holdoff:.6e}")

    def trigger_readback(self) -> str:
        mode = self.q(":TRIGger:MODE?")
        extra = ""
        try:
            if mode.upper().startswith("PATT"):
                extra = " pattern=" + self.q(":TRIGger:PATTern?")
            elif mode.upper().startswith("GLIT"):
                extra = " qualifier=" + self.q(":TRIGger:GLITch:QUALifier?")
            else:
                extra = (" source=" + self.q(":TRIGger:EDGE:SOURce?") +
                         " level=" + self.q(":TRIGger:EDGE:LEVel?"))
        except Exception:
            pass
        return f"mode={mode}{extra} sweep={self.q(':TRIGger:SWEep?')}"

    def sample_rate(self) -> float:
        return float(self.q(":ACQuire:SRATe?"))

    # acquisition ---------------------------------------------------------
    def acquire(self) -> dict:
        """Arm, wait for one trigger, return {ch: (codes uint8, preamble)}."""
        src = ",".join(f"CHANnel{c}" for c in self.channels_on)
        self.inst.query(f":DIGitize {src};*OPC?")
        if getattr(self, "_points", None):
            mode, n = self._points
            self.w(f":WAVeform:POINts:MODE {mode}")
            self.w(f":WAVeform:POINts {n}")
            self._points = None
        out = {}
        for ch in self.channels_on:
            self.w(f":WAVeform:SOURce CHANnel{ch}")
            pre = parse_preamble(self.q(":WAVeform:PREamble?"))
            data = self.inst.query_binary_values(
                ":WAVeform:DATA?", datatype="H" if getattr(self, "word", False) else "B", container=np.array,
                header_fmt="ieee", is_big_endian=False, expect_termination=True)
            out[ch] = (data.astype(np.uint16 if getattr(self, "word", False) else np.uint8), pre)
        return out

    def recover(self):
        try:
            self.inst.clear()
        except Exception:
            pass

    def run(self):
        try:
            self.w(":RUN")
        except Exception:
            pass

    def close(self):
        try:
            self.w(":RUN")
            self.inst.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# simulated instrument
# --------------------------------------------------------------------------
class SimulatedScope:
    """Fake 6000-series scope producing photon-counter-like pulse trains.

    Each enabled channel gets Poisson pulses (2.2 V, ~10 ns wide). Channels share a
    correlated pair stream so coincidence/g2 analysis shows a peak at `pair_delay`.
    """
    simulated = True

    def __init__(self, rates=None, pair_rate=2e4, pair_delay=2.0e-9, jitter=0.35e-9,
                 seed=None, capture_delay=0.02):
        self.idn = "SIMULATED,DSO6104A,SIM0001,06.16.0001"
        self.resource = "SIMULATED"
        self.rates = rates or {1: 3e5, 2: 1e5, 3: 2e5, 4: 1e5}
        self.pair_rate = pair_rate
        self.pair_delay = pair_delay
        self.jitter = jitter
        self.rng = np.random.default_rng(seed)
        self.capture_delay = capture_delay
        self.channels_on: list[int] = []
        self.chans: dict[int, ChannelConfig] = {}
        self.trig = TriggerConfig()
        self.acq = AcquisitionConfig()
        self.srate = 4e9

    def configure(self, chans, trig, acq):
        self.chans = {c.number: c for c in chans}
        self.channels_on = [c.number for c in chans if c.enabled]
        if trig.type == "Pattern":
            extra = [n for n, s in trig.pattern.items() if s in ("H", "L")]
            self.channels_on = sorted(set(self.channels_on) | set(extra))
        if not self.channels_on:
            raise ScopeError("Enable at least one channel.")
        self.trig, self.acq = trig, acq
        self.srate = min(acq.target_rate, max_rate_for(self.channels_on))
        return []

    def trigger_readback(self):
        return f"mode={self.trig.type} (simulated)"

    def sample_rate(self):
        return self.srate

    def set_timeout(self, s):
        pass

    def errors(self):
        return []

    def _times(self, T0, T1):
        """Pulse times per channel over [T0, T1)."""
        out = {}
        dur = T1 - T0
        npair = self.rng.poisson(self.pair_rate * dur)
        tp = self.rng.uniform(T0, T1, npair)
        chs = sorted(self.rates)
        for ch in chs:
            n = self.rng.poisson(self.rates[ch] * dur)
            t = list(self.rng.uniform(T0, T1, n))
            if ch == chs[0]:
                t += list(tp)
            elif ch == (chs[2] if len(chs) > 2 else chs[-1]):
                t += list(tp - self.pair_delay + self.rng.normal(0, self.jitter, npair))
            out[ch] = np.sort(np.array(t))
        return out

    def acquire(self):
        time.sleep(self.capture_delay)
        n = self.acq.points
        dt = 1.0 / self.srate
        pre_t = self.acq.pretrigger * n * dt
        # simulate a stretch long enough to place a valid trigger at t=0
        tr = self.trig
        for _ in range(200):
            times = self._times(-pre_t - 50e-9, n * dt - pre_t + 50e-9)
            t0 = self._trigger_time(times, tr)
            if t0 is not None:
                break
        else:
            raise TimeoutError("simulated trigger timeout")
        out = {}
        for ch in self.channels_on:
            cfg = self.chans.get(ch, ChannelConfig(ch))
            ts = times.get(ch, np.array([])) - t0
            tt = (np.arange(n) * dt) - pre_t
            v = np.full(n, 0.02, np.float32) + self.rng.normal(0, 0.02, n).astype(np.float32)
            for p in ts:
                i0 = int(math.ceil((p + pre_t) / dt))
                i1 = int((p + 10e-9 + pre_t) / dt)
                if i1 < 0 or i0 >= n:
                    continue
                seg = slice(max(i0, 0), min(i1 + 1, n))
                rise = np.clip((tt[seg] - p) / 1.0e-9, 0, 1)
                v[seg] = np.maximum(v[seg], 2.2 * rise)
            # 8-bit quantisation like the real scope
            yinc = cfg.scale * 8 / 250 if cfg.scale > 0 else 0.016
            yorig = cfg.offset
            yref = 128.0
            codes = np.clip(np.round((v - yorig) / yinc + yref), 0, 255).astype(np.uint8)
            pre = {"format": 0, "type": 0, "points": n, "count": 1, "xinc": dt,
                   "xorig": -pre_t, "xref": 0, "yinc": yinc, "yorig": yorig, "yref": yref}
            out[ch] = (codes, pre)
        return out

    def _trigger_time(self, times, tr):
        if tr.type == "Free-run":
            return 0.0
        if tr.type == "Pattern":
            want = [ch for ch, s in tr.pattern.items() if s == "H"]
            if len(want) < 2:
                src = want[0] if want else self.channels_on[0]
                t = times.get(src, np.array([]))
                return float(t[len(t) // 2]) if len(t) else None
            a = times.get(want[0], np.array([]))
            b = times.get(want[1], np.array([]))
            for x in a:
                j = np.searchsorted(b, x - 10e-9)
                if j < len(b) and abs(b[j] - x) < 10e-9:
                    return float(max(x, b[j]))
            return None
        src = tr.pw_source if tr.type == "Pulse width" else tr.edge_source
        t = times.get(src, np.array([]))
        if not len(t):
            return None
        # any pulse of the trigger channel works as the trigger in a simulation
        return float(t[len(t) // 2])

    def recover(self):
        pass

    def run(self):
        pass

    def close(self):
        pass
