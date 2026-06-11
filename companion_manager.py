"""
companion_manager.py — Central state machine for Clicky Windows.

API stack (updated):
  Vision AI : Google Gemini Flash 2.0  (via Cloudflare Worker → gemini_api.py)
  TTS       : edge-tts                 (local, free  → tts_client.py)
  STT       : faster-whisper           (local, free  → whisper_provider.py)

Hotkey: triple-press Ctrl to activate, hold Ctrl to talk, release to process.

Pipeline:
  Triple-Ctrl detected → overlay flash (activation)
  Ctrl held            → show overlay, start mic, buffer audio to Whisper
  Ctrl released        → stop mic, transcribe with Whisper (local)
                       → capture all screens
                       → stream to Gemini (processing state)
                       → parse [POINT:x,y:label:screenN]
                       → play TTS via edge-tts (responding state)
                       → animate cursor flight to target if coordinate present
                       → return to idle state

Voice states:
    "idle"       — cursor follows mouse
    "listening"  — waveform bars pulsing
    "processing" — spinner (waiting for Gemini / TTS)
    "responding" — response text bubble + TTS playing
"""

import threading

from config import (
    GEMINI_MODEL,
    MAX_HISTORY_EXCHANGES,
    COMPANION_SYSTEM_PROMPT,
)
from hotkey_monitor import GlobalPushToTalkMonitor
from dictation_manager import DictationManager
from whisper_provider import WhisperProvider
from screen_capture import capture_all_monitors
from gemini_api import GeminiAPI
from tts_client import EdgeTTSClient
from overlay_window import OverlayWindow
from panel_window import PanelWindow


class CompanionManager:
    """
    Orchestrates all companion subsystems and drives voice state transitions.
    All methods that update the UI schedule their tkinter calls via root.after()
    so the event loop is never touched from a background thread.
    """

    def __init__(self, root):
        """
        Parameters
        ----------
        root: tkinter.Tk — the hidden root window used as the tkinter anchor.
        """
        self._root = root

        # ── Model preference ─────────────────────────────────────────────────
        self._selected_model = GEMINI_MODEL

        # ── Conversation history ─────────────────────────────────────────────
        # List of {"role": "user"|"assistant", "content": str} dicts.
        # Capped at MAX_HISTORY_EXCHANGES exchanges (20 messages).
        self._conversation_history = []

        # ── Current voice state ──────────────────────────────────────────────
        self._voice_state = "idle"

        # ── Pipeline task cancellation ───────────────────────────────────────
        self._pipeline_cancel_event = threading.Event()

        # ── UI components ────────────────────────────────────────────────────
        self._overlay = OverlayWindow(root)
        self._panel = PanelWindow(root, self)

        # ── API clients ──────────────────────────────────────────────────────
        self._gemini = GeminiAPI(model=self._selected_model)
        self._tts = EdgeTTSClient()

        # ── Audio pipeline ───────────────────────────────────────────────────
        self._whisper = WhisperProvider()
        self._dictation = DictationManager(
            on_audio_chunk=self._on_microphone_audio_chunk,
        )

        # ── Global push-to-talk hotkey (triple-Ctrl) ─────────────────────────
        # DISABLED FOR NOW: Using UI button on PanelWindow instead to prevent OS freezing.
        # self._hotkey_monitor = GlobalPushToTalkMonitor(
        #     on_press=self._on_push_to_talk_pressed,
        #     on_release=self._on_push_to_talk_released,
        #     on_activation=self._on_triple_ctrl_activated,
        # )
        # self._hotkey_monitor.start()

        # Power level polling for the waveform
        self._start_power_level_polling()

        print("[Companion] Clicky is running (UI Mode).")
        print(
            "[Companion] Open the system tray panel and click 'Start Recording' to talk."
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Public API (called from UI / tray)
    # ──────────────────────────────────────────────────────────────────────────

    def set_model(self, model_name: str):
        """Switch Gemini model from the panel picker."""
        self._selected_model = model_name
        self._gemini.model = model_name
        print(f"[Companion] Model switched to {model_name}")

    def show_panel(self):
        """Open the floating control panel (triggered from tray icon)."""
        self._root.after(0, self._panel.show)

    def quit(self):
        """Clean shutdown of all subsystems."""
        print("[Companion] Shutting down…")
        # self._hotkey_monitor.stop()
        self._dictation.stop_recording()
        self._tts.stop_playback()
        self._pipeline_cancel_event.set()
        self._root.after(0, self._root.quit)

    # ──────────────────────────────────────────────────────────────────────────
    # Hotkey callbacks (fired from keyboard library thread)
    # ──────────────────────────────────────────────────────────────────────────

    def _on_triple_ctrl_activated(self):
        """
        Triple-Ctrl confirmed — update panel status.
        Overlay is NOT shown to avoid 60fps redraw loop freezing the app.
        """
        self._root.after(
            0, lambda: self._panel.update_status("Activated — ready to record")
        )
        print("[Companion] Activated — hold Ctrl to talk")

    def _on_push_to_talk_pressed(self):
        """
        Start recording. Runs audio init on a background thread.
        """
        # Cancel any in-progress response pipeline
        self._pipeline_cancel_event.set()
        self._pipeline_cancel_event = threading.Event()

        self._tts.stop_playback()

        self._root.after(0, lambda: self._panel.update_status("🎤 Recording…"))

        # Start audio capture + audio buffer
        self._whisper.start()

        def _do_start():
            self._dictation.start_recording()
            print("[Companion] Recording started")

        threading.Thread(target=_do_start, daemon=True).start()

    def _on_push_to_talk_released(self):
        """
        Stop recording and run the AI pipeline.
        """
        self._dictation.stop_recording()

        self._root.after(0, lambda: self._panel.update_status("Processing Audio…"))

        cancel_event = self._pipeline_cancel_event

        # Run the full Gemini → TTS pipeline on a background thread
        threading.Thread(
            target=self._run_ai_pipeline,
            args=(cancel_event,),
            daemon=True,
        ).start()

    # ──────────────────────────────────────────────────────────────────────────
    # AI pipeline (background thread)
    # ──────────────────────────────────────────────────────────────────────────

    def _run_ai_pipeline(self, cancel_event: threading.Event):
        """
        Full pipeline: screenshot → Gemini → parse POINT → TTS → animate.
        """
        try:
            if cancel_event.is_set():
                return

            # ── 0. Get audio bytes ───────────────────────────────────────────
            wav_bytes = self._whisper.stop_and_get_wav_bytes()

            if not wav_bytes:
                # Nothing was recorded — return to idle
                self._root.after(0, lambda: self._set_voice_state("idle"))
                self._root.after(1500, self._overlay.hide)
                return

            self._root.after(0, lambda: self._panel.update_status("Thinking…"))

            if cancel_event.is_set():
                return

            # ── 1. Capture all monitors ──────────────────────────────────────
            screenshots = capture_all_monitors()
            print(f"[Companion] Captured {len(screenshots)} screen(s)")

            if cancel_event.is_set():
                return

            # ── 2. Stream Gemini response ────────────────────────────────────
            full_response_text, pointing_result = self._gemini.stream_chat(
                audio_wav_bytes=wav_bytes,
                screenshots=screenshots,
                conversation_history=self._conversation_history,
                system_prompt=COMPANION_SYSTEM_PROMPT,
                on_text_chunk=lambda _: None,
            )

            if cancel_event.is_set():
                return

            print(f"[Companion] Gemini response: {full_response_text[:80]}…")

            # ── 3. Show overlay and handle [POINT:x,y:label:screenN] ─────────
            # Overlay is safe to show NOW because recording has stopped
            # (no audio callbacks competing for the GIL)
            self._root.after(0, self._overlay.show)

            if pointing_result.coordinate is not None:
                self._handle_element_pointing(pointing_result, screenshots)

            # ── 4. Update conversation history ───────────────────────────────
            spoken_text = pointing_result.spoken_text
            self._conversation_history.append(
                {"role": "user", "content": "[Audio Command]"}
            )
            self._conversation_history.append(
                {"role": "assistant", "content": spoken_text}
            )

            # Cap history
            max_messages = MAX_HISTORY_EXCHANGES * 2
            if len(self._conversation_history) > max_messages:
                self._conversation_history = self._conversation_history[-max_messages:]

            if cancel_event.is_set():
                return

            # ── 5. Speak via edge-tts ────────────────────────────────────────
            if spoken_text.strip():
                self._root.after(
                    0, lambda: self._set_voice_state("responding", spoken_text)
                )
                self._root.after(0, lambda: self._panel.update_status("Speaking…"))

                def after_tts_completes():
                    if not cancel_event.is_set():
                        self._root.after(0, lambda: self._set_voice_state("idle"))
                        self._root.after(0, lambda: self._panel.update_status("Ready"))
                        self._root.after(1500, self._overlay.hide)

                self._tts.speak(spoken_text, on_done=after_tts_completes)
            else:
                self._root.after(0, lambda: self._set_voice_state("idle"))
                self._root.after(0, lambda: self._panel.update_status("Ready"))
                self._root.after(1500, self._overlay.hide)

        except Exception as pipeline_error:
            print(f"[Companion] Pipeline error: {pipeline_error}")
            self._root.after(0, lambda: self._set_voice_state("idle"))
            self._root.after(0, lambda: self._panel.update_status("Error — try again"))
            self._root.after(0, self._overlay.hide)

    # ──────────────────────────────────────────────────────────────────────────
    # Element pointing coordinate translation (unchanged)
    # ──────────────────────────────────────────────────────────────────────────

    def _handle_element_pointing(self, pointing_result, screenshots):
        """
        Map Gemini's screenshot pixel coordinates to Windows screen coordinates
        and trigger the bezier flight animation.
        """
        coordinate = pointing_result.coordinate
        screen_number = pointing_result.screen_number
        element_label = pointing_result.element_label or "element"

        if not screenshots:
            return

        if screen_number is not None and 1 <= screen_number <= len(screenshots):
            target_capture = screenshots[screen_number - 1]
        else:
            cursor_screens = [s for s in screenshots if s.is_cursor_screen]
            target_capture = cursor_screens[0] if cursor_screens else screenshots[0]

        screenshot_px_x, screenshot_px_y = coordinate

        clamped_px_x = max(0, min(screenshot_px_x, target_capture.screenshot_width))
        clamped_px_y = max(0, min(screenshot_px_y, target_capture.screenshot_height))

        scale_x = target_capture.display_width / target_capture.screenshot_width
        scale_y = target_capture.display_height / target_capture.screenshot_height

        display_local_x = clamped_px_x * scale_x
        display_local_y = clamped_px_y * scale_y

        screen_x = int(display_local_x + target_capture.display_left)
        screen_y = int(display_local_y + target_capture.display_top)

        print(
            f"[Companion] Pointing at '{element_label}' → screen ({screen_x}, {screen_y})"
        )

        self._root.after(
            0,
            lambda: self._overlay.animate_point_to(screen_x, screen_y, element_label),
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Voice state management
    # ──────────────────────────────────────────────────────────────────────────

    def _set_voice_state(self, state: str, response_text: str = ""):
        """Update voice state and sync the overlay UI."""
        self._voice_state = state
        self._overlay.set_voice_state(state, response_text)

    # ──────────────────────────────────────────────────────────────────────────
    # Audio level → waveform
    # ──────────────────────────────────────────────────────────────────────────

    def _start_power_level_polling(self):
        """Poll the dictation manager's audio power level every 500 ms (overlay disabled)."""

        def poll():
            # Power level is available but overlay waveform is disabled to prevent freezing
            self._root.after(500, poll)

        self._root.after(500, poll)

    # ──────────────────────────────────────────────────────────────────────────
    # Microphone audio → Whisper buffer
    # ──────────────────────────────────────────────────────────────────────────

    def _on_microphone_audio_chunk(self, pcm_bytes: bytes):
        """Forward PCM16 audio chunks to the Whisper buffer."""
        self._whisper.send_audio(pcm_bytes)
