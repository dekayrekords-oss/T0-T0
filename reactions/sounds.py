"""Pure reaction-to-PCM sound adapter.

This module only validates descriptors and delegates synthesis to the offline
emotion palette.  It never opens devices/files or invokes playback hooks.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from audio import emotion_palette as palette

RATE = palette.RATE
MAX_AMPLITUDE = 0.08
MIN_REACTION_DURATION_MS = 1200
MAX_REACTION_DURATION_MS = 2400
MAX_START_MS = 200


def _require_reaction(reaction: Any) -> Mapping[str, Any]:
    if not isinstance(reaction, Mapping):
        raise ValueError("reaction must be a mapping")
    duration = reaction.get("duration_ms")
    if type(duration) is not int or not MIN_REACTION_DURATION_MS <= duration <= MAX_REACTION_DURATION_MS:
        raise ValueError("duration_ms must be an integer in [1200, 2400]")
    for key in ("id", "family"):
        if not isinstance(reaction.get(key), str) or not reaction[key]:
            raise ValueError(f"{key} must be a non-empty string")
    sound = reaction.get("sound")
    if not isinstance(sound, Mapping):
        raise ValueError("sound must be a mapping")
    return reaction


def sound_spec(reaction: Any) -> dict[str, Any]:
    """Return a fresh validated palette descriptor with its scheduled offset."""
    reaction = _require_reaction(reaction)
    sound = reaction["sound"]
    emotion = sound.get("emotion")
    variant = sound.get("variant")
    start_ms = sound.get("start_ms")
    if not isinstance(emotion, str) or emotion not in palette.EMOTIONS:
        raise ValueError("unknown emotion")
    if isinstance(variant, bool) or type(variant) is not int or not 0 <= variant <= 255:
        raise ValueError("variant must be an integer in [0, 255]")
    if type(start_ms) is not int or not 0 <= start_ms <= MAX_START_MS:
        raise ValueError("start_ms must be an integer in [0, 200]")
    spec = copy.deepcopy(palette.descriptor(emotion, variant))
    spec["start_ms"] = start_ms
    if start_ms + round(float(spec["max_duration_s"]) * 1000) > reaction["duration_ms"]:
        raise ValueError("sound would exceed reaction duration")
    return spec


def render_pcm16(reaction: Any) -> bytes:
    """Render mono signed-16 PCM at 48 kHz, prefixed with scheduled silence."""
    spec = sound_spec(reaction)
    audio = palette.render_pcm16(spec["emotion"], spec["variant"], rate=RATE)
    silence = b"\x00\x00" * round(spec["start_ms"] * RATE / 1000)
    return silence + audio
