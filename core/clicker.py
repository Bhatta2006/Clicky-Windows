"""
clicker.py — pyautogui click / drag wrapper for Clicky Windows.

All mouse movements are animated (moveTo with duration) so the user can
see exactly where Clicky is about to interact before it acts.

Tag inputs handled by tag_router.py:
    [CLICK:x,y]          — single left click
    [RCLICK:x,y]         — right click (context menu)
    [DCLICK:x,y]         — double click
    [DRAG:x1,y1:x2,y2]  — click-hold drag
"""

import pyautogui

import time

# Move mouse to top-left corner to abort any in-progress automation
pyautogui.FAILSAFE = True

# Small pause between consecutive pyautogui calls for stability
pyautogui.PAUSE = 0.0

# Duration (seconds) for the animated mouse movement — long enough for the
# user to see it, short enough not to be annoying.
_MOVE_DURATION = 0.25
_DRAG_MOVE_DURATION = 0.20
_DRAG_DURATION = 0.40


class Clicker:
    """
    Executes synthetic mouse actions via pyautogui.

    All coordinates must be in logical-pixel space (already corrected by
    screen_capture.py's DPI-aware resize).
    """

    def click(self, x: int, y: int) -> None:
        """Animate the cursor to (x, y) then single left-click."""
        print(f"[Clicker] Executing left-click at ({x}, {y})")
        pyautogui.moveTo(x, y, duration=_MOVE_DURATION)
        time.sleep(0.05)   # Settle pause — ensures moveTo fully completes
        pyautogui.click()

    def right_click(self, x: int, y: int) -> None:
        """Animate the cursor to (x, y) then right-click."""
        print(f"[Clicker] Executing right-click at ({x}, {y})")
        pyautogui.moveTo(x, y, duration=_MOVE_DURATION)
        time.sleep(0.05)
        pyautogui.rightClick()

    def double_click(self, x: int, y: int) -> None:
        """Animate the cursor to (x, y) then double-click."""
        print(f"[Clicker] Executing double-click at ({x}, {y})")
        pyautogui.moveTo(x, y, duration=_MOVE_DURATION)
        time.sleep(0.05)
        pyautogui.doubleClick()

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        """Click-hold at (x1, y1) and drag to (x2, y2)."""
        print(f"[Clicker] Executing drag from ({x1}, {y1}) to ({x2}, {y2})")
        pyautogui.moveTo(x1, y1, duration=_DRAG_MOVE_DURATION)
        time.sleep(0.05)
        pyautogui.dragTo(x2, y2, duration=_DRAG_DURATION, button="left")
