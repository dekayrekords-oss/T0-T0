"""Display-only native angle cache. No ROS/device/control or calibration APIs."""
import json
import math
from pathlib import Path
import uuid

SERIAL = 'A00364A06084102A'
MAX_AGE_S = 3.
AUTHORITY = dict(geometry_usable=False, navigation_valid=False, motion_authorized=False)


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def host_boot_id(path='/proc/sys/kernel/random/boot_id'):
    try:
        with Path(path).open() as source:
            boot = source.read(128).strip()
        return boot if str(uuid.UUID(boot)) == boot else None
    except (OSError, ValueError, AttributeError):
        return None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _invalid_constant(unused):
    raise ValueError('Nonfinite JSON constant')


class TiltStatus:
    """Fresh advancing readings only; a bad read erases displayed angle.

    This validates declared boot/serial/raw consistency, not publisher identity.
    A same-boot producer sequence reset remains unknown until IDs exceed the
    last accepted ID or this display cache restarts; never reset a device fault.
    """
    def __init__(self, expected_boot):
        try:
            valid = type(expected_boot) is str and str(uuid.UUID(expected_boot)) == expected_boot
        except (ValueError, AttributeError):
            valid = False
        self.expected_boot = expected_boot if valid else None
        self.last_id = 0
        self.last_source = None
        self.last_wall = self.last_monotonic = None
        self.sample = None
        self.reason = 'No fresh native angle'

    def receive(self, payload, *, now_wall, now_monotonic):
        self.sample = None  # Invalid/malformed/replayed input cannot retain success.
        self.reason = 'Native angle sample rejected'
        try:
            if (type(payload) is not str or len(payload) > 4096 or
                    not finite(now_wall) or not 0 < now_wall < 2**32 or
                    not finite(now_monotonic) or now_monotonic < 0 or
                    (self.last_wall is not None and now_wall < self.last_wall) or
                    (self.last_monotonic is not None and now_monotonic < self.last_monotonic)):
                raise ValueError('Payload or clock')
            data = json.loads(payload, object_pairs_hook=_unique_object,
                              parse_constant=_invalid_constant)
            if (type(data) is not dict or data.get('schema') != 'toto-kinect-tilt-v1' or
                    not self.expected_boot or data.get('boot_id') != self.expected_boot or
                    data.get('camera_serial') != SERIAL or data.get('valid') is not True or
                    data.get('error', 'missing') is not None or
                    data.get('read_only') is not True or
                    data.get('angle_reference_unqualified') is not True or
                    any(data.get(key) is not False for key in AUTHORITY) or
                    any(key in data and data[key] is not False for key in
                        ('floor_qualified', 'coverage_qualified', 'localization_qualified',
                         'source_binding_verified'))):
                raise ValueError('Contract or declared identity')
            angle, stamp, sequence = (data.get(k) for k in
                                      ('angle_deg', 'observed_at_unix', 'sample_id'))
            if (not finite(angle) or not -31 <= angle <= 31 or not finite(stamp) or
                    not 0 < stamp <= now_wall or not 0 <= now_wall-stamp < MAX_AGE_S or
                    type(sequence) is not int or not self.last_id < sequence <= 2**53-1 or
                    (self.last_source is not None and stamp <= self.last_source)):
                raise ValueError('Angle, sequence or source time')
            raw = data.get('raw10')
            if (type(raw) is not list or len(raw) != 10 or
                    any(type(v) is not int or not 0 <= v <= 255 for v in raw) or
                    type(data.get('status')) is not int or data['status'] != 0 or
                    data.get('at_limit') is not False or data.get('status_name') != 'stopped'):
                raise ValueError('Native stopped/raw status')
            native = raw[8] if raw[8] < 128 else raw[8]-256
            if native/2 != angle or raw[9] != 0:
                raise ValueError('Raw angle/status mismatch')
            self.sample = dict(angle_deg=angle, sample_id=sequence,
                observed_at_unix=stamp, received_wall=now_wall,
                received_monotonic=now_monotonic, source_age_at_receipt=now_wall-stamp)
            self.last_id, self.last_source = sequence, stamp
            self.last_wall, self.last_monotonic = now_wall, now_monotonic
            self.reason = 'Fresh native angle; reference unqualified'
            return True
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return False

    def snapshot(self, *, now_wall, now_monotonic):
        out = dict(fresh=False, valid=False, angle_deg=None, sample_id=None,
            status_name=None, age_s=None, source_age_s=None, read_only=True,
            angle_reference_unqualified=True, source_binding_verified=False,
            body_pitch_deg=None, base_from_optical=None, reason=self.reason,
            **AUTHORITY)
        sample = self.sample
        if sample is None:
            return out
        if (not finite(now_wall) or not finite(now_monotonic) or
                now_wall < sample['received_wall'] or
                now_monotonic < sample['received_monotonic']):
            return dict(out, reason='Display clock invalid; angle unknown')
        age = now_monotonic-sample['received_monotonic']
        source_age = max(now_wall-sample['observed_at_unix'],
                         sample['source_age_at_receipt']+age)
        if not 0 <= age < MAX_AGE_S or not 0 <= source_age < MAX_AGE_S:
            return dict(out, reason='No fresh native angle')
        return dict(out, fresh=True, valid=True, angle_deg=sample['angle_deg'],
            sample_id=sample['sample_id'], status_name='stopped',
            age_s=round(age, 4), source_age_s=round(source_age, 4))
