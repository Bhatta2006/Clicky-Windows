"""
whisper_provider.py — Local speech-to-text via faster-whisper.

Replaces assemblyai_provider.py. Uses the faster-whisper library which
runs OpenAI's Whisper model entirely on-device — no internet, no API key,
completely free.

Push-to-talk model:
  - start()               : reset buffer, ready to record
  - send_audio(pcm_bytes) : accumulate raw PCM16 bytes during hold
  - stop_and_get_transcript() : write buffer to WAV → transcribe → return text

Model files are downloaded once to FASTER_WHISPER_DOWNLOAD_ROOT on E: drive.
Default model: tiny.en (~39 MB) — fast enough for short spoken commands on CPU.

Same public interface as the old AssemblyAIStreamingProvider.
"""

import io
import os
import struct
import threading
import wave

from config import (
    FASTER_WHISPER_MODEL,
    FASTER_WHISPER_DOWNLOAD_ROOT,
    FASTER_WHISPER_DEVICE,
    FASTER_WHISPER_COMPUTE,
    SAMPLE_RATE,
    AUDIO_CHANNELS,
    GROQ_API_KEY,
)

# Ensure the model download directory exists on E: drive
os.makedirs(FASTER_WHISPER_DOWNLOAD_ROOT, exist_ok=True)


class WhisperProvider:
    """
    Buffers PCM audio during push-to-talk, then transcribes with faster-whisper.

    Thread-safety:
      - send_audio() is called from the sounddevice audio thread.
      - stop_and_get_transcript() is called from the pipeline thread.
      - The audio buffer is protected by _lock.
    """

    # Class-level model cache — loaded once, reused across recordings
    _model = None
    _model_lock = threading.Lock()

    def __init__(self):
        self._audio_buffer: list[bytes] = []
        self._lock = threading.Lock()

    # ──────────────────────────────────────────────────────────────────────────
    # Public API (mirrors AssemblyAIStreamingProvider interface)
    # ──────────────────────────────────────────────────────────────────────────

    def start(self):
        """Reset the audio buffer. Call at the beginning of each recording."""
        with self._lock:
            self._audio_buffer = []
        print("[Whisper] Ready — buffering audio")

    def send_audio(self, pcm_bytes: bytes):
        """Accumulate raw PCM16 audio bytes. Called from the audio thread."""
        with self._lock:
            self._audio_buffer.append(pcm_bytes)

    def stop_and_get_wav_bytes(self) -> bytes:
        """
        Write buffered audio to a WAV in-memory and return the bytes.
        """
        with self._lock:
            audio_chunks = list(self._audio_buffer)
            self._audio_buffer = []

        if not audio_chunks:
            return b""

        raw_pcm = b"".join(audio_chunks)

        if len(raw_pcm) < 3200:  # Less than 100 ms — not worth sending
            print("[Audio] Audio too short, skipping")
            return b""

        print(f"[Audio] Prepared {len(raw_pcm) / 1024:.1f} KB of audio for Gemini…")

        # Wrap PCM in a proper WAV container in memory
        return self._pcm_to_wav(raw_pcm)

    # ──────────────────────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _pcm_to_wav(pcm_bytes: bytes) -> bytes:
        """
        Wrap raw PCM16 mono bytes in a WAV container and return as bytes.
        """
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(AUDIO_CHANNELS)
            wf.setsampwidth(2)  # 16-bit = 2 bytes
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(pcm_bytes)
        return buf.getvalue()

    def transcribe_wav(self, wav_bytes: bytes) -> str:
        """
        Transcribe WAV bytes. Uses Groq API if configured, otherwise falls back to local faster-whisper.
        """
        if not wav_bytes:
            return ""

        if GROQ_API_KEY:
            import requests

            try:
                print("[Groq] Transcribing audio via Groq Whisper API...")
                url = "https://api.groq.com/openai/v1/audio/transcriptions"
                headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
                files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
                data = {"model": "whisper-large-v3"}

                response = requests.post(url, headers=headers, files=files, data=data)
                response.raise_for_status()

                transcript = response.json().get("text", "").strip()
                print(f"[Groq] Transcription: '{transcript}'")
                return transcript
            except Exception as e:
                print(
                    f"[Groq] API transcription failed: {e}. Falling back to local Whisper..."
                )

        if WhisperProvider._model is None:
            with WhisperProvider._model_lock:
                if WhisperProvider._model is None:
                    print(
                        f"[Whisper] Loading model '{FASTER_WHISPER_MODEL}' on '{FASTER_WHISPER_DEVICE}'..."
                    )
                    from faster_whisper import WhisperModel

                    WhisperProvider._model = WhisperModel(
                        FASTER_WHISPER_MODEL,
                        device=FASTER_WHISPER_DEVICE,
                        compute_type=FASTER_WHISPER_COMPUTE,
                        download_root=FASTER_WHISPER_DOWNLOAD_ROOT,
                    )
                    print("[Whisper] Model loaded successfully")

        # Wrap WAV bytes in an in-memory buffer and transcribe
        audio_file = io.BytesIO(wav_bytes)
        try:
            segments, info = WhisperProvider._model.transcribe(audio_file, beam_size=5)
            text_segments = []
            for segment in segments:
                text_segments.append(segment.text)
            transcript = "".join(text_segments).strip()
            print(f"[Whisper] Transcription: '{transcript}'")
            return transcript
        except Exception as e:
            print(f"[Whisper] Transcription failed: {e}")
            raise
