import json
from pathlib import Path
import tempfile
import unittest

from kinect_tilt_status import TiltStatus, SERIAL, host_boot_id

BOOT = '973170ac-fdd6-45b9-aec0-d9f3111f596f'
NOW = 1792080000.


def sample(**changes):
    out = dict(schema='toto-kinect-tilt-v1', boot_id=BOOT, camera_serial=SERIAL,
        valid=True, error=None, read_only=True, geometry_usable=False, navigation_valid=False,
        motion_authorized=False, angle_reference_unqualified=True,
        observed_at_unix=NOW-.1, sample_id=1, angle_deg=4., status=0,
        status_name='stopped', at_limit=False, raw10=[0]*8+[8, 0])
    out.update(changes)
    return out


class TiltStatusTests(unittest.TestCase):
    def setUp(self):
        self.cache = TiltStatus(BOOT)

    def receive(self, data=None, **times):
        return self.cache.receive(json.dumps(sample() if data is None else data),
            now_wall=times.get('wall', NOW), now_monotonic=times.get('mono', 10.))

    def snapshot(self, **times):
        result = self.cache.snapshot(now_wall=times.get('wall', NOW),
                                     now_monotonic=times.get('mono', 10.))
        for key in ('geometry_usable', 'navigation_valid', 'motion_authorized', 'source_binding_verified'):
            self.assertIs(result[key], False)
        self.assertIs(result['angle_reference_unqualified'], True)
        self.assertIsNone(result['body_pitch_deg'])
        self.assertIsNone(result['base_from_optical'])
        json.dumps(result, allow_nan=False)
        return result

    def assert_unknown(self):
        result = self.snapshot()
        self.assertFalse(result['fresh'])
        self.assertFalse(result['valid'])
        self.assertIsNone(result['angle_deg'])

    def test_fresh_half_degree_angle_display_only(self):
        self.assertTrue(self.receive())
        result = self.snapshot()
        self.assertEqual(result['angle_deg'], 4.)
        self.assertEqual(result['status_name'], 'stopped')
        self.assertAlmostEqual(result['source_age_s'], .1)
        self.assertEqual(result['age_s'], 0.)
        self.assertTrue(result['fresh'])
        self.assertNotIn('raw10', result)

    def test_zero_negative_and_limits_are_not_coerced(self):
        for angle in (0., -4.5, 31., -31.):
            with self.subTest(angle=angle):
                self.cache = TiltStatus(BOOT)
                raw = [0]*8+[round(angle*2) % 256, 0]
                self.assertTrue(self.receive(sample(angle_deg=angle, raw10=raw)))
                self.assertEqual(self.snapshot()['angle_deg'], angle)

    def test_bad_read_erases_previous_success_and_later_fresh_recovers(self):
        self.assertTrue(self.receive())
        self.assertFalse(self.receive(sample(valid=False, angle_deg=None, raw10=None)))
        self.assert_unknown()
        self.assertTrue(self.receive(sample(sample_id=2, observed_at_unix=NOW-.05)))
        self.assertTrue(self.snapshot()['fresh'])

    def test_stale_future_and_invalid_source_times(self):
        for stamp in (NOW-3, NOW+.001, True, float('nan'), float('inf'), 10**1000, None):
            with self.subTest(stamp=str(stamp)[:20]):
                self.cache = TiltStatus(BOOT)
                self.assertFalse(self.receive(sample(observed_at_unix=stamp)))
                self.assert_unknown()

    def test_sequence_and_source_stamp_must_advance(self):
        self.assertTrue(self.receive())
        for changes in ({'sample_id': 1, 'observed_at_unix': NOW-.05},
                        {'sample_id': 0}, {'sample_id': True}, {'sample_id': 2**53},
                        {'sample_id': 2}, {'sample_id': 2, 'observed_at_unix': NOW-.2}):
            with self.subTest(changes=changes):
                self.assertFalse(self.receive(sample(**changes)))
                self.assert_unknown()
        self.assertTrue(self.receive(sample(sample_id=2, observed_at_unix=NOW-.05)))

    def test_identity_authority_and_reference_contract(self):
        changes = [('schema', 'wrong'), ('boot_id', 'wrong'), ('camera_serial', 'wrong'),
            ('read_only', False), ('angle_reference_unqualified', False)]
        changes += [(key, True) for key in ('geometry_usable', 'navigation_valid',
                    'motion_authorized', 'coverage_qualified', 'floor_qualified',
                    'localization_qualified', 'source_binding_verified')]
        for key, value in changes:
            with self.subTest(key=key):
                self.cache = TiltStatus(BOOT)
                self.assertFalse(self.receive(sample(**{key: value})))
                self.assert_unknown()

    def test_native_raw_status_angle_consistency(self):
        cases = [dict(raw10=[]), dict(raw10=[0]*9), dict(raw10=[0]*8+[True, 0]),
            dict(raw10=[0]*8+[256, 0]), dict(raw10=[0]*8+[9, 0]),
            dict(raw10=[0]*8+[8, 4]), dict(status=True), dict(status=1),
            dict(status=4), dict(status_name='moving'), dict(at_limit=True)]
        for changes in cases:
            with self.subTest(changes=changes):
                self.cache = TiltStatus(BOOT)
                self.assertFalse(self.receive(sample(**changes)))
                self.assert_unknown()

    def test_bad_angles_never_render_as_zero(self):
        for angle in (None, True, '4', float('nan'), float('inf'), 31.5, 10**1000):
            with self.subTest(angle=str(angle)[:20]):
                self.cache = TiltStatus(BOOT)
                self.assertFalse(self.receive(sample(angle_deg=angle)))
                self.assert_unknown()

    def test_errored_or_missing_error_contract_erases_previous_success(self):
        for error in ('bounded_read_failed', '', False, 0, {}, []):
            self.cache = TiltStatus(BOOT)
            self.assertTrue(self.receive())
            self.assertFalse(self.receive(sample(error=error)))
            self.assert_unknown()
        data = sample()
        del data['error']
        self.assertFalse(self.receive(data))
        self.assert_unknown()

    def test_invalid_json_type_size_constants_and_duplicate_keys(self):
        for payload in (None, b'{}', '{}', '[]', 'false', '{', 'x'*4097,
                        '{"schema":1,"schema":2}', '{"value":NaN}', '['*1000):
            with self.subTest(payload=str(payload)[:30]):
                self.assertFalse(self.cache.receive(payload, now_wall=NOW, now_monotonic=10.))
                self.assert_unknown()

    def test_expiry_includes_initial_source_age_and_monotonic_elapsed(self):
        self.assertTrue(self.receive())
        self.assertTrue(self.snapshot(wall=NOW+2., mono=12.)['fresh'])
        # Frozen wall time cannot keep a source fresh indefinitely.
        self.assertFalse(self.snapshot(wall=NOW, mono=13.)['fresh'])
        self.assertIsNone(self.snapshot(wall=NOW+3., mono=10.)['angle_deg'])

    def test_clock_anomalies_are_unknown(self):
        self.assertTrue(self.receive())
        for times in (dict(wall=NOW-.01), dict(mono=9.), dict(wall=True),
                      dict(mono=float('nan')), dict(wall=float('inf'))):
            with self.subTest(times=times):
                self.assertIsNone(self.snapshot(**times)['angle_deg'])
        self.assertFalse(self.receive(sample(sample_id=2, observed_at_unix=NOW-.05), mono=9.))
        self.assert_unknown()

    def test_host_boot_missing_noncanonical_or_unknown_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'boot'
            self.assertIsNone(host_boot_id(path))
            for value, expected in ((BOOT, BOOT), ('invalid', None), ('a'*129, None)):
                path.write_text(value)
                self.assertEqual(host_boot_id(path), expected)
        for boot in (None, '', True, 'wrong'):
            self.cache = TiltStatus(boot)
            self.assertFalse(self.receive())
            self.assert_unknown()


if __name__ == '__main__':
    unittest.main()
