"""
floating_mic.py — Premium obsidian-themed control interface.

Features:
  - Circular Orb Widget (diameter 48px, centered in 56x56 canvas).
  - Glowing outer ring that animates on hover.
  - Mathematically crisp, non-distorted white cursor icon.
  - Obsidian dark card-based settings panel.
  - Custom option-database overrides for dark combobox dropdown listbox menus.
"""

import threading
import time
import tkinter as tk
from tkinter import ttk

from config import (
    AVAILABLE_MODELS,
    CURSOR_BLUE,
    PANEL_BG_COLOR,
    PANEL_ACCENT_COLOR,
    TEXT_PRIMARY_COLOR,
    TEXT_SECONDARY_COLOR,
)

# ─── Design tokens ────────────────────────────────────────────────────────────
_CW         = 56            # Compact canvas size
_BG_KEY     = "#000001"     # Chroma-key transparent colour


class FloatingMic:
    """Draggable OS-style cursor widget. Drop-in for PanelWindow."""

    def __init__(self, root: tk.Tk, manager):
        self._root    = root
        self._manager = manager

        self._is_recording = False
        self._is_hovering  = False
        self._is_dragging  = False

        # Double-click detection
        self._last_click_ms   = 0.0
        self._dbl_ms          = 380

        # Drag
        self._drag_ox = 0
        self._drag_oy = 0

        # Status tooltip
        self._status = "Ready — click to record"
        self._tip: tk.Toplevel | None = None

        self._win: tk.Toplevel | None = None
        self._cv:  tk.Canvas   | None = None

        # Reference to open settings panel if active
        self._settings_panel = None

        self._build()

    # ─── Build ────────────────────────────────────────────────────────────────

    def _build(self):
        w = tk.Toplevel(self._root)
        self._win = w
        w.title("Clicky")
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.attributes("-transparentcolor", _BG_KEY)
        w.configure(bg=_BG_KEY)

        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        x  = sw - _CW - 24
        y  = sh - _CW - 68
        w.geometry(f"{_CW}x{_CW}+{x}+{y}")

        cv = tk.Canvas(w, width=_CW, height=_CW,
                       bg=_BG_KEY, highlightthickness=0, cursor="hand2")
        cv.pack()
        self._cv = cv

        cv.bind("<Button-1>",        self._on_press)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<B1-Motion>",       self._on_drag)
        cv.bind("<Enter>",           self._on_enter)
        cv.bind("<Leave>",           self._on_leave)

        self._draw()
        w.withdraw()

    # ─── Public API ───────────────────────────────────────────────────────────

    def show(self):
        if self._win:
            self._win.deiconify()

    def hide(self):
        if self._win:
            self._win.withdraw()

    def update_status(self, text: str):
        self._status = text
        if self._tip and self._tip.winfo_exists():
            for c in self._tip.winfo_children():
                for lc in c.winfo_children():
                    if isinstance(lc, tk.Label):
                        lc.configure(text=text)
        if self._settings_panel:
            self._settings_panel.update_status(text)

    # ─── Mouse ────────────────────────────────────────────────────────────────

    def _on_press(self, e):
        self._drag_ox, self._drag_oy = e.x_root, e.y_root
        self._is_dragging = False

    def _on_release(self, e):
        if self._is_dragging:
            self._is_dragging = False
            return
        now = time.time() * 1000
        if now - self._last_click_ms < self._dbl_ms:
            self._last_click_ms = 0
            self._open_settings()
        else:
            ts = now
            self._last_click_ms = now
            self._root.after(int(self._dbl_ms) + 60,
                             lambda: self._fire_single(ts))

    def _fire_single(self, ts):
        if self._last_click_ms == ts:
            self._toggle_recording()

    def _on_drag(self, e):
        dx = e.x_root - self._drag_ox
        dy = e.y_root - self._drag_oy
        if abs(dx) > 4 or abs(dy) > 4:
            self._is_dragging = True
        if self._is_dragging:
            nx = self._win.winfo_x() + dx
            ny = self._win.winfo_y() + dy
            self._win.geometry(f"+{nx}+{ny}")
            self._drag_ox, self._drag_oy = e.x_root, e.y_root

    def _on_enter(self, e):
        self._is_hovering = True
        self._show_tip()
        self._draw()

    def _on_leave(self, e):
        self._is_hovering = False
        self._hide_tip()
        self._draw()

    # ─── Tooltip ──────────────────────────────────────────────────────────────

    def _show_tip(self):
        if self._tip and self._tip.winfo_exists():
            return
        tip = tk.Toplevel(self._root)
        self._tip = tip
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=PANEL_BG_COLOR)

        outer = tk.Frame(tip, bg=CURSOR_BLUE, padx=1, pady=1)
        outer.pack()
        inner = tk.Frame(outer, bg=PANEL_BG_COLOR, padx=10, pady=6)
        inner.pack()

        tk.Label(inner, text=self._status,
                 bg=PANEL_BG_COLOR, fg=TEXT_PRIMARY_COLOR,
                 font=("Segoe UI", 9)).pack()

        wx = self._win.winfo_x()
        wy = self._win.winfo_y() - 36
        tip.geometry(f"+{wx}+{wy}")

    def _hide_tip(self):
        if self._tip:
            self._tip.destroy()
            self._tip = None

    # ─── Recording ────────────────────────────────────────────────────────────

    def _toggle_recording(self):
        if not self._is_recording:
            self._is_recording = True
            if self._settings_panel:
                self._settings_panel.update_recording_ui(True)
            self._draw()
            threading.Thread(target=self._do_start, daemon=True).start()
        else:
            self._is_recording = False
            if self._settings_panel:
                self._settings_panel.update_recording_ui(False)
            self._draw()
            threading.Thread(target=self._do_stop, daemon=True).start()

    def _do_start(self):
        self._manager._on_triple_ctrl_activated()
        self._manager._on_push_to_talk_pressed()

    def _do_stop(self):
        self._manager._on_push_to_talk_released()

    # ─── Settings ─────────────────────────────────────────────────────────────

    def _open_settings(self):
        _SettingsPanel(self._root, self._manager, self._win, self)

    # ─── Drawing — Orb & Centered Cursor ───────────────────────────────────────

    def _draw(self):
        cv = self._cv
        if not cv:
            return
        cv.delete("all")

        # Active colors based on state
        accent_color = "#ef4444" if self._is_recording else CURSOR_BLUE
        glow_color = "#fca5a5" if self._is_recording else "#93c5fd"

        # 1. Outer Glow Ring (slightly expands on hover)
        glow_r = 25 if self._is_hovering else 23
        cv.create_oval(
            28 - glow_r, 28 - glow_r, 28 + glow_r, 28 + glow_r,
            fill="", outline=glow_color, width=1, dash=(2, 4) if not self._is_recording else None
        )

        # 2. Core Button Circle
        core_r = 20 if self._is_hovering else 18
        cv.create_oval(
            28 - core_r, 28 - core_r, 28 + core_r, 28 + core_r,
            fill="#131924", outline=accent_color, width=2
        )

        # 3. Centered Cursor Icon (scaled on hover)
        scale = 1.4 if self._is_hovering else 1.2
        w_box = 11 * scale
        h_box = 19 * scale
        
        # Center the bounding box visually inside 56x56
        ox = 28 - (w_box / 2) + 0.5
        oy = 28 - (h_box / 2) + 1.0

        pts = [
            (0, 0),
            (0, 15),
            (4, 11),
            (8, 19),
            (10.5, 17.5),
            (6.5, 9.5),
            (11, 9.5)
        ]
        coords = []
        for px, py in pts:
            coords.append(ox + px * scale)
            coords.append(oy + py * scale)

        if self._is_recording:
            # Red cursor with white border when recording
            cv.create_polygon(coords, fill="#ef4444", outline="#ffffff", width=1)
        else:
            # White cursor with dark border when idle
            cv.create_polygon(coords, fill="#ffffff", outline="#131924", width=1)


# ─── Premium Settings Panel (Obsidian Dark Theme) ─────────────────────────────

class _SettingsPanel:
    """
    Sleek, minimalist dark settings panel.
    No FocusOut dismiss — closes via explicit X button to prevent focus loss bugs.
    """
    W, H = 340, 390

    def __init__(self, root, manager, mic_win, floating_mic):
        self._root = root
        self._manager = manager
        self._mic = floating_mic

        # Prevent duplicate panels
        if hasattr(self._manager, '_settings_win') and self._manager._settings_win and self._manager._settings_win.winfo_exists():
            self._manager._settings_win.lift()
            return

        sw = tk.Toplevel(root)
        self._win = sw
        self._manager._settings_win = sw

        sw.title("Clicky Settings")
        sw.overrideredirect(True)
        sw.attributes("-topmost", True)
        sw.configure(bg="#090d16")
        sw.resizable(False, False)

        # Style the Combobox dropdown listbox popup globally within this window
        sw.option_add("*TCombobox*Listbox.background", "#131924")
        sw.option_add("*TCombobox*Listbox.foreground", "#f8fafc")
        sw.option_add("*TCombobox*Listbox.selectBackground", "#3b82f6")
        sw.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        sw.option_add("*TCombobox*Listbox.font", ("Segoe UI", 9))
        sw.option_add("*TCombobox*Listbox.borderWidth", 0)
        sw.option_add("*TCombobox*Listbox.highlightThickness", 0)

        # Position to the left of the mic button
        mx = mic_win.winfo_x()
        my = mic_win.winfo_y()
        px = mx - self.W - 16
        py = my - self.H // 2 + 28  # Offset by half-width of the mic (56/2 = 28)

        sh = root.winfo_screenheight()
        sw_width = root.winfo_screenwidth()
        py = max(8, min(py, sh - self.H - 48))  # safety margin above taskbar
        px = max(8, min(px, sw_width - self.W - 8))
        sw.geometry(f"{self.W}x{self.H}+{px}+{py}")

        self._build()

    def _build(self):
        window = self._win

        # 1px border highlight frame for modern tech aesthetic
        outer_frame = tk.Frame(window, bg="#1f293d", padx=1, pady=1)
        outer_frame.pack(fill="both", expand=True)

        main = tk.Frame(outer_frame, bg="#090d16")
        main.pack(fill="both", expand=True)

        # ── Header ────────────────────────────────────────────────────────────
        header_frame = tk.Frame(main, bg="#090d16", pady=16, padx=16)
        header_frame.pack(fill="x")

        # Left side indicator & branding
        left_hdr = tk.Frame(header_frame, bg="#090d16")
        left_hdr.pack(side="left")

        # Status indicator light (dot)
        status_dot_canvas = tk.Canvas(left_hdr, width=8, height=8, bg="#090d16", highlightthickness=0)
        status_dot_canvas.pack(side="left", padx=(0, 8))
        self._dot_canvas = status_dot_canvas
        self._dot_id = status_dot_canvas.create_oval(
            0, 0, 8, 8,
            fill="#ef4444" if self._mic._is_recording else "#10b981",
            outline=""
        )

        tk.Label(
            left_hdr,
            text="Clicky",
            bg="#090d16",
            fg="#ffffff",
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left")

        # Close button in the top-right corner
        close_lbl = tk.Label(
            header_frame,
            text="×",
            bg="#090d16",
            fg="#94a3b8",
            font=("Segoe UI", 16, "bold"),
            cursor="hand2",
        )
        close_lbl.pack(side="right")
        close_lbl.bind("<Button-1>", lambda _: window.destroy())
        close_lbl.bind("<Enter>", lambda _: close_lbl.configure(fg="#ffffff"))
        close_lbl.bind("<Leave>", lambda _: close_lbl.configure(fg="#94a3b8"))

        # ── AI Model Section ──────────────────────────────────────────────────
        model_card = tk.Frame(main, bg="#131924", bd=1, highlightbackground="#1f293d", highlightthickness=1, padx=16, pady=14)
        model_card.pack(fill="x", padx=16, pady=(0, 12))

        tk.Label(
            model_card,
            text="ACTIVE MODEL",
            bg="#131924",
            fg="#64748b",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        model_var = tk.StringVar(value=self._manager._selected_model)

        style = ttk.Style()
        style.theme_use("default")
        style.configure(
            "Dark.TCombobox",
            fieldbackground="#131924",
            background="#1e293b",
            foreground="#f8fafc",
            selectbackground="#3b82f6",
            selectforeground="#ffffff",
            bordercolor="#1f293d",
            arrowcolor="#94a3b8",
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", "#131924")],
            background=[("readonly", "#131924")],
            foreground=[("readonly", "#f8fafc")],
        )

        model_menu = ttk.Combobox(
            model_card,
            textvariable=model_var,
            values=AVAILABLE_MODELS,
            state="readonly",
            style="Dark.TCombobox",
        )
        model_menu.pack(fill="x", ipady=4)
        model_menu.bind(
            "<<ComboboxSelected>>",
            lambda _: self._manager.set_model(model_var.get()),
        )

        # ── Voice Control Section ─────────────────────────────────────────────
        voice_card = tk.Frame(main, bg="#131924", bd=1, highlightbackground="#1f293d", highlightthickness=1, padx=16, pady=14)
        voice_card.pack(fill="x", padx=16, pady=(0, 12))

        tk.Label(
            voice_card,
            text="VOICE CONTROL",
            bg="#131924",
            fg="#64748b",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self._record_button = tk.Button(
            voice_card,
            text="⏹ Stop Recording" if self._mic._is_recording else "🔴 Start Recording",
            command=self._toggle_recording,
            bg="#ef4444" if self._mic._is_recording else "#1e293b",
            fg="white",
            activebackground="#dc2626" if self._mic._is_recording else "#334155",
            activeforeground="white",
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            pady=8,
            cursor="hand2",
            bd=0,
        )
        self._record_button.pack(fill="x")

        # ── Status label ──────────────────────────────────────────────────────
        status_frame = tk.Frame(main, bg="#090d16", padx=16)
        status_frame.pack(fill="x", pady=(4, 8))

        self._status_label = tk.Label(
            status_frame,
            text=self._mic._status,
            bg="#090d16",
            fg="#3b82f6",
            font=("Segoe UI", 9, "italic"),
            anchor="center",
            wraplength=self.W - 36,
        )
        self._status_label.pack(fill="x")

        # Connect this settings panel instance to the mic so status updates match
        self._mic._settings_panel = self

        # Clean up references on window close
        window.bind("<Destroy>", lambda _: self._on_destroy())

        # ── Quit Clicky Button (Prominent, Card-styled) ───────────────────────
        self._quit_button = tk.Button(
            main,
            text="Quit Clicky",
            command=self._manager.quit,
            bg="#131924",
            fg="#94a3b8",
            activebackground="#ef4444",
            activeforeground="white",
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            pady=8,
            cursor="hand2",
            bd=0,
            highlightbackground="#1f293d",
            highlightthickness=1,
        )
        self._quit_button.pack(fill="x", padx=16, pady=(4, 16), side="bottom")
        self._quit_button.bind("<Enter>", lambda _: self._quit_button.configure(bg="#ef4444", fg="white"))
        self._quit_button.bind("<Leave>", lambda _: self._quit_button.configure(bg="#131924", fg="#94a3b8"))

        # ── Footer ────────────────────────────────────────────────────────────
        footer_frame = tk.Frame(main, bg="#090d16", padx=16, pady=12)
        footer_frame.pack(fill="x", side="bottom")

        # Version info
        tk.Label(
            footer_frame,
            text="v1.1  ·  Windows",
            bg="#090d16",
            fg="#334155",
            font=("Segoe UI", 8),
        ).pack(side="left")

    def _toggle_recording(self):
        self._mic._toggle_recording()

    def update_recording_ui(self, is_recording: bool):
        if is_recording:
            self._record_button.configure(
                text="⏹ Stop Recording", bg="#ef4444", activebackground="#dc2626"
            )
            if hasattr(self, '_dot_canvas') and self._dot_canvas.winfo_exists():
                self._dot_canvas.itemconfig(self._dot_id, fill="#ef4444")
        else:
            self._record_button.configure(
                text="🔴 Start Recording", bg="#1e293b", activebackground="#334155"
            )
            if hasattr(self, '_dot_canvas') and self._dot_canvas.winfo_exists():
                self._dot_canvas.itemconfig(self._dot_id, fill="#10b981")

    def update_status(self, text: str):
        if self._status_label and self._status_label.winfo_exists():
            self._status_label.configure(text=text)

    def _on_destroy(self):
        self._mic._settings_panel = None
