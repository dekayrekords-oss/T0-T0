"""Fail-closed, one-at-a-time preview scheduling. No device or playback calls.

The owning integration must supply a trusted monotonic clock. Event timestamps
must be from that same clock domain; wall-clock/sensor timestamps are not valid.
Returned sound/display instructions are advisory; body output is always blocked.
"""
from __future__ import annotations

import math

from reactions.catalog import get_reaction, model_pose

MAX_EVENT_AGE_S = 1.0


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


class ReactionCoordinator:
    def __init__(self, clock):
        if not callable(clock):
            raise ValueError("trusted clock callable required")
        self._clock = clock
        self._last_now = None
        self._clock_fault = False
        self._quiet = True
        self._visible = True
        self._fault = False
        self._active = None
        self._events = set()
        self._epoch = 0

    def _now(self):
        try:
            now = self._clock()
        except Exception:
            now = None
        if not _finite(now) or (self._last_now is not None and now < self._last_now):
            self._clock_fault = True
            self.cancel()
            return None
        self._last_now = now
        return None if self._clock_fault else now

    def cancel(self):
        self._active = None
        self._epoch += 1
        return {"cancel_display": True, "cancel_sound": True, "epoch": self._epoch,
                "motion_enabled": False, "actuator_commands": []}

    def controls(self, *, quiet: bool, visible: bool, fault: bool):
        if any(type(v) is not bool for v in (quiet, visible, fault)):
            raise ValueError("controls must be booleans")
        # Any control transition invalidates old callbacks, including unmuting.
        fault = self._fault or fault  # No clear-fault API in the expression layer.
        if (quiet, visible, fault) != (self._quiet, self._visible, self._fault):
            self.cancel()
        self._quiet, self._visible, self._fault = quiet, visible, fault
        return self.snapshot()

    def start(self, reaction_id: str, *, event_id: str, observed_at_s: float):
        now = self._now()
        if now is None or self._fault or not self._visible:
            return {"accepted": False, "reason": "suppressed", "motion_enabled": False}
        if not isinstance(event_id, str) or not 1 <= len(event_id) <= 128:
            raise ValueError("bounded event_id required")
        if not _finite(observed_at_s) or not 0 <= now - observed_at_s <= MAX_EVENT_AGE_S:
            return {"accepted": False, "reason": "stale_or_future", "motion_enabled": False}
        if event_id in self._events:
            return {"accepted": False, "reason": "duplicate", "motion_enabled": False}
        reaction = get_reaction(reaction_id)
        if len(self._events) >= 4096:
            # Do not evict replay protection and silently accept old requests.
            return {"accepted": False, "reason": "event_capacity", "motion_enabled": False}
        self._events.add(event_id)
        self.cancel()
        self._active = {"reaction": reaction, "started": now, "sound_consumed": False}
        return {"accepted": True, "epoch": self._epoch, "motion_enabled": False,
                "body_blocked": True, "actuator_commands": []}

    def snapshot(self):
        now = self._now()
        base = {"epoch": self._epoch, "quiet": self._quiet, "motion_enabled": False,
                "body_blocked": True, "actuator_commands": [], "clock_fault": self._clock_fault}
        if now is None or self._fault or not self._visible or self._active is None:
            return {**base, "active": False, "sound": None}
        active = self._active
        reaction = active["reaction"]
        elapsed = (now - active["started"]) * 1000
        if elapsed >= reaction["duration_ms"]:
            self.cancel()
            return {**base, "epoch": self._epoch, "active": False, "sound": None}
        sound = None
        if elapsed >= reaction["sound"]["start_ms"] and not active["sound_consumed"]:
            # Consume even when quiet: unmute/retries never replay old sound.
            active["sound_consumed"] = True
            if not self._quiet:
                sound = {**reaction["sound"], "start_ms": 0}  # Delay already elapsed.
        return {**base, "active": True, "reaction_id": reaction["id"],
                "elapsed_ms": elapsed, "display": dict(reaction["display"]),
                "model_pose": model_pose(reaction["id"], elapsed), "sound": sound}
