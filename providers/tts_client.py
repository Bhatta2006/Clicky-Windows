"""
tts_client.py — Sarvam AI Text-to-Speech client for Clicky Windows.

Streaming architecture:
- Caller thread    : enqueue_sentence(text, on_done, on_start)
- Synth worker     : calls Sarvam and queues MP3 files
- Playback worker  : plays MP3s back-to-back

``on_start`` fires the moment a sentence begins playing (or would have, if
synthesis failed), which is what lets the overlay draw in step with speech.

``stop_playback`` bumps a generation counter, so a sentence that was still
being synthesised when the user interrupted is thrown away instead of
playing late.
"""

import os
import queue
import tempfile
import threading
import time

import requests

try:
    import pygame

    pygame.mixer.pre_init(frequency=22050, size=-16, channels=1, buffer=2048)
    pygame.mixer.init()
    _MIXER_OK = True
except Exception as _mixer_err:  # no audio device, or SDL failed
    print(f"[SarvamTTS] Audio output unavailable: {_mixer_err}")
    _MIXER_OK = False

from config import SARVAM_API_KEY

SARVAM_API_URL = "https://api.sarvam.ai/text-to-speech/stream"


_device_id = None  # default output the mixer was opened on


def _follow_default_output() -> None:
    """If Windows' default output changed since the mixer opened (headphones
    connected, default switched), reopen the mixer on the new one.

    Only called between replies. Holds AUDIO_LOCK so no sound (speech or
    earcon) can be playing while the mixer closes, and makes the earcons
    rebuild their sounds for the new mixer. Unknown device = leave it alone."""
    global _MIXER_OK, _device_id
    from core.audio_device import AUDIO_LOCK, default_output_id

    current = default_output_id()
    if current is None or current == _device_id:
        return
    first = _device_id is None
    _device_id = current
    if first and _MIXER_OK:
        return  # the mixer was opened on this device at start-up
    with AUDIO_LOCK:
        try:
            from core import earcons
            earcons.forget_sounds()
            pygame.mixer.music.stop()
            pygame.mixer.quit()
            pygame.mixer.init(frequency=22050, size=-16, channels=1, buffer=2048)
            _MIXER_OK = True
            print("[SarvamTTS] Output device changed: now speaking on the new default device")
        except Exception as err:
            print(f"[SarvamTTS] Couldn't open the audio output: {err}")
            _MIXER_OK = False


def _call(cb):
    if cb:
        try:
            cb()
        except Exception as err:
            print(f"[SarvamTTS] callback failed: {err}")


class SarvamTTSClient:
    """Wraps Sarvam AI TTS and manages gapless playback via pygame.mixer."""

    def __init__(self):
        self._playback_lock = threading.Lock()
        self._current_temp_path: str | None = None
        self._generation = 0
        self._http = requests.Session()

        self._sentence_queue: queue.Queue = queue.Queue()
        self._audio_queue: queue.Queue = queue.Queue()
        self._is_running = True
        self._warned_no_key = False
        self._last_played = 0.0  # when the previous sentence finished

        threading.Thread(target=self._synthesis_worker, daemon=True).start()
        threading.Thread(target=self._playback_worker, daemon=True).start()

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def available(self) -> bool:
        return _MIXER_OK and bool(SARVAM_API_KEY) and not SARVAM_API_KEY.startswith("your_")

    @property
    def is_playing(self) -> bool:
        busy = _MIXER_OK and pygame.mixer.music.get_busy()
        return busy or not self._audio_queue.empty() or not self._sentence_queue.empty()

    def enqueue_sentence(self, text: str, on_done=None, on_start=None):
        """Queue a sentence for synthesis and playback. Empty text still runs
        both callbacks in order, so tags attached to it are not lost."""
        self._sentence_queue.put((self._generation, text.strip(), on_done, on_start))

    def speak(self, text: str, on_done=None):
        self.enqueue_sentence(text, on_done)

    def stop_playback(self):
        """Stop playback now and drop everything queued (barge-in)."""
        self._generation += 1
        for q in (self._sentence_queue, self._audio_queue):
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if q is self._audio_queue and item[1] and os.path.exists(item[1]):
                    try:
                        os.unlink(item[1])
                    except OSError:
                        pass
                q.task_done()
        if _MIXER_OK and pygame.mixer.music.get_busy():
            pygame.mixer.music.stop()
        self._cleanup_temp_file()

    # ── Workers ───────────────────────────────────────────────────────────────

    def _synthesis_worker(self):
        while self._is_running:
            try:
                gen, text, on_done, on_start = self._sentence_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            path = None
            try:
                if text and self.available:
                    path = self._synthesize(text)
                elif text and not self._warned_no_key:
                    self._warned_no_key = True
                    print("[SarvamTTS] SARVAM_API_KEY missing or no audio device: replies will not be spoken.")
            except Exception as error:
                print(f"[SarvamTTS] Synthesis error: {error}")
            finally:
                self._sentence_queue.task_done()

            if gen != self._generation:  # interrupted while synthesising
                if path and os.path.exists(path):
                    os.unlink(path)
                continue
            self._audio_queue.put((gen, path, text, on_done, on_start))

    def _playback_worker(self):
        while self._is_running:
            try:
                gen, path, text, on_done, on_start = self._audio_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                if gen != self._generation:
                    continue
                if path and time.time() - self._last_played > 2.5:
                    _follow_default_output()  # a new reply: before anything plays
                _call(on_start)
                if path:
                    self._play_audio(path, gen)
                    self._last_played = time.time()
                elif text:
                    # No audio: give the reader roughly speaking time per sentence.
                    time.sleep(min(0.25 + len(text) * 0.035, 4.0))
            except Exception as e:
                print(f"[SarvamTTS] Playback error: {e}")
            finally:
                self._audio_queue.task_done()
                if gen == self._generation:
                    _call(on_done)

    def _synthesize(self, text: str) -> str:
        headers = {"api-subscription-key": SARVAM_API_KEY, "Content-Type": "application/json"}
        payload = {
            "text": text,
            "target_language_code": "en-IN",
            "speaker": "shubh",
            "model": "bulbul:v3",
            "pace": 1.1,
            "speech_sample_rate": 22050,
            "output_audio_codec": "mp3",
            "enable_preprocessing": True,
        }
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp_path = tmp.name

        print(f"[SarvamTTS] Synthesising: {text[:40]}...")
        with self._http.post(SARVAM_API_URL, headers=headers, json=payload,
                             stream=True, timeout=(8, 30)) as response:
            if response.status_code in (401, 403):
                raise RuntimeError(f"Sarvam rejected SARVAM_API_KEY ({response.status_code})")
            response.raise_for_status()
            with open(tmp_path, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
        return tmp_path

    def _play_audio(self, mp3_path: str, gen: int):
        with self._playback_lock:
            self._current_temp_path = mp3_path
        if not _MIXER_OK:
            time.sleep(1.0)
            self._cleanup_temp_file()
            return
        from core.audio_device import AUDIO_LOCK
        try:
            with AUDIO_LOCK:
                pygame.mixer.music.load(mp3_path)
                pygame.mixer.music.play()
            while pygame.mixer.music.get_busy() and gen == self._generation:
                time.sleep(0.05)
        finally:
            try:
                with AUDIO_LOCK:
                    pygame.mixer.music.unload()
            except Exception:
                pass
            self._cleanup_temp_file()

    def _cleanup_temp_file(self):
        with self._playback_lock:
            path = self._current_temp_path
            self._current_temp_path = None
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass
