"""Small line icons drawn with Pillow, so the app looks the same on every Windows version."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

S = 4  # supersampling factor


def _canvas(size):
    n = size * S
    return Image.new("RGBA", (n, n), (0, 0, 0, 0)), n


def _finish(img, size):
    return img.resize((size, size), Image.LANCZOS)


def _w(n):
    return max(2, int(n * 0.085))


def instrument(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    d.rounded_rectangle([n * .08, n * .16, n * .92, n * .80], radius=n * .12, outline=color, width=w)
    pts = [(n * .18 + i * n * .64 / 40, n * .48 - n * .16 * math.sin(i / 40 * 2 * math.pi * 1.5)) for i in range(41)]
    d.line(pts, fill=color, width=w, joint="curve")
    d.line([(n * .32, n * .90), (n * .68, n * .90)], fill=color, width=w)
    return _finish(img, size)


def trigger(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    d.line([(n * .08, n * .78), (n * .42, n * .78), (n * .42, n * .22), (n * .92, n * .22)], fill=color, width=w, joint="curve")
    d.polygon([(n * .42, n * .40), (n * .30, n * .56), (n * .54, n * .56)], fill=color)
    d.line([(n * .08, n * .50), (n * .22, n * .50)], fill=color, width=max(1, w // 2))
    return _finish(img, size)


def sliders(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    for y, x in ((.24, .62), (.50, .34), (.76, .70)):
        d.line([(n * .10, n * y), (n * .90, n * y)], fill=color, width=w)
        r = n * .095
        d.ellipse([n * x - r, n * y - r, n * x + r, n * y + r], fill=(0, 0, 0, 0), outline=color, width=w)
    return _finish(img, size)


def folder(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    d.line([(n * .10, n * .80), (n * .10, n * .20), (n * .38, n * .20), (n * .48, n * .32), (n * .90, n * .32),
            (n * .90, n * .80), (n * .10, n * .80)], fill=color, width=w, joint="curve")
    d.line([(n * .10, n * .44), (n * .90, n * .44)], fill=color, width=w)
    return _finish(img, size)


def play(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    d.ellipse([n * .08, n * .08, n * .92, n * .92], outline=color, width=w)
    d.polygon([(n * .40, n * .30), (n * .40, n * .70), (n * .72, n * .50)], fill=color)
    return _finish(img, size)


def bars(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    for x, h in ((.14, .25), (.32, .40), (.50, .80), (.68, .40), (.86, .25)):
        d.rounded_rectangle([n * (x - .07), n * (.88 - h), n * (x + .07), n * .88], radius=n * .03, fill=color)
    return _finish(img, size)


def pulse(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    d.line([(n * .06, n * .55), (n * .30, n * .55), (n * .40, n * .20), (n * .54, n * .84), (n * .64, n * .44),
            (n * .70, n * .55), (n * .94, n * .55)], fill=color, width=w, joint="curve")
    return _finish(img, size)


def gear(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    c = n / 2
    pts = []
    for i in range(16):
        r = n * (.44 if i % 2 == 0 else .34)
        for k in (-.5, .5):
            a = (i + k * .9) / 16 * 2 * math.pi
            pts.append((c + r * math.cos(a), c + r * math.sin(a)))
    d.polygon(pts, outline=color, width=w)
    r = n * .13
    d.ellipse([c - r, c - r, c + r, c + r], outline=color, width=w)
    return _finish(img, size)


def info(color, size=20):
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    d.ellipse([n * .08, n * .08, n * .92, n * .92], outline=color, width=w)
    d.line([(n * .5, n * .44), (n * .5, n * .72)], fill=color, width=w)
    r = n * .06
    d.ellipse([n * .5 - r, n * .28 - r, n * .5 + r, n * .28 + r], fill=color)
    return _finish(img, size)


def atom(color, size=20):
    """An atom: three electron orbits around a nucleus (rubidium spectroscopy)."""
    img, n = _canvas(size)
    d = ImageDraw.Draw(img)
    w = _w(n)
    w = max(2, int(w * .8))
    c, a, b = n / 2, n * .46, n * .16
    for ang in (0, 60, 120):
        t = math.radians(ang)
        pts = [(c + a * math.cos(u) * math.cos(t) - b * math.sin(u) * math.sin(t),
                c + a * math.cos(u) * math.sin(t) + b * math.sin(u) * math.cos(t))
               for u in (2 * math.pi * k / 90 for k in range(91))]
        d.line(pts, fill=color, width=w, joint="curve")
    r = n * .10
    d.ellipse([c - r, c - r, c + r, c + r], fill=color)
    return _finish(img, size)


ICONS = dict(instrument=instrument, trigger=trigger, acquisition=sliders, files=folder, run=play,
             coincidence=bars, monitor=pulse, spectroscopy=atom, settings=gear, about=info)
