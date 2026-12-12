"""Deterministic, offline Binary sound descriptors and PCM renderer.

The palette is a generated sound vocabulary, not a claim about listened-to
expressions or emotional consciousness.  Importing this module has no I/O.
"""

from __future__ import annotations

import math
import struct
from typing import Dict

RATE = 48_000
AMPLITUDE_CEILING = 0.08
VARIANT_COUNT = 256
EMOTIONS = (
    "warm", "curious", "cheeky", "calm", "affectionate", "playful",
    "uncertain", "thinking", "bright", "focused", "surprised", "proud",
    "reassuring", "alert", "grateful", "mischievous",
)


def _validate(emotion: str, variant: int, rate: int = RATE) -> None:
    if not isinstance(emotion, str) or emotion not in EMOTIONS:
        raise ValueError("unknown emotion")
    if isinstance(variant, bool) or not isinstance(variant, int) or not 0 <= variant < VARIANT_COUNT:
        raise ValueError("variant must be an integer in [0, 255]")
    if type(rate) is not int or rate != RATE:
        raise ValueError("rate must be 48000 Hz")


def descriptor(emotion: str, variant: int) -> Dict[str, object]:
    """Return a stable generated descriptor for one palette entry."""
    _validate(emotion, variant)
    e = EMOTIONS.index(emotion)
    seed = e * 257 + variant
    count = 2 + ((seed >> 2) % 3)  # 2..4 notes
    notes = []
    for i in range(count):
        # Keep the vocabulary comfortably audible and away from startling tones.
        freq = 160.0 + ((seed * 73 + i * 389 + e * 17) % 1041)
        duration = 0.08 + (((seed * 31 + i * 47) % 40) / 1000.0)
        notes.append({"frequency_hz": round(freq, 3), "duration_s": round(duration, 3)})
    return {
        "emotion": emotion,
        "variant": variant,
        "notes": tuple(notes),
        "max_duration_s": round(sum(n["duration_s"] for n in notes), 3),
        "amplitude_ceiling": AMPLITUDE_CEILING,
    }


def render_pcm16(emotion: str, variant: int, *, rate: int = RATE) -> bytes:
    """Render a descriptor as bounded mono signed-16 PCM bytes."""
    _validate(emotion, variant, rate)
    spec = descriptor(emotion, variant)
    samples = []
    for note in spec["notes"]:  # type: ignore[union-attr]
        freq, duration = note["frequency_hz"], note["duration_s"]  # type: ignore[index]
        length = max(1, int(round(duration * rate)))
        attack = max(1, int(rate * 0.008))
        release = max(1, int(rate * 0.012))
        for i in range(length):
            env = min(1.0, i / attack, (length - i) / release)
            value = AMPLITUDE_CEILING * 0.75 * env * math.sin(2.0 * math.pi * freq * i / rate)
            samples.append(max(-1.0, min(1.0, value)))
    return b"".join(struct.pack("<h", int(round(v * 32767.0))) for v in samples)

