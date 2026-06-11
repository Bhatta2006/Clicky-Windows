"""
panel_window.py — Companion control panel dropdown UI.

Mirrors CompanionPanelView.swift:
  - Dark floating window with model picker, hotkey instructions, status label.
  - Positioned near the system tray (bottom-right corner of screen).
  - Always-on-top; dismisses on outside click.
"""

import tkinter as tk
from tkinter import ttk
import threading

from config import (
    AVAILABLE_MODELS,
    DEFAULT_MODEL,
    PANEL_BG_COLOR,
    PANEL_ACCENT_COLOR,
    TEXT_PRIMARY_COLOR,
    TEXT_SECONDARY_COLOR,
    CURSOR_BLUE,
)


class PanelWindow:
    """
    Floating control panel shown when the user clicks the tray icon.
    Mirrors the MenuBarPanel + CompanionPanelView in the Mac codebase.
    """

    def __init__(self, root: tk.Tk, manager):
        """
        Parameters
        ----------
        root:    tkinter root window.
        manager: CompanionManager — provides set_model() and quit() callbacks.
        """
        self._root = root
        self._manager = manager
        self._window: tk.Toplevel | None = None
        self._status_label: tk.Label | None = None
        self._outside_click_monitor_id = None

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    def show(self):
        """Show the panel, or lift it if already visible."""
        if self._window and self._window.winfo_exists():
            self._window.lift()
            return
        self._build_panel()

    def hide(self):
        """Close the panel window."""
        if self._window and self._window.winfo_exists():
            self._window.destroy()
            self._window = None

    def update_status(self, status_text: str):
        """Update the status text shown inside the panel."""
        if self._status_label and self._window and self._window.winfo_exists():
            self._status_label.configure(text=status_text)

    # ──────────────────────────────────────────────────────────────────────────
    # Panel construction
    # ──────────────────────────────────────────────────────────────────────────

    def _build_panel(self):
        """Create and display the control panel window."""
        self._window = tk.Toplevel(self._root)
        self._window.title("Clicky")
        self._window.configure(bg=PANEL_BG_COLOR)
        self._window.attributes("-topmost", True)
        self._window.resizable(False, False)
        self._window.overrideredirect(True)  # No title bar — custom chrome

        panel_width = 320
        panel_height = 440

        # Position in the bottom-right corner near the system tray
        screen_width = self._root.winfo_screenwidth()
        screen_height = self._root.winfo_screenheight()
        x_pos = screen_width - panel_width - 16
        y_pos = screen_height - panel_height - 48  # 48 px above taskbar

        self._window.geometry(f"{panel_width}x{panel_height}+{x_pos}+{y_pos}")

        self._build_panel_content(panel_width, panel_height)

        # Dismiss on outside click (mirrors the Mac click-outside-to-dismiss monitor)
        self._window.after(200, self._install_outside_click_monitor)

        self._window.protocol("WM_DELETE_WINDOW", self.hide)

    def _build_panel_content(self, width: int, height: int):
        """Populate the panel with all UI widgets."""
        window = self._window

        # ── Header ────────────────────────────────────────────────────────────
        header_frame = tk.Frame(window, bg=PANEL_BG_COLOR, pady=16)
        header_frame.pack(fill="x")

        tk.Label(
            header_frame,
            text="⬡  Clicky",
            bg=PANEL_BG_COLOR,
            fg=CURSOR_BLUE,
            font=("Segoe UI", 16, "bold"),
        ).pack()

        tk.Label(
            header_frame,
            text="Your AI screen companion",
            bg=PANEL_BG_COLOR,
            fg=TEXT_SECONDARY_COLOR,
            font=("Segoe UI", 9),
        ).pack()

        # ── Separator ─────────────────────────────────────────────────────────
        tk.Frame(window, bg=PANEL_ACCENT_COLOR, height=1).pack(fill="x", padx=16)

        # ── Model picker ──────────────────────────────────────────────────────
        model_section = tk.Frame(window, bg=PANEL_BG_COLOR, padx=16, pady=14)
        model_section.pack(fill="x")

        tk.Label(
            model_section,
            text="AI Model",
            bg=PANEL_BG_COLOR,
            fg=TEXT_SECONDARY_COLOR,
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x")

        model_var = tk.StringVar(value=DEFAULT_MODEL)

        # Style the combobox to match the dark theme
        style = ttk.Style()
        style.theme_use("default")
        style.configure(
            "Dark.TCombobox",
            fieldbackground=PANEL_ACCENT_COLOR,
            background=PANEL_ACCENT_COLOR,
            foreground=TEXT_PRIMARY_COLOR,
            selectbackground=CURSOR_BLUE,
            selectforeground="white",
        )

        model_menu = ttk.Combobox(
            model_section,
            textvariable=model_var,
            values=AVAILABLE_MODELS,
            state="readonly",
            width=36,
            style="Dark.TCombobox",
        )
        model_menu.pack(fill="x", pady=(4, 0))
        model_menu.bind(
            "<<ComboboxSelected>>",
            lambda _: self._manager.set_model(model_var.get()),
        )

        # ── Separator ─────────────────────────────────────────────────────────
        tk.Frame(window, bg=PANEL_ACCENT_COLOR, height=1).pack(fill="x", padx=16)

        # ── Recording Button (Replaces Hotkey Instructions) ───────────────────
        instruction_frame = tk.Frame(window, bg=PANEL_BG_COLOR, padx=16, pady=16)
        instruction_frame.pack(fill="x")

        tk.Label(
            instruction_frame,
            text="Voice Input",
            bg=PANEL_BG_COLOR,
            fg=TEXT_SECONDARY_COLOR,
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x")

        self._is_recording = False
        self._record_button = tk.Button(
            instruction_frame,
            text="🔴 Start Recording",
            command=self.toggle_recording,
            bg=PANEL_ACCENT_COLOR,
            fg=TEXT_PRIMARY_COLOR,
            activebackground="#475569",
            activeforeground="white",
            relief="flat",
            font=("Segoe UI", 11, "bold"),
            pady=12,
            cursor="hand2",
        )
        self._record_button.pack(fill="x", pady=(6, 0))

        # Hover effect
        self._record_button.bind(
            "<Enter>",
            lambda _: (
                self._record_button.configure(bg="#3b82f6")
                if not self._is_recording
                else None
            ),
        )
        self._record_button.bind(
            "<Leave>",
            lambda _: (
                self._record_button.configure(bg=PANEL_ACCENT_COLOR)
                if not self._is_recording
                else None
            ),
        )

        # ── Status label ──────────────────────────────────────────────────────
        self._status_label = tk.Label(
            window,
            text="Ready",
            bg=PANEL_BG_COLOR,
            fg=CURSOR_BLUE,
            font=("Segoe UI", 10),
        )
        self._status_label.pack(pady=8)

        # ── Separator ─────────────────────────────────────────────────────────
        tk.Frame(window, bg=PANEL_ACCENT_COLOR, height=1).pack(fill="x", padx=16)

        # ── Quit button ───────────────────────────────────────────────────────
        quit_button = tk.Button(
            window,
            text="Quit Clicky",
            command=self._manager.quit,
            bg="#1e293b",
            fg=TEXT_SECONDARY_COLOR,
            activebackground="#374151",
            activeforeground=TEXT_PRIMARY_COLOR,
            relief="flat",
            font=("Segoe UI", 9),
            padx=16,
            pady=8,
            cursor="hand2",
        )
        quit_button.pack(pady=16, side="bottom")

        # Hover effect on quit button
        quit_button.bind(
            "<Enter>", lambda _: quit_button.configure(fg=TEXT_PRIMARY_COLOR)
        )
        quit_button.bind(
            "<Leave>", lambda _: quit_button.configure(fg=TEXT_SECONDARY_COLOR)
        )

    def toggle_recording(self):
        import threading

        if not self._is_recording:
            # Update UI immediately (main thread)
            self._is_recording = True
            self._record_button.configure(
                text="⏹ Stop Recording", fg="white", bg="#ef4444"
            )
            self._status_label.configure(text="Starting mic…")

            # Run actual recording start on a background thread
            def _start():
                self._manager._on_triple_ctrl_activated()
                self._manager._on_push_to_talk_pressed()

            threading.Thread(target=_start, daemon=True).start()
        else:
            # Update UI immediately (main thread)
            self._is_recording = False
            self._record_button.configure(
                text="🔴 Start Recording", fg=TEXT_PRIMARY_COLOR, bg=PANEL_ACCENT_COLOR
            )
            self._status_label.configure(text="Processing…")

            # Run actual recording stop on a background thread
            def _stop():
                self._manager._on_push_to_talk_released()

            threading.Thread(target=_stop, daemon=True).start()

    # ──────────────────────────────────────────────────────────────────────────
    # Outside-click dismiss (DISABLED FOR UI BUTTON MODE)
    # ──────────────────────────────────────────────────────────────────────────

    def _install_outside_click_monitor(self):
        """
        Disabled while we use the UI record button so the panel stays open.
        """
        pass
