"""
gemini_api.py — Google Gemini vision + audio client with SSE streaming.

* The API key is sent in the ``x-goog-api-key`` header, never in the URL, so
  it can't show up in logs or exception messages.
* HTTP failures are turned into short, readable reasons (GeminiError) that the
  UI shows the user.
* ``extra_parts`` lets the caller add context (the active app, a region the
  user highlighted) to the current turn.
"""

import base64
import json
import re
from typing import Callable, List, Optional, Tuple

import requests

from config import (
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GEMINI_THINKING,
    OPENROUTER_API_KEY,
    OPENROUTER_MODEL,
    WORKER_BASE_URL,
    gemini_chat_url,
    gemini_request_key,
    VERTEX_API_KEY,
    VERTEX_PROJECT_ID,
    gemini_key_problem,
    is_gemini_model,
)


_NO_THINKING_CONFIG: set = set()  # models that rejected a thinkingConfig this session
# models whose lowest thinking level is "low" (no "minimal"); learned at runtime too
_LOW_THINKING_ONLY: set = {"gemini-3.8-flash"}


def _thinking_config(model: str) -> Optional[dict]:
    """
    Spoken replies are short, so Gemini's "thinking" pass mostly adds delay.
    GEMINI_THINKING in .env: "off" (default, fastest), "low", or "default"
    (leave the model's own setting).
    """
    mode = GEMINI_THINKING
    name = model.lower()
    if mode == "default" or model in _NO_THINKING_CONFIG:
        return None
    if name.startswith("gemini-2.5"):
        if "pro" in name:  # 2.5 Pro can't switch thinking off; 128 is its minimum
            return {"thinkingBudget": 128}
        return {"thinkingBudget": 0 if mode == "off" else 512}
    if name.startswith("gemini-3"):
        if "pro" in name or model in _LOW_THINKING_ONLY:  # can't go below "low"
            return {"thinkingLevel": "low"}
        return {"thinkingLevel": "minimal" if mode == "off" else "low"}
    return None


class GeminiError(Exception):
    """A failure whose message is safe and useful to show the user."""


def _scrub(text) -> str:
    """Remove the API key from any text before it is printed."""
    text = str(text)
    for secret, tag in ((GEMINI_API_KEY, "<key>"), (VERTEX_API_KEY, "<key>"), (VERTEX_PROJECT_ID, "<project>")):
        if secret:
            text = text.replace(secret, tag)
    return re.sub(r"key=[^&\s]+", "key=<key>", text)


def _explain_http_error(response) -> str:
    code = response.status_code
    detail, reasons = "", set()
    try:
        err = response.json().get("error", {})
        detail = err.get("message", "")
        reasons = {d.get("reason") for d in err.get("details", []) if isinstance(d, dict)}
    except Exception:
        pass
    if "API_KEY_SERVICE_BLOCKED" in reasons:
        return ("Your Google API key is restricted and blocks Gemini. In Google Cloud Console > "
                "Credentials, allow 'Generative Language API' for this key, or make a key at "
                "aistudio.google.com/apikey.")
    if "SERVICE_DISABLED" in reasons:
        return ("The Gemini API isn't enabled for this key's Google Cloud project. Enable "
                "'Generative Language API' in the console, or make a key at aistudio.google.com/apikey.")
    if "API_KEY_INVALID" in reasons:
        return "Gemini says GEMINI_API_KEY is invalid. Copy it again from aistudio.google.com/apikey."
    if code in (401, 403):
        return (f"Gemini rejected the API key ({code}). "
                + (gemini_key_problem() or "Check GEMINI_API_KEY in .env."))
    if code == 404:
        return "Gemini model not found. Set GEMINI_MODEL in .env to a current model."
    if code == 400 and "location" in detail.lower():
        return "Gemini isn't available in your region."
    if code == 429:
        return "Gemini rate limit or quota reached. Wait a bit and try again."
    return f"Gemini error {code}: {_scrub(detail)[:160]}"


_POINT_TAG_PATTERN = re.compile(
    r"\[POINT:(\d+)\s*,\s*(\d+)(?::([^\]:]+?))?(?::screen(\d+))?\]",
    re.IGNORECASE,
)
_POINT_NONE_PATTERN = re.compile(r"\[POINT:none\]", re.IGNORECASE)


class PointingParseResult:
    def __init__(
        self,
        spoken_text: str,
        coordinate: Optional[Tuple[int, int]],
        element_label: Optional[str],
        screen_number: Optional[int],
    ):
        self.spoken_text   = spoken_text
        self.coordinate    = coordinate
        self.element_label = element_label
        self.screen_number = screen_number


class GeminiAPI:
    def __init__(self, model: str = GEMINI_MODEL):
        self.model = model
        # One keep-alive session for every turn: reuses the TCP + TLS
        # connection to Google instead of a fresh handshake per request.
        self._http = requests.Session()

    def stream_chat(
        self,
        audio_wav_bytes: Optional[bytes],
        screenshots,
        conversation_history: List[dict],
        system_prompt: str,
        on_text_chunk: Callable[[str], None],
        extra_parts: Optional[List[dict]] = None,
    ) -> Tuple[str, PointingParseResult]:
        if not is_gemini_model(self.model):
            return self._openrouter_stream_chat(
                audio_wav_bytes, screenshots, conversation_history,
                system_prompt, on_text_chunk, extra_parts,
            )

        try:
            payload = self._build_request_payload(
                audio_wav_bytes, screenshots, conversation_history, system_prompt,
                extra_parts,
            )
            full_response_text = self._stream_response(payload, on_text_chunk)
            pointing_result    = self.parse_pointing_coordinates(full_response_text)
            return full_response_text, pointing_result
        except Exception as e:
            print(f"[Gemini] Request failed: {_scrub(e)}")
            if not isinstance(e, GeminiError):
                e = GeminiError(_scrub(e)[:200])
            if not OPENROUTER_API_KEY:
                raise e
            print(f"[Gemini] Falling back to OpenRouter ({OPENROUTER_MODEL})...")
            try:
                return self._openrouter_stream_chat(
                    audio_wav_bytes, screenshots, conversation_history,
                    system_prompt, on_text_chunk, extra_parts,
                )
            except Exception as fallback_error:
                print(f"[Fallback] OpenRouter fallback failed: {fallback_error}")
                raise e

    def _openrouter_stream_chat(
        self,
        audio_wav_bytes: Optional[bytes],
        screenshots,
        conversation_history: List[dict],
        system_prompt: str,
        on_text_chunk: Callable[[str], None],
        extra_parts: Optional[List[dict]] = None,
    ) -> Tuple[str, PointingParseResult]:
        if not OPENROUTER_API_KEY:
            raise GeminiError("OPENROUTER_API_KEY is not set in .env, so this model can't be used.")

        user_text = ""
        if audio_wav_bytes:
            print("[OpenRouter] Transcribing audio command locally via Whisper...")
            try:
                from providers.whisper_provider import WhisperProvider
                wp        = WhisperProvider()
                user_text = wp.transcribe_wav(audio_wav_bytes).strip()
                if not user_text or user_text.lower() in ["you", "you.", "you!", ""]:
                    user_text = "Please briefly describe what you see on my screen in one concise sentence."
            except Exception as trans_err:
                print(f"[OpenRouter] Whisper transcription failed: {trans_err}")
                user_text = "Please briefly describe what you see on my screen in one concise sentence."
        else:
            user_text = "Please briefly describe what you see on my screen in one concise sentence."

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        for msg in conversation_history:
            messages.append({"role": msg["role"], "content": msg["content"]})

        extra_text = "\n".join(p["text"] for p in (extra_parts or []) if "text" in p)
        if extra_text:
            user_text = (user_text + "\n\n" + extra_text).strip()

        if screenshots:
            content_array = []
            if user_text:
                content_array.append({"type": "text", "text": user_text})
            for capture in screenshots:
                b64_data = base64.b64encode(capture.jpeg_bytes).decode("utf-8")
                content_array.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_data}"}}
                )
                content_array.append({"type": "text", "text": f"[Screenshot: {capture.label}]"})
            messages.append({"role": "user", "content": content_array})
        else:
            messages.append({"role": "user", "content": user_text})

        actual_model = OPENROUTER_MODEL if is_gemini_model(self.model) else self.model
        print(f"[OpenRouter] Querying model: {actual_model}")
        from openrouter import OpenRouter
        client = OpenRouter(api_key=OPENROUTER_API_KEY)

        try:
            stream = client.chat.send(model=actual_model, messages=messages, stream=True, max_tokens=2048)
        except Exception as e:
            if "image input" in str(e).lower() or "vision" in str(e).lower():
                print(f"[OpenRouter] Model rejected images: {e}. Retrying as text-only...")
                text_only_messages = []
                for msg in messages:
                    if isinstance(msg["content"], list):
                        text_parts = [p["text"] for p in msg["content"] if p["type"] == "text"]
                        text_only_messages.append({"role": msg["role"], "content": "\n".join(text_parts)})
                    else:
                        text_only_messages.append(msg)
                if text_only_messages:
                    text_only_messages[-1]["content"] += (
                        "\n\n[System Note: Screenshots captured but model does not support vision.]"
                    )
                stream = client.chat.send(
                    model=actual_model, messages=text_only_messages, stream=True, max_tokens=2048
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

        print(f"[Fallback] OpenRouter response complete ({len(accumulated_text)} chars)")
        pointing_result = self.parse_pointing_coordinates(accumulated_text)
        return accumulated_text, pointing_result

    def _build_request_payload(
        self,
        audio_wav_bytes: Optional[bytes],
        screenshots,
        conversation_history: List[dict],
        system_prompt: str,
        extra_parts: Optional[List[dict]] = None,
    ) -> dict:
        gemini_history = []
        for msg in conversation_history:
            role    = "model" if msg["role"] == "assistant" else "user"
            content = msg["content"]
            gemini_history.append({"role": role, "parts": [{"text": content}]})

        current_parts = []
        for capture in screenshots:
            b64_data = base64.b64encode(capture.jpeg_bytes).decode("utf-8")
            current_parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64_data}})
            current_parts.append({"text": capture.label})

        current_parts.extend(extra_parts or [])

        if audio_wav_bytes:
            b64_audio = base64.b64encode(audio_wav_bytes).decode("utf-8")
            current_parts.append({"inlineData": {"mimeType": "audio/wav", "data": b64_audio}})
            current_parts.append({"text": "Please listen to the attached audio command."})
        else:
            current_parts.append({"text": "Please analyze the screen."})

        contents = gemini_history + [{"role": "user", "parts": current_parts}]

        payload_size_mb = sum(len(c.jpeg_bytes) for c in screenshots) / 1_048_576
        print(
            f"[Gemini] Sending request: "
            f"~{payload_size_mb:.1f} MB images, "
            f"{len(screenshots)} screen(s), "
            f"model={self.model}"
        )

        generation_config = {
            # room for a thinking pass plus a full walkthrough, so tags at the end are never cut off.
            "maxOutputTokens": 4096,
        }
        thinking = _thinking_config(self.model)
        if thinking:
            generation_config["thinkingConfig"] = thinking

        return {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": generation_config,
        }

    def _stream_response(self, payload: dict, on_text_chunk: Callable[[str], None]) -> str:
        accumulated_text = ""

        if not WORKER_BASE_URL:
            problem = gemini_key_problem()
            if problem:
                raise GeminiError(problem)

        headers = {"Accept": "text/event-stream"}
        key = gemini_request_key()
        if key and not WORKER_BASE_URL:
            headers["x-goog-api-key"] = key

        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = self._http.post(
                    gemini_chat_url(self.model),
                    json=payload,
                    stream=True,
                    timeout=(10, 120),
                    headers=headers,
                )
            except requests.exceptions.RequestException as net_err:
                raise GeminiError("Couldn't reach Gemini. Check your internet connection.") from net_err

            if response.status_code in (429, 500, 503) and attempt < max_retries - 1:
                wait = 3 * (attempt + 1)
                print(f"[Gemini] HTTP {response.status_code}. Retrying in {wait}s "
                      f"(attempt {attempt + 1}/{max_retries})")
                response.close()
                import time
                time.sleep(wait)
                continue

            if (response.status_code == 400
                    and "thinkingConfig" in payload.get("generationConfig", {})):
                cfg = payload["generationConfig"]["thinkingConfig"]
                response.close()
                if cfg.get("thinkingLevel") == "minimal":
                    # Newer models drop "minimal"; "low" is nearly as fast (the model's
                    # own default can think for many seconds).
                    print(f"[Gemini] {self.model} has no minimal thinking; using low.")
                    _LOW_THINKING_ONLY.add(self.model)
                    payload["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "low"}
                    continue
                # This model doesn't accept our thinking setting at all: use its default.
                print(f"[Gemini] {self.model} rejected the thinking setting; using its default.")
                _NO_THINKING_CONFIG.add(self.model)
                payload["generationConfig"].pop("thinkingConfig", None)
                continue

            if response.status_code >= 400:
                reason = _explain_http_error(response)
                response.close()
                raise GeminiError(reason)
            break

        with response:
            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                if not raw_line.startswith("data: "):
                    continue

                json_str = raw_line[6:]
                if json_str.strip() in ("[DONE]", ""):
                    break

                try:
                    event = json.loads(json_str)
                except json.JSONDecodeError:
                    continue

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

    @staticmethod
    def parse_pointing_coordinates(response_text: str) -> PointingParseResult:
        if _POINT_NONE_PATTERN.search(response_text):
            spoken_text = _POINT_NONE_PATTERN.sub("", response_text).strip()
            return PointingParseResult(spoken_text=spoken_text, coordinate=None,
                                       element_label=None, screen_number=None)

        match = _POINT_TAG_PATTERN.search(response_text)
        if not match:
            return PointingParseResult(spoken_text=response_text.strip(), coordinate=None,
                                       element_label=None, screen_number=None)

        tag_start    = match.start()
        spoken_text  = response_text[:tag_start].strip()
        x            = int(match.group(1))
        y            = int(match.group(2))
        element_label = match.group(3).strip() if match.group(3) else None
        screen_number = int(match.group(4)) if match.group(4) else None

        return PointingParseResult(spoken_text=spoken_text, coordinate=(x, y),
                                   element_label=element_label, screen_number=screen_number)