"""
region_picker.py — "Ask about this": drag a box around part of the screen.

Dims the whole virtual desktop, lets the user drag a rectangle (drawn as a
marker box), then calls on_done((left, top, right, bottom)) in screen pixels,
or on_done(None) on Esc / right-click / a tiny accidental drag.

The dim window is excluded from screen captures, so the screenshot sent to
the model shows the real screen.
"""

from __future__ import annotations

import ctypes
import tkinter as tk

from ui import ink


class RegionPicker:
    def __init__(self, root: tk.Tk, on_done):
        self._root = root
        self._on_done = on_done
        self._start = None
        self._done = False

        gm = ctypes.windll.user32.GetSystemMetrics
        self._vx, self._vy, vw, vh = gm(76), gm(77), gm(78), gm(79)

        w = tk.Toplevel(root)
        self._win = w
        w.overrideredirect(True)
        w.geometry(f"{vw}x{vh}+{self._vx}+{self._vy}")
        w.attributes("-topmost", True)
        w.attributes("-alpha", 0.42)
        w.configure(bg=ink.SHADOW, cursor="crosshair")
        try:
            from core.screen_capture import exclude_window_from_capture
            exclude_window_from_capture(w)
        except Exception:
            pass

        c = tk.Canvas(w, width=vw, height=vh, bg=ink.SHADOW, highlightthickness=0, cursor="crosshair")
        c.pack()
        self._c = c

        # hint card centred near the top of the screen under the mouse
        hint = "drag around what you want to ask about  ·  Esc to cancel"
        font = ink.hand_font(18)
        mx, my = self._mouse()
        hx = mx - self._vx
        top = 60
        width = font.measure(hint) + 40
        c.create_polygon(*ink.flat(ink.rotated_rect(hx - width / 2, top, hx + width / 2, top + 46, -1.2)),
                         fill=ink.PAPER, outline=ink.INK, width=2)
        c.create_text(hx, top + 23, text=hint, font=font, fill=ink.PAPER_EDGE, angle=1.2)

        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Button-3>", lambda _e: self._finish(None))
        w.bind("<Escape>", lambda _e: self._finish(None))
        w.focus_force()
        w.grab_set()

    @staticmethod
    def _mouse():
        from ctypes import wintypes
        p = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def _press(self, e):
        self._start = (e.x, e.y)

    def _drag(self, e):
        if not self._start:
            return
        x0, y0 = self._start
        c = self._c
        c.delete("sel")
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        c.create_rectangle(l, t, r, b, outline=ink.MARKER, width=3, dash=(8, 5), tags="sel")

    def _release(self, e):
        if not self._start:
            return
        x0, y0 = self._start
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        if r - l < 12 or b - t < 12:
            self._start = None
            self._c.delete("sel")
            return
        self._finish((l + self._vx, t + self._vy, r + self._vx, b + self._vy))

    def _finish(self, rect):
        if self._done:
            return
        self._done = True
        try:
            self._win.grab_release()
            self._win.destroy()
        except tk.TclError:
            pass
        self._on_done(rect)


def crop_region_jpeg(rect, quality: int = 90) -> bytes:
    """Full-resolution JPEG of a screen rectangle (screen pixels)."""
    import io

    import mss
    from PIL import Image

    l, t, r, b = rect
    cls = getattr(mss, "MSS", None) or mss.mss
    with cls() as sct:
        shot = sct.grab({"left": l, "top": t, "width": r - l, "height": b - t})
    img = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()
