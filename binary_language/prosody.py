"""Emotional prosody for Binary: the same word, said with different feelings.

Each emotion is a set of designed sound parameters (pitch, tempo, vibrato,
contour shape, brightness, shakiness, the shape of the ending). Applying an
emotion to a word changes how it sounds, never what it means. These are
designed expressions, not claims about felt emotion.
"""
from __future__ import annotations

import copy

# pitch_st: overall pitch shift in semitones
# tempo: >1 is faster
# vibrato_st / vibrato_hz: wobble depth and speed
# contour: multiplies each syllable's own glide (1 = as designed)
# slope_st: pitch drift across the whole word (droop < 0 < lift)
# tail_st: extra glide on the final syllable (rising = question-like)
# bright: 0 pure sine .. 1 buzzy harmonics
# jitter: random-looking (deterministic) pitch shake 0..1
# gain: loudness multiplier before the hard amplitude ceiling
# gap_ms: silence between syllables
# swing_st: alternating up/down offset per syllable (playful bounce)
EMOTIONS = {
    "neutral":      dict(pitch_st=0,  tempo=1.00, vibrato_st=0.0, vibrato_hz=0,  contour=1.0, slope_st=0,  tail_st=0,  bright=.30, jitter=0.0, gain=1.00, gap_ms=60,  swing_st=0),
    "happy":        dict(pitch_st=3,  tempo=1.15, vibrato_st=0.3, vibrato_hz=8,  contour=1.2, slope_st=1,  tail_st=2,  bright=.45, jitter=0.0, gain=1.00, gap_ms=45,  swing_st=1),
    "excited":      dict(pitch_st=5,  tempo=1.35, vibrato_st=0.5, vibrato_hz=11, contour=1.5, slope_st=2,  tail_st=4,  bright=.55, jitter=.15, gain=1.10, gap_ms=28,  swing_st=2),
    "curious":      dict(pitch_st=1,  tempo=0.95, vibrato_st=0.1, vibrato_hz=6,  contour=1.1, slope_st=1,  tail_st=5,  bright=.30, jitter=0.0, gain=0.95, gap_ms=70,  swing_st=0),
    "cheeky":       dict(pitch_st=2,  tempo=1.10, vibrato_st=0.2, vibrato_hz=7,  contour=1.3, slope_st=0,  tail_st=-3, bright=.50, jitter=0.0, gain=1.00, gap_ms=50,  swing_st=3),
    "playful":      dict(pitch_st=3,  tempo=1.20, vibrato_st=0.2, vibrato_hz=9,  contour=1.4, slope_st=0,  tail_st=3,  bright=.45, jitter=0.0, gain=1.00, gap_ms=40,  swing_st=3),
    "affectionate": dict(pitch_st=1,  tempo=0.85, vibrato_st=0.4, vibrato_hz=5,  contour=0.9, slope_st=0,  tail_st=1,  bright=.15, jitter=0.0, gain=0.85, gap_ms=80,  swing_st=0),
    "calm":         dict(pitch_st=-1, tempo=0.80, vibrato_st=0.0, vibrato_hz=0,  contour=0.7, slope_st=0,  tail_st=-1, bright=.15, jitter=0.0, gain=0.80, gap_ms=95,  swing_st=0),
    "sleepy":       dict(pitch_st=-4, tempo=0.65, vibrato_st=0.2, vibrato_hz=3,  contour=0.6, slope_st=-3, tail_st=-4, bright=.10, jitter=0.0, gain=0.70, gap_ms=140, swing_st=0),
    "sad":          dict(pitch_st=-3, tempo=0.75, vibrato_st=0.3, vibrato_hz=4,  contour=0.8, slope_st=-2, tail_st=-5, bright=.10, jitter=.05, gain=0.75, gap_ms=110, swing_st=0),
    "worried":      dict(pitch_st=1,  tempo=1.10, vibrato_st=0.8, vibrato_hz=12, contour=1.0, slope_st=0,  tail_st=2,  bright=.30, jitter=.35, gain=0.85, gap_ms=55,  swing_st=0),
    "annoyed":      dict(pitch_st=-2, tempo=1.20, vibrato_st=0.0, vibrato_hz=0,  contour=0.4, slope_st=-1, tail_st=-2, bright=.75, jitter=0.0, gain=1.00, gap_ms=25,  swing_st=0),
    "surprised":    dict(pitch_st=6,  tempo=1.25, vibrato_st=0.2, vibrato_hz=9,  contour=1.6, slope_st=-2, tail_st=6,  bright=.40, jitter=0.0, gain=1.05, gap_ms=35,  swing_st=0),
    "proud":        dict(pitch_st=0,  tempo=0.90, vibrato_st=0.2, vibrato_hz=6,  contour=1.0, slope_st=1,  tail_st=-1, bright=.45, jitter=0.0, gain=1.05, gap_ms=70,  swing_st=0),
    "nervous":      dict(pitch_st=4,  tempo=1.40, vibrato_st=1.0, vibrato_hz=16, contour=0.9, slope_st=0,  tail_st=3,  bright=.25, jitter=.55, gain=0.80, gap_ms=40,  swing_st=1),
    "mischievous":  dict(pitch_st=-1, tempo=1.00, vibrato_st=0.3, vibrato_hz=6,  contour=1.4, slope_st=2,  tail_st=-2, bright=.55, jitter=0.0, gain=0.90, gap_ms=65,  swing_st=2),
    "grateful":     dict(pitch_st=2,  tempo=0.90, vibrato_st=0.35, vibrato_hz=5, contour=1.1, slope_st=-1, tail_st=0,  bright=.25, jitter=0.0, gain=0.90, gap_ms=75,  swing_st=0),
}
NEUTRAL = EMOTIONS["neutral"]


def emotion_names() -> list[str]:
    return list(EMOTIONS)


def params(emotion: str, intensity: float = 1.0) -> dict:
    """Blend neutral toward an emotion. intensity 0 = neutral, 1 = full."""
    if emotion not in EMOTIONS:
        raise ValueError(f"unknown emotion {emotion!r}")
    if isinstance(intensity, bool) or not isinstance(intensity, (int, float)) or not 0 <= intensity <= 1:
        raise ValueError("intensity must be in [0, 1]")
    target = EMOTIONS[emotion]
    return {k: NEUTRAL[k] + (target[k] - NEUTRAL[k]) * intensity for k in NEUTRAL}


def all_emotions() -> dict:
    return copy.deepcopy(EMOTIONS)
