"""
dictation_manager.py — Microphone capture for Clicky Windows.

Opens a sounddevice InputStream → PCM16 mono at 16 kHz.
Raw PCM16 bytes are delivered to `on_audio_chunk` every ~100 ms.
"""

import collections
import threading
import numpy as np
import sounddevice as sd

from config import SAMPLE_RATE, AUDIO_CHANNELS, AUDIO_DTYPE, AUDIO_BLOCKSIZE


class DictationManager:
    """
    Maintains an always-on microphone input stream and streams raw PCM16 bytes to a callback.
    Includes a 500ms pre-record buffer to prevent audio clipping on start.
    """

    def __init__(self, on_audio_chunk):
        self._on_audio_chunk = on_audio_chunk
        self._input_stream = None
        self._is_recording = False

        # Keep 500ms of audio (5 blocks of 100ms)
        self._pre_record_buffer = collections.deque(maxlen=5)

        self._current_power_level = 0.0
        self._power_lock = threading.Lock()
        
        self._start_background_stream()

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    @property
    def current_power_level(self) -> float:
        """Normalised audio power level 0.0–1.0, updated every audio block."""
        with self._power_lock:
            return self._current_power_level

    def _start_background_stream(self):
        """Initialize and start the microphone stream to run continuously."""
        try:
            self._input_stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=AUDIO_CHANNELS,
                dtype=AUDIO_DTYPE,
                blocksize=AUDIO_BLOCKSIZE,
                callback=self._audio_input_callback,
            )
            self._input_stream.start()
            print("[Dictation] Background microphone stream running")
        except Exception as e:
            print(f"[Dictation] Failed to start background microphone: {e}")

    def start_recording(self):
        """Enable passing audio chunks to the callback, including the pre-record buffer."""
        if self._is_recording:
            return

        self._is_recording = True
        
        # Flush the pre-record buffer to capture the words spoken just before the click
        for chunk in list(self._pre_record_buffer):
            self._on_audio_chunk(chunk)
        self._pre_record_buffer.clear()
        
        print("[Dictation] Recording started (with pre-record buffer)")

    def stop_recording(self):
        """Disable passing audio chunks."""
        self._is_recording = False
        print("[Dictation] Recording stopped")
        with self._power_lock:
            self._current_power_level = 0.0

    def shutdown(self):
        """Cleanly close the background microphone stream."""
        self._is_recording = False
        try:
            if self._input_stream is not None:
                self._input_stream.stop()
                self._input_stream.close()
                self._input_stream = None
                print("[Dictation] Background microphone stream closed")
        except Exception as e:
            print(f"[Dictation] Error closing microphone stream: {e}")

    # ──────────────────────────────────────────────────────────────────────────
    # Internal audio callback (runs on sounddevice's C audio thread)
    # ──────────────────────────────────────────────────────────────────────────

    def _audio_input_callback(self, indata, frames, time_info, status):
        """
        Called by sounddevice with each PCM16 block.
        MUST be extremely fast — this runs on the real-time audio thread.
        """
        raw_bytes = indata.tobytes()

        if not self._is_recording:
            # Maintain the rolling pre-record buffer
            self._pre_record_buffer.append(raw_bytes)
            return

        # We are recording — pass chunks to the pipeline
        self._on_audio_chunk(raw_bytes)

        # Compute RMS power level for waveform visualisation
        rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
        normalised_power = min(rms / 32767.0, 1.0)
        with self._power_lock:
            self._current_power_level = normalised_power
