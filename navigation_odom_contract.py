"""Qualified odometry boundary, NOT measurement qualification or drive authority.

A trusted, independently reviewed producer/manifest must supply the qualification.
These flags cannot prove calibration, encoder direction, uncertainty or velocity.
Current Toto's command-inferred/provisional odometry MUST NOT pass this boundary.
No firmware, device, motor or ROS access. FAULT remains latched for this instance;
a future owner must enforce durable authorized reset before reconstructing it.
Source stamps use the owner's ROS clock; expiry also uses its monotonic clock.
No public method accepts caller-supplied current time.
"""
from dataclasses import dataclass
import math
import time

MAX_AGE = .1
MIN_PUBLICATION_MARGIN = .005
MIN_VARIANCE = 1e-12
MIN_NORMALIZED_PIVOT = 1e-8
WAITING, ACTIVE, FAULT = 'WAITING', 'ACTIVE', 'FAULT'
FIELDS = frozenset(('schema', 'source_id', 'calibration_id', 'epoch', 'seq',
                    'stamp_s', 'navigation_valid', 'provisional',
                    'direction_source', 'pose', 'twist', 'pose_covariance',
                    'twist_covariance'))


@dataclass(frozen=True)
class Qualification:
    source_id: str
    calibration_id: str
    direction_verified: bool
    pose_covariance_verified: bool
    twist_verified: bool
    navigation_valid: bool
    provisional: bool = True


@dataclass(frozen=True)
class OdometrySample:
    source_id: str
    calibration_id: str
    epoch: str
    sequence: int
    stamp_s: float
    pose: tuple
    twist: tuple
    pose_covariance: tuple
    twist_covariance: tuple


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (TypeError, ValueError, OverflowError):
        return False


def identity(value):
    return (type(value) is str and 0 < len(value) <= 64 and
            all(c.isascii() and (c.isalnum() or c in '-_.') for c in value))


def approved(q):
    return (type(q) is Qualification and identity(q.source_id) and
            identity(q.calibration_id) and
            q.direction_verified is True and q.pose_covariance_verified is True and
            q.twist_verified is True and q.navigation_valid is True and
            q.provisional is False)


def covariance(values):
    """Reject zero/unknown, asymmetric, indefinite or numerically singular input.

Requires all six variances explicit and positive. Missing axes must be represented
by explicit uncertainty, not falsely certain zeroes. No covariance is invented.
"""
    if type(values) not in (list, tuple) or len(values) != 36:
        raise ValueError('Covariance must contain 36 numbers')
    if any(not finite(v) or abs(v) > 1e6 for v in values):
        raise ValueError('Invalid covariance value')
    if any(values[i*6+i] < MIN_VARIANCE for i in range(6)):
        raise ValueError('Covariance variance is numerically too small')
    if any(values[i*6+j] != values[j*6+i] for i in range(6) for j in range(i)):
        raise ValueError('Covariance must be symmetric')
    # Normalize units before conditioning checks. These are numerical bounds,
    # not claimed physical uncertainty/calibration. Preserve original values.
    normalized = [[values[i*6+j] / math.sqrt(values[i*6+i]*values[j*6+j])
                   for j in range(6)] for i in range(6)]
    # Bounded 6x6 Cholesky; no optimistic diagonal-only approximation.
    lower = [[0.] * 6 for _ in range(6)]
    for i in range(6):
        for j in range(i+1):
            residual = normalized[i][j] - math.fsum(lower[i][k]*lower[j][k] for k in range(j))
            if i == j:
                if not finite(residual) or residual < MIN_NORMALIZED_PIVOT:
                    raise ValueError('Covariance must be positive definite')
                lower[i][j] = math.sqrt(residual)
            else:
                lower[i][j] = residual / lower[j][j]
                if not finite(lower[i][j]):
                    raise ValueError('Numerically unstable covariance')
    return tuple(values)


class QualifiedOdometryGate:
    def __init__(self, qualification, monotonic_clock=time.monotonic, ros_clock=time.time):
        if not approved(qualification):
            raise ValueError('Independent nonprovisional odometry qualification required')
        self.qualification = qualification
        self._monotonic_clock, self._ros_clock = monotonic_clock, ros_clock
        self._last_mono = self._last_ros = self._received_at = None
        self._sample = None
        self.state, self.reason = WAITING, 'Waiting for qualified odometry'

    def _fault(self, reason):
        if self.state != FAULT:
            self.reason = reason
        self.state = FAULT
        return None

    def _clocks(self):
        try:
            m, r = self._monotonic_clock(), self._ros_clock()
            if (not finite(m) or not finite(r) or m < 0 or not 0 < r < 2**31 or
                    math.ulp(float(m)) > .001 or
                    (self._last_mono is not None and m < self._last_mono) or
                    (self._last_ros is not None and r < self._last_ros)):
                raise ValueError('Invalid or backward owner clock')
        except Exception:
            self._fault('Invalid or backward owner clock')
            return None
        self._last_mono, self._last_ros = m, r
        return m, r

    def _expire(self, m, r):
        if self._sample is not None and (
                m >= self._received_at + MAX_AGE or r >= self._sample.stamp_s + MAX_AGE):
            self._fault('Qualified odometry expired')

    def _status(self):
        s = self._sample
        return dict(state=self.state, navigation_valid=self.state == ACTIVE,
                    reason=self.reason, source_id=self.qualification.source_id,
                    calibration_id=self.qualification.calibration_id,
                    epoch=s.epoch if s else None, sequence=s.sequence if s else None,
                    physical_stop_confirmed=False)

    def tick(self):
        clocks = self._clocks()
        if clocks is not None and self.state != FAULT:
            self._expire(*clocks)
        return self._status()

    def fail(self, reason='Odometry source fault'):
        self._fault(reason if type(reason) is str and 0 < len(reason) <= 160 else 'Odometry source fault')
        return self._status()

    def publication_ready(self):
        """Owner-side final check, not an atomic DDS or hard realtime guarantee.

        The original source stamp MUST remain in published data. Consumers must
        independently reject stale input: scheduling/transport can still delay
        an already queued publication. A future drive owner cannot use this as
        sole physical safety or a motor-authority grant.
        """
        clocks = self._clocks()
        if clocks is None or self.state != ACTIVE:
            return False
        m, r = clocks
        self._expire(m, r)
        if self.state == FAULT:
            return False
        if min(self._received_at+MAX_AGE-m, self._sample.stamp_s+MAX_AGE-r) < MIN_PUBLICATION_MARGIN:
            self._fault('Insufficient publication time margin')
            return False
        return True

    def accept(self, record):
        clocks = self._clocks()
        if clocks is None or self.state == FAULT:
            return None
        m, r = clocks
        self._expire(m, r)  # New data cannot revive an already expired source.
        if self.state == FAULT:
            return None
        try:
            if type(record) is not dict or set(record) != FIELDS:
                raise ValueError('Incorrect odometry schema fields')
            if type(record['schema']) is not int or record['schema'] != 1:
                raise ValueError('Unsupported odometry schema')
            if (not identity(record['source_id']) or not identity(record['calibration_id']) or
                    record['source_id'] != self.qualification.source_id or
                    record['calibration_id'] != self.qualification.calibration_id):
                raise ValueError('Unqualified odometry source/calibration')
            if (record['navigation_valid'] is not True or record['provisional'] is not False or
                    type(record['direction_source']) is not str or record['direction_source'] != 'independent'):
                raise ValueError('Provisional or command-inferred odometry rejected')
            if not identity(record['epoch']):
                raise ValueError('Invalid odometry epoch')
            seq, stamp = record['seq'], record['stamp_s']
            if type(seq) is not int or not 0 <= seq < 2**63:
                raise ValueError('Invalid odometry sequence')
            if not finite(stamp) or not 0 < stamp <= r or r >= stamp + MAX_AGE:
                raise ValueError('Stale, future or invalid odometry source stamp')
            if self._sample and (record['epoch'] != self._sample.epoch or
                                 seq <= self._sample.sequence or stamp <= self._sample.stamp_s):
                raise ValueError('Odometry epoch/replay/discontinuity fault')
            pose, twist = record['pose'], record['twist']
            if any(type(v) not in (list, tuple) or len(v) != 3 or
                   not all(finite(x) for x in v) for v in (pose, twist)):
                raise ValueError('Pose and twist require three finite numbers')
            if abs(pose[0]) > 10000 or abs(pose[1]) > 10000 or abs(pose[2]) > math.pi:
                raise ValueError('Odometry pose outside bounded planar coordinates')
            if abs(twist[0]) > .5 or abs(twist[1]) > .5 or abs(twist[2]) > 3.:
                raise ValueError('Odometry twist outside candidate indoor bounds')
            sample = OdometrySample(record['source_id'], record['calibration_id'],
                                    record['epoch'], seq, stamp, tuple(pose), tuple(twist),
                                    covariance(record['pose_covariance']),
                                    covariance(record['twist_covariance']))
        except (ValueError, TypeError, KeyError, OverflowError):
            self._fault('Invalid or unqualified odometry record')
            return None
        self._sample, self._received_at = sample, m
        self.state, self.reason = ACTIVE, 'Qualified odometry live; not drive authorization'
        return sample
