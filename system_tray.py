"""
system_tray.py — Windows system tray icon (replaces NSStatusItem / MenuBarPanelManager).

Creates a blue circle tray icon using pystray + Pillow. Right-clicking shows
a context menu with "Open Clicky" and "Quit" — matching the Mac menu bar panel.

Runs on a background daemon thread so the tkinter main loop is not blocked.
"""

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
    draw  = ImageDraw.Draw(image)

    # Parse hex colour to RGB tuple
    r = int(CURSOR_BLUE[1:3], 16)
    g = int(CURSOR_BLUE[3:5], 16)
    b = int(CURSOR_BLUE[5:7], 16)

    # Outer blue filled circle
    draw.ellipse([4, 4, 60, 60], fill=(r, g, b, 255))

    # Inner white dot — gives the icon a distinctive "eye" feel
    draw.ellipse([24, 24, 40, 40], fill=(255, 255, 255, 200))

    return image


def run_system_tray(companion_manager) -> pystray.Icon:
    """
    Create and run the system tray icon in a daemon thread.

    Parameters
    ----------
    companion_manager: CompanionManager instance.

    Returns
    -------
    The pystray.Icon object (call icon.stop() to remove it).
    """
    icon_image = _create_clicky_tray_icon()

    def on_open_panel(icon, item):
        """Show the companion control panel."""
        companion_manager.show_panel()

    def on_quit(icon, item):
        """Quit the application cleanly."""
        icon.stop()
        companion_manager.quit()

    menu = pystray.Menu(
        pystray.MenuItem("Open Clicky", on_open_panel, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", on_quit),
    )

    icon = pystray.Icon(
        name="Clicky",
        icon=icon_image,
        title="Clicky — AI Screen Companion",
        menu=menu,
    )

    # Run pystray on a daemon thread; it has its own event loop
    tray_thread = threading.Thread(target=icon.run, daemon=True)
    tray_thread.start()

    return icon
