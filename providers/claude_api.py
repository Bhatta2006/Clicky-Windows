"""
claude_api.py — Claude vision API client with SSE streaming.

Mirrors ClaudeAPI.swift exactly:
  - Sends base64-encoded JPEG screenshots + transcript to the Cloudflare Worker /chat.
  - Streams the response via Server-Sent Events.
  - Parses [POINT:x,y:label:screenN] tags from the response.
  - Maintains conversation history across exchanges.

Point tag format (identical to Mac):
    [POINT:x,y:label:screenN]  — fly cursor to (x,y) on screen N
    [POINT:none]               — no pointing needed
"""

import base64
import json
import re
from typing import Callable, List, Optional, Tuple

import requests

from config import WORKER_CHAT_URL


# Regex to capture coordinate, label, and optional screen number from POINT tags.
# Matches: [POINT:123,456:my label:screen2]  or  [POINT:123,456:my label]
_POINT_TAG_PATTERN = re.compile(
    r"\[POINT:(\d+)\s*,\s*(\d+):([^\]:]+?)(?::screen(\d+))?\]",
    re.IGNORECASE,
)

# Matches [POINT:none] to explicitly signal no pointing
_POINT_NONE_PATTERN = re.compile(r"\[POINT:none\]", re.IGNORECASE)


class PointingParseResult:
    """
    Mirrors the PointingParseResult struct in CompanionManager.swift.

    Attributes
    ----------
    spoken_text:   Response text with the POINT tag stripped — this is what gets spoken.
    coordinate:    (x, y) in screenshot pixel space, or None.
    element_label: Short description e.g. "settings icon", or None.
    screen_number: 1-based screen index, or None to default to cursor screen.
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


class ClaudeAPI:
    """
    Claude vision API client, routing through the Cloudflare Worker proxy
    so API keys never appear in the client — matching ClaudeAPI.swift.
    """

    def __init__(self, model: str):
        self.model = model

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    def stream_chat(
        self,
        user_transcript: str,
        screenshots,  # List[ScreenCaptureResult]
        conversation_history: List[dict],
        system_prompt: str,
        on_text_chunk: Callable[[str], None],
    ) -> Tuple[str, PointingParseResult]:
        """
        Send screenshots + transcript to Claude and stream the response.

        Parameters
        ----------
        user_transcript:      The user's transcribed speech.
        screenshots:          List of ScreenCaptureResult objects from screen_capture.py.
        conversation_history: List of {"role": ..., "content": ...} dicts.
        system_prompt:        The companion system prompt.
        on_text_chunk:        Called with each text token as streaming progresses.

        Returns
        -------
        (full_response_text, PointingParseResult)
        """
        request_payload = self._build_request_payload(
            user_transcript, screenshots, conversation_history, system_prompt
        )

        full_response_text = self._stream_response(request_payload, on_text_chunk)
        pointing_result = self.parse_pointing_coordinates(full_response_text)

        return full_response_text, pointing_result

    # ──────────────────────────────────────────────────────────────────────────
    # Request building
    # ──────────────────────────────────────────────────────────────────────────

    def _build_request_payload(
        self,
        user_transcript: str,
        screenshots,
        conversation_history: List[dict],
        system_prompt: str,
    ) -> dict:
        """
        Build the Anthropic Messages API payload.
        Mirrors ClaudeAPI.swift's analyzeImageStreaming message construction.
        """
        # Build image content blocks — each screenshot gets an image block
        # followed by a text block with its label (same as Swift version)
        image_content_blocks = []
        for capture in screenshots:
            b64_image_data = base64.b64encode(capture.jpeg_bytes).decode("utf-8")
            image_content_blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": b64_image_data,
                    },
                }
            )
            image_content_blocks.append(
                {
                    "type": "text",
                    "text": capture.label,
                }
            )

        # Append the user's spoken transcript
        image_content_blocks.append(
            {
                "type": "text",
                "text": user_transcript,
            }
        )

        # Build messages array: history + current user turn
        messages = list(conversation_history) + [
            {
                "role": "user",
                "content": image_content_blocks,
            }
        ]

        payload_size_estimate = sum(len(c.jpeg_bytes) for c in screenshots)
        print(
            f"[Claude] Sending request: "
            f"~{payload_size_estimate / 1_048_576:.1f} MB images, "
            f"{len(screenshots)} screen(s)"
        )

        return {
            "model": self.model,
            "max_tokens": 1024,
            "stream": True,
            "system": system_prompt,
            "messages": messages,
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
        POST to the Worker /chat endpoint and parse the SSE stream.
        Mirrors the for-loop in ClaudeAPI.swift's analyzeImageStreaming().
        """
        accumulated_text = ""

        with requests.post(
            WORKER_CHAT_URL,
            json=payload,
            stream=True,
            timeout=(10, 120),  # (connect timeout, read timeout)
            headers={"Accept": "text/event-stream"},
        ) as response:
            response.raise_for_status()

            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue

                # SSE lines look like: "data: {...}" or "data: [DONE]"
                if not raw_line.startswith("data: "):
                    continue

                json_string = raw_line[6:]  # Strip "data: " prefix

                if json_string == "[DONE]":
                    break

                try:
                    event_payload = json.loads(json_string)
                except json.JSONDecodeError:
                    continue

                event_type = event_payload.get("type", "")

                # Only content_block_delta events with text_delta carry tokens
                if event_type == "content_block_delta":
                    delta = event_payload.get("delta", {})
                    if delta.get("type") == "text_delta":
                        text_chunk = delta.get("text", "")
                        if text_chunk:
                            accumulated_text += text_chunk
                            on_text_chunk(accumulated_text)

        return accumulated_text

    # ──────────────────────────────────────────────────────────────────────────
    # [POINT:x,y:label:screenN] tag parsing
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def parse_pointing_coordinates(response_text: str) -> PointingParseResult:
        """
        Parse a [POINT:x,y:label:screenN] or [POINT:none] tag from the end of
        Claude's response. Mirrors parsePointingCoordinates() in CompanionManager.swift.

        Returns a PointingParseResult with:
          - spoken_text: response text with the POINT tag stripped
          - coordinate:  (x, y) ints in screenshot pixel space, or None
          - element_label: short element description, or None
          - screen_number: 1-based int or None
        """
        # Check for [POINT:none] first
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

        # Strip the tag from the spoken text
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
