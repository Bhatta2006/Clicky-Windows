"""
elevenlabs_client.py — ElevenLabs TTS client for Windows.

Mirrors ElevenLabsTTSClient.swift:
  - POSTs text to the Cloudflare Worker /tts endpoint.
  - Writes the returned MP3 bytes to a temp file and plays via pygame.mixer.
  - Exposes is_playing property and stop_playback() for the state machine.

pygame.mixer is initialised once at module import time so it's ready
before the first speak() call — matching the Mac singleton pattern.
"""

import os
import tempfile
import threading

import pygame
import requests

from config import WORKER_TTS_URL, TTS_MODEL_ID, TTS_STABILITY, TTS_SIMILARITY_BOOST 

# Initialise pygame mixer once at module load
pygame.mixer.init()


class ElevenLabsTTSClient:
    """
    Wraps the ElevenLabs TTS API (via Cloudflare Worker proxy) and
    manages audio playback via pygame.mixer.
    """

    def __init__(self):
        self._is_playing = False
        self._current_temp_file_path: str | None = None
        self._playback_lock = threading.Lock()

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    @property
    def is_playing(self) -> bool:
        """True while TTS audio is actively playing through pygame.mixer."""
        return pygame.mixer.music.get_busy()

    def speak(self, text: str, on_done=None):
        """
        Fetch TTS audio for `text` and play it asynchronously.

        Parameters
        ----------
        text:    The spoken response text (POINT tag already stripped).
        on_done: Optional callback invoked once playback finishes.
        """
        if not text.strip():
            if on_done:
                on_done()
            return

        threading.Thread(
            target=self._speak_in_background,
            args=(text, on_done),
            daemon=True,
        ).start()

    def stop_playback(self):
        """
        Immediately stop any ongoing TTS playback.
        Mirrors ElevenLabsTTSClient.stopPlayback() in Swift.
        """
        if pygame.mixer.music.get_busy():
            pygame.mixer.music.stop()

        self._cleanup_temp_file()

    # ──────────────────────────────────────────────────────────────────────────
    # Internal
    # ──────────────────────────────────────────────────────────────────────────

    def _speak_in_background(self, text: str, on_done):
        """Run the TTS fetch + playback on a background thread."""
        try:
            mp3_bytes = self._fetch_tts_audio(text)
            self._play_audio(mp3_bytes, on_done)
        except Exception as error:
            print(f"[ElevenLabs] TTS error: {error}")
            if on_done:
                on_done()

    def _fetch_tts_audio(self, text: str) -> bytes:
        """POST to the Worker /tts proxy and return raw MP3 bytes."""
        request_body = {
            "text": text,
            "model_id": TTS_MODEL_ID,
            "voice_settings": {
                "stability": TTS_STABILITY,
                "similarity_boost": TTS_SIMILARITY_BOOST,
            },
        }

        response = requests.post(
            WORKER_TTS_URL,
            json=request_body,
            timeout=30,
            headers={"Accept": "audio/mpeg"},
        )
        response.raise_for_status()

        print(f"[ElevenLabs] Received {len(response.content) // 1024} KB of audio")
        return response.content

    def _play_audio(self, mp3_bytes: bytes, on_done):
        """Write MP3 bytes to a temp file and play through pygame.mixer."""
        # Write to a named temp file — pygame.mixer.music.load() requires a path
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_file:
            temp_file.write(mp3_bytes)
            temp_file_path = temp_file.name

        with self._playback_lock:
            self._current_temp_file_path = temp_file_path

        pygame.mixer.music.load(temp_file_path)
        pygame.mixer.music.play()

        # Poll on this background thread until playback finishes
        while pygame.mixer.music.get_busy():
            pygame.time.wait(50)

        self._cleanup_temp_file()

        if on_done:
            on_done()

    def _cleanup_temp_file(self):
        """Delete the temporary MP3 file after playback."""
        with self._playback_lock:
            path = self._current_temp_file_path
            self._current_temp_file_path = None

        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass
