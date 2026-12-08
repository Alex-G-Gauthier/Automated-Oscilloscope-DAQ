"""Settings: defaults, remember-last-settings, presets."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict

from .analysis import CoincidenceSettings
from .capture import OutputConfig
from .monitor import MonitorSettings
from .scope import AcquisitionConfig, ChannelConfig, TriggerConfig

APP_NAME = "InfiniiVision-DAQ"

THEMES = {
    "Dark": dict(bg="#1c1d20", panel="#26282c", field="#303339", fg="#e8e8e8", muted="#9aa0a6",
                 border="#3a3d43", plot_bg="#1c1d20", grid="#3a3d43"),
    "Light": dict(bg="#f4f5f7", panel="#ffffff", field="#ffffff", fg="#1b1b1b", muted="#5f6368",
                  border="#c9ccd1", plot_bg="#ffffff", grid="#e3e5e8"),
}
DEFAULT_ACCENT1 = "#f5c400"   # InfiniiVision channel-1 yellow
DEFAULT_ACCENT2 = "#2f8cf0"   # blue


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    return os.path.join(base, rel)


def config_dir() -> str:
    root = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(root, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def default_settings() -> dict:
    chans = [ChannelConfig(1, True, "CH1", 0.5, 1.5, "DC", "FIFTy", False, 1.0),
             ChannelConfig(2, False, "CH2", 0.5, 1.5, "DC", "FIFTy", False, 1.0),
             ChannelConfig(3, True, "CH3", 0.5, 1.5, "DC", "FIFTy", False, 1.0),
             ChannelConfig(4, False, "CH4", 0.5, 1.5, "DC", "FIFTy", False, 1.0)]
    out = OutputConfig(base_dir=os.path.join(os.path.expanduser("~"), "Documents", APP_NAME))
    return dict(
        connection=dict(resource="auto", simulate=False),
        channels=[asdict(c) for c in chans],
        trigger=asdict(TriggerConfig(edge_source=3)),
        acquisition=asdict(AcquisitionConfig()),
        output=asdict(out),
        coinc_enabled=False,
        coincidence=asdict(CoincidenceSettings()),
        monitor=asdict(MonitorSettings()),
        appearance=dict(theme="Dark", accent1=DEFAULT_ACCENT1, accent2=DEFAULT_ACCENT2),
    )


def _merge(base: dict, new: dict) -> dict:
    out = dict(base)
    for k, v in (new or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def normalize(s: dict) -> dict:
    s = _merge(default_settings(), s)
    t = s["trigger"]
    t["pattern"] = {int(k): v for k, v in t.get("pattern", {}).items()}
    t["pattern_levels"] = {int(k): float(v) for k, v in t.get("pattern_levels", {}).items()}
    return s


def load_last() -> dict:
    p = os.path.join(config_dir(), "last_settings.json")
    try:
        with open(p) as f:
            return normalize(json.load(f))
    except Exception:
        return normalize({})


def save_last(s: dict):
    try:
        with open(os.path.join(config_dir(), "last_settings.json"), "w") as f:
            json.dump(s, f, indent=2)
    except Exception:
        pass


def save_preset(path: str, s: dict):
    with open(path, "w") as f:
        json.dump(s, f, indent=2)


def load_preset(path: str) -> dict:
    with open(path) as f:
        return normalize(json.load(f))
