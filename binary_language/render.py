"""Deterministic, offline PCM renderer for Binary words and phrases.

Returns bytes only. Never opens audio devices or files. The amplitude ceiling
matches the existing reaction palette (0.08 full scale); that is a PCM limit,
not an acoustic loudness guarantee.
"""
from __future__ import annotations

import math
import struct

from . import lexicon, prosody

RATE = 48_000
AMPLITUDE_CEILING = 0.08
BASE_HZ = 620.0
MAX_PHRASE_WORDS = 8
MAX_PHRASE_MS = 6000
WORD_GAP_MS = 150


def _hz(semitones: float) -> float:
    return BASE_HZ * 2 ** (semitones / 12)


def _contour_at(points, t: float) -> float:
    if len(points) == 1:
        return points[0]
    pos = t * (len(points) - 1)
    i = min(int(pos), len(points) - 2)
    frac = pos - i
    frac = frac * frac * (3 - 2 * frac)  # smoothstep glide
    return points[i] + (points[i + 1] - points[i]) * frac


def plan(word_ids, emotion: str = "neutral", intensity: float = 1.0, question: bool = False) -> list[dict]:
    """Return the syllable schedule for a phrase: timing and pitch contours."""
    if isinstance(word_ids, str):
        word_ids = [word_ids]
    word_ids = list(word_ids)
    if not 1 <= len(word_ids) <= MAX_PHRASE_WORDS:
        raise ValueError("phrase must have 1-8 words")
    p = prosody.params(emotion, intensity)
    syllables = []
    for w, word_id in enumerate(word_ids):
        word = lexicon.get_word(word_id)
        for s in word["syllables"]:
            syllables.append((w, s["shape"], s["level"]))
    total = len(syllables)
    schedule, at = [], 0.0
    for n, (w, shape, level) in enumerate(syllables):
        dur_ms, contour, texture = lexicon.SHAPES[shape]
        dur = dur_ms / p["tempo"]
        progress = n / max(1, total - 1)
        base = (lexicon.LEVELS[level] + p["pitch_st"] + p["slope_st"] * progress
                + (p["swing_st"] if n % 2 else -p["swing_st"]) * 0.5)
        points = [base + c * p["contour"] for c in contour]
        last = n == total - 1
        if last:
            points[-1] += p["tail_st"] + (6 if question else 0)
        if n and syllables[n - 1][0] != w:
            at += WORD_GAP_MS / p["tempo"]
        elif n:
            at += p["gap_ms"]
        schedule.append({"start_ms": round(at, 2), "duration_ms": round(dur, 2),
                         "shape": shape, "texture": texture, "contour_st": [round(x, 3) for x in points]})
        at += dur
    if at > MAX_PHRASE_MS:
        raise ValueError("phrase too long")
    return schedule


def render_pcm16(word_ids, emotion: str = "neutral", intensity: float = 1.0,
                 question: bool = False, *, rate: int = RATE) -> bytes:
    if type(rate) is not int or rate != RATE:
        raise ValueError("rate must be 48000 Hz")
    p = prosody.params(emotion, intensity)
    schedule = plan(word_ids, emotion, intensity, question)
    length = int(math.ceil((schedule[-1]["start_ms"] + schedule[-1]["duration_ms"]) / 1000 * rate)) + 1
    out = [0.0] * length
    gain = AMPLITUDE_CEILING * min(1.0, p["gain"]) * 0.92
    for k, syl in enumerate(schedule):
        start = int(syl["start_ms"] / 1000 * rate)
        n = max(1, int(syl["duration_ms"] / 1000 * rate))
        phase = 0.0
        attack = max(1, min(n // 4, int(0.006 * rate)))
        release = max(1, min(n // 3, int(0.025 * rate)))
        seed = 0x9E3779B1 * (k + 1) & 0xFFFFFFFF
        for i in range(n):
            t = i / n
            st = _contour_at(syl["contour_st"], t)
            secs = i / rate
            if p["vibrato_hz"]:
                st += p["vibrato_st"] * math.sin(2 * math.pi * p["vibrato_hz"] * secs)
            if p["jitter"]:
                st += p["jitter"] * 0.6 * math.sin(2 * math.pi * 23 * secs + k) * math.sin(2 * math.pi * 7 * secs)
            texture = syl["texture"]
            if texture == "vibrato":
                st += 1.5 * math.sin(2 * math.pi * 14 * secs)
            elif texture == "trill":
                st += 4 if int(secs * 44) % 2 else 0
            freq = _hz(st)
            if texture == "buzz":
                freq *= 1 + 0.08 * math.sin(2 * math.pi * 30 * secs)
            phase += 2 * math.pi * freq / rate
            if texture == "noise":
                seed = (1103515245 * seed + 12345) & 0x7FFFFFFF
                sample = (seed / 0x3FFFFFFF - 1.0) * 0.7
            else:
                bright = p["bright"] + (0.35 if texture == "buzz" else 0) - (0.2 if texture == "round" else 0)
                bright = min(1.0, max(0.0, bright))
                sample = (math.sin(phase) * (1 - bright * 0.5)
                          + math.sin(2 * phase) * bright * 0.3
                          + math.sin(3 * phase) * bright * 0.2)
                if texture == "bubble":
                    sample *= 0.75 + 0.25 * math.sin(2 * math.pi * 18 * secs)
            env = min(1.0, i / attack, (n - i) / release)
            idx = start + i
            if idx < length:
                out[idx] += sample * env
    frames = bytearray()
    for v in out:
        v = max(-1.0, min(1.0, v)) * gain
        frames += struct.pack("<h", int(round(v * 32767)))
    return bytes(frames)


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    """Wrap PCM16 mono in a WAV container (pure bytes, no file I/O)."""
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    return header + b"data" + struct.pack("<I", len(pcm)) + pcm
