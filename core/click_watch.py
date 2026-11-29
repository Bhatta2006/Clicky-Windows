"""
click_watch.py — Did the user click the thing Clicky pointed at?

After Clicky points at a target *and* its sentence asks the user to act on it
("click the gear", "open the File menu"), we watch the next left click for a
few seconds:

* inside the target (with a forgiving margin) → a happy chime and "got it"
* somewhere else                              → a soft "miss" sound, and the
                                                companion flies back to point again

Clicks on Clicky's own windows (the mic) are ignored, so starting a new
question never counts as a miss. Polls GetAsyncKeyState; no input hooks.
"""

from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from ctypes import wintypes

_user32 = ctypes.windll.user32
_VK_LBUTTON = 0x01

ACTION_WORDS = re.compile(
    r"\b(click|double-click|press|tap|select|choose|open|hit|toggle|check|drag|pick)\b", re.I
)


def asks_user_to_act(sentence: str) -> bool:
    return bool(ACTION_WORDS.search(sentence or ""))


def _own_window_at(x, y) -> bool:
    hwnd = _user32.WindowFromPoint(wintypes.POINT(x, y))
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


class ClickWatch:
    def __init__(self, on_hit, on_miss):
        self._on_hit = on_hit
        self._on_miss = on_miss
        self._token = 0

    def cancel(self):
        self._token += 1

    def watch(self, rect, timeout_s: float = 12.0, margin: int = 18):
        """rect = (left, top, right, bottom) in screen pixels."""
        self._token += 1
        token = self._token
        l, t, r, b = rect
        l, t, r, b = l - margin, t - margin, r + margin, b + margin

        def run():
            # wait for the button to be up first (it may be down right now)
            deadline = time.time() + timeout_s
            while _user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000:
                if token != self._token or time.time() > deadline:
                    return
                time.sleep(0.03)
            while time.time() < deadline:
                if token != self._token:
                    return
                if _user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000:
                    p = wintypes.POINT()
                    _user32.GetCursorPos(ctypes.byref(p))
                    if _own_window_at(p.x, p.y):
                        return  # user is talking to Clicky again
                    hit = l <= p.x <= r and t <= p.y <= b
                    self._token += 1
                    (self._on_hit if hit else self._on_miss)()
                    return
                time.sleep(0.03)

        threading.Thread(target=run, daemon=True, name="click-watch").start()
