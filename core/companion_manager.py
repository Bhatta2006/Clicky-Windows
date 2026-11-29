"""
companion_manager.py — Central state machine for Clicky Windows.

Stack
  Vision + hearing : Google Gemini (audio + screenshots in one request)
  Voice            : Sarvam TTS, sentence by sentence
  Fallback         : OpenRouter (+ Groq / faster-whisper transcription)

One turn
  mic click / hotkey      → "listen" earcon, companion shows live bars
  click again             → "stop" earcon, screenshot + active-app line (+ the
                            region the user boxed, if they used "Ask about this")
  Gemini streams          → text is cut into sentences; every [TAG] is attached
                            to the sentence it belongs to
  each sentence starts    → caption card shows it, its tags run (point, ring,
                            box, click…) — so drawing keeps pace with speech
  pointed + "click …"     → watch the user's next click and say if it hit
  speech ends             → marks linger, then erase themselves

Barge-in: starting a new recording stops speech, erases the marks and cancels
the rest of the old answer.
"""

from __future__ import annotations

import base64
import threading
import time

from config import (
    CLICK_CHECK_ENABLED,
    COMPANION_SYSTEM_PROMPT,
    EARCONS_ENABLED,
    GEMINI_MODEL,
    GLOBAL_HOTKEY,
    MAX_HISTORY_EXCHANGES,
    PUSH_TO_TALK_KEYS,
    SEND_UI_ELEMENTS,
    SHOW_LISTENING_CURSOR,
    gemini_key_problem,
    is_gemini_model,
)
from core import earcons
from core.dictation_manager import DictationManager
from core.screen_capture import capture_all_monitors, exclude_window_from_capture
from core.tag_router import RE_ANY_TAG, RE_DONE, RE_SCREEN_ACTION, TagRouter, strip_tags
from providers.gemini_api import GeminiAPI
from providers.tts_client import SarvamTTSClient
from providers.whisper_provider import WhisperProvider
from ui.floating_mic import FloatingMic
from ui.overlay_window import OverlayWindow

# Optional subsystems — a missing package only disables that feature
try:
    from core.clicker import Clicker as _Clicker
except ImportError:
    _Clicker = None  # type: ignore[assignment,misc]
try:
    from core.ui_locator import UILocator as _UILocator
except ImportError:
    _UILocator = None  # type: ignore[assignment,misc]
try:
    from core.graph_renderer import GraphRenderer as _GraphRenderer
except ImportError:
    _GraphRenderer = None  # type: ignore[assignment,misc]
try:
    from core.map_router import MapRouter as _MapRouter
except ImportError:
    _MapRouter = None  # type: ignore[assignment,misc]


class _Sentence:
    __slots__ = ("text", "tags", "started")

    def __init__(self, text: str):
        self.text = text
        self.tags: list[str] = []
        self.started = False


class SpeechPacer:
    """
    Turns the streaming reply into spoken sentences, each carrying the tags
    that belong to it. A tag written right after a sentence that has not
    started playing yet joins that sentence; otherwise it joins the next one
    (or runs immediately if nothing is left to say).
    """

    _MIN_WORDS = 5
    _MAX_WORDS = 22

    def __init__(self, tts: SarvamTTSClient, on_sentence_start, run_tags, cancel_event):
        self._tts = tts
        self._on_sentence_start = on_sentence_start
        self._run_tags = run_tags
        self._cancel = cancel_event
        self._seen = 0
        self._buffer = ""
        self._tag_buf = ""
        self._in_tag = False
        self._pending_tags: list[str] = []
        self._last: _Sentence | None = None
        self._lock = threading.Lock()
        self._ready = False  # sentence complete; held until the next word so trailing tags join it
        self.sentences = 0

    def feed(self, accumulated: str):
        if self._cancel.is_set():
            return
        delta, self._seen = accumulated[self._seen:], len(accumulated)
        for ch in delta:
            if self._ready and not self._in_tag and ch not in " \n[":
                self._ready = False
                self._flush()
            if self._in_tag:
                self._tag_buf += ch
                if ch == "]":
                    self._in_tag = False
                    self._tag_closed(self._tag_buf)
                    self._tag_buf = ""
                elif ch == "\n" or len(self._tag_buf) > 400:  # not a tag after all
                    self._in_tag = False
                    self._buffer += self._tag_buf
                    self._tag_buf = ""
                continue
            if ch == "[":
                self._in_tag = True
                self._tag_buf = ch
                continue
            self._buffer += ch
            if ch in " \n" and len(self._buffer) >= 2 and not self._ready:
                words = len(self._buffer.split())
                if (self._buffer.rstrip()[-1:] in ".?!" and words >= self._MIN_WORDS) or words >= self._MAX_WORDS:
                    self._ready = True

    def _tag_closed(self, tag: str):
        if not RE_ANY_TAG.fullmatch(tag):
            self._buffer += tag
            return
        with self._lock:
            if self._buffer.strip():  # current sentence (complete or not) owns it
                self._pending_tags.append(tag)
            elif self._last is not None and not self._last.started:
                self._last.tags.append(tag)
            else:
                self._pending_tags.append(tag)

    def _flush(self, on_done=None):
        text = self._buffer.strip()
        self._buffer = ""
        with self._lock:
            sentence = _Sentence(text)
            sentence.tags, self._pending_tags = self._pending_tags, []
            self._last = sentence
        if not text and not sentence.tags and on_done is None:
            return
        self.sentences += 1

        def start(s=sentence):
            with self._lock:
                s.started = True
                tags = list(s.tags)
            if self._cancel.is_set():
                return
            self._on_sentence_start(s.text, tags)

        self._tts.enqueue_sentence(text, on_done=on_done, on_start=start)

    def finish(self, on_done):
        """Stream ended: speak what's left; on_done runs after the last sentence."""
        if self._in_tag:  # truncated tag — action tags tolerate a missing "]"
            self._tag_closed(self._tag_buf + "]")
            self._in_tag = False
        self._ready = False
        self._flush(on_done=on_done)


class CompanionManager:
    """Owns every subsystem. UI work is always scheduled with root.after()."""

    def __init__(self, root):
        self._root = root
        self._selected_model = GEMINI_MODEL
        self._conversation_history: list = []
        self._voice_state = "idle"
        self._pipeline_cancel_event = threading.Event()
        self._pending_region = None  # (rect, jpeg_bytes) from "Ask about this"
        self._recording = False
        self._last_point = None

        earcons.set_enabled(EARCONS_ENABLED)

        # ── UI ───────────────────────────────────────────────────────────────
        self._overlay = OverlayWindow(root)
        self._panel = FloatingMic(root, self)
        self._root.after(300, self._panel.show)
        exclude_window_from_capture(self._overlay._window)
        if getattr(self._panel, "_win", None) is not None:
            exclude_window_from_capture(self._panel._win)

        # ── Clients ──────────────────────────────────────────────────────────
        self._gemini = GeminiAPI(model=self._selected_model)
        self._tts = SarvamTTSClient()
        self._whisper = WhisperProvider()
        self._dictation = DictationManager(on_audio_chunk=self._on_microphone_audio_chunk)

        # ── Actions ──────────────────────────────────────────────────────────
        clicker = _Clicker() if _Clicker is not None else None
        ui_locator = _UILocator() if _UILocator is not None else None
        graph_renderer = _GraphRenderer() if _GraphRenderer is not None else None
        map_router = _MapRouter() if _MapRouter is not None else None
        self._tag_router = TagRouter(root=root, overlay=self._overlay, clicker=clicker,
                                     ui_locator=ui_locator, graph_renderer=graph_renderer,
                                     map_router=map_router)
        self._tag_router.on_point = self._on_pointed

        from core.click_watch import ClickWatch
        self._click_watch = ClickWatch(on_hit=self._on_click_hit, on_miss=self._on_click_miss)

        # ── Global shortcut (RegisterHotKey: no keyboard hook, no freezing) ──
        self._hotkey = None
        if GLOBAL_HOTKEY:
            try:
                from core.global_hotkey import GlobalHotkey
                self._hotkey = GlobalHotkey(GLOBAL_HOTKEY, on_press=lambda: self._root.after(0, self.toggle_recording))
                self._hotkey.start()
            except Exception as err:
                print(f"[Companion] Hotkey unavailable: {err}")

        # ── Ctrl+Alt: hold to talk, tap to toggle (polling, no hook) ─────────
        self._ptt = None
        if PUSH_TO_TALK_KEYS.strip().lower().replace(" ", "") == "ctrl+alt":
            try:
                from core.modifier_hotkey import ModifierHotkey
                after = lambda fn: (lambda: self._root.after(0, fn))
                self._ptt = ModifierHotkey(
                    on_hold_start=after(lambda: (not self._recording) and self.toggle_recording()),
                    on_hold_end=after(lambda: self._recording and self.toggle_recording()),
                    on_tap=after(self.toggle_recording),
                )
                self._ptt.start()
            except Exception as err:
                print(f"[Companion] Ctrl+Alt hotkey unavailable: {err}")

        self._start_power_level_polling()

        problem = gemini_key_problem() if is_gemini_model(self._selected_model) else ""
        if problem:
            print(f"[Companion] WARNING: {problem}")
            self._root.after(800, lambda: self._panel.update_status(problem))
        if not self._tts.available:
            print("[Companion] WARNING: Sarvam TTS unavailable: replies will be shown, not spoken.")

        hk = self.hotkey_label()
        hint = f" or use {hk}" if hk else ""
        if not problem:
            self._root.after(800, lambda: self._panel.update_status("Click to talk" + (f"  ·  {hk}" if hk else "")))
        print(f"[Companion] Clicky is running. Click the mic{hint} to talk; right-click it for more.")

    # ── Public API (UI / tray) ────────────────────────────────────────────────

    def set_model(self, model_name: str):
        self._selected_model = model_name
        self._gemini.model = model_name
        print(f"[Companion] Model switched to {model_name}")

    def show_panel(self):
        self._root.after(0, self._panel.show)

    def toggle_recording(self):
        """Mic click or hotkey (tkinter thread)."""
        self._panel._toggle_recording()

    def start_region_ask(self):
        """'Ask about this': box a region, then recording starts by itself."""
        if self._recording:
            return
        from ui.region_picker import RegionPicker, crop_region_jpeg

        def picked(rect):
            if rect is None:
                self._panel.update_status("Ready")
                return
            try:
                self._pending_region = (rect, crop_region_jpeg(rect))
            except Exception as err:
                print(f"[Companion] Region crop failed: {err}")
                self._pending_region = None
            l, t, r, b = rect
            from core.tag_router import _virtual_origin
            vx, vy = _virtual_origin()
            self._overlay.draw_highlight(l - vx, t - vy, r - vx, b - vy)
            self.toggle_recording()

        self._panel.update_status("Box what you want to ask about")
        RegionPicker(self._root, picked)

    def hotkey_label(self) -> str:
        keys = []
        if self._ptt:
            keys.append("hold Ctrl+Alt")
        if self._hotkey and self._hotkey.registered:
            keys.append(self._hotkey.combo)
        return " / ".join(keys)

    def set_sounds(self, on: bool):
        earcons.set_enabled(on)

    def quit(self):
        print("[Companion] Shutting down…")
        if self._hotkey:
            self._hotkey.stop()
        if self._ptt:
            self._ptt.stop()
        self._click_watch.cancel()
        self._dictation.shutdown()
        self._tts.stop_playback()
        self._pipeline_cancel_event.set()
        self._root.after(0, self._root.quit)

    # ── Recording (called from the mic widget, possibly off the Tk thread) ────

    def _on_triple_ctrl_activated(self):
        self._root.after(0, lambda: self._panel.update_status("Listening…"))

    def _on_push_to_talk_pressed(self):
        # Barge-in: cancel the old answer, its speech and its marks.
        self._pipeline_cancel_event.set()
        self._pipeline_cancel_event = threading.Event()
        self._tts.stop_playback()
        self._click_watch.cancel()
        self._tag_router.actions.cancel()
        self._recording = True
        earcons.play("listen")

        def ui():
            self._overlay.clear_navigation()
            if not self._pending_region:
                self._overlay.clear_ink()
            if SHOW_LISTENING_CURSOR:
                self._overlay.show()
            self._set_voice_state("listening")
            self._panel.update_status("Listening… click again when you're done")

        self._root.after(0, ui)
        self._whisper.start()
        self._dictation.start_recording()

    def _on_push_to_talk_released(self):
        self._dictation.stop_recording()
        self._recording = False
        earcons.play("stop")
        self._root.after(0, lambda: (self._set_voice_state("processing"),
                                     self._panel.update_status("Thinking…")))
        cancel_event = self._pipeline_cancel_event
        threading.Thread(target=self._run_ai_pipeline, args=(cancel_event,), daemon=True).start()

    # ── The turn ──────────────────────────────────────────────────────────────

    _MAX_TASK_STEPS = 6  # look-again rounds for one request (first answer + 5)

    def _run_ai_pipeline(self, cancel_event: threading.Event):
        region, self._pending_region = self._pending_region, None
        try:
            capture_box: dict = {}
            capture_thread = threading.Thread(target=self._capture_screen_context, args=(capture_box,),
                                              daemon=True)
            capture_thread.start()

            wav_bytes = self._whisper.stop_and_get_wav_bytes()
            if not wav_bytes:
                self._root.after(0, lambda: (self._set_voice_state("idle"),
                                             self._panel.update_status("I didn't hear anything"),
                                             self._overlay.finish_turn(0)))
                return

            capture_thread.join(timeout=3.0)
            if cancel_event.is_set():
                return
            self._run_step(cancel_event, wav_bytes, region, capture_box, step=1, prior=[])
        except Exception as pipeline_error:
            self._turn_failed(pipeline_error)

    def _run_step(self, cancel_event, wav_bytes, region, capture_box, step: int, prior: list):
        """One look-and-act round. `prior` holds the full replies (with tags)
        of earlier rounds of this same request."""
        screenshots = capture_box.get("screenshots", [])
        self._tag_router.set_screens(screenshots)
        extra_parts = self._context_parts(region, capture_box.get("app", ""))
        if capture_box.get("tasks"):
            extra_parts.append({"text": capture_box["tasks"]})

        history = self._conversation_history
        if step > 1:
            history = history[:-2] + [
                {"role": "user", "content": "[Voice request — the same audio is attached again below]"},
                {"role": "assistant", "content": "\n".join(prior)},
            ]
            extra_parts.append({"text": (
                f"task step {step}: these screenshots were taken after your actions above ran. "
                "check whether they worked, then continue the user's original request with the next "
                "actions. keep speech to a few words or none. add [DONE] when the request is complete "
                "or can't be completed.")})
        self._root.after(0, self._overlay.show)

        first = {"spoken": False}

        def on_sentence_start(text, tags):
            if not first["spoken"]:
                first["spoken"] = True
                if step == 1:
                    earcons.play("reply")
                self._root.after(0, lambda: (self._set_voice_state("responding"),
                                             self._panel.update_status("Speaking…" if step == 1
                                                                       else f"Working… step {step}")))
            if text:
                self._root.after(0, lambda t=text: self._overlay.set_caption(t))
                self._last_sentence = text
            if tags:
                self._tag_router.process(" ".join(tags))

        pacer = SpeechPacer(self._tts, on_sentence_start, self._tag_router.process, cancel_event)

        full_text, _ = self._gemini.stream_chat(
            audio_wav_bytes=wav_bytes,
            screenshots=screenshots,
            conversation_history=history,
            system_prompt=COMPANION_SYSTEM_PROMPT,
            on_text_chunk=pacer.feed,
            extra_parts=extra_parts,
        )
        if cancel_event.is_set():
            return
        print(f"[Companion] Reply (step {step}): {full_text[:160]}…")

        spoken_text = strip_tags(full_text)
        if step == 1:
            self._remember(spoken_text, region is not None)
        elif spoken_text and self._conversation_history:
            self._conversation_history[-1]["content"] += " " + spoken_text

        acted = bool(RE_SCREEN_ACTION.search(full_text))
        done = bool(RE_DONE.search(full_text))
        go_on = acted and not done and step < self._MAX_TASK_STEPS

        def after_speech():
            if cancel_event.is_set():
                return
            if go_on:
                threading.Thread(target=self._continue_task, daemon=True,
                                 args=(cancel_event, wav_bytes, step + 1, prior + [full_text])).start()
                return
            self._root.after(0, lambda: (self._set_voice_state("idle"),
                                         self._panel.update_status("Ready" if not acted else "Done"),
                                         self._overlay.finish_turn()))

        pacer.finish(on_done=after_speech)

    def _continue_task(self, cancel_event, wav_bytes, step: int, prior: list):
        """Wait for the queued actions to finish, let the screen settle, look again."""
        try:
            self._root.after(0, lambda: (self._set_voice_state("processing"),
                                         self._panel.update_status(f"Checking the screen… step {step}")))
            self._tag_router.actions.wait_idle(timeout=40)
            time.sleep(1.2)  # pages and apps need a moment to draw
            if cancel_event.is_set():
                return
            capture_box: dict = {}
            self._capture_screen_context(capture_box)
            if cancel_event.is_set():
                return
            self._run_step(cancel_event, wav_bytes, None, capture_box, step=step, prior=prior)
        except Exception as err:
            self._turn_failed(err)

    def _turn_failed(self, pipeline_error):
        reason = str(pipeline_error) or pipeline_error.__class__.__name__
        print(f"[Companion] Turn failed: {reason}")
        earcons.play("error")
        self._root.after(0, lambda: (self._set_voice_state("idle"),
                                     self._panel.update_status(reason[:140]),
                                     self._overlay.toast(_short(reason), good=False, ms=4500),
                                     self._overlay.finish_turn(4600)))

    def _context_parts(self, region, app_line: str) -> list:
        parts = []
        if app_line:
            parts.append({"text": app_line})
        if region:
            rect, jpeg = region
            parts.append({"inlineData": {"mimeType": "image/jpeg",
                                         "data": base64.b64encode(jpeg).decode("ascii")}})
            screen = next((s for s in self._tag_router._screens if s.contains(rect[0], rect[1])), None)
            where = ""
            if screen is not None:
                a, b = screen.to_norm(rect[0], rect[1])
                c, d = screen.to_norm(rect[2], rect[3])
                where = f" It covers {a},{b} to {c},{d} on the screen (0-1000 space)."
            parts.append({"text": "The user boxed this part of the screen while asking (zoomed crop above)."
                                  + where + " Their question is about it."})
        return parts

    def _remember(self, spoken_text: str, with_region: bool):
        self._conversation_history.append(
            {"role": "user", "content": "[Voice question" + (" about a boxed region" if with_region else "") + "]"})
        self._conversation_history.append({"role": "assistant", "content": spoken_text})
        max_messages = MAX_HISTORY_EXCHANGES * 2
        if len(self._conversation_history) > max_messages:
            self._conversation_history = self._conversation_history[-max_messages:]

    def _capture_screen_context(self, box: dict):
        try:
            from core import app_context
            box["app"] = app_context.describe()
            box["tasks"] = app_context.describe_for_tasks()
        except Exception as err:
            print(f"[Companion] App context failed: {err}")
        try:
            screenshots = capture_all_monitors()
            if screenshots and SEND_UI_ELEMENTS:
                from core.screen_capture import build_label
                from core.ui_locator import list_interactive_elements

                cursor_screen = screenshots[0]
                cursor_screen.elements = list_interactive_elements(cursor_screen)
                if cursor_screen.elements:
                    cursor_screen.label = build_label(cursor_screen, 1, len(screenshots))
            box["screenshots"] = screenshots
        except Exception as err:
            print(f"[Companion] Screen capture failed: {err}")
            box["screenshots"] = []

    # ── "Did they click it?" ──────────────────────────────────────────────────

    _last_sentence = ""

    def _on_pointed(self, target, rect, label):
        self._last_point = (target, rect, label)
        if not CLICK_CHECK_ENABLED:
            return
        from core.click_watch import asks_user_to_act
        if not asks_user_to_act(self._last_sentence):
            return
        if rect is None:
            x, y = target
            rect = (x - 28, y - 28, x + 28, y + 28)
        self._click_watch.watch(rect)

    def _on_click_hit(self):
        earcons.play("yes")
        self._root.after(0, lambda: self._overlay.toast("got it!", good=True))

    def _on_click_miss(self):
        earcons.play("miss")
        if not self._last_point:
            return
        (x, y), _rect, label = self._last_point
        self._root.after(0, lambda: (self._overlay.toast("not quite, it's this one", good=False),
                                     self._overlay.animate_point_to(x, y, label or "here")))

    # ── Misc ──────────────────────────────────────────────────────────────────

    def _set_voice_state(self, state: str, response_text: str = ""):
        self._voice_state = state
        self._overlay.set_voice_state(state, response_text)
        try:
            self._panel.set_state(state)
        except Exception:
            pass

    def _start_power_level_polling(self):
        def poll():
            if self._voice_state == "listening":
                self._overlay.set_audio_power_level(self._dictation.current_power_level)
            self._root.after(60, poll)

        self._root.after(500, poll)

    def _on_microphone_audio_chunk(self, pcm_bytes: bytes):
        self._whisper.send_audio(pcm_bytes)


def _short(reason: str) -> str:
    reason = reason.strip()
    return reason if len(reason) <= 90 else reason[:87] + "…"
