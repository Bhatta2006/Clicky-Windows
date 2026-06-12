"""
overlay_window.py — Full-screen transparent click-through cursor overlay.

Mirrors OverlayWindow.swift + BlueCursorView:
  - A frameless, always-on-top, transparent tkinter Toplevel covers the screen.
  - WS_EX_LAYERED + WS_EX_TRANSPARENT (via ctypes) makes it click-through.
  - The blue triangle cursor follows the mouse position (polled at ~60 fps).
  - When push-to-talk is active, the triangle switches to a pulsing waveform.
  - When waiting for Claude, it shows a spinning arc.
  - When the AI speaks the response text streams into a speech bubble.
  - When Claude sends a [POINT:x,y] tag, the cursor flies along a bezier arc
    to the target and shows a speech bubble, then returns to the mouse.

Voice states (match CompanionVoiceState in the Mac code):
    "idle"       — triangle follows mouse
    "listening"  — waveform bars pulse (audio power-driven)
    "processing" — spinning arc
    "responding" — triangle + response text bubble
"""

import ctypes
from ctypes import wintypes
import math
import threading
import time
import tkinter as tk

from config import (
    CURSOR_BLUE,
    OVERLAY_BG_COLOR,
    BUBBLE_BG_COLOR,
    TEXT_PRIMARY_COLOR,
)

# Windows GWL constants for SetWindowLong
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020

# Pointer phrases — same list as Mac's navigationPointerPhrases
_POINTER_PHRASES = [
    "right here!",
    "this one!",
    "over here!",
    "found it!",
    "here it is!",
    "click this!",
]


class OverlayWindow:
    """
    Full-screen transparent click-through companion overlay.
    All public methods that touch tkinter must be called from the main thread
    or via root.after().
    """

    def __init__(self, root: tk.Tk):
        self._root = root
        self._voice_state = "idle"
        self._response_text = ""
        self._audio_power_level = 0.0

        # Bezier flight animation state
        self._navigation_mode = "following"  # "following" | "navigating" | "pointing"
        self._cursor_x = 200
        self._cursor_y = 200
        self._navigation_bubble_text = ""
        self._nav_animation_stop_event = threading.Event()
        
        self._DRAW_OFFSET_X = 20
        self._DRAW_OFFSET_Y = 20

        # Spinner animation angle
        self._spinner_angle = 0

        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None

        self._cursor_tracker_timer_id = None
        self._spinner_timer_id = None

        # Phase 3 — persistent drawing state
        # PhotoImage references must be kept alive to prevent garbage collection
        self._graph_photos: list = []
        # Pending bounding-box auto-clear timer id
        self._bbox_clear_timer_id = None

        self._build_window()

    # ──────────────────────────────────────────────────────────────────────────
    # Window construction
    # ──────────────────────────────────────────────────────────────────────────

    def _build_window(self):
        """Create the full-screen transparent overlay window spanning all monitors."""
        self._window = tk.Toplevel(self._root)
        self._window.title("Clicky Overlay")

        SM_XVIRTUALSCREEN = 76
        SM_YVIRTUALSCREEN = 77
        SM_CXVIRTUALSCREEN = 78
        SM_CYVIRTUALSCREEN = 79

        try:
            vx = ctypes.windll.user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            vy = ctypes.windll.user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            vw = ctypes.windll.user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            vh = ctypes.windll.user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        except Exception:
            vw = 0
            vh = 0

        # Fallback to primary screen if virtual screen metrics fail
        if vw == 0 or vh == 0:
            vx = 0
            vy = 0
            vw = self._window.winfo_screenwidth()
            vh = self._window.winfo_screenheight()

        # Remove window chrome and position at screen origin
        self._window.overrideredirect(True)
        self._window.geometry(f"{vw}x{vh}+{vx}+{vy}")

        # Always-on-top (matches NSPanel .screenSaver window level)
        self._window.attributes("-topmost", True)

        # The transparent-colour trick: all pixels of OVERLAY_BG_COLOR become
        # see-through. We draw the blue cursor on top; the rest is transparent.
        self._window.attributes("-transparentcolor", OVERLAY_BG_COLOR)
        self._window.configure(bg=OVERLAY_BG_COLOR)

        # Apply WS_EX_TRANSPARENT so mouse events fall through to windows below
        self._apply_click_through()

        # Canvas fills the entire window; background matches the transparent colour
        self._canvas = tk.Canvas(
            self._window,
            width=vw,
            height=vh,
            bg=OVERLAY_BG_COLOR,
            highlightthickness=0,
        )
        self._canvas.pack()

        # Start hidden — show() makes it visible
        self._window.withdraw()

    def _apply_click_through(self):
        """
        Make the window pass mouse events through to whatever is beneath it.
        Uses the Windows extended window style WS_EX_TRANSPARENT, applied via
        ctypes — equivalent to NSPanel.ignoresMouseEvents = true on macOS.
        """
        try:
            self._window.update_idletasks()
            hwnd = int(self._window.wm_frame(), 16)
            current_style = ctypes.windll.user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
            new_style = current_style | _WS_EX_LAYERED | _WS_EX_TRANSPARENT
            ctypes.windll.user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, new_style)
        except Exception as error:
            print(f"[Overlay] Could not apply click-through style: {error}")

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    def show(self):
        """Make the overlay visible and start the cursor-tracking loop."""
        self._window.deiconify()
        # Ensure click-through is restored immediately and again shortly after the window remaps.
        self._apply_click_through()
        self._root.after(50, self._apply_click_through)
        self._start_cursor_tracking()

    def hide(self):
        """Hide the overlay and stop tracking."""
        self._stop_cursor_tracking()
        if self._window:
            self._window.withdraw()

    def set_voice_state(self, state: str, response_text: str = ""):
        """
        Update the visual voice state.

        Parameters
        ----------
        state:         "idle" | "listening" | "processing" | "responding"
        response_text: Text to display in the response bubble when responding.
        """
        self._voice_state = state
        self._response_text = response_text

        if state == "processing":
            self._start_spinner_animation()
        else:
            self._stop_spinner_animation()

        self._redraw()

    def set_audio_power_level(self, level: float):
        """Update the audio power level for the waveform visualiser (0.0–1.0)."""
        self._audio_power_level = level
        if self._voice_state == "listening":
            self._redraw()

    def animate_point_to(
        self, target_screen_x: int, target_screen_y: int, label: str = ""
    ):
        """
        Fly the cursor along a parabolic bezier arc to target_screen_x/y.
        Mirrors startNavigatingToElement() → animateBezierFlightArc() in OverlayWindow.swift.

        Coordinates are in Windows virtual screen space (pixels, top-left origin).
        The overlay covers only the primary monitor by default, so we convert
        screen coords to canvas-local coords.
        """
        # Convert absolute screen coordinates to canvas-local coordinates.
        canvas_target_x = target_screen_x - self._window.winfo_x()
        canvas_target_y = target_screen_y - self._window.winfo_y()

        # Clamp to overlay bounds with 20 px padding
        canvas_width = self._canvas.winfo_width()
        canvas_height = self._canvas.winfo_height()
        if canvas_width <= 1:
            try:
                canvas_width = ctypes.windll.user32.GetSystemMetrics(78) # SM_CXVIRTUALSCREEN
                canvas_height = ctypes.windll.user32.GetSystemMetrics(79) # SM_CYVIRTUALSCREEN
            except Exception:
                pass
            if canvas_width <= 1:
                canvas_width = self._window.winfo_screenwidth()
                canvas_height = self._window.winfo_screenheight()

        clamped_target_x = max(20, min(canvas_target_x, canvas_width - 20))
        clamped_target_y = max(20, min(canvas_target_y, canvas_height - 20))

        # Stop any in-progress navigation
        self._nav_animation_stop_event.set()
        self._nav_animation_stop_event = threading.Event()

        self._navigation_mode = "navigating"
        self._navigation_bubble_text = ""

        stop_event = self._nav_animation_stop_event

        threading.Thread(
            target=self._run_bezier_flight,
            args=(clamped_target_x, clamped_target_y, label, stop_event),
            daemon=True,
        ).start()

    def clear_navigation(self):
        """Cancel any active navigation and return to cursor-following mode."""
        self._nav_animation_stop_event.set()
        self._nav_animation_stop_event = threading.Event()
        self._navigation_mode = "following"
        self._navigation_bubble_text = ""
        self._redraw()

    # ──────────────────────────────────────────────────────────────────────────
    # Cursor tracking (~60 fps poll)
    # ──────────────────────────────────────────────────────────────────────────

    def _start_cursor_tracking(self):
        self._stop_cursor_tracking()
        self._schedule_cursor_update()

    def _stop_cursor_tracking(self):
        if self._cursor_tracker_timer_id is not None:
            self._root.after_cancel(self._cursor_tracker_timer_id)
            self._cursor_tracker_timer_id = None

    def _schedule_cursor_update(self):
        self._cursor_tracker_timer_id = self._root.after(
            33, self._update_cursor_position  # 30fps is enough for cursor follow
        )

    def _update_cursor_position(self):
        """Poll Windows cursor position and update canvas (~60 fps)."""
        if self._navigation_mode != "following":
            # Let the bezier animation control position during navigation
            self._schedule_cursor_update()
            return

        try:
            point = ctypes.wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
            # Convert screen coords to overlay-local coords
            overlay_x = point.x - self._window.winfo_x()
            overlay_y = point.y - self._window.winfo_y()
            # Store TRUE logical position — no visual offset here
            self._cursor_x = overlay_x
            self._cursor_y = overlay_y
        except Exception:
            pass

        self._redraw()
        self._schedule_cursor_update()

    # ──────────────────────────────────────────────────────────────────────────
    # Bezier arc flight (mirrors animateBezierFlightArc in Swift)
    # ──────────────────────────────────────────────────────────────────────────

    def pause_navigation(self) -> None:
        """
        Stop any bezier flight and freeze the cursor in place.
        Call this before programmatic clicks so pyautogui.moveTo is
        the only thing moving the OS cursor.
        """
        self._nav_animation_stop_event.set()
        self._nav_animation_stop_event = threading.Event()
        self._navigation_mode = "following"
        self._navigation_bubble_text = ""

    def _run_bezier_flight(
        self,
        destination_x: int,
        destination_y: int,
        label: str,
        stop_event: threading.Event,
    ):
        """
        Animate the cursor along a quadratic bezier arc from its current
        position to (destination_x, destination_y), then point and fly back.

        Runs entirely on a daemon thread. Schedules redraws via root.after().
        """
        print(f"[Overlay] Animating cursor flight to ({destination_x}, {destination_y}) for '{label}'")
        start_x = self._cursor_x
        start_y = self._cursor_y

        # Save the original OS cursor position before we move it
        try:
            point = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
            orig_os_x = point.x
            orig_os_y = point.y
        except Exception:
            orig_os_x = start_x + self._window.winfo_x()
            orig_os_y = start_y + self._window.winfo_y()

        distance = math.hypot(destination_x - start_x, destination_y - start_y)

        # Flight duration scales with distance: 0.6 s minimum, 1.4 s maximum
        flight_duration_seconds = min(max(distance / 800.0, 0.6), 1.4)
        frame_interval = 1.0 / 60.0
        total_frames = int(flight_duration_seconds / frame_interval)

        # Control point: midpoint lifted upward by up to 80 px
        mid_x = (start_x + destination_x) / 2.0
        mid_y = (start_y + destination_y) / 2.0
        arc_height = min(distance * 0.2, 80.0)
        control_x = mid_x
        control_y = mid_y - arc_height

        # ── Forward flight ──
        for frame in range(total_frames + 1):
            if stop_event.is_set():
                return

            linear_t = frame / total_frames
            # Smoothstep easing: 3t² − 2t³
            t = linear_t * linear_t * (3.0 - 2.0 * linear_t)

            one_minus_t = 1.0 - t
            bx = (
                one_minus_t**2 * start_x
                + 2 * one_minus_t * t * control_x
                + t**2 * destination_x
            )
            by = (
                one_minus_t**2 * start_y
                + 2 * one_minus_t * t * control_y
                + t**2 * destination_y
            )

            self._cursor_x = int(bx)
            self._cursor_y = int(by)
            
            sx = self._cursor_x + self._window.winfo_x()
            sy = self._cursor_y + self._window.winfo_y()
            # Schedule both SetCursorPos AND redraw on the main thread together
            self._root.after(16, lambda x=sx, y=sy: (
                ctypes.windll.user32.SetCursorPos(x, y),
                self._redraw(),
            ))
            time.sleep(frame_interval)

        if stop_event.is_set():
            return

        # ── Arrived at target: show pointing bubble ──
        self._navigation_mode = "pointing"
        pointer_phrase = label if label else import_random_phrase()
        self._root.after(0, lambda: self._stream_nav_bubble(pointer_phrase, stop_event))

        # Hold pointing pose for 3 seconds
        time.sleep(3.0)

        if stop_event.is_set():
            return

        # ── Return flight back to cursor ──
        self._navigation_mode = "navigating"
        self._root.after(0, lambda: setattr(self, "_navigation_bubble_text", ""))

        # Check if the user moved the mouse during the 3 second hold
        try:
            current_point = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(current_point))
            expected_x = self._cursor_x + self._window.winfo_x()
            expected_y = self._cursor_y + self._window.winfo_y()
            
            # If they moved it more than 10 pixels, abort return flight
            if math.hypot(current_point.x - expected_x, current_point.y - expected_y) > 10:
                self._navigation_mode = "following"
                self._navigation_bubble_text = ""
                return
        except Exception:
            pass

        # We want to return the mouse to where it was originally
        return_x = orig_os_x - self._window.winfo_x() + 20
        return_y = orig_os_y - self._window.winfo_y() + 20

        return_start_x = self._cursor_x
        return_start_y = self._cursor_y
        ret_distance = math.hypot(return_x - return_start_x, return_y - return_start_y)
        ret_duration = min(max(ret_distance / 800.0, 0.4), 1.0)
        ret_frames = int(ret_duration / frame_interval)
        ret_mid_x = (return_start_x + return_x) / 2.0
        ret_mid_y = (return_start_y + return_y) / 2.0
        ret_arc_height = min(ret_distance * 0.2, 60.0)
        ret_control_x = ret_mid_x
        ret_control_y = ret_mid_y - ret_arc_height

        for frame in range(ret_frames + 1):
            if stop_event.is_set():
                break

            linear_t = frame / max(ret_frames, 1)
            t = linear_t * linear_t * (3.0 - 2.0 * linear_t)
            one_minus_t = 1.0 - t

            bx = (
                one_minus_t**2 * return_start_x
                + 2 * one_minus_t * t * ret_control_x
                + t**2 * return_x
            )
            by = (
                one_minus_t**2 * return_start_y
                + 2 * one_minus_t * t * ret_control_y
                + t**2 * return_y
            )

            self._cursor_x = int(bx)
            self._cursor_y = int(by)
            
            sx = self._cursor_x + self._window.winfo_x()
            sy = self._cursor_y + self._window.winfo_y()
            # Schedule both SetCursorPos AND redraw on the main thread together
            self._root.after(16, lambda x=sx, y=sy: (
                ctypes.windll.user32.SetCursorPos(x, y),
                self._redraw(),
            ))
            time.sleep(frame_interval)

        # Return to normal following mode
        self._navigation_mode = "following"
        self._navigation_bubble_text = ""

    def _stream_nav_bubble(self, phrase: str, stop_event: threading.Event):
        """Stream navigation bubble text character-by-character (30–60 ms delay)."""
        self._navigation_bubble_text = ""
        self._redraw()

        def stream_char(index: int):
            if stop_event.is_set() or index >= len(phrase):
                return
            self._navigation_bubble_text += phrase[index]
            self._redraw()
            delay_ms = 40
            self._root.after(delay_ms, lambda: stream_char(index + 1))

        stream_char(0)

    # ──────────────────────────────────────────────────────────────────────────
    # Spinner animation
    # ──────────────────────────────────────────────────────────────────────────

    def _start_spinner_animation(self):
        self._stop_spinner_animation()
        self._animate_spinner()

    def _stop_spinner_animation(self):
        if self._spinner_timer_id is not None:
            self._root.after_cancel(self._spinner_timer_id)
            self._spinner_timer_id = None

    def _animate_spinner(self):
        self._spinner_angle = (self._spinner_angle + 12) % 360
        self._redraw()
        self._spinner_timer_id = self._root.after(22, self._animate_spinner)

    # ──────────────────────────────────────────────────────────────────────────
    # Canvas drawing
    # ──────────────────────────────────────────────────────────────────────────

    # Tags used exclusively by the cursor/bubble drawing layer (cleared every frame)
    _CURSOR_TAGS = ("cursor_layer",)

    def _redraw(self):
        """Redraw the cursor / bubble layer without touching persistent Phase 3 drawings.

        The cursor layer uses the tag ``cursor_layer`` so we can clear just those
        items each frame.  Persistent drawings (bbox, graph_overlay, map_route,
        annotation) keep their own tags and survive across redraws.
        """
        if self._canvas is None:
            return
            
        # Don't redraw if the overlay window is not visible — saves tkinter event loop capacity
        try:
            if not self._window or not self._window.winfo_viewable():
                return
        except Exception:
            return

        canvas = self._canvas
        canvas.delete("cursor_layer")

        cx, cy = self._cursor_x, self._cursor_y
        voice_state = self._voice_state

        if voice_state == "listening":
            self._draw_waveform(canvas, cx, cy)
        elif voice_state == "processing":
            self._draw_spinner(canvas, cx, cy)
        else:
            # idle or responding — draw the blue triangle
            self._draw_triangle(canvas, cx, cy)

        # Response text bubble (shown during "responding" state)
        if voice_state == "responding" and self._response_text:
            self._draw_speech_bubble(
                canvas,
                cx,
                cy,
                # Show last 120 characters to avoid overflow
                self._response_text[-120:],
            )

        # Navigation bubble (shown when pointing at an element)
        if self._navigation_bubble_text:
            self._draw_speech_bubble(canvas, cx, cy, self._navigation_bubble_text)

    def _draw_triangle(self, canvas: tk.Canvas, cx: int, cy: int):
        """
        Draw the equilateral triangle cursor at (cx, cy).
        Matches the Triangle shape in OverlayWindow.swift.
        """
        # Apply visual offset so the triangle TIP sits on the logical cursor position
        cx = cx + self._DRAW_OFFSET_X
        cy = cy + self._DRAW_OFFSET_Y

        size = 16
        height = size * math.sqrt(3.0) / 2.0

        # Rotated -35° like the default Mac cursor angle
        angle_rad = math.radians(-35)

        def rotate(px, py):
            rx = px * math.cos(angle_rad) - py * math.sin(angle_rad)
            ry = px * math.sin(angle_rad) + py * math.cos(angle_rad)
            return cx + rx, cy + ry

        top_x, top_y = rotate(0, -height / 1.5)
        left_x, left_y = rotate(-size / 2, height / 3)
        right_x, right_y = rotate(size / 2, height / 3)

        # Blue fill with a glow shadow (approximate with larger oval)
        glow_radius = 10
        canvas.create_oval(
            cx - glow_radius,
            cy - glow_radius,
            cx + glow_radius,
            cy + glow_radius,
            fill="",
            outline=CURSOR_BLUE,
            width=6,
            tags="cursor_layer",
        )

        canvas.create_polygon(
            top_x,
            top_y,
            left_x,
            left_y,
            right_x,
            right_y,
            fill=CURSOR_BLUE,
            outline="",
            smooth=False,
            tags="cursor_layer",
        )

    def _draw_waveform(self, canvas: tk.Canvas, cx: int, cy: int):
        """
        Draw a 5-bar audio waveform centred at (cx, cy).
        Bar heights react to self._audio_power_level, matching BlueCursorWaveformView.
        """
        bar_count = 5
        bar_width = 2
        bar_spacing = 4
        profile = [0.4, 0.7, 1.0, 0.7, 0.4]

        power = max(self._audio_power_level * 2.85, 0.0)
        power = min(power, 1.0) ** 0.76

        total_width = bar_count * bar_width + (bar_count - 1) * bar_spacing
        start_x = cx - total_width // 2

        for i in range(bar_count):
            bar_height = 3 + power * 10 * profile[i]
            bar_left = start_x + i * (bar_width + bar_spacing)
            bar_top = cy - bar_height / 2
            bar_bottom = cy + bar_height / 2

            canvas.create_rectangle(
                bar_left,
                bar_top,
                bar_left + bar_width,
                bar_bottom,
                fill=CURSOR_BLUE,
                outline="",
                tags="cursor_layer",
            )

    def _draw_spinner(self, canvas: tk.Canvas, cx: int, cy: int):
        """
        Draw a spinning arc at (cx, cy) — mirrors BlueCursorSpinnerView.
        """
        radius = 7
        start = self._spinner_angle
        extent = 252  # 70% of a full circle (0.7 * 360)

        canvas.create_arc(
            cx - radius,
            cy - radius,
            cx + radius,
            cy + radius,
            start=start,
            extent=extent,
            style=tk.ARC,
            outline=CURSOR_BLUE,
            width=2,
            tags="cursor_layer",
        )

    def _draw_speech_bubble(
        self,
        canvas: tk.Canvas,
        cx: int,
        cy: int,
        text: str,
    ):
        """
        Draw a dark speech bubble with the given text, positioned to the
        right and above (cx, cy) — mirrors the Mac speech bubble layout.
        """
        if not text:
            return

        font = ("Segoe UI", 10)
        padding_x = 8
        padding_y = 4
        bubble_offset_x = 10
        bubble_offset_y = -40

        # Measure text (approximate: 6.5 px per char, 14 px height for Segoe 10)
        char_width_estimate = 6.5
        text_width = int(len(text) * char_width_estimate)
        text_height = 14

        bubble_x = cx + bubble_offset_x
        bubble_y = cy + bubble_offset_y

        rect_left = bubble_x - padding_x
        rect_top = bubble_y - padding_y
        rect_right = bubble_x + text_width + padding_x
        rect_bottom = bubble_y + text_height + padding_y

        # Clamp to screen
        screen_width = canvas.winfo_width() or 1920
        if rect_right > screen_width - 10:
            shift = rect_right - (screen_width - 10)
            rect_left -= shift
            rect_right -= shift
            bubble_x -= shift

        canvas.create_rectangle(
            rect_left,
            rect_top,
            rect_right,
            rect_bottom,
            fill=BUBBLE_BG_COLOR,
            outline=CURSOR_BLUE,
            width=1,
            tags="cursor_layer",
        )
        canvas.create_text(
            bubble_x,
            bubble_y + text_height // 2,
            text=text,
            fill=TEXT_PRIMARY_COLOR,
            anchor="w",
            font=font,
            tags="cursor_layer",
        )


    # ──────────────────────────────────────────────────────────────────────────
    # Phase 3 — Bounding boxes
    # ──────────────────────────────────────────────────────────────────────────

    def _cancel_bbox_clear(self):
        """Helper to cancel any pending auto-clears."""
        if self._bbox_clear_timer_id is not None:
            self._root.after_cancel(self._bbox_clear_timer_id)
            self._bbox_clear_timer_id = None

    def draw_bounding_box(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        label: str = "",
        color: str = "#3b82f6",
        auto_clear_ms: int = 5000,
    ) -> None:
        """
        Draw a glowing labelled bounding box on the overlay.

        Uses stipple for the fill since tkinter Canvas does not support true
        RGBA transparency.  Auto-clears after *auto_clear_ms* milliseconds.
        """
        print(f"[Overlay] Drawing bounding box at ({x1}, {y1})-({x2}, {y2}) label='{label}'")
        if self._canvas is None:
            return

        canvas = self._canvas

        # Outer glow — large stipple rectangle gives a soft halo effect
        canvas.create_rectangle(
            x1 - 2, y1 - 2, x2 + 2, y2 + 2,
            outline=color,
            width=1,
            stipple="gray25",
            fill=color,
            tags="bbox",
        )
        # Sharp inner border with hollow fill so content stays visible
        canvas.create_rectangle(
            x1, y1, x2, y2,
            outline=color,
            width=2,
            fill="",
            tags="bbox",
        )

        # Label chip above the box
        if label:
            chip_w = len(label) * 8 + 12
            chip_h = 20
            canvas.create_rectangle(
                x1, y1 - chip_h, x1 + chip_w, y1,
                fill=color,
                outline="",
                tags="bbox",
            )
            canvas.create_text(
                x1 + 6, y1 - chip_h // 2,
                text=label,
                fill="white",
                font=("Segoe UI", 9, "bold"),
                anchor="w",
                tags="bbox",
            )

        # Schedule auto-clear
        self._cancel_bbox_clear()
        self._bbox_clear_timer_id = self._root.after(
            auto_clear_ms, self.clear_bounding_boxes
        )

    def clear_bounding_boxes(self) -> None:
        """Remove all bounding box drawings from the overlay."""
        if self._canvas is not None:
            self._canvas.delete("bbox")
        self._bbox_clear_timer_id = None

    # ──────────────────────────────────────────────────────────────────────────
    # Phase 3 — Graph / image overlay
    # ──────────────────────────────────────────────────────────────────────────

    def display_image_on_overlay(
        self,
        image_path: str,
        x: int | None = None,
        y: int | None = None,
    ) -> None:
        """
        Load a PNG from *image_path* and pin it on the overlay canvas.

        A dismiss (✕) button is drawn in the top-right corner of the image.
        Clicking anywhere on the image or the button clears all graph overlays.
        """
        if self._canvas is None:
            return

        try:
            from PIL import Image, ImageTk
            import os

            img = Image.open(image_path)
            photo = ImageTk.PhotoImage(img)

            screen_w = self._window.winfo_screenwidth()
            screen_h = self._window.winfo_screenheight()
            px = x if x is not None else (screen_w - img.width) // 2
            py = y if y is not None else (screen_h - img.height) // 2

            # Keep reference alive so GC doesn't collect the image
            self._graph_photos.append(photo)

            canvas = self._canvas
            canvas.create_image(
                px, py, image=photo, anchor="nw", tags="graph_overlay"
            )

            # Dismiss button
            btn_x = px + img.width - 30
            btn_y = py
            canvas.create_rectangle(
                btn_x, btn_y, btn_x + 30, btn_y + 24,
                fill="#ef4444",
                outline="",
                tags="graph_overlay",
            )
            canvas.create_text(
                btn_x + 15, btn_y + 12,
                text="✕",
                fill="white",
                font=("Segoe UI", 10, "bold"),
                tags="graph_overlay",
            )
            canvas.tag_bind(
                "graph_overlay", "<Button-1>", lambda _e: self.clear_graphs()
            )

            # Clean up the temp file after loading
            try:
                os.unlink(image_path)
            except OSError:
                pass

        except Exception as err:
            print(f"[Overlay] display_image_on_overlay failed: {err}")

    def clear_graphs(self) -> None:
        """Remove all graph/image overlays from the canvas."""
        if self._canvas is not None:
            self._canvas.delete("graph_overlay")
        self._graph_photos.clear()

    # ──────────────────────────────────────────────────────────────────────────
    # Phase 3 — Map route drawing
    # ──────────────────────────────────────────────────────────────────────────

    def draw_route(
        self,
        waypoints: list[tuple[int, int]],
        color: str = "#3b82f6",
    ) -> None:
        """
        Draw a route polyline on the overlay.

        Parameters
        ----------
        waypoints: List of (px, py) screen pixel coordinates.
        color:     Hex colour for the route line.
        """
        if self._canvas is None or len(waypoints) < 2:
            return

        canvas = self._canvas

        # Outer glow — wider stippled line
        for i in range(len(waypoints) - 1):
            ax, ay = waypoints[i]
            bx, by = waypoints[i + 1]
            canvas.create_line(
                ax, ay, bx, by,
                fill=color,
                width=6,
                smooth=True,
                stipple="gray50",
                tags="map_route",
            )

        # Core white line on top
        flat_coords = [coord for point in waypoints for coord in point]
        canvas.create_line(
            *flat_coords,
            fill="white",
            width=2,
            smooth=True,
            tags="map_route",
        )

        # Origin dot (green)
        ox, oy = waypoints[0]
        canvas.create_oval(
            ox - 7, oy - 7, ox + 7, oy + 7,
            fill="#22c55e",
            outline="white",
            width=2,
            tags="map_route",
        )

        # Destination dot (red)
        dx, dy = waypoints[-1]
        canvas.create_oval(
            dx - 7, dy - 7, dx + 7, dy + 7,
            fill="#ef4444",
            outline="white",
            width=2,
            tags="map_route",
        )

    def clear_route(self) -> None:
        """Remove the route polyline from the canvas."""
        if self._canvas is not None:
            self._canvas.delete("map_route")

    # ──────────────────────────────────────────────────────────────────────────
    # Phase 3 — Freehand annotations
    # ──────────────────────────────────────────────────────────────────────────

    def draw_circle(
        self,
        cx: int,
        cy: int,
        radius: int,
        color: str = "#FF3366",
        label: str = "",
    ) -> None:
        """Draw a circle annotation on the overlay."""
        print(f"[Overlay] Drawing circle at ({cx}, {cy}) radius={radius} label='{label}'")
        self._cancel_bbox_clear()
        if self._canvas is None:
            return
        canvas = self._canvas
        canvas.create_oval(
            cx - radius, cy - radius, cx + radius, cy + radius,
            outline=color,
            width=3,
            tags="annotation",
        )
        if label:
            canvas.create_text(
                cx, cy - radius - 14,
                text=label,
                fill=color,
                font=("Segoe UI", 10, "bold"),
                tags="annotation",
            )

    def draw_arrow(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        color: str = "#FF3366",
        label: str = "",
    ) -> None:
        """Draw an arrow annotation on the overlay."""
        print(f"[Overlay] Drawing arrow from ({x1}, {y1}) to ({x2}, {y2}) label='{label}'")
        self._cancel_bbox_clear()
        if self._canvas is None:
            return
        canvas = self._canvas
        canvas.create_line(
            x1, y1, x2, y2,
            fill=color,
            width=3,
            arrow=tk.LAST,
            arrowshape=(12, 14, 5),
            tags="annotation",
        )
        if label:
            canvas.create_text(
                (x1 + x2) // 2 + 5, (y1 + y2) // 2 - 12,
                text=label,
                fill=color,
                font=("Segoe UI", 9, "bold"),
                tags="annotation",
            )

    def draw_highlight(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        color: str = "#FFCC00",
    ) -> None:
        """Draw a semi-transparent highlight bar using stipple pattern."""
        print(f"[Overlay] Drawing highlight at ({x1}, {y1})-({x2}, {y2})")
        self._cancel_bbox_clear()
        if self._canvas is None:
            return
        self._canvas.create_rectangle(
            x1, y1, x2, y2,
            fill=color,
            outline="",
            stipple="gray50",
            tags="annotation",
        )

    def draw_line(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        color: str = "#00FFFF",
        label: str = "",
    ) -> None:
        """Draw a straight line annotation on the overlay."""
        print(f"[Overlay] Drawing line from ({x1}, {y1}) to ({x2}, {y2}) label='{label}'")
        self._cancel_bbox_clear()
        if self._canvas is None:
            return
        canvas = self._canvas
        canvas.create_line(
            x1, y1, x2, y2,
            fill=color,
            width=2,
            tags="annotation",
        )
        if label:
            canvas.create_text(
                (x1 + x2) // 2 + 5, (y1 + y2) // 2 - 10,
                text=label,
                fill=color,
                font=("Segoe UI", 9, "bold"),
                tags="annotation",
            )

    def clear_annotations(self) -> None:
        """Remove all freehand annotation drawings from the overlay."""
        if self._canvas is not None:
            self._canvas.delete("annotation")


def import_random_phrase() -> str:
    """Return a random pointer phrase (imported lazily to avoid circular deps)."""
    import random

    return random.choice(_POINTER_PHRASES)
