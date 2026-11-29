"""
screen_capture.py — Fast, native-resolution screenshot capture for Windows.

What the model sees, and how its answers map back to the screen
---------------------------------------------------------------
* main.py makes the process per-monitor DPI aware, so mss, GetCursorPos,
  pyautogui, UI Automation rectangles and the overlay window all speak the
  SAME unit: physical screen pixels in the Windows virtual-desktop space.
* Each monitor is captured at its exact native resolution (no downscale by
  default, see SCREENSHOT_MAX_DIMENSION) so small UI text stays readable.
* The model answers in a 0–1000 normalized space per screen. Because each
  ScreenCaptureResult carries that monitor's exact rectangle, ``to_screen``
  turns (nx, ny) into the exact pixel on that monitor — no guessing which
  monitor or which DPI.

Speed
-----
* Only the monitor under the cursor is captured unless
  SCREENSHOT_ALL_MONITORS is True (fewer bytes to encode, upload and read).
* BGRA → RGB is a zero-copy ``frombuffer``; encoding is a single JPEG pass.
* Our own overlay / mic windows are excluded from captures by the OS
  (see ``exclude_window_from_capture``), so nothing has to hide first.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import io
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import mss
from PIL import Image

_MSS = getattr(mss, "MSS", None) or mss.mss  # mss 10.2+ renamed the class

from config import (
    SCREENSHOT_ALL_MONITORS,
    SCREENSHOT_JPEG_QUALITY,
    SCREENSHOT_MAX_DIMENSION,
)


@dataclass
class ScreenCaptureResult:
    """One captured monitor, plus everything needed to map coordinates back."""

    jpeg_bytes: bytes
    label: str
    is_cursor_screen: bool
    # Monitor rectangle in physical virtual-desktop pixels
    display_width: int
    display_height: int
    display_left: int
    display_top: int
    # Size of the image actually sent to the model
    screenshot_width: int
    screenshot_height: int
    # Cursor position inside this screen, 0–1000 normalized (None if elsewhere)
    cursor_norm: Optional[Tuple[int, int]] = None
    # Interactive controls (filled by the caller from ui_locator), each with
    # a stable per-turn id the model can reference as #id.
    elements: list = field(default_factory=list)

    # ── Coordinate mapping ───────────────────────────────────────────────────

    def to_screen(self, nx: float, ny: float) -> Tuple[int, int]:
        """0–1000 normalized point on this screen → absolute screen pixel."""
        nx = max(0.0, min(float(nx), 1000.0))
        ny = max(0.0, min(float(ny), 1000.0))
        x = self.display_left + nx / 1000.0 * (self.display_width - 1)
        y = self.display_top + ny / 1000.0 * (self.display_height - 1)
        return int(round(x)), int(round(y))

    def to_norm(self, x: int, y: int) -> Tuple[int, int]:
        """Absolute screen pixel → 0–1000 normalized on this screen."""
        nx = (x - self.display_left) / max(1, self.display_width - 1) * 1000.0
        ny = (y - self.display_top) / max(1, self.display_height - 1) * 1000.0
        return int(round(nx)), int(round(ny))

    def contains(self, x: int, y: int) -> bool:
        return (
            self.display_left <= x < self.display_left + self.display_width
            and self.display_top <= y < self.display_top + self.display_height
        )


def capture_all_monitors(all_monitors: Optional[bool] = None) -> List[ScreenCaptureResult]:
    """
    Capture the cursor's monitor (or every monitor) as JPEG.

    The cursor screen is always first in the list, so "screen1" in the
    model's reply means the screen the user is looking at.
    """
    if all_monitors is None:
        all_monitors = SCREENSHOT_ALL_MONITORS

    started = time.perf_counter()
    cursor_x, cursor_y = get_cursor_position()
    results: List[ScreenCaptureResult] = []

    # A fresh mss instance per call: mss handles are not thread-safe and this
    # runs on the pipeline thread.
    with _MSS() as sct:
        monitors = sct.monitors[1:]  # [0] is the union of all screens
        cursor_monitor = next(
            (m for m in monitors if _inside(cursor_x, cursor_y, m)),
            monitors[0] if monitors else None,
        )
        targets = monitors if all_monitors else [cursor_monitor]

        for mon in targets:
            if mon is None:
                continue
            shot = sct.grab(mon)
            image = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)
            image = _fit(image, SCREENSHOT_MAX_DIMENSION)

            buf = io.BytesIO()
            # subsampling=0 (4:4:4) keeps thin coloured UI text sharp; it costs
            # ~15% more bytes than the default 4:2:0 but reads noticeably better.
            image.save(buf, format="JPEG", quality=SCREENSHOT_JPEG_QUALITY, subsampling=0)

            is_cursor = mon is cursor_monitor
            cap = ScreenCaptureResult(
                jpeg_bytes=buf.getvalue(),
                label="",
                is_cursor_screen=is_cursor,
                display_width=mon["width"],
                display_height=mon["height"],
                display_left=mon["left"],
                display_top=mon["top"],
                screenshot_width=image.width,
                screenshot_height=image.height,
            )
            if is_cursor:
                cap.cursor_norm = cap.to_norm(cursor_x, cursor_y)
            results.append(cap)

    results.sort(key=lambda c: not c.is_cursor_screen)
    for index, cap in enumerate(results):
        cap.label = build_label(cap, index + 1, len(results))

    elapsed_ms = (time.perf_counter() - started) * 1000
    total_kb = sum(len(c.jpeg_bytes) for c in results) / 1024
    print(
        f"[Capture] {len(results)} screen(s) in {elapsed_ms:.0f} ms, {total_kb:.0f} KB "
        + ", ".join(f"{c.screenshot_width}x{c.screenshot_height}" for c in results)
    )
    return results


def build_label(cap: ScreenCaptureResult, number: int, total: int) -> str:
    """
    The text sent right after each image. It states the exact geometry so the
    model never has to guess, plus the cursor and (optionally) control list.
    """
    if total == 1:
        head = f"screen{number}: the user's screen"
    elif cap.is_cursor_screen:
        head = f"screen{number} of {total}: cursor is on this screen (primary focus)"
    else:
        head = f"screen{number} of {total}: secondary screen"

    native = (cap.screenshot_width, cap.screenshot_height) == (cap.display_width, cap.display_height)
    lines = [
        head,
        f"image is {cap.screenshot_width}x{cap.screenshot_height} pixels"
        + (" (exact native resolution of this monitor)" if native
           else f" (monitor is {cap.display_width}x{cap.display_height})"),
        "coordinates for this screen: 0-1000 normalized, (0,0) top-left, (1000,1000) bottom-right.",
    ]
    if cap.cursor_norm is not None:
        lines.append(f"mouse cursor is at {cap.cursor_norm[0]},{cap.cursor_norm[1]}.")
    if cap.elements:
        lines.append(
            "interactive controls Windows reports on this screen "
            "(id | type | name | box x1,y1,x2,y2 in the same 0-1000 space). "
            "when the target is in this list, use its #id instead of coordinates:"
        )
        for el in cap.elements:
            x1, y1, x2, y2 = el["norm_box"]
            lines.append(f"#{el['id']} | {el['type']} | {el['name']!r} | {x1},{y1},{x2},{y2}")
    return "\n".join(lines)


def pick_capture(screenshots: List[ScreenCaptureResult], screen_number: Optional[int]) -> Optional[ScreenCaptureResult]:
    """screenN (1-based) → capture; defaults to the cursor screen."""
    if not screenshots:
        return None
    if screen_number is not None and 1 <= screen_number <= len(screenshots):
        return screenshots[screen_number - 1]
    return next((s for s in screenshots if s.is_cursor_screen), screenshots[0])


# ──────────────────────────────────────────────────────────────────────────────
# Window exclusion — keep Clicky's own windows out of every screenshot
# ──────────────────────────────────────────────────────────────────────────────

_WDA_EXCLUDEFROMCAPTURE = 0x11  # Windows 10 2004+


def exclude_window_from_capture(tk_window) -> bool:
    """
    Ask Windows to leave this tkinter Toplevel out of screen captures, so the
    blue cursor, bubbles and mic never cover what the model is looking at.
    Returns False (harmlessly) on older Windows builds.
    """
    try:
        tk_window.update_idletasks()
        hwnd = int(tk_window.wm_frame(), 16)
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, _WDA_EXCLUDEFROMCAPTURE))
    except Exception as err:
        print(f"[Capture] Could not exclude window from capture: {err}")
        return False


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────


def get_cursor_position() -> Tuple[int, int]:
    """Current cursor position in physical virtual-desktop pixels."""
    try:
        point = ctypes.wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y
    except Exception:
        return 0, 0


def _inside(x: int, y: int, mon: dict) -> bool:
    return (
        mon["left"] <= x < mon["left"] + mon["width"]
        and mon["top"] <= y < mon["top"] + mon["height"]
    )


def _fit(image: Image.Image, max_dimension: int) -> Image.Image:
    """Downscale so the long edge ≤ max_dimension. 0/None keeps native size."""
    if not max_dimension:
        return image
    w, h = image.size
    longest = max(w, h)
    if longest <= max_dimension:
        return image
    f = max_dimension / longest
    # reducing_gap makes Pillow do a fast integer reduce first, then a short
    # high-quality pass: ~4x faster than plain LANCZOS at similar sharpness.
    return image.resize((round(w * f), round(h * f)), Image.LANCZOS, reducing_gap=2.0)
