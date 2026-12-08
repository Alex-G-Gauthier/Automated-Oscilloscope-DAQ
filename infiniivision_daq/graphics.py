"""Small illustrations drawn with Pillow (trigger-type cards, theme tiles)."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

K = 3  # supersampling


def _rgba(h, a=255):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)


def _new(w, h):
    return Image.new("RGBA", (w * K, h * K), (0, 0, 0, 0)), ImageDraw.Draw(Image.new("RGBA", (1, 1)))


def _done(img, w, h):
    return img.resize((w, h), Image.LANCZOS)


def _dashed(d, y, x0, x1, color, width, dash=10, gap=8):
    x = x0
    while x < x1:
        d.line([(x, y), (min(x + dash, x1), y)], fill=color, width=width)
        x += dash + gap


def trigger_art(kind, line, muted, accent, w=220, h=92):
    img = Image.new("RGBA", (w * K, h * K), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    W, H = w * K, h * K
    lw = 3 * K
    L, M, A = _rgba(line), _rgba(muted, 150), _rgba(accent)
    lo, hi = H * .74, H * .26
    if kind == "Edge":
        lvl = H * .5
        _dashed(d, lvl, W * .04, W * .96, M, K * 2, 8 * K, 6 * K)
        d.line([(W * .06, lo), (W * .44, lo), (W * .50, hi), (W * .94, hi)], fill=L, width=lw, joint="curve")
        x = W * .47
        r = 6 * K
        d.ellipse([x - r, lvl - r, x + r, lvl + r], fill=A)
        d.polygon([(x - 7 * K, H * .06), (x + 7 * K, H * .06), (x, H * .17)], fill=A)
    elif kind == "Pattern":
        a1, a2 = _rgba(accent), L
        d.rectangle([W * .44, H * .08, W * .58, H * .92], fill=_rgba(accent, 45))
        y1l, y1h, y2l, y2h = H * .44, H * .14, H * .88, H * .58
        d.line([(W * .06, y1l), (W * .34, y1l), (W * .36, y1h), (W * .58, y1h), (W * .60, y1l), (W * .94, y1l)],
               fill=a1, width=lw, joint="curve")
        d.line([(W * .06, y2l), (W * .42, y2l), (W * .44, y2h), (W * .70, y2h), (W * .72, y2l), (W * .94, y2l)],
               fill=a2, width=lw, joint="curve")
    elif kind == "Pulse width":
        d.line([(W * .06, lo), (W * .36, lo), (W * .38, hi), (W * .62, hi), (W * .64, lo), (W * .94, lo)],
               fill=L, width=lw, joint="curve")
        y = H * .12
        d.line([(W * .38, y), (W * .62, y)], fill=A, width=K * 2)
        for x, s in ((W * .38, 1), (W * .62, -1)):
            d.polygon([(x, y), (x + s * 9 * K, y - 5 * K), (x + s * 9 * K, y + 5 * K)], fill=A)
            d.line([(x, y - 7 * K), (x, y + 7 * K)], fill=A, width=K * 2)
    else:  # Free-run
        pts = []
        for i in range(161):
            x = W * .06 + i * (W * .88) / 160
            t = i / 160
            y = H * .5 - H * .26 * math.sin(t * 2 * math.pi * 2.5) * (0.75 + 0.25 * math.sin(t * 17))
            pts.append((x, y))
        d.line(pts, fill=L, width=lw, joint="curve")
        for x in (W * .30, W * .62):
            d.line([(x, H * .08), (x, H * .92)], fill=M, width=K)
    return _done(img, w, h)


def theme_tile(mode, accent, w=132, h=84):
    img = Image.new("RGBA", (w * K, h * K), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    W, H = w * K, h * K
    pal = {"Dark": ("#0e1116", "#12161d", "#1f2530", "#e9edf5"),
           "Light": ("#ffffff", "#eef0f4", "#e1e4ea", "#0f172a")}

    def draw(region, p):
        x0, x1 = region
        bg, card, bd, tx = (_rgba(c) for c in p)
        d.rounded_rectangle([x0, 0, x1, H - 1], radius=10 * K, fill=card)
        d.rectangle([x0 + 0, 0, x0 + (x1 - x0) * .28, H - 1], fill=bg)
        for i in range(3):
            y = H * (.22 + i * .14)
            d.rounded_rectangle([x0 + W * .04, y, x0 + (x1 - x0) * .24, y + H * .06], radius=K * 2,
                                fill=_rgba(accent) if i == 0 else bd)
        cx = x0 + (x1 - x0) * .34
        d.rounded_rectangle([cx, H * .18, x1 - W * .05, H * .50], radius=6 * K, fill=bg, outline=bd, width=K)
        d.rounded_rectangle([cx, H * .58, x1 - W * .05, H * .84], radius=6 * K, fill=bg, outline=bd, width=K)
        d.rounded_rectangle([cx + W * .04, H * .28, cx + W * .22, H * .34], radius=K * 2, fill=tx)

    if mode == "System":
        img2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img2)
        draw((0, W - 1), pal["Light"])
        left = img2.copy()
        img2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img2)
        draw((0, W - 1), pal["Dark"])
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).polygon([(W * .55, 0), (W, 0), (W, H), (W * .45, H)], fill=255)
        left.paste(img2, (0, 0), mask)
        img = left
    else:
        draw((0, W - 1), pal[mode])
    return _done(img, w, h)
