"""
gemini_api.py — Google Gemini Flash 2.0 vision API client with SSE streaming.

Replaces claude_api.py. Routes through the Cloudflare Worker /chat endpoint
so the Gemini API key stays server-side.

Gemini API differences from Claude:
  - Uses `contents[]` instead of `messages[]`
  - Roles: "user" | "model"  (not "user" | "assistant")
  - Images go inside `parts` as { "inlineData": { "mimeType": ..., "data": ... } }
  - System prompt goes in `system_instruction` (top-level, not inside messages)
  - Streaming SSE events: each `data:` line is a GenerateContentResponse JSON
    → candidates[0].content.parts[0].text

Point tag format (identical to original Mac/Claude version):
    [POINT:x,y:label:screenN]  — fly cursor to (x,y) on screen N
    [POINT:none]               — no pointing needed
"""

import base64
import json
import re
from typing import Callable, List, Optional, Tuple

import requests

from config import WORKER_CHAT_URL, GEMINI_MODEL, OPENROUTER_API_KEY, OPENROUTER_MODEL


# ─── POINT tag regexes (unchanged from claude_api.py) ─────────────────────────
_POINT_TAG_PATTERN = re.compile(
    r"\[POINT:(\d+)\s*,\s*(\d+):([^\]:]+?)(?::screen(\d+))?\]",
    re.IGNORECASE,
)
_POINT_NONE_PATTERN = re.compile(r"\[POINT:none\]", re.IGNORECASE)


class PointingParseResult:
    """
    Parsed result of a [POINT:...] tag in Gemini's response.

    Attributes
    ----------
    spoken_text:   Response text with the POINT tag stripped.
    coordinate:    (x, y) in screenshot pixel space, or None.
    element_label: Short description e.g. "settings icon", or None.
    screen_number: 1-based screen index, or None.
    """

    def __init__(
        self,
        spoken_text: str,
        coordinate: Optional[Tuple[int, int]],
        element_label: Optional[str],
        screen_number: Optional[int],
    ):
        self.spoken_text = spoken_text
        self.coordinate = coordinate
        self.element_label = element_label
        self.screen_number = screen_number


class GeminiAPI:
    """
    Gemini Flash 2.0 vision client, routing through the Cloudflare Worker
    /chat proxy so the API key never touches the client machine.
    """

    def __init__(self, model: str = GEMINI_MODEL):
        self.model = model

    # ──────────────────────────────────────────────────────────────────────────
    # Public API (same interface as old ClaudeAPI for drop-in compatibility)
    # ──────────────────────────────────────────────────────────────────────────

    def stream_chat(
        self,
        audio_wav_bytes: Optional[bytes],
        screenshots,  # List[ScreenCaptureResult]
        conversation_history: List[dict],
        system_prompt: str,
        on_text_chunk: Callable[[str], None],
    ) -> Tuple[str, PointingParseResult]:
        """
        Send screenshots + audio to Gemini and stream the response.
        If it fails, fall back to OpenRouter using z-ai/glm-5.

        Parameters
        ----------
        audio_wav_bytes:      Raw WAV audio bytes of the user speaking.
        screenshots:          List of ScreenCaptureResult objects.
        conversation_history: List of {"role": ..., "content": ...} dicts
                              (stored in Claude format; converted here).
        system_prompt:        The companion system prompt.
        on_text_chunk:        Called with accumulated text as streaming progresses.

        Returns
        -------
        (full_response_text, PointingParseResult)
        """
        if self.model != GEMINI_MODEL:
            return self._openrouter_stream_chat(
                audio_wav_bytes,
                screenshots,
                conversation_history,
                system_prompt,
                on_text_chunk,
            )

        try:
            payload = self._build_request_payload(
                audio_wav_bytes, screenshots, conversation_history, system_prompt
            )
            full_response_text = self._stream_response(payload, on_text_chunk)
            pointing_result = self.parse_pointing_coordinates(full_response_text)
            return full_response_text, pointing_result
        except Exception as e:
            print(
                f"[Gemini] Primary request failed: {e}. Falling back to OpenRouter ({OPENROUTER_MODEL})..."
            )
            try:
                return self._openrouter_stream_chat(
                    audio_wav_bytes,
                    screenshots,
                    conversation_history,
                    system_prompt,
                    on_text_chunk,
                )
            except Exception as fallback_error:
                print(f"[Fallback] OpenRouter fallback failed: {fallback_error}")
                # Raise the original error if fallback also fails
                raise e

    def _openrouter_stream_chat(
        self,
        audio_wav_bytes: Optional[bytes],
        screenshots,
        conversation_history: List[dict],
        system_prompt: str,
        on_text_chunk: Callable[[str], None],
    ) -> Tuple[str, PointingParseResult]:
        """
        Fallback implementation using OpenRouter and local Whisper transcription.
        """
        if not OPENROUTER_API_KEY:
            raise Exception("OPENROUTER_API_KEY is not configured in settings.")

        user_text = ""
        if audio_wav_bytes:
            print("[OpenRouter] Transcribing audio command locally via Whisper...")
            try:
                from providers.whisper_provider import WhisperProvider

                wp = WhisperProvider()
                user_text = wp.transcribe_wav(audio_wav_bytes).strip()
                # If Whisper hallucinates "You" or fails to transcribe anything, use a default prompt
                if not user_text or user_text.lower() in ["you", "you.", "you!", ""]:
                    print(
                        "[OpenRouter] Transcription was empty or noise. Using default prompt."
                    )
                    user_text = "Please briefly describe what you see on my screen in one concise sentence."
            except Exception as trans_err:
                print(f"[OpenRouter] Whisper transcription failed: {trans_err}")
                user_text = "Please briefly describe what you see on my screen in one concise sentence."
        else:
            user_text = "Please briefly describe what you see on my screen in one concise sentence."

        # Build chat messages
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        for msg in conversation_history:
            messages.append({"role": msg["role"], "content": msg["content"]})

        if screenshots:
            import base64

            content_array = []
            if user_text:
                content_array.append({"type": "text", "text": user_text})
            for capture in screenshots:
                b64_data = base64.b64encode(capture.jpeg_bytes).decode("utf-8")
                content_array.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64_data}"},
                    }
                )
                content_array.append(
                    {"type": "text", "text": f"[Screenshot: {capture.label}]"}
                )
            messages.append({"role": "user", "content": content_array})
        else:
            messages.append({"role": "user", "content": user_text})

        actual_model = self.model if self.model != GEMINI_MODEL else OPENROUTER_MODEL
        print(f"[OpenRouter] Querying model: {actual_model}")
        from openrouter import OpenRouter

        client = OpenRouter(api_key=OPENROUTER_API_KEY)

        try:
            stream = client.chat.send(
                model=actual_model, messages=messages, stream=True, max_tokens=1024
            )
        except Exception as e:
            if "image input" in str(e).lower() or "vision" in str(e).lower():
                print(
                    f"[OpenRouter] Model rejected images: {e}. Retrying as text-only..."
                )
                text_only_messages = []
                for msg in messages:
                    if isinstance(msg["content"], list):
                        text_parts = [
                            p["text"] for p in msg["content"] if p["type"] == "text"
                        ]
                        text_only_messages.append(
                            {"role": msg["role"], "content": "\n".join(text_parts)}
                        )
                    else:
                        text_only_messages.append(msg)

                if text_only_messages:
                    text_only_messages[-1][
                        "content"
                    ] += "\n\n[System Note: Screenshots were captured but could not be processed because this model does not support vision. Inform the user politely that you cannot see the screen right now.]"

                stream = client.chat.send(
                    model=actual_model,
                    messages=text_only_messages,
                    stream=True,
                    max_tokens=1024,
                )
            else:
                raise

        accumulated_text = ""
        for chunk in stream:
            try:
                content = chunk.choices[0].delta.content
                if content:
                    accumulated_text += content
                    on_text_chunk(accumulated_text)
            except (AttributeError, IndexError, TypeError):
                continue

        print(
            f"[Fallback] OpenRouter response complete ({len(accumulated_text)} chars)"
        )
        pointing_result = self.parse_pointing_coordinates(accumulated_text)
        return accumulated_text, pointing_result

    # ──────────────────────────────────────────────────────────────────────────
    # Payload construction
    # ──────────────────────────────────────────────────────────────────────────

    def _build_request_payload(
        self,
        audio_wav_bytes: Optional[bytes],
        screenshots,
        conversation_history: List[dict],
        system_prompt: str,
    ) -> dict:
        """
        Build a Gemini generateContent request payload.

        Gemini format:
        {
          "system_instruction": { "parts": [{"text": "..."}] },
          "contents": [
            { "role": "user",  "parts": [...] },
            { "role": "model", "parts": [{"text": "..."}] },
            ...
            { "role": "user",  "parts": [image_part, text_part, audio_part] }
          ],
          "generationConfig": { "maxOutputTokens": 1024 }
        }
        """
        # Convert stored history (Claude format) to Gemini format
        # Claude uses "assistant" as role; Gemini uses "model"
        gemini_history = []
        for msg in conversation_history:
            role = "model" if msg["role"] == "assistant" else "user"
            content = msg["content"]
            # History messages are plain text
            gemini_history.append(
                {
                    "role": role,
                    "parts": [{"text": content}],
                }
            )

        # Build the current user turn — images + audio
        current_parts = []
        for capture in screenshots:
            b64_data = base64.b64encode(capture.jpeg_bytes).decode("utf-8")
            # Gemini inline image part
            current_parts.append(
                {
                    "inlineData": {
                        "mimeType": "image/jpeg",
                        "data": b64_data,
                    }
                }
            )
            # Label text (same as Claude version)
            current_parts.append({"text": capture.label})

        # Append the native audio part if available
        if audio_wav_bytes:
            b64_audio = base64.b64encode(audio_wav_bytes).decode("utf-8")
            current_parts.append(
                {
                    "inlineData": {
                        "mimeType": "audio/wav",
                        "data": b64_audio,
                    }
                }
            )
            current_parts.append(
                {"text": "Please listen to the attached audio command."}
            )
        else:
            current_parts.append({"text": "Please analyze the screen."})

        contents = gemini_history + [
            {
                "role": "user",
                "parts": current_parts,
            }
        ]

        payload_size_mb = sum(len(c.jpeg_bytes) for c in screenshots) / 1_048_576
        print(
            f"[Gemini] Sending request: "
            f"~{payload_size_mb:.1f} MB images, "
            f"{len(screenshots)} screen(s), "
            f"model={self.model}"
        )

        return {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": 1024,
            },
        }

    # ──────────────────────────────────────────────────────────────────────────
    # SSE streaming
    # ──────────────────────────────────────────────────────────────────────────

    def _stream_response(
        self,
        payload: dict,
        on_text_chunk: Callable[[str], None],
    ) -> str:
        """
        POST to the Worker /chat endpoint and parse Gemini's SSE stream.

        Gemini streaming SSE format:
          data: {"candidates":[{"content":{"parts":[{"text":"..."}],"role":"model"},...}],...}
          data: [DONE]   ← sometimes present, sometimes not
        """
        accumulated_text = ""

        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = requests.post(
                    WORKER_CHAT_URL,
                    json=payload,
                    stream=True,
                    timeout=(10, 120),
                    headers={"Accept": "text/event-stream"},
                )

                if response.status_code == 429:
                    wait = 5 * (attempt + 1)
                    print(
                        f"[Gemini] Rate limited (429). Retrying in {wait}s… (attempt {attempt+1}/{max_retries})"
                    )
                    response.close()
                    import time

                    time.sleep(wait)
                    continue

                response.raise_for_status()
                break  # Success — proceed to parse
            except requests.exceptions.HTTPError:
                raise
        else:
            raise Exception(
                "Gemini API rate limit exceeded after retries. Please wait a minute and try again."
            )

        with response:

            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue

                if not raw_line.startswith("data: "):
                    continue

                json_str = raw_line[6:]  # strip "data: "

                if json_str.strip() in ("[DONE]", ""):
                    break

                try:
                    event = json.loads(json_str)
                except json.JSONDecodeError:
                    continue

                # Navigate Gemini response structure
                try:
                    candidates = event.get("candidates", [])
                    if not candidates:
                        continue

                    parts = candidates[0].get("content", {}).get("parts", [])
                    for part in parts:
                        text_chunk = part.get("text", "")
                        if text_chunk:
                            accumulated_text += text_chunk
                            on_text_chunk(accumulated_text)
                except (KeyError, IndexError, TypeError):
                    continue

        print(f"[Gemini] Response complete ({len(accumulated_text)} chars)")
        return accumulated_text

    # ──────────────────────────────────────────────────────────────────────────
    # [POINT:x,y:label:screenN] tag parsing (identical to claude_api.py)
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def parse_pointing_coordinates(response_text: str) -> PointingParseResult:
        """
        Parse a [POINT:x,y:label:screenN] or [POINT:none] tag from the response.
        Identical logic to the original claude_api.py version.
        """
        if _POINT_NONE_PATTERN.search(response_text):
            spoken_text = _POINT_NONE_PATTERN.sub("", response_text).strip()
            return PointingParseResult(
                spoken_text=spoken_text,
                coordinate=None,
                element_label=None,
                screen_number=None,
            )

        match = _POINT_TAG_PATTERN.search(response_text)
        if not match:
            return PointingParseResult(
                spoken_text=response_text.strip(),
                coordinate=None,
                element_label=None,
                screen_number=None,
            )

        tag_start = match.start()
        spoken_text = response_text[:tag_start].strip()
        x = int(match.group(1))
        y = int(match.group(2))
        element_label = match.group(3).strip() if match.group(3) else None
        screen_number = int(match.group(4)) if match.group(4) else None

        return PointingParseResult(
            spoken_text=spoken_text,
            coordinate=(x, y),
            element_label=element_label,
            screen_number=screen_number,
        )
