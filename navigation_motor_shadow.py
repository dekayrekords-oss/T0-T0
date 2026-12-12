"""Hardware-free model of a future continuous motor-owner boundary.

Inputs and write outcomes are SYNTHETIC events, not permission or observations
from a real port. This class has no I/O, callbacks, live entrypoint, independent
watchdog or durable fault storage. Creating another instance is not permission
to reset the robot's persistent fault. A future owner must enforce those gates.

A complete OI Drive Direct frame records right then left signed mm/s. All
reported ACTUAL outputs remain zero. Unknown framing blocks any guessed next
opcode, including ZERO, just as the existing FramePort requires.
"""
import math
from types import MappingProxyType

from navigation_command_gate import identity
from navigation_kinematics import MAX_WHEEL_SPEED
from shadow_route_control import COMMAND_HORIZON_S

HISTORY_LIMIT = 64
MAX_SEQUENCE = 2048
MAX_CLOCK_ULP = .001
MAX_WRITE_ELAPSED = 1.
OUTCOMES = frozenset(('full', 'short', 'error', 'ambiguous'))
ZERO_FRAME = bytes((145, 0, 0, 0, 0))


def _number(value, name):
    if type(value) not in (int, float):
        raise ValueError(name + ' must be a finite non-bool number')
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise ValueError(name + ' must be finite') from None
    if not math.isfinite(result):
        raise ValueError(name + ' must be finite')
    return result


def _outcome(value):
    return type(value) is str and value in OUTCOMES


def _freeze(value):
    if type(value) is dict:
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    return value


class MotorShadowBackend:
    """One bounded, terminal MODEL session, never a hardware owner."""
    def __init__(self, *, session, history_limit=HISTORY_LIMIT):
        if not identity(session):
            raise ValueError('Invalid model session')
        if type(history_limit) is not int or not 1 <= history_limit <= HISTORY_LIMIT:
            raise ValueError('Invalid history limit')
        self._session, self._history_limit = session, history_limit
        self._state, self._reason = 'ARMED', 'Model ready; no frame proposed'
        self._history, self._record_count = [], 0
        self._last_clock = self._last_issued = self._deadline = None
        self._sequence = -1
        self._zero_attempted = self._zero_succeeded = self._framing_unknown = False
        self._zero_blocked = None
        self._owner_blocked = None

    @property
    def session(self):
        return self._session

    @property
    def state(self):
        return self._state

    @property
    def reason(self):
        return self._reason

    @property
    def history(self):
        return tuple(self._history)

    @property
    def status(self):
        return self._out(False, 'zero', self._reason)

    def _out(self, accepted, action, reason, frame=None, simulated_write=None):
        return dict(
            model_only=True, motion_authorized=False, hardware_actuator_connected=False,
            actual_output={'left_m_s': 0., 'right_m_s': 0.},
            physical_stop_confirmed=False, accepted=accepted, action=action,
            state=self._state, reason=reason, proposed_frame=frame,
            simulated_write=None if simulated_write is None else dict(simulated_write),
            simulated_zero_write_attempted=self._zero_attempted,
            simulated_zero_write_succeeded=self._zero_succeeded,
            simulated_zero_write_blocked=self._zero_blocked, framing_unknown=self._framing_unknown,
            write_authority_lost=self._owner_blocked is not None,
            history_count=len(self._history), total_records=self._record_count,
            sequence=self._sequence, command_deadline=self._deadline)

    def _record(self, frame, write):
        self._record_count += 1
        self._history.append(_freeze(dict(simulated=True, frame=frame, write=dict(write))))
        del self._history[:-self._history_limit]

    def _clock(self, value):
        now = _number(value, 'now')
        if (now < 0 or math.ulp(now) > MAX_CLOCK_ULP or
                (self._last_clock is not None and now < self._last_clock)):
            raise ValueError('Invalid or backward model clock')
        self._last_clock = now
        return now

    def _terminal(self, reason, zero_outcome='full', *, frame=None, write=None):
        if self._state != 'FAULT':
            self._state, self._reason = 'FAULT', str(reason)[:160]
            if self._owner_blocked:
                self._zero_blocked = self._owner_blocked
            elif self._framing_unknown:
                self._zero_blocked = 'framing_unknown'
            elif not _outcome(zero_outcome):
                # No valid event describes a ZERO write. Do not invent one.
                self._zero_blocked = 'invalid_simulated_zero_outcome'
            else:
                self._zero_attempted = True
                self._zero_succeeded = zero_outcome == 'full'
                self._framing_unknown = not self._zero_succeeded
                self._record(ZERO_FRAME, dict(
                    simulated=True, outcome=zero_outcome, success=self._zero_succeeded,
                    bytes_written=5 if self._zero_succeeded else None))
        return self._out(False, 'zero', self._reason, frame, write)

    def _preflight(self, now, stop_requested, owner_present, upstream_fault,
                   transport_fault, zero_outcome):
        if self._state == 'FAULT':
            return None, self._out(False, 'zero', self._reason)
        # No remaining/verified owner means no legitimate write, even STOP.
        if owner_present is not True:
            self._framing_unknown = True
            self._owner_blocked = ('ownership_lost' if owner_present is False
                                   else 'ownership_unverified')
            return None, self._terminal('Model owner absent or unverified', zero_outcome)
        # Transport faults may occur outside a modeled write; unknown is not safe.
        if transport_fault is not False:
            self._framing_unknown = True
            return None, self._terminal('Transport framing lost or unverified', zero_outcome)
        try:
            stamp = self._clock(now)
            if any(type(flag) is not bool for flag in
                   (stop_requested, owner_present, upstream_fault, transport_fault)):
                raise ValueError('Model controls require exact booleans')
            if not _outcome(zero_outcome):
                raise ValueError('Invalid simulated ZERO outcome')
            if stop_requested:
                raise ValueError('STOP requested')
            if upstream_fault:
                raise ValueError('Upstream safety fault latched')
            if self._state == 'ACTIVE' and stamp >= self._deadline:
                raise ValueError('Command deadline expired')
        except ValueError as error:
            return None, self._terminal(error, zero_outcome)
        return stamp, None

    def submit(self, candidate, *, now, stop_requested=False, owner_present=True,
               upstream_fault=False, transport_fault=False,
               write_outcome='full', write_elapsed=0.,
               zero_outcome='full'):
        """Simulate one write; default healthy flags are model assumptions ONLY.

        upstream_fault means sensor/planner safety with framing independently
        known, NEVER a serial/I/O fault. Those must set transport_fault instead.
        Neither flag reads or modifies a real persistent native robot fault.
        """
        stamp, stopped = self._preflight(
            now, stop_requested, owner_present, upstream_fault, transport_fault, zero_outcome)
        if stopped is not None:
            return stopped
        try:
            if not _outcome(write_outcome):
                raise ValueError('Invalid simulated write outcome')
            elapsed = _number(write_elapsed, 'write_elapsed')
            if not 0 <= elapsed <= MAX_WRITE_ELAPSED:
                raise ValueError('Simulated write duration outside [0, 1]')
            fields = {'session', 'sequence', 'issued_at', 'deadline', 'left_m_s', 'right_m_s'}
            if type(candidate) is not dict or set(candidate) != fields:
                raise ValueError('Invalid candidate fields')
            if type(candidate['session']) is not str or candidate['session'] != self._session:
                raise ValueError('Model session mismatch')
            sequence = candidate['sequence']
            if type(sequence) is not int or not self._sequence < sequence <= MAX_SEQUENCE:
                raise ValueError('Invalid or replayed sequence')
            issued = _number(candidate['issued_at'], 'issued_at')
            deadline = _number(candidate['deadline'], 'deadline')
            left = _number(candidate['left_m_s'], 'left_m_s')
            right = _number(candidate['right_m_s'], 'right_m_s')
            if not 0 <= issued <= stamp or (self._last_issued is not None and issued < self._last_issued):
                raise ValueError('Issued time invalid, future or backward')
            if not issued < deadline <= issued + COMMAND_HORIZON_S or stamp >= deadline:
                raise ValueError('Expired or excessive command deadline')
            if max(abs(left), abs(right)) > MAX_WHEEL_SPEED:
                raise ValueError('Model wheel speed exceeds cap')
            # Quantization reduces magnitude, but is not trajectory/clearance proof.
            frame = (bytes((145,)) + int(right * 1000).to_bytes(2, 'big', signed=True)
                     + int(left * 1000).to_bytes(2, 'big', signed=True))
        except (ValueError, TypeError, OverflowError) as error:
            return self._terminal(error, zero_outcome)

        self._sequence, self._last_issued, self._deadline = sequence, issued, deadline
        completed = stamp + elapsed
        write = dict(simulated=True, outcome=write_outcome, success=write_outcome == 'full',
                     bytes_written=5 if write_outcome == 'full' else None,
                     started_at=stamp, completed_at=completed, elapsed=elapsed)
        self._record(frame, write)
        self._last_clock = completed
        # Framing uncertainty takes precedence over expiry: never append guessed ZERO.
        if write_outcome != 'full':
            self._framing_unknown = True
            return self._terminal('Incomplete or ambiguous simulated write',
                                  zero_outcome, frame=frame, write=write)
        if completed >= deadline:
            return self._terminal('Late simulated write', zero_outcome, frame=frame, write=write)
        self._state, self._reason = 'ACTIVE', 'Simulated full write'
        action = 'settle' if frame == ZERO_FRAME else 'drive'
        if action == 'settle':
            self._reason = 'Quantized model wheels are zero; no movement predicted by this frame'
        return self._out(True, action, self._reason, frame, write)

    def tick(self, *, now, stop_requested=False, owner_present=True,
             upstream_fault=False, transport_fault=False, zero_outcome='full'):
        _, stopped = self._preflight(now, stop_requested, owner_present, upstream_fault,
                                     transport_fault, zero_outcome)
        if stopped is not None:
            return stopped
        return self._out(False, 'hold' if self._state == 'ACTIVE' else 'zero',
                         'Model tick only; actual output remains zero')

    def stop(self, reason='Explicit STOP', zero_outcome='full'):
        if type(reason) is not str or not reason:
            reason = 'Explicit STOP'
        return self._terminal(reason, zero_outcome)
