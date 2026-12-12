"""Future sole-owner arbitration: intent only, no actuator or transport access.

Clocks are read only from the gate-owned injected monotonic clock, never
client, ROS or wall time. Trusted local adapters
must retain each source observation time, not freshen old data on assembly.
Authority/session names identify an ALREADY authenticated local lease; these
strings do not authenticate a caller. A future sole hardware owner must poll
tick at a bounded rate, implement zero intents and retain durable fault locks.
FAULT cannot be cleared within a gate instance. Constructing a new instance
is NOT authorized fault reset; an eventual owner must independently enforce
durable authorized reset before starting any replacement gate.
An independent motor watchdog is mandatory for owner/USB failure. Trajectory
clearance is a separate mandatory gate. Current provisional Toto cannot arm.
"""
from dataclasses import dataclass
import math
import time

MAX_LEASE_TTL = 1.0
MAX_COMMAND_LIFE = .100
MAX_SNAPSHOT_AGE = .100
MAX_SESSION_HISTORY = 64
# Candidate command-space caps, NOT calibrated physical speed/braking proof.
MAX_LINEAR, MAX_ANGULAR = .05, .30        # m/s, rad/s
MAX_LINEAR_ACCEL, MAX_ANGULAR_ACCEL = .20, 1.0  # m/s^2, rad/s^2
DISARMED, ARMED, ACTIVE, FAULT = 'DISARMED', 'ARMED', 'ACTIVE', 'FAULT'


@dataclass(frozen=True)
class SafetySnapshot:
    captured_at: float
    navigation_valid: bool
    localization_calibrated: bool
    lidar_clear: bool
    power_volts: float
    inhibit_latched: bool
    motor_watchdog_stop_verified: bool
    current_provisional: bool = True
    localization_observed_at: float = None
    lidar_observed_at: float = None
    power_observed_at: float = None
    watchdog_observed_at: float = None


@dataclass(frozen=True)
class NavigationCommand:
    authority: str
    session: str
    sequence: int
    issued_at: float
    expires_at: float
    linear_velocity: float
    angular_velocity: float


@dataclass(frozen=True)
class CommandIntent:
    # drive=new setpoint; hold=still-live setpoint; zero=immediate stop INTENT.
    action: str
    accepted: bool
    state: str
    linear_velocity: float
    angular_velocity: float
    reason: str
    physical_stop_confirmed: bool = False


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (TypeError, ValueError, OverflowError):
        return False


def identity(value):
    return (type(value) is str and 0 < len(value) <= 64 and
            all(c.isascii() and (c.isalnum() or c in '-_.') for c in value))


class NavigationCommandGate:
    def __init__(self, clock=time.monotonic):
        self._clock, self.state = clock, DISARMED
        self._authority = self._session = None
        self._lease_until = self._deadline = None
        self._armed_at = self._last_issued = None
        self._last_clock = self._last_setpoint_at = None
        self._sequence = -1
        self._linear = self._angular = 0.
        self._sessions = set()
        self._reason = 'Not armed'

    @property
    def status(self):
        return dict(state=self.state, authority=self._authority, session=self._session,
                    command_deadline=self._deadline, lease_expiry=self._lease_until,
                    sequence=self._sequence, inhibit_reason=self._reason if self.state == FAULT else None,
                    physical_stop_confirmed=False)

    def _time(self):
        try:
            n = self._clock()
            if (not finite(n) or n < 0 or math.ulp(float(n)) > .001 or
                    (self._last_clock is not None and n < self._last_clock)):
                return None
        except Exception:
            return None
        self._last_clock = n
        return n

    @staticmethod
    def _bad_snapshot(safety, now):
        if type(safety) is not SafetySnapshot:
            return 'Missing local safety snapshot'
        flags = (safety.navigation_valid, safety.localization_calibrated, safety.lidar_clear,
                 safety.inhibit_latched, safety.motor_watchdog_stop_verified, safety.current_provisional)
        if any(type(v) is not bool for v in flags):
            return 'Safety flags require exact booleans'
        for name in ('captured_at', 'localization_observed_at', 'lidar_observed_at',
                     'power_observed_at', 'watchdog_observed_at'):
            stamp = getattr(safety, name)
            if not finite(stamp) or not 0 <= stamp <= now or now-stamp > MAX_SNAPSHOT_AGE:
                return 'Stale, future or invalid ' + name
            if stamp > safety.captured_at:
                return 'Source observation is newer than assembled snapshot'
        if safety.current_provisional or not safety.navigation_valid or not safety.localization_calibrated:
            return 'Calibrated navigation-valid localization required'
        if not safety.lidar_clear:
            return 'Lidar clearance fault'
        if not finite(safety.power_volts) or not 17.3 < safety.power_volts <= 23.5:
            return 'Power outside (17.3V, 23.5V]'
        if safety.inhibit_latched:
            return 'Persistent safety inhibit'
        if not safety.motor_watchdog_stop_verified:
            return 'Independent motor watchdog/STOP not verified'
        return None

    def _intent(self, action, accepted, reason):
        v, w = (self._linear, self._angular) if action in ('drive', 'hold') else (0., 0.)
        return CommandIntent(action, accepted, self.state, v, w, reason)

    def _release(self):
        self._authority = self._session = None
        self._lease_until = self._deadline = None
        self._linear = self._angular = 0.

    def _fail(self, reason):
        if self.state != FAULT:
            self._reason = reason
        self._release()
        self.state = FAULT
        return self._intent('zero', False, self._reason)

    def _live_fault(self, safety, now):
        if now >= self._lease_until:
            return 'Lease expired'
        if self.state == ACTIVE and now >= self._deadline:
            return 'Command deadline expired'
        return self._bad_snapshot(safety, now)

    def arm(self, authority, session, lease_ttl, safety):
        n = self._time()
        if n is None:
            return self._fail('Invalid or backward owner clock')
        if self.state == FAULT:
            return self._intent('zero', False, self._reason)
        if self.state in (ARMED, ACTIVE):
            return self._fail('An owner is already armed')
        if not identity(authority) or not identity(session):
            return self._fail('Invalid authority/session identity')
        if not finite(lease_ttl) or not 0 < lease_ttl <= MAX_LEASE_TTL:
            return self._fail('Invalid lease lifetime')
        why = self._bad_snapshot(safety, n)
        if why:
            return self._fail(why)
        if session in self._sessions:
            return self._fail('Session already used')
        if len(self._sessions) >= MAX_SESSION_HISTORY:
            return self._fail('Session history exhausted; explicit owner restart required')
        self._sessions.add(session)  # Never evict and permit old-session replay.
        self._authority, self._session, self._lease_until = authority, session, n+lease_ttl
        self._armed_at = self._last_setpoint_at = self._last_issued = n
        self._sequence, self._deadline = -1, None
        self._linear = self._angular = 0.
        self.state, self._reason = ARMED, 'Armed; no command accepted'
        return self._intent('zero', False, self._reason)

    def disarm(self):
        if self._time() is None:
            return self._fail('Invalid or backward owner clock')
        self._release()
        if self.state != FAULT:
            self.state, self._reason = DISARMED, 'Explicitly disarmed'
        return self._intent('zero', False, self._reason)

    def stop(self, reason='Explicit STOP'):
        return self._fail(reason if type(reason) is str and 0 < len(reason) <= 160 else 'Explicit STOP')

    def tick(self, safety):
        n = self._time()
        if n is None:
            return self._fail('Invalid or backward owner clock')
        if self.state not in (ARMED, ACTIVE):
            return self._intent('zero', False, self._reason)
        why = self._live_fault(safety, n)
        if why:
            return self._fail(why)
        return self._intent('hold' if self.state == ACTIVE else 'zero', False, 'Lease and sources remain live')

    def renew(self, authority, session, lease_ttl, safety):
        n = self._time()
        if n is None:
            return self._fail('Invalid or backward owner clock')
        if self.state not in (ARMED, ACTIVE):
            return self._fail('Cannot renew a disarmed or faulted owner')
        why = self._live_fault(safety, n)
        if why:
            return self._fail(why)
        if (not identity(authority) or not identity(session) or
                authority != self._authority or session != self._session):
            return self._fail('Wrong authority/session')
        if not finite(lease_ttl) or not 0 < lease_ttl <= MAX_LEASE_TTL:
            return self._fail('Invalid lease lifetime')
        self._lease_until = n+lease_ttl
        if self._deadline is not None:
            self._deadline = min(self._deadline, self._lease_until)
        return self._intent('hold' if self.state == ACTIVE else 'zero', False, 'Lease renewed')

    def submit(self, command, safety):
        n = self._time()
        if n is None:
            return self._fail('Invalid or backward owner clock')
        if self.state not in (ARMED, ACTIVE):
            return self._fail('Gate is not armed')
        why = self._live_fault(safety, n)
        if why:
            return self._fail(why)
        if type(command) is not NavigationCommand:
            return self._fail('Invalid command object')
        if (not identity(command.authority) or not identity(command.session) or
                command.authority != self._authority or command.session != self._session):
            return self._fail('Wrong authority/session')
        if type(command.sequence) is not int or not 0 <= command.sequence < 2**63 or command.sequence <= self._sequence:
            return self._fail('Replay or invalid command sequence')
        values = (command.issued_at, command.expires_at, command.linear_velocity, command.angular_velocity)
        if not all(finite(v) for v in values):
            return self._fail('Invalid numeric command field')
        if not self._armed_at <= command.issued_at <= n or command.issued_at < self._last_issued:
            return self._fail('Future, pre-lease or backward command issuance')
        if (command.expires_at <= n or command.expires_at <= command.issued_at or
                command.expires_at-command.issued_at > MAX_COMMAND_LIFE):
            return self._fail('Invalid or expired command lifetime')
        if abs(command.linear_velocity) > MAX_LINEAR or abs(command.angular_velocity) > MAX_ANGULAR:
            return self._fail('Velocity exceeds candidate command limits')
        dt = n-self._last_setpoint_at
        if (abs(command.linear_velocity-self._linear) > MAX_LINEAR_ACCEL*dt or
                abs(command.angular_velocity-self._angular) > MAX_ANGULAR_ACCEL*dt):
            return self._fail('Setpoint acceleration limit exceeded')
        self._sequence, self._last_issued, self._last_setpoint_at = command.sequence, command.issued_at, n
        self._linear, self._angular = command.linear_velocity, command.angular_velocity
        self._deadline = min(command.expires_at, self._lease_until)
        self.state, self._reason = ACTIVE, 'New setpoint accepted'
        return self._intent('drive', True, self._reason)
