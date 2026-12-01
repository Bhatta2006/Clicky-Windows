"""
actions.py — Doing things on the user's computer, reliably and in order.

The model writes action tags; TagRouter turns each one into a job here.
Every job runs on ONE worker thread, strictly in the order it was written,
so "click the search box, type, press enter" really happens in that order.

  [OPEN:youtube.com/results?search_query=mrbeast]  open a website in the user's default browser
  [OPEN:notepad]                                     start an app
  [TYPE:hello world]                                 type text into whatever has focus
  [KEY:enter]  [KEY:ctrl+l]  [KEY:alt+tab]           press keys
  [WAIT:1500]                                        pause (ms), e.g. while a page loads
  (clicks and drags come from clicker.py)

Text is typed with SendInput Unicode events: any language, no clipboard use.
"""

from __future__ import annotations

import ctypes
import os
import queue
import re
import subprocess
import threading
import time
import webbrowser
from ctypes import wintypes
from urllib.parse import quote_plus

_user32 = ctypes.windll.user32

# ── Typing (SendInput, KEYEVENTF_UNICODE) ─────────────────────────────────────

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):  # only here so the union has the right size
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def type_text(text: str, delay: float = 0.008) -> None:
    print(f"[Actions] TYPE {text[:60]!r}")
    for ch in text:
        if ch == "\n":
            press_keys("enter")
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            seq = (_INPUT * 2)()
            for j, flags in enumerate((_KEYEVENTF_UNICODE, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP)):
                seq[j].type = _INPUT_KEYBOARD
                seq[j].u.ki = _KEYBDINPUT(0, code, flags, 0, 0)
            _user32.SendInput(2, seq, ctypes.sizeof(_INPUT))
        time.sleep(delay)


# ── Keys ──────────────────────────────────────────────────────────────────────

_KEY_ALIASES = {"return": "enter", "esc": "escape", "del": "delete", "control": "ctrl",
                "windows": "win", "cmd": "win", "pgup": "pageup", "pgdn": "pagedown",
                "spacebar": "space", "back": "backspace"}

last_escape_sent = 0.0  # time Clicky last pressed Escape itself

# Combos that could lock, log off or wreck things are never pressed by the model.
_BLOCKED_COMBOS = {("ctrl", "alt", "delete"), ("alt", "f4"), ("win", "l")}


def press_keys(combo: str) -> None:
    import pyautogui

    keys = [_KEY_ALIASES.get(k.strip().lower(), k.strip().lower())
            for k in re.split(r"\s*\+\s*", combo.strip()) if k.strip()]
    if not keys:
        return
    if tuple(sorted(keys)) in {tuple(sorted(c)) for c in _BLOCKED_COMBOS}:
        print(f"[Actions] KEY {combo} blocked")
        return
    print(f"[Actions] KEY {'+'.join(keys)}")
    global last_escape_sent
    if "escape" in keys:  # so the Esc-to-stop watcher knows this one was Clicky's
        last_escape_sent = time.time()
    pyautogui.hotkey(*keys, interval=0.03)
    if "escape" in keys:
        last_escape_sent = time.time()


def scroll(x: int, y: int, notches: int) -> None:
    """Scroll at a point; positive notches scroll down."""
    import pyautogui

    print(f"[Actions] SCROLL {notches} at ({x}, {y})")
    pyautogui.moveTo(x, y, duration=0.15)
    pyautogui.scroll(-120 * notches)


# ── Opening sites and apps ────────────────────────────────────────────────────

_URLISH = re.compile(r"^(https?://|www\.)|^[\w-]+(\.[\w-]+)+(:\d+)?([/?#].*)?$", re.I)


def normalize_url(target: str) -> str | None:
    t = target.strip().strip("'\"")
    if not t or " " in t.split("?")[0]:
        return None
    if _URLISH.search(t):
        return t if re.match(r"^https?://", t, re.I) else "https://" + t
    return None


def open_target(target: str) -> None:
    """A URL opens in the default browser (a new tab if it's already running).
    Anything else is treated as an app name; if Windows can't find it, it
    falls back to a web search so the user still gets somewhere useful."""
    url = normalize_url(target)
    if url:
        print(f"[Actions] OPEN url {url}")
        webbrowser.open(url, new=2)
        return
    name = target.strip()
    print(f"[Actions] OPEN app {name!r}")
    try:
        os.startfile(name)
        return
    except OSError:
        pass
    try:  # "start" also resolves App Paths and protocol handlers (ms-settings:, spotify: …)
        subprocess.run(["cmd", "/c", "start", "", name], check=True, capture_output=True, timeout=10,
                       creationflags=0x08000000)
        return
    except Exception:
        pass
    print(f"[Actions] couldn't start {name!r}; searching the web for it instead")
    webbrowser.open("https://www.google.com/search?q=" + quote_plus(name), new=2)


# ── The ordered queue ─────────────────────────────────────────────────────────

class ActionQueue:
    """FIFO of callables run one at a time on a single worker thread."""

    def __init__(self, before_each=None):
        self._q: "queue.Queue" = queue.Queue()
        self._before_each = before_each
        self._busy = 0
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self._generation = 0
        self.ran = 0  # actions executed since reset_count()
        threading.Thread(target=self._worker, daemon=True, name="clicky-actions").start()

    def put(self, name: str, fn, settle: float = 0.15) -> None:
        with self._lock:
            self._busy += 1
            self._idle.clear()
            gen = self._generation
        self._q.put((gen, name, fn, settle))

    def cancel(self) -> None:
        """Drop everything not started yet (barge-in)."""
        with self._lock:
            self._generation += 1

    def reset_count(self) -> None:
        self.ran = 0

    @property
    def busy(self) -> bool:
        return not self._idle.is_set()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        return self._idle.wait(timeout)

    def _worker(self):
        while True:
            gen, name, fn, settle = self._q.get()
            try:
                if gen == self._generation:
                    if self._before_each:
                        self._before_each()
                    fn()
                    self.ran += 1
                    time.sleep(settle)
            except Exception as err:
                print(f"[Actions] {name} failed: {err}")
            finally:
                with self._lock:
                    self._busy -= 1
                    if self._busy <= 0:
                        self._busy = 0
                        self._idle.set()
