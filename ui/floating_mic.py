"""
floating_mic.py — Clicky's floating orb + settings card ("Clicky Ink" style).

Orb (draggable, bottom-right by default)
  click         start / stop recording
  double-click  settings card
  right-click   menu: Ask about this…, sounds on/off, settings, quit

The orb shows what Clicky is doing:
  idle        ink-dark orb, vermilion pointer
  listening   vermilion orb with a breathing halo
  processing  teal arc running around the orb
  responding  three little sound waves
"""

from __future__ import annotations

import math
import threading
import time
import tkinter as tk
from tkinter import ttk

from config import AVAILABLE_MODELS
from ui import ink

_CW = 64              # orb canvas size
_BG_KEY = "#000001"   # chroma-key transparent colour
_ORB = "#1F1A16"      # warm ink-dark
_ORB_EDGE = "#3A302A"
_MUTED = "#8C7F73"


def _exclude_from_capture(win):
    """Keep this Clicky window out of the screenshots sent to the AI."""
    try:
        from core.screen_capture import exclude_window_from_capture
        exclude_window_from_capture(win)
    except Exception:
        pass


class FloatingMic:
    def __init__(self, root: tk.Tk, manager):
        self._root = root
        self._manager = manager

        self._is_recording = False
        self._is_hovering = False
        self._is_dragging = False
        self._state = "idle"
        self._anim_job = None

        self._last_click_ms = 0.0
        self._dbl_ms = 340
        self._drag_ox = 0
        self._drag_oy = 0

        self._status = "Click to talk"
        self._tip: tk.Toplevel | None = None
        self._tip_label: tk.Label | None = None
        self._win: tk.Toplevel | None = None
        self._cv: tk.Canvas | None = None
        self._settings_panel = None
        self._sounds_var = tk.BooleanVar(value=True)
        self._build()

    # ── Build ─────────────────────────────────────────────────────────────────

    def _build(self):
        w = tk.Toplevel(self._root)
        self._win = w
        w.title("Clicky")
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.attributes("-transparentcolor", _BG_KEY)
        w.configure(bg=_BG_KEY)

        sw, sh = self._root.winfo_screenwidth(), self._root.winfo_screenheight()
        w.geometry(f"{_CW}x{_CW}+{sw - _CW - 24}+{sh - _CW - 72}")

        cv = tk.Canvas(w, width=_CW, height=_CW, bg=_BG_KEY, highlightthickness=0, cursor="hand2")
        cv.pack()
        self._cv = cv
        cv.bind("<Button-1>", self._on_press)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<B1-Motion>", self._on_drag)
        cv.bind("<Button-3>", self._on_menu)
        cv.bind("<Enter>", self._on_enter)
        cv.bind("<Leave>", self._on_leave)

        self._draw()
        w.withdraw()

    # ── Public API ────────────────────────────────────────────────────────────

    def show(self):
        if self._win:
            self._win.deiconify()

    def hide(self):
        if self._win:
            self._win.withdraw()

    def update_status(self, text: str):
        self._status = text
        if self._tip_label is not None:
            try:
                self._tip_label.configure(text=text)
            except tk.TclError:
                pass
        if self._settings_panel:
            self._settings_panel.update_status(text)

    def set_state(self, state: str):
        """Voice state from the manager: idle | listening | processing | responding."""
        self._state = state
        if state == "idle" and self._is_recording:
            self._is_recording = False
        if state != "idle" and self._anim_job is None:
            self._animate()
        self._draw()

    # ── Mouse ─────────────────────────────────────────────────────────────────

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
            self._root.after(int(self._dbl_ms) + 40, lambda: self._fire_single(ts))

    def _fire_single(self, ts):
        if self._last_click_ms == ts:
            self._toggle_recording()

    def _on_drag(self, e):
        dx, dy = e.x_root - self._drag_ox, e.y_root - self._drag_oy
        if abs(dx) > 4 or abs(dy) > 4:
            self._is_dragging = True
        if self._is_dragging:
            self._win.geometry(f"+{self._win.winfo_x() + dx}+{self._win.winfo_y() + dy}")
            self._drag_ox, self._drag_oy = e.x_root, e.y_root
            self._hide_tip()

    def _on_enter(self, _e):
        self._is_hovering = True
        self._show_tip()
        self._draw()

    def _on_leave(self, _e):
        self._is_hovering = False
        self._hide_tip()
        self._draw()

    def _on_menu(self, e):
        self._hide_tip()
        m = tk.Menu(self._root, tearoff=0, bg=ink.PAPER, fg=ink.PAPER_EDGE, activebackground=ink.INK,
                    activeforeground="white", bd=0, font=ink.ui_font(10))
        m.add_command(label="Ask about this…  (box a region)", command=self._manager.start_region_ask)
        m.add_command(label="Stop talking" if self._state == "responding" else "Start / stop listening",
                      command=self._menu_toggle)
        m.add_separator()
        m.add_checkbutton(label="Sounds", variable=self._sounds_var,
                          command=lambda: self._manager.set_sounds(self._sounds_var.get()))
        m.add_command(label="Settings…", command=self._open_settings)
        m.add_separator()
        m.add_command(label="Quit Clicky", command=self._manager.quit)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _menu_toggle(self):
        if self._state == "responding" and not self._is_recording:
            self._manager._tts.stop_playback()
            self._manager._pipeline_cancel_event.set()
            self._manager._set_voice_state("idle")
            self._manager._overlay.finish_turn(400)
            self.update_status("Ready")
        else:
            self._toggle_recording()

    # ── Tooltip ───────────────────────────────────────────────────────────────

    def _show_tip(self):
        if self._tip is not None:
            return
        tip = tk.Toplevel(self._root)
        self._tip = tip
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=ink.PAPER_EDGE)
        _exclude_from_capture(tip)
        inner = tk.Frame(tip, bg=ink.PAPER, padx=12, pady=6)
        inner.pack(padx=1, pady=1)
        self._tip_label = tk.Label(inner, text=self._status, bg=ink.PAPER, fg=ink.PAPER_EDGE,
                                   font=ink.hand_font(12), wraplength=260, justify="left")
        self._tip_label.pack()
        tip.update_idletasks()
        tw = tip.winfo_reqwidth()
        tip.geometry(f"+{self._win.winfo_x() + _CW - tw}+{self._win.winfo_y() - tip.winfo_reqheight() - 6}")

    def _hide_tip(self):
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None
            self._tip_label = None

    # ── Recording ─────────────────────────────────────────────────────────────

    def _toggle_recording(self):
        if not self._is_recording:
            self._is_recording = True
            self._state = "listening"
            if self._settings_panel:
                self._settings_panel.update_recording_ui(True)
            self._animate()
            threading.Thread(target=self._do_start, daemon=True).start()
        else:
            self._is_recording = False
            self._state = "processing"
            if self._settings_panel:
                self._settings_panel.update_recording_ui(False)
            threading.Thread(target=self._do_stop, daemon=True).start()
        self._draw()

    def _do_start(self):
        self._manager._on_triple_ctrl_activated()
        self._manager._on_push_to_talk_pressed()

    def _do_stop(self):
        self._manager._on_push_to_talk_released()

    def _open_settings(self):
        _SettingsPanel(self._root, self._manager, self._win, self)

    # ── Drawing ───────────────────────────────────────────────────────────────

    def _animate(self):
        self._draw()
        if self._state == "idle" and not self._is_recording:
            self._anim_job = None
            return
        self._anim_job = self._root.after(40, self._animate)

    def _draw(self):
        cv = self._cv
        if not cv:
            return
        cv.delete("all")
        c = _CW / 2
        now = time.perf_counter()
        state = "listening" if self._is_recording else self._state
        core_r = 21 if self._is_hovering else 19

        if state == "listening":
            breathe = 0.5 + 0.5 * math.sin(now * 4)
            halo = core_r + 4 + breathe * 5
            cv.create_oval(c - halo, c - halo, c + halo, c + halo, outline=ink.INK_SOFT, width=2)
            cv.create_oval(c - core_r, c - core_r, c + core_r, c + core_r, fill=ink.INK, outline=ink.PAPER, width=2)
            self._draw_mic(cv, c, c, ink.PAPER)
            return

        cv.create_oval(c - core_r, c - core_r, c + core_r, c + core_r, fill=_ORB,
                       outline=ink.INK if self._is_hovering else _ORB_EDGE, width=2)

        if state == "processing":
            start = (now * 360) % 360
            r = core_r + 4
            cv.create_arc(c - r, c - r, c + r, c + r, start=-start, extent=110, style=tk.ARC,
                          outline=ink.TEAL, width=3)
            self._draw_pointer(cv, c, c)
        elif state == "responding":
            for i in range(3):
                phase = (now * 1.6 + i / 3) % 1.0
                r = core_r + 2 + phase * 9
                shade = ink.INK if phase < 0.5 else ink.INK_SOFT
                cv.create_arc(c - r, c - r, c + r, c + r, start=-35, extent=70, style=tk.ARC,
                              outline=shade, width=2)
            self._draw_pointer(cv, c, c)
        else:
            self._draw_pointer(cv, c, c)

    def _draw_pointer(self, cv, cx, cy):
        s = 1.25 if self._is_hovering else 1.1
        shape = [(0, 0), (0, 19), (5, 14.5), (9.5, 23), (13, 21.3), (8.6, 13), (15, 12.5)]
        ox, oy = cx - 7.5 * s, cy - 11.5 * s
        cv.create_polygon(*[v for px, py in shape for v in (ox + px * s, oy + py * s)],
                          fill=ink.INK, outline=ink.PAPER, width=1.5, joinstyle="round")

    @staticmethod
    def _draw_mic(cv, cx, cy, color):
        cv.create_oval(cx - 5, cy - 11, cx + 5, cy + 4, fill=color, outline="")
        cv.create_rectangle(cx - 5, cy - 6, cx + 5, cy - 1, fill=color, outline="")
        cv.create_arc(cx - 9, cy - 9, cx + 9, cy + 7, start=200, extent=140, style=tk.ARC,
                      outline=color, width=2)
        cv.create_line(cx, cy + 7, cx, cy + 11, fill=color, width=2)


# ── Settings card ─────────────────────────────────────────────────────────────

class _SettingsPanel:
    W, H = 340, 430
    BG = "#17120F"
    CARD = "#221B16"
    LINE = "#3A302A"

    def __init__(self, root, manager, mic_win, floating_mic):
        self._root = root
        self._manager = manager
        self._mic = floating_mic

        existing = getattr(self._manager, "_settings_win", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return

        sw = tk.Toplevel(root)
        self._win = sw
        self._manager._settings_win = sw
        sw.title("Clicky Settings")
        sw.overrideredirect(True)
        sw.attributes("-topmost", True)
        sw.configure(bg=self.LINE)
        _exclude_from_capture(sw)

        sw.option_add("*TCombobox*Listbox.background", self.CARD)
        sw.option_add("*TCombobox*Listbox.foreground", ink.PAPER)
        sw.option_add("*TCombobox*Listbox.selectBackground", ink.INK)
        sw.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

        px = mic_win.winfo_x() - self.W - 14
        py = mic_win.winfo_y() - self.H + _CW
        py = max(8, min(py, root.winfo_screenheight() - self.H - 48))
        px = max(8, min(px, root.winfo_screenwidth() - self.W - 8))
        sw.geometry(f"{self.W}x{self.H}+{px}+{py}")
        self._build()

    def _section(self, parent, title):
        card = tk.Frame(parent, bg=self.CARD, padx=16, pady=12, highlightbackground=self.LINE,
                        highlightthickness=1)
        card.pack(fill="x", padx=16, pady=(0, 10))
        tk.Label(card, text=title, bg=self.CARD, fg=_MUTED, font=ink.ui_font(8, "bold"),
                 anchor="w").pack(fill="x", pady=(0, 6))
        return card

    def _button(self, parent, text, command, primary=False):
        bg = ink.INK if primary else "#2E2520"
        b = tk.Button(parent, text=text, command=command, bg=bg, fg="white",
                      activebackground="#E04A28" if primary else "#3A302A", activeforeground="white",
                      relief="flat", font=ink.ui_font(10, "bold"), pady=7, cursor="hand2", bd=0)
        b.pack(fill="x", pady=(0, 6))
        return b

    def _build(self):
        main = tk.Frame(self._win, bg=self.BG)
        main.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(main, bg=self.BG, pady=14, padx=16)
        header.pack(fill="x")
        tk.Label(header, text="clicky", bg=self.BG, fg=ink.PAPER, font=ink.hand_font(20)).pack(side="left")
        dot = tk.Canvas(header, width=10, height=10, bg=self.BG, highlightthickness=0)
        dot.pack(side="left", padx=8, pady=(6, 0))
        self._dot_canvas = dot
        self._dot_id = dot.create_oval(1, 1, 9, 9, outline="",
                                       fill=ink.INK if self._mic._is_recording else ink.TEAL)
        close = tk.Label(header, text="×", bg=self.BG, fg=_MUTED, font=ink.ui_font(16, "bold"),
                         cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda _: self._win.destroy())

        model_card = self._section(main, "MODEL")
        model_var = tk.StringVar(value=self._manager._selected_model)
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Ink.TCombobox", fieldbackground=self.CARD, background="#2E2520",
                        foreground=ink.PAPER, arrowcolor=ink.PAPER, bordercolor=self.LINE)
        style.map("Ink.TCombobox", fieldbackground=[("readonly", self.CARD)],
                  foreground=[("readonly", ink.PAPER)])
        menu = ttk.Combobox(model_card, textvariable=model_var, values=AVAILABLE_MODELS, state="readonly",
                            style="Ink.TCombobox")
        menu.pack(fill="x", ipady=4)
        menu.bind("<<ComboboxSelected>>", lambda _: self._manager.set_model(model_var.get()))

        voice = self._section(main, "TALK")
        self._record_button = self._button(
            voice, "■  Stop listening" if self._mic._is_recording else "●  Start listening",
            self._mic._toggle_recording, primary=True)
        self._button(voice, "▢  Ask about a region…", self._region)
        hk = self._manager.hotkey_label() if hasattr(self._manager, "hotkey_label") else ""
        hint = f"shortcut: {hk}   ·   right-click the orb for more" if hk else "right-click the orb for more"
        tk.Label(voice, text=hint, bg=self.CARD, fg=_MUTED, font=ink.ui_font(8)).pack(anchor="w")

        self._status_label = tk.Label(main, text=self._mic._status, bg=self.BG, fg=ink.INK_SOFT,
                                      font=ink.hand_font(12), wraplength=self.W - 36, justify="center")
        self._status_label.pack(fill="x", padx=16, pady=(2, 8))
        self._mic._settings_panel = self
        self._win.bind("<Destroy>", lambda e: self._on_destroy() if e.widget is self._win else None)

        quit_btn = tk.Button(main, text="Quit Clicky", command=self._manager.quit, bg=self.CARD, fg=_MUTED,
                             activebackground=ink.INK, activeforeground="white", relief="flat",
                             font=ink.ui_font(9, "bold"), pady=7, cursor="hand2", bd=0,
                             highlightbackground=self.LINE, highlightthickness=1)
        quit_btn.pack(fill="x", padx=16, pady=(4, 14), side="bottom")
        tk.Label(main, text="v1.2  ·  Windows", bg=self.BG, fg="#5A4D43",
                 font=ink.ui_font(8)).pack(side="bottom", anchor="w", padx=16)

    def _region(self):
        self._win.destroy()
        self._manager.start_region_ask()

    def update_recording_ui(self, is_recording: bool):
        try:
            self._record_button.configure(text="■  Stop listening" if is_recording else "●  Start listening")
            self._dot_canvas.itemconfig(self._dot_id, fill=ink.INK if is_recording else ink.TEAL)
        except tk.TclError:
            pass

    def update_status(self, text: str):
        try:
            if self._status_label.winfo_exists():
                self._status_label.configure(text=text)
        except tk.TclError:
            pass

    def _on_destroy(self):
        self._mic._settings_panel = None
