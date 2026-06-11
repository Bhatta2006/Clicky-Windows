"""
dictation_manager.py — Microphone capture for Clicky Windows.

Opens a sounddevice InputStream → PCM16 mono at 16 kHz.
Raw PCM16 bytes are delivered to `on_audio_chunk` every ~100 ms.
"""

import threading
import numpy as np
import sounddevice as sd

from config import SAMPLE_RATE, AUDIO_CHANNELS, AUDIO_DTYPE, AUDIO_BLOCKSIZE


class DictationManager:
    """
    Opens a microphone input stream and streams raw PCM16 bytes to a callback.
    """

    def __init__(self, on_audio_chunk):
        self._on_audio_chunk = on_audio_chunk
        self._input_stream = None
        self._is_recording = False

        self._current_power_level = 0.0
        self._power_lock = threading.Lock()

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    @property
    def current_power_level(self) -> float:
        """Normalised audio power level 0.0–1.0, updated every audio block."""
        with self._power_lock:
            return self._current_power_level

    def start_recording(self):
        """Open the microphone stream."""
        if self._is_recording:
            return

        try:
            self._is_recording = True
            self._input_stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=AUDIO_CHANNELS,
                dtype=AUDIO_DTYPE,
                blocksize=AUDIO_BLOCKSIZE,
                callback=self._audio_input_callback,
            )
            self._input_stream.start()
            print("[Dictation] Microphone stream started")
        except Exception as e:
            print(f"[Dictation] Failed to start recording: {e}")
            self._is_recording = False

    def stop_recording(self):
        """Stop and close the microphone stream."""
        self._is_recording = False
        try:
            if self._input_stream is not None:
                self._input_stream.stop()
                self._input_stream.close()
                self._input_stream = None
                print("[Dictation] Microphone stream stopped")
        except Exception as e:
            print(f"[Dictation] Error stopping recording: {e}")
        finally:
            with self._power_lock:
                self._current_power_level = 0.0

    # ──────────────────────────────────────────────────────────────────────────
    # Internal audio callback (runs on sounddevice's C audio thread)
    # ──────────────────────────────────────────────────────────────────────────

    def _audio_input_callback(self, indata, frames, time_info, status):
        """
        Called by sounddevice with each PCM16 block.
        MUST be extremely fast — this runs on the real-time audio thread.
        """
        if not self._is_recording:
            return

        raw_bytes = indata.tobytes()
        self._on_audio_chunk(raw_bytes)

        # Compute RMS power level for waveform visualisation
        rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
        normalised_power = min(rms / 32767.0, 1.0)
        with self._power_lock:
            self._current_power_level = normalised_power
