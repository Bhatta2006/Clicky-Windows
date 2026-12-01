"""
main.py — Entry point for Clicky Windows.

Mirrors leanring_buddyApp.swift:
  - Mac:     LSUIElement=true hides the dock icon; the app lives in NSStatusItem.
  - Windows: root.withdraw() hides the root window; the app lives in the system tray.

Launch order:
  1. Create hidden tkinter root (no taskbar/window appears).
  2. Instantiate CompanionManager (boots all subsystems, registers hotkey).
  3. Launch system tray icon on a background daemon thread.
  4. Run the tkinter main loop (drives overlay redraws, scheduled callbacks).
"""

import sys
import io

# Force UTF-8 for stdout to prevent UnicodeEncodeErrors with emojis on Windows
if sys.stdout is not None and getattr(sys.stdout, "encoding", "").lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import tkinter as tk

# Windows-only: raise the DPI awareness level so the overlay window
# is positioned and sized correctly on HiDPI / 4K displays.
try:
    import ctypes

    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    pass


def _already_running() -> bool:
    """One Clicky at a time: a second launch just exits quietly."""
    try:
        global _instance_mutex  # keep the handle alive for the life of the process
        _instance_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ClickyCompanionSingleInstance")
        return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def main():
    if _already_running():
        print("🎯 Clicky is already running (look for the orb).")
        try:
            ctypes.windll.user32.MessageBoxW(None, "Clicky is already running.\nLook for the orb on your screen.",
                                             "Clicky", 0x40 | 0x40000)
        except Exception:
            pass
        return
    print("🎯 Clicky: Starting…")

    # ── Hidden root window ────────────────────────────────────────────────────
    # tkinter requires a root Tk() instance even though the app lives in the
    # system tray. withdraw() hides it — no taskbar entry, no visible window.
    root = tk.Tk()
    root.withdraw()
    root.title("Clicky")

    # Prevent the app from quitting if the user closes any popup window;
    # only CompanionManager.quit() should terminate the process.
    root.protocol("WM_DELETE_WINDOW", lambda: None)

    # ── Boot the companion ────────────────────────────────────────────────────
    from core.companion_manager import CompanionManager

    manager = CompanionManager(root)

    # ── System tray icon ──────────────────────────────────────────────────────
    # Runs pystray on a daemon thread so it doesn't block the tkinter loop.
    from ui.system_tray import run_system_tray

    tray_icon = run_system_tray(manager)

    print(
        "🎯 Clicky: Ready. Hold Ctrl+Alt to talk; click the orb to pick a model, right-click it for more."
    )

    # ── tkinter main loop ─────────────────────────────────────────────────────
    # Drives all root.after() callbacks (overlay redraws, state updates).
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        tray_icon.stop()
        print("🎯 Clicky: Goodbye.")
        sys.exit(0)


if __name__ == "__main__":
    main()
