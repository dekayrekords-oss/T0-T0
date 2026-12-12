"""Serialized adapter for live social detections and explicit name consent.

This module has no camera, audio, network, or actuator access.  It translates
validated tracker events into bounded ``Introductions`` results for the owning
controllers to consume.
"""
try:
    from . import identity_memory as _identity_memory  # package import compatibility
    import sys
    sys.modules.setdefault("identity_memory", _identity_memory)
    from .identity_memory import clean_text
    from .social_introductions import Introductions
except ImportError:  # direct script/test execution from dashboard/
    from identity_memory import clean_text
    from social_introductions import Introductions


class SocialRuntime:
    """Single-thread/event-loop adapter; approaches remain disabled by default."""

    def __init__(self, memory, *, approaches_enabled=False):
        if type(approaches_enabled) is not bool:
            raise ValueError("approaches_enabled must be boolean")
        self.coordinator = Introductions(memory)
        self.approaches_enabled = approaches_enabled
        self._replied = set()
        self._consent = {}

    def _track(self, track_id):
        if not isinstance(track_id, str):
            raise ValueError("track_id required")
        return track_id

    def observe(self, *, track_id, kind, distance_m, observed_at, sequence, now,
                quiet=False, stopped=False):
        """Forward one fresh tracker observation; returns a proposal/action only."""
        return self.coordinator.observe(
            track_id=self._track(track_id), kind=kind, distance_m=distance_m,
            observed_at=observed_at, sequence=sequence, now=now, quiet=quiet,
            stopped=stopped, approaches_enabled=self.approaches_enabled)

    def tick(self, now):
        return self.coordinator.tick(now)

    def lost(self, track_id):
        self._replied.discard(track_id)
        self._consent.pop(track_id, None)
        return self.coordinator.lost(self._track(track_id))

    def stop(self):
        self._replied.clear()
        self._consent.clear()
        return self.coordinator.stop()

    def name_reply(self, *, track_id, name, now, addressed_track_id,
                   explicit_consent=False):
        """Capture a directed name, then ask separately for permission to remember it."""
        track_id = self._track(track_id)
        if addressed_track_id != track_id or explicit_consent is not False:
            raise ValueError("name capture must be directed and consent must be a separate turn")
        if track_id in self._replied:
            raise ValueError("name response already consumed for this track")
        draft = self.coordinator.name_reply(track_id, name, now=now, remember=False)
        self._replied.add(track_id)
        draft.update(action="ask_remember", requires_confirmation=True,
                     text="May I remember your name?")
        return draft

    def consent_reply(self, *, track_id, affirmative, now, addressed_track_id):
        """Handle a fresh, attributed yes/no answer to the remember prompt."""
        track_id = self._track(track_id)
        if addressed_track_id != track_id or type(affirmative) is not bool:
            raise ValueError("ambiguous consent attribution")
        if track_id not in self._replied or track_id in self._consent:
            raise ValueError("no pending remember prompt")
        if not affirmative:
            self._consent[track_id] = None
            return dict(action="remember_declined", durable_memory_changed=False,
                        motion_enabled=False, actuator_connected=False)
        state = self.coordinator.tracks.get(track_id)
        if not state or not state.get("draft"):
            raise ValueError("name capture unavailable")
        self.coordinator.name_reply(track_id, state["draft"]["name"], now=now, remember=True)
        self._consent[track_id] = self.coordinator.memory.snapshot()["revision"]
        return dict(action="remember_confirm_pending", durable_memory_changed=False,
                    motion_enabled=False, actuator_connected=False)

    def confirm_remember(self, *, track_id, now):
        """Persist a name only after the prior explicit consent and fresh track."""
        track_id = self._track(track_id)
        if track_id not in self._consent:
            raise ValueError("explicit consent required")
        state = self.coordinator.tracks.get(track_id)
        if not state or not state.get("draft", {}).get("consent_to_remember"):
            return dict(action="remember_declined", durable_memory_changed=False,
                        motion_enabled=False, actuator_connected=False)
        result = self.coordinator.confirm_name(
            track_id, now=now,
            revision=self._consent[track_id] if self._consent[track_id] is not None else -1)
        del self._consent[track_id]
        return result
