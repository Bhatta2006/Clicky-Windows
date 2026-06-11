"""
tts_client.py — edge-tts Text-to-Speech client for Clicky Windows.

Replaces elevenlabs_client.py. Uses Microsoft's edge-tts library which
calls the same neural TTS backend as Microsoft Edge / Windows Narrator —
completely free, no API key required.

Voice quality is excellent (Aria, Guy, Sonia etc.) and latency is low
since edge-tts streams audio via WebSocket from Microsoft's servers.

Same public interface as the old ElevenLabsTTSClient:
  - speak(text, on_done=None)
  - stop_playback()
  - is_playing  (property)
"""

import asyncio
import os
import tempfile
import threading
import edge_tts

import pygame

from config import EDGE_TTS_VOICE, EDGE_TTS_RATE

# Initialise pygame mixer once at module load
pygame.mixer.init()


class EdgeTTSClient:
    """
    Wraps edge-tts and manages audio playback via pygame.mixer.

    edge-tts is async; we run its event loop on a background thread so the
    rest of the app (tkinter, hotkey monitor) stays non-blocking.
    """

    def __init__(self):
        self._playback_lock         = threading.Lock()
        self._current_temp_path: str | None = None

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    @property
    def is_playing(self) -> bool:
        """True while TTS audio is actively playing through pygame.mixer."""
        return pygame.mixer.music.get_busy()

    def speak(self, text: str, on_done=None):
        """
        Synthesise `text` with edge-tts and play it asynchronously.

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
        """Immediately stop any ongoing TTS playback."""
        if pygame.mixer.music.get_busy():
            pygame.mixer.music.stop()
        self._cleanup_temp_file()

    # ──────────────────────────────────────────────────────────────────────────
    # Internal
    # ──────────────────────────────────────────────────────────────────────────

    def _speak_in_background(self, text: str, on_done):
        """Run edge-tts synthesis + playback on a background thread."""
        try:
            mp3_path = self._synthesize(text)
            self._play_audio(mp3_path, on_done)
        except Exception as error:
            print(f"[EdgeTTS] Error: {error}")
            if on_done:
                on_done()

    def _synthesize(self, text: str) -> str:
        """
        Run edge-tts async communicate and save the MP3 to a temp file.
        Returns the temp file path.
        """
        # Create a new event loop for this background thread
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        # Write to a named temp file (pygame.mixer.music.load needs a file path)
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp_path = tmp.name

        try:
            communicate = edge_tts.Communicate(text, EDGE_TTS_VOICE, rate=EDGE_TTS_RATE)
            loop.run_until_complete(communicate.save(tmp_path))
        finally:
            loop.close()

        print(f"[EdgeTTS] Synthesised {os.path.getsize(tmp_path) // 1024} KB of audio")
        return tmp_path

    def _play_audio(self, mp3_path: str, on_done):
        """Load and play the MP3, then clean up."""
        with self._playback_lock:
            self._current_temp_path = mp3_path

        pygame.mixer.music.load(mp3_path)
        pygame.mixer.music.play()

        # Poll until playback finishes
        while pygame.mixer.music.get_busy():
            pygame.time.wait(50)

        self._cleanup_temp_file()

        if on_done:
            on_done()

    def _cleanup_temp_file(self):
        """Delete the temporary MP3 file after playback."""
        with self._playback_lock:
            path = self._current_temp_path
            self._current_temp_path = None

        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass
