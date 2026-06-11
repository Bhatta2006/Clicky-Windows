"""
hotkey_monitor.py — Triple-Ctrl push-to-talk hotkey monitor for Windows.

New activation mechanic (replaces the old Ctrl+Alt hold):

  STEP 1 — ACTIVATE:
    Press Ctrl 3 times within TRIPLE_CLICK_WINDOW_MS milliseconds.
    A short beep/flash will confirm activation (handled by the overlay).

  STEP 2 — RECORD:
    While Ctrl is still held (or re-held within a grace period) after the
    third press, recording is active.
    → on_press() fires once when recording begins.

  STEP 3 — STOP:
    Release Ctrl → on_release() fires → pipeline processes the transcript.

State machine:
  IDLE         — waiting for first Ctrl press
  COUNTING     — 1 or 2 Ctrl presses registered, timer running
  ACTIVE       — triple-press confirmed, now monitoring hold
  RECORDING    — Ctrl held after activation → recording in progress

The `keyboard` library is used for global hooks (same as before).
Requires Administrator privileges on Windows.
"""

import queue
import threading
import time

import keyboard

from config import PTT_KEY, TRIPLE_CLICK_COUNT, TRIPLE_CLICK_WINDOW_MS


class GlobalPushToTalkMonitor:
    """
    Detects a triple-Ctrl press to activate, then uses Ctrl hold/release
    to control recording.

    The keyboard hooks just push events to a queue, and a dedicated worker
    thread processes them. This ensures the Windows WH_KEYBOARD_LL hook
    returns instantly, completely eliminating any risk of OS freezing.
    """

    def __init__(self, on_press, on_release, on_activation=None):
        self._on_press_callback = on_press
        self._on_release_callback = on_release
        self._on_activation_callback = on_activation

        self._state = "idle"
        self._press_times = []
        self._state_lock = threading.Lock()

        # Event queue to offload hook callbacks
        self._event_queue = queue.Queue()
        self._running = False
        self._worker_thread = None

        self._reset_timer = None
        self._deactivation_timer = None
        self._hold_check_timer = None

    def start(self):
        self._running = True
        self._worker_thread = threading.Thread(target=self._event_loop, daemon=True)
        self._worker_thread.start()

        keyboard.on_press(self._handle_key_press)
        keyboard.on_release(self._handle_key_release)
        print(
            f"[Hotkey] Listening — press Ctrl × {TRIPLE_CLICK_COUNT} "
            f"within {TRIPLE_CLICK_WINDOW_MS} ms to activate, then hold Ctrl to talk."
        )

    def stop(self):
        self._running = False
        if self._worker_thread:
            self._event_queue.put(("quit", 0))
            self._worker_thread.join(timeout=1.0)

        keyboard.unhook_all()
        self._cancel_all_timers()
        with self._state_lock:
            self._state = "idle"
            self._press_times = []

    def _handle_key_press(self, event):
        """Ultra-fast hook callback: push to queue and return instantly."""
        if event.name in ("ctrl", "left ctrl", "right ctrl"):
            self._event_queue.put_nowait(("press", time.monotonic()))

    def _handle_key_release(self, event):
        """Ultra-fast hook callback: push to queue and return instantly."""
        if event.name in ("ctrl", "left ctrl", "right ctrl"):
            self._event_queue.put_nowait(("release", time.monotonic()))

    def _event_loop(self):
        """Background thread that safely processes keyboard events."""
        while self._running:
            try:
                event_type, timestamp = self._event_queue.get(timeout=0.1)
                if event_type == "quit":
                    break
                elif event_type == "press":
                    self._process_press(timestamp)
                elif event_type == "release":
                    self._process_release(timestamp)
            except queue.Empty:
                pass

    def _process_press(self, now):
        with self._state_lock:
            state = self._state

        if state == "recording":
            return

        if state == "active":
            self._cancel_deactivation_timer()
            with self._state_lock:
                self._state = "recording"
            print("[Hotkey] Ctrl pressed while active — recording started")
            self._on_press_callback()
            return

        with self._state_lock:
            self._press_times.append(now)
            cutoff = now - (TRIPLE_CLICK_WINDOW_MS / 1000.0)
            self._press_times = [t for t in self._press_times if t >= cutoff]
            count = len(self._press_times)
            self._state = "counting"

        self._cancel_reset_timer()
        self._reset_timer = threading.Timer(
            TRIPLE_CLICK_WINDOW_MS / 1000.0,
            self._reset_to_idle,
        )
        self._reset_timer.daemon = True
        self._reset_timer.start()

        if count >= TRIPLE_CLICK_COUNT:
            self._cancel_reset_timer()
            with self._state_lock:
                self._state = "active"
                self._press_times = []

            print("[Hotkey] ✓ Triple-Ctrl detected — Clicky activated!")

            if self._on_activation_callback:
                self._on_activation_callback()

            self._cancel_hold_check_timer()
            self._hold_check_timer = threading.Timer(
                0.2, self._check_if_held_on_activation
            )
            self._hold_check_timer.daemon = True
            self._hold_check_timer.start()

            self._start_deactivation_timer()

    def _process_release(self, now):
        with self._state_lock:
            state = self._state

        if state == "recording":
            with self._state_lock:
                self._state = "idle"
                self._press_times = []
            self._on_release_callback()
            print("[Hotkey] Ctrl released — processing")

    def _check_if_held_on_activation(self):
        with self._state_lock:
            state = self._state

        if state == "active" and keyboard.is_pressed(PTT_KEY):
            self._cancel_deactivation_timer()
            with self._state_lock:
                self._state = "recording"
            print("[Hotkey] Ctrl held on activation — recording started")
            self._on_press_callback()

    def _reset_to_idle(self):
        with self._state_lock:
            if self._state == "counting":
                self._state = "idle"
                self._press_times = []

    def _deactivate_due_to_inactivity(self):
        with self._state_lock:
            if self._state == "active":
                self._state = "idle"
                self._press_times = []
                print("[Hotkey] Clicky deactivated due to inactivity")
                self._on_release_callback()

    def _start_deactivation_timer(self):
        self._cancel_deactivation_timer()
        self._deactivation_timer = threading.Timer(
            3.0, self._deactivate_due_to_inactivity
        )
        self._deactivation_timer.daemon = True
        self._deactivation_timer.start()

    def _cancel_reset_timer(self):
        if self._reset_timer is not None:
            self._reset_timer.cancel()
            self._reset_timer = None

    def _cancel_deactivation_timer(self):
        if self._deactivation_timer is not None:
            self._deactivation_timer.cancel()
            self._deactivation_timer = None

    def _cancel_hold_check_timer(self):
        if self._hold_check_timer is not None:
            self._hold_check_timer.cancel()
            self._hold_check_timer = None

    def _cancel_all_timers(self):
        self._cancel_reset_timer()
        self._cancel_deactivation_timer()
        self._cancel_hold_check_timer()
