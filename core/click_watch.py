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


_VK_RETURN = 0x0D
_VK_TAB = 0x09


class UserTurn:
    """
    Guided-lesson wait: Clicky gave one step and now waits for the user to do it.

    Starts watching the moment the step is shown (the user may click while
    Clicky is still talking) and records the first meaningful event:

      "hit"    the user clicked the target (rect given)
      "miss"   the user clicked somewhere else twice (rect given) — Clicky
               re-points after the first miss
      "click"  any click (no rect: "do this, then I'll look again")
      "key"    Enter or Tab (typing steps)
      "timeout" / "cancel"

    Clicks made by Clicky itself (while its action queue is busy) and clicks
    on Clicky's own windows are ignored. Polls GetAsyncKeyState; no hooks.
    """

    def __init__(self, rect, label: str, cancel_event, busy=lambda: False,
                 on_miss=None, on_remind=None, timeout_s: float = 150.0, margin: int = 18):
        self.rect = rect
        self.label = label
        self._cancel = cancel_event
        self._busy = busy
        self._on_miss = on_miss
        self._on_remind = on_remind
        self._timeout = timeout_s
        self._margin = margin
        self._done = threading.Event()
        self._stopped = False
        self.result = None   # (kind, (x, y) or None)
        threading.Thread(target=self._run, daemon=True, name="user-turn").start()

    def stop(self):
        self._stopped = True
        self._done.set()

    def wait(self, timeout: float | None = None):
        self._done.wait(timeout if timeout is not None else self._timeout + 5)
        return self.result or ("timeout", None)

    def _finish(self, kind, pos=None):
        if self.result is None:
            self.result = (kind, pos)
        self._done.set()

    def _inside(self, x, y) -> bool:
        if not self.rect:
            return False
        l, t, r, b = self.rect
        m = self._margin
        return l - m <= x <= r + m and t - m <= y <= b + m

    def _run(self):
        start = time.time()
        last_remind = start
        misses = 0
        down = {_VK_LBUTTON: True, _VK_RETURN: True, _VK_TAB: True}  # ignore keys already held
        while not self._stopped:
            if self._cancel.is_set():
                return self._finish("cancel")
            now = time.time()
            if now - start > self._timeout:
                return self._finish("timeout")
            if self._busy():  # Clicky's own clicks/typing are not the user's turn
                down = {k: True for k in down}
                time.sleep(0.05)
                continue
            for vk in down:
                pressed = bool(_user32.GetAsyncKeyState(vk) & 0x8000)
                was, down[vk] = down[vk], pressed
                if not pressed or was:
                    continue
                if vk in (_VK_RETURN, _VK_TAB):
                    return self._finish("key")
                p = wintypes.POINT()
                _user32.GetCursorPos(ctypes.byref(p))
                if _own_window_at(p.x, p.y):
                    continue  # the user is talking to Clicky; barge-in cancels us
                if self.rect is None:
                    return self._finish("click", (p.x, p.y))
                if self._inside(p.x, p.y):
                    return self._finish("hit", (p.x, p.y))
                misses += 1
                if misses >= 2:
                    return self._finish("miss", (p.x, p.y))
                if self._on_miss:
                    self._on_miss()
                last_remind = now
            if self._on_remind and self.rect and now - last_remind > 12:
                last_remind = now
                self._on_remind()
            time.sleep(0.03)
