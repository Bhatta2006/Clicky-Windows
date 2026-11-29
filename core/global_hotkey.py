"""
global_hotkey.py — A system-wide shortcut via Win32 RegisterHotKey.

Unlike a low-level keyboard hook (the `keyboard` library), RegisterHotKey asks
Windows to tell us only about one key combination, so it can never slow down
or freeze typing in other apps. Runs a tiny message loop on its own thread.

    hk = GlobalHotkey("ctrl+alt+space", on_press=toggle)
    hk.start()
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

_MOD = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_VK = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
       "backspace": 0x08, "`": 0xC0, "/": 0xBF, ";": 0xBA, "'": 0xDE}


def _parse(combo: str):
    mods, vk = 0, None
    for part in (p.strip().lower() for p in combo.split("+")):
        if part in _MOD:
            mods |= _MOD[part]
        elif part in _VK:
            vk = _VK[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            vk = 0x6F + int(part[1:])  # F1 = 0x70
        else:
            raise ValueError(f"unknown key '{part}' in hotkey '{combo}'")
    if vk is None:
        raise ValueError(f"hotkey '{combo}' has no main key")
    return mods | _MOD_NOREPEAT, vk


class GlobalHotkey:
    def __init__(self, combo: str, on_press, hotkey_id: int = 0xC11C):
        self.combo = combo
        self._on_press = on_press
        self._id = hotkey_id
        self._thread_id = None
        self.registered = False

    def start(self) -> None:
        """Registers the first free combo of a comma-separated list
        ("ctrl+alt+space, ctrl+shift+`"); self.combo becomes the one in use."""
        choices = [(c.strip(), *_parse(c)) for c in self.combo.split(",") if c.strip()]
        ready = threading.Event()

        def loop():
            self._thread_id = _kernel32.GetCurrentThreadId()
            for name, mods, vk in choices:
                if _user32.RegisterHotKey(None, self._id, mods, vk):
                    self.combo, self.registered = name, True
                    break
                print(f"[Hotkey] {name} is already used by another app")
            ready.set()
            if not self.registered:
                print("[Hotkey] no free shortcut; use the mic button instead.")
                return
            print(f"[Hotkey] {self.combo} toggles recording")
            msg = wintypes.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY and msg.wParam == self._id:
                    try:
                        self._on_press()
                    except Exception as err:
                        print(f"[Hotkey] handler failed: {err}")
            _user32.UnregisterHotKey(None, self._id)

        threading.Thread(target=loop, daemon=True, name="global-hotkey").start()
        ready.wait(2.0)

    def stop(self) -> None:
        if self._thread_id:
            _user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
