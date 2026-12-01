"""
earcons.py — Clicky's little UI sounds, synthesised at startup (no audio files).

Each earcon is a few soft, decaying sine "plinks" with a gentle pitch glide,
so they sit under the voice instead of competing with it. They play on their
own pygame channel, so they never interrupt TTS (which uses mixer.music).

    play("listen")   recording started
    play("stop")     recording stopped, thinking
    play("reply")    first words of the answer are coming
    play("pop")      a mark appears on screen
    play("yes")      the user clicked the thing Clicky pointed at
    play("miss")     the user clicked somewhere else
    play("error")    something went wrong
"""

from __future__ import annotations

import threading

import numpy as np

_RATE = 22050
_sounds: dict = {}
_enabled = True
_lock = threading.Lock()


def _tone(freq, dur, vol=0.35, glide=0.0, decay=6.0, delay=0.0):
    n = int(_RATE * dur)
    t = np.arange(n) / _RATE
    f = freq * (1.0 + glide * t / max(dur, 1e-6))
    phase = 2 * np.pi * np.cumsum(f) / _RATE
    wave = np.sin(phase) + 0.18 * np.sin(2 * phase) + 0.06 * np.sin(3 * phase)
    env = np.exp(-decay * t) * np.minimum(1.0, t / 0.006)  # 6 ms attack, no click
    out = wave * env * vol
    if delay:
        out = np.concatenate([np.zeros(int(_RATE * delay)), out])
    return out


def _mix(*parts):
    length = max(len(p) for p in parts)
    out = np.zeros(length)
    for p in parts:
        out[: len(p)] += p
    peak = max(1e-6, np.abs(out).max())
    if peak > 0.9:
        out *= 0.9 / peak
    return out


def _designs():
    return {
        "listen": _mix(_tone(660, 0.16, glide=0.04), _tone(990, 0.22, delay=0.07, vol=0.3)),
        "stop": _mix(_tone(880, 0.14, glide=-0.06), _tone(587, 0.2, delay=0.06, vol=0.28)),
        "reply": _mix(_tone(784, 0.3, vol=0.22, decay=5), _tone(1175, 0.35, delay=0.05, vol=0.14, decay=5)),
        "pop": _tone(1400, 0.09, vol=0.22, glide=-0.45, decay=22),
        "yes": _mix(_tone(784, 0.18), _tone(988, 0.18, delay=0.08), _tone(1319, 0.3, delay=0.16, vol=0.3)),
        "miss": _mix(_tone(440, 0.16, glide=-0.08), _tone(392, 0.22, delay=0.1, vol=0.3)),
        "error": _mix(_tone(330, 0.22, glide=-0.1, vol=0.3), _tone(262, 0.3, delay=0.12, vol=0.3)),
    }


def _ensure_loaded() -> bool:
    with _lock:
        if _sounds:
            return True
        try:
            import pygame

            if not pygame.mixer.get_init():
                return False
            freq, _size, channels = pygame.mixer.get_init()
            for name, wave in _designs().items():
                if freq != _RATE:
                    idx = np.linspace(0, len(wave) - 1, int(len(wave) * freq / _RATE))
                    wave = np.interp(idx, np.arange(len(wave)), wave)
                pcm = (wave * 32767).astype(np.int16)
                if channels == 2:
                    pcm = np.repeat(pcm[:, None], 2, axis=1)
                _sounds[name] = pygame.mixer.Sound(buffer=pcm.tobytes())
            return True
        except Exception as err:
            print(f"[Earcons] disabled: {err}")
            return False


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)


def is_enabled() -> bool:
    return _enabled


def forget_sounds() -> None:
    """The mixer is being reopened: these Sound objects belong to the old one
    and would crash if played. They are rebuilt on the next play()."""
    with _lock:
        _sounds.clear()


def play(name: str) -> None:
    if not _enabled:
        return
    from core.audio_device import AUDIO_LOCK

    with AUDIO_LOCK:  # never while the mixer is being reopened
        if not _ensure_loaded():
            return
        snd = _sounds.get(name)
        if snd is not None:
            try:
                snd.play()
            except Exception:
                pass
