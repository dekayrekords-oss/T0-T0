"""Pure codec tests with exact ROS containers, no ROS initialization."""
from array import array
import copy
import struct
import sys
import unittest

import sensor_raw_archive as codec
from test_sensor_archive_session import image, scan, SOURCE_NS


class RawArchiveTests(unittest.TestCase):
    def encode(self, kind, message=None, source=None, receipt=1):
        if message is None:
            message = image() if kind == 'depth' else scan()
        return (codec.encode_depth if kind == 'depth' else codec.encode_scan)(
            message, receipt_monotonic_ns=receipt,
            source_clock_ns=SOURCE_NS + 10**7 if source is None else source)

    def test_depth_exact_ros_array_endian_padding_and_pixel_classes(self):
        for endian in (False, True):
            message = image(endian=endian, padding=256)
            payload, metadata = self.encode('depth', message)
            self.assertEqual(payload, message['data'].tobytes())
            self.assertIs(metadata['is_bigendian'], endian)
            self.assertEqual(codec.decode_record('depth', payload, metadata)['summary'],
                             dict(unknown=960, invalid=480, returned=305760))

    def test_depth_source_and_mutable_buffer_frozen(self):
        message = image()
        payload, metadata = self.encode('depth', message)
        message['data'][0] = 123
        self.assertEqual(payload[0], 0)
        self.assertEqual(metadata['stamp'], dict(sec=SOURCE_NS // 10**9, nanosec=1))

    def test_depth_shape_and_pre_copy_bounds(self):
        for key, value in (('width', True), ('height', 480.0), ('step', 1278),
                ('step', 1281), ('step', 1538), ('encoding', '32FC1'),
                ('is_bigendian', None), ('is_bigendian', 2), ('data', array('H', [0] * 307200)),
                ('data', bytearray(codec.MAX_BYTES + 1)), ('data', b'')):
            message = image()
            message[key] = value
            with self.assertRaises(ValueError, msg=key):
                self.encode('depth', message)

    def test_clock_domains_do_not_compare_ros_to_monotonic(self):
        _, meta = self.encode('scan', source=SOURCE_NS + 100, receipt=10**12)
        self.assertEqual(meta['stamp_classification'], 'header_age_within_bound')
        for offset, label in ((-1, 'future'), (500_000_001, 'stale'), (500_000_000, 'header_age_within_bound')):
            _, meta = self.encode('scan', source=SOURCE_NS + offset)
            self.assertEqual(meta['stamp_classification'], label)
            self.assertIs(meta['timing_verified'], False)

    def test_exact_float32_nan_payload_including_signaling_is_retained(self):
        words = [0x7fc12345, 0x7f800001, 0x7f800000, 0xff800000, 0x3f800000] + [0x3f800000] * 45
        expected = struct.pack('<50I', *words)
        values = array('f')
        values.frombytes(expected)
        if sys.byteorder != 'little':
            values.byteswap()
        message = scan()
        message['ranges'] = values
        payload, meta = self.encode('scan', message)
        self.assertEqual(payload, expected)
        self.assertEqual(meta['payload_representation'], 'exact_ROS_float32_fields_little_endian')
        report = codec.decode_record('scan', payload, meta)
        self.assertEqual(report['summary'], dict(nan=2, pos_inf=1, neg_inf=1,
                                                below_range=0, above_range=0, in_range=46))

    def test_scan_range_statuses_never_infer_free(self):
        message = scan()
        message['ranges'] = [float('nan'), float('inf'), -float('inf'), -.1, 11.] + [1.] * 45
        payload, meta = self.encode('scan', message)
        self.assertEqual(meta['payload_representation'], 'numeric_values_quantized_to_float32')
        result = codec.decode_record('scan', payload, meta)
        self.assertEqual(result['summary'], dict(nan=1, pos_inf=1, neg_inf=1,
                                                below_range=1, above_range=1, in_range=45))
        self.assertTrue(all(value is False for value in result['authority'].values()))
        self.assertNotIn('free_space', result)

    def test_intensities_absent_empty_or_exact_array_only(self):
        for values in ([], array('f'), array('f', [2.] * 50)):
            message = scan()
            message['intensities'] = values
            payload, meta = self.encode('scan', message)
            self.assertIs(meta['intensities'], bool(values))
            self.assertEqual(len(payload), 400 if values else 200)
            codec.decode_record('scan', payload, meta)
        for values in ([1.], [True] * 50, array('d', [1.] * 50), b'bad'):
            message = scan()
            message['intensities'] = values
            with self.assertRaises(ValueError):
                self.encode('scan', message)

    def test_scan_bounds_before_serialization(self):
        for ranges in ([1.] * 49, [1.] * 10001, [True] * 50, array('d', [1.] * 50), [10**50] * 50):
            message = scan()
            message['ranges'] = ranges
            with self.assertRaises(ValueError):
                self.encode('scan', message)

    def test_scan_parameter_bounds_and_angles(self):
        for key, value in (('angle_min', float('nan')), ('angle_increment', 0.),
                ('angle_increment', True), ('angle_max', 2.), ('range_min', -1.),
                ('range_max', 1001.), ('time_increment', -.1), ('scan_time', 11.)):
            message = scan()
            message[key] = value
            with self.assertRaises(ValueError, msg=key):
                self.encode('scan', message)

    def test_exact_header_types_frames_and_clock_bounds(self):
        for key, value in (('sec', True), ('sec', -1), ('sec', 10**11), ('nanosec', 10**9), ('nanosec', .1)):
            message = scan()
            message['header']['stamp'][key] = value
            with self.assertRaises(ValueError):
                self.encode('scan', message)
        for frame in ('', 'bad\nframe', 'x' * 129):
            message = scan()
            message['header']['frame_id'] = frame
            with self.assertRaises(ValueError):
                self.encode('scan', message)
        for value in (True, 0, -1, 1.5, 10**21):
            with self.assertRaises(ValueError):
                self.encode('scan', receipt=value)

    def test_decode_hash_and_all_metadata_contract_mutations(self):
        for kind in ('depth', 'scan'):
            payload, meta = self.encode(kind)
            badpayload = bytearray(payload)
            badpayload[0] ^= 1
            with self.assertRaises(ValueError):
                codec.decode_record(kind, badpayload, meta)
            mutations = [('version', True), ('byte_count', True), ('timing_verified', 0),
                         ('stamp_classification', 'fresh_verified'), ('receipt_monotonic_ns', True),
                         ('source_clock_ns', 0), ('frame_id', 'bad frame'), ('unexpected', True)]
            if kind == 'depth':
                mutations += [('is_bigendian', 0), ('step', 1281), ('width', 640.0)]
            else:
                mutations += [('intensities', 0), ('count', True), ('angle_increment', float('nan'))]
            for key, value in mutations:
                changed = copy.deepcopy(meta)
                changed[key] = value
                with self.assertRaises(ValueError, msg=key):
                    codec.decode_record(kind, payload, changed)
            for key in tuple(meta):
                changed = copy.deepcopy(meta)
                del changed[key]
                with self.assertRaises(ValueError, msg=key):
                    codec.decode_record(kind, payload, changed)

    def test_decode_authority_numeric_false_and_true_rejected(self):
        payload, meta = self.encode('scan')
        for key in codec.AUTHORITY:
            for value in (True, 0, None):
                changed = copy.deepcopy(meta)
                changed['authority'][key] = value
                with self.assertRaises(ValueError):
                    codec.decode_record('scan', payload, changed)

    def test_all_optically_unknown_depth_stays_unknown(self):
        message = image()
        message['data'] = b'\x00' * (1280 * 480)
        payload, meta = self.encode('depth', message)
        result = codec.decode_record('depth', payload, meta)
        self.assertEqual(result['summary'], dict(unknown=307200, invalid=0, returned=0))
        self.assertFalse(result['current_live_evidence'])
        self.assertFalse(result['authority']['coverage_qualified'])

    def test_nanosecond_distinct_epoch_headers_remain_distinct(self):
        _, first = self.encode('scan', scan(SOURCE_NS))
        _, second = self.encode('scan', scan(SOURCE_NS + 1))
        self.assertNotEqual(first['stamp'], second['stamp'])


if __name__ == '__main__':
    unittest.main()
