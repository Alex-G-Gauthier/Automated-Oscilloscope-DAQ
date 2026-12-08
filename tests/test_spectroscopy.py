import os

import numpy as np

from infiniivision_daq import spectroscopy as SP


def _write(folder, width, n_files=5):
    os.makedirs(folder, exist_ok=True)
    rng = np.random.default_rng(0)
    group = "Rb-87 F=2 → F′"
    for k in range(n_files):
        t = np.arange(4000) * 1e-6
        ramp = np.where(t < 2e-3, t / 2e-3, 2 - t / 2e-3) * 4 - 2
        f = (ramp + 1.5) * 150
        y = 1.5 - 0.5 * np.exp(-((f - 200) / 300) ** 2) + rng.normal(0, 0.003, t.size)
        for _lab, fl in SP.expected_lines(group):
            y += 0.04 / (1 + ((f - fl) / width) ** 2)
        with open(os.path.join(folder, f"cap_{k:03d}.csv"), "w") as fh:
            fh.write("# test\ntime_s,PD,RAMP\n")
            np.savetxt(fh, np.column_stack([t, y, ramp]), delimiter=",")


def test_lines_and_calibration(tmp_path):
    _write(tmp_path / "off", 6)
    _write(tmp_path / "on", 15)
    s = SP.SpecSettings(signal="PD", ramp="RAMP", calibration="Rb-87 F=2 → F′", bins=800)
    off = SP.load_folder(str(tmp_path / "off"), s)
    cal = SP.process(off, s)
    SP.match_lines(off.peaks, s.calibration)
    assert off.n_files == 5 and cal is not None
    assert [p["line"] for p in off.peaks] == [lab for lab, _ in SP.expected_lines(s.calibration)]
    assert abs(off.peaks[2]["f"] - 156.947) < 5
    on = SP.load_folder(str(tmp_path / "on"), s)
    SP.process(on, s, cal)
    rows = SP.compare(off, on)
    assert rows and all(r["fwhm_on"] > r["fwhm_off"] for r in rows)
    assert SP.field_estimate(rows) > 0
    SP.save_results(str(tmp_path / "res"), off, on, rows, SP.field_estimate(rows))
    assert os.path.exists(tmp_path / "res" / "rb_spectroscopy_summary.json")
