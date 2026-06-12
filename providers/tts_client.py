"""
tts_client.py — Sarvam AI Text-to-Speech client for Clicky Windows.

Uses Sarvam AI TTS API with a streaming architecture:
- Thread 1 (Main): Enqueues sentences
- Thread 2 (Synth Worker): Calls Sarvam API and enqueues MP3 files
- Thread 3 (Playback Worker): Plays MP3s back-to-back with no gap
"""

import os
import queue
import tempfile
import threading
import requests

import pygame

# Initialise pygame mixer once at module load
pygame.mixer.pre_init(frequency=22050, size=-16, channels=1, buffer=2048)
pygame.mixer.init()

SARVAM_API_KEY = "sk_lqra7339_CB4HFJ8sOlr9wEkFIEuVRLrZ"
SARVAM_API_URL = "https://api.sarvam.ai/text-to-speech/stream"

class SarvamTTSClient:
    """
    Wraps Sarvam AI TTS and manages audio playback via pygame.mixer.
    Uses concurrent queues to achieve gapless sentence-by-sentence streaming.
    """

    def __init__(self):
        self._playback_lock = threading.Lock()
        self._current_temp_path: str | None = None
        
        self._sentence_queue = queue.Queue()
        self._audio_queue = queue.Queue()
        self._is_running = True

        # Start background workers
        self._synth_thread = threading.Thread(target=self._synthesis_worker, daemon=True)
        self._playback_thread = threading.Thread(target=self._playback_worker, daemon=True)
        self._synth_thread.start()
        self._playback_thread.start()

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    @property
    def is_playing(self) -> bool:
        """True while TTS audio is actively playing through pygame.mixer."""
        return pygame.mixer.music.get_busy() or not self._audio_queue.empty()

    def enqueue_sentence(self, text: str, on_done=None):
        """Queue a sentence for background synthesis and playback."""
        text = text.strip()
        if text:
            self._sentence_queue.put((text, on_done))

    def speak(self, text: str, on_done=None):
        """Backward compatibility: enqueue the full text as one chunk."""
        self.enqueue_sentence(text, on_done)

    def stop_playback(self):
        """Immediately stop any ongoing TTS playback and clear all queues."""
        # Clear sentence queue
        while not self._sentence_queue.empty():
            try:
                self._sentence_queue.get_nowait()
                self._sentence_queue.task_done()
            except queue.Empty:
                break
                
        # Clear audio queue and delete pending files
        while not self._audio_queue.empty():
            try:
                path, on_done = self._audio_queue.get_nowait()
                if os.path.exists(path):
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                if on_done:
                    on_done()
                self._audio_queue.task_done()
            except queue.Empty:
                break

        # Stop active playback
        if pygame.mixer.music.get_busy():
            pygame.mixer.music.stop()
            
        self._cleanup_temp_file()

    # ──────────────────────────────────────────────────────────────────────────
    # Internal Workers
    # ──────────────────────────────────────────────────────────────────────────

    def _synthesis_worker(self):
        """Pulls sentences, calls Sarvam API, and queues MP3s for playback."""
        while self._is_running:
            try:
                text, on_done = self._sentence_queue.get(block=True, timeout=1.0)
            except queue.Empty:
                continue

            try:
                mp3_path = self._synthesize(text)
                self._audio_queue.put((mp3_path, on_done))
            except Exception as error:
                print(f"[SarvamTTS] Synthesis error: {error}")
                if on_done:
                    on_done()
            finally:
                self._sentence_queue.task_done()

    def _playback_worker(self):
        """Pulls MP3s and plays them back-to-back."""
        while self._is_running:
            try:
                mp3_path, on_done = self._audio_queue.get(block=True, timeout=1.0)
            except queue.Empty:
                continue

            try:
                self._play_audio(mp3_path, on_done)
            except Exception as e:
                print(f"[SarvamTTS] Playback error: {e}")
                if on_done:
                    on_done()
            finally:
                self._audio_queue.task_done()

    def _synthesize(self, text: str) -> str:
        """Run Sarvam TTS sync request and save the MP3 to a temp file."""
        headers = {
            "api-subscription-key": SARVAM_API_KEY,
            "Content-Type": "application/json"
        }
        
        payload = {
            "text": text,
            "target_language_code": "en-IN",
            "speaker": "shubh",
            "model": "bulbul:v3",
            "pace": 1.1,
            "speech_sample_rate": 22050,
            "output_audio_codec": "mp3",
            "enable_preprocessing": True
        }

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp_path = tmp.name

        print(f"[SarvamTTS] Synthesising: {text[:40]}...")
        with requests.post(SARVAM_API_URL, headers=headers, json=payload, stream=True) as response:
            response.raise_for_status()
            with open(tmp_path, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)

        print(f"[SarvamTTS] Synthesised {os.path.getsize(tmp_path) // 1024} KB for '{text[:20]}...'")
        return tmp_path

    def _play_audio(self, mp3_path: str, on_done):
        """Load and play the MP3, then clean up."""
        import time as _time

        with self._playback_lock:
            self._current_temp_path = mp3_path

        try:
            pygame.mixer.music.load(mp3_path)
            pygame.mixer.music.play()

            # Use a tight-enough sleep instead of pygame.time.wait to avoid
            # SDL timer interference with the Win32 message queue.
            # Check every 100ms — fine-grained enough, but not hammering the GIL.
            while pygame.mixer.music.get_busy():
                _time.sleep(0.1)
        finally:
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
