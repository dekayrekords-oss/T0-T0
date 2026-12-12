"""Device/source-bound, conditional Kinect metric projection; NO motion authority.

Implements the OpenKinect camera_to_world zero-plane formula for unregistered
640x480 FREENECT_DEPTH_MM: X=(u-320)*2*pixel_size*Z/reference_distance,
Y=(v-240)*2*pixel_size*Z/reference_distance. Coordinates are optical x-right,
y-down, z-forward; mm become m. A rigid transform is base_from_optical, never
its inverse. Factory readback is NOT independent accuracy/mount calibration.

The caller must pin provenance outside this data. Matching claimed serials,
UUIDs and SHA256 hashes is consistency checking, NOT authentication. Synthetic
fixtures can pass all math contracts; no result qualifies actual navigation.
Source: OpenKinect/libfreenect v0.5.3 src/registration.c,
freenect_camera_to_world (the version installed on Toto).
"""
import hashlib
import json
import math
import struct
import time
import uuid

from kinect_depth_evidence import assess_depth, WIDTH, HEIGHT, FRAME, MAX_BYTES, MAX_MM

SCHEMA = 'toto-kinect-metric-v1'
MODE = 'FREENECT_DEPTH_MM_640x480'
MAX_POINTS = 4096


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def text(value, limit=128):
    return type(value) is str and 0 < len(value) <= limit


def canonical_uuid(value):
    try:
        return type(value) is str and len(value) == 36 and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def sha(value):
    return (type(value) is str and len(value) == 64 and
            all(c in '0123456789abcdef' for c in value))


def section_digest(section):
    """Only call after shape/numeric bounds are checked. Hashes do not attest truth."""
    return hashlib.sha256(json.dumps(section, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode('utf8')).hexdigest()


def _same_keys(obj, keys):
    return type(obj) is dict and len(obj) == len(keys) and set(obj) == set(keys)


def _validate(contract, expected):
    if not _same_keys(expected, ('serial', 'boot', 'session', 'driver_sha256',
                                'model_sha256', 'transform_sha256', 'mount_revision')):
        raise ValueError('Explicit pinned calibration expectations missing')
    expected = dict(expected)  # fixed seven keys; all accepted values immutable
    if (not text(expected['serial'], 64) or not canonical_uuid(expected['boot']) or
            not canonical_uuid(expected['session']) or not text(expected['mount_revision']) or
            any(not sha(expected[k]) for k in ('driver_sha256', 'model_sha256', 'transform_sha256'))):
        raise ValueError('Invalid pinned calibration expectations')
    if not _same_keys(contract, ('schema', 'serial', 'boot', 'session', 'driver_sha256',
                                'frame_id', 'depth_mode', 'model', 'transform')):
        raise ValueError('Calibration schema missing or has unknown fields')
    contract = dict(contract)  # fixed nine keys, not arbitrary caller metadata
    if (contract['schema'] != SCHEMA or contract['frame_id'] != FRAME or contract['depth_mode'] != MODE or
            any(type(contract[k]) is not str or contract[k] != expected[k]
                for k in ('serial', 'boot', 'session', 'driver_sha256'))):
        raise ValueError('Calibration device, source, stream, frame or mode mismatch')
    model = contract['model']
    if not _same_keys(model, ('kind', 'reference_distance_mm', 'reference_pixel_size_mm')):
        raise ValueError('Factory zero-plane model unavailable')
    model = dict(model)
    if model['kind'] != 'libfreenect_zero_plane_v1':
        raise ValueError('Factory zero-plane model unavailable')
    ref, pix = model['reference_distance_mm'], model['reference_pixel_size_mm']
    if (not finite(ref) or not 1 <= ref <= 10000 or
            not finite(pix) or not .00001 <= pix <= 100 or not 10 <= ref / (2 * pix) <= 10000):
        raise ValueError('Zero-plane model outside bounded numerical contract')
    transform = contract['transform']
    if not _same_keys(transform, ('kind', 'parent_frame', 'child_frame', 'mount_revision',
                                 'rotation', 'translation_m')):
        raise ValueError('Measured mount transform unavailable or mismatched')
    transform = dict(transform)
    if (transform['kind'] != 'measured_base_from_optical' or
            transform['parent_frame'] != 'base_link' or transform['child_frame'] != FRAME or
            type(transform['mount_revision']) is not str or
            transform['mount_revision'] != expected['mount_revision']):
        raise ValueError('Measured mount transform unavailable or mismatched')
    r, t = transform['rotation'], transform['translation_m']
    if (type(r) not in (list, tuple) or len(r) != 9 or
            type(t) not in (list, tuple) or len(t) != 3):
        raise ValueError('Rigid transform shape or bounds invalid')
    transform = dict(transform, rotation=tuple(r), translation_m=tuple(t))
    r, t = transform['rotation'], transform['translation_m']
    if (any(not finite(x) or abs(x) > 1.000001 for x in r) or
            any(not finite(x) or abs(x) > 10 for x in t)):
        raise ValueError('Rigid transform bounds invalid')
    if any(abs(sum(r[k * 3 + i] * r[k * 3 + j] for k in range(3)) -
               (1 if i == j else 0)) > 1e-6 for i in range(3) for j in range(3)):
        raise ValueError('Rotation is not orthonormal')
    determinant = (r[0]*(r[4]*r[8]-r[5]*r[7]) - r[1]*(r[3]*r[8]-r[5]*r[6]) +
                   r[2]*(r[3]*r[7]-r[4]*r[6]))
    if abs(determinant - 1) > 1e-6:
        raise ValueError('Reflection/improper rotation rejected')
    if (section_digest(model) != expected['model_sha256'] or
            section_digest(transform) != expected['transform_sha256']):
        raise ValueError('Pinned model or transform digest mismatch')
    return float(ref), float(pix), r, t, expected


def validate_calibration(contract, expected):
    try:
        _validate(contract, expected)
        return dict(contract_valid=True, source_binding_verified=False,
                    motion_authorized=False, navigation_valid=False,
                    reason='Pinned claims consistent; hardware provenance and accuracy unqualified')
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return dict(contract_valid=False, source_binding_verified=False,
                    motion_authorized=False, navigation_valid=False,
                    reason='Calibration contract unavailable, malformed or mismatched')


def project_depth_points(data, pixels, *, metadata, calibration, expected,
                         backend='python', clock=time.monotonic):
    """Inspect the whole bounded frame; project <=4096 requested pixels.

    Sampling cannot prove obstacle coverage: unrequested rays remain unexamined
    geometrically, not free. Zero and saturated depth yield explicit unknown
    points. Invalid frame/contracts discard ALL points. Ages include processing.
    Default Python has no extra dependency; NumPy is an explicit opt-in.
    """
    out = dict(projection_valid=False, contract_valid=False, points=[],
               motion_authorized=False, navigation_valid=False, geometry_usable=False,
               coverage_qualified=False, source_binding_verified=False, units='meters',
               reason='Projection evidence unavailable',
               limitations=['Source pins check claims, not authenticated device ownership',
                            'Factory model is not an independently calibrated accuracy bound',
                            'Mount transform and qualified localization must be measured externally',
                            'Sampled rays and missing/saturated pixels do not establish free space'])
    try:
        started = clock()
        if not finite(started) or not 0 <= started <= 1e15:
            raise ValueError('Invalid clock')
        ref, pix, rotation, translation, pins = _validate(calibration, expected)
        out['contract_valid'] = True
        if (type(metadata) is not dict or len(metadata) != 13 or
                set(metadata) != {'serial', 'boot', 'session', 'driver_sha256', 'depth_mode',
                                  'width', 'height', 'encoding', 'step', 'is_bigendian',
                                  'frame_id', 'receipt_age_s', 'source_age_s'}):
            raise ValueError('Frame schema invalid')
        metadata = dict(metadata)  # fixed 13 fields, before ages/strides are used
        if (any(type(metadata[k]) is not str or metadata[k] != pins[k]
                    for k in ('serial', 'boot', 'session', 'driver_sha256')) or
                metadata.get('depth_mode') != MODE or metadata.get('frame_id') != FRAME):
            raise ValueError('Frame source/mode binding invalid')
        if (type(pixels) not in (list, tuple) or not 1 <= len(pixels) <= MAX_POINTS or
                any(type(p) not in (list, tuple) or len(p) != 2 or
                    type(p[0]) is not int or type(p[1]) is not int or
                    not 0 <= p[0] < WIDTH or not 0 <= p[1] < HEIGHT for p in pixels)):
            raise ValueError('Bounded integer pixel coordinates required')
        coords = tuple(tuple(p) for p in pixels)
        if len(set(coords)) != len(coords):
            raise ValueError('Duplicate pixel coordinates')
        if type(data) not in (bytes, bytearray) or len(data) > MAX_BYTES:
            raise ValueError('Bounded buffer required')
        data = bytes(data)
        stats = assess_depth(data, backend=backend, **{k: metadata[k] for k in
            ('width', 'height', 'encoding', 'step', 'is_bigendian', 'frame_id', 'receipt_age_s', 'source_age_s')})
        if not stats['payload_valid']:
            raise ValueError('Invalid depth frame')
        points = []
        endian = '>H' if metadata['is_bigendian'] else '<H'
        for u, v in coords:
            z = struct.unpack_from(endian, data, v * metadata['step'] + u * 2)[0]
            if z == 0 or z == MAX_MM:
                points.append(dict(pixel=[u, v], status='unknown', optical_xyz_m=None, base_xyz_m=None))
                continue
            factor = 2 * pix * z / ref / 1000.
            optical = ((u - 320) * factor, (v - 240) * factor, z / 1000.)
            base = [sum(rotation[row*3+k] * optical[k] for k in range(3)) + translation[row]
                    for row in range(3)]
            if not all(finite(x) for x in (*optical, *base)):
                raise ValueError('Nonfinite metric output')
            points.append(dict(pixel=[u, v], status='conditional_metric_point',
                               optical_xyz_m=list(optical), base_xyz_m=base))
        finished = clock()
        if (not finite(finished) or finished < started or finished > 1e15 or
                any(metadata[k] + finished - started > .5 for k in ('receipt_age_s', 'source_age_s'))):
            raise ValueError('Processing made source stale or clock changed')
        out.update(projection_valid=True, points=points, valid_pixels=stats['valid_pixels'],
                   unknown_pixels=stats['unknown_pixels'],
                   receipt_age_s=metadata['receipt_age_s'] + finished - started,
                   source_age_s=metadata['source_age_s'] + finished - started,
                   reason='Conditional metric values only; sampled geometry and physical navigation unqualified')
        return out
    except Exception:
        # Dependency/clock errors also return an explicit no-points verdict.
        out.update(projection_valid=False, points=[], reason='Projection contract, frame, dependency or clock invalid')
        return out

