"""
system_tray.py — Windows system tray icon (replaces NSStatusItem / MenuBarPanelManager).

Creates a blue circle tray icon using pystray + Pillow.
Left-clicking the icon immediately activates Clicky.
Right-clicking shows a context menu with "Open Clicky", "Start at Boot", and "Quit".
"""

import os
import sys
import subprocess
import threading

import pystray
from PIL import Image, ImageDraw

from config import CURSOR_BLUE


def _create_clicky_tray_icon() -> Image.Image:
    """
    Generate a 64×64 RGBA tray icon — a blue filled circle with a small
    white inner circle (eye), matching Clicky's visual identity.
    """
    icon_size = 64
    image = Image.new("RGBA", (icon_size, icon_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    # Parse hex colour to RGB tuple
    r = int(CURSOR_BLUE[1:3], 16)
    g = int(CURSOR_BLUE[3:5], 16)
    b = int(CURSOR_BLUE[5:7], 16)

    # Outer blue filled circle
    draw.ellipse([4, 4, 60, 60], fill=(r, g, b, 255))

    # Inner white dot — gives the icon a distinctive "eye" feel
    draw.ellipse([24, 24, 40, 40], fill=(255, 255, 255, 200))

    return image


# ─── Windows Startup Helpers ──────────────────────────────────────────────────

def get_startup_shortcut_path() -> str | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "Clicky.lnk")


def is_startup_enabled() -> bool:
    path = get_startup_shortcut_path()
    return os.path.exists(path) if path else False


def set_startup_enabled(enabled: bool):
    path = get_startup_shortcut_path()
    if not path:
        return
    if enabled:
        # Resolve pythonw.exe path (runs GUI apps silently without console window)
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            pythonw_exe = exe[:-10] + "pythonw.exe"
        else:
            pythonw_exe = exe

        project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        main_py = os.path.join(project_dir, "main.py")

        # PowerShell script to generate shortcut
        ps_cmd = (
            f"$WshShell = New-Object -ComObject WScript.Shell; "
            f"$Shortcut = $WshShell.CreateShortcut('{path}'); "
            f"$Shortcut.TargetPath = '{pythonw_exe}'; "
            f"$Shortcut.Arguments = '\"{main_py}\"'; "
            f"$Shortcut.WorkingDirectory = '{project_dir}'; "
            f"$Shortcut.Description = 'Clicky — AI Screen Companion'; "
            f"$Shortcut.Save()"
        )
        try:
            subprocess.run(["powershell", "-Command", ps_cmd], capture_output=True, check=True)
            print("[Startup] Clicky registered for silent launch at system boot.")
        except Exception as e:
            print(f"[Startup] Error registering shortcut: {e}")
    else:
        try:
            if os.path.exists(path):
                os.remove(path)
                print("[Startup] Clicky deregistered from startup.")
        except Exception as e:
            print(f"[Startup] Error removing startup shortcut: {e}")


# ─── System Tray Runner ───────────────────────────────────────────────────────

def run_system_tray(companion_manager) -> pystray.Icon:
    """
    Create and run the system tray icon in a daemon thread.

    Parameters
    ----------
    companion_manager: CompanionManager instance.

    Returns
    -------
    The pystray.Icon object.
    """
    icon_image = _create_clicky_tray_icon()

    def on_open_panel(icon, item=None):
        """Show the companion control panel."""
        companion_manager.show_panel()

    def on_toggle_startup(icon, item):
        """Toggle startup shortcut check state."""
        enabled = not is_startup_enabled()
        set_startup_enabled(enabled)

    def on_quit(icon, item=None):
        """Quit the application cleanly."""
        icon.stop()
        companion_manager.quit()

    menu = pystray.Menu(
        pystray.MenuItem("Open Clicky", on_open_panel, default=True),
        pystray.MenuItem("Start at Boot", on_toggle_startup, checked=lambda item: is_startup_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", on_quit),
    )

    icon = pystray.Icon(
        name="Clicky",
        icon=icon_image,
        title="Clicky — AI Screen Companion",
        menu=menu,
        action=on_open_panel,
    )

    # Run pystray on a daemon thread
    tray_thread = threading.Thread(target=icon.run, daemon=True)
    tray_thread.start()

    return icon
