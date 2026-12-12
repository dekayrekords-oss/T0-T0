"""Synthetic arithmetic/contracts only: these fixtures are NOT Toto calibration."""
import copy
import struct
import unittest
from unittest.mock import patch

import kinect_metric_projection as metric

BOOT = '12345678-1234-5678-1234-567812345678'
SESSION = '22345678-1234-5678-1234-567812345678'
RAW = struct.pack('<H', 2000) * 640 * 480


def fixture():
    model = dict(kind='libfreenect_zero_plane_v1',
                 reference_distance_mm=100., reference_pixel_size_mm=.1)
    transform = dict(kind='measured_base_from_optical', parent_frame='base_link',
        child_frame=metric.FRAME, mount_revision='SYNTHETIC-ONLY',
        rotation=[0., 0., 1., -1., 0., 0., 0., -1., 0.],
        translation_m=[.1, .2, .3])
    pins = dict(serial='SYNTHETIC-NOT-HARDWARE', boot=BOOT, session=SESSION,
        driver_sha256='d' * 64, model_sha256=metric.section_digest(model),
        transform_sha256=metric.section_digest(transform), mount_revision='SYNTHETIC-ONLY')
    calibration = dict(schema=metric.SCHEMA, serial=pins['serial'], boot=BOOT,
        session=SESSION, driver_sha256=pins['driver_sha256'], frame_id=metric.FRAME,
        depth_mode=metric.MODE, model=model, transform=transform)
    metadata = dict(serial=pins['serial'], boot=BOOT, session=SESSION,
        driver_sha256=pins['driver_sha256'], depth_mode=metric.MODE,
        frame_id=metric.FRAME, width=640, height=480, step=1280,
        encoding='16UC1', is_bigendian=False, receipt_age_s=.05, source_age_s=.1)
    return calibration, pins, metadata


class MetricTests(unittest.TestCase):
    def project(self, raw=RAW, pixels=((320, 240), (420, 290)), **changes):
        c, p, m = fixture()
        kwargs = dict(calibration=c, expected=p, metadata=m, clock=lambda: 10.)
        kwargs.update(changes)
        return metric.project_depth_points(raw, pixels, **kwargs)

    def assertNoAuthority(self, out):
        for key in ('motion_authorized', 'navigation_valid', 'geometry_usable',
                    'coverage_qualified', 'source_binding_verified'):
            self.assertIs(out[key], False)

    def test_factory_formula_optical_axes_and_base_from_optical(self):
        out = self.project()
        self.assertTrue(out['projection_valid'], out)
        self.assertNoAuthority(out)
        center, offset = out['points']
        self.assertEqual(center['optical_xyz_m'], [0., 0., 2.])
        self.assertEqual(center['base_xyz_m'], [2.1, .2, .3])
        for actual, expected in zip(offset['optical_xyz_m'], (.4, .2, 2.)):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(offset['base_xyz_m'], (2.1, -.2, .1)):
            self.assertAlmostEqual(actual, expected)

    def test_zero_saturated_and_finite_max_points(self):
        raw = bytearray(RAW)
        for u, v, z in ((320, 240, 0), (420, 290, 10000), (0, 0, 9999)):
            struct.pack_into('<H', raw, (v * 640 + u) * 2, z)
        out = self.project(raw, pixels=((320, 240), (420, 290), (0, 0)))
        self.assertTrue(out['projection_valid'], out)
        self.assertEqual(out['unknown_pixels'], 2)
        for point in out['points'][:2]:
            self.assertEqual(point['status'], 'unknown')
            self.assertIsNone(point['optical_xyz_m'])
            self.assertIsNone(point['base_xyz_m'])
        self.assertEqual(out['points'][2]['optical_xyz_m'][2], 9.999)

    def test_endian_and_row_padding(self):
        _, _, metadata = fixture()
        metadata.update(step=1296, is_bigendian=True)
        raw = (struct.pack('>H', 2000) * 640 + b'\xff' * 16) * 480
        self.assertEqual(self.project(raw, metadata=metadata)['points'], self.project()['points'])

    def test_missing_calibration_never_guesses_or_reads_frame(self):
        for invalid in (None, {}, {'model': None}):
            with patch('kinect_metric_projection.assess_depth', side_effect=AssertionError('must not analyze')):
                out = self.project(calibration=invalid)
            self.assertFalse(out['projection_valid'])
            self.assertEqual(out['points'], [])

    def test_each_device_source_and_digest_pin_is_required(self):
        for field in ('serial', 'boot', 'session', 'driver_sha256', 'model_sha256',
                      'transform_sha256', 'mount_revision'):
            c, pins, _ = fixture()
            pins[field] = 'changed'
            self.assertFalse(metric.validate_calibration(c, pins)['contract_valid'], field)
            del pins[field]
            self.assertFalse(metric.validate_calibration(c, pins)['contract_valid'], field)

    def test_frame_binding_and_mode_cannot_reuse_calibration(self):
        for key, value in (('serial', 'other'), ('boot', SESSION), ('session', BOOT),
                           ('driver_sha256', 'e'*64), ('frame_id', 'base_link'),
                           ('depth_mode', 'FREENECT_DEPTH_REGISTERED'), ('width', 320)):
            _, _, metadata = fixture(); metadata[key] = value
            self.assertFalse(self.project(metadata=metadata)['projection_valid'], key)

    def test_strict_schemas_and_bounded_metadata(self):
        for section in ('contract', 'expected', 'model', 'transform', 'metadata'):
            c, pins, m = fixture()
            target = {'contract': c, 'expected': pins, 'model': c['model'],
                      'transform': c['transform'], 'metadata': m}[section]
            target['irrelevant'] = [0] * 1000
            self.assertFalse(self.project(calibration=c, expected=pins, metadata=m)['projection_valid'])

    def test_invalid_numeric_model_rejected_even_with_matching_digest(self):
        for key in ('reference_distance_mm', 'reference_pixel_size_mm'):
            for value in (True, 0., -1., float('nan'), float('inf'), 10**1000):
                c, pins, _ = fixture(); c['model'][key] = value
                self.assertFalse(metric.validate_calibration(c, pins)['contract_valid'])

    def test_rigid_transform_rejects_reflection_scale_shear_and_bad_translation(self):
        for rotation in ([-1., 0., 0., 0., 1., 0., 0., 0., 1.],
                         [2., 0., 0., 0., 1., 0., 0., 0., 1.],
                         [1., .1, 0., 0., 1., 0., 0., 0., 1.], [0.] * 9,
                         [float('nan')] * 9, [True] * 9, [0.] * 10):
            c, pins, _ = fixture(); c['transform']['rotation'] = rotation
            self.assertFalse(metric.validate_calibration(c, pins)['contract_valid'])
        for vector in ([True, 0., 0.], [0., 0.], [0., 0., 11.], [float('inf')] * 3):
            c, pins, _ = fixture(); c['transform']['translation_m'] = vector
            self.assertFalse(metric.validate_calibration(c, pins)['contract_valid'])

    def test_processing_and_source_time_contract(self):
        for changes in ({'receipt_age_s': .6}, {'source_age_s': .6},
                        {'source_age_s': -.1}, {'source_age_s': True},
                        {'source_age_s': 10**1000}):
            _, _, metadata = fixture(); metadata.update(changes)
            self.assertFalse(self.project(metadata=metadata)['projection_valid'])
        for ticks in ((10., 10.5), (10., 9.), (10., float('nan'))):
            values = iter(ticks)
            self.assertFalse(self.project(clock=lambda: next(values))['projection_valid'])
        values = iter((10., 10.2))
        out = self.project(clock=lambda: next(values))
        self.assertTrue(out['projection_valid'])
        self.assertAlmostEqual(out['source_age_s'], .3)
        self.assertAlmostEqual(out['receipt_age_s'], .25)
        def fail(): raise RuntimeError('clock unavailable')
        self.assertFalse(self.project(clock=fail)['projection_valid'])

    def test_pixel_output_bound_and_invalid_frame_discards_every_point(self):
        for pixels in ((), [(True, 0)], [(640, 0)], [(0, 480)], [(1, 2, 3)],
                       [(1, 2), (1, 2)], [(0, 0)] * 4097):
            self.assertFalse(self.project(pixels=pixels)['projection_valid'])
        raw = bytearray(RAW); struct.pack_into('<H', raw, len(raw)-2, 10001)
        out = self.project(raw)
        self.assertFalse(out['projection_valid'])
        self.assertEqual(out['points'], [])
        self.assertFalse(self.project(raw[:-1])['projection_valid'])

    def test_missing_numpy_does_not_fallback_and_never_authorizes(self):
        with patch('kinect_metric_projection.assess_depth', side_effect=RuntimeError('dependency absent')):
            out = self.project(backend='numpy')
        self.assertFalse(out['projection_valid'])
        self.assertEqual(out['points'], [])

    def test_projection_snapshot_isolated_from_mutable_input(self):
        c, pins, metadata = fixture()
        original_c, original_m, original_pins = copy.deepcopy(c), copy.deepcopy(metadata), copy.deepcopy(pins)
        out = self.project(calibration=c, metadata=metadata, expected=pins)
        self.assertTrue(out['projection_valid'])
        self.assertEqual((c, metadata, pins), (original_c, original_m, original_pins))

    def test_original_input_changes_during_analysis_cannot_change_snapshot(self):
        c, pins, metadata = fixture()
        raw = bytearray(RAW)
        original = metric.assess_depth
        def mutate_inputs(data, **kwargs):
            c['transform']['rotation'][0] = 999.
            c['transform']['translation_m'][0] = 999.
            metadata.update(source_age_s=0., step=0, frame_id='other')
            pins['session'] = BOOT
            raw[:] = bytes(len(raw))
            return original(data, **kwargs)
        with patch('kinect_metric_projection.assess_depth', side_effect=mutate_inputs):
            out = self.project(raw, calibration=c, expected=pins, metadata=metadata)
        self.assertTrue(out['projection_valid'], out)
        self.assertEqual(out['points'][0]['base_xyz_m'], [2.1, .2, .3])

    def test_claim_consistency_is_not_authentication(self):
        c, pins, metadata = fixture()
        for obj in (c, pins, metadata): obj['serial'] = 'FORGED-CLAIM'
        out = self.project(calibration=c, expected=pins, metadata=metadata)
        self.assertTrue(out['projection_valid'])
        self.assertNoAuthority(out)


class OptionalNumpyProjectionTests(unittest.TestCase):
    def test_numpy_and_python_metric_values_match(self):
        try: import numpy
        except ImportError: self.skipTest('NumPy unavailable locally; validate on Jetson')
        c, pins, metadata = fixture()
        common = dict(calibration=c, expected=pins, metadata=metadata, clock=lambda: 10.)
        pixels = [(0, 0), (319, 239), (320, 240), (639, 479)]
        self.assertEqual(metric.project_depth_points(RAW, pixels, backend='python', **common),
                         metric.project_depth_points(RAW, pixels, backend='numpy', **common))


if __name__ == '__main__':
    unittest.main()

