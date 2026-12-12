"""Fail-closed, local-clock reaction overlay for the LCD owner."""
from __future__ import annotations

import re
import time
import math
import threading
from typing import Any, Callable

from PIL import Image

from reactions.catalog import get_reaction
from reactions.visuals import render_frame

CATALOG_REVISION = "toto-reactions-v1"
_TOKEN = re.compile(r"^[0-9a-f]{32}:([1-9][0-9]*)$")
_KEYS = {"schema", "catalog_revision", "event_token", "reaction_id", "age_ms",
         "remaining_ms", "expression_only", "motion_enabled"}


class ReactionOverlay:
    def __init__(self, clock: Callable[[], float] = time.monotonic, *, history_capacity: int = 4096,
                 presentation: str = 'face'):
        if not callable(clock):
            raise ValueError("clock must be callable")
        if not isinstance(history_capacity, int) or isinstance(history_capacity, bool) or history_capacity < 1:
            raise ValueError("history_capacity must be positive")
        self._clock = clock
        if presentation not in ('face', 'eye_accent'):
            raise ValueError('invalid reaction presentation')
        self._presentation = presentation
        self._capacity = history_capacity
        self._seen: set[str] = set()
        self._payloads: dict[str, tuple] = {}
        self._latest: dict[str, int] = {}
        self._session: str | None = None
        self._active: tuple[dict, float, int] | None = None
        self._last_clock: float | None = None
        self._latched = False
        self._lock = threading.RLock()

    def _now(self) -> float:
        try:
            value = self._clock()
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                    not math.isfinite(value) or value < 0):
                raise ValueError
            if self._last_clock is not None and value < self._last_clock:
                self._latched = True
                raise ValueError("clock rollback")
            self._last_clock = value
            return value
        except Exception as exc:
            self._latched = True
            raise ValueError("clock unavailable") from exc

    def receive(self, envelope: dict[str, Any] | None, *, transit_ms: int = 0) -> None:
        with self._lock:
            self._receive(envelope, transit_ms)

    def _receive(self, envelope, transit_ms):
        if isinstance(transit_ms, bool) or type(transit_ms) is not int or transit_ms < 0:
            self._active = None
            raise ValueError("invalid transit_ms")
        # Sampling on every call detects a broken/rolled-back clock even while idle.
        try:
            sampled_now = self._now()
        except ValueError:
            self._active = None
            raise
        if envelope is None:
            self._active = None
            return
        try:
            if self._latched or not isinstance(envelope, dict) or set(envelope) != _KEYS:
                raise ValueError("invalid reaction envelope")
            if type(envelope["schema"]) is not int or envelope["schema"] != 1 or envelope["catalog_revision"] != CATALOG_REVISION:
                raise ValueError("invalid reaction envelope")
            if envelope["expression_only"] is not True or envelope["motion_enabled"] is not False:
                raise ValueError("invalid reaction envelope")
            token = envelope["event_token"]
            match = _TOKEN.fullmatch(token) if isinstance(token, str) else None
            if not match:
                raise ValueError("invalid event token")
            session, sequence_text = token.split(":")
            sequence = int(sequence_text)
            rid = envelope["reaction_id"]
            if not isinstance(rid, str):
                raise ValueError("invalid reaction id")
            reaction = get_reaction(rid)
            age, remaining = envelope["age_ms"], envelope["remaining_ms"]
            if (isinstance(age, bool) or type(age) is not int or age < 0 or
                    isinstance(remaining, bool) or type(remaining) is not int or remaining <= 0 or
                    age + remaining != reaction["duration_ms"]):
                raise ValueError("invalid reaction timing")
            payload = (rid, age, remaining)
            if self._session is not None and session != self._session and session in self._latest:
                self._active = None
                raise ValueError("old reaction session")
            if session in self._latest and sequence < self._latest[session]:
                raise ValueError("stale reaction event")
            if token in self._seen:
                old_rid, old_age, old_remaining = self._payloads[token]
                if rid != old_rid or age < old_age or remaining > old_remaining:
                    raise ValueError("mutated reaction event")
                self._payloads[token] = payload
                effective_remaining = remaining - transit_ms
                if effective_remaining <= 0:
                    self._active = None
                elif self._active is not None:
                    old_reaction, old_start, _ = self._active
                    expiry = min(old_start + old_reaction["duration_ms"] / 1000.0,
                                 sampled_now + effective_remaining / 1000.0)
                    self._active = (old_reaction, expiry - old_reaction["duration_ms"] / 1000.0,
                                    effective_remaining)
                return
            if session in self._latest and sequence <= self._latest[session]:
                self._active = None
                raise ValueError("stale reaction event")
            if self._session is not None and session != self._session:
                # A session is single-use: once superseded it can never revive.
                if session in self._latest:
                    raise ValueError("old reaction session")
                self._session = session
            elif self._session is None:
                self._session = session
            if len(self._seen) >= self._capacity:
                raise ValueError("reaction history capacity reached")
            now = sampled_now
            self._seen.add(token)
            self._payloads[token] = payload
            self._latest[session] = sequence
            effective_age = age + transit_ms
            effective_remaining = remaining - transit_ms
            self._active = ((reaction, now - effective_age / 1000.0, effective_remaining)
                            if effective_remaining > 0 else None)
        except ValueError:
            self._active = None
            raise
        except Exception as exc:
            self._active = None
            raise ValueError("invalid reaction envelope") from exc

    def render(self, base_image: Image.Image) -> Image.Image:
        with self._lock:
            return self._render(base_image)

    def _render(self, base_image):
        if self._latched:
            return base_image
        try:
            now = self._now()
            if self._active is None:
                return base_image
            reaction, started, remaining = self._active
            elapsed = (now - started) * 1000.0
            if elapsed < 0 or elapsed >= reaction["duration_ms"]:
                self._active = None
                return base_image
            if self._presentation == 'eye_accent':
                from reactions.eye_accents import composite
                return composite(base_image, reaction, elapsed)
            size = max(16, min(2048, int(base_image.width)))
            frame = render_frame(reaction, elapsed, size=size)
            if frame.size != base_image.size:
                frame = frame.resize(base_image.size, getattr(Image, 'Resampling', Image).LANCZOS)
            return frame.convert("RGB")
        except Exception:
            self._latched = True
            self._active = None
            return base_image
