"""Pure bounded ROS-field codec; raw archives are never navigation evidence."""
import array
import hashlib
import math
import re
import struct
import sys

AUTHORITY = dict(geometry_usable=False, coverage_qualified=False,
                 localization_qualified=False, navigation_valid=False,
                 motion_authorized=False, source_binding_verified=False,
                 synchronization_verified=False)
DEPTH_WIDTH, DEPTH_HEIGHT = 640, 480
MAX_BYTES = DEPTH_HEIGHT * 1536
COMMON = {'version', 'kind', 'byte_count', 'sha256', 'stamp',
          'receipt_monotonic_ns', 'source_clock_ns', 'stamp_classification',
          'timing_verified', 'frame_id', 'authority', 'payload_representation'}
COMMON |= {'source_clock_domain', 'receipt_clock_domain', 'header_clock_domain_verified'}
DEPTH_KEYS = {'width', 'height', 'encoding', 'step', 'is_bigendian'}
SCAN_PARAMS = ('angle_min', 'angle_max', 'angle_increment', 'time_increment',
               'scan_time', 'range_min', 'range_max')
SCAN_KEYS = set(SCAN_PARAMS) | {'count', 'intensities'}


def _get(value, key, default=None):
    return value.get(key, default) if type(value) is dict else getattr(value, key, default)


def _stamp(message):
    header = _get(message, 'header')
    stamp = _get(header, 'stamp')
    sec, ns = _get(stamp, 'sec'), _get(stamp, 'nanosec')
    frame = _get(header, 'frame_id')
    if (type(sec) is not int or not 0 <= sec < 10**11 or
            type(ns) is not int or not 0 <= ns < 10**9 or type(frame) is not str or
            re.fullmatch(r'[A-Za-z0-9_./-]{1,128}', frame) is None):
        raise ValueError('Invalid exact header/frame')
    return dict(sec=sec, nanosec=ns), frame


def _clocks(receipt, source):
    if any(type(x) is not int or not 0 < x < 10**21 for x in (receipt, source)):
        raise ValueError('Clock must be bounded positive integer nanoseconds')


def _common(kind, payload, stamp, frame, receipt, source, representation, **fields):
    _clocks(receipt, source)
    header_ns = stamp['sec'] * 10**9 + stamp['nanosec']
    age_ns = source - header_ns  # Same clock only. Never subtract monotonic receipt.
    classification = ('future' if age_ns < 0 else
                      'stale' if age_ns > 500_000_000 else 'header_age_within_bound')
    return dict(version=1, kind=kind, byte_count=len(payload),
                sha256=hashlib.sha256(payload).hexdigest(), stamp=stamp,
                frame_id=frame, receipt_monotonic_ns=receipt, source_clock_ns=source,
                stamp_classification=classification, timing_verified=False,
                source_clock_domain='ROS_node_clock_at_receipt',
                receipt_clock_domain='local_process_monotonic_ns',
                header_clock_domain_verified=False,
                authority=dict(AUTHORITY), payload_representation=representation, **fields)


def _depth_fields(value):
    width, height = _get(value, 'width'), _get(value, 'height')
    step, encoding, endian = _get(value, 'step'), _get(value, 'encoding'), _get(value, 'is_bigendian')
    if (type(width) is not int or type(height) is not int or
            (width, height) != (DEPTH_WIDTH, DEPTH_HEIGHT) or encoding != '16UC1' or
            type(step) is not int or not 1280 <= step <= 1536 or step % 2 or
            type(endian) not in (bool, int) or endian not in (0, 1)):
        raise ValueError('Unsupported depth shape/stride/encoding/endian')
    return dict(width=width, height=height, encoding=encoding, step=step, is_bigendian=bool(endian))


def encode_depth(message, *, receipt_monotonic_ns, source_clock_ns):
    _clocks(receipt_monotonic_ns, source_clock_ns)
    stamp, frame = _stamp(message)
    fields = _depth_fields(message)
    if frame != 'kinect_depth_optical_frame':
        raise ValueError('Unexpected Kinect optical frame')
    raw = _get(message, 'data')
    if not (type(raw) in (bytes, bytearray) or
            type(raw) is array.array and raw.typecode == 'B'):
        raise ValueError('Image must contain bounded bytes or ROS array B')
    # Bound BEFORE copying a mutable or ROS buffer.
    if len(raw) != fields['step'] * DEPTH_HEIGHT or len(raw) > MAX_BYTES:
        raise ValueError('Depth byte count')
    payload = bytes(raw)
    return payload, _common('depth', payload, stamp, frame, receipt_monotonic_ns,
                            source_clock_ns, 'exact_ROS_Image_data_bytes', **fields)


def _float32_values(value, *, count=None, empty=False):
    if type(value) not in (list, tuple, array.array):
        raise ValueError('Unsupported float field container')
    if type(value) is array.array and (value.typecode != 'f' or value.itemsize != 4):
        raise ValueError('ROS float array must contain IEEE float32')
    n = len(value)
    if count is None:
        if not 50 <= n <= 10000:
            raise ValueError('Scan count bound')
    elif n != count and not (empty and n == 0):
        raise ValueError('Intensity count mismatch')
    if type(value) is array.array:
        # Preserve every float32 bit, including NaN sign/payload. Do not roundtrip
        # through Python float, which can quiet signaling NaNs.
        raw = value.tobytes()
        if sys.byteorder != 'little':
            raw = b''.join(raw[i:i+4][::-1] for i in range(0, len(raw), 4))
        return raw, n, True
    if any(type(x) not in (int, float) for x in value):
        raise ValueError('Non-numeric/bool float field')
    try:
        raw = struct.pack('<%df' % n, *value)
    except (OverflowError, struct.error) as exc:
        raise ValueError('Value outside float32 representation') from exc
    return raw, n, False


def _scan_fields(value, count):
    result = {}
    for key in SCAN_PARAMS:
        item = _get(value, key)
        if type(item) not in (int, float) or not math.isfinite(item):
            raise ValueError('Nonfinite/non-numeric scan metadata')
        result[key] = float(item)
    if (any(abs(result[k]) > 100 for k in ('angle_min', 'angle_max')) or
            not 0 < result['angle_increment'] <= math.tau or
            not 0 <= result['range_min'] < result['range_max'] <= 1000 or
            not 0 <= result['time_increment'] <= 10 or not 0 <= result['scan_time'] <= 10 or
            (count - 1) * result['angle_increment'] > math.tau + .01 or
            abs(result['angle_max'] - (result['angle_min'] +
                (count - 1) * result['angle_increment'])) > .001):
        raise ValueError('Inconsistent/out-of-bound scan metadata')
    return result


def encode_scan(message, *, receipt_monotonic_ns, source_clock_ns):
    _clocks(receipt_monotonic_ns, source_clock_ns)
    stamp, frame = _stamp(message)
    ranges, count, exact_ranges = _float32_values(_get(message, 'ranges'))
    intensities = _get(message, 'intensities', ())
    raw_intensities, ni, exact_intensities = _float32_values(intensities, count=count, empty=True)
    fields = _scan_fields(message, count)
    payload = ranges + raw_intensities
    representation = ('exact_ROS_float32_fields_little_endian'
                      if exact_ranges and (ni == 0 or exact_intensities)
                      else 'numeric_values_quantized_to_float32')
    return payload, _common('scan', payload, stamp, frame, receipt_monotonic_ns,
        source_clock_ns, representation, count=count, intensities=bool(ni), **fields)


def _validate_metadata(kind, raw, metadata):
    extra = DEPTH_KEYS if kind == 'depth' else SCAN_KEYS
    if type(metadata) is not dict or set(metadata) != COMMON | extra:
        raise ValueError('Metadata schema/unknown fields')
    if (type(metadata['version']) is not int or metadata['version'] != 1 or
            type(metadata['byte_count']) is not int or metadata['byte_count'] != len(raw) or
            metadata['kind'] != kind or metadata['timing_verified'] is not False or
            metadata['header_clock_domain_verified'] is not False or
            type(metadata['authority']) is not dict or set(metadata['authority']) != set(AUTHORITY) or
            any(metadata['authority'][k] is not False for k in AUTHORITY)):
        raise ValueError('Metadata contract/authority')
    stamp = metadata['stamp']
    if type(stamp) is not dict or set(stamp) != {'sec', 'nanosec'}:
        raise ValueError('Stamp schema')
    stamp, frame = _stamp(dict(header=dict(stamp=stamp, frame_id=metadata['frame_id'])))
    if kind == 'depth':
        fields = _depth_fields(metadata)
        if (type(metadata['is_bigendian']) is not bool or frame != 'kinect_depth_optical_frame' or
                len(raw) != fields['step'] * DEPTH_HEIGHT or
                metadata['payload_representation'] != 'exact_ROS_Image_data_bytes'):
            raise ValueError('Depth metadata mismatch')
    else:
        count, intensities = metadata['count'], metadata['intensities']
        if (type(count) is not int or not 50 <= count <= 10000 or
                type(intensities) is not bool or len(raw) != count * (8 if intensities else 4) or
                metadata['payload_representation'] not in (
                    'exact_ROS_float32_fields_little_endian', 'numeric_values_quantized_to_float32')):
            raise ValueError('Scan metadata mismatch')
        fields = dict(count=count, intensities=intensities, **_scan_fields(metadata, count))
    expected = _common(kind, raw, stamp, frame, metadata['receipt_monotonic_ns'],
                       metadata['source_clock_ns'], metadata['payload_representation'], **fields)
    if metadata != expected:
        raise ValueError('Digest, header classification or metadata changed')


def decode_record(kind, payload, metadata):
    if kind not in ('depth', 'scan') or type(payload) not in (bytes, bytearray) or len(payload) > MAX_BYTES:
        raise ValueError('Unsupported/bounded raw record')
    raw = bytes(payload)
    _validate_metadata(kind, raw, metadata)
    if kind == 'depth':
        counts = dict(unknown=0, invalid=0, returned=0)
        word = '>H' if metadata['is_bigendian'] else '<H'
        for row in range(DEPTH_HEIGHT):
            pixels = raw[row * metadata['step']:row * metadata['step'] + DEPTH_WIDTH * 2]
            for value, in struct.iter_unpack(word, pixels):
                counts['unknown' if value in (0, 10000) else
                       'invalid' if value > 10000 else 'returned'] += 1
    else:
        counts = dict(nan=0, pos_inf=0, neg_inf=0, below_range=0, above_range=0, in_range=0)
        for value, in struct.iter_unpack('<f', raw[:metadata['count'] * 4]):
            category = ('nan' if math.isnan(value) else
                        'pos_inf' if value == math.inf else 'neg_inf' if value == -math.inf else
                        'below_range' if value < metadata['range_min'] else
                        'above_range' if value > metadata['range_max'] else 'in_range')
            counts[category] += 1
    return dict(kind=kind, byte_count=len(raw), sha256=metadata['sha256'],
                diagnostic_only=True, current_live_evidence=False, timing_verified=False,
                authority=dict(AUTHORITY), stamp_classification=metadata['stamp_classification'],
                summary=counts)
