"""
overlay_window.py — Full-screen transparent click-through overlay ("Clicky Ink").

What's on it
------------
* The companion cursor: a vermilion pointer that trails the real mouse like a
  little buddy (spring-follow, never moves the real mouse). To point, it flies
  on its own along an arc with a short comet trail, holds, then flies back.
* A paper caption card next to the companion showing the sentence being spoken.
* Hand-drawn marks (rings, boxes, arrows, lines, highlighter) that write
  themselves in with a pen reveal and erase themselves backwards when the turn
  is over. See ui/ink.py.
* Graph images and map routes (Phase 3 features).

All methods must run on the tkinter thread (use root.after from elsewhere).
Canvas coordinates = screen pixels − virtual-desktop origin.

Voice states: "idle" | "listening" | "processing" | "responding"
"""

from __future__ import annotations

import ctypes
import math
import random
import time
import tkinter as tk
from ctypes import wintypes

from config import OVERLAY_BG_COLOR
from ui import ink

_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000

_POINTER_PHRASES = ["right here!", "this one!", "over here!", "found it!", "here it is!"]

_FOLLOW_OFFSET = (16, 18)   # companion sits just below-right of the mouse
_HOLD_SECONDS = 4.0         # how long the companion stays on a pointed target
from config import INK_LIFETIME_MS  # every drawn mark vanishes this long after it appears
_INK_LINGER_MS = INK_LIFETIME_MS


def _earcon(name: str):
    try:
        from core import earcons
        earcons.play(name)
    except Exception:
        pass


class OverlayWindow:
    def __init__(self, root: tk.Tk):
        self._root = root
        self._voice_state = "idle"
        self._caption = ""
        self._audio_power_level = 0.0

        # Companion cursor state
        self._mode = "following"      # following | flying | pointing
        self._cursor_x = 200.0
        self._cursor_y = 200.0
        self._trail: list = []
        self._point_label = ""
        self._flight_job = None
        self._flight_token = 0

        self._spinner_angle = 0
        self._frame_job = None
        self._linger_job = None

        self._strokes: list[ink.InkStroke] = []
        self._graph_photos: list = []
        self._toast_job = None

        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._origin = (0, 0)
        self._build_window()

    # ── Window ────────────────────────────────────────────────────────────────

    def _build_window(self):
        self._window = tk.Toplevel(self._root)
        self._window.title("Clicky Overlay")
        try:
            gm = ctypes.windll.user32.GetSystemMetrics
            vx, vy, vw, vh = gm(76), gm(77), gm(78), gm(79)
        except Exception:
            vx = vy = vw = vh = 0
        if not vw or not vh:
            vx, vy = 0, 0
            vw, vh = self._window.winfo_screenwidth(), self._window.winfo_screenheight()
        self._origin = (vx, vy)
        self._size = (vw, vh)

        self._window.overrideredirect(True)
        self._window.geometry(f"{vw}x{vh}+{vx}+{vy}")
        self._window.attributes("-topmost", True)
        self._window.attributes("-transparentcolor", OVERLAY_BG_COLOR)
        self._window.configure(bg=OVERLAY_BG_COLOR)
        self._apply_click_through()

        self._canvas = tk.Canvas(self._window, width=vw, height=vh, bg=OVERLAY_BG_COLOR,
                                 highlightthickness=0)
        self._canvas.pack()
        self._window.withdraw()

    def _apply_click_through(self):
        try:
            self._window.update_idletasks()
            hwnd = int(self._window.wm_frame(), 16)
            style = ctypes.windll.user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
            style |= _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
            ctypes.windll.user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, style)
        except Exception as error:
            print(f"[Overlay] Could not apply click-through style: {error}")

    def _visible(self) -> bool:
        try:
            return bool(self._window and self._window.winfo_viewable())
        except Exception:
            return False

    # ── Public: visibility & state ────────────────────────────────────────────

    def show(self):
        self._cancel_linger()
        if not self._visible():
            mx, my = self._mouse()
            self._cursor_x, self._cursor_y = mx + _FOLLOW_OFFSET[0], my + _FOLLOW_OFFSET[1]
            self._window.deiconify()
            self._apply_click_through()
            self._root.after(50, self._apply_click_through)
        self._start_frames()

    def hide(self):
        self._stop_frames()
        self._clear_all_now()
        if self._window:
            self._window.withdraw()

    def set_voice_state(self, state: str, response_text: str = ""):
        self._voice_state = state
        if state != "responding":
            self._caption = ""
        elif response_text and not self._caption:
            self._caption = response_text

    def set_caption(self, text: str):
        """The sentence currently being spoken (shown on the paper card)."""
        self._caption = (text or "").strip()

    def set_audio_power_level(self, level: float):
        self._audio_power_level = level

    def finish_turn(self, linger_ms: int = _INK_LINGER_MS):
        """Clicky stopped talking: let the marks linger, erase them, then hide."""
        self._caption = ""
        self._cancel_linger()

        def fade():
            for s in list(self._strokes):
                s.erase()
            self._strokes.clear()
            self._canvas.delete("ink_label")
            self._root.after(500, self._hide_if_quiet)

        has_content = bool(self._strokes or self._canvas.find_withtag("toast"))
        self._linger_job = self._root.after(linger_ms if has_content else min(linger_ms, 1200), fade)

    def _hide_if_quiet(self):
        self._linger_job = None
        if self._voice_state == "idle" and self._mode == "following" and not self._graph_photos:
            self.hide()

    def _cancel_linger(self):
        if self._linger_job is not None:
            self._root.after_cancel(self._linger_job)
            self._linger_job = None

    # ── Frame loop (cursor, caption, spinner) ─────────────────────────────────

    def _start_frames(self):
        if self._frame_job is None:
            self._frame()

    def _stop_frames(self):
        if self._frame_job is not None:
            self._root.after_cancel(self._frame_job)
            self._frame_job = None

    @staticmethod
    def _mouse():
        p = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def _frame(self):
        self._frame_job = self._root.after(20, self._frame)
        if not self._visible():
            return
        if self._mode == "following":
            mx, my = self._mouse()
            tx = mx - self._origin[0] + _FOLLOW_OFFSET[0]
            ty = my - self._origin[1] + _FOLLOW_OFFSET[1]
            # critically-damped-ish follow: smooth, never laggy
            self._cursor_x += (tx - self._cursor_x) * 0.35
            self._cursor_y += (ty - self._cursor_y) * 0.35
        self._spinner_angle = (self._spinner_angle + 9) % 360
        animating = self._voice_state in ("listening", "processing") or self._mode == "flying"
        sig = (round(self._cursor_x), round(self._cursor_y), self._voice_state, self._mode,
               self._caption, self._point_label)
        if animating or sig != getattr(self, "_last_sig", None):
            self._last_sig = sig
            self._redraw()

    def _redraw(self):
        c = self._canvas
        c.delete("cursor_layer")
        x, y = self._cursor_x, self._cursor_y

        # comet trail while flying
        for i, (tx, ty) in enumerate(self._trail):
            r = 1.5 + i * 0.45
            c.create_oval(tx - r, ty - r, tx + r, ty + r, fill=ink.INK_SOFT, outline="",
                          tags="cursor_layer")

        state = self._voice_state
        if state == "listening":
            self._draw_listening(c, x, y)
        elif state == "processing":
            self._draw_pointer(c, x, y)
            self._draw_thinking(c, x, y)
        else:
            self._draw_pointer(c, x, y)

        if self._mode == "pointing" and self._point_label:
            self._draw_card(c, x + 18, y - 44, self._point_label, size=15, max_w=260)
        elif state == "responding" and self._caption and self._mode == "following":
            self._draw_card(c, x + 22, y + 26, self._caption, size=12, max_w=360)

    def _draw_pointer(self, c, x, y):
        """A soft-cornered arrow, tilted like a hand pointing up-left."""
        shape = [(0, 0), (0, 19), (5, 14.5), (9.5, 23), (13, 21.3), (8.6, 13), (15, 12.5)]
        a = math.radians(-8)
        pts = []
        for px, py in shape:
            pts.append(x + px * math.cos(a) - py * math.sin(a))
            pts.append(y + px * math.sin(a) + py * math.cos(a))
        shadow = [v + 2 for v in pts]
        c.create_polygon(*shadow, fill=ink.SHADOW, outline="", stipple="gray50", tags="cursor_layer")
        c.create_polygon(*pts, fill=ink.INK, outline=ink.PAPER, width=2, joinstyle="round",
                         tags="cursor_layer")

    def _draw_listening(self, c, x, y):
        """A paper pill with five live bars."""
        power = min(max(self._audio_power_level * 2.85, 0.0), 1.0) ** 0.76
        w, h = 54, 26
        l, t = x - 4, y - 4
        c.create_polygon(*ink.flat(ink.rotated_rect(l, t, l + w, t + h, -2, radius=12)),
                         fill=ink.PAPER, outline=ink.PAPER_EDGE, width=1.5, smooth=False,
                         tags="cursor_layer")
        prof = [0.45, 0.75, 1.0, 0.75, 0.45]
        now = time.perf_counter()
        for i, p in enumerate(prof):
            jitter = 0.5 + 0.5 * math.sin(now * 9 + i * 1.7)
            bh = 3 + (power * 13 + jitter * 2) * p
            bx = l + 12 + i * 7
            c.create_line(bx, t + h / 2 - bh / 2, bx, t + h / 2 + bh / 2, fill=ink.INK, width=3,
                          capstyle="round", tags="cursor_layer")

    def _draw_thinking(self, c, x, y):
        """Three dots that bob in turn, just right of the pointer."""
        now = time.perf_counter()
        for i in range(3):
            phase = now * 6 - i * 0.8
            dy = -3 * max(0.0, math.sin(phase))
            cx, cy = x + 24 + i * 9, y + 12 + dy
            c.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=ink.INK if i == 1 else ink.TEAL,
                          outline="", tags="cursor_layer")

    def _draw_card(self, c, left, top, text, size=12, max_w=360, tag="cursor_layer"):
        """A slightly tilted paper card with handwritten text."""
        font = ink.hand_font(size)
        lines = _wrap(text, font, max_w)[-3:]
        lh = font.metrics("linespace")
        w = max(font.measure(ln) for ln in lines) + 26
        h = lh * len(lines) + 16
        vw, vh = self._size
        left = min(max(8, left), vw - w - 8)
        top = min(max(8, top), vh - h - 8)
        tilt = -1.2
        c.create_polygon(*ink.flat(ink.rotated_rect(left + 3, top + 4, left + w + 3, top + h + 4, tilt)),
                         fill=ink.SHADOW, outline="", stipple="gray50", tags=tag)
        c.create_polygon(*ink.flat(ink.rotated_rect(left, top, left + w, top + h, tilt)),
                         fill=ink.PAPER, outline=ink.PAPER_EDGE, width=1.5, tags=tag)
        for i, ln in enumerate(lines):
            c.create_text(left + 13, top + 8 + lh * i + lh / 2, text=ln, anchor="w", font=font,
                          fill=ink.PAPER_EDGE, angle=-tilt, tags=tag)

    # ── Pointing flight ───────────────────────────────────────────────────────

    def animate_point_to(self, target_screen_x: int, target_screen_y: int, label: str = ""):
        """Fly the companion (not the real mouse) to a screen pixel and point."""
        tx = target_screen_x - self._origin[0]
        ty = target_screen_y - self._origin[1]
        tx = max(12, min(tx, self._size[0] - 12))
        ty = max(12, min(ty, self._size[1] - 12))
        self.show()
        self._flight_token += 1
        token = self._flight_token
        self._point_label = ""
        print(f"[Overlay] Flying to ({target_screen_x}, {target_screen_y}) for '{label}'")

        def arrive():
            self._mode = "pointing"
            self._point_label = label or random.choice(_POINTER_PHRASES)
            _earcon("pop")
            self._root.after(int(_HOLD_SECONDS * 1000), lambda: self._fly_home(token))

        self._fly(tx, ty, token, arrive)

    def _fly(self, tx, ty, token, on_arrive):
        sx, sy = self._cursor_x, self._cursor_y
        dist = math.hypot(tx - sx, ty - sy)
        duration = min(max(dist / 1100.0, 0.35), 1.0)
        lift = min(dist * 0.22, 110.0)
        cx, cy = (sx + tx) / 2, (sy + ty) / 2 - lift
        start = time.perf_counter()
        self._mode = "flying"
        self._trail = []

        def step():
            if token != self._flight_token:
                return
            t = min(1.0, (time.perf_counter() - start) / duration)
            e = t * t * (3 - 2 * t)
            u = 1 - e
            self._cursor_x = u * u * sx + 2 * u * e * cx + e * e * tx
            self._cursor_y = u * u * sy + 2 * u * e * cy + e * e * ty
            self._trail = (self._trail + [(self._cursor_x, self._cursor_y)])[-9:]
            if t < 1.0:
                self._flight_job = self._root.after(16, step)
            else:
                self._trail = []
                on_arrive()

        step()

    def _fly_home(self, token):
        if token != self._flight_token or self._mode != "pointing":
            return
        mx, my = self._mouse()
        hx = mx - self._origin[0] + _FOLLOW_OFFSET[0]
        hy = my - self._origin[1] + _FOLLOW_OFFSET[1]
        self._point_label = ""

        def done():
            self._mode = "following"

        self._fly(hx, hy, token, done)

    def clear_navigation(self):
        self._flight_token += 1
        self._mode = "following"
        self._point_label = ""
        self._trail = []

    def pause_navigation(self):
        """Called before programmatic clicks: stop any flight, keep following."""
        self.clear_navigation()

    @property
    def pointing_target(self):
        """Companion position in screen pixels while it is pointing, else None."""
        if self._mode != "pointing":
            return None
        return int(self._cursor_x + self._origin[0]), int(self._cursor_y + self._origin[1])

    # ── Feedback toast (click verification) ───────────────────────────────────

    def toast(self, text: str, good: bool = True, ms: int = 1800):
        self.show()
        c = self._canvas
        c.delete("toast")
        if self._toast_job:
            self._root.after_cancel(self._toast_job)
        mx, my = self._mouse()
        x, y = mx - self._origin[0] + 24, my - self._origin[1] - 50
        self._draw_card(c, x, y, ("✓ " if good else "") + text, size=14, max_w=280, tag="toast")
        self._toast_job = self._root.after(ms, lambda: c.delete("toast"))

    # ── Ink marks ─────────────────────────────────────────────────────────────

    def _add(self, points, color=ink.INK, width=4.0, tag="annotation", duration=None, delay=0.0,
             stipple="", bleed=True):
        self.show()
        self._cancel_linger()
        length = sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))
        dur = duration if duration is not None else min(max(length / 900.0, 0.25), 0.9)
        s = ink.InkStroke(self._canvas, points, color=color, width=width, tags=(tag,), duration=dur,
                          delay=delay, stipple=stipple, bleed=bleed)
        self._strokes.append(s)
        # Every mark erases itself INK_LIFETIME_MS after it finishes drawing.
        self._root.after(int((delay + dur) * 1000) + INK_LIFETIME_MS, lambda: self._expire(s))
        return dur

    def _expire(self, stroke):
        if stroke in self._strokes:
            self._strokes.remove(stroke)
            stroke.erase()
        if not self._strokes and not self._canvas.find_withtag("ink_label"):
            self._root.after(500, self._hide_if_quiet)

    def _label(self, x, y, text, color=ink.INK, tag="annotation", delay=0.0, anchor="sw"):
        """Handwritten label on a small paper chip; appears after its stroke."""
        if not text:
            return

        def put():
            c = self._canvas
            font = ink.hand_font(14)
            w = font.measure(text) + 16
            h = font.metrics("linespace") + 6
            left = x if anchor.endswith("w") else x - w
            top = y - h if anchor.startswith("s") else y
            left = min(max(6, left), self._size[0] - w - 6)
            top = min(max(6, top), self._size[1] - h - 6)
            tilt = -2.5
            items = (
                c.create_polygon(*ink.flat(ink.rotated_rect(left, top, left + w, top + h, tilt, radius=7)),
                                 fill=ink.PAPER, outline=color, width=1.5, tags=(tag, "ink_label")),
                c.create_text(left + w / 2, top + h / 2, text=text, font=font, fill=ink.PAPER_EDGE,
                              angle=-tilt, tags=(tag, "ink_label")),
            )
            self._root.after(INK_LIFETIME_MS, lambda: [c.delete(i) for i in items])

        self._root.after(int(delay * 1000), put)

    def draw_bounding_box(self, x1, y1, x2, y2, label: str = "", color: str = ink.INK,
                          auto_clear_ms: int = 0):
        print(f"[Overlay] Box ({x1}, {y1})-({x2}, {y2}) '{label}'")
        dur = self._add(ink.rough_rect(x1, y1, x2, y2), color=ink.INK, width=3.5, tag="bbox")
        self._label(x1 - 6, y1 - 10, label, tag="bbox", delay=dur * 0.8)
        _earcon("pop")

    def draw_circle(self, cx, cy, radius, color: str = ink.INK, label: str = ""):
        print(f"[Overlay] Ring ({cx}, {cy}) r={radius} '{label}'")
        r = max(14, radius)
        dur = self._add(ink.rough_ellipse(cx, cy, r * 1.08, r * 0.92), width=4.0)
        self._label(cx + r * 0.6, cy - r * 0.85, label, delay=dur * 0.8)
        _earcon("pop")

    def draw_arrow(self, x1, y1, x2, y2, color: str = ink.INK, label: str = ""):
        print(f"[Overlay] Arrow ({x1}, {y1}) -> ({x2}, {y2}) '{label}'")
        shaft = ink.curved_arrow(x1, y1, x2, y2)
        dur = self._add(shaft, width=4.0)
        left, right = ink.arrow_head(shaft)
        self._add(left, width=4.0, duration=0.12, delay=dur)
        self._add(right, width=4.0, duration=0.12, delay=dur + 0.1)
        anchor = "se" if x1 > x2 else "sw"
        self._label(x1, y1 - 8, label, delay=0.1, anchor=anchor)
        _earcon("pop")

    def draw_line(self, x1, y1, x2, y2, color: str = ink.TEAL, label: str = ""):
        print(f"[Overlay] Line ({x1}, {y1}) -> ({x2}, {y2}) '{label}'")
        dur = self._add(ink.rough_line(x1, y1, x2, y2), color=ink.TEAL, width=3.5)
        self._label((x1 + x2) / 2, (y1 + y2) / 2 - 8, label, color=ink.TEAL, delay=dur)

    def draw_highlight(self, x1, y1, x2, y2, color: str = ink.MARKER):
        """Highlighter: a few overlapping marker passes across the region."""
        print(f"[Overlay] Highlight ({x1}, {y1})-({x2}, {y2})")
        l, r_ = min(x1, x2), max(x1, x2)
        t, b = min(y1, y2), max(y1, y2)
        h = max(8, b - t)
        passes = max(1, min(6, int(math.ceil(h / 22))))
        band = h / passes
        delay = 0.0
        for i in range(passes):
            yy = t + band * (i + 0.5)
            pts = ink.rough_line(l - 4, yy + 1.5, r_ + 4, yy - 1.5, bow=0.01, wobble=0.6)
            if i % 2:
                pts.reverse()
            delay += self._add(pts, color=ink.MARKER, width=band + 4, stipple="gray50", bleed=False,
                               delay=delay, duration=0.22) * 0.9

    def clear_bounding_boxes(self):
        self._erase_tag("bbox")

    def clear_annotations(self):
        self._erase_tag("annotation")

    def clear_ink(self):
        """Erase every hand-drawn mark (barge-in or a new question)."""
        for s in list(self._strokes):
            s.erase(0.2)
        self._strokes.clear()
        if self._canvas is not None:
            self._canvas.delete("ink_label")
            self._canvas.delete("toast")

    def _erase_tag(self, tag):
        keep = []
        for s in self._strokes:
            if tag in s.tags:
                s.erase()
            else:
                keep.append(s)
        self._strokes = keep
        if self._canvas is not None:
            for item in self._canvas.find_withtag(tag):
                if "ink_label" in self._canvas.gettags(item):
                    self._canvas.delete(item)

    def _clear_all_now(self):
        for s in self._strokes:
            s.delete()
        self._strokes.clear()
        if self._canvas is not None:
            self._canvas.delete("ink_label")
            self._canvas.delete("toast")

    # ── Graph images ──────────────────────────────────────────────────────────

    def display_image_on_overlay(self, image_path: str, x: int | None = None, y: int | None = None):
        """Pin a PNG (graph) on a paper card. Click it to dismiss."""
        try:
            import os

            from PIL import Image, ImageTk

            img = Image.open(image_path)
            photo = ImageTk.PhotoImage(img)
            self._graph_photos.append(photo)
            self.show()
            sw, sh = self._size
            px = x if x is not None else (sw - img.width) // 2
            py = y if y is not None else (sh - img.height) // 2
            c = self._canvas
            pad = 10
            c.create_polygon(*ink.flat(ink.rotated_rect(px - pad + 4, py - pad + 5, px + img.width + pad + 4,
                                                        py + img.height + pad + 5, -1)),
                             fill=ink.SHADOW, stipple="gray50", outline="", tags="graph_overlay")
            c.create_polygon(*ink.flat(ink.rotated_rect(px - pad, py - pad, px + img.width + pad,
                                                        py + img.height + pad, -1)),
                             fill=ink.PAPER, outline=ink.PAPER_EDGE, width=1.5, tags="graph_overlay")
            c.create_image(px, py, image=photo, anchor="nw", tags="graph_overlay")
            c.create_text(px + img.width - 6, py + 4, text="✕  close", anchor="ne",
                          font=ink.hand_font(12), fill=ink.INK, tags="graph_overlay")
            c.tag_bind("graph_overlay", "<Button-1>", lambda _e: self.clear_graphs())
            self._root.after(INK_LIFETIME_MS, self.clear_graphs)
            try:
                os.unlink(image_path)
            except OSError:
                pass
        except Exception as err:
            print(f"[Overlay] display_image_on_overlay failed: {err}")

    def clear_graphs(self):
        if self._canvas is not None:
            self._canvas.delete("graph_overlay")
        self._graph_photos.clear()

    # ── Map route ─────────────────────────────────────────────────────────────

    def draw_route(self, waypoints: list, color: str = ink.TEAL):
        if self._canvas is None or len(waypoints) < 2:
            return
        self._add([tuple(p) for p in waypoints], color=ink.TEAL, width=5, tag="map_route", duration=1.4)
        c = self._canvas
        (ox, oy), (dx, dy) = waypoints[0], waypoints[-1]
        c.create_oval(ox - 7, oy - 7, ox + 7, oy + 7, fill=ink.TEAL, outline=ink.PAPER, width=2,
                      tags="map_route")
        c.create_oval(dx - 8, dy - 8, dx + 8, dy + 8, fill=ink.INK, outline=ink.PAPER, width=2,
                      tags="map_route")

    def clear_route(self):
        self._erase_tag("map_route")
        if self._canvas is not None:
            self._canvas.delete("map_route")


def _wrap(text: str, font, max_w: int) -> list:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if font.measure(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def import_random_phrase() -> str:  # kept for older imports
    return random.choice(_POINTER_PHRASES)
