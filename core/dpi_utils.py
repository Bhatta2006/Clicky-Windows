"""
dpi_utils.py — Windows DPI scale factor detection.

On HiDPI displays (125 %, 150 %, 200 %, …) mss captures at physical pixels
while pyautogui and tkinter operate in logical pixels.  Knowing the ratio lets
screen_capture.py down-scale its images so the coordinates Gemini emits are
already in logical-pixel space — no further conversion needed.
"""

import ctypes


def get_dpi_scale() -> float:
    """
    Return the DPI scale factor for the primary monitor.

    Examples
    --------
    - 96 DPI (100 % scaling) → 1.0
    - 120 DPI (125 % scaling) → 1.25
    - 144 DPI (150 % scaling) → 1.5
    - 192 DPI (200 % scaling) → 2.0

    Notes
    -----
    SetProcessDpiAwareness(2) must be called before reading DPI so Windows
    reports per-monitor values rather than the virtualised 96-DPI baseline.
    main.py already calls it during startup, so this function is safe to call
    at any point after boot.
    """
    try:
        # Ensure per-monitor DPI awareness (idempotent if called twice)
        ctypes.windll.shcore.SetProcessDpiAwareness(2)

        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)

        return dpi / 96.0  # 96 DPI == 100 % == scale factor 1.0
    except Exception:
        return 1.0  # Safe default — no scaling applied
