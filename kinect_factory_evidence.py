"""Pure, bounded parser for configured-claim Kinect factory metadata.

No hardware, ROS, serial, network or actuator interfaces. A matching serial,
session, stamp and hash is a consistency check, not source authentication.
Factory zero-plane readback does not supply a measured mount/accuracy bound.
"""
import json
import time

from kinect_metric_projection import finite, canonical_uuid, sha, MODE
from kinect_depth_evidence import FRAME, MAX_AGE_S

SCHEMA = 'toto-kinect-factory-evidence-v1'
MAX_JSON_BYTES = 8192
MAX_SEQUENCE = 2**53 - 1
FIELDS = frozenset(('schema', 'serial', 'boot', 'session', 'driver_sha256',
    'driver_hash_kind', 'depth_mode', 'frame_id', 'width', 'height', 'stamp',
    'sequence', 'model', 'base_from_optical', 'accuracy_bound_m',
    'source_binding_verified', 'geometry_usable', 'coverage_qualified',
    'navigation_valid', 'motion_authorized'))
PINS = frozenset(('serial', 'boot', 'session', 'driver_sha256'))


def _keys(obj, keys):
    return type(obj) is dict and len(obj) == len(keys) and set(obj) == keys


def _serial(value):
    return (type(value) is str and 1 <= len(value) <= 64 and
            all(c in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in value))


def _stamp(value):
    return (_keys(value, {'sec', 'nanosec'}) and type(value['sec']) is int and
            0 < value['sec'] <= 2**31 - 1 and type(value['nanosec']) is int and
            0 <= value['nanosec'] < 1_000_000_000)


def _pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError('Duplicate JSON key')
        out[key] = value
    return out


def _constant(_):
    raise ValueError('Nonfinite JSON constant')


def assess_factory_evidence(raw, *, expected, depth_stamp, receipt_age_s,
                            source_age_s, after_sequence=0, clock=time.monotonic):
    """Validate one matching depth-frame claim, never qualify physical geometry.

    Caller supplies externally pinned expectations, trusted ages/clock and the
    corresponding Image stamp. after_sequence is caller-held replay state; this
    function itself does not persist a sequence or authenticate ROS publishers.
    Invalid evidence returns no model. All authority flags remain false.
    """
    out = dict(factory_contract_valid=False, model=None, source_claims=None,
               stamp=None, sequence=None, source_binding_verified=False,
               geometry_usable=False, coverage_qualified=False,
               navigation_valid=False, motion_authorized=False,
               reason='Factory metadata missing, malformed, mismatched or stale')
    try:
        started = clock()
        if not finite(started) or not 0 <= started <= 1e15:
            raise ValueError('Clock unavailable')
        if not _keys(expected, PINS):
            raise ValueError('Explicit source pins required')
        expected = dict(expected)
        if (not _serial(expected['serial']) or not canonical_uuid(expected['boot']) or
                not canonical_uuid(expected['session']) or not sha(expected['driver_sha256'])):
            raise ValueError('Invalid source pins')
        if not _stamp(depth_stamp):
            raise ValueError('Matching Image stamp required')
        depth_stamp = dict(depth_stamp)
        if (type(after_sequence) is not int or not 0 <= after_sequence <= MAX_SEQUENCE or
                any(not finite(v) or not 0 <= v <= MAX_AGE_S for v in (receipt_age_s, source_age_s))):
            raise ValueError('Sequence/age invalid')
        if type(raw) not in (str, bytes, bytearray) or not 1 <= len(raw) <= MAX_JSON_BYTES:
            raise ValueError('Bounded JSON required')
        raw = raw.encode('utf8') if type(raw) is str else bytes(raw)
        if len(raw) > MAX_JSON_BYTES:
            raise ValueError('UTF8 exceeds bound')
        obj = json.loads(raw.decode('utf8'), object_pairs_hook=_pairs, parse_constant=_constant)
        if (not _keys(obj, FIELDS) or obj['schema'] != SCHEMA or
                any(type(obj[k]) is not str or obj[k] != expected[k] for k in PINS) or
                obj['driver_hash_kind'] != 'configured_pin_only' or
                obj['depth_mode'] != MODE or obj['frame_id'] != FRAME or
                type(obj['width']) is not int or obj['width'] != 640 or
                type(obj['height']) is not int or obj['height'] != 480 or
                not _stamp(obj['stamp']) or obj['stamp'] != depth_stamp):
            raise ValueError('Schema/source/frame mismatch')
        if any(obj[k] is not False for k in ('source_binding_verified', 'geometry_usable',
                    'coverage_qualified', 'navigation_valid', 'motion_authorized')):
            raise ValueError('Factory data cannot assert authority')
        if (obj['base_from_optical'] is not None or obj['accuracy_bound_m'] is not None or
                type(obj['sequence']) is not int or not after_sequence < obj['sequence'] <= MAX_SEQUENCE):
            raise ValueError('Mount/accuracy guessed or sequence replayed')
        model = obj['model']
        if (not _keys(model, {'kind', 'reference_distance_mm', 'reference_pixel_size_mm'}) or
                model['kind'] != 'libfreenect_zero_plane_v1'):
            raise ValueError('Model missing')
        ref, pix = model['reference_distance_mm'], model['reference_pixel_size_mm']
        if (not finite(ref) or not 1 <= ref <= 10000 or
                not finite(pix) or not .00001 <= pix <= 100 or not 10 <= ref / (2 * pix) <= 10000):
            raise ValueError('Model outside bounded numeric contract')
        finished = clock()
        if (not finite(finished) or not started <= finished <= 1e15 or
                max(receipt_age_s, source_age_s) + finished - started > MAX_AGE_S):
            raise ValueError('Processing made metadata stale')
        out.update(factory_contract_valid=True, model=dict(model), source_claims=expected,
                   stamp=depth_stamp, sequence=obj['sequence'],
                   reason='Configured source/frame claims match; mount, accuracy and authentication unqualified')
    except Exception:
        pass  # Includes malformed/deep JSON, bad clocks and dependency errors.
    return out
