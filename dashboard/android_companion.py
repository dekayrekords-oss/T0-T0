"""RAM-only Android observation contract, NOT a phone app or pairing endpoint.

An authenticated pairing layer must mint a unique random 32+ character token,
establish the Android elapsedRealtimeNanos -> server monotonic_ns clock offset,
and obtain separate camera/IMU consent. No network, key storage, neck control,
recognition, or localization authority is provided here. Claimed sensor
calibration IDs are provenance only, never physical calibration acceptance.
"""
from dataclasses import dataclass, replace
import hashlib
import hmac
import math
import re
from types import MappingProxyType

MAX_NS = 2**63 - 1
MAX_SESSIONS = 256  # Fail closed at capacity; never evict replay tombstones.
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,128}\Z')
LABEL = re.compile(r'[A-Za-z0-9_.:/-]{1,80}\Z')


def _integer(value, low=0, high=MAX_NS):
    return type(value) is int and low <= value <= high


@dataclass(frozen=True)
class ClockCalibration:
    # server_capture_ns = android_elapsed_realtime_ns + offset_ns
    offset_ns: int
    uncertainty_ns: int
    established_ns: int
    expires_ns: int
    established: bool = True

    def valid(self):
        return (self.established is True and _integer(self.offset_ns, -MAX_NS) and
                _integer(self.uncertainty_ns, 0, 50_000_000) and
                _integer(self.established_ns) and _integer(self.expires_ns) and
                0 < self.expires_ns - self.established_ns <= 60_000_000_000)


@dataclass(frozen=True)
class SensorRecord:
    kind: str
    seq: int
    capture_ns: int  # Android elapsedRealtimeNanos; NOT server time.
    server_capture_ns: int
    received_ns: int
    uncertainty_ns: int
    age_ns: int
    metadata: object  # Immutable shallow mapping with scalar values only.
    payload: object  # Immutable bytes or mapping of numeric tuples.
    qualified: bool = False  # No independent calibration/localization acceptance.


def _label(value):
    return type(value) is str and LABEL.fullmatch(value) is not None


def _metadata(kind, value):
    if type(value) is not dict:
        return None
    common = {'device_id', 'frame_id', 'calibration_id'}
    expected = common | ({'width', 'height', 'encoding'} if kind == 'camera' else {'units'})
    if set(value) != expected or not all(_label(value[k]) for k in ('device_id', 'frame_id')):
        return None
    if value['calibration_id'] is not None and not _label(value['calibration_id']):
        return None
    if kind == 'camera':
        if (not _integer(value['width'], 1, 3840) or not _integer(value['height'], 1, 2160)
                or value['encoding'] != 'jpeg'):
            return None
    elif value['units'] != 'SI':
        return None
    return MappingProxyType(dict(value))


def _vector(value, size, bound):
    if type(value) not in (tuple, list) or len(value) != size:
        return None
    if not all(type(x) in (int, float) and abs(x) <= bound and math.isfinite(x) for x in value):
        return None
    return tuple(float(x) for x in value)


class AndroidCompanionSession:
    """Single-thread session; latest observations only, explicit epoch on reads.

    All now/received timestamps MUST be supplied by the trusted server adapter,
    not copied from an Android packet. That transport is not implemented here.
    """
    def __init__(self, *, ttl_ns=2_000_000_000, max_payload_bytes=1_000_000):
        if not _integer(ttl_ns, 1, 5_000_000_000) or not _integer(max_payload_bytes, 1, 1_000_000):
            raise ValueError('invalid observation bounds')
        self.ttl_ns, self.max_payload_bytes = ttl_ns, max_payload_bytes
        self._epoch, self._used = 0, set()
        self._digest = self._cal = self._last = None
        self._camera = self._imu = False
        self._latest, self._seq, self._capture, self._source = {}, {}, {}, {}
        self._device = None

    @property
    def epoch(self):
        return self._epoch

    def revoke(self):
        self._epoch += 1
        self._digest = self._cal = self._last = None
        self._camera = self._imu = False
        self._latest.clear()
        self._seq.clear()
        self._capture.clear()
        self._source.clear()
        self._device = None

    disconnect = revoke

    def begin(self, token, *, now_ns, camera=False, imu=False, calibration=None):
        if type(token) is not str or TOKEN.fullmatch(token) is None:
            raise ValueError('unique bounded pairing token required')
        if type(camera) is not bool or type(imu) is not bool:
            raise ValueError('explicit boolean consent required')
        if (type(calibration) is not ClockCalibration or not calibration.valid() or
                not _integer(now_ns) or not calibration.established_ns <= now_ns < calibration.expires_ns):
            raise ValueError('current explicit clock calibration required')
        digest = hashlib.sha256(token.encode('ascii')).digest()
        if digest in self._used or len(self._used) >= MAX_SESSIONS:
            raise ValueError('pairing replay or session capacity reached')
        self.revoke()
        self._digest, self._cal, self._last = digest, calibration, now_ns
        self._used.add(digest)
        self._camera, self._imu = camera, imu
        return self._epoch

    def _auth(self, token, epoch):
        if (not _integer(epoch) or epoch != self._epoch or type(token) is not str or
                TOKEN.fullmatch(token) is None or self._digest is None):
            return False
        return hmac.compare_digest(hashlib.sha256(token.encode('ascii')).digest(), self._digest)

    def _refresh(self, now_ns):
        if not _integer(now_ns):
            return False
        if self._last is not None and now_ns < self._last:
            self.revoke()
            return False
        self._last = now_ns
        if self._cal is not None and now_ns >= self._cal.expires_ns:
            self.revoke()
            return False
        for kind, record in tuple(self._latest.items()):
            age = max(0, now_ns - record.server_capture_ns + record.uncertainty_ns)
            if age >= self.ttl_ns or now_ns - record.received_ns >= self.ttl_ns:
                del self._latest[kind]
        return True

    def set_consent(self, token, *, epoch, now_ns, camera=None, imu=None):
        if (not self._auth(token, epoch) or
                any(value is not None and type(value) is not bool for value in (camera, imu)) or
                not self._refresh(now_ns)):
            return False
        new_camera = self._camera if camera is None else camera
        new_imu = self._imu if imu is None else imu
        if (new_camera, new_imu) != (self._camera, self._imu):
            self._epoch += 1  # In-flight packets from the previous consent state expire.
            self._latest.clear()
            # Preserve sequence/capture high-water marks across consent toggles.
        self._camera, self._imu = new_camera, new_imu
        return True

    def ingest(self, kind, *, token, epoch, seq, capture_ns, received_ns, payload, metadata):
        if not self._auth(token, epoch) or type(kind) is not str or kind not in ('camera', 'imu'):
            return False
        if not self._refresh(received_ns) or not (self._camera if kind == 'camera' else self._imu):
            return False
        if (not _integer(seq) or not _integer(capture_ns) or seq <= self._seq.get(kind, -1)
                or capture_ns <= self._capture.get(kind, -1)):
            return False
        calibrated = capture_ns + self._cal.offset_ns
        if not _integer(calibrated) or calibrated > received_ns + self._cal.uncertainty_ns:
            return False
        age = max(0, received_ns - calibrated + self._cal.uncertainty_ns)
        if age >= self.ttl_ns:
            return False
        clean_metadata = _metadata(kind, metadata)
        if clean_metadata is None:
            return False
        source = tuple(clean_metadata[k] for k in ('device_id', 'frame_id', 'calibration_id'))
        if ((self._device is not None and self._device != source[0]) or
                (kind in self._source and self._source[kind] != source)):
            return False  # Source/frame/calibration transitions require a new session.
        if kind == 'camera':
            if (type(payload) is not bytes or not 4 <= len(payload) <= self.max_payload_bytes
                    or not payload.startswith(b'\xff\xd8') or not payload.endswith(b'\xff\xd9')):
                return False  # Byte envelope only; actual JPEG decoding remains external.
            clean_payload = payload
        else:
            if type(payload) is not dict or set(payload) - {'accelerometer_m_s2', 'gyro_rad_s', 'orientation'}:
                return False
            accel = _vector(payload.get('accelerometer_m_s2'), 3, 200)
            gyro = _vector(payload.get('gyro_rad_s'), 3, 100)
            if accel is None or gyro is None:
                return False
            clean_payload = {'accelerometer_m_s2': accel, 'gyro_rad_s': gyro}
            if 'orientation' in payload:
                orientation = _vector(payload['orientation'], 4, 1)
                if orientation is None or not .99 <= sum(x*x for x in orientation) <= 1.01:
                    return False
                clean_payload['orientation'] = orientation  # x,y,z,w in declared frame.
            clean_payload = MappingProxyType(clean_payload)
        self._latest[kind] = SensorRecord(kind, seq, capture_ns, calibrated, received_ns,
            self._cal.uncertainty_ns, age, clean_metadata, clean_payload)
        self._seq[kind], self._capture[kind] = seq, capture_ns
        self._source[kind], self._device = source, source[0]
        return True

    def read(self, kind, *, token, epoch, now_ns):
        if (not self._auth(token, epoch) or type(kind) is not str or kind not in ('camera', 'imu')
                or not self._refresh(now_ns)):
            return None
        record = self._latest.get(kind)
        return None if record is None else replace(record,
            age_ns=max(0, now_ns - record.server_capture_ns + record.uncertainty_ns))

    def status(self, *, now_ns):
        fresh = self._refresh(now_ns)
        return {'epoch': self._epoch, 'active': fresh and self._digest is not None,
                'camera_consent': self._camera, 'imu_consent': self._imu,
                'available': tuple(sorted(self._latest)) if fresh else (),
                'localization_authority': False}
