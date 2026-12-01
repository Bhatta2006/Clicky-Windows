"""
escape_key.py — Press Esc to stop whatever Clicky is doing.

Polls GetAsyncKeyState (no keyboard hook, so it can never freeze typing) and
calls on_escape() on each fresh press. The key still reaches the app in
front as usual; the manager only reacts while Clicky is busy, and ignores
Escape presses that Clicky itself sends with [KEY:escape].
"""

from __future__ import annotations

import ctypes
import threading
import time

_user32 = ctypes.windll.user32
VK_ESCAPE = 0x1B


class EscapeKey:
    def __init__(self, on_escape, poll_seconds: float = 0.04):
        self._on_escape = on_escape
        self._poll = poll_seconds
        self._running = False

    def start(self):
        self._running = True
        threading.Thread(target=self._run, daemon=True, name="escape-key").start()

    def stop(self):
        self._running = False

    def _run(self):
        was_down = True  # ignore a press that is already held at start-up
        while self._running:
            down = bool(_user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
            if down and not was_down:
                try:
                    self._on_escape()
                except Exception as err:
                    print(f"[Escape] handler failed: {err}")
            was_down = down
            time.sleep(self._poll)
