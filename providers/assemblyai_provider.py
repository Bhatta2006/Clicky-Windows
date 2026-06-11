"""
assemblyai_provider.py — Real-time streaming transcription via AssemblyAI.

Mirrors AssemblyAIStreamingTranscriptionProvider.swift exactly:
  1. Fetch a short-lived token from the Cloudflare Worker /transcribe-token.
  2. Open an AssemblyAI v3 WebSocket with that token.
  3. Stream raw PCM16 bytes over the WebSocket.
  4. Accumulate FinalTranscript messages.
  5. On stop(), close the socket and return the joined transcript.

The WebSocket connection is kept alive across recordings by the run_forever()
loop running on a daemon thread — matching the Mac "shared URLSession" pattern
that avoids socket pool corruption on rapid reconnects.
"""

import json
import threading
import requests
import websocket

from config import WORKER_TRANSCRIBE_URL, SAMPLE_RATE


class AssemblyAIStreamingProvider:
    """
    Wraps the AssemblyAI v3 real-time streaming WebSocket.

    Thread-safety model:
      - send_audio() is called from the sounddevice audio thread.
      - The websocket callbacks run on a dedicated daemon thread.
      - stop_and_get_transcript() is called from the main pipeline thread.
      All shared state is guarded by _lock.
    """

    def __init__(self):
        self._ws = None
        self._transcript_parts = []
        self._lock = threading.Lock()
        self._ws_ready_event = threading.Event()

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    def start(self):
        """
        Fetch a new AssemblyAI token and open a fresh WebSocket session.
        Blocks until the WebSocket handshake completes (or times out in 5 s).
        """
        with self._lock:
            self._transcript_parts = []

        self._ws_ready_event.clear()

        token = self._fetch_temp_token()
        ws_url = (
            f"wss://streaming.assemblyai.com/v3/ws"
            f"?token={token}"
            f"&sample_rate={SAMPLE_RATE}"
            f"&encoding=pcm_s16le"
        )

        self._ws = websocket.WebSocketApp(
            ws_url,
            on_open=self._on_ws_open,
            on_message=self._on_ws_message,
            on_error=self._on_ws_error,
            on_close=self._on_ws_close,
        )

        # Run the WebSocket event loop on a daemon thread so it doesn't
        # prevent app shutdown, matching the Mac "shared URLSession" pattern.
        ws_thread = threading.Thread(
            target=self._ws.run_forever,
            kwargs={"ping_interval": 10},
            daemon=True,
        )
        ws_thread.start()

        # Wait up to 5 seconds for the connection to be established
        self._ws_ready_event.wait(timeout=5.0)

    def send_audio(self, pcm_bytes: bytes):
        """Forward a raw PCM16 audio chunk to AssemblyAI. Called from audio thread."""
        ws = self._ws
        if ws and ws.sock and ws.sock.connected:
            try:
                ws.send(pcm_bytes, opcode=websocket.ABNF.OPCODE_BINARY)
            except Exception as send_error:
                print(f"[AssemblyAI] Audio send error: {send_error}")

    def stop_and_get_transcript(self) -> str:
        """
        Close the WebSocket and return the accumulated transcript.
        Matches the Mac `stop_and_get_transcript` pattern: returns the joined
        FinalTranscript parts collected during the session.
        """
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

        with self._lock:
            transcript = " ".join(self._transcript_parts).strip()
            self._transcript_parts = []

        return transcript

    # ──────────────────────────────────────────────────────────────────────────
    # WebSocket event handlers
    # ──────────────────────────────────────────────────────────────────────────

    def _on_ws_open(self, ws):
        print("[AssemblyAI] WebSocket connected")
        self._ws_ready_event.set()

    def _on_ws_message(self, ws, message):
        try:
            data = json.loads(message)
        except json.JSONDecodeError:
            return

        message_type = data.get("message_type", "")

        # FinalTranscript is the stable, committed portion of speech
        if message_type == "FinalTranscript":
            text = data.get("text", "").strip()
            if text:
                with self._lock:
                    self._transcript_parts.append(text)
                print(f"[AssemblyAI] Final: {text!r}")

    def _on_ws_error(self, ws, error):
        print(f"[AssemblyAI] WebSocket error: {error}")
        # Unblock start() if the connection failed during setup
        self._ws_ready_event.set()

    def _on_ws_close(self, ws, close_status_code, close_msg):
        print(f"[AssemblyAI] WebSocket closed ({close_status_code})")

    # ──────────────────────────────────────────────────────────────────────────
    # Token retrieval
    # ──────────────────────────────────────────────────────────────────────────

    def _fetch_temp_token(self) -> str:
        """
        Fetch a short-lived (480 s) AssemblyAI WebSocket token from the
        Cloudflare Worker proxy — identical to the Mac implementation.
        """
        response = requests.post(WORKER_TRANSCRIBE_URL, timeout=10)
        response.raise_for_status()
        token = response.json().get("token", "")
        if not token:
            raise ValueError("[AssemblyAI] Empty token returned from proxy")
        print(f"[AssemblyAI] Received temp token (first 8 chars): {token[:8]}…")
        return token
