"""Thread-safe, metadata-only publication of an active reaction."""
from __future__ import annotations

import math
import secrets
import threading
import time

from reactions.events import EVENT_FAMILIES, reaction_for_event
from reactions.catalog import get_reaction


class ReactionPublication:
    """Publish one expression at a time without forwarding presentation data."""

    def __init__(self, clock=time.monotonic, session_token=None):
        if not callable(clock):
            raise ValueError("clock must be callable")
        if session_token is None:
            session_token = secrets.token_hex(16)
        if (not isinstance(session_token, str) or len(session_token) != 32 or
                any(c not in "0123456789abcdef" for c in session_token)):
            raise ValueError("session_token must be 32 lowercase hex characters")
        self._clock = clock
        self._session = session_token
        self._lock = threading.RLock()
        self._last_id = 0
        self._active = None
        self._fault = False
        self._last_clock = None

    @staticmethod
    def _event_id(value):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("event_id must be a positive exact int")

    def _now(self):
        try:
            now = self._clock()
            if (isinstance(now, bool) or not isinstance(now, (int, float)) or
                    not math.isfinite(now) or now < 0):
                raise ValueError('invalid clock')
        except Exception:
            self._fault = True
            return None
        if self._last_clock is not None and now < self._last_clock:
            self._fault = True
            return None
        self._last_clock = now
        return now

    def publish(self, event: str, event_id: int):
        with self._lock:
            if not isinstance(event, str) or event not in EVENT_FAMILIES:
                raise ValueError("unknown character event")
            self._event_id(event_id)
            reaction = reaction_for_event(event, str(event_id))
            return self._publish_reaction_locked(reaction, event_id)

    def publish_reaction(self, reaction_id: str, event_id: int):
        """Publish one exact authored reaction ID through the same event lease.

        This is a presentation-only seam for a trusted local conversation host:
        the ID is resolved against the canonical catalog and the public envelope
        remains metadata-only.  No model text, sound bytes, pose, or actuator
        data is accepted or forwarded.
        """
        with self._lock:
            if not isinstance(reaction_id, str):
                raise ValueError("reaction_id must be a canonical string")
            reaction = get_reaction(reaction_id)  # exact validation even on replay
            self._event_id(event_id)
            return self._publish_reaction_locked(reaction, event_id)

    def _publish_reaction_locked(self, reaction, event_id):
        """Commit a resolved canonical reaction while holding ``_lock``."""
        if self._fault or event_id <= self._last_id:
            return False
        now = self._now()
        if now is None:
            return False
        self._last_id = event_id
        self._active = (event_id, now, reaction["id"], reaction["duration_ms"])
        return True

    def cancel(self, event_id: int):
        with self._lock:
            self._event_id(event_id)
            if event_id > self._last_id:
                self._last_id = event_id
                self._active = None
                return True
            if self._active is not None and self._active[0] == event_id:
                self._active = None
                return True
            return False

    def snapshot(self):
        with self._lock:
            if self._fault:
                return None
            now = self._now()
            if now is None:
                return None
            if self._active is None:
                return None
            event_id, started, reaction_id, duration = self._active
            elapsed = now - started
            if elapsed < 0:
                self._fault = True
                return None
            age = int(elapsed * 1000)
            if age >= duration:
                self._active = None
                return None
            remaining = duration - age
            return {"schema": 1, "catalog_revision": "toto-reactions-v1",
                    "event_token": f"{self._session}:{event_id}",
                    "reaction_id": reaction_id, "age_ms": age,
                    "remaining_ms": remaining, "expression_only": True,
                    "motion_enabled": False}
