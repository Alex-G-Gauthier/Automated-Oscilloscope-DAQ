"""InfiniiVision-DAQ window application (CustomTkinter)."""
from __future__ import annotations

import datetime as dt
import glob
import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from dataclasses import asdict
from tkinter import colorchooser, filedialog, messagebox

import customtkinter as ctk
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from . import __author__, __version__  # noqa: E402
from . import graphics, icons  # noqa: E402
from . import settings as S  # noqa: E402
from .analysis import (CoincidenceSettings, analyze_folder, plot_histogram, plot_singles,  # noqa: E402
                       read_capture_csv)
from .capture import TOKENS, Collector, OutputConfig, expand_template, run_root  # noqa: E402
from .monitor import LiveMonitor, MonitorSettings  # noqa: E402
from . import spectroscopy as SP  # noqa: E402
from .scope import (SAMPLE_RATES, VALID_POINTS, AcquisitionConfig, ChannelConfig,  # noqa: E402
                    InfiniiVision, SimulatedScope, TriggerConfig, find_keysight_usb, list_resources,
                    max_rate_for)

GITHUB_URL = "https://github.com/Alex-G-Gauthier/Automated-Oscilloscope-DAQ"
TRIG_TYPES = ["Edge", "Pattern", "Pulse width", "Free-run"]
TRIG_DESC = {"Edge": "Fires when one channel crosses a level, rising or falling.",
             "Pattern": "Fires when the chosen channels are high or low at the same instant (hardware AND).",
             "Pulse width": "Fires on pulses shorter than, longer than, or between set widths.",
             "Free-run": "Captures back to back with no trigger condition."}
SLOPES = {"Rising": "POSitive", "Falling": "NEGative", "Either": "EITHer"}
POLARITIES = {"Positive": "POSitive", "Negative": "NEGative"}
QUALIFIERS = {"Shorter than": "LESSthan", "Longer than": "GREaterthan", "Between": "RANGe"}
IMPEDANCES = {"50 Ω": "FIFTy", "1 MΩ": "ONEMeg"}
CH_COLORS = {1: "#f5c400", 2: "#3fd04a", 3: "#4aa3ff", 4: "#ff5fb0"}
ACCENT_PRESETS = ["#f5c400", "#ff8a3d", "#ff5f7e", "#b07cff", "#2f8cf0", "#22c3c3", "#3fcf6a"]

# ---------------------------------------------------------------- palette (light, dark)
# Neutrals are tinted slightly toward blue; the single accent (scope yellow by default) is
# reserved for the main action, the active page and progress.
BG = ("#eef1f5", "#0b0e13")
SIDEBAR = ("#f8f9fb", "#0e1218")
CARD = ("#ffffff", "#131821")
PANEL = ("#f5f7fa", "#19202a")
BORDER = ("#dde2e9", "#232b37")
PANEL_BORDER = ("#e4e8ee", "#29323f")
DIVIDER = ("#eceff3", "#1c2330")
FIELD = ("#ffffff", "#171d26")
FIELD_BORDER = ("#cdd4de", "#323b4a")
HOVER = ("#eef1f5", "#1f2632")
ACTIVE = ("#eef1f6", "#1b2230")
TEXT = ("#0d1420", "#f4f6fa")
MUTED = ("#465163", "#c3cad7")          # secondary text: >= 9:1 on the dark cards
SUBTLE = ("#5f6a7c", "#97a2b5")         # tertiary text: >= 6:1 on the dark cards
DATA = ("#3b6fd4", "#6d9eea")          # quiet blue for plotted data
SCOPE_BG = "#06080b"
SCOPE_GRID = "#222c3a"
DANGER = "#e5484d"
GOOD = "#2fb36f"
PAD = 16
R_CARD, R_PANEL, R_FIELD = 14, 10, 8   # nested radii shrink with depth

FONT_FILES = ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf", "Inter-Bold.ttf",
              "InterDisplay-SemiBold.ttf", "JetBrainsMono-Regular.ttf", "JetBrainsMono-Medium.ttf",
              "JetBrainsMono-Bold.ttf")
_MPL = None
_MPL_LOCK = threading.Lock()


def load_fonts():
    """Make the bundled Inter / JetBrains Mono fonts available to Tk (private to this process)."""
    for f in FONT_FILES:
        try:
            ctk.FontManager.load_font(S.resource_path(os.path.join("assets", "fonts", f)))
        except Exception:
            pass


def mpl():
    """Import matplotlib on first use (keeps start-up fast)."""
    with _MPL_LOCK:
        return _load_mpl()


def _load_mpl():
    global _MPL
    if _MPL is None:
        import matplotlib
        matplotlib.use("TkAgg")
        from matplotlib import font_manager
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        from matplotlib.figure import Figure
        for f in FONT_FILES[:4]:
            try:
                font_manager.fontManager.addfont(S.resource_path(os.path.join("assets", "fonts", f)))
            except Exception:
                pass
        _MPL = (matplotlib, Figure, FigureCanvasTkAgg)
    return _MPL

_SMALL = {"a", "an", "the", "and", "or", "nor", "but", "for", "of", "in", "on", "at", "to", "by", "per", "vs",
          "via", "as", "than", "from", "with", "into"}
_UNITS = {"ns", "s", "ms", "µs", "us", "h", "min", "files", "files/s", "kcps", "v", "%"}


def tc(text):
    """Title Case for labels, titles and buttons: small words stay lower case, units in brackets are kept,
    and anything that is not a plain lower-case word (CSV, g², captures.csv, {date}) is left alone."""
    if not text:
        return text
    words = text.split(" ")
    out = []
    for i, w in enumerate(words):
        lead = len(w) - len(w.lstrip("([{\"'"))
        trail = len(w) - len(w.rstrip(")]}:,.\"'…"))
        pre, core, post = w[:lead], w[lead:len(w) - trail], w[len(w) - trail:]
        first = i == 0 or (out and out[-1].endswith(":"))
        if not core or (pre == "(" and core.lower() in _UNITS):
            out.append(w)
            continue
        if not first and not pre and core in _SMALL:
            out.append(w)
            continue
        parts = core.split("-")
        for j, part in enumerate(parts):
            if j > 0 and part in _SMALL:
                continue
            if part and part.isascii() and part.isalpha() and part.islower():
                parts[j] = part[0].upper() + part[1:]
        out.append(pre + "-".join(parts) + post)
    return " ".join(out)


def keep_awake(on: bool):
    """Stop Windows from sleeping while a collection runs (the display may still turn off)."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


def mode_index():
    return 1 if ctk.get_appearance_mode() == "Dark" else 0


def pick(c):
    return c[mode_index()] if isinstance(c, tuple) else c


AVERAGES = ["Off", "2", "4", "8", "16", "32", "64", "128", "256"]


def _ns(v):
    """A pulse width in ns, or a dash before any pulse has been seen."""
    try:
        return "—" if v is None or not np.isfinite(v) else f"{v:.1f} ns"
    except TypeError:
        return "—"


def fmt_rate(r):
    if r >= 1e9:
        return f"{r / 1e9:g} GSa/s"
    return f"{r / 1e6:g} MSa/s" if r >= 1e6 else f"{r / 1e3:g} kSa/s"


def fmt_time(s):
    if s is None:
        return "—"
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{sec:02d}"


def fmt_bytes(b):
    if b is None:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1000:          # 1000, not 1024: never four digits, so the value fits its label
            return f"{b:.0f} {unit}" if unit == "B" else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} PB"


def fmt_seconds_short(x):
    if x >= 1:
        return f"{x:g} s"
    if x >= 1e-3:
        return f"{x * 1e3:g} ms"
    if x >= 1e-6:
        return f"{x * 1e6:g} µs"
    return f"{x * 1e9:g} ns"


def shade(hex_color, f):
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c * f))) for c in (r, g, b))


def mix(c1, c2, t):
    a = [int(c1.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    b = [int(c2.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def ink_on(hex_color):
    """Text colour for a filled surface: a deep tint of the colour itself, or white."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return shade(hex_color, 0.16) if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"


# ---------------------------------------------------------------- tooltip
class Tooltip:
    def __init__(self, widget, text, font):
        self.widget, self.text, self.font, self.tip, self._job = widget, text, font, None, None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, _e=None):
        self._job = self.widget.after(450, self.show)

    def show(self):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tw.configure(bg="#2a3140")
        tk.Label(tw, text=self.text, justify="left", wraplength=380, bg="#1a1f29", fg="#eef1f6",
                 padx=10, pady=7, font=self.font).pack(padx=1, pady=1)

    def hide(self, _e=None):
        if self._job:
            self.widget.after_cancel(self._job)
            self._job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


# CustomTkinter 6 buttons act only if they saw the mouse "enter" first. A click that arrives without
# that (after a dialog closes, a page switch, or a label change under a still mouse) was silently
# dropped. Decide from where the button was actually released instead.
if hasattr(ctk.CTkButton, "_on_release"):
    _ctk_button_release = ctk.CTkButton._on_release

    def _button_release(self, event=None):
        if event is not None:
            try:
                w = event.widget
                self._mouse_inside = 0 <= event.x < w.winfo_width() and 0 <= event.y < w.winfo_height()
            except Exception:
                pass
        return _ctk_button_release(self, event)

    ctk.CTkButton._on_release = _button_release

# Rounded corners drawn as polygons: same look, and pages build about 2.5x faster than with the
# default font-based corner shapes.
ctk.DrawEngine.preferred_drawing_method = "polygon_shapes"

# ---------------------------------------------------------------- resize performance
# CustomTkinter redraws every widget's canvas on every intermediate size while the window is being
# resized, which is very slow with hundreds of widgets at 150 % display scaling. While a resize is in
# progress the redraws are collected, and each widget is redrawn once, at its final size, afterwards.
try:
    from customtkinter.windows.widgets.core_widget_classes.ctk_base_class import CTkBaseClass as _CTkBase
    _ORIG_UPDATE_DIMS = _CTkBase._update_dimensions_event
except Exception:  # pragma: no cover - layout of the library changed
    _CTkBase, _ORIG_UPDATE_DIMS = None, None
_DEFER = {"on": False, "pending": {}, "last": 0.0}


def _deferred_update_dims(self, event):
    _DEFER["last"] = time.monotonic()
    if _DEFER["on"]:
        _DEFER["pending"][self] = event
        return
    _ORIG_UPDATE_DIMS(self, event)


if _CTkBase is not None:
    _CTkBase._update_dimensions_event = _deferred_update_dims


try:  # CTkOptionMenu forces a full synchronous layout pass (update_idletasks) on every redraw; skip it
    from customtkinter.windows.widgets.ctk_optionmenu import CTkOptionMenu as _CTkOM
    _ORIG_OM_DRAW = _CTkOM._draw

    def _om_draw(self, no_color_updates=False):
        self._canvas.__dict__["update_idletasks"] = lambda: None
        return _ORIG_OM_DRAW(self, no_color_updates)
    _CTkOM._draw = _om_draw
except Exception:  # pragma: no cover
    pass


def _flush_deferred():
    _DEFER["on"] = False
    pending, _DEFER["pending"] = _DEFER["pending"], {}
    for w, ev in pending.items():
        try:
            if w.winfo_exists():
                _ORIG_UPDATE_DIMS(w, ev)
        except Exception:
            pass


class _ScrollInner(ctk.CTkFrame):
    """Content frame of a ScrollArea; layout calls go to the visible outer frame."""
    def grid(self, **kw):
        return self._parent_frame.grid(**kw)

    def grid_remove(self):
        return self._parent_frame.grid_remove()

    def winfo_manager(self):
        return self._parent_frame.winfo_manager()


class ScrollArea:
    """Light vertical scroll area: a plain canvas plus a slim drawn scrollbar.
    (CustomTkinter's scrollable frame and scrollbar are very slow to create and to resize.)"""

    def __init__(self, app, parent, width=None):
        self.app = app
        k = app._dpi()
        self.outer = tk.Frame(parent, bg=pick(BG), highlightthickness=0, bd=0)
        self.canvas = tk.Canvas(self.outer, bg=pick(BG), highlightthickness=0, bd=0)
        if width:
            self.canvas.configure(width=int(width * k))
        self._fixed_w = int(width * k) if width else None
        self.bar = tk.Canvas(self.outer, width=int(10 * k), bg=pick(BG), highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar.pack(side="right", fill="y")
        self.inner = _ScrollInner(self.canvas, fg_color=BG, corner_radius=0)
        self.inner._parent_frame = self.outer
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        tk.Misc.bind(self.inner, "<Configure>", self._content_changed, "+")
        self.canvas.bind("<Configure>", self._canvas_changed)
        self._last_view = None
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.bar.bind("<Button-1>", self._bar_press)
        self.bar.bind("<B1-Motion>", self._bar_drag)
        self._drag = None
        app._scroll_areas.append(self)

    def _on_scroll(self, lo, hi):
        view = (round(float(lo), 4), round(float(hi), 4), self.bar.winfo_height())
        if view != self._last_view:
            self._last_view = view
            self._draw_bar()

    def _content_changed(self, _e=None):
        if self._fixed_w:      # a side column grows to fit its content instead of cutting it off
            need = max(self._fixed_w, self.inner.winfo_reqwidth())
            if int(self.canvas.cget("width")) != need:
                self.canvas.configure(width=need)
        # follow the content back down when it gets narrower (e.g. cards reflow for a small window)
        w = max(self.canvas.winfo_width(), self.inner.winfo_reqwidth())
        if w > 1 and int(float(self.canvas.itemcget(self.win, "width") or 0)) != w:
            self.canvas.itemconfigure(self.win, width=w)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._draw_bar()

    def _canvas_changed(self, e):
        # never narrower than the content needs (as CustomTkinter's scrollable frame behaves)
        self.canvas.itemconfigure(self.win, width=max(e.width, self.inner.winfo_reqwidth()))
        self._draw_bar()

    def _draw_bar(self):
        b = self.bar
        b.delete("all")
        lo, hi = self.canvas.yview()
        if hi - lo >= 0.999:
            return
        h = max(b.winfo_height(), 1)
        w = b.winfo_width()
        y0, y1 = lo * h + 2, max(hi * h - 2, lo * h + 24)
        r = max(2, w // 2 - 2)
        x0, x1 = w / 2 - r, w / 2 + r
        col = pick(FIELD_BORDER)
        b.create_rectangle(x0, y0 + r, x1, y1 - r, fill=col, outline=col)
        b.create_oval(x0, y0, x1, y0 + 2 * r, fill=col, outline=col)
        b.create_oval(x0, y1 - 2 * r, x1, y1, fill=col, outline=col)

    def _wheel(self, e):
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def _bar_press(self, e):
        lo, hi = self.canvas.yview()
        h = max(self.bar.winfo_height(), 1)
        if not (lo * h <= e.y <= hi * h):
            self.canvas.yview_moveto(max(0.0, e.y / h - (hi - lo) / 2))
        self._drag = (e.y, self.canvas.yview()[0])

    def _bar_drag(self, e):
        if self._drag:
            y0, f0 = self._drag
            self.canvas.yview_moveto(max(0.0, f0 + (e.y - y0) / max(self.bar.winfo_height(), 1)))

    def recolor(self):
        for w in (self.outer, self.canvas, self.bar):
            w.configure(bg=pick(BG))
        self._draw_bar()


# ---------------------------------------------------------------- application
class App(ctk.CTk):
    def __init__(self):
        t0 = time.perf_counter()
        self.cfg = S.load_last()
        ap = self.cfg["appearance"]
        ctk.set_appearance_mode({"Dark": "dark", "Light": "light"}.get(ap["theme"], "system"))
        super().__init__(fg_color=BG)
        self.withdraw()
        self.accent = ap.get("accent1") or S.DEFAULT_ACCENT1
        self._acc = []                      # widgets that wear the accent: (widget, kind)
        self._scroll_areas, self._texts = [], []
        self.scope = None
        self.collector: Collector | None = None
        self.monitor: LiveMonitor | None = None
        self.log_q: queue.Queue = queue.Queue()
        self.offline_acc, self.offline_names = None, ("start", "stop")
        self._last_preview_t = None
        self._done_anim = None
        self.title("InfiniiVision-DAQ")
        self._fonts()
        self._set_icon()
        self._size_window()
        splash = self.show_splash()
        self._build_vars()
        self._build_layout()
        self._load_into_vars(self.cfg)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.report_callback_exception = self._report_error
        self._win_size = None
        self.bind("<Configure>", self._on_root_configure, add="+")
        self.bind_all("<MouseWheel>", self._wheel_router, add="+")
        self.bind_all("<F5>", lambda e: self.start_run())
        self.bind_all("<Shift-F5>", lambda e: self.stop_run())
        for i, (key, _t, _s) in enumerate(self.page_meta, start=1):
            self.bind_all(f"<Control-Key-{i}>", lambda e, k=key: self.show_page(k))
        self.show_page("instrument")
        wait = max(0, int(700 - (time.perf_counter() - t0) * 1000))   # avoid a splash flash
        self.after(wait, lambda: self._reveal(splash))
        self.after(400, self._tick)

    def _reveal(self, splash):
        try:
            splash.destroy()
        except Exception:
            pass
        self.deiconify()                    # map at the normal size first, so "restore" has a sensible size
        if sys.platform.startswith("win") and self._small_screen:
            self.state("zoomed")
        # matplotlib loads on a worker thread; the remaining pages are built a little later, one at a time
        threading.Thread(target=self._preload, daemon=True).start()
        self.after(1500, self._build_next_page)

    @staticmethod
    def _preload():
        try:
            mpl()
        except Exception:
            pass

    def _report_error(self, exc, val, tb):
        """Show unexpected errors instead of failing silently (the .exe has no console)."""
        import traceback
        text = "".join(traceback.format_exception(exc, val, tb))
        try:
            with open(os.path.join(S.config_dir(), "error_log.txt"), "a", encoding="utf-8") as f:
                f.write(f"--- {dt.datetime.now().isoformat()} ---\n{text}\n")
        except Exception:
            pass
        try:
            self.log(f"Error: {exc.__name__}: {val}")
        except Exception:
            pass
        messagebox.showerror("Something Went Wrong", f"{exc.__name__}: {val}\n\n"
                             "Details were saved to error_log.txt in the settings folder.")

    # ------------------------------------------------------------ fonts, icon, size
    def _fonts(self):
        fams = set(tkfont.families(self))

        def first(*names, default):
            return next((f for f in names if f in fams), default)
        base = first("Inter", "Segoe UI Variable Text", "Segoe UI", "Helvetica", default="TkDefaultFont")
        med = first("Inter Medium", default=None)
        semi = first("Inter SemiBold", default=None)
        disp = first("Inter Display SemiBold", "Inter SemiBold", default=None)
        mono = first("JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", default="TkFixedFont")
        monomed = first("JetBrains Mono Medium", default=None)

        def F(fam, size, fallback_weight="normal"):
            # a named weight family (e.g. "Inter SemiBold") is used as regular; otherwise fall back to bold
            return ctk.CTkFont(fam, size) if fam else ctk.CTkFont(base, size, fallback_weight)
        self.fam, self.fam_semi = base, semi or base
        self.fam_mono = mono
        self.f_body = ctk.CTkFont(base, 13)
        self.f_small = ctk.CTkFont(base, 12)
        self.f_label = F(med, 12)
        self.f_tiny = F(semi, 11, "bold")
        self.f_bold = F(semi, 13, "bold")
        self.f_card = F(semi, 15, "bold")
        self.f_title = F(disp, 24, "bold")
        self.f_big = F(disp, 20, "bold")
        self.f_brand = F(semi, 15, "bold")
        self.f_mono = ctk.CTkFont(mono, 12)
        self.f_stat = ctk.CTkFont(monomed or mono, 17)
        self.f_hero = ctk.CTkFont(monomed or mono, 46)
        self.f_hero_m = ctk.CTkFont(monomed or mono, 32)
        self.f_hero_unit = ctk.CTkFont(base, 15)
        self.tip_font = (base, 10)
        self._mono_bold = (mono, 26, "bold")

    def _set_icon(self):
        try:
            if sys.platform.startswith("win"):
                self.iconbitmap(S.resource_path("assets/icon.ico"))
            self._icon_photo = tk.PhotoImage(file=S.resource_path("assets/logo_small.png"))
            self.iconphoto(True, self._icon_photo.subsample(4, 4))
        except Exception:
            pass

    def _logo(self, px):
        try:
            name = "assets/logo_small.png" if px <= 48 else "assets/logo.png"   # bolder mark for small sizes
            img = Image.open(S.resource_path(name))
            return ctk.CTkImage(light_image=img, dark_image=img, size=(px, px))
        except Exception:
            return None

    def _normal_size(self):
        """Normal (un-maximized) window size in the units Tk uses for window geometry.
        On Windows with display scaling, winfo_screenwidth() can report scaled-down (logical) pixels while
        window geometry is in physical pixels, so the screen size is taken from the default maximum window
        size instead, which Tk measures in geometry units."""
        try:   # CustomTkinter multiplies every size by its window scaling (1.5 at 150 % display scaling)
            s = max(1.0, float(ctk.ScalingTracker.get_window_scaling(self)))
        except Exception:
            s = 1.0
        if not hasattr(self, "_screen_geo"):
            try:
                mw, mh = tk.Tk.wm_maxsize(self)
                if mw < 400 or mh < 300:
                    raise ValueError
                self._screen_geo = (mw, mh)
            except Exception:
                self._screen_geo = (self.winfo_screenwidth(), self.winfo_screenheight())
        sw, sh = self._screen_geo
        w, h = int(min(1360 * s, sw * 0.9)), int(min(880 * s, sh * 0.85))
        return w, h, int((sw - w) / 2), int(max(0, (sh - h) / 2 - 30 * s)), s, sw, sh

    def _apply_normal_size(self):
        w, h, x, y, s, _sw, _sh = self._normal_size()
        mw, mh = int(min(900 * s, w)), int(min(600 * s, h))
        tk.Tk.wm_minsize(self, mw, mh)
        tk.Tk.wm_geometry(self, f"{w}x{h}+{x}+{y}")
        try:      # keep CustomTkinter's own size bookkeeping in step, or it re-applies its old size later
            self._min_width, self._min_height = self._reverse_window_scaling(mw), self._reverse_window_scaling(mh)
            self._current_width, self._current_height = self._reverse_window_scaling(w), self._reverse_window_scaling(h)
        except Exception:
            pass

    def _size_window(self):
        w, h, _x, _y, s, sw, sh = self._normal_size()
        self._small_screen = 1360 * s > sw * 0.95 or 880 * s > sh * 0.9
        self._apply_normal_size()
        self._last_state = "normal"

    def _watch_restore(self):
        """Un-maximizing must give a full-size window, not whatever small size Windows remembered."""
        try:
            st = self.state()
            if st == "normal" and self._last_state == "zoomed":
                self.after(30, self._apply_normal_size)
            self._last_state = st
        except Exception:
            pass

    def show_splash(self):
        """Small branded window shown while the main window is being built."""
        sp = tk.Toplevel(self)
        sp.overrideredirect(True)
        bg = pick(CARD)
        sp.configure(bg=pick(BORDER))
        inner = tk.Frame(sp, bg=bg)
        inner.pack(padx=1, pady=1)
        try:
            img = Image.open(S.resource_path("assets/logo.png")).resize((112, 112), Image.LANCZOS)
            from PIL import ImageTk
            self._splash_img = ImageTk.PhotoImage(img)
            tk.Label(inner, image=self._splash_img, bg=bg).pack(padx=80, pady=(34, 14))
        except Exception:
            pass
        tk.Label(inner, text="InfiniiVision-DAQ", bg=bg, fg=pick(TEXT), font=(self.fam_semi, 20)).pack()
        tk.Label(inner, text=f"Version {__version__}  ·  {__author__}", bg=bg, fg=pick(MUTED),
                 font=(self.fam, 10)).pack(pady=(4, 6))
        tk.Label(inner, text="Starting…", bg=bg, fg=pick(SUBTLE), font=(self.fam, 9)).pack(pady=(0, 28))
        sp.update_idletasks()
        w, h = sp.winfo_reqwidth(), sp.winfo_reqheight()
        sp.geometry(f"+{(sp.winfo_screenwidth() - w) // 2}+{(sp.winfo_screenheight() - h) // 2}")
        sp.lift()
        sp.update()
        return sp

    # ------------------------------------------------------------ variables
    def _build_vars(self):
        V = tk.StringVar
        self.v_resource = V(value="auto")
        self.v_simulate = tk.BooleanVar(value=False)
        self.ch_vars = []
        for n in range(1, 5):
            self.ch_vars.append(dict(
                number=n, enabled=tk.BooleanVar(), name=V(), scale=V(), offset=V(),
                coupling=V(value="DC"), impedance=V(value="50 Ω"), bw_limit=tk.BooleanVar(), threshold=V()))
        self.v_trig_type = V(value="Edge")
        self.v_sweep_auto = tk.BooleanVar(value=False)
        self.v_edge_src = V(value="3")
        self.v_edge_slope = V(value="Rising")
        self.v_edge_level = V(value="1.0")
        self.v_pat = {n: V(value="X") for n in range(1, 5)}
        self.v_pat_lvl = {n: V(value="1.0") for n in range(1, 5)}
        self.v_pw_src = V(value="1")
        self.v_pw_pol = V(value="Positive")
        self.v_pw_qual = V(value="Shorter than")
        self.v_pw_less = V(value="20")
        self.v_pw_greater = V(value="5")
        self.v_pw_level = V(value="1.0")
        self.v_holdoff = V(value="0")
        self.v_points = V(value="20000")
        self.v_rate = V(value=fmt_rate(4e9))
        self.v_pretrig = V(value="50")
        self.v_timeout = V(value="10")
        self.v_average = V(value="Off")
        # spectroscopy (analysis only; not part of presets)
        self.v_sp_sig, self.v_sp_ramp, self.v_sp_ref = V(value="1"), V(value="2"), V(value="None")
        self.v_sp_rising = tk.BooleanVar(value=True)
        self.v_sp_bg, self.v_sp_smooth, self.v_sp_thr = V(value="Polynomial"), V(value="5"), V(value="8")
        self.v_sp_cal, self.v_sp_mhz = V(value="Rb-87 F=2 → F′"), V(value="100")
        self.v_sp_rev = tk.BooleanVar(value=False)
        self.v_sp_off_info, self.v_sp_on_info = V(value="No folder loaded"), V(value="No folder loaded (optional)")
        self.v_sp_msg = V(value="")
        self.sp_dirs, self.sp_result = {"off": None, "on": None}, None
        self.v_base = V()
        self.v_template = V()
        self.v_run = V()
        self.v_batch = V()
        self.v_prefix = V()
        self.v_decimals = V()
        self.v_index = tk.BooleanVar(value=True)
        self.v_maxfiles = V()
        self.v_use_maxfiles = tk.BooleanVar(value=True)
        self.v_h, self.v_m, self.v_s = V(value="0"), V(value="30"), V(value="0")
        self.v_use_maxtime = tk.BooleanVar(value=False)
        self.v_window = V()
        self.v_filesize = V()
        self.v_total = V()
        self.v_coinc = tk.BooleanVar(value=False)
        self.v_c_start = V(value="3")
        self.v_c_stop = V(value="1")
        self.v_c_range = V(value="100")
        self.v_c_bin = V(value="0.5")
        self.v_c_center = V(value="0")
        self.v_c_window = V(value="1.5")
        self.v_c_falling = tk.BooleanVar(value=False)
        self.v_m_a = V(value="3")
        self.v_m_b = V(value="1")
        self.v_m_la = V(value="1.0")
        self.v_m_lb = V(value="1.0")
        self.v_m_points = V(value="2000")
        self.v_m_bin = V(value="0.5")
        self.v_m_window = V(value="1.5")
        self.v_m_roll = V(value="60")
        self.v_m_save = tk.BooleanVar(value=False)
        self.v_m_verdict = V(value="Not Running")
        self.v_m_detail = V(value="Start the monitor to see live coincidences.")
        self.v_status = V(value="Idle")
        self.v_theme = V(value=self.cfg["appearance"]["theme"])
        self.v_trig_test = V(value="")
        self.v_off = V(value="")

    # ------------------------------------------------------------ widget helpers
    def acc(self):
        """Accent as a (light, dark) pair: slightly deeper on white, slightly softer on dark."""
        return (shade(self.accent, 0.97), mix(self.accent, CARD[1], 0.07))

    def tip(self, w, text):
        if text:
            try:
                Tooltip(w, text, self.tip_font)
            except NotImplementedError:
                for b in getattr(w, "_buttons_dict", {}).values():
                    try:
                        Tooltip(b, text, self.tip_font)
                    except Exception:
                        pass
        return w

    def card(self, parent, title=None, subtitle=None, icon=None, right=None, pad=22, **grid):
        """Rounded card. Returns the body frame; `.outer` is the card itself, `.head_right` a header slot."""
        outer = ctk.CTkFrame(parent, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=R_CARD)
        if grid:
            outer.grid(**grid)
        inner = ctk.CTkFrame(outer, fg_color="transparent", corner_radius=0)
        inner.pack(fill="both", expand=True, padx=pad, pady=(pad - 2, pad))
        head_right = None
        if title:
            head = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
            head.pack(fill="x")
            tcol = ctk.CTkFrame(head, fg_color="transparent", corner_radius=0)
            tcol.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(tcol, text=tc(title), font=self.f_card, text_color=TEXT, anchor="w").pack(fill="x")
            if subtitle:
                sub = ctk.CTkLabel(tcol, text=subtitle, font=self.f_small, text_color=MUTED, anchor="w",
                                   justify="left", wraplength=420)
                sub.pack(fill="x", pady=(2, 0))   # fixed wrap: a width that follows the card never shrinks back
            head_right = ctk.CTkFrame(head, fg_color="transparent", width=1, height=1, corner_radius=0)
            head_right.pack(side="right", anchor="n")
        body = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        body.pack(fill="both", expand=True, pady=(16 if title else 0, 0))
        body.outer = outer
        body.head_right = head_right
        return body

    def panel(self, parent, **kw):
        return ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=R_PANEL, border_width=1,
                            border_color=PANEL_BORDER, **kw)

    def textbox(self, parent, lines=4, wrap="word"):
        """Read-only text area (plain Tk text inside a rounded panel; much faster than CTkTextbox)."""
        outer = self.panel(parent)
        t = tk.Text(outer, height=lines, wrap=wrap, bg=pick(PANEL), fg=pick(TEXT), relief="flat", bd=0,
                    highlightthickness=0, insertwidth=0, font=(self.fam_mono, -int(12 * self._dpi())),
                    selectbackground=pick(HOVER), padx=6, pady=4)
        t.pack(fill="both", expand=True, padx=int(6 * self._dpi()), pady=int(6 * self._dpi()))
        t.outer = outer
        self._texts.append(t)
        return t

    def entry(self, parent, var, width=120, **kw):
        return ctk.CTkEntry(parent, textvariable=var, width=width, height=34, corner_radius=R_FIELD, fg_color=FIELD,
                            border_color=FIELD_BORDER, border_width=1, text_color=TEXT, font=self.f_body, **kw)

    def option(self, parent, var, values, width=140, command=None):
        return ctk.CTkOptionMenu(parent, variable=var, values=values, width=width, height=34, corner_radius=R_FIELD,
                                 fg_color=FIELD, button_color=FIELD, button_hover_color=HOVER, text_color=TEXT,
                                 dropdown_fg_color=CARD, dropdown_hover_color=HOVER, dropdown_text_color=TEXT,
                                 font=self.f_body, dropdown_font=self.f_body, dynamic_resizing=False, command=command)

    def combo(self, parent, var, values, width=140, command=None):
        return ctk.CTkComboBox(parent, variable=var, values=values, width=width, height=34, corner_radius=R_FIELD,
                               fg_color=FIELD, border_color=FIELD_BORDER, button_color=FIELD,
                               button_hover_color=HOVER, text_color=TEXT, dropdown_fg_color=CARD,
                               dropdown_hover_color=HOVER, dropdown_text_color=TEXT, font=self.f_body,
                               dropdown_font=self.f_body, border_width=1, command=command)

    def switch(self, parent, text, var, command=None):
        w = ctk.CTkSwitch(parent, text=tc(text), variable=var, onvalue=True, offvalue=False, font=self.f_body,
                          **({} if text else {"width": 40}),
                          text_color=TEXT, fg_color=("#cdd4de", "#2b3341"), progress_color=self.acc(),
                          button_color=("#3f4a5c", "#e9ecf1"), button_hover_color=("#2f3846", "#ffffff"),
                          command=command, switch_width=38, switch_height=20)
        self._acc.append((w, "progress_color"))
        return w

    def seg(self, parent, var, values, command=None, width=None):
        # selection is shown with a raised neutral surface, not the accent (the accent is kept for actions)
        w = ctk.CTkSegmentedButton(parent, variable=var, values=values, command=command, height=34,
                                   corner_radius=R_FIELD, font=self.f_body, fg_color=FIELD,
                                   unselected_color=FIELD, unselected_hover_color=HOVER,
                                   selected_color=("#dfe5ee", "#2d3747"), selected_hover_color=("#d5dce7", "#354052"),
                                   text_color=TEXT)
        if width:
            w.configure(width=width)
        return w

    def button(self, parent, text, command, kind="secondary", width=None, image=None, height=36):
        kw = dict(text=tc(text), command=command, height=height, corner_radius=R_FIELD + 1, font=self.f_bold,
                  image=image)
        if width:
            kw["width"] = width
        if kind == "primary":
            b = ctk.CTkButton(parent, fg_color=self.acc(), hover_color=shade(self.accent, 0.88),
                              text_color=ink_on(self.accent), **kw)
            self._acc.append((b, "primary"))
        elif kind == "danger":
            b = ctk.CTkButton(parent, fg_color=DANGER, hover_color=shade(DANGER, 0.85), text_color="#ffffff", **kw)
        elif kind == "ghost":
            b = ctk.CTkButton(parent, fg_color="transparent", hover_color=HOVER, text_color=MUTED, **kw)
        else:
            b = ctk.CTkButton(parent, fg_color=FIELD, hover_color=HOVER, text_color=TEXT, border_width=1,
                              border_color=FIELD_BORDER, **kw)
        return b

    def label(self, parent, text="", muted=False, var=None, font=None, **kw):
        return ctk.CTkLabel(parent, text=text, textvariable=var, font=font or self.f_body,
                            text_color=MUTED if muted else TEXT, anchor="w", justify="left", **kw)

    def caption(self, parent, text):
        """Field label: Title Case, medium weight, muted."""
        return ctk.CTkLabel(parent, text=tc(text), font=self.f_label, text_color=MUTED, anchor="w")

    def section(self, parent, text):
        """Small section heading (sidebar groups)."""
        return ctk.CTkLabel(parent, text=tc(text), font=self.f_tiny, text_color=SUBTLE, anchor="w")

    def field(self, parent, text, widget_fn, tip=None):
        """Stacked label-over-input block."""
        f = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
        lab = self.caption(f, text)
        lab.pack(anchor="w", pady=(0, 5))
        w = widget_fn(f)
        w.pack(anchor="w", fill="x")
        self.tip(lab, tip)
        self.tip(w, tip)
        return f

    def frow(self, parent, r, text, widget, tip=None, pady=6):
        """Label above its input, stacked in a grid (two grid rows per field)."""
        lab = self.caption(parent, text)
        lab.grid(row=2 * r, column=0, sticky="w", pady=(0 if r == 0 else 12, 5))
        widget.grid(row=2 * r + 1, column=0, sticky="w")
        self.tip(lab, tip)
        self.tip(widget, tip)
        return widget

    def icon_img(self, name, active=False, accent=False, size=18, color=None):
        key = (name, bool(active or accent), size, color, self.accent)
        cache = self.__dict__.setdefault("_icon_cache", {})
        if key not in cache:
            cache[key] = self._make_icon(name, active, accent, size, color)
        return cache[key]

    def _make_icon(self, name, active=False, accent=False, size=18, color=None):
        fn = icons.ICONS[name]
        if color:
            return ctk.CTkImage(light_image=fn(color, size * 2), dark_image=fn(color, size * 2), size=(size, size))
        if active or accent:
            c = self.accent
            return ctk.CTkImage(light_image=fn(shade(c, 0.72), size * 2), dark_image=fn(c, size * 2), size=(size, size))
        return ctk.CTkImage(light_image=fn(MUTED[0], size * 2), dark_image=fn(MUTED[1], size * 2), size=(size, size))

    def figure(self, parent, h=4.0, fixed=False):
        _m, Figure, FigureCanvasTkAgg = mpl()
        fig = Figure(figsize=(6, h), dpi=100)
        fig.set_facecolor(pick(CARD))
        canvas = FigureCanvasTkAgg(fig, master=parent)
        w = canvas.get_tk_widget()
        w.configure(highlightthickness=0, borderwidth=0, bg=pick(CARD))
        if fixed:                       # inside scrollable pages: fixed height avoids a resize feedback loop
            w.configure(height=int(h * 100), width=300)
            w.pack(fill="x")
        else:
            w.pack(fill="both", expand=True)
        # Redraw the plot once the window has stopped changing size, not on every intermediate size.
        state = {"job": None, "event": None}

        def on_configure(event):
            state["event"] = event
            if state["job"] is not None:
                w.after_cancel(state["job"])

            def go():
                state["job"] = None
                try:
                    canvas.resize(state["event"])
                    # the plot resizing itself raised its requested size; ask for little again so the
                    # page can still shrink (otherwise a plot never gets narrower after the window grew)
                    w.configure(width=300, **({"height": int(h * 100)} if fixed else {"height": 120}))
                except Exception:
                    pass
            state["job"] = w.after(140, go)
        w.bind("<Configure>", on_configure)
        return fig, canvas

    def _figs(self):
        return [getattr(self, n) for n in ("fig_run", "fig_ana", "fig_sing", "fig_mon", "fig_trig", "fig_spec")
                if hasattr(self, n)]

    def _dpi(self):
        try:
            return ctk.ScalingTracker.get_widget_scaling(self)
        except Exception:
            return 1.0

    def tk_canvas(self, parent, height):
        c = tk.Canvas(parent, height=int(height * self._dpi()), highlightthickness=0, borderwidth=0, bg=pick(CARD))
        return c

    # ------------------------------------------------------------ layout
    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        sb = ctk.CTkFrame(self, fg_color=SIDEBAR, corner_radius=0, width=244)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)
        sb.pack_propagate(False)
        ctk.CTkFrame(self, fg_color=BORDER, width=1, corner_radius=0).grid(row=0, column=0, sticky="nse")
        brand = ctk.CTkFrame(sb, fg_color="transparent", corner_radius=0)
        brand.pack(fill="x", padx=22, pady=(24, 28))
        img = self._logo(38)
        if img:
            ctk.CTkLabel(brand, image=img, text="").pack(side="left")
        bt = ctk.CTkFrame(brand, fg_color="transparent", corner_radius=0)
        bt.pack(side="left", padx=12)
        ctk.CTkLabel(bt, text="InfiniiVision-DAQ", font=self.f_brand, text_color=TEXT, anchor="w").pack(anchor="w")
        ctk.CTkLabel(bt, text=f"Version {__version__}", font=self.f_small, text_color=SUBTLE,
                     anchor="w").pack(anchor="w")

        self.pages, self.nav, self.nav_bar = {}, {}, {}
        self.page_meta = [
            ("instrument", "Instrument", "Connect to the oscilloscope and set up each channel."),
            ("trigger", "Trigger", "Choose the event that starts every capture."),
            ("acquisition", "Acquisition & Files", "Record length, where files are saved, and when to stop."),
            ("run", "Run", "Watch files arrive while the collection runs."),
            ("coincidence", "Coincidence & g²", "Time differences between two channels, histogrammed and normalized."),
            ("monitor", "Live Monitor", "A hardware AND trigger shows coincidences live, for alignment."),
            ("spectroscopy", "Rubidium Spectroscopy", "Rb D2 hyperfine lines from averaged laser sweeps, field off "
                                                      "and on."),
            ("settings", "Settings", "Appearance, presets and version information."),
        ]
        self.section(sb, "Collect").pack(fill="x", padx=28, pady=(0, 6))
        for key, title, _sub in self.page_meta:
            if key == "coincidence":
                self.section(sb, "Analyze").pack(fill="x", padx=28, pady=(20, 6))
            if key == "settings":
                ctk.CTkFrame(sb, fg_color="transparent", height=1, corner_radius=0).pack(fill="both", expand=True)
            row = ctk.CTkFrame(sb, fg_color="transparent", corner_radius=0)
            row.pack(fill="x", padx=(10, 14), pady=1)
            bar = ctk.CTkFrame(row, fg_color="transparent", width=3, height=22, corner_radius=2)
            bar.pack(side="left", padx=(0, 7))
            b = ctk.CTkButton(row, text=f"  {title}", anchor="w", height=40, corner_radius=R_FIELD, font=self.f_body,
                              fg_color="transparent", hover_color=HOVER, text_color=MUTED,
                              image=self.icon_img(key), compound="left", command=lambda k=key: self.show_page(k))
            b.pack(side="left", fill="x", expand=True)
            self.nav[key], self.nav_bar[key] = b, bar
        chip = self.panel(sb)
        chip.pack(fill="x", padx=16, pady=(12, 18))
        r = ctk.CTkFrame(chip, fg_color="transparent", corner_radius=0)
        r.pack(fill="x", padx=14, pady=(12, 0))
        self.conn_dot = ctk.CTkFrame(r, width=9, height=9, corner_radius=5, fg_color=SUBTLE)
        self.conn_dot.pack(side="left")
        self.conn_title = ctk.CTkLabel(r, text="Not Connected", font=self.f_bold, text_color=TEXT, anchor="w")
        self.conn_title.pack(side="left", padx=8)
        self.conn_sub = ctk.CTkLabel(chip, text="Connect on the Instrument page", font=self.f_small,
                                     text_color=MUTED, anchor="w", justify="left", wraplength=190)
        self.conn_sub.pack(fill="x", padx=14, pady=(2, 12))

        main = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(main, fg_color="transparent", corner_radius=0)
        head.grid(row=0, column=0, sticky="ew", padx=36, pady=(26, 18))
        head.grid_columnconfigure(0, weight=1)
        self.h_title = ctk.CTkLabel(head, text="", font=self.f_title, text_color=TEXT, anchor="w")
        self.h_title.grid(row=0, column=0, sticky="w")
        self.h_sub = ctk.CTkLabel(head, text="", font=self.f_body, text_color=MUTED, anchor="w")
        self.h_sub.grid(row=1, column=0, sticky="w", pady=(3, 0))
        ctl = ctk.CTkFrame(head, fg_color="transparent", corner_radius=0)
        ctl.grid(row=0, column=1, rowspan=2, sticky="e")
        self.status_chip = ctk.CTkFrame(ctl, fg_color=CARD, corner_radius=19, border_width=1, border_color=BORDER,
                                        height=38)
        self.status_chip.pack(side="left", padx=(0, 14))
        self.status_dot = ctk.CTkFrame(self.status_chip, width=8, height=8, corner_radius=4, fg_color=SUBTLE)
        self.status_dot.pack(side="left", padx=(14, 8), pady=14)
        self.status_lbl = ctk.CTkLabel(self.status_chip, textvariable=self.v_status, font=self.f_small, text_color=MUTED)
        self.status_lbl.pack(side="left", padx=(0, 16))
        # Start and Stop share one slot, so the destructive action never sits next to the main one
        self.run_slot = ctk.CTkFrame(ctl, fg_color="transparent", corner_radius=0)
        self.run_slot.pack(side="left")
        self.btn_start = self.button(self.run_slot, "Start collection", self.start_run, "primary", width=164, height=40)
        self.btn_stop = self.button(self.run_slot, "Stop collection", self.stop_run, "danger", width=164, height=40)
        self.tip(self.btn_start, "Apply all settings, connect if needed, and start saving files.  (F5)")
        self.tip(self.btn_stop, "Stop after the captures already taken are written to disk.  (Shift+F5)")

        host = ctk.CTkFrame(main, fg_color="transparent", corner_radius=0)
        host.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 22))
        host.grid_columnconfigure(0, weight=1)
        host.grid_rowconfigure(0, weight=1)
        self.page_host = host
        self._builders = {"instrument": self._page_instrument, "trigger": self._page_trigger,
                          "acquisition": self._page_acquisition, "run": self._page_run,
                          "coincidence": self._page_coincidence, "monitor": self._page_monitor,
                          "spectroscopy": self._page_spectroscopy,
                          "settings": self._page_settings}
        self._built = set()
        # While the window is being resized, only the visible page follows; hidden pages are taken out
        # of the layout and put back one at a time once resizing has stopped.
        self._parked, self._host_size, self._unpark_job, self._resize_job = set(), None, None, None
        host.bind("<Configure>", self._on_host_resize, add="+")
        self._ensure_page("instrument")
        self.set_running(False)

    def _ensure_page(self, key):
        """Pages are built the first time they are needed (or quietly in the background after start-up)."""
        if key in self._built:
            return self.pages[key]
        if key in {"instrument", "trigger", "acquisition", "settings"}:
            f = ScrollArea(self, self.page_host).inner
        else:
            f = ctk.CTkFrame(self.page_host, fg_color="transparent", corner_radius=0)
        f.grid(row=0, column=0, sticky="nsew")
        getattr(f, "_parent_frame", f).lower()
        self.pages[key] = f
        self._built.add(key)
        self._builders[key](f)
        self._after_build(key)
        return f

    def _after_build(self, key):
        """Bring a freshly built page in line with the current settings and theme."""
        if key == "trigger":
            self.show_trigger_frame()
        elif key == "acquisition":
            self.update_derived()
        elif key == "instrument":
            self._channels_changed()
        elif key == "run":
            self._style_mpl()
            self._placeholder(self.fig_run, "Turn on the coincidence histogram\non the Coincidence page to see it here")
            self._scope_placeholder()
        elif key == "coincidence":
            self._style_mpl()
            self._placeholder(self.fig_ana, "No histogram yet.\nAnalyze a saved folder, or build it live during a collection.")
            self._placeholder(self.fig_sing, "Singles rates appear here")
            if self.offline_acc is not None:
                self.draw_analysis(self.offline_acc, self.offline_names)
        elif key == "monitor":
            self._style_mpl()
            self._placeholder(self.fig_mon, "Start the monitor to see the delay histogram")
        elif key == "spectroscopy":
            self._style_mpl()
            self._placeholder(self.fig_spec, "Load a field-off folder of laser sweeps, then press Analyze")
        elif key == "settings":
            self._mark_theme_tiles()

    def _on_host_resize(self, e):
        size = (e.width, e.height)
        if size == self._host_size:
            return
        first = self._host_size is None
        self._host_size = size
        if first:
            return
        _DEFER["on"] = True                 # redraw widgets once, after the resize has finished
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(160, self._resize_done)
        cur = getattr(self, "current_page", None)
        for k, pg in self.pages.items():
            if k != cur and k not in self._parked:
                pg.grid_remove()
                self._parked.add(k)
        if self._unpark_job:
            self.after_cancel(self._unpark_job)
        self._unpark_job = self.after(700, self._unpark_next)

    def _wheel_router(self, e):
        """Send mouse-wheel scrolling to the scroll area under the pointer."""
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        outers = {str(sa.outer): sa for sa in self._scroll_areas}
        while w is not None:
            sa = outers.get(str(w))
            if sa is not None:
                sa._wheel(e)
                return
            w = getattr(w, "master", None)

    def _on_root_configure(self, e):
        if e.widget is not self:
            return
        size = (e.width, e.height)
        if size == self._win_size:
            return
        old = self._win_size
        self._win_size = size
        if old is None:
            return
        big = abs(size[0] - old[0]) > 0.15 * old[0] or abs(size[1] - old[1]) > 0.15 * old[1]
        cur = getattr(self, "current_page", None)
        if big and cur and cur not in self._parked:
            # maximize / restore: take the page away and draw it once at its new size, instead of
            # showing half-redrawn widgets while the window jumps
            self.pages[cur].grid_remove()
            self._parked.add(cur)
            self._hidden_cur = cur
        if big:
            self._cover_on()
        _DEFER["on"] = True
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(220 if big else 160, self._resize_done)

    def _resize_done(self):
        self._resize_job = None
        _flush_deferred()
        cur = getattr(self, "_hidden_cur", None)
        if cur:
            self._hidden_cur = None
            self._parked.discard(cur)
            if cur == self.current_page:
                self.pages[cur].grid(row=0, column=0, sticky="nsew")
                pg = self.pages[cur]
                getattr(pg, "_parent_frame", pg).tkraise()
        if getattr(self, "_covered", False):
            self.update_idletasks()
            self.after(60, self._cover_off)

    def _responsive(self, page, flow):
        """Side-by-side cards when the page is wide enough for them, stacked when it is not."""
        host = getattr(page, "_parent_frame", page)
        state = {"narrow": False, "need": 0}

        def apply(_e=None):
            width = host.winfo_width()
            if width < 50:
                return
            if not state["narrow"]:
                state["need"] = page.winfo_reqwidth()      # what the wide layout needs
            narrow = width < state["need"] - 2
            if narrow != state["narrow"]:
                state["narrow"] = narrow
                for w, wide_kw, narrow_kw in flow:
                    w.grid_configure(**(narrow_kw if narrow else wide_kw))
        host.bind("<Configure>", apply, add="+")
        page.bind("<Configure>", apply, add="+")      # the content finished building or changed size

    def _reflow_channels(self, width):
        """Four channel cards side by side when they fit, otherwise two rows of two (nothing cut off)."""
        if not self._ch_outers:
            return
        need = 4 * (max(o.winfo_reqwidth() for o in self._ch_outers) + 16) + 24
        cols = 4 if width >= need else 2
        stack = width < self._inst_panel.winfo_reqwidth() + 520     # info box and address row side by side?
        if stack != self._inst_stacked:
            self._inst_stacked = stack
            if stack:
                self._inst_body.grid_columnconfigure(0, minsize=0)
                self._inst_panel.grid_configure(row=0, column=0, columnspan=2, padx=0)
                self._inst_right.grid_configure(row=1, column=0, columnspan=2, pady=(14, 0))
            else:
                k = ctk.ScalingTracker.get_widget_scaling(self)
                self._inst_body.grid_columnconfigure(0, minsize=int(380 * k))
                self._inst_panel.grid_configure(row=0, column=0, columnspan=1, padx=(0, 24))
                self._inst_right.grid_configure(row=0, column=1, columnspan=1, pady=0)
        if cols == self._ch_cols:
            return
        self._ch_cols = cols
        for i, o in enumerate(self._ch_outers):
            if cols == 4:
                o.grid_configure(row=1, column=i, columnspan=1)
            else:
                o.grid_configure(row=1 + i // 2, column=(i % 2) * 2, columnspan=2)

    def _cover_on(self):
        """Hide the window's content behind one plain panel while it jumps in size, so the user
        sees a clean switch instead of widgets redrawing piece by piece."""
        c = getattr(self, "_cover", None)
        if c is None:
            c = self._cover = tk.Frame(self, bd=0, highlightthickness=0)
        try:
            c.configure(bg=self._apply_appearance_mode(self.cget("fg_color")))
        except Exception:
            pass
        c.place(x=0, y=0, relwidth=1, relheight=1)
        c.lift()
        if not getattr(self, "_covered", False):
            self._cover_t0 = time.monotonic()
        self._covered = True

    def _cover_off(self):
        if self._resize_job:                # still resizing: wait for the next pass
            return
        quiet = time.monotonic() - _DEFER["last"]
        if quiet < 0.15 and time.monotonic() - self._cover_t0 < 4.0:
            self.after(60, self._cover_off)  # widgets are still redrawing at the new size
            return
        self._covered = False
        self._cover.place_forget()

    def _unpark_next(self):
        self._unpark_job = None
        cur = getattr(self, "current_page", None)
        todo = [k for k in self._parked if k != cur]
        if not todo:
            return
        k = todo[0]
        self._parked.discard(k)
        pg = self.pages[k]
        pg.grid(row=0, column=0, sticky="nsew")
        getattr(pg, "_parent_frame", pg).lower()
        self._unpark_job = self.after(250, self._unpark_next)

    def _build_next_page(self):
        for key, _t, _s in self.page_meta:
            if key not in self._built:
                if _MPL is None and key in ("run", "coincidence", "monitor", "trigger", "spectroscopy"):
                    self.after(200, self._build_next_page)      # wait for the matplotlib preload
                    return
                self._ensure_page(key)
                self.after(250, self._build_next_page)
                return

    def set_running(self, running):
        for b in (self.btn_start, self.btn_stop):
            b.pack_forget()
        (self.btn_stop if running else self.btn_start).pack()

    def show_page(self, key):
        self._ensure_page(key)
        for k, b in self.nav.items():
            on = k == key
            b.configure(fg_color=ACTIVE if on else "transparent", text_color=TEXT if on else MUTED,
                        image=self.icon_img(k, on), font=self.f_bold if on else self.f_body)
            self.nav_bar[k].configure(fg_color=self.acc() if on else "transparent")
        page = self.pages[key]
        if key in self._parked:
            self._parked.discard(key)
            page.grid(row=0, column=0, sticky="nsew")
        getattr(page, "_parent_frame", page).tkraise()
        title, sub = next((t, s) for k, t, s in self.page_meta if k == key)
        self.h_title.configure(text=title)
        self.h_sub.configure(text=sub)
        self.current_page = key

    # ------------------------------------------------------------ Instrument
    def _page_instrument(self, p):
        p.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="ch")
        c = self.card(p, "Oscilloscope", "USB scopes are found automatically. For a networked scope, type its "
                      "IP address. USB needs Keysight IO Libraries Suite or NI-VISA.",
                      row=0, column=0, columnspan=4, sticky="ew", padx=8, pady=(4, PAD))
        body = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        body.pack(fill="x")
        body.grid_columnconfigure(1, weight=1)
        # instrument summary panel
        panel = self.panel(body)
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 24))
        try:   # a fixed width keeps the address row and buttons in place when the scope's name appears
            k = ctk.ScalingTracker.get_widget_scaling(self)
        except Exception:
            k = 1.0
        body.grid_columnconfigure(0, minsize=int(380 * k))
        self.inst_icon = ctk.CTkLabel(panel, text="", width=56, height=56, corner_radius=R_FIELD, fg_color=CARD,
                                      image=self.icon_img("instrument", color=pick(SUBTLE), size=30))
        self.inst_icon.grid(row=0, column=0, rowspan=2, padx=16, pady=16)
        self.inst_model = ctk.CTkLabel(panel, text="Not Connected", font=self.f_big, text_color=TEXT, anchor="w")
        self.inst_model.grid(row=0, column=1, sticky="sw", padx=(0, 24), pady=(16, 0))
        self.inst_detail = ctk.CTkLabel(panel, text="Model, serial and firmware appear here", font=self.f_small,
                                        text_color=MUTED, anchor="w", justify="left")
        self.inst_detail.grid(row=1, column=1, sticky="nw", padx=(0, 24), pady=(0, 16))
        right = ctk.CTkFrame(body, fg_color="transparent", corner_radius=0)
        right.grid(row=0, column=1, sticky="ew")
        self._inst_body, self._inst_panel, self._inst_right, self._inst_stacked = body, panel, right, False
        self.caption(right, "VISA address").pack(anchor="w", pady=(0, 4))
        r = ctk.CTkFrame(right, fg_color="transparent", corner_radius=0)
        r.pack(fill="x")
        # buttons first on the right, the address box takes the rest: everything fits at any window width
        self.btn_connect = self.button(r, "Connect", self.toggle_connect, width=124)
        self.btn_connect.pack(side="right")
        self.tip(self.button(r, "Find scopes", self.scan_resources, width=110),
                 "List the instruments VISA can see.").pack(side="right", padx=8)
        self.cb_res = self.combo(r, self.v_resource, ["auto"], width=150)
        self.cb_res.pack(side="left", fill="x", expand=True)
        self.tip(self.cb_res, "'auto' finds a Keysight or Agilent scope on USB.")
        self.tip(self.switch(right, "Simulation mode (built-in virtual scope)", self.v_simulate),
                 "A virtual scope with photon-counter-like pulses and a correlated pair signal. Use it to "
                 "try every feature without hardware.").pack(anchor="w", pady=(12, 0))

        self.ch_cards = {}
        self._ch_outers, self._ch_cols = [], 4
        host = getattr(p, "_parent_frame", p)
        host.bind("<Configure>", lambda e: self._reflow_channels(host.winfo_width()), add="+")
        p.bind("<Configure>", lambda e: self._reflow_channels(host.winfo_width()), add="+")
        for i, cv in enumerate(self.ch_vars):
            n = cv["number"]
            col = CH_COLORS[n]
            outer = ctk.CTkFrame(p, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=R_CARD)
            outer.grid(row=1, column=i, sticky="nsew", padx=8, pady=(0, PAD))
            self._ch_outers.append(outer)
            inner = ctk.CTkFrame(outer, fg_color="transparent", corner_radius=0)
            inner.pack(fill="both", expand=True, padx=20, pady=(18, 20))
            hd = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
            hd.pack(fill="x")
            ctk.CTkLabel(hd, text=str(n), width=28, height=28, corner_radius=R_FIELD, fg_color=col,
                         text_color=ink_on(col), font=self.f_bold).pack(side="left")
            ctk.CTkLabel(hd, text=f"Channel {n}", font=self.f_card, text_color=TEXT).pack(side="left", padx=10)
            sw = self.switch(hd, "", cv["enabled"], command=self._channels_changed)
            sw.pack(side="right")
            self.tip(sw, "Record and save this channel.")
            self.field(inner, "Name in Files & Plots", lambda f, v=cv["name"]: self.entry(f, v, 160),
                       "Column heading in the CSV files and label in plots.").pack(fill="x", pady=(14, 0))
            two = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
            two.pack(fill="x", pady=(10, 0))
            two.grid_columnconfigure((0, 1), weight=1, uniform="x")
            self.field(two, "Volts/Div", lambda f, v=cv["scale"]: self.entry(f, v, 70), "Vertical scale.").grid(
                row=0, column=0, sticky="ew", padx=(0, 6))
            self.field(two, "Offset (V)", lambda f, v=cv["offset"]: self.entry(f, v, 70),
                       "1.5 V with 0.5 V/div centers a 0 to 3 V pulse.").grid(row=0, column=1, sticky="ew", padx=(6, 0))
            self.field(inner, "Input impedance", lambda f, v=cv["impedance"]: self.seg(f, v, list(IMPEDANCES)),
                       "50 Ω for detector or TTL outputs on coax. 1 MΩ for probes.").pack(fill="x", pady=(10, 0))
            self.field(inner, "Coupling", lambda f, v=cv["coupling"]: self.seg(f, v, ["DC", "AC"])).pack(fill="x", pady=(10, 0))
            self.field(inner, "Edge threshold (V)", lambda f, v=cv["threshold"]: self.entry(f, v, 70),
                       "The voltage used to find pulse edges for counting and analysis.").pack(fill="x", pady=(10, 0))
            self.switch(inner, "20 MHz bandwidth limit", cv["bw_limit"]).pack(anchor="w", pady=(14, 0))
            self.ch_cards[n] = outer
        note = ctk.CTkFrame(p, fg_color="transparent", corner_radius=0)
        note.grid(row=2, column=0, columnspan=4, sticky="ew", padx=10)
        self.lbl_rate_note = self.label(note, "", muted=True, font=self.f_small, wraplength=900)
        self.lbl_rate_note.pack(fill="x")

    def _channels_changed(self):
        for cv in self.ch_vars:
            n = cv["number"]
            on = bool(cv["enabled"].get())
            self.ch_cards[n].configure(border_color=mix(CH_COLORS[n], pick(CARD), 0.45) if on else BORDER,
                                       border_width=2 if on else 1)
        self.update_derived()

    # ------------------------------------------------------------ Trigger
    def _page_trigger(self, p):
        p.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="t")
        self.trig_cards = {}
        top = ctk.CTkFrame(p, fg_color="transparent", corner_radius=0)      # own grid, so the four cards stay equal
        top.grid(row=0, column=0, columnspan=4, sticky="ew")
        top.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="tt")
        flow = []      # (widget, wide grid, narrow grid): stacks the cards when the window is narrow
        for i, t in enumerate(TRIG_TYPES):
            outer = ctk.CTkFrame(top, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=R_CARD,
                                 cursor="hand2")
            outer.grid(row=0, column=i, sticky="nsew", padx=8, pady=(4, PAD))
            flow.append((outer, dict(row=0, column=i, columnspan=1), dict(row=i // 2, column=(i % 2) * 2, columnspan=2)))
            art = ctk.CTkLabel(outer, text="", height=92)
            art.pack(fill="x", padx=14, pady=(14, 4))
            tl = ctk.CTkLabel(outer, text=tc(t), font=self.f_card, text_color=TEXT, anchor="w")
            tl.pack(fill="x", padx=18)
            dl = ctk.CTkLabel(outer, text=TRIG_DESC[t], font=self.f_small, text_color=MUTED, anchor="w",
                              justify="left", wraplength=200)
            dl.pack(fill="x", padx=18, pady=(2, 16))
            for w in (outer, art, tl, dl):
                w.bind("<Button-1>", lambda e, tt=t: self.select_trigger(tt))
            self.trig_cards[t] = (outer, art, dl)

        c = self.card(p, "Trigger settings", icon="trigger", row=1, column=0, columnspan=2, sticky="nsew",
                      padx=8, pady=(0, PAD))
        self.trig_settings = c
        flow.append((c.outer, dict(row=1, column=0, columnspan=2), dict(row=1, column=0, columnspan=4)))
        self.trig_frames = {}
        chs = ["1", "2", "3", "4"]
        e = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        self.frow(e, 0, "Source channel", self.seg(e, self.v_edge_src, chs, command=lambda v: self.draw_trigger_preview()))
        self.frow(e, 1, "Slope", self.seg(e, self.v_edge_slope, list(SLOPES), command=lambda v: self.draw_trigger_preview()))
        self.frow(e, 2, "Level (V)", self.entry(e, self.v_edge_level, 100),
                  "Set it above any reflections or ringing on the cable, so the scope fires only on real pulses.")
        self.trig_frames["Edge"] = e
        pf = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        for n in range(1, 5):
            ctk.CTkLabel(pf, text=f"CH{n}", width=50, height=30, corner_radius=8, fg_color=CH_COLORS[n],
                         text_color=ink_on(CH_COLORS[n]), font=self.f_bold).grid(row=n, column=0, sticky="w", padx=(0, 14), pady=5)
            s = self.seg(pf, self.v_pat[n], ["H", "L", "X"], command=lambda v: self.draw_trigger_preview())
            s.grid(row=n, column=1, sticky="w")
            self.tip(s, "H = high, L = low, X = don't care.")
            self.entry(pf, self.v_pat_lvl[n], 80).grid(row=n, column=2, sticky="w", padx=14)
        self.caption(pf, "Channel").grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.caption(pf, "Must be").grid(row=0, column=1, sticky="w", pady=(0, 4))
        self.caption(pf, "Threshold (V)").grid(row=0, column=2, sticky="w", padx=14, pady=(0, 4))
        self.trig_frames["Pattern"] = pf
        w = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        self.frow(w, 0, "Source channel", self.seg(w, self.v_pw_src, chs, command=lambda v: self.draw_trigger_preview()))
        self.frow(w, 1, "Polarity", self.seg(w, self.v_pw_pol, list(POLARITIES)))
        self.frow(w, 2, "Condition", self.seg(w, self.v_pw_qual, list(QUALIFIERS), command=lambda v: self.draw_trigger_preview()))
        nums = ctk.CTkFrame(w, fg_color="transparent", corner_radius=0)
        nums.grid(row=6, column=0, sticky="w", pady=(12, 0))
        for j, (cap, var, tp) in enumerate((("Shorter than (ns)", self.v_pw_less, "Upper width limit."),
                                            ("Longer than (ns)", self.v_pw_greater, "Lower width limit."),
                                            ("Level (V)", self.v_pw_level, ""))):
            self.field(nums, cap, lambda f, v=var: self.entry(f, v, 110), tp).grid(row=0, column=j, padx=(0, 14))
        self.trig_frames["Pulse width"] = w
        fr = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        self.label(fr, "The scope records continuously; no condition is needed. Records are not aligned to an "
                       "event, so this suits background, noise and rate measurements.", muted=True,
                   wraplength=440).pack(anchor="w")
        self.trig_frames["Free-run"] = fr

        c = self.card(p, "Preview", "What the scope waits for before each capture.", row=1, column=2, columnspan=2,
                      sticky="nsew", padx=8, pady=(0, PAD))
        self.fig_trig, self.canvas_trig = self.figure(c, 2.3, fixed=True)
        flow.append((c.outer, dict(row=1, column=2, columnspan=2), dict(row=2, column=0, columnspan=4)))

        c = self.card(p, "Options", row=2, column=0, columnspan=4, sticky="ew", padx=8, pady=(0, PAD))
        flow.append((c.outer, dict(row=2), dict(row=3)))
        self._responsive(p, flow)
        r = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        r.pack(fill="x")
        self.tip(self.switch(r, "Auto sweep (capture without a trigger)", self.v_sweep_auto),
                 "Captures even when no trigger arrives. Leave off so every saved file contains a real trigger event.").pack(side="left", anchor="s", pady=(0, 6))
        hb = ctk.CTkFrame(r, fg_color="transparent", corner_radius=0)
        hb.pack(side="left", padx=48)
        self.field(hb, "Holdoff (ns)", lambda f: self.entry(f, self.v_holdoff, 100),
                   "Minimum time between triggers. 0 uses the scope's minimum.").pack()
        tb = self.panel(c)
        tb.pack(fill="x", pady=(18, 0))
        self.tip(self.button(tb, "Test trigger", self.test_trigger, width=130),
                 "Applies every setting and takes 10 captures without saving them.").pack(side="left", padx=12, pady=12)
        self.label(tb, var=self.v_trig_test, muted=True, font=self.f_small, wraplength=380).pack(side="left", padx=4)
        if not self.v_trig_test.get():
            self.v_trig_test.set("Takes 10 captures with the current settings and reports how many arrived.")
        for v in (self.v_edge_level, self.v_pw_less, self.v_pw_greater):
            v.trace_add("write", lambda *a: self.after_idle(self.draw_trigger_preview))

    def select_trigger(self, t):
        self.v_trig_type.set(t)
        self.show_trigger_frame()

    def show_trigger_frame(self):
        if "trigger" not in getattr(self, "_built", ()):
            return
        t = self.v_trig_type.get()
        for fr in self.trig_frames.values():
            fr.pack_forget()
        if t in self.trig_frames:
            self.trig_frames[t].pack(anchor="w", fill="x")
        for name, (outer, art, dl) in self.trig_cards.items():
            on = name == t
            outer.configure(border_color=MUTED if on else BORDER, border_width=2 if on else 1,
                            fg_color=ACTIVE if on else CARD)
            img = graphics.trigger_art(name, pick(TEXT) if on else pick(MUTED), pick(SUBTLE),
                                       self.accent if on else pick(SUBTLE))
            art.configure(image=ctk.CTkImage(light_image=img, dark_image=img, size=(220, 92)))
        self.draw_trigger_preview()

    def draw_trigger_preview(self):
        if not hasattr(self, "fig_trig"):
            return
        self._style_mpl()
        fig = self.fig_trig
        fig.clear()
        ax = fig.add_subplot(111)
        t = np.linspace(0, 100, 1000)
        kind = self.v_trig_type.get()
        mu, fg, a2 = pick(MUTED), pick(TEXT), self.accent

        def pulse(t0, w, amp=2.2):
            return amp / (1 + np.exp(-(t - t0) * 3)) - amp / (1 + np.exp(-(t - t0 - w) * 3))
        try:
            if kind == "Edge":
                ch = int(self.v_edge_src.get())
                lvl = float(self.v_edge_level.get())
                y = pulse(22, 14) + pulse(55, 14) + 0.03 * np.sin(t * 3)
                if self.v_edge_slope.get() == "Falling":
                    tx = 69
                else:
                    tx = 55
                ax.plot(t, y, color=CH_COLORS[ch], lw=2)
                ax.axhline(lvl, color=a2, lw=1.2, ls="--")
                ax.axvline(tx, color=mu, lw=1)
                ax.plot([tx], [lvl], "o", color=a2, ms=7)
                ax.text(tx + 1.5, lvl + 0.12, f"Triggers at {lvl:g} V", color=fg, fontsize=8)
                ax.set_ylim(-0.4, 2.8)
                ax.set_yticks([])
            elif kind == "Pattern":
                chans = [n for n in range(1, 5) if self.v_pat[n].get() in ("H", "L")]
                shown = chans or [1]
                for k, n in enumerate(shown):
                    st = self.v_pat[n].get()
                    base = k * 3
                    y = base + (pulse(30 + 6 * k, 30) if st == "H" else 2.2 - pulse(30 + 6 * k, 30))
                    ax.plot(t, y, color=CH_COLORS[n], lw=2)
                    ax.text(1, base + 2.5, f"CH{n} = {st}", color=fg, fontsize=8)
                ax.axvspan(30 + 6 * (len(shown) - 1), 60, color=a2, alpha=0.18, lw=0)
                ax.text(30 + 6 * (len(shown) - 1) + 1, -0.9, "Fires here", color=fg, fontsize=8)
                ax.set_ylim(-1.3, 3 * len(shown))
                ax.set_yticks([])
            elif kind == "Pulse width":
                q = self.v_pw_qual.get()
                y = pulse(15, 6) + pulse(45, 22) + pulse(80, 10)
                ax.plot(t, y, color=CH_COLORS[int(self.v_pw_src.get())], lw=2)
                lo, hi = float(self.v_pw_greater.get()), float(self.v_pw_less.get())
                ax.set_ylim(-0.4, 3.2)
                ax.set_yticks([])
                ax.text(1, 2.85, {"Shorter than": f"Fires on pulses shorter than {hi:g} ns",
                                  "Longer than": f"Fires on pulses longer than {lo:g} ns",
                                  "Between": f"Fires on pulses {lo:g} to {hi:g} ns wide"}[q], color=fg, fontsize=8)
                for x0, w in ((15, 6), (45, 22), (80, 10)):
                    ax.annotate("", xy=(x0, 2.45), xytext=(x0 + w, 2.45),
                                arrowprops=dict(arrowstyle="<->", color=mu, lw=1))
            else:
                rng = np.random.default_rng(3)
                y = np.zeros_like(t)
                for x0 in rng.uniform(0, 95, 6):
                    y += pulse(x0, 4)
                ax.plot(t, y, color=pick(MUTED), lw=2)
                for x in (33, 66):
                    ax.axvline(x, color=a2, lw=1, ls=":")
                ax.text(1, 2.5, "Back-to-back records, no trigger", color=fg, fontsize=8)
                ax.set_ylim(-0.4, 2.9)
                ax.set_yticks([])
        except ValueError:
            pass
        ax.set_xticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        fig.subplots_adjust(left=0.02, right=0.98, top=0.98, bottom=0.04)
        self.canvas_trig.draw_idle()

    # ------------------------------------------------------------ Acquisition & files
    def _page_acquisition(self, p):
        p.grid_columnconfigure((0, 1), weight=1, uniform="a")
        c = self.card(p, "Record", "How much of the signal each file holds.", icon="acquisition",
                      row=0, column=0, sticky="nsew", padx=8, pady=(4, PAD))
        flow = [(c.outer, dict(row=0, column=0, columnspan=1), dict(row=0, column=0, columnspan=2))]
        g = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        g.pack(fill="x")
        g.grid_columnconfigure((0, 1), weight=1, uniform="g")
        self.field(g, "Points per file", lambda f: self.combo(f, self.v_points, [str(x) for x in VALID_POINTS], 160,
                                                              command=lambda v: self.update_derived()),
                   "Samples per channel in each CSV.").grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.field(g, "Sample rate", lambda f: self.option(f, self.v_rate, [fmt_rate(r) for r in SAMPLE_RATES], 160,
                                                           command=lambda v: self.update_derived()),
                   "Target rate. 4 GSa/s needs at most one channel on in each pair (1/2 and 3/4).").grid(
            row=0, column=1, sticky="ew", padx=(8, 0))
        self.field(g, "Pre-trigger (%)", lambda f: self.entry(f, self.v_pretrig, 90),
                   "Share of the record before the trigger point.").grid(row=1, column=0, sticky="ew", padx=(0, 8), pady=(12, 0))
        self.field(g, "Trigger timeout (s)", lambda f: self.entry(f, self.v_timeout, 90),
                   "Longest wait for one trigger.").grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(12, 0))
        self.field(g, "Scope averaging", lambda f: self.option(f, self.v_average, AVERAGES, 160),
                   "The scope averages this many triggers into each saved file. Use it for repeating signals "
                   "such as laser sweeps; leave it Off for single photon pulses.").grid(
            row=2, column=0, sticky="ew", padx=(0, 8), pady=(12, 0))
        self.caption(c, "Record window").pack(anchor="w", pady=(18, 6))
        self.timeline = self.tk_canvas(c, 74)
        self.timeline.pack(fill="x")
        self.timeline.bind("<Configure>", lambda e: self.draw_timeline())
        stats = self.panel(c)
        stats.pack(fill="x", pady=(14, 0))
        for j, (cap, var) in enumerate((("Window", self.v_window), ("Per file", self.v_filesize),
                                        ("Whole run", self.v_total))):
            col = ctk.CTkFrame(stats, fg_color="transparent", corner_radius=0)
            col.pack(side="left", expand=True, fill="x", padx=16, pady=12)
            self.caption(col, cap).pack(anchor="w")
            self.label(col, var=var, font=self.f_stat).pack(anchor="w", pady=(2, 0))

        c = self.card(p, "Stop when", "Whichever limit is reached first, or press Stop.", icon="run",
                      row=0, column=1, sticky="nsew", padx=8, pady=(4, PAD))
        flow.append((c.outer, dict(row=0, column=1, columnspan=1, pady=(4, PAD)),
                     dict(row=1, column=0, columnspan=2, pady=(0, PAD))))
        for title, var, build in (
                ("File Count", self.v_use_maxfiles, lambda f: self.entry(f, self.v_maxfiles, 140)),
                ("Time Limit", self.v_use_maxtime, None)):
            box = self.panel(c)
            box.pack(fill="x", pady=(0, 12))
            top = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
            top.pack(fill="x", padx=14, pady=(12, 6))
            self.label(top, title, font=self.f_bold).pack(side="left")
            self.switch(top, "", var, command=self.update_derived).pack(side="right")
            row = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
            row.pack(fill="x", padx=14, pady=(0, 14))
            if build:
                build(row).pack(side="left")
                self.label(row, "files", muted=True).pack(side="left", padx=8)
                self.v_maxfiles.trace_add("write", lambda *a: self.update_derived())
            else:
                for v, unit in ((self.v_h, "h"), (self.v_m, "min"), (self.v_s, "s")):
                    self.entry(row, v, 58).pack(side="left")
                    self.label(row, unit, muted=True).pack(side="left", padx=(6, 14))
        self.label(c, "With both off, the run continues until you press Stop.", muted=True,
                   font=self.f_small).pack(anchor="w", pady=(4, 0))

        c = self.card(p, "Files & Folders", icon="files", row=1, column=0, columnspan=2, sticky="ew", padx=8,
                      pady=(0, PAD))
        flow.append((c.outer, dict(row=1), dict(row=2)))
        body = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        body.pack(fill="x")
        body.grid_columnconfigure(0, weight=3, uniform="f")
        body.grid_columnconfigure(1, weight=2, uniform="f")
        left = ctk.CTkFrame(body, fg_color="transparent", corner_radius=0)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))

        def folder_row(f):
            r = ctk.CTkFrame(f, fg_color="transparent", corner_radius=0)
            self.entry(r, self.v_base, 380).pack(side="left", fill="x", expand=True)
            self.button(r, "Choose folder…", self.browse_base, width=130).pack(side="left", padx=(8, 0))
            return r
        self.field(left, "Main folder", folder_row, "Everything is saved under this folder.").pack(fill="x")
        self.field(left, "Sub-folder pattern", lambda f: self.entry(f, self.v_template, 380),
                   "Use / to make sub-folders and sub-sub-folders. Click a token below to add it.").pack(fill="x", pady=(12, 0))
        chips = ctk.CTkFrame(left, fg_color="transparent", corner_radius=0)
        chips.pack(anchor="w", pady=(6, 0))
        for tok, desc in TOKENS.items():
            b = ctk.CTkButton(chips, text=tok, width=10, height=26, corner_radius=R_FIELD - 2, font=self.f_mono,
                              fg_color=PANEL, hover_color=HOVER, text_color=MUTED, border_width=1,
                              border_color=FIELD_BORDER,
                              command=lambda t=tok: self.v_template.set(self.v_template.get().rstrip("/") + "/" + t))
            b.pack(side="left", padx=(0, 6))
            self.tip(b, desc)
        g = ctk.CTkFrame(left, fg_color="transparent", corner_radius=0)
        g.pack(fill="x", pady=(12, 0))
        g.grid_columnconfigure((0, 1, 2, 3), weight=1)    # no uniform widths: each field takes what it needs
        for j, (cap, var, w, tp) in enumerate((("Run name", self.v_run, 120, "Fills the {run} token."),
                                               ("Files per batch", self.v_batch, 90,
                                                "A new {batch} sub-folder every N files."),
                                               ("File prefix", self.v_prefix, 90, ""),
                                               ("Decimal places", self.v_decimals, 70, "Digits kept after the decimal point for volts."))):
            self.field(g, cap, lambda f, v=var, ww=w: self.entry(f, v, ww), tp).grid(row=0, column=j, sticky="ew",
                                                                                     padx=(0, 10))
        self.tip(self.switch(left, "Write index file (captures.csv)", self.v_index),
                 "An index with the time stamp and edge count of every saved file.").pack(anchor="w", pady=(16, 0))
        tree = self.panel(body)
        tree.grid(row=0, column=1, sticky="nsew")
        flow += [(left, dict(row=0, column=0, columnspan=1, padx=(0, 16)), dict(row=0, column=0, columnspan=2, padx=0)),
                 (tree, dict(row=0, column=1, columnspan=1, pady=0), dict(row=1, column=0, columnspan=2, pady=(16, 0)))]
        self._responsive(p, flow)
        self.caption(tree, "Folder preview").pack(anchor="w", padx=16, pady=(14, 6))
        self.tree_lbl = ctk.CTkLabel(tree, text="", font=self.f_mono, text_color=TEXT, anchor="nw", justify="left")
        self.tree_lbl.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        for v in (self.v_base, self.v_template, self.v_run, self.v_batch, self.v_prefix, self.v_trig_type,
                  self.v_points, self.v_pretrig, self.v_h, self.v_m, self.v_s, self.v_average, self.v_rate):
            v.trace_add("write", lambda *a: self.after_idle(self.update_derived))

    def draw_timeline(self):
        c = getattr(self, "timeline", None)
        if c is None:
            return
        c.configure(bg=pick(CARD))
        c.delete("all")
        W = max(c.winfo_width(), 200)
        try:
            pre = min(max(float(self.v_pretrig.get()) / 100, 0), 1)
        except ValueError:
            pre = 0.5
        k = self._dpi()
        x0, x1, y0, y1 = 2, W - 2, 18 * k, 44 * k
        xt = x0 + (x1 - x0) * pre
        c.create_rectangle(x0, y0, x1, y1, fill=pick(PANEL), outline="")
        c.create_rectangle(x0, y0, xt, y1, fill=pick(HOVER), outline="")
        c.create_rectangle(xt, y0, x1, y1, fill=mix(self.accent, pick(CARD), 0.82), outline="")
        c.create_line(xt, y0 - 8 * k, xt, y1 + 8 * k, fill=self.accent, width=2)
        c.create_polygon(xt - 6 * k, y0 - 12 * k, xt + 6 * k, y0 - 12 * k, xt, y0 - 4 * k, fill=self.accent, outline="")
        fam = self.fam
        win = getattr(self, "_win_s", None)
        if win:
            c.create_text(x0 + 4, y1 + 16 * k, text=f"−{fmt_seconds_short(win * pre)}", anchor="w",
                          fill=pick(MUTED), font=(fam, 9))
            c.create_text(x1 - 4, y1 + 16 * k, text=f"+{fmt_seconds_short(win * (1 - pre))}", anchor="e",
                          fill=pick(MUTED), font=(fam, 9))
        c.create_text(xt, y1 + 16 * k, text="Trigger", fill=pick(TEXT), font=(self.fam_semi, 9))
        if xt - x0 > 70:
            c.create_text((x0 + xt) / 2, (y0 + y1) / 2, text="Before", fill=pick(MUTED), font=(fam, 9))
        if x1 - xt > 70:
            c.create_text((xt + x1) / 2, (y0 + y1) / 2, text="After", fill=pick(TEXT), font=(fam, 9))

    def update_tree(self):
        if not hasattr(self, "tree_lbl"):
            return
        try:
            out = OutputConfig(base_dir=self.v_base.get(), folder_template=self.v_template.get(),
                               run_name=self.v_run.get(), file_prefix=self.v_prefix.get() or "cap_")
            tr = TriggerConfig(type=self.v_trig_type.get())
            acq = AcquisitionConfig(points=int(float(self.v_points.get() or 0)))
            now = dt.datetime.now()
            leaf = expand_template(out, tr, acq, now, 0)
            root = run_root(out, tr, acq, now)
            base = os.path.normpath(out.base_dir) if out.base_dir else "(main folder)"
            rel_root = os.path.relpath(root, out.base_dir) if out.base_dir else root
            rel_leaf = os.path.relpath(leaf, root)
            parts = [x for x in rel_root.replace("\\", "/").split("/") if x not in ("", ".")]
            leafs = [x for x in rel_leaf.replace("\\", "/").split("/") if x not in ("", ".")]
            lines = [(base if len(base) < 40 else "…" + base[-38:]).rstrip("/\\") + "/"]
            depth = 0
            for x in parts:
                lines.append("   " * depth + "└─ " + x + "/")
                depth += 1
            ind = "   " * depth
            lines += [ind + "├─ run_info.json", ind + "├─ captures.csv"]
            for x in leafs:
                lines.append(ind + "└─ " + x + "/")
                depth += 1
                ind = "   " * depth
            pf = out.file_prefix
            lines += [ind + f"├─ {pf}0000000.csv", ind + f"├─ {pf}0000001.csv", ind + "└─ …"]
            self.tree_lbl.configure(text="\n".join(lines))
        except Exception:
            pass

    # ------------------------------------------------------------ Run
    def _page_run(self, p):
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)
        # one hero number (files saved) with progress, and the other stats as a quiet row
        hero = ctk.CTkFrame(p, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=R_CARD)
        hero.grid(row=0, column=0, sticky="ew", padx=8, pady=(4, PAD))
        hero.grid_columnconfigure(0, weight=3, uniform="h")
        hero.grid_columnconfigure(1, weight=4, uniform="h")
        left = ctk.CTkFrame(hero, fg_color="transparent", corner_radius=0)
        left.grid(row=0, column=0, sticky="nsew", padx=(26, 12), pady=(20, 22))
        self.caption(left, "Files saved").pack(anchor="w")
        nr = ctk.CTkFrame(left, fg_color="transparent", corner_radius=0)
        nr.pack(anchor="w", fill="x", pady=(2, 0))
        self.hero_num = ctk.CTkLabel(nr, text="0", font=self.f_hero, text_color=TEXT, anchor="w")
        self.hero_num.pack(side="left")
        k = self._dpi()
        self.done_mark = tk.Canvas(nr, width=int(34 * k), height=int(34 * k), highlightthickness=0, borderwidth=0,
                                   bg=pick(CARD))
        self.done_mark.pack(side="left", padx=(14, 0), pady=(8, 0))
        self.hero_sub = ctk.CTkLabel(left, text="Ready. Set up the scope, then press Start Collection.",
                                     font=self.f_body, text_color=MUTED, anchor="w")
        self.hero_sub.pack(anchor="w", pady=(0, 12))
        self.hero_bar = ctk.CTkProgressBar(left, height=6, corner_radius=3, fg_color=PANEL,
                                           progress_color=self.acc())
        self.hero_bar.set(0)
        self.hero_bar.pack(fill="x")
        self._acc.append((self.hero_bar, "progress_color"))
        stats = ctk.CTkFrame(hero, fg_color="transparent", corner_radius=0)
        stats.grid(row=0, column=1, sticky="nsew", padx=(12, 26), pady=(20, 22))
        stats.grid_columnconfigure((0, 1, 2), weight=1, uniform="s")
        self.stat_vars = {}
        items = [("fps", "Rate (files/s)"), ("eta", "Time left"), ("elapsed", "Elapsed"),
                 ("bytes", "Data written"), ("free", "Free disk space"), ("errors", "Errors")]
        for i, (key, label) in enumerate(items):
            r, col = divmod(i, 3)
            cell = ctk.CTkFrame(stats, fg_color="transparent", corner_radius=0)
            cell.grid(row=r, column=col, sticky="w", pady=(0, 14) if r == 0 else 0)
            self.caption(cell, label).pack(anchor="w")
            v = tk.StringVar(value="—")
            self.label(cell, var=v, font=self.f_stat).pack(anchor="w", pady=(2, 0))
            self.stat_vars[key] = v
        self.stat_vars["written"] = tk.StringVar(value="0")
        self.stat_vars["avg_fps"] = tk.StringVar(value="—")

        low = ctk.CTkFrame(p, fg_color="transparent", corner_radius=0)
        low.grid(row=1, column=0, sticky="nsew")
        low.grid_columnconfigure(0, weight=3, uniform="l")
        low.grid_columnconfigure(1, weight=2, uniform="l")
        low.grid_rowconfigure(0, weight=1)
        low.grid_rowconfigure(1, weight=0)
        c = self.card(low, "Latest capture", row=0, column=0, sticky="nsew", padx=8, pady=(0, 8), pad=18)
        self.preview_info = ctk.CTkLabel(c.head_right, text="", font=self.f_small, text_color=MUTED)
        self.preview_info.pack()
        scope = ctk.CTkFrame(c, fg_color=SCOPE_BG, corner_radius=R_PANEL)
        scope.pack(fill="both", expand=True)
        self.fig_prev, self.canvas_prev = self.figure(scope, 2.6)
        self.canvas_prev.get_tk_widget().configure(bg=SCOPE_BG)
        self.canvas_prev.get_tk_widget().pack_configure(padx=6, pady=6)
        c = self.card(low, "Coincidence histogram", row=0, column=1, sticky="nsew", padx=8, pady=(0, 8), pad=18)
        self.fig_run, self.canvas_run = self.figure(c, 2.6)
        c = self.card(low, "Activity", row=1, column=0, columnspan=2, sticky="nsew", padx=8, pady=(8, 0), pad=18)
        self.btn_open = self.button(c.head_right, "Open data folder", self.open_folder, width=150, height=32)
        self.btn_open.pack(side="right")
        self.tip(self.button(c.head_right, "Copy path", self.copy_path, "ghost", width=100, height=32),
                 "Copy the run folder's path to the clipboard.").pack(side="right", padx=(0, 6))
        self.txt_log = self.textbox(c, lines=4, wrap="word")
        self.txt_log.outer.pack(fill="both", expand=True)

    def update_hero(self, c=None, st=None):
        if "run" not in self._built:
            return
        if c is None or st is None:
            self.hero_num.configure(text="0")
            self.hero_bar.set(0)
            return
        frac = self._progress_frac(c, st)
        self.hero_num.configure(text=f"{st['written']:,}")
        self.hero_bar.set(min(frac, 1.0))
        if st["state"] == "running":
            if c.out.max_files:
                sub = f"of {c.out.max_files:,}  ·  {100 * min(frac, 1):.0f}% of the limit"
            elif c.out.max_seconds:
                sub = f"{100 * min(frac, 1):.0f}% of the time limit"
            else:
                sub = "No limit set. Runs until you press Stop."
        else:
            sub = (st.get("stop_reason") or "Finished").rstrip(".") + "."
        self.hero_sub.configure(text=sub)

    def show_done(self, ok=True):
        """A small check mark that grows in when a collection finishes (one moment of motion)."""
        if "run" not in self._built:
            return
        cv, k = self.done_mark, self._dpi()
        col = GOOD if ok else DANGER
        steps = 9

        def frame(i):
            cv.delete("all")
            if i < 0:
                return
            s = min(1.0, i / steps) ** 0.6
            cx = cy = 17 * k
            r = 14 * k * (s if i < steps else 1.0)
            cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")
            if i >= steps // 2:
                t = min(1.0, (i - steps // 2) / (steps / 2))
                pts = [(cx - 6 * k, cy + 0.5 * k), (cx - 1.5 * k, cy + 5 * k), (cx + 6.5 * k, cy - 4.5 * k)]
                if t < 0.5:
                    a, b = pts[0], pts[1]
                    u = t / 0.5
                    cv.create_line(a[0], a[1], a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, fill="#ffffff",
                                   width=2.4 * k, capstyle="round")
                else:
                    u = (t - 0.5) / 0.5
                    b, c2 = pts[1], pts[2]
                    cv.create_line(*pts[0], *b, b[0] + (c2[0] - b[0]) * u, b[1] + (c2[1] - b[1]) * u,
                                   fill="#ffffff", width=2.4 * k, capstyle="round", joinstyle="round")
            if i < steps + 2:
                self._done_anim = self.after(28, lambda: frame(i + 1))
        if self._done_anim:
            self.after_cancel(self._done_anim)
        frame(0)

    def clear_done(self):
        if "run" in self._built:
            if self._done_anim:
                self.after_cancel(self._done_anim)
                self._done_anim = None
            self.done_mark.delete("all")

    def draw_preview(self):
        c = self.collector
        if c is None or c.last_wf is None or c.last_wf[0] == self._last_preview_t:
            return
        t_pc, wf = c.last_wf
        self._last_preview_t = t_pc
        fig = self.fig_prev
        fig.clear()
        fig.set_facecolor(SCOPE_BG)
        ax = fig.add_subplot(111)
        ax.set_facecolor(SCOPE_BG)
        for ch, (t, v) in wf.items():
            ax.plot(t * 1e6, v, color=CH_COLORS.get(ch, "#ffffff"), lw=1.1, label=c._label(ch))
        ax.grid(color=SCOPE_GRID, lw=0.8)
        for sp in ax.spines.values():
            sp.set_color(SCOPE_GRID)
        ax.tick_params(colors="#aab4c4", labelsize=8)
        ax.set_xlabel("Time (µs)", color="#aab4c4", fontsize=8)
        ax.set_ylabel("Volts", color="#aab4c4", fontsize=8)
        ax.axvline(0, color=self.accent, lw=1, alpha=0.7)
        leg = ax.legend(loc="upper right", fontsize=8, frameon=False)
        for t_ in leg.get_texts():
            t_.set_color("#e6eaf0")
        fig.subplots_adjust(left=0.085, right=0.99, top=0.97, bottom=0.15)
        self.canvas_prev.draw_idle()
        self.preview_info.configure(text=f"Capture {c.captured:,}  ·  {dt.datetime.fromtimestamp(t_pc):%H:%M:%S}")

    # ------------------------------------------------------------ Coincidence
    def _page_coincidence(self, p):
        p.grid_columnconfigure(1, weight=1)
        p.grid_rowconfigure(0, weight=1)
        left = ScrollArea(self, p, width=340).inner
        left.grid(row=0, column=0, sticky="nsw")
        c = self.card(left, "Histogram setup")
        c.outer.pack(fill="x", padx=8, pady=(4, PAD))
        self.tip(self.switch(c, "Build live during collection", self.v_coinc),
                 "Finds pulse edges in every capture and histograms the time between start and stop pulses. "
                 "Saved as coincidence_histogram.csv and coincidence_summary.json in the run folder.").pack(anchor="w", pady=(0, 12))
        g = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        g.pack(fill="x")
        g.grid_columnconfigure((0, 1), weight=1, uniform="c")
        chs = ["1", "2", "3", "4"]
        cells = [("Start channel", lambda f: self.seg(f, self.v_c_start, chs), "Reference pulses, for example the herald."),
                 ("Stop channel", lambda f: self.seg(f, self.v_c_stop, chs),
                  "τ = t(stop) − t(start). The same channel twice gives an autocorrelation."),
                 ("Range ± (ns)", lambda f: self.entry(f, self.v_c_range, 100), ""),
                 ("Bin (ns)", lambda f: self.entry(f, self.v_c_bin, 100), ""),
                 ("Expected delay (ns)", lambda f: self.entry(f, self.v_c_center, 100),
                  "Where real coincidences should appear, for example the cable-length difference."),
                 ("Window ± (ns)", lambda f: self.entry(f, self.v_c_window, 100), "")]
        for i, (cap, fn, tp) in enumerate(cells):
            if i < 2:
                self.field(g, cap, fn, tp).grid(row=i, column=0, columnspan=2, sticky="ew", pady=(0, 10))
            else:
                r, col = divmod(i - 2, 2)
                self.field(g, cap, fn, tp).grid(row=2 + r, column=col, sticky="ew", padx=(0, 8) if col == 0 else (8, 0),
                                                pady=(0, 10))
        self.switch(c, "Falling edges (negative pulses)", self.v_c_falling).pack(anchor="w", pady=(4, 0))
        c = self.card(left, "Saved data", "Run the same analysis on a folder of capture files.")
        c.outer.pack(fill="x", padx=8, pady=(0, PAD))
        self.button(c, "Analyze a saved folder…", self.analyze_existing).pack(fill="x")
        self.button(c, "Export plots as PNG…", self.save_plots).pack(fill="x", pady=(8, 0))
        self.label(c, var=self.v_off, muted=True, font=self.f_small, wraplength=280).pack(fill="x", pady=(8, 0))
        right = ctk.CTkFrame(p, fg_color="transparent", corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="k")
        self.res_vars = {}
        hero = ctk.CTkFrame(right, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=R_CARD)
        hero.grid(row=0, column=0, columnspan=4, sticky="ew", padx=8, pady=(4, PAD))
        hero.grid_columnconfigure(0, weight=2, uniform="r")
        hero.grid_columnconfigure((1, 2, 3), weight=1, uniform="r")
        for j, (k, lab) in enumerate((("g2", "g² in the Coincidence Window"), ("counts", "Counts / Expected"),
                                      ("p", "Significance (p)"), ("ul", "Upper limit (95%)"))):
            cell = ctk.CTkFrame(hero, fg_color="transparent", corner_radius=0)
            cell.grid(row=0, column=j, sticky="sw", padx=(24 if j == 0 else 8, 8), pady=(18, 20))
            self.caption(cell, lab).pack(anchor="w")
            v = tk.StringVar(value="—")
            self.label(cell, var=v, font=self.f_hero_m if j == 0 else self.f_stat).pack(anchor="w", pady=(2, 0))
            self.res_vars[k] = v
        c = self.card(right, "Histogram & g²(τ)", row=1, column=0, columnspan=4, sticky="nsew", padx=8,
                      pady=(0, 8), pad=16)
        self.fig_ana, self.canvas_ana = self.figure(c, 4.2)
        c = self.card(right, "Singles Rates & Details", row=2, column=0, columnspan=4, sticky="nsew", padx=8,
                      pady=(8, 0), pad=16)
        row = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        row.pack(fill="both", expand=True)
        row.grid_columnconfigure(0, weight=1, uniform="sd")
        row.grid_columnconfigure(1, weight=1, uniform="sd")
        fr = ctk.CTkFrame(row, fg_color="transparent", corner_radius=0)
        fr.grid(row=0, column=0, sticky="nsew")
        self.fig_sing, self.canvas_sing = self.figure(fr, 1.3)
        self.txt_stats = self.textbox(row, lines=7, wrap="none")
        self.txt_stats.outer.grid(row=0, column=1, sticky="nsew", padx=(12, 0))

    # ------------------------------------------------------------ Monitor
    def _page_monitor(self, p):
        p.grid_columnconfigure(1, weight=1)
        p.grid_rowconfigure(0, weight=1)
        left = ScrollArea(self, p, width=340).inner
        left.grid(row=0, column=0, sticky="nsw")
        self.verdict_card = ctk.CTkFrame(left, fg_color=CARD, corner_radius=R_CARD, border_width=1, border_color=BORDER)
        self.verdict_card.pack(fill="x", padx=8, pady=(4, PAD))
        self.caption(self.verdict_card, "Coincidence peak").pack(anchor="w", padx=20, pady=(18, 2))
        self.lbl_verdict = ctk.CTkLabel(self.verdict_card, textvariable=self.v_m_verdict, font=self.f_title,
                                        text_color=TEXT, anchor="w")
        self.lbl_verdict.pack(fill="x", padx=20)
        ctk.CTkLabel(self.verdict_card, textvariable=self.v_m_detail, font=self.f_small, text_color=MUTED,
                     anchor="w", justify="left", wraplength=290).pack(fill="x", padx=20, pady=(2, 18))
        c = self.card(left, "Monitor setup", "The scope fires only when both channels are high at once, so every "
                                             "capture is a candidate pair. Random overlaps form a flat plateau; "
                                             "real coincidences stack up at one delay.")
        c.outer.pack(fill="x", padx=8, pady=(0, PAD))
        chs = ["1", "2", "3", "4"]
        self.field(c, "Channel A (reference)", lambda f: self.seg(f, self.v_m_a, chs)).pack(fill="x")
        self.field(c, "Channel B (delay = t(B) − t(A))", lambda f: self.seg(f, self.v_m_b, chs)).pack(fill="x", pady=(10, 0))
        g = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        g.pack(fill="x", pady=(10, 0))
        g.grid_columnconfigure((0, 1), weight=1, uniform="m")
        cells = [("Threshold A (V)", self.v_m_la), ("Threshold B (V)", self.v_m_lb), ("Bin (ns)", self.v_m_bin),
                 ("Peak window ± (ns)", self.v_m_window), ("Rolling window (s)", self.v_m_roll)]
        for i, (cap, var) in enumerate(cells):
            r, col = divmod(i, 2)
            self.field(g, cap, lambda f, v=var: self.entry(f, v, 100)).grid(row=r, column=col, sticky="ew",
                                                                            padx=(0, 8) if col == 0 else (8, 0), pady=(0, 10))
        self.field(g, "Points per capture", lambda f: self.combo(f, self.v_m_points, ["1000", "2000", "5000"], 100),
                   "Shorter records give more captures per second.").grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=(0, 10))
        self.switch(c, "Save delays to the main folder", self.v_m_save).pack(anchor="w", pady=(4, 0))
        r = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        r.pack(fill="x", pady=(14, 0))
        self.btn_mon = self.button(r, "Start monitor", self.toggle_monitor, width=150)
        self.btn_mon.pack(side="left")
        self.button(r, "Clear histogram", self.clear_monitor, "ghost", width=130).pack(side="right")
        right = ctk.CTkFrame(p, fg_color="transparent", corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        c = self.card(right, "Delay histogram", row=0, column=0, sticky="nsew", padx=8,
                      pady=(4, 8), pad=16)
        self.fig_mon, self.canvas_mon = self.figure(c, 4.4)
        c = self.card(right, "Readout", row=1, column=0, sticky="nsew", padx=8, pady=(8, 0), pad=16)
        self.txt_mon = self.textbox(c, lines=5, wrap="word")
        self.txt_mon.outer.pack(fill="x")
        self.txt_mon.insert("end", "Rate, pulse widths and the best peak appear here while the monitor runs.")

    # ------------------------------------------------------------ Settings
    def _page_settings(self, p):
        p.grid_columnconfigure((0, 1), weight=1, uniform="s")
        c = self.card(p, "Appearance", row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(4, PAD))
        self.caption(c, "Theme").pack(anchor="w", pady=(0, 8))
        tiles = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        tiles.pack(anchor="w")
        self.theme_tiles = {}
        for mode in ("Dark", "Light", "System"):
            box = ctk.CTkFrame(tiles, fg_color=PANEL, corner_radius=R_PANEL + 2, border_width=2, border_color=PANEL,
                               cursor="hand2")
            box.pack(side="left", padx=(0, 12))
            img = graphics.theme_tile(mode, self.accent)
            pic = ctk.CTkLabel(box, text="", image=ctk.CTkImage(light_image=img, dark_image=img, size=(132, 84)))
            pic.pack(padx=10, pady=(10, 6))
            lab = ctk.CTkLabel(box, text=mode, font=self.f_bold, text_color=TEXT)
            lab.pack(pady=(0, 10))
            for w in (box, pic, lab):
                w.bind("<Button-1>", lambda e, m=mode: (self.v_theme.set(m), self.change_theme()))
            self.theme_tiles[mode] = box
        self.caption(c, "Accent color").pack(anchor="w", pady=(22, 2))
        self.label(c, "Used only for the Start button, progress and the active page, so the main action "
                      "always stands out.", muted=True, font=self.f_small).pack(anchor="w", pady=(0, 10))
        r = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        r.pack(anchor="w")
        for colr in ACCENT_PRESETS:
            ctk.CTkButton(r, text="", width=28, height=28, corner_radius=14, fg_color=colr, hover_color=colr,
                          command=lambda cc=colr: self.set_accent(cc)).pack(side="left", padx=(0, 8))
        ctk.CTkButton(r, text="Custom…", width=86, height=28, corner_radius=14, fg_color=FIELD, border_width=1,
                      border_color=FIELD_BORDER, hover_color=HOVER, text_color=TEXT, font=self.f_small,
                      command=self.pick_color).pack(side="left", padx=(6, 0))
        self.button(c, "Reset to scope yellow", self.reset_colors, "ghost", width=170).pack(anchor="w", pady=(12, 0))

        c = self.card(p, "Presets", "Your last settings are remembered automatically. Presets let you switch "
                                    "between experiments.", row=1, column=0, sticky="nsew", padx=8, pady=(0, PAD))
        flow = [(c.outer, dict(row=1, column=0, columnspan=1), dict(row=1, column=0, columnspan=2))]
        r = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        r.pack(fill="x")
        for t, cmd in (("Save preset…", self.save_preset), ("Load preset…", self.load_preset)):
            self.button(r, t, cmd, width=140).pack(side="left", padx=(0, 8))
        # destructive action kept apart from Save
        dz = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        dz.pack(fill="x", pady=(26, 0))
        ctk.CTkFrame(dz, fg_color=DIVIDER, height=1, corner_radius=0).pack(fill="x", pady=(0, 12))
        rr = ctk.CTkFrame(dz, fg_color="transparent", corner_radius=0)
        rr.pack(fill="x")
        self.label(rr, "Reset every setting to its default value.", muted=True, font=self.f_small).pack(side="left")
        ctk.CTkButton(rr, text="Reset All Settings…", command=self.restore_defaults, height=32, width=150,
                      corner_radius=R_FIELD + 1, font=self.f_bold, fg_color="transparent", hover_color=HOVER,
                      text_color=DANGER, border_width=1, border_color=FIELD_BORDER).pack(side="right")

        c = self.card(p, "About", row=1, column=1, sticky="nsew", padx=8, pady=(0, PAD))
        flow.append((c.outer, dict(row=1, column=1, columnspan=1), dict(row=2, column=0, columnspan=2)))
        self._responsive(p, flow)
        r = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        r.pack(fill="x")
        img = self._logo(76)
        if img:
            ctk.CTkLabel(r, image=img, text="").pack(side="left", padx=(0, 18), anchor="n")
        col = ctk.CTkFrame(r, fg_color="transparent", corner_radius=0)
        col.pack(side="left", fill="x", expand=True)
        self.label(col, "InfiniiVision-DAQ", font=self.f_big).pack(anchor="w")
        self.label(col, f"Version {__version__}  ·  Created by {__author__}", muted=True).pack(anchor="w")
        self.label(col, "Automated waveform collection for Keysight and Agilent InfiniiVision 6000-series "
                        "oscilloscopes. Open source under the MIT License.", muted=True, font=self.f_small,
                   wraplength=360).pack(anchor="w", pady=(6, 0))
        link = ctk.CTkLabel(col, text="Project Page on GitHub ↗", font=self.f_bold, text_color=DATA,
                            cursor="hand2", anchor="w")
        link.pack(anchor="w", pady=(8, 0))
        link.bind("<Button-1>", lambda e: webbrowser.open(GITHUB_URL))
        self.label(col, "Fonts: Inter and JetBrains Mono (SIL Open Font License).", muted=True,
                   font=self.f_small).pack(anchor="w", pady=(8, 0))

    def _mark_theme_tiles(self):
        for mode, box in getattr(self, "theme_tiles", {}).items():
            box.configure(border_color=MUTED if mode == self.v_theme.get() else PANEL)

    def set_accent(self, color):
        self.accent = color
        self.apply_accents()

    # ------------------------------------------------------------ theming
    def _plot_colors(self):
        return (pick(DATA), self.accent, pick(TEXT))

    def _style_mpl(self):
        matplotlib = mpl()[0]
        bg, fg, mu, bd = pick(CARD), pick(TEXT), pick(MUTED), pick(BORDER)
        matplotlib.rcParams.update({
            "figure.facecolor": bg, "axes.facecolor": bg, "savefig.facecolor": bg,
            "axes.edgecolor": bd, "axes.labelcolor": mu, "text.color": fg, "xtick.color": mu, "ytick.color": mu,
            "grid.color": bd, "axes.spines.top": False, "axes.spines.right": False, "font.size": 9,
            "axes.titlesize": 9, "legend.frameon": False, "font.family": "sans-serif",
            "font.sans-serif": ["Inter", self.fam, "Segoe UI", "DejaVu Sans"]})
        for fig in self._figs():
            fig.set_facecolor(bg)

    def _restyle_fig(self, fig):
        bg, fg, mu, bd = pick(CARD), pick(TEXT), pick(MUTED), pick(BORDER)
        fig.set_facecolor(bg)
        for t in fig.texts:
            t.set_color(mu)
        for ax in fig.axes:
            ax.set_facecolor(bg)
            for sp in ax.spines.values():
                sp.set_color(bd)
            ax.tick_params(colors=mu)
            ax.xaxis.label.set_color(mu)
            ax.yaxis.label.set_color(mu)
            for t in (ax.title, getattr(ax, "_left_title", None), getattr(ax, "_right_title", None)):
                if t is not None:
                    t.set_color(fg)
            leg = ax.get_legend()
            if leg:
                for t in leg.get_texts():
                    t.set_color(fg)

    def change_theme(self):
        ctk.set_appearance_mode({"Dark": "dark", "Light": "light"}.get(self.v_theme.get(), "system"))
        self.after(60, self.refresh_visuals)

    def refresh_visuals(self):
        """Redraw everything that is not a CustomTkinter widget (canvases, plots, artwork)."""
        for sa in self._scroll_areas:
            sa.recolor()
        for t in self._texts:
            t.configure(bg=pick(PANEL), fg=pick(TEXT), selectbackground=pick(HOVER))
        self._mark_theme_tiles()
        self._channels_changed()
        self.show_trigger_frame()
        self.draw_timeline()
        if "run" in self._built:
            self.done_mark.configure(bg=pick(CARD))
        self.refresh_plots()

    def refresh_plots(self):
        if not self._figs():
            return
        self._style_mpl()
        if self.offline_acc is not None and "coincidence" in self._built:
            self.draw_analysis(self.offline_acc, self.offline_names)
        if self.sp_result is not None and "spectroscopy" in self._built:
            self.draw_spectroscopy()
        for name in ("run", "ana", "sing", "mon", "spec"):
            if not hasattr(self, "fig_" + name):
                continue
            fig, canvas = getattr(self, "fig_" + name), getattr(self, "canvas_" + name)
            canvas.get_tk_widget().configure(bg=pick(CARD))
            self._restyle_fig(fig)
            canvas.draw_idle()
        if hasattr(self, "fig_prev") and not self.fig_prev.axes:
            self._scope_placeholder()
        if self.monitor is not None and "monitor" in self._built:
            self.draw_monitor()

    def _placeholder(self, fig, text):
        fig.clear()
        fig.text(0.5, 0.5, text, ha="center", va="center", color=pick(MUTED), fontsize=10, linespacing=1.6)
        for canvas in (getattr(self, n, None) for n in ("canvas_run", "canvas_ana", "canvas_sing", "canvas_mon", "canvas_spec")):
            if canvas is not None and canvas.figure is fig:
                canvas.draw_idle()

    def _scope_placeholder(self):
        fig = self.fig_prev
        fig.clear()
        fig.set_facecolor(SCOPE_BG)
        ax = fig.add_subplot(111)
        ax.set_facecolor(SCOPE_BG)
        ax.set_xlim(0, 10)
        ax.set_ylim(-4, 4)
        ax.set_xticks(range(11))
        ax.set_yticks(range(-4, 5))
        ax.grid(color=SCOPE_GRID, lw=0.8)
        ax.tick_params(length=0, labelbottom=False, labelleft=False)
        for sp in ax.spines.values():
            sp.set_color(SCOPE_GRID)
        running = self.collector is not None and self.collector.state == "running"
        ax.text(5, 0.35, "Waiting for the first capture…" if running else
                "No capture yet. Press Start Collection to begin.", ha="center", color="#b6c0ce", fontsize=10)
        fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01)
        self.canvas_prev.draw_idle()

    def apply_accents(self):
        for w, kind in self._acc:
            try:
                if kind == "primary":
                    w.configure(fg_color=self.acc(), hover_color=shade(self.accent, 0.88),
                                text_color=ink_on(self.accent))
                else:
                    w.configure(**{kind: self.acc()})
            except Exception:
                pass
        self.set_running(self.collector is not None and self.collector.state == "running")
        self.show_page(self.current_page)
        self.refresh_visuals()

    def pick_color(self):
        c = colorchooser.askcolor(color=self.accent, title="Choose an accent color")[1]
        if c:
            self.set_accent(c)

    def reset_colors(self):
        self.set_accent(S.DEFAULT_ACCENT1)

    # ------------------------------------------------------------ settings <-> vars
    def _load_into_vars(self, s):
        c = s["connection"]
        self.v_resource.set(c.get("resource", "auto"))
        self.v_simulate.set(c.get("simulate", False))
        inv_imp = {v: k for k, v in IMPEDANCES.items()}
        for cv, cd in zip(self.ch_vars, s["channels"]):
            cv["enabled"].set(cd["enabled"])
            cv["name"].set(cd["name"])
            cv["scale"].set(str(cd["scale"]))
            cv["offset"].set(str(cd["offset"]))
            cv["coupling"].set(cd["coupling"])
            cv["impedance"].set(inv_imp.get(cd["impedance"], "50 Ω"))
            cv["bw_limit"].set(cd["bw_limit"])
            cv["threshold"].set(str(cd["threshold"]))
        t = s["trigger"]
        self.v_trig_type.set(t["type"])
        self.v_sweep_auto.set(t["sweep"].upper().startswith("AUTO"))
        self.v_edge_src.set(str(t["edge_source"]))
        self.v_edge_slope.set({v: k for k, v in SLOPES.items()}.get(t["edge_slope"], "Rising"))
        self.v_edge_level.set(str(t["edge_level"]))
        for n in range(1, 5):
            self.v_pat[n].set(t["pattern"].get(n, "X"))
            self.v_pat_lvl[n].set(str(t["pattern_levels"].get(n, 1.0)))
        self.v_pw_src.set(str(t["pw_source"]))
        self.v_pw_pol.set({v: k for k, v in POLARITIES.items()}.get(t["pw_polarity"], "Positive pulse"))
        self.v_pw_qual.set({v: k for k, v in QUALIFIERS.items()}.get(t["pw_qualifier"], "Shorter than"))
        self.v_pw_less.set(f"{t['pw_less'] * 1e9:g}")
        self.v_pw_greater.set(f"{t['pw_greater'] * 1e9:g}")
        self.v_pw_level.set(str(t["pw_level"]))
        self.v_holdoff.set(f"{t['holdoff'] * 1e9:g}")
        a = s["acquisition"]
        self.v_points.set(str(a["points"]))
        self.v_rate.set(fmt_rate(a["target_rate"]))
        self.v_pretrig.set(f"{a['pretrigger'] * 100:g}")
        self.v_timeout.set(f"{a['timeout_s']:g}")
        self.v_average.set(str(a.get("average", 1)) if a.get("average", 1) > 1 else "Off")
        o = s["output"]
        self.v_base.set(o["base_dir"])
        self.v_template.set(o["folder_template"])
        self.v_run.set(o["run_name"])
        self.v_batch.set(str(o["batch_size"]))
        self.v_prefix.set(o["file_prefix"])
        self.v_decimals.set(str(o["decimals"]))
        self.v_index.set(o["write_index"])
        self.v_use_maxfiles.set(o["max_files"] > 0)
        self.v_maxfiles.set(str(o["max_files"] or 10000))
        sec = int(o["max_seconds"])
        self.v_use_maxtime.set(sec > 0)
        if sec > 0:
            self.v_h.set(str(sec // 3600))
            self.v_m.set(str(sec % 3600 // 60))
            self.v_s.set(str(sec % 60))
        self.v_coinc.set(s["coinc_enabled"])
        co = s["coincidence"]
        self.v_c_start.set(str(co["start_channel"]))
        self.v_c_stop.set(str(co["stop_channel"]))
        self.v_c_range.set(f"{co['range_ns']:g}")
        self.v_c_bin.set(f"{co['bin_ns']:g}")
        self.v_c_center.set(f"{co['center_ns']:g}")
        self.v_c_window.set(f"{co['window_ns']:g}")
        self.v_c_falling.set(co["falling_edges"])
        m = s["monitor"]
        self.v_m_a.set(str(m["ch_a"]))
        self.v_m_b.set(str(m["ch_b"]))
        self.v_m_la.set(str(m["level_a"]))
        self.v_m_lb.set(str(m["level_b"]))
        self.v_m_points.set(str(m["points"]))
        self.v_m_bin.set(f"{m['bin_ns']:g}")
        self.v_m_window.set(f"{m['window_ns']:g}")
        self.v_m_roll.set(f"{m['rolling_s']:g}")
        ap = s["appearance"]
        self.v_theme.set(ap["theme"] if ap["theme"] in ("Dark", "Light", "System") else "Dark")
        ctk.set_appearance_mode({"Dark": "dark", "Light": "light"}.get(self.v_theme.get(), "system"))
        self.accent = ap.get("accent1") or S.DEFAULT_ACCENT1
        if hasattr(self, "current_page"):
            self.apply_accents()
        self._channels_changed()
        self.show_trigger_frame()
        self.update_derived()

    def _f(self, var, name, lo=None, hi=None):
        try:
            x = float(str(var.get()).strip())
        except ValueError:
            raise ValueError(f"'{name}' must be a number (got '{var.get()}').")
        if lo is not None and x < lo or hi is not None and x > hi:
            raise ValueError(f"'{name}' must be between {lo} and {hi}.")
        return x

    def gather(self) -> dict:
        chans = []
        for cv in self.ch_vars:
            n = cv["number"]
            chans.append(asdict(ChannelConfig(
                n, bool(cv["enabled"].get()), cv["name"].get().strip() or f"CH{n}",
                self._f(cv["scale"], f"CH{n} V/div", 1e-3, 10), self._f(cv["offset"], f"CH{n} offset"),
                cv["coupling"].get(), IMPEDANCES[cv["impedance"].get()], bool(cv["bw_limit"].get()),
                self._f(cv["threshold"], f"CH{n} threshold"))))
        labels = [c["name"] for c in chans if c["enabled"]]
        if len(set(labels)) != len(labels):
            raise ValueError("Two recorded channels have the same name; give each a unique name.")
        trig = asdict(TriggerConfig(
            type=self.v_trig_type.get(), sweep="AUTO" if self.v_sweep_auto.get() else "NORMal",
            edge_source=int(self.v_edge_src.get()), edge_slope=SLOPES[self.v_edge_slope.get()],
            edge_level=self._f(self.v_edge_level, "Edge level"),
            pattern={n: self.v_pat[n].get() for n in range(1, 5)},
            pattern_levels={n: self._f(self.v_pat_lvl[n], f"Pattern CH{n} threshold") for n in range(1, 5)},
            pw_source=int(self.v_pw_src.get()), pw_polarity=POLARITIES[self.v_pw_pol.get()],
            pw_qualifier=QUALIFIERS[self.v_pw_qual.get()],
            pw_less=self._f(self.v_pw_less, "Shorter than", 0) * 1e-9,
            pw_greater=self._f(self.v_pw_greater, "Longer than", 0) * 1e-9,
            pw_level=self._f(self.v_pw_level, "Pulse level"),
            holdoff=self._f(self.v_holdoff, "Holdoff", 0) * 1e-9))
        rate = SAMPLE_RATES[[fmt_rate(r) for r in SAMPLE_RATES].index(self.v_rate.get())]
        pts = int(self._f(self.v_points, "Points per file", 100, 8e6))
        acq = asdict(AcquisitionConfig(points=pts, target_rate=rate,
                                       pretrigger=self._f(self.v_pretrig, "Pre-trigger", 0, 100) / 100,
                                       timeout_s=self._f(self.v_timeout, "Trigger timeout", 0.1, 3600),
                                       average=1 if self.v_average.get() == "Off" else int(self.v_average.get())))
        secs = 0
        if self.v_use_maxtime.get():
            secs = (self._f(self.v_h, "hours", 0) * 3600 + self._f(self.v_m, "minutes", 0) * 60 +
                    self._f(self.v_s, "seconds", 0))
        out = asdict(OutputConfig(
            base_dir=self.v_base.get().strip(), folder_template=self.v_template.get().strip(),
            run_name=self.v_run.get().strip() or "run", batch_size=int(self._f(self.v_batch, "Files per batch", 1)),
            file_prefix=self.v_prefix.get().strip() or "cap_", decimals=int(self._f(self.v_decimals, "Decimals", 0, 8)),
            max_files=int(self._f(self.v_maxfiles, "File count", 1)) if self.v_use_maxfiles.get() else 0,
            max_seconds=secs, write_index=bool(self.v_index.get())))
        co = asdict(CoincidenceSettings(
            start_channel=int(self.v_c_start.get()), stop_channel=int(self.v_c_stop.get()),
            range_ns=self._f(self.v_c_range, "Range", 0.1), bin_ns=self._f(self.v_c_bin, "Bin width", 0.01),
            window_ns=self._f(self.v_c_window, "Window", 0), center_ns=self._f(self.v_c_center, "Expected delay"),
            falling_edges=bool(self.v_c_falling.get())))
        mon = asdict(MonitorSettings(
            ch_a=int(self.v_m_a.get()), ch_b=int(self.v_m_b.get()), level_a=self._f(self.v_m_la, "Threshold A"),
            level_b=self._f(self.v_m_lb, "Threshold B"), points=int(self._f(self.v_m_points, "Monitor points", 100)),
            bin_ns=self._f(self.v_m_bin, "Monitor bin", 0.01), window_ns=self._f(self.v_m_window, "Peak window", 0.1),
            rolling_s=self._f(self.v_m_roll, "Rolling window", 1)))
        return dict(connection=dict(resource=self.v_resource.get().strip() or "auto", simulate=bool(self.v_simulate.get())),
                    channels=chans, trigger=trig, acquisition=acq, output=out, coinc_enabled=bool(self.v_coinc.get()),
                    coincidence=co, monitor=mon,
                    appearance=dict(theme=self.v_theme.get(), accent1=self.accent, accent2=S.DEFAULT_ACCENT2))

    def _objects(self, s):
        chans = [ChannelConfig(**c) for c in s["channels"]]
        t = dict(s["trigger"])
        t["pattern"] = {int(k): v for k, v in t["pattern"].items()}
        t["pattern_levels"] = {int(k): v for k, v in t["pattern_levels"].items()}
        return (chans, TriggerConfig(**t), AcquisitionConfig(**s["acquisition"]), OutputConfig(**s["output"]),
                CoincidenceSettings(**s["coincidence"]) if s["coinc_enabled"] else None)

    def _saved_points(self, pts):
        """Points per channel actually saved: averaged records come back at 1,000 points."""
        from .scope import AVG_MAX_POINTS
        return min(pts, AVG_MAX_POINTS) if self.v_average.get() != "Off" else pts

    def update_derived(self):
        try:
            pts = int(float(self.v_points.get()))
            rate = SAMPLE_RATES[[fmt_rate(r) for r in SAMPLE_RATES].index(self.v_rate.get())]
            on = [cv["number"] for cv in self.ch_vars if cv["enabled"].get()]
            real = min(rate, max_rate_for(on)) if on else rate
            self._win_s = pts / real
            saved = self._saved_points(pts)
            per = saved * (14 + 8 * max(len(on), 1))
            if saved < pts:          # averaging: the same window, returned as 1,000 points
                self.v_window.set(f"{fmt_seconds_short(pts / real)} @ {fmt_rate(saved / (pts / real))}")
            else:
                self.v_window.set(f"{fmt_seconds_short(pts / real)} @ {fmt_rate(real)}")
            self.v_filesize.set(f"~{fmt_bytes(per)}")
            if self.v_use_maxfiles.get():
                try:
                    self.v_total.set(f"~{fmt_bytes(per * int(float(self.v_maxfiles.get())))}")
                except ValueError:
                    self.v_total.set("—")
            else:
                self.v_total.set("Open-ended")
            note = ""
            if saved < pts:
                note = (f"With averaging the scope returns {saved:,} points per channel, so each file holds "
                        f"{saved:,} points over the same {fmt_seconds_short(pts / real)} window.")
            elif on and real < rate:
                note = (f"With channels {', '.join(map(str, on))} on, the 6000 series runs at {fmt_rate(real)}. "
                        f"For 4 GSa/s, use at most one channel from 1 and 2, and one from 3 and 4.")
            self.lbl_rate_note.configure(text=note)
        except Exception:
            pass
        self.draw_timeline()
        self.update_tree()

    # ------------------------------------------------------------ connection
    def scan_resources(self):
        self.set_status("Looking for instruments…")
        self.update_idletasks()
        res = list_resources()
        self.cb_res.configure(values=["auto"] + res)
        k = find_keysight_usb(res)
        self.log(f"Found {len(res)} instrument(s)" + (f". Keysight scope at {k}" if k else ""))
        self.set_status("Idle")

    def toggle_connect(self):
        if self.scope is not None:
            self.disconnect()
        else:
            self.connect()

    def connect(self):
        if self.scope is not None:
            return True
        try:
            if self.v_simulate.get():
                self.scope = SimulatedScope()
            else:
                self.configure(cursor="watch")
                self.btn_connect.configure(text="Connecting…", state="disabled")
                self.set_status("Connecting…")
                self.update()
                self.scope = InfiniiVision(self.v_resource.get().strip() or "auto")
        except Exception as e:
            self.scope = None
            self.btn_connect.configure(text="Connect", state="normal")
            self.set_status("Idle")
            messagebox.showerror("Could Not Connect", f"{e}\n\nCheck the USB or network cable, that the scope is "
                                 "on, and that Keysight IO Libraries Suite is installed.")
            return False
        finally:
            self.configure(cursor="")
        parts = [p.strip() for p in self.scope.idn.split(",")]
        model = parts[1] if len(parts) > 1 else self.scope.idn
        col = GOOD if not self.scope.simulated else self.accent
        self.conn_dot.configure(fg_color=col)
        self.conn_title.configure(text=model)
        sn = parts[2] if len(parts) > 2 else "—"
        fw = parts[3] if len(parts) > 3 else "—"
        self.conn_sub.configure(text=("Simulated instrument" if self.scope.simulated else "Connected") + f" · S/N {sn}")
        # short lines, so the panel keeps its width and the address row and buttons do not move
        maker = parts[0].split()[0].title() if parts and parts[0] else ""
        res = str(self.scope.resource)
        link = "Simulated" if self.scope.simulated else ("USB" if res.upper().startswith("USB") else
                                                          "Network" if res.upper().startswith("TCPIP") else "VISA")
        self.inst_model.configure(text=model)
        self.inst_detail.configure(text=f"{maker} · Serial {sn}\nFirmware {fw} · {link}")
        self.inst_icon.configure(image=self.icon_img("instrument", color=col, size=30))
        self.btn_connect.configure(text="Disconnect", state="normal")
        self.set_status("Connected", GOOD)
        self.log(f"Connected: {self.scope.idn} ({self.scope.resource})")
        if not self.scope.simulated and len(parts) > 1 and "6" not in parts[1][:4]:
            self.log("Note: this app is written for the InfiniiVision 6000 series; other models may reject some commands.")
        return True

    def disconnect(self):
        if self.busy():
            messagebox.showinfo("Still Running", "Stop the collection or the live monitor first.")
            return
        try:
            self.scope.close()
        except Exception:
            pass
        self.scope = None
        self.conn_dot.configure(fg_color=SUBTLE)
        self.conn_title.configure(text="Not Connected")
        self.conn_sub.configure(text="Connect on the Instrument page")
        self.inst_model.configure(text="Not Connected")
        self.inst_detail.configure(text="Model, serial and firmware appear here")
        self.set_status("Idle")
        self.inst_icon.configure(image=self.icon_img("instrument", color=pick(SUBTLE), size=30))
        self.btn_connect.configure(text="Connect")
        self.log("Disconnected")

    def busy(self):
        return (self.collector is not None and self.collector.state == "running") or \
               (self.monitor is not None and not self.monitor.stop_event.is_set())

    # ------------------------------------------------------------ actions
    def test_trigger(self):
        if self.busy() or getattr(self, "_testing", False):
            return
        try:
            s = self.gather()
        except ValueError as e:
            messagebox.showerror("Check Settings", str(e))
            return
        if not self.connect():
            return
        chans, trig, acq, _, _ = self._objects(s)
        acq.timeout_s = min(acq.timeout_s, 5)
        self.v_trig_test.set("Testing. Taking 10 captures…")
        self._testing = True

        def work():
            try:
                errs = self.scope.configure(chans, trig, acq)
                ok, miss, t0 = 0, 0, time.time()
                for k in range(10):
                    self.after(0, lambda k=k, ok=ok: self.v_trig_test.set(
                        f"Testing. Capture {k + 1} of 10 ({ok} arrived so far)…"))
                    try:
                        self.scope.acquire()
                        ok, miss = ok + 1, 0
                    except Exception:
                        miss += 1
                        self.scope.recover()
                        if miss >= 2 and ok == 0:    # nothing is arriving: say so now instead of waiting
                            break
                tried = k + 1
                msg = f"{ok} of {tried} captures in {time.time() - t0:.1f} s  ·  {self.scope.trigger_readback()}"
                if ok == 0:
                    msg = (f"No trigger in {tried} tries of {acq.timeout_s:g} s each. Check that a signal reaches "
                           "the source channel and crosses the level, or turn on Auto Sweep.  ·  "
                           + self.scope.trigger_readback())
                if errs:
                    msg += "  ·  Scope reported: " + "; ".join(errs)
                self.scope.run()
            except Exception as e:
                msg = f"Test failed: {e}"
            self.after(0, lambda: self.v_trig_test.set(msg))
            self._testing = False
            self.log("Trigger test: " + msg)
        threading.Thread(target=work, daemon=True).start()

    def _free_run_name(self, out, trig, acq):
        """Never write into a folder that already holds a run: run1 becomes run2, run3, …"""
        from dataclasses import replace as dc_replace
        import re as _re
        now = dt.datetime.now()
        try:
            root = run_root(out, trig, acq, now)
        except Exception:
            return out
        if "{run}" not in out.folder_template or not os.path.exists(os.path.join(root, "run_info.json")):
            return out
        m = _re.match(r"^(.*?)(\d+)$", out.run_name)
        stem, n = (m.group(1), int(m.group(2))) if m else (out.run_name + "_", 1)
        new = out
        for k in range(n + 1, n + 1000):
            new = dc_replace(out, run_name=f"{stem}{k}")
            if not os.path.exists(os.path.join(run_root(new, trig, acq, now), "run_info.json")):
                break
        self.log(f"'{out.run_name}' already holds data from an earlier run, so this run is saved as "
                 f"'{new.run_name}'.")
        self.v_run.set(new.run_name)
        return new

    def start_run(self):
        if self.busy():
            self.log("Start ignored: a collection or the live monitor is already running.")
            return
        try:
            s = self.gather()
        except ValueError as e:
            messagebox.showerror("Check Settings", str(e))
            return
        chans, trig, acq, out, co = self._objects(s)
        if not any(c.enabled for c in chans):
            messagebox.showerror("Check Settings", "Turn on at least one channel on the Instrument page.")
            return
        if not out.base_dir:
            messagebox.showerror("Check Settings", "Choose a main folder on the Acquisition & Files page.")
            return
        if co:
            for ch in (co.start_channel, co.stop_channel):
                if not chans[ch - 1].enabled:
                    messagebox.showerror("Check Settings", f"The coincidence histogram uses CH{ch}. "
                                         "Turn that channel on, or change the channel on the Coincidence page.")
                    return
        if not out.max_files and not out.max_seconds:
            if not messagebox.askyesno("No Stop Limit", "No file or time limit is set, so the collection "
                                       "runs until you press Stop. Start anyway?"):
                return
        est = self._estimate_run_bytes(out, chans)
        try:
            os.makedirs(out.base_dir, exist_ok=True)
            free = shutil.disk_usage(out.base_dir).free
        except Exception:
            free = None
        if est and free is not None and est > 0.95 * free:
            if not messagebox.askyesno("Not Enough Disk Space", f"This run needs about {fmt_bytes(est)}, but only "
                                       f"{fmt_bytes(free)} is free on that drive. The run will stop when the disk "
                                       "is full. Start anyway?", icon="warning"):
                return
        if not self.connect():
            return
        out = self._free_run_name(out, trig, acq)
        S.save_last(self.gather())
        self.log("Starting collection…")
        self.collector = Collector(self.scope, chans, trig, acq, out, co, log=self.log)
        try:
            self.collector.start()
        except Exception as e:
            messagebox.showerror("Could Not Start", str(e))
            self.collector = None
            return
        self.set_running(True)
        keep_awake(True)
        self._last_preview_t = None
        self._ensure_page("run")
        self.clear_done()
        self._scope_placeholder()
        self.log(f"Saving to {self.collector.root}")
        if co is None:
            self._placeholder(self.fig_run, "The coincidence histogram is off.\nTurn it on from the Coincidence page.")
        else:
            self._placeholder(self.fig_run, "Building the histogram…")
        self.show_page("run")

    def _estimate_run_bytes(self, out, chans):
        on = sum(1 for c in chans if c.enabled)
        try:
            per = self._saved_points(int(float(self.v_points.get()))) * (14 + 8 * max(on, 1))
        except ValueError:
            return None
        if out.max_files:
            return per * out.max_files
        if out.max_seconds:
            return per * out.max_seconds * 40          # ~40 files/s is a generous upper rate
        return None

    def stop_run(self):
        if self.collector:
            self.collector.stop()
            self.btn_stop.configure(text="Stopping…", state="disabled")
            self.log("Stopping. Writing the captures already taken…")

    def open_folder(self):
        p = self.collector.root if self.collector and self.collector.root else self.v_base.get()
        if p and os.path.isdir(p):
            if sys.platform.startswith("win"):
                os.startfile(p)  # noqa
            else:
                webbrowser.open("file://" + p)

    def copy_path(self):
        p = self.collector.root if self.collector and self.collector.root else self.v_base.get()
        if p:
            self.clipboard_clear()
            self.clipboard_append(p)
            self.set_status("Path copied", GOOD)
            self.after(2500, lambda: self.busy() or self.set_status("Idle"))

    def browse_base(self):
        d = filedialog.askdirectory(initialdir=self.v_base.get() or os.path.expanduser("~"))
        if d:
            self.v_base.set(os.path.normpath(d))

    # monitor ------------------------------------------------------
    def toggle_monitor(self):
        if self.monitor and not self.monitor.stop_event.is_set():
            self.monitor.stop()
            self.btn_mon.configure(text="Start Monitor")
            self.log("Live monitor stopped")
            self.set_status("Idle")
            return
        if self.collector and self.collector.state == "running":
            messagebox.showinfo("Still Running", "Stop the collection first.")
            return
        try:
            s = self.gather()
        except ValueError as e:
            messagebox.showerror("Check Settings", str(e))
            return
        ms = MonitorSettings(**s["monitor"])
        if ms.ch_a == ms.ch_b:
            messagebox.showerror("Check Settings", "Choose two different channels.")
            return
        if self.v_m_save.get():
            ms.save_folder = os.path.join(s["output"]["base_dir"], "monitor")
        if not self.connect():
            return
        self.monitor = LiveMonitor(self.scope, [ChannelConfig(**c) for c in s["channels"]], ms, log=self.log)
        try:
            self.monitor.start()
        except Exception as e:
            messagebox.showerror("Could Not Start Monitor", str(e))
            self.monitor = None
            return
        self.btn_mon.configure(text="Stop Monitor")
        self.log(f"Live monitor started: CH{ms.ch_a} AND CH{ms.ch_b}")

    def clear_monitor(self):
        if self.monitor:
            with self.monitor.lock:
                self.monitor.delays.clear()
                self.monitor.recent.clear()

    # ------------------------------------------------------------ Rubidium spectroscopy
    def _page_spectroscopy(self, p):
        p.grid_columnconfigure(1, weight=1)
        p.grid_rowconfigure(0, weight=1)
        left = ScrollArea(self, p, width=340).inner
        left.grid(row=0, column=0, sticky="nsw")
        c = self.card(left, "Signals")
        c.outer.pack(fill="x", padx=8, pady=(4, PAD))
        self.label(c, "Trigger on the ramp's sync output and record the photodiode and the ramp. Each saved "
                      "file should hold one sweep.", muted=True, font=self.f_small, wraplength=280).pack(
            fill="x", pady=(0, 12))
        chs = ["1", "2", "3", "4"]
        self.field(c, "Photodiode channel", lambda f: self.seg(f, self.v_sp_sig, chs),
                   "The probe beam photodiode.").pack(fill="x")
        self.field(c, "Ramp channel", lambda f: self.seg(f, self.v_sp_ramp, ["Time"] + chs),
                   "The voltage sweeping the laser. Time uses the capture's time axis instead.").pack(fill="x", pady=(10, 0))
        self.field(c, "Reference photodiode", lambda f: self.seg(f, self.v_sp_ref, ["None"] + chs),
                   "Optional second probe beam without the pump. Its Doppler profile is subtracted.").pack(
            fill="x", pady=(10, 0))
        self.tip(self.switch(c, "Use the rising half of the ramp", self.v_sp_rising),
                 "Keeps one sweep direction so up and down sweeps are not mixed.").pack(anchor="w", pady=(12, 0))
        c = self.card(left, "Field Off & Field On")
        c.outer.pack(fill="x", padx=8, pady=(0, PAD))
        self.label(c, "Load a folder of sweeps for each. Field on is optional.", muted=True, font=self.f_small,
                   wraplength=280).pack(fill="x", pady=(0, 12))
        for key, text, var in (("off", "Load Field-Off Folder…", self.v_sp_off_info),
                               ("on", "Load Field-On Folder…", self.v_sp_on_info)):
            self.button(c, text, lambda k=key: self.sp_choose(k)).pack(fill="x", pady=(0 if key == "off" else 10, 0))
            self.label(c, var=var, muted=True, font=self.f_small, wraplength=280).pack(fill="x", pady=(4, 0))
        self.button(c, "Clear Field-On Folder", lambda: self.sp_clear("on"), "ghost").pack(anchor="w", pady=(8, 0))
        c = self.card(left, "Analysis")
        c.outer.pack(fill="x", padx=8, pady=(0, PAD))
        self.field(c, "Doppler background", lambda f: self.seg(f, self.v_sp_bg, ["None", "Reference", "Polynomial"]),
                   "Polynomial fits the broad Doppler dip under the narrow lines. Reference uses the second "
                   "photodiode.").pack(fill="x")
        g = ctk.CTkFrame(c, fg_color="transparent", corner_radius=0)
        g.pack(fill="x", pady=(10, 0))
        g.grid_columnconfigure((0, 1), weight=1, uniform="s")
        self.field(g, "Smoothing (points)", lambda f: self.entry(f, self.v_sp_smooth, 100),
                   "Moving average over this many points of the averaged spectrum.").grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.field(g, "Peak threshold (%)", lambda f: self.entry(f, self.v_sp_thr, 100),
                   "Smallest line kept, as a share of the tallest feature.").grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.field(c, "Frequency calibration", lambda f: self.option(f, self.v_sp_cal, SP.CALIBRATIONS, 260),
                   "Pick the hyperfine group in the sweep: its outermost lines set the MHz scale and every line "
                   "is named. Manual uses the MHz per volt below.").pack(fill="x", pady=(10, 0))
        self.field(c, "Manual MHz per volt", lambda f: self.entry(f, self.v_sp_mhz, 100)).pack(fill="x", pady=(10, 0))
        self.tip(self.switch(c, "Reverse frequency axis", self.v_sp_rev),
                 "Turn on if frequency falls as the ramp voltage rises.").pack(anchor="w", pady=(12, 0))
        self.button(c, "Analyze", self.sp_analyze, "primary").pack(fill="x", pady=(16, 0))
        self.button(c, "Export results…", self.sp_export).pack(fill="x", pady=(8, 0))
        self.label(c, var=self.v_sp_msg, muted=True, font=self.f_small, wraplength=280).pack(fill="x", pady=(8, 0))

        right = ctk.CTkFrame(p, fg_color="transparent", corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)
        hero = ctk.CTkFrame(right, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=R_CARD)
        hero.grid(row=0, column=0, sticky="ew", padx=8, pady=(4, PAD))
        hero.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="r")
        self.sp_vars = {}
        for j, (k, lab) in enumerate((("b", "Field Estimate"), ("n", "Lines Found"), ("w_off", "Width Off"),
                                      ("w_on", "Width On"))):
            cell = ctk.CTkFrame(hero, fg_color="transparent", corner_radius=0)
            cell.grid(row=0, column=j, sticky="sw", padx=(24 if j == 0 else 8, 8), pady=(18, 20))
            self.caption(cell, lab).pack(anchor="w")
            v = tk.StringVar(value="—")
            self.label(cell, var=v, font=self.f_stat).pack(anchor="w", pady=(2, 0))
            self.sp_vars[k] = v
        c = self.card(right, "Spectrum", row=1, column=0, sticky="nsew", padx=8, pady=(0, 8), pad=16)
        self.fig_spec, self.canvas_spec = self.figure(c, 3.2)
        self.canvas_spec.get_tk_widget().configure(height=160)   # may shrink; grows to fill the card
        c = self.card(right, "Lines", row=2, column=0, sticky="nsew", padx=8, pady=(8, 0), pad=16)
        self.txt_spec = self.textbox(c, lines=5, wrap="none")
        self.txt_spec.outer.pack(fill="both", expand=True)

    def _sp_col(self, n):
        cv = self.ch_vars[int(n) - 1]
        return cv["name"].get().strip() or f"CH{n}"

    def _sp_settings(self):
        g = self.v_sp_ramp.get()
        ref = self.v_sp_ref.get()
        return SP.SpecSettings(
            signal=self._sp_col(self.v_sp_sig.get()), ramp="" if g == "Time" else self._sp_col(g),
            reference="" if ref == "None" else self._sp_col(ref), rising_only=bool(self.v_sp_rising.get()),
            background=self.v_sp_bg.get(), smooth=int(self._f(self.v_sp_smooth, "Smoothing", 1, 500)),
            threshold_pct=self._f(self.v_sp_thr, "Peak threshold", 0.1, 100), calibration=self.v_sp_cal.get(),
            mhz_per_v=self._f(self.v_sp_mhz, "MHz per volt"), reverse=bool(self.v_sp_rev.get()))

    def sp_choose(self, key):
        d = filedialog.askdirectory(title="Choose a folder of laser sweeps (sub-folders are included)",
                                    initialdir=self.v_base.get() or os.path.expanduser("~"))
        if not d:
            return
        n = len(glob.glob(os.path.join(d, "**", "cap_*.csv"), recursive=True))
        if not n:
            messagebox.showerror("No Capture Files", "That folder has no cap_*.csv files.")
            return
        self.sp_dirs[key] = d
        (self.v_sp_off_info if key == "off" else self.v_sp_on_info).set(f"{os.path.basename(d)} · {n:,} sweeps")

    def sp_clear(self, key):
        self.sp_dirs[key] = None
        self.v_sp_on_info.set("No folder loaded (optional)")

    def sp_analyze(self):
        if not self.sp_dirs["off"]:
            messagebox.showinfo("Load Sweeps First", "Load a field-off folder of laser sweeps first.")
            return
        try:
            s = self._sp_settings()
        except ValueError as e:
            messagebox.showerror("Check Settings", str(e))
            return
        if s.background == "Reference" and not s.reference:
            messagebox.showerror("Check Settings", "Choose a reference photodiode, or another background.")
            return
        dirs = dict(self.sp_dirs)
        self.v_sp_msg.set("Averaging sweeps…")

        def prog(i, n):
            self.after(0, lambda: self.v_sp_msg.set(f"Averaging sweep {i:,} of {n:,}…"))

        def work():
            try:
                off = SP.load_folder(dirs["off"], s, prog)
                cal = SP.process(off, s)
                SP.match_lines(off.peaks, s.calibration)
                on = rows = None
                if dirs["on"]:
                    on = SP.load_folder(dirs["on"], s, prog)
                    SP.process(on, s, cal)        # same frequency scale as field off
                    SP.match_lines(on.peaks, s.calibration)
                    rows = SP.compare(off, on) if cal else []
                res = dict(off=off, on=on, rows=rows, cal=cal, s=s,
                           b=SP.field_estimate(rows) if rows else None)
            except Exception as e:
                self.after(0, lambda e=e: (self.v_sp_msg.set(""), messagebox.showerror("Could Not Analyze", str(e))))
                return
            self.sp_result = res
            self.after(0, lambda: (self.v_sp_msg.set(f"Done. {off.n_files:,} field-off sweeps"
                                                     + (f" and {on.n_files:,} field-on sweeps." if on else ".")),
                                   self.draw_spectroscopy()))
        threading.Thread(target=work, daemon=True).start()

    def draw_spectroscopy(self):
        r = self.sp_result
        if not r:
            return
        self._style_mpl()
        off, on, s = r["off"], r["on"], r["s"]
        c_off, c_on, mu = pick(DATA), self.accent, pick(MUTED)
        fig = self.fig_spec
        fig.clear()
        gs = fig.add_gridspec(2, 1, height_ratios=[1, 3], hspace=0.08)
        ax0 = fig.add_subplot(gs[0])
        ax1 = fig.add_subplot(gs[1], sharex=ax0)
        for sp, col, lab in ((off, c_off, "Field Off"), (on, c_on, "Field On")):
            if sp is None:
                continue
            ax0.plot(sp.f, sp.y, color=col, lw=1.2, label=lab)
            ax0.plot(sp.f, sp.bg, color=col, lw=1, ls="--", alpha=0.7)
            ax1.plot(sp.f, sp.resid, color=col, lw=1.4, label=lab)
            for pk in sp.peaks:
                ax1.plot(pk["f"], pk["height"], "o", ms=5, color=col, mec=pick(CARD), mew=1.2)
        if s.calibration in SP.GROUPS and r["cal"]:
            top = max(off.resid.max(), on.resid.max() if on is not None else 0)
            for lab, f in SP.expected_lines(s.calibration):
                ax1.axvline(f, color=mu, lw=0.6, ls=":", zorder=0)
                ax1.text(f, top * 1.04, lab, rotation=90, ha="center", va="bottom", fontsize=7, color=mu)
            ax1.set_ylim(top=top * 1.35)
        ax0.set_ylabel("Raw (V)")
        ax0.tick_params(labelbottom=False)
        ax1.set_ylabel("Lines (V)")
        ax1.set_xlabel(off.f_label)
        ax0.legend(loc="upper center", ncol=2, fontsize=8)
        for ax in (ax0, ax1):
            ax.grid(alpha=0.35, lw=0.6)
        try:
            fig.set_layout_engine("constrained")   # margins follow the tick labels at any window size
        except Exception:
            fig.subplots_adjust(left=0.1, right=0.98, top=0.97, bottom=0.12)
        self.canvas_spec.draw_idle()
        unit = "MHz" if r["cal"] else off.x_label.split("(")[-1].rstrip(")")

        def med_w(sp):
            return f"{np.median([p['fwhm_f'] for p in sp.peaks]):.3g} {unit}" if sp and sp.peaks else "—"
        self.sp_vars["n"].set(f"{len(off.peaks)}" + (f" / {len(on.peaks)}" if on is not None else ""))
        self.sp_vars["w_off"].set(med_w(off))
        self.sp_vars["w_on"].set(med_w(on))
        self.sp_vars["b"].set("—" if r["b"] is None else f"≈ {r['b']:.2g} G")
        lines = [f"{'Line':<7}{'Off':>9}{'FWHM':>7}{'On':>9}{'FWHM':>7}{'Shift':>7}   ({unit})"]
        rows = {round(x["f_off"], 6): x for x in (r["rows"] or [])}
        for pk in off.peaks:
            x = rows.get(round(pk["f"], 6))
            lines.append(f"{pk.get('line', ''):<7}{pk['f']:>9.4g}{pk['fwhm_f']:>7.3g}"
                         + (f"{x['f_on']:>9.4g}{x['fwhm_on']:>7.3g}{x['shift']:>+7.2g}" if x else ""))
        import textwrap
        notes = []
        if not off.peaks:
            notes.append("No lines stood out above the noise in the field-off sweeps.")
        if off.note:
            notes.append(off.note)
        if r["b"] is not None:
            notes.append("Field estimate: median added width / (2 × 1.40 MHz/G), assuming g ≈ 1. "
                         "Treat it as an order of magnitude, not a measurement.")
        elif not r["cal"] and on is not None and not off.note:
            notes.append("Choose a frequency calibration to compare widths in MHz and estimate the field.")
        for n in notes:          # the table box does not wrap, so wrap the notes here
            lines += [""] + textwrap.wrap(n, 52)
        self.txt_spec.delete("1.0", "end")
        self.txt_spec.insert("end", "\n".join(lines))

    def sp_export(self):
        r = self.sp_result
        if not r:
            messagebox.showinfo("Nothing to Export", "Analyze a folder first.")
            return
        d = filedialog.askdirectory(title="Choose where to save the rubidium spectroscopy results",
                                    initialdir=self.sp_dirs["off"] or os.path.expanduser("~"))
        if not d:
            return
        try:
            SP.save_results(d, r["off"], r["on"], r["rows"] or [], r["b"] or 0.0)
            self.fig_spec.savefig(os.path.join(d, "rb_spectroscopy.png"), dpi=200)
        except OSError as e:
            messagebox.showerror("Could Not Save", str(e))
            return
        self.v_sp_msg.set(f"Saved spectra, peaks and plot to {d}")
        self.log(f"Rubidium spectroscopy results saved to {d}")

    # analysis -----------------------------------------------------
    def analyze_existing(self):
        d = filedialog.askdirectory(title="Choose a folder of capture files (sub-folders are included)",
                                    initialdir=self.v_base.get() or os.path.expanduser("~"))
        if not d:
            return
        files = sorted(glob.glob(os.path.join(d, "**", "cap_*.csv"), recursive=True))
        if not files:
            messagebox.showerror("No Capture Files", "That folder has no cap_*.csv files. Choose the run folder "
                                 "or one of its batch folders.")
            return
        try:
            _, cols, _ = read_capture_csv(files[0])
        except Exception as e:
            messagebox.showerror("Could Not Read", str(e))
            return
        names = list(cols)
        dlg = ctk.CTkToplevel(self, fg_color=CARD)
        dlg.title("Analyze Saved Folder")
        dlg.transient(self)
        vs, vp = tk.StringVar(value=names[-1]), tk.StringVar(value=names[0])
        ts, tp = tk.StringVar(value="1.0"), tk.StringVar(value="1.0")
        fr = ctk.CTkFrame(dlg, fg_color="transparent", corner_radius=0)
        fr.pack(padx=24, pady=20)
        self.label(fr, f"{len(files):,} files found", font=self.f_card).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))
        for r, (lab, var, tv) in enumerate((("Start Column", vs, ts), ("Stop Column", vp, tp)), start=1):
            self.label(fr, lab, muted=True).grid(row=r, column=0, sticky="w", pady=4)
            self.option(fr, var, names, 170).grid(row=r, column=1, padx=8)
            self.label(fr, "Threshold (V)", muted=True).grid(row=r, column=2, padx=(8, 4))
            self.entry(fr, tv, 64).grid(row=r, column=3)

        def go():
            try:
                co = CoincidenceSettings(**self.gather()["coincidence"])
                thr_s, thr_p = float(ts.get()), float(tp.get())
            except ValueError as e:
                messagebox.showerror("Check Settings", str(e))
                return
            dlg.destroy()
            start, stop = vs.get(), vp.get()
            self.offline_names = (start, stop)

            def prog(i, n):
                self.after(0, lambda: self.v_off.set(f"Analyzing {i:,} of {n:,} files…"))

            def work():
                acc = analyze_folder(d, start, stop, co, thr_s, thr_p, progress=prog)
                self.offline_acc = acc
                try:
                    acc.save(d, prefix="offline_coincidence", names=(start, stop))
                except Exception:
                    pass
                self.after(0, lambda: (self.v_off.set(f"Done. {acc.n_captures:,} files analyzed. Results were "
                                                      f"saved as offline_coincidence files in that folder."),
                                       self.draw_analysis(acc, (start, stop))))
            threading.Thread(target=work, daemon=True).start()
        self.button(fr, "Analyze files", go, "primary", width=140).grid(row=3, column=0, columnspan=4, pady=(16, 0))
        self._center_on_window(dlg)

    def _center_on_window(self, win):
        """Place a small dialog over the middle of the main window instead of the screen corner."""
        try:
            win.update_idletasks()
            x = self.winfo_rootx() + (self.winfo_width() - win.winfo_width()) // 2
            y = self.winfo_rooty() + (self.winfo_height() - win.winfo_height()) // 3
            tk.Toplevel.wm_geometry(win, f"+{max(0, x)}+{max(0, y)}")
            win.lift()
            win.focus_force()
        except Exception:
            pass

    def draw_analysis(self, acc, names):
        if acc is None or acc.n_captures == 0:
            return
        self._ensure_page("coincidence")
        self._style_mpl()
        plot_histogram(self.fig_ana, acc, names, colors=self._plot_colors())
        self.canvas_ana.draw_idle()
        plot_singles(self.fig_sing, acc, names, block=max(1, acc.n_captures // 60), colors=self._plot_colors())
        self.canvas_sing.draw_idle()
        st = acc.window_stats()
        if st["start_rate_cps"] == 0 or st["stop_rate_cps"] == 0:
            # no pulses on a channel: g² is undefined, so explain instead of showing "nan"
            quiet = [n for n, r in ((names[0], st["start_rate_cps"]), (names[1], st["stop_rate_cps"])) if r == 0]
            for k in ("g2", "p", "ul"):
                self.res_vars[k].set("—")
            self.res_vars["counts"].set(f"{st['counts']} / —")
            self.txt_stats.delete("1.0", "end")
            self.txt_stats.insert("end", f"Captures          {st['captures']:,}\n\nNo pulses found on "
                                  + " or ".join(quiet) + ".\n\nCheck the edge thresholds\n(Instrument page) and "
                                  "the\nFalling Edges switch, then\nanalyze again.")
            return
        self.res_vars["g2"].set(f"{st['g2']:.2f} ± {st['g2_err']:.2f}")
        self.res_vars["counts"].set(f"{st['counts']} / {st['expected']:.1f}")
        self.res_vars["p"].set("< 1e-15" if st["p_value"] < 1e-15 else f"{st['p_value']:.2g}")
        self.res_vars["ul"].set(f"{st['upper_limit_95_per_start']:.1e}")
        lines = [f"Captures          {st['captures']:,}",
                 f"{names[0][:10]:<10} rate   {st['start_rate_cps'] / 1e3:,.1f} kcps",
                 f"{names[1][:10]:<10} rate   {st['stop_rate_cps'] / 1e3:,.1f} kcps",
                 f"Window            {st['window']}",
                 f"Counts/expected   {st['counts']} / {st['expected']:.2f}",
                 f"g²(window)        {st['g2']:.3f} ± {st['g2_err']:.3f}",
                 f"p (excess)        {st['p_value']:.3g}",
                 f"Excess per start  {st['excess_per_start']:.2e}",
                 f"95% upper limit   {st['upper_limit_95_per_start']:.2e}",
                 f"Best cluster      {st['best_cluster_counts']} at {st['best_cluster_ns']:+.2f} ns",
                 f"  expected {st['best_cluster_expected']:.1f}, global p ≈ {st['best_cluster_global_p']:.2g}",
                 "", "g² > 1 bunched/correlated · g² < 1 antibunched"]
        self.txt_stats.delete("1.0", "end")
        self.txt_stats.insert("end", "\n".join(lines))

    def save_plots(self):
        d = filedialog.askdirectory(title="Choose where to save the plots")
        if not d:
            return
        for key in ("coincidence", "monitor"):
            self._ensure_page(key)
        self.fig_ana.savefig(os.path.join(d, "coincidence_g2.png"), dpi=200)
        self.fig_sing.savefig(os.path.join(d, "singles.png"), dpi=200)
        self.fig_mon.savefig(os.path.join(d, "live_monitor.png"), dpi=200)
        self.log(f"Plots saved to {d}")
        self.v_off.set(f"Saved 3 plots to {d}")

    # presets ------------------------------------------------------
    def save_preset(self):
        try:
            s = self.gather()
        except ValueError as e:
            messagebox.showerror("Check Settings", str(e))
            return
        p = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Preset", "*.json")])
        if p:
            S.save_preset(p, s)
            self.log(f"Preset saved: {p}")

    def load_preset(self):
        p = filedialog.askopenfilename(filetypes=[("Preset", "*.json")])
        if p:
            try:
                self._load_into_vars(S.load_preset(p))
                self.log(f"Preset loaded: {p}")
            except Exception as e:
                messagebox.showerror("Could Not Load Preset", str(e))

    def restore_defaults(self):
        if messagebox.askyesno("Reset All Settings", "Reset every setting to its default value? "
                               "Your saved presets are not affected.", icon="warning"):
            self._load_into_vars(S.normalize({}))
            self.log("All settings reset to defaults")

    # ------------------------------------------------------------ periodic update
    def log(self, msg):
        self.log_q.put(f"{time.strftime('%H:%M:%S')}  {msg}")

    def set_status(self, text, color=None):
        self.v_status.set(text)
        self.status_dot.configure(fg_color=color or SUBTLE)
        self.status_lbl.configure(text_color=TEXT if color else MUTED)

    @staticmethod
    def _progress_frac(c, st):
        frac = 0.0
        if c.out.max_files:
            frac = max(frac, st["written"] / c.out.max_files)
        if c.out.max_seconds:
            frac = max(frac, st["elapsed"] / c.out.max_seconds)
        return frac

    def _tick(self):
        self._watch_restore()
        if "run" in self._built:
            try:
                while True:
                    m = self.log_q.get_nowait()
                    self.txt_log.insert("end", m + "\n")
                    self.txt_log.see("end")
            except queue.Empty:
                pass
        c = self.collector
        if c is not None and c.t_start:
            self._ensure_page("run")
            st = c.stats()
            sv = self.stat_vars
            sv["written"].set(f"{st['written']:,}")
            sv["fps"].set(f"{st['fps'] if st['state'] == 'running' else st['avg_fps']:.1f}")   # average once done
            sv["avg_fps"].set(f"{st['avg_fps']:.1f}")
            sv["elapsed"].set(fmt_time(st["elapsed"]))
            sv["eta"].set(fmt_time(st["eta"]) if st["state"] == "running" else "—")
            sv["errors"].set(f"{st['errors']}")
            sv["bytes"].set(fmt_bytes(st["bytes"]))
            sv["free"].set(fmt_bytes(st["free_bytes"]))
            self.update_hero(c, st)
            self.draw_preview()
            if st["state"] == "running":
                left = f" · {fmt_time(st['eta'])} left" if st["eta"] is not None else ""
                self.set_status(f"Collecting · {st['fps']:.1f} files/s{left}", GOOD)
                if c.acc is not None and c.acc.n_captures and int(time.time()) % 2 == 0:
                    with c.lock:
                        self._style_mpl()
                        plot_histogram(self.fig_run, c.acc, (c._label(c.acc.s.start_channel),
                                                             c._label(c.acc.s.stop_channel)), show_g2=False,
                                       colors=self._plot_colors())
                    self.canvas_run.draw_idle()
            elif st["state"] == "finished" and not getattr(c, "_ui_done", False):
                c._ui_done = True
                keep_awake(False)
                self.btn_stop.configure(text="Stop Collection", state="normal")
                self.set_running(False)
                self.hero_bar.set(1.0 if (c.out.max_files or c.out.max_seconds) else self.hero_bar.get())
                ok = st["errors"] == 0 or st["written"] > 0
                self.show_done(ok)
                self.log(f"Finished. {st['written']:,} files saved. {st['stop_reason']}")
                self.set_status(f"Finished · {st['written']:,} files saved", GOOD)
                if c.acc is not None and c.acc.n_captures:
                    names = (c._label(c.acc.s.start_channel), c._label(c.acc.s.stop_channel))
                    self.offline_acc, self.offline_names = c.acc, names
                    self.draw_analysis(c.acc, names)
                    plot_histogram(self.fig_run, c.acc, names, show_g2=False, colors=self._plot_colors())
                    self.canvas_run.draw_idle()
        m = self.monitor
        if m is not None and m.t0 and not m.stop_event.is_set():
            self.set_status("Live monitor running", GOOD)
            if int(time.time() * 2) % 2 == 0:
                self.draw_monitor()
        self.after(500, self._tick)

    def draw_monitor(self):
        m = self.monitor
        rec, tot = m.snapshot(recent_only=True), m.snapshot(recent_only=False)
        self._style_mpl()
        fig = self.fig_mon
        fig.clear()
        axs = fig.subplots(2, 1, sharex=True)
        for ax, snap, title in ((axs[0], rec, f"Last {m.ms.rolling_s:g} s"), (axs[1], tot, "Since start")):
            e, h = snap["edges"], snap["counts"]
            ctr = 0.5 * (e[1:] + e[:-1])
            ax.bar(ctr, h, width=(e[1] - e[0]) * 0.85, color=pick(DATA))
            if snap.get("baseline"):
                ax.axhline(snap["baseline"], color=pick(MUTED), ls="--", lw=1)
            ax.set_title(f"{title} · {snap['n']:,} coincidences", loc="left")
            ax.set_ylabel("Counts per Bin")
            ax.grid(alpha=0.5, axis="y")
        axs[1].set_xlabel(f"Delay t(CH{m.ms.ch_b}) − t(CH{m.ms.ch_a}) (ns)")
        fig.tight_layout()
        self.canvas_mon.draw_idle()
        v = rec.get("verdict", "")
        color = {"PEAK": GOOD, "maybe": self.accent}.get(v, TEXT)
        self.v_m_verdict.set({"PEAK": "Peak Found", "maybe": "Maybe", "no peak": "No Peak"}.get(v, tc(v)))
        if "best_ns" in rec:
            self.v_m_detail.set(f"Best {rec['best_counts']} counts at {rec['best_ns']:+.1f} ns vs {rec['expected']:.1f} "
                                f"expected · {rec['rate']:.1f} coincidences/s")
        else:
            self.v_m_detail.set(f"Collecting. {rec['n']} coincidences so far.")
        self.lbl_verdict.configure(text_color=color)
        self.verdict_card.configure(border_color=color if v in ("PEAK", "maybe") else BORDER)
        lines = [f"Rate          {rec['rate']:.1f} /s",
                 "Pulse widths  A " + _ns(rec['width_a']) + " · B " + _ns(rec['width_b']),
                 f"Timeouts      {rec['timeouts']}"]
        for lab, snap in (("Recent", rec), ("Total", tot)):
            if "best_ns" in snap:
                lines += [f"{lab:<7} {snap['best_counts']} at {snap['best_ns']:+.2f} ns vs {snap['expected']:.1f}",
                          f"        p ≈ {snap['p']:.2g} · excess {100 * snap['excess_frac']:.1f}%"]
        self.txt_mon.delete("1.0", "end")
        self.txt_mon.insert("end", "\n".join(lines))

    # ------------------------------------------------------------ close
    def on_close(self):
        if self.busy():
            if not messagebox.askyesno("Quit InfiniiVision-DAQ", "A collection or the live monitor is running. "
                                       "Stop it and quit? Captures already taken are saved first."):
                return
        self.withdraw()                     # disappear at once; finish the clean-up out of sight
        self.update_idletasks()
        if self.collector and self.collector.state == "running":
            self.collector.stop()
            self.collector.wait(10)
        if self.monitor:
            self.monitor.stop()
        try:
            S.save_last(self.gather())
        except Exception:
            pass
        if self.scope:
            try:
                self.scope.close()
            except Exception:
                pass
        self.quit()


def main():
    load_fonts()
    app = App()
    app.mainloop()
    # Settings are saved and the instrument is closed in on_close; skip slow interpreter and Tk teardown.
    try:
        sys.stdout and sys.stdout.flush()
    except Exception:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
