"""Core tests using the simulated scope (no hardware needed)."""
import csv
import json
import os

import numpy as np

from infiniivision_daq.analysis import (CoincidenceAccumulator, CoincidenceSettings, analyze_folder,
                                        read_capture_csv, rising_edges)
from infiniivision_daq.capture import Collector, OutputConfig, expand_template, run_root
from infiniivision_daq.monitor import LiveMonitor, MonitorSettings
from infiniivision_daq.scope import (AcquisitionConfig, ChannelConfig, SimulatedScope, TriggerConfig,
                                     max_rate_for)


def chans():
    return [ChannelConfig(1, True, "signal", 0.5, 1.5), ChannelConfig(2, False),
            ChannelConfig(3, True, "idler", 0.5, 1.5), ChannelConfig(4, False)]


def test_rising_edges_interpolates():
    t = np.arange(10) * 1.0
    v = np.array([0, 0, 0, 0.5, 1.5, 2, 2, 0, 0, 0], float)
    e = rising_edges(v, t, 1.0)
    assert e.size == 1 and abs(e[0] - 3.5) < 1e-9


def test_max_rate_pairs():
    assert max_rate_for([1, 3]) == 4e9
    assert max_rate_for([1, 2]) == 2e9


def test_template_tokens(tmp_path):
    import datetime as dt
    out = OutputConfig(base_dir=str(tmp_path), folder_template="{date}/{run}/{trigger}/b{batch}", run_name="r 1")
    p = expand_template(out, TriggerConfig(type="Pulse width"), AcquisitionConfig(), dt.datetime(2026, 1, 2, 3, 4, 5), 7)
    assert p.replace("\\", "/").endswith("2026-01-02/r 1/Pulse_width/b0007")
    assert run_root(out, TriggerConfig(), AcquisitionConfig(), dt.datetime(2026, 1, 2)).replace("\\", "/").endswith("r 1/Edge")


def test_collection_csv_and_coincidence(tmp_path):
    sc = SimulatedScope(seed=1, capture_delay=0.0, pair_rate=5e4)
    co = CoincidenceSettings(start_channel=3, stop_channel=1, range_ns=50, bin_ns=0.5, center_ns=2.0, window_ns=1.5)
    out = OutputConfig(base_dir=str(tmp_path), max_files=60, batch_size=25)
    c = Collector(sc, chans(), TriggerConfig(type="Edge", edge_source=3), AcquisitionConfig(points=5000), out, co,
                  log=lambda m: None)
    c.start()
    c.wait(60)
    assert c.state == "finished" and c.written == 60 and c.errors == 0
    files = []
    for r, _, fs in os.walk(tmp_path):
        files += [os.path.join(r, f) for f in fs if f.startswith("cap_")]
    assert len(files) == 60
    assert len({os.path.dirname(f) for f in files}) == 3          # 25 + 25 + 10 per batch folder
    t, cols, head = read_capture_csv(sorted(files)[0])
    assert list(cols) == ["signal", "idler"] and t.size == 5000
    assert head["trigger"] == "Edge"
    st = c.acc.window_stats()
    assert st["g2"] > 5                                              # simulated pairs at +2 ns
    with open(os.path.join(c.root, "coincidence_summary.json")) as f:
        assert json.load(f)["captures"] == 60
    with open(os.path.join(c.root, "captures.csv")) as f:
        assert len(list(csv.reader(f))) == 61
    acc2 = analyze_folder(c.root, "idler", "signal", co, 1.0, 1.0)
    assert acc2.n_captures == 60 and acc2.window_stats()["counts"] == st["counts"]


def test_time_limit_stops(tmp_path):
    sc = SimulatedScope(seed=2, capture_delay=0.01)
    out = OutputConfig(base_dir=str(tmp_path), max_files=0, max_seconds=1.0)
    c = Collector(sc, chans(), TriggerConfig(type="Free-run"), AcquisitionConfig(points=1000), out, log=lambda m: None)
    c.start()
    c.wait(20)
    assert c.state == "finished" and "time" in c.stop_reason.lower() and c.written > 5


def test_autocorrelation_excludes_self_pairs():
    acc = CoincidenceAccumulator(CoincidenceSettings(start_channel=1, stop_channel=1, range_ns=10, bin_ns=1))
    e = np.array([0.0, 5e-9])
    acc.add(e, e, 1e-6)
    assert acc.counts.sum() == 2 and acc.pair_weight == 2


def test_live_monitor_finds_peak():
    import time
    sc = SimulatedScope(seed=3, capture_delay=0.0, pair_rate=3e4)
    m = LiveMonitor(sc, chans(), MonitorSettings(ch_a=3, ch_b=1), log=lambda s: None)
    m.start()
    time.sleep(3)
    m.stop()
    m.thread.join(5)
    snap = m.snapshot()
    assert snap["n"] > 50 and snap["verdict"] == "PEAK" and abs(snap["best_ns"] - 2.0) < 0.6
