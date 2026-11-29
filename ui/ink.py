"""
ink.py — Clicky's hand-drawn look for the overlay ("Clicky Ink" theme).

Everything Clicky draws on screen goes through here so it feels like one
person with one marker drew it:

* geometry  — rough_line / rough_ellipse / rough_rect / arrow_head turn exact
              shapes into slightly imperfect strokes (a gentle bow, small
              wobble, corners that overshoot like a quick marker sketch).
* InkStroke — a stroke that draws itself in with a pen reveal and can erase
              itself backwards.
* theme     — colours and fonts.

Strokes are deterministic per shape (seeded from the coordinates), so a mark
redrawn in the same place looks the same.
"""

from __future__ import annotations

import math
import random
import time
import tkinter as tk
import tkinter.font as tkfont

# ── Theme ─────────────────────────────────────────────────────────────────────
INK = "#FF5A36"          # vermilion marker: arrows, rings, boxes
INK_SOFT = "#FFB199"     # bleed under the main stroke
TEAL = "#14B8A6"         # secondary ink: lines, second items
MARKER = "#FFE14D"       # highlighter
PAPER = "#FFF7E6"        # cards and bubbles
PAPER_EDGE = "#2B2118"   # card outline / text ink
SHADOW = "#1A130D"

_FONT_CACHE: dict = {}


def hand_font(size: int = 13, weight: str = "normal"):
    """Handwriting font (Ink Free ships with Windows 10/11), with fallbacks."""
    key = (size, weight)
    if key not in _FONT_CACHE:
        fams = set(tkfont.families())
        family = next((f for f in ("Ink Free", "Segoe Print", "Comic Sans MS") if f in fams), "Segoe UI")
        _FONT_CACHE[key] = tkfont.Font(family=family, size=size, weight=weight)
    return _FONT_CACHE[key]


def ui_font(size: int = 10, weight: str = "normal"):
    key = ("ui", size, weight)
    if key not in _FONT_CACHE:
        fams = set(tkfont.families())
        family = "Segoe UI Variable Text" if "Segoe UI Variable Text" in fams else "Segoe UI"
        _FONT_CACHE[key] = tkfont.Font(family=family, size=size, weight=weight)
    return _FONT_CACHE[key]


# ── Geometry ──────────────────────────────────────────────────────────────────

def _rng(*vals) -> random.Random:
    return random.Random(hash(tuple(int(v) for v in vals)) & 0xFFFFFFFF)


def rough_line(x1, y1, x2, y2, bow: float = 0.04, wobble: float = 1.2, steps: int | None = None):
    """A marker line: slight bow, tiny wobble, more points on longer lines."""
    r = _rng(x1, y1, x2, y2)
    length = math.hypot(x2 - x1, y2 - y1)
    steps = steps or max(6, int(length / 18))
    nx, ny = (-(y2 - y1) / length, (x2 - x1) / length) if length else (0, 0)
    bend = length * bow * r.uniform(-1, 1)
    pts = []
    for i in range(steps + 1):
        t = i / steps
        off = bend * math.sin(math.pi * t) + r.uniform(-wobble, wobble)
        pts.append((x1 + (x2 - x1) * t + nx * off, y1 + (y2 - y1) * t + ny * off))
    return pts


def rough_ellipse(cx, cy, rx, ry, turns: float = 1.12, wobble: float = 0.05):
    """A hand-drawn ring: starts upper-left, goes a little past the start."""
    r = _rng(cx, cy, rx, ry)
    start = math.radians(r.uniform(200, 240))
    steps = max(28, int((rx + ry) / 3))
    total = int(steps * turns)
    phase = r.uniform(0, math.tau)
    pts = []
    for i in range(total + 1):
        a = start + math.tau * i / steps
        k = 1 + wobble * math.sin(2 * a + phase) + 0.02 * i / total  # opens out slightly
        pts.append((cx + math.cos(a) * rx * k, cy + math.sin(a) * ry * k))
    return pts


def rough_rect(l, t, r_, b, pad: float = 6):
    """One continuous sketchy box, corners overshooting a little."""
    l, t, r_, b = l - pad, t - pad, r_ + pad, b + pad
    rnd = _rng(l, t, r_, b)
    o = lambda: rnd.uniform(2, 6)  # noqa: E731
    pts = []
    pts += rough_line(l - o(), t, r_ + o(), t + rnd.uniform(-2, 2))
    pts += rough_line(r_, t - o(), r_ + rnd.uniform(-2, 2), b + o())
    pts += rough_line(r_ + o(), b, l - o(), b + rnd.uniform(-2, 2))
    pts += rough_line(l, b + o(), l + rnd.uniform(-2, 2), t - o())
    return pts


def curved_arrow(x1, y1, x2, y2):
    """A shaft with a gentle curve, ending a few px short of the target."""
    length = math.hypot(x2 - x1, y2 - y1) or 1
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    ex, ey = x2 - ux * 6, y2 - uy * 6
    pts = rough_line(x1, y1, ex, ey, bow=0.12, wobble=0.8)
    return pts


def arrow_head(points, size: float = 16):
    """Two quick strokes at the end of *points*."""
    (ax, ay), (bx, by) = points[-3], points[-1]
    ang = math.atan2(by - ay, bx - ax)
    left = [(bx, by), (bx - size * math.cos(ang - 0.5), by - size * math.sin(ang - 0.5))]
    right = [(bx, by), (bx - size * math.cos(ang + 0.5), by - size * math.sin(ang + 0.5))]
    return left, right


def flat(points):
    return [c for p in points for c in p]


def rotated_rect(l, t, r_, b, deg: float, radius: float = 10):
    """Rounded rectangle polygon, rotated about its centre (for tilted cards)."""
    cx, cy = (l + r_) / 2, (t + b) / 2
    a = math.radians(deg)
    pts = []
    corners = [(r_ - radius, t + radius, -90), (r_ - radius, b - radius, 0),
               (l + radius, b - radius, 90), (l + radius, t + radius, 180)]
    for ccx, ccy, start in corners:
        for k in range(5):
            ang = math.radians(start + k * 22.5)
            pts.append((ccx + radius * math.cos(ang), ccy + radius * math.sin(ang)))
    out = []
    for x, y in pts:
        dx, dy = x - cx, y - cy
        out.append((cx + dx * math.cos(a) - dy * math.sin(a), cy + dx * math.sin(a) + dy * math.cos(a)))
    return out


# ── Animated strokes ──────────────────────────────────────────────────────────

class InkStroke:
    """
    A stroke that writes itself onto *canvas* over *duration* seconds.

    Two canvas lines are used: a wider, paler "bleed" under a crisp core,
    which reads as marker ink on any background.
    """

    def __init__(self, canvas: tk.Canvas, points, color=INK, width=4.0, tags=(),
                 duration=0.45, delay=0.0, bleed=True, stipple="", on_done=None):
        self.canvas = canvas
        self.points = list(points)
        self.color = color
        self.width = width
        self.tags = tuple(tags) + ("ink",)
        self.duration = max(0.05, duration)
        self.items: list = []
        self._bleed = bleed
        self._stipple = stipple
        self._on_done = on_done
        self._start = None
        self._job = None
        self.alive = True
        canvas.after(int(delay * 1000), self._begin)

    def _begin(self):
        if not self.alive:
            return
        c = self.canvas
        first = flat(self.points[:2])
        if self._bleed:
            self.items.append(c.create_line(*first, fill=INK_SOFT if self.color == INK else self.color,
                                            width=self.width + 3, capstyle="round", joinstyle="round",
                                            smooth=True, stipple="gray50", tags=self.tags))
        self.items.append(c.create_line(*first, fill=self.color, width=self.width, capstyle="round",
                                        joinstyle="round", smooth=True, stipple=self._stipple,
                                        tags=self.tags))
        self._start = time.perf_counter()
        self._tick()

    def _tick(self, reverse=False):
        if not self.alive:
            return
        t = min(1.0, (time.perf_counter() - self._start) / self.duration)
        eased = 1 - (1 - t) ** 2.2 if not reverse else 1 - t ** 1.6
        n = max(2, int(round(eased * len(self.points))))
        coords = flat(self.points[:n])
        for item in self.items:
            try:
                self.canvas.coords(item, *coords)
            except tk.TclError:
                return
        if t < 1.0:
            self._job = self.canvas.after(16, lambda: self._tick(reverse))
        elif reverse:
            self.delete()
        elif self._on_done:
            cb, self._on_done = self._on_done, None
            cb()

    def finish_now(self):
        if self._start is None:
            self._begin()
        self._start = -1e9  # next tick lands at the end

    def erase(self, duration=0.35):
        """Pen runs backwards, then the stroke is removed."""
        if not self.alive:
            return
        if self._start is None or not self.items:
            self.delete()
            return
        if self._job:
            self.canvas.after_cancel(self._job)
        self.duration = duration
        self._start = time.perf_counter()
        self._tick(reverse=True)

    def delete(self):
        self.alive = False
        if self._job:
            try:
                self.canvas.after_cancel(self._job)
            except Exception:
                pass
        for item in self.items:
            try:
                self.canvas.delete(item)
            except tk.TclError:
                pass
        self.items.clear()
