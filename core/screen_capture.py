"""
screen_capture.py — Multi-monitor screenshot capture for Windows.

Mirrors CompanionScreenCaptureUtility.swift:
  - Mac:     ScreenCaptureKit, excludes own windows, labels each monitor.
  - Windows: mss (multi-monitor screen capture), Pillow for JPEG compression.

Each capture is returned as a ScreenCaptureResult with:
  - jpeg_bytes      — compressed JPEG image data (base64-able for Claude API)
  - label           — human label matching the Mac format ("screen 1 of 2 — ...")
  - is_cursor_screen — True if the Windows cursor is currently on this display
  - display_width   — display width in screen pixels
  - display_height  — display height in screen pixels
  - display_left    — left edge of the display in virtual screen coordinates
  - display_top     — top edge of the display in virtual screen coordinates
  - screenshot_width   — actual captured image width
  - screenshot_height  — actual captured image height
"""

import io
from dataclasses import dataclass
from typing import List

import mss
from PIL import Image

from config import SCREENSHOT_MAX_DIMENSION, SCREENSHOT_JPEG_QUALITY
from core.dpi_utils import get_dpi_scale

# Detect DPI scale once at module load time so it is consistent for the
# entire session.  If the user changes display scaling mid-session they'll
# need to restart the application.
_DPI_SCALE: float = get_dpi_scale()


@dataclass
class ScreenCaptureResult:
    """Mirrors the CompanionScreenCapture struct in the Mac codebase."""

    jpeg_bytes: bytes
    label: str
    is_cursor_screen: bool
    display_width: int
    display_height: int
    display_left: int
    display_top: int
    screenshot_width: int
    screenshot_height: int


def capture_all_monitors() -> List[ScreenCaptureResult]:
    """
    Capture every connected monitor as a JPEG, sorted so the cursor screen
    comes first — exactly as the Mac version does with sortedDisplays.

    Returns a list of ScreenCaptureResult objects ready for Claude's API.
    """
    cursor_position = _get_cursor_position()
    results: List[ScreenCaptureResult] = []

    with mss.mss() as screen_capturer:
        # mss.monitors[0] is the virtual "all screens" aggregate — skip it.
        # mss.monitors[1:] are individual physical displays.
        physical_monitors = screen_capturer.monitors[1:]

        for monitor_info in physical_monitors:
            raw_screenshot = screen_capturer.grab(monitor_info)

            # Convert from BGRA (mss native) to RGB for Pillow
            pil_image = Image.frombytes(
                "RGB",
                raw_screenshot.size,
                raw_screenshot.bgra,
                "raw",
                "BGRX",
            )

            # Downscale to logical resolution so that the AI's coordinate
            # outputs already live in the same space as pyautogui and tkinter.
            # At 100 % scaling _DPI_SCALE == 1.0 and the image is unchanged.
            if _DPI_SCALE != 1.0:
                logical_w = int(pil_image.width / _DPI_SCALE)
                logical_h = int(pil_image.height / _DPI_SCALE)
                pil_image = pil_image.resize(
                    (logical_w, logical_h), Image.LANCZOS
                )

            # Scale down so the longer edge is at most SCREENSHOT_MAX_DIMENSION,
            # preserving aspect ratio — identical to the Mac configuration logic.
            scaled_image = _resize_to_max_dimension(pil_image, SCREENSHOT_MAX_DIMENSION)

            # Encode to JPEG bytes
            jpeg_buffer = io.BytesIO()
            scaled_image.save(
                jpeg_buffer, format="JPEG", quality=SCREENSHOT_JPEG_QUALITY
            )
            jpeg_bytes = jpeg_buffer.getvalue()

            # Determine if the Windows cursor is on this display
            is_cursor_on_this_display = _is_point_inside_monitor(
                cursor_position, monitor_info
            )

            results.append(
                ScreenCaptureResult(
                    jpeg_bytes=jpeg_bytes,
                    label="",  # Filled in below after sorting
                    is_cursor_screen=is_cursor_on_this_display,
                    display_width=monitor_info["width"],
                    display_height=monitor_info["height"],
                    display_left=monitor_info["left"],
                    display_top=monitor_info["top"],
                    screenshot_width=scaled_image.width,
                    screenshot_height=scaled_image.height,
                )
            )

    # Sort: cursor screen first (mirrors Mac's sortedDisplays logic)
    results.sort(key=lambda capture: (not capture.is_cursor_screen))

    # Apply descriptive labels matching the Mac label format
    total_screens = len(results)
    for index, capture in enumerate(results):
        screen_number = index + 1
        if total_screens == 1:
            capture.label = (
                f"user's screen "
                f"(image dimensions: {capture.screenshot_width}x{capture.screenshot_height} pixels)"
            )
        elif capture.is_cursor_screen:
            capture.label = (
                f"screen {screen_number} of {total_screens} — cursor is on this screen (primary focus) "
                f"(image dimensions: {capture.screenshot_width}x{capture.screenshot_height} pixels)"
            )
        else:
            capture.label = (
                f"screen {screen_number} of {total_screens} — secondary screen "
                f"(image dimensions: {capture.screenshot_width}x{capture.screenshot_height} pixels)"
            )

    return results


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────


def _get_cursor_position():
    """Return the current Windows cursor position as (x, y)."""
    try:
        import ctypes

        point = ctypes.wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return (point.x, point.y)
    except Exception:
        return (0, 0)


def _is_point_inside_monitor(point, monitor_info: dict) -> bool:
    """Return True if (x, y) falls within the given mss monitor bounds."""
    x, y = point
    left = monitor_info["left"]
    top = monitor_info["top"]
    right = left + monitor_info["width"]
    bottom = top + monitor_info["height"]
    return left <= x < right and top <= y < bottom


def _resize_to_max_dimension(image: Image.Image, max_dimension: int) -> Image.Image:
    """
    Scale image so its longest edge equals max_dimension, preserving aspect
    ratio. If the image is already smaller than max_dimension, return as-is.
    """
    original_width, original_height = image.size
    if max(original_width, original_height) <= max_dimension:
        return image

    if original_width >= original_height:
        new_width = max_dimension
        new_height = int(original_height * (max_dimension / original_width))
    else:
        new_height = max_dimension
        new_width = int(original_width * (max_dimension / original_height))

    return image.resize((new_width, new_height), Image.LANCZOS)
