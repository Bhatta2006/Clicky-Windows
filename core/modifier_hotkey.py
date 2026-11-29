"""
modifier_hotkey.py — Push-to-talk on a modifier-only combo, e.g. Ctrl+Alt.

Windows' RegisterHotKey can't register a combo made only of modifiers, and a
low-level keyboard hook is what used to freeze typing. So this polls
GetAsyncKeyState ~30 times a second on its own thread: cheap, and it can
never block input.

Behaviour
  hold Ctrl+Alt  (≥ 0.3 s)  → on_hold_start(); release → on_hold_end()
  quick tap      (< 0.3 s)  → on_tap()   (toggle hands-free listening)

It stays out of the way of real shortcuts: if any other key is pressed while
the combo is down (Ctrl+Alt+T, Ctrl+Alt+Del, …) that press is ignored. AltGr
(sent as Left Ctrl + Right Alt on many keyboards) is also ignored, so typing
characters like @ or € never starts recording.
"""

from __future__ import annotations

import ctypes
import threading
import time

_user32 = ctypes.windll.user32

VK_LCONTROL, VK_RCONTROL = 0xA2, 0xA3
VK_LMENU, VK_RMENU = 0xA4, 0xA5
VK_LSHIFT, VK_RSHIFT = 0xA0, 0xA1
VK_LWIN, VK_RWIN = 0x5B, 0x5C
_MODIFIER_VKS = {0x10, 0x11, 0x12, VK_LCONTROL, VK_RCONTROL, VK_LMENU, VK_RMENU}
# Everything that counts as "another key" (keyboard keys + mouse buttons excluded)
_OTHER_VKS = [vk for vk in range(0x08, 0xFF) if vk not in _MODIFIER_VKS and vk not in (0x01, 0x02, 0x04, 0x05, 0x06)]

HOLD_SECONDS = 0.3
POLL_SECONDS = 0.03


def _down(vk) -> bool:
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def _combo_down() -> bool:
    """Ctrl+Alt is held — but not AltGr (Left Ctrl + Right Alt only)."""
    lc, rc, la, ra = _down(VK_LCONTROL), _down(VK_RCONTROL), _down(VK_LMENU), _down(VK_RMENU)
    if not (lc or rc) or not (la or ra):
        return False
    if ra and not la and lc and not rc:  # AltGr
        return False
    return True


def _other_key_down() -> bool:
    return any(_down(vk) for vk in _OTHER_VKS)


class ModifierHotkey:
    def __init__(self, on_hold_start, on_hold_end, on_tap):
        self._on_hold_start = on_hold_start
        self._on_hold_end = on_hold_end
        self._on_tap = on_tap
        self._stop = threading.Event()
        self.label = "Ctrl+Alt"

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="ptt-ctrl-alt").start()
        print(f"[Hotkey] hold {self.label} to talk (tap to toggle)")

    def stop(self):
        self._stop.set()

    def _fire(self, cb):
        try:
            cb()
        except Exception as err:
            print(f"[Hotkey] handler failed: {err}")

    def _loop(self):
        while not self._stop.is_set():
            time.sleep(POLL_SECONDS)
            if not _combo_down():
                continue
            if _other_key_down():  # part of some other shortcut: wait until all keys are up
                self._wait_all_up()
                continue

            pressed_at = time.time()
            holding = False
            spoiled = False
            while _combo_down() and not self._stop.is_set():
                if _other_key_down():
                    spoiled = True
                    break
                if not holding and time.time() - pressed_at >= HOLD_SECONDS:
                    holding = True
                    self._fire(self._on_hold_start)
                time.sleep(POLL_SECONDS)

            if holding:
                # released (or another key joined in): send what was said
                self._fire(self._on_hold_end)
            elif not spoiled:
                self._fire(self._on_tap)
            self._wait_all_up()

    def _wait_all_up(self):
        while not self._stop.is_set() and (
            _down(VK_LCONTROL) or _down(VK_RCONTROL) or _down(VK_LMENU) or _down(VK_RMENU)
        ):
            time.sleep(POLL_SECONDS)
