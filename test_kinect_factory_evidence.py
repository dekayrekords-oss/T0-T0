"""Synthetic fixtures only. No actual camera calibration or mount values."""
import copy
import json
import unittest

from kinect_factory_evidence import assess_factory_evidence, FIELDS, MAX_SEQUENCE

PINS = dict(serial='SYNTHETIC-NOT-HARDWARE',
    boot='12345678-1234-5678-1234-567812345678',
    session='22345678-1234-5678-1234-567812345678', driver_sha256='d'*64)
STAMP = dict(sec=123, nanosec=456)


def fixture():
    return dict(schema='toto-kinect-factory-evidence-v1', **PINS,
        driver_hash_kind='configured_pin_only', depth_mode='FREENECT_DEPTH_MM_640x480',
        frame_id='kinect_depth_optical_frame', width=640, height=480,
        stamp=dict(STAMP), sequence=1,
        model=dict(kind='libfreenect_zero_plane_v1', reference_distance_mm=100.,
                   reference_pixel_size_mm=.1), base_from_optical=None,
        accuracy_bound_m=None, source_binding_verified=False, geometry_usable=False,
        coverage_qualified=False, navigation_valid=False, motion_authorized=False)


class FactoryTests(unittest.TestCase):
    def run_claim(self, obj=None, **changes):
        kw = dict(expected=PINS, depth_stamp=STAMP, receipt_age_s=.01,
                  source_age_s=.02, clock=lambda: 10.)
        kw.update(changes)
        raw = json.dumps(fixture() if obj is None else obj)
        return assess_factory_evidence(raw, **kw)

    def assertNoAuthority(self, out):
        for key in ('source_binding_verified', 'geometry_usable', 'coverage_qualified',
                    'navigation_valid', 'motion_authorized'):
            self.assertIs(out[key], False)

    def test_consistent_claim_only_is_not_provenance_or_geometry(self):
        out = self.run_claim()
        self.assertTrue(out['factory_contract_valid'])
        self.assertEqual(out['model'], fixture()['model'])
        self.assertEqual(out['source_claims'], PINS)
        self.assertNoAuthority(out)
        changed = dict(PINS, serial='FORGED-BUT-CONSISTENT')
        obj = dict(fixture(), **changed)
        out = self.run_claim(obj, expected=changed)
        self.assertTrue(out['factory_contract_valid']); self.assertNoAuthority(out)

    def test_schema_exact_missing_extra_or_wrong_fields(self):
        self.assertEqual(set(fixture()), FIELDS)
        for key in FIELDS:
            obj = fixture(); del obj[key]
            self.assertFalse(self.run_claim(obj)['factory_contract_valid'], key)
        for obj in (dict(fixture(), extra=0), dict(fixture(), width=True),
                    dict(fixture(), depth_mode='FREENECT_DEPTH_REGISTERED'),
                    dict(fixture(), driver_hash_kind='verified'),
                    dict(fixture(), frame_id='base_link')):
            self.assertFalse(self.run_claim(obj)['factory_contract_valid'])

    def test_all_pins_required_and_match(self):
        for key in PINS:
            missing = dict(PINS); del missing[key]
            self.assertFalse(self.run_claim(expected=missing)['factory_contract_valid'])
            wrong = dict(PINS, **{key:'different'})
            self.assertFalse(self.run_claim(expected=wrong)['factory_contract_valid'])
        for serial in ('a'*65, 'bad\nserial', 'bad serial', '雪', 'quote"', 'slash\\'):
            obj = dict(fixture(), serial=serial)
            self.assertFalse(self.run_claim(obj, expected=dict(PINS, serial=serial))['factory_contract_valid'])

    def test_frame_stamp_must_match_exact_positive_ros_stamp(self):
        for stamp in (None, {}, dict(sec=123, nanosec=457), dict(sec=True, nanosec=0),
                      dict(sec=0, nanosec=0), dict(sec=2**31, nanosec=0),
                      dict(sec=123, nanosec=10**9), dict(sec=123, nanosec=456, extra=0)):
            self.assertFalse(self.run_claim(depth_stamp=stamp)['factory_contract_valid'])

    def test_authority_mount_and_accuracy_cannot_be_asserted(self):
        for key in ('source_binding_verified', 'geometry_usable', 'coverage_qualified',
                    'navigation_valid', 'motion_authorized'):
            for value in (True, 0, None):
                out = self.run_claim(dict(fixture(), **{key:value}))
                self.assertFalse(out['factory_contract_valid']); self.assertNoAuthority(out)
        for key, value in (('base_from_optical', {}), ('accuracy_bound_m', .01)):
            self.assertFalse(self.run_claim(dict(fixture(), **{key:value}))['factory_contract_valid'])

    def test_sequence_replay_and_bounds(self):
        for seq in (True, 0, -1, MAX_SEQUENCE+1, 1.0):
            self.assertFalse(self.run_claim(dict(fixture(), sequence=seq))['factory_contract_valid'])
        self.assertFalse(self.run_claim(after_sequence=1)['factory_contract_valid'])
        self.assertTrue(self.run_claim(dict(fixture(), sequence=MAX_SEQUENCE))['factory_contract_valid'])
        for old in (True, -1, MAX_SEQUENCE+1):
            self.assertFalse(self.run_claim(after_sequence=old)['factory_contract_valid'])

    def test_model_finite_bounds_and_focal_ratio(self):
        for key, values in (('reference_distance_mm', (True, None, float('nan'), float('inf'), 0, .9, 10001, 10**300)),
                            ('reference_pixel_size_mm', (True, 0, .000001, 101, float('nan'), float('inf')))):
            for value in values:
                obj = fixture(); obj['model'][key] = value
                self.assertFalse(self.run_claim(obj)['factory_contract_valid'], (key,value))
        for ref, pix in ((1., 1.), (10000., .00001)):
            obj = fixture(); obj['model'].update(reference_distance_mm=ref,reference_pixel_size_mm=pix)
            self.assertFalse(self.run_claim(obj)['factory_contract_valid'])

    def test_trusted_age_and_processing_clock_fail_closed(self):
        for key in ('receipt_age_s', 'source_age_s'):
            for value in (True, None, -.1, .50001, float('nan'), 10**1000):
                self.assertFalse(self.run_claim(**{key:value})['factory_contract_valid'])
        for ticks in ((10., 10.51), (10., 9.), (float('nan'), 10.), (10., float('inf'))):
            it = iter(ticks)
            self.assertFalse(self.run_claim(clock=lambda:next(it))['factory_contract_valid'])
        def broken(): raise RuntimeError('unavailable')
        self.assertFalse(self.run_claim(clock=broken)['factory_contract_valid'])

    def test_json_size_encoding_duplicates_and_deep_payload(self):
        kwargs = dict(expected=PINS,depth_stamp=STAMP,receipt_age_s=.01,source_age_s=.02,clock=lambda:10.)
        valid = json.dumps(fixture())
        cases = ('', 'x'*8193, b'\xff', '{"schema":0,"schema":1}', '['*1000+']'*1000,
                 valid[:-1]+',"serial":"SYNTHETIC-NOT-HARDWARE"}', None, {})
        for raw in cases:
            self.assertFalse(assess_factory_evidence(raw, **kwargs)['factory_contract_valid'])
        for raw in (valid.encode(), bytearray(valid.encode())):
            self.assertTrue(assess_factory_evidence(raw, **kwargs)['factory_contract_valid'])

    def test_does_not_modify_inputs_and_returns_detached_claims(self):
        obj, pins, stamp = fixture(), dict(PINS), dict(STAMP)
        before = copy.deepcopy((obj,pins,stamp))
        out = self.run_claim(obj, expected=pins, depth_stamp=stamp)
        self.assertEqual((obj,pins,stamp), before)
        pins['serial']='changed'; stamp['sec']=999; obj['model']['reference_distance_mm']=999.
        self.assertEqual(out['source_claims'], PINS)
        self.assertEqual(out['stamp'], STAMP)
        self.assertEqual(out['model']['reference_distance_mm'],100.)


if __name__ == '__main__':
    unittest.main()
