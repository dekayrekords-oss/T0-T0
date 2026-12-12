"""No-I/O greeting coordinator. Proposals are NOT movement commands.

One instance per tracker session, owned by a single serialized event loop.
Track IDs must not be recycled within that session. No LLM output is accepted
as identity, sensor, consent, or controller-readiness evidence.
"""
import math
import re
import uuid

from identity_memory import clean_text


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def track_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
        raise ValueError('Invalid track id')
    return value


class Introductions:
    MAX_TRACKS = 64
    MAX_AGE = 1.0
    NAME_WINDOW = 60.0

    def __init__(self, memory):
        self.memory = memory
        self.session = uuid.uuid4().hex
        self.tracks = {}
        self.last_now = None
        self.next_prompt = 0.0
        self.pending = None
        self.halted = False
        self.quiet = False

    def _result(self, action='none', **fields):
        return dict(version=1, session_id=self.session, action=action,
                    motion_enabled=False, actuator_connected=False, **fields)

    def _cancel(self, reason):
        request = self.pending
        self.pending = None
        return self._result('cancel_approach' if request else 'none',
                            cancel_request_id=request, reason=reason)

    def stop(self):
        self.halted = True
        return self._cancel('social_session_stopped')

    def tick(self, now):
        """Host must call at least every 100ms, including without detections.

        The motion controller must also honor the proposal's own deadline; it
        must not rely on delivery of this cancellation to stop tracking a person.
        """
        if not finite(now) or now < 0 or (self.last_now is not None and now < self.last_now):
            self.halted = True
            return self._cancel('invalid_clock')
        self.last_now = now
        if self.pending and now > self.pending_until:
            return self._cancel('proposal_expired')
        return self._result()

    def lost(self, track_id):
        """A lost track never receives another approach/name reply in this session."""
        state = self.tracks.get(track_key(track_id))
        if state is not None:
            state['lost'] = True
            if state['request'] == self.pending:
                return self._cancel('target_lost')
        return self._result()

    def bind(self, track_id, identity_id):
        """Authenticated operator or separately enrolled recognizer only.

        Not called by chat/model text. Binding never enrolls biometric data.
        """
        state = self.tracks[track_key(track_id)]
        profile = next((p for p in self.memory.snapshot()['profiles'] if p['id'] == identity_id), None)
        if profile is None or profile['kind'] != state['kind'] or state['lost']:
            raise ValueError('Invalid identity binding')
        state['identity'] = identity_id
        return self._cancel('identity_bound') if state['request'] == self.pending else self._result()

    def observe(self, *, track_id, kind, distance_m, observed_at, sequence, now,
                quiet=False, stopped=False, approaches_enabled=False):
        """Monotonic capture/receipt times; distance is base-to-person in metres.

        approaches_enabled is permission to PROPOSE only. Motion owner must
        independently validate tracking, free path, localization, stop/watchdog
        and personal distance continuously. A proposal expires after 0.5s.
        """
        track_key(track_id)
        if not finite(now) or now < 0 or (self.last_now is not None and now < self.last_now):
            self.halted = True
            return self._cancel('invalid_clock')
        self.last_now = now
        if (type(quiet) is not bool or type(stopped) is not bool or type(approaches_enabled) is not bool):
            self.quiet = True
            return self._cancel('invalid_permission')
        self.quiet = quiet
        if stopped:
            return self.stop()
        if self.halted or quiet:
            return self._cancel('quiet_or_stopped')
        if (kind not in ('person', 'cat') or not finite(distance_m) or distance_m <= 0 or
                not finite(observed_at) or not 0 <= now - observed_at <= self.MAX_AGE or
                type(sequence) is not int or sequence < 0):
            return self._cancel('invalid_or_stale_observation')
        state = self.tracks.get(track_id)
        if state is None:
            if len(self.tracks) >= self.MAX_TRACKS:
                return self._cancel('track_capacity_start_new_session')
            state = dict(kind=kind, sequence=-1, stamp=-1, identity=None,
                         asked_at=None, greeted=False, lost=False, request=None,
                         proposed=False, draft=None, last_seen=now)
            self.tracks[track_id] = state
        if state['lost'] or kind != state['kind'] or sequence <= state['sequence'] or observed_at <= state['stamp']:
            return self._cancel('lost_changed_or_replayed_track')
        state.update(sequence=sequence, stamp=observed_at, last_seen=now)
        # Expired offers are never silently renewed by observing a different target.
        if self.pending and now > self.pending_until:
            return self._cancel('proposal_expired')
        if state['identity']:
            profile = next((p for p in self.memory.snapshot()['profiles']
                            if p['id'] == state['identity']), None)
            if profile is None:
                state['identity'] = None
                return self._cancel('identity_forgotten')
            if not state['greeted'] and now >= self.next_prompt:
                state['greeted'] = True
                self.next_prompt = now + 15
                return self._result('greet', name=profile['name'], kind=kind,
                                    speech_mode='binary', text='Hello, ' + profile['name'] + '!')
            return self._result()
        if kind == 'cat' or state['asked_at'] is not None:
            return self._result()
        if distance_m < 1.0:
            return self._cancel('person_too_close')
        if distance_m <= 1.8 and now >= self.next_prompt:
            cancel_id = self.pending
            self.pending = None
            state['asked_at'] = now
            self.next_prompt = now + 15
            return self._result('ask_name', track_id=track_id,
                cancel_request_id=cancel_id, speech_mode='english',
                text="Hello! I'm Toto. What would you like me to call you? No need to answer if you'd rather not.")
        if self.pending and not approaches_enabled:
            return self._cancel('approach_permission_withdrawn')
        if (self.pending is not None and state['request'] == self.pending and
                1.8 < distance_m <= 5 and approaches_enabled):
            self.pending_until = now + .5
            return self._result('refresh_approach', request_id=self.pending,
                track_id=track_id, expires_at_monotonic=self.pending_until,
                observed_at_monotonic=observed_at, observation_sequence=sequence,
                desired_standoff_m=1.5, minimum_standoff_m=1.0,
                requires_motion_controller_acceptance=True)
        if self.pending is not None and state['request'] == self.pending and distance_m > 5:
            return self._cancel('target_out_of_range')
        if (1.8 < distance_m <= 5 and approaches_enabled and not state['proposed'] and
                self.pending is None and now >= self.next_prompt):
            state['proposed'] = True
            state['request'] = uuid.uuid4().hex
            self.pending = state['request']
            self.pending_until = now + .5
            return self._result('propose_approach', request_id=self.pending,
                track_id=track_id, expires_at_monotonic=self.pending_until,
                observed_at_monotonic=observed_at, observation_sequence=sequence,
                desired_standoff_m=1.5, minimum_standoff_m=1.0,
                requires_motion_controller_acceptance=True)
        return self._result()

    def name_reply(self, track_id, name, *, now, remember=False):
        """Explicit per-person response, not a guessed scene-wide transcript.

        Creates a draft only. Caller separately obtains permission to persist.
        """
        state = self.tracks[track_key(track_id)]
        if (self.halted or self.quiet or state['lost'] or not finite(now) or
                (self.last_now is not None and now < self.last_now) or
                state['asked_at'] is None or not 0 <= now - state['asked_at'] <= self.NAME_WINDOW or
                not 0 <= now - state['last_seen'] <= self.MAX_AGE or type(remember) is not bool):
            raise ValueError('No current name conversation')
        name = clean_text(name, 60, 'name')
        state['draft'] = dict(name=name, kind='person', role='visitor',
                              consent_to_remember=remember)
        return self._result('name_draft', name=name, durable_memory_changed=False,
                            requires_confirmation=True)

    def confirm_name(self, track_id, *, now, revision):
        """Call only from an authenticated explicit consent/confirmation handler."""
        state = self.tracks[track_key(track_id)]
        draft = state['draft']
        if (self.halted or self.quiet or state['lost'] or not draft or draft['consent_to_remember'] is not True or
                not finite(now) or not 0 <= now - state['last_seen'] <= self.MAX_AGE or
                (self.last_now is not None and now < self.last_now) or
                not 0 <= now - state['asked_at'] <= self.NAME_WINDOW):
            raise ValueError('Current explicit permission to remember required')
        saved = self.memory.enroll(name=draft['name'], kind='person', role='visitor',
                                   approval='person_explicit', revision=revision)
        state['draft'] = None
        state['identity'] = saved['profiles'][-1]['id']
        return self._result('remembered', identity_id=state['identity'],
                            name=draft['name'], durable_memory_changed=True)
