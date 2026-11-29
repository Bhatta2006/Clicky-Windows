"""
app_context.py — What the user is working in, as one short line for the model.

Reads the foreground window (skipping Clicky's own windows), its title and the
program it belongs to, e.g.

    active app: Code.exe — window title: "tag_router.py - Clicky-Windows - Visual Studio Code"

Pure Win32 via ctypes; takes well under a millisecond.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _title(hwnd) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _exe_name(hwnd) -> str:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(520)
        buf = ctypes.create_unicode_buffer(size.value)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def active_window():
    """(exe, title) of the window the user is working in, or ('', '')."""
    try:
        from core.ui_locator import _target_window

        hwnd = _target_window()
    except Exception:
        hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    return _exe_name(hwnd), _title(hwnd)


def describe() -> str:
    exe, title = active_window()
    if not exe and not title:
        return ""
    title = title.replace('"', "'")[:160]
    return f'active app: {exe or "unknown"} — window title: "{title}"'


# ── Wider context for doing tasks: default browser and what's open ───────────

_BROWSER_NAMES = {"firefox": "Firefox", "chrome": "Google Chrome", "msedge": "Microsoft Edge",
                  "edge": "Microsoft Edge", "brave": "Brave", "opera": "Opera", "vivaldi": "Vivaldi",
                  "comet": "Comet", "arc": "Arc", "zen": "Zen"}


def default_browser() -> str:
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
        prog = winreg.QueryValueEx(key, "ProgId")[0].lower()
    except Exception:
        return ""
    for k, v in _BROWSER_NAMES.items():
        if k in prog:
            return v
    return prog.split(".")[0]


_SKIP_EXES = {"explorer.exe", "textinputhost.exe", "applicationframehost.exe", "shellexperiencehost.exe",
              "searchhost.exe", "startmenuexperiencehost.exe", "systemsettings.exe", "python.exe",
              "pythonw.exe", "lockapp.exe", "widgets.exe"}


def open_windows(limit: int = 14) -> list:
    """[(exe, title)] of visible top-level app windows, front to back."""
    found, seen = [], set()
    GW_HWNDNEXT, GWL_EXSTYLE, WS_EX_TOOLWINDOW = 2, -20, 0x80
    me = os.getpid()
    hwnd = _user32.GetTopWindow(None)
    guard = 0
    while hwnd and guard < 2000 and len(found) < limit:
        guard += 1
        try:
            if (_user32.IsWindowVisible(hwnd)
                    and not (_user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW)):
                title = _title(hwnd)
                pid = wintypes.DWORD()
                _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if title and pid.value != me:
                    exe = _exe_name(hwnd)
                    if exe and exe.lower() not in _SKIP_EXES and (exe, title) not in seen:
                        seen.add((exe, title))
                        found.append((exe, title.replace('"', "'")[:80]))
        except Exception:
            pass
        hwnd = _user32.GetWindow(hwnd, GW_HWNDNEXT)
    return found


def describe_for_tasks() -> str:
    lines = []
    browser = default_browser()
    if browser:
        lines.append(f"default web browser: {browser} ([OPEN:url] opens links in it)")
    wins = open_windows()
    if wins:
        lines.append("open windows (front to back): " + "; ".join(f'{e} "{t}"' for e, t in wins))
    return "\n".join(lines)
