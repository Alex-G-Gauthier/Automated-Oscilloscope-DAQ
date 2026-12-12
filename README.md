<p align="center">
  <img src="assets/logo.png" width="180" alt="InfiniiVision-DAQ logo">
</p>

<h1 align="center">InfiniiVision-DAQ</h1>

<p align="center">
  Automated waveform collection for Keysight / Agilent <b>InfiniiVision 6000-series</b> oscilloscopes.<br>
  A Windows app with buttons. No programming needed.
</p>

<p align="center">
  <img src="docs/demo.gif" width="900" alt="A simulated 250-file collection: setup pages, live run, then the coincidence histogram">
</p>

---

InfiniiVision-DAQ connects to the scope over USB (or LAN), captures triggered records again and again,
and saves each one as a CSV file in the folder structure you choose. It shows files per second
and time remaining while it runs. It can also build coincidence histograms and g²(τ) as the data
comes in, and has a live coincidence monitor for aligning experiments.

It started as a senior-thesis tool for photon-coincidence work (spontaneous parametric
down-conversion), but nothing in it is specific to that. Any repetitive scope capture works:
pulse trains, transients, detector outputs, timing studies.

![Run page after a finished collection](docs/screenshots/05_run_done.png)

## Download

Get **`InfiniiVision-DAQ-<version>-windows.zip`** from the [Releases](../../releases) page. There is nothing
to install: unzip it anywhere (for example into *Documents*) and double-click **`InfiniiVision-DAQ.exe`**
inside the folder. Keep the files next to it; the app needs them, and they are why it starts in about a second.

**For a USB-connected scope you also need a VISA driver:** install the free
[Keysight IO Libraries Suite](https://www.keysight.com/find/iosuite) (or NI-VISA). A scope on the network
also works without it: type its IP address in the *VISA address* box.

Windows may show a "Windows protected your PC" notice the first time, because the app isn't code-signed.
Click **More info → Run anyway**.

## Features

| | |
|---|---|
| **Automatic collection** | Points per file from 100 to 8 M. Choose the sample rate, the pre-trigger share and which channels to save. |
| **CSV output** | One CSV per capture holding every saved channel (`time_s, <name1>, <name2>, …`), with a short `#` header: capture number, time stamp, sample interval and trigger. |
| **Folder structure** | Main folder plus a sub-folder pattern using tokens: `{date}/{run}/batch_{batch}`. A new `{batch}` folder starts every N files. A live preview shows the exact path. |
| **Stop rules** | A number of files and/or a time limit, whichever comes first, or run until you press Stop. |
| **Live counters** | Files saved as one big number with a progress bar, plus files/second, elapsed time, estimated time left, data written and free disk space. |
| **Live waveform** | The Run page shows the most recent capture on a scope-style display while the collection runs. |
| **Triggers** | Edge (rising / falling / either), Pattern / AND (H / L / X per channel), pulse width / glitch (shorter, longer or between), and free-run. Use **Test trigger** to check the trigger fires before a long run. |
| **Channel names** | Give each channel a name; it becomes the CSV column header and the plot label. |
| **Coincidence / g²(τ)** | Optional. Edges between any start and stop channel, histogrammed live during collection or afterwards from saved files. Gives the g²(τ) normalized to the expected random level, the window counts against random, a p-value, a best-cluster search corrected for look-elsewhere, and a 95 % upper limit. Pick the same channel twice for an autocorrelation. |
| **Live monitor** | Optional. The scope triggers only when two channels are high together, so every capture is a candidate coincidence. A rolling histogram shows whether a peak is forming as you adjust optics. |
| **Rubidium spectroscopy** | Averages saved laser sweeps against the ramp, removes the Doppler background (polynomial fit or a reference photodiode), finds the hyperfine lines and crossovers, converts the axis to MHz from the known Rb-85/87 splittings, and compares field-off with field-on sweeps (shifts, widths, and a rough field estimate). Scope averaging can also be turned on for each capture. |
| **Simulation mode** | A built-in fake scope with photon-counter-like pulses and a correlated pair signal, for trying every feature without hardware. |
| **Safe long runs** | Keeps Windows awake while collecting, warns before a run that will not fit on the disk, reconnects to the scope after USB hiccups, and updates `run_info.json` every 30 s so a crash or power cut still leaves an accurate record. |
| **Comfort** | Dark, light or follow-Windows themes, a single accent color, hover tooltips on every setting, settings remembered between sessions, presets for switching experiments, and keyboard shortcuts: **F5** start, **Shift+F5** stop, **Ctrl+1 … Ctrl+8** pages. |

<p align="center">
  <img src="docs/screenshots/06_coinc.png" width="49%" alt="Coincidence and g2 page">
  <img src="docs/screenshots/09_rubidium.png" width="49%" alt="Rubidium Spectroscopy page with sample sweeps">
</p>

## Quick start

1. **Instrument**: leave the address on `auto` and press **Connect** (or turn on *Simulation Mode*).
   Switch on the channels you want to save and give them names.
2. **Trigger**: choose a trigger type and press **Test Trigger**.
3. **Acquisition & Files**: set the points per file, the main folder, the sub-folder pattern and when to stop.
4. Press **Start Collection** (or F5).

Every run folder also gets:

* `run_info.json`, holding every setting, the scope ID, the sample rate the scope reports, the start/stop time and reason, and a progress checkpoint during the run
* `captures.csv`, with the time stamp, file path and edge count per channel for every capture
* `coincidence_histogram.csv` and `coincidence_summary.json`, if coincidence analysis was on

## Notes for the 6000 series

* The scope reaches **4 GSa/s** only with at most one channel on in each pair (1/2 and 3/4); otherwise 2 GSa/s. The app warns you.
* Use **50 Ω** input impedance for detector / TTL outputs over coax.
* Set edge levels above any reflection or ringing on the cable so the scope only triggers on real pulses.
* Capture speed is limited by the USB transfer. Shorter records give more files per second.

## Coincidence analysis: definitions

For start edges *s* and stop edges *p* in the same record, the app histograms τ = t(p) − t(s) over
±range. The random (accidental) expectation per bin, for uncorrelated pulses spread uniformly over a
record of length *T*, is

  E(τ) = Σ<sub>captures</sub> n<sub>s</sub> n<sub>p</sub> · (T − |τ|) / T² · Δτ

and g²(τ) = counts(τ) / E(τ). In this definition g² = 1 means uncorrelated, g² > 1 bunched or
correlated, and g² < 1 antibunched. The *excess per start* is (window counts − expected) divided by
the number of start pulses (for heralded sources, the heralding ratio).

## Building from source

```bat
git clone https://github.com/Alex-G-Gauthier/Automated-Oscilloscope-DAQ.git
cd Automated-Oscilloscope-DAQ
build_exe.bat          :: makes dist\InfiniiVision-DAQ-<version>-windows.zip (uses Anaconda/Miniconda if present)
```

or run it without building:

```bat
pip install -r requirements.txt
python main.py
```

Tests use the simulated scope: `pytest -q tests`.
Every push to `main` builds the app on GitHub Actions. A tag such as `v1.1.0` publishes the zip as a release.

## How this was built

I wrote this app with AI coding assistance (Claude). I decided what it needed to do, tested it on a
Keysight DSO6104A with a function generator, and checked the timing and coincidence results against
the scope's own measurements. Bugs are on me.

## License and credits

MIT License. See [LICENSE](LICENSE).
Created by **Alex G. Gauthier**.
Bundled fonts: [Inter](https://rsms.me/inter/) and [JetBrains Mono](https://www.jetbrains.com/lp/mono/),
both under the SIL Open Font License (see `assets/fonts`).

Keysight, Agilent and InfiniiVision are trademarks of Keysight Technologies. This project is not
affiliated with or endorsed by Keysight.
