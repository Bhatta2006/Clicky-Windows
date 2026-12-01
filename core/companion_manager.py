"""
companion_manager.py — Central state machine for Clicky Windows.

Stack
  Vision + hearing : Google Gemini (audio + screenshots in one request)
  Voice            : Sarvam TTS, sentence by sentence
  Fallback         : OpenRouter (+ Groq / faster-whisper transcription)

One turn
  hold Ctrl+Alt          → "listen" earcon, companion shows live bars
  let go                  → "stop" earcon, screenshot + active-app line (+ the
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
import ctypes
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
    MODEL_CHOICES,
    gemini_key_problem,
    is_gemini_model,
    load_user_settings,
    save_user_setting,
)
from core import earcons
from core.dictation_manager import DictationManager
from core.screen_capture import capture_all_monitors, exclude_window_from_capture
from core.tag_router import (RE_ANY_TAG, RE_DONE, RE_MODE, RE_NEXT, RE_SCREEN_ACTION, RE_WAITUSER, TagRouter,
                             RE_WAIT, autonomous, changes_screen_tag,
                             strip_tags)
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
        # Set to a predicate(tag) -> bool: after such a tag (opening an app,
        # pressing enter…) the rest of the reply was written about a screen the
        # model hasn't seen yet, so it is neither spoken nor run.
        self.cut_on = None
        self.cut_at: int | None = None  # length of the reply that was used

    def feed(self, accumulated: str):
        if self._cancel.is_set():
            return
        if self.cut_at is not None:
            return
        start = self._seen
        delta, self._seen = accumulated[self._seen:], len(accumulated)
        for i, ch in enumerate(delta):
            if self._ready and not self._in_tag and ch not in " \n[":
                self._ready = False
                self._flush()
            if self._in_tag:
                self._tag_buf += ch
                if ch == "]":
                    self._in_tag = False
                    closed, self._tag_buf = self._tag_buf, ""
                    self._tag_closed(closed)
                    if self.cut_on is not None and self.cut_on(closed):
                        self.cut_at = start + i + 1
                        return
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
        saved = load_user_settings().get("model")
        self._selected_model = saved if saved in {c[0] for c in MODEL_CHOICES} else GEMINI_MODEL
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
        self._tag_router.on_guide = self._on_guided
        self._user_turn = None        # UserTurn while a lesson step waits for the user
        self._step_cancel = None      # cancel event of the step that is running
        # How the current request is handled: 'do' (Clicky does it all itself, the
        # default), 'teach' (only when the user asks to be taught: waits for their
        # clicks) or 'explain'. Set by the model's [MODE:...] tag on step 1.
        self._turn_mode = None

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

        # ── Esc: stop the running request / lesson / task loop ─────────────
        self._esc = None
        try:
            from core.escape_key import EscapeKey
            self._esc = EscapeKey(self._on_escape)
            self._esc.start()
        except Exception as err:
            print(f"[Companion] Esc key unavailable: {err}")

        self._start_power_level_polling()

        problem =gemini_key_problem() if is_gemini_model(self._selected_model) else ""
        if problem:
            print(f"[Companion] WARNING: {problem}")
            self._root.after(800, lambda: self._panel.update_status(problem))
        if not self._tts.available:
            print("[Companion] WARNING: Sarvam TTS unavailable: replies will be shown, not spoken.")

        hk = self.hotkey_label()
        talk = (hk[:1].upper() + hk[1:]) if hk else "Hold Ctrl+Alt"
        if not problem:
            self._root.after(800, lambda: self._panel.update_status(f"{talk} to talk"))
        print(f"[Companion] Clicky is running on {self._selected_model}. {talk} to talk; "
              "click the orb to pick a model, right-click it for more.")

    # ── Public API (UI / tray) ────────────────────────────────────────────────

    def set_model(self, model_name: str):
        self._selected_model = model_name
        self._gemini.model = model_name
        save_user_setting("model", model_name)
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

    # ── Esc: stop everything ─────────────────────────────────────────────────

    def _is_busy(self) -> bool:
        return (self._recording or self._voice_state != "idle" or self._user_turn is not None
                or self._tag_router.actions.busy)

    def _on_escape(self):
        """Esc pressed anywhere (poller thread)."""
        if not self._is_busy():
            return  # Clicky is idle: Esc belongs to the app in front
        if self._last_action_escape():
            return  # that Escape was typed by Clicky itself ([KEY:escape])
        self._root.after(0, self.stop_everything)

    def _last_action_escape(self) -> bool:
        from core import actions
        return time.time() - getattr(actions, "last_escape_sent", 0.0) < 0.6

    def stop_everything(self, reason: str = "Stopped"):
        """End the running loop: speech, pending steps, lesson waits, queued
        actions, and a recording in progress (discarded, not sent)."""
        print("[Companion] Esc: stopping the current request")
        self._pipeline_cancel_event.set()
        self._pipeline_cancel_event = threading.Event()
        self._tts.stop_playback()
        self._click_watch.cancel()
        self._stop_user_turn()
        self._tag_router.actions.cancel()
        if self._recording:
            self._recording = False
            self._dictation.stop_recording()
            threading.Thread(target=self._whisper.stop_and_get_wav_bytes, daemon=True).start()
        earcons.play("stop")
        self._set_voice_state("idle")
        self._overlay.clear_navigation()
        self._overlay.toast(reason.lower(), good=False, ms=1400)
        self._overlay.finish_turn(600)
        self._panel.update_status(f"{reason}. Hold Ctrl+Alt to talk")

    def quit(self):
        print("[Companion] Shutting down…")
        if self._hotkey:
            self._hotkey.stop()
        if self._ptt:
            self._ptt.stop()
        if self._esc:
            self._esc.stop()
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
        self._stop_user_turn()
        self._tag_router.actions.cancel()
        self._recording = True
        self._turn_mode = None  # a new request picks its own mode
        earcons.play("listen")

        def ui():
            self._overlay.clear_navigation()
            if not self._pending_region:
                self._overlay.clear_ink()
            if SHOW_LISTENING_CURSOR:
                self._overlay.show()
            self._set_voice_state("listening")
            self._panel.update_status("Listening… let go of Ctrl+Alt when you're done")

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

    # One request can take many rounds: Clicky's own actions ("do it for me"),
    # or a guided lesson where each round is one step the USER performs.
    _MAX_TASK_STEPS = 25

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

    def _run_step(self, cancel_event, wav_bytes, region, capture_box, step: int, prior: list,
                  note: str = ""):
        """One look-and-respond round. `prior` holds the earlier replies (with
        tags) of this same request, each followed by what happened after it."""
        screenshots = capture_box.get("screenshots", [])
        self._tag_router.set_screens(screenshots)
        self._step_cancel = cancel_event
        self._stop_user_turn()
        extra_parts = self._context_parts(region, capture_box.get("app", ""))
        if capture_box.get("tasks"):
            extra_parts.append({"text": capture_box["tasks"]})

        history = self._conversation_history
        if step > 1:
            history = history[:-2] + [
                {"role": "user", "content": "[Voice request — the same audio is attached again below]"},
                {"role": "assistant", "content": "\n".join(prior)},
            ]
            if self._turn_mode == "teach":
                how = ("you are teaching (mode teach): give the next single step and end it with [GUIDE:...] "
                       "(or [WAITUSER] for typing).")
            else:
                how = ("you are doing this for the user (mode do): carry out the next actions yourself with "
                       "action tags. never wait for the user and never ask them to click.")
            extra_parts.append({"text": (
                f"step {step} of the same request. {note} the screenshots were taken just now. "
                f"first check whether the last step worked. then keep going toward the user's goal. {how} "
                "if part of the request is still left, move on to it. if everything is finished and you can see "
                "it on this screenshot, give a one or two sentence wrap-up and add [DONE]. if something went "
                "wrong, say so in a few words and correct course.")})
        self._root.after(0, self._overlay.show)

        first = {"spoken": False}

        def on_sentence_start(text, tags):
            if not first["spoken"]:
                first["spoken"] = True
                if step == 1:
                    earcons.play("reply")
                self._root.after(0, lambda: (self._set_voice_state("responding"),
                                             self._panel.update_status("Speaking…")))
            if text:
                self._root.after(0, lambda t=text: self._overlay.set_caption(t))
                self._last_sentence = text
            if tags:
                joined = " ".join(tags)
                m = RE_MODE.search(joined)
                if m:
                    self._turn_mode = m.group(1).lower()
                    print(f"[Companion] Mode: {self._turn_mode}")
                if self._turn_mode != "teach":
                    joined = autonomous(joined)  # never wait for the user unless teaching
                self._tag_router.process(joined)
                m = RE_WAITUSER.search(joined)
                if m and self._user_turn is None and not cancel_event.is_set():
                    self._start_user_turn(None, None, (m.group(1) or "").strip(), cancel_event)

        pacer = SpeechPacer(self._tts, on_sentence_start, self._tag_router.process, cancel_event)
        # Anything written after opening something / pressing enter describes a
        # screen the model hasn't seen: don't say it or do it; look again instead.
        pacer.cut_on = changes_screen_tag
        if step == 1:
            self._nudged = False

        self._tag_router.dropped_stale = False
        full_text = ""
        for attempt in (1, 2):  # a rare empty reply gets one quiet retry
            full_text, _ = self._gemini.stream_chat(
                audio_wav_bytes=wav_bytes,
                screenshots=screenshots,
                conversation_history=history,
                system_prompt=COMPANION_SYSTEM_PROMPT,
                on_text_chunk=pacer.feed,
                extra_parts=extra_parts,
            )
            if full_text.strip() or cancel_event.is_set():
                break
            print("[Companion] Empty reply from the model; asking again")
        if cancel_event.is_set():
            return
        cut_note = ""
        if pacer.cut_at is not None and pacer.cut_at < len(full_text.rstrip()):
            print(f"[Companion] Used the reply up to the screen change; dropped: {full_text[pacer.cut_at:][:80]!r}")
            full_text = full_text[:pacer.cut_at]
            cut_note = (" the rest of your last reply was not used, because it was written before you could see "
                        "the new screen. continue from this screenshot.")
        print(f"[Companion] Reply (step {step}): {full_text[:160]}…")

        spoken_text = strip_tags(full_text)
        if step == 1:
            self._remember(spoken_text, region is not None)
        elif spoken_text and self._conversation_history:
            self._conversation_history[-1]["content"] += " " + spoken_text

        m = RE_MODE.search(full_text)
        if m and self._turn_mode is None:
            self._turn_mode = m.group(1).lower()
        if self._turn_mode != "teach":
            full_text = autonomous(full_text)
        acted = bool(RE_SCREEN_ACTION.search(full_text))
        waits = bool(RE_WAITUSER.search(full_text)) or "[GUIDE:" in full_text.upper()
        again = bool(RE_NEXT.search(full_text)) or bool(RE_WAIT.search(full_text))  # waited: look again
        # [DONE] only counts once the model has SEEN the result. Written in the
        # same reply as actions (or a step for the user), it is a guess: look
        # again first. Only Esc or a verified [DONE] ends the loop.
        claimed = bool(RE_DONE.search(full_text))
        done = claimed and not acted and not waits
        room = step < self._MAX_TASK_STEPS
        history_so_far = prior + [full_text]
        verify_note = ("you wrote [DONE] in the same reply as actions, before seeing their result. check this "
                       "screenshot carefully: if the whole request really is finished, confirm in a few words "
                       "and add [DONE] with no other actions; otherwise carry on." if claimed and acted else "")
        verify_note += cut_note
        # Mid-task, a reply that neither acts, waits, nor says [DONE] would quietly
        # end the loop. In do mode, nudge the model once to carry on instead.
        nudge = (self._turn_mode != "teach" and self._turn_mode != "explain" and step > 1 and not claimed
                 and not (acted or waits or again) and not getattr(self, "_nudged", False) and room)
        if nudge:
            self._nudged = True
            print("[Companion] Reply had no next action and no [DONE]; nudging once")
            verify_note += (" your last reply had no action and no [DONE]. if the task is finished, confirm "
                            "and add [DONE]; if you are waiting for something, add [WAIT:ms]; if you need the user, "
                            "tell them and add [WAITUSER:what]; otherwise do the next actions.")
        if self._tag_router.dropped_stale:
            verify_note += (" some clicks you wrote after opening something or pressing enter were skipped, "
                            "because their positions came from the old screen. do them now on this screenshot.")

        def after_speech():
            if cancel_event.is_set():
                return
            if not done and room and waits:
                turn = self._user_turn
                if turn is None:  # the tag never ran (e.g. unknown #id): wait for any click
                    turn = self._start_user_turn(None, None, "", cancel_event)
                threading.Thread(target=self._await_user, daemon=True,
                                 args=(cancel_event, wav_bytes, step + 1, history_so_far, turn)).start()
                return
            self._stop_user_turn()
            if not done and room and (acted or again or nudge):
                threading.Thread(target=self._continue_task, daemon=True,
                                 args=(cancel_event, wav_bytes, step + 1, history_so_far, verify_note)).start()
                return
            if not done and acted and not room:
                print(f"[Companion] Stopped after {step} steps (limit)")
            self._root.after(0, lambda: (self._set_voice_state("idle"),
                                         self._panel.update_status("Done" if step > 1 or acted else "Ready"),
                                         self._overlay.finish_turn()))

        pacer.finish(on_done=after_speech)

    def _continue_task(self, cancel_event, wav_bytes, step: int, prior: list, note: str = ""):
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
            self._run_step(cancel_event, wav_bytes, None, capture_box, step=step, prior=prior, note=note)
        except Exception as err:
            self._turn_failed(err)

    # ── Guided lessons: wait for the user to do the step ─────────────────────

    def _on_guided(self, target, rect, label):
        """[GUIDE:...] ran: Clicky is pointing at the next thing the user should click."""
        cancel_event = self._step_cancel
        if cancel_event is None or cancel_event.is_set():
            return
        if rect is None:
            x, y = target
            rect = (x - 30, y - 30, x + 30, y + 30)
        self._last_point = (target, rect, label)
        self._start_user_turn(target, rect, label, cancel_event)

    def _start_user_turn(self, target, rect, label, cancel_event):
        from core.click_watch import UserTurn

        self._stop_user_turn()

        def repoint(miss: bool):
            if miss:
                earcons.play("miss")
            if target is None:
                return
            self._root.after(0, lambda: (
                miss and self._overlay.toast(f"not quite, it's {label or 'this one'}", good=False),
                self._overlay.animate_point_to(target[0], target[1], label or "here")))

        self._user_turn = UserTurn(rect, label, cancel_event, busy=lambda: self._tag_router.actions.busy,
                                   on_miss=lambda: repoint(True), on_remind=lambda: repoint(False),
                                   # a login or a choice can take a while; a lesson click is quick
                                   timeout_s=150 if rect else 300)
        return self._user_turn

    def _stop_user_turn(self):
        turn, self._user_turn = self._user_turn, None
        if turn is not None:
            turn.stop()

    def _await_user(self, cancel_event, wav_bytes, step: int, prior: list, turn):
        try:
            what = turn.label or "the highlighted spot"
            self._root.after(0, lambda: (self._set_voice_state("idle"),
                                         self._panel.update_status(
                                             f"Your turn: {what}" if turn.rect else "Your turn… I'm watching")))
            self._tag_router.actions.wait_idle(timeout=40)
            kind, pos = turn.wait()
            if cancel_event.is_set() or kind == "cancel":
                return
            if kind == "timeout":
                print("[Companion] Lesson paused: no click from the user")
                self._root.after(0, lambda: (self._panel.update_status("Paused. Talk to me to carry on"),
                                             self._overlay.finish_turn(0)))
                return
            where = self._describe_point(pos)
            note = {
                "hit": f"the user clicked {what}, as you asked.",
                "miss": f"the user clicked somewhere else{where} instead of {what}. look at what that did.",
                "click": f"the user clicked{where}.",
                "key": "the user pressed enter or tab.",
            }[kind]
            print(f"[Companion] User turn: {kind}{where}")
            if kind == "hit":
                earcons.play("yes")
                self._root.after(0, lambda: self._overlay.toast("got it!", good=True))
            # let the button come up and the app react (menus open, pages load)
            deadline = time.time() + 3
            while ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000 and time.time() < deadline:
                time.sleep(0.03)
            time.sleep(0.2)  # _continue_task adds its own settle pause
            self._continue_task(cancel_event, wav_bytes, step, prior + [f"(then {note})"], note=note)
        except Exception as err:
            self._turn_failed(err)

    def _describe_point(self, pos) -> str:
        if not pos:
            return ""
        screen = next((s for s in self._tag_router._screens if s.contains(*pos)), None)
        if screen is None:
            return ""
        nx, ny = screen.to_norm(*pos)
        return f" at {nx},{ny}"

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
