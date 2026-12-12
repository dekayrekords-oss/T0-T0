"""Contract tests for the offline nominal ToF face envelope."""
import copy
import unittest

from nominal_tof_envelope import FRAME
from nominal_tof_face import evaluate_assumed_face


class NominalToFFaceTests(unittest.TestCase):
    def face(self, **changes):
        value = dict(x_m=1., center_y_m=0., bottom_z_m=-2.,
                     width_m=4., height_m=4.)
        value.update(changes)
        return value

    def sensor(self, name="front"):
        return dict(name=name, origin=[0., 0., 0.], yaw_degrees=0.,
                    horizontal_fov_degrees=90., vertical_fov_degrees=90.)

    def evaluate(self, face=None, sensors=None, frame_id=FRAME):
        return evaluate_assumed_face(self.face() if face is None else face,
                                     sensors=[self.sensor('front'), self.sensor('rear')] if sensors is None else sensors,
                                     frame_id=frame_id)

    def test_continuous_clipping_not_corner_sampling(self):
        result = self.evaluate()
        self.assertAlmostEqual(result['face_area_m2'], 16.)
        self.assertEqual(len(result['sensor_results']), 2)
        self.assertTrue(all(abs(item['intersection_area_m2'] - 4.) < 1e-9
                            for item in result['sensor_results']))
        self.assertAlmostEqual(result['shared_intersection_area_m2'], 4.)
        self.assertAlmostEqual(result['union_intersection_area_m2'], 4.)
        self.assertAlmostEqual(result['outside_both_assumed_envelopes_area_m2'], 12.)

    def test_full_none_overlap_and_disjoint_envelopes(self):
        full = self.evaluate(self.face(x_m=.1, bottom_z_m=-.05, width_m=.1, height_m=.1))
        self.assertAlmostEqual(full['shared_intersection_area_m2'], .01)
        none = self.evaluate(self.face(x_m=1., center_y_m=8., width_m=2.))
        self.assertAlmostEqual(none['union_intersection_area_m2'], 0.)
        disjoint = [self.sensor('left'), self.sensor('right')]
        disjoint[0]['origin'][1] = -3.
        disjoint[1]['origin'][1] = 3.
        result = self.evaluate(self.face(width_m=2.), disjoint)
        self.assertAlmostEqual(result['shared_intersection_area_m2'], 0.)

    def test_yaw_mirror_and_tangent_are_finite(self):
        sensors = [self.sensor('right'), self.sensor('left')]
        sensors[0].update(origin=[-.01905, -.0508, .15875], yaw_degrees=-20.)
        sensors[1].update(origin=[-.01905, .0508, .15875], yaw_degrees=20.)
        result = self.evaluate(self.face(x_m=.1524, center_y_m=0., bottom_z_m=0., width_m=.254, height_m=.127), sensors)
        areas = [item['intersection_area_m2'] for item in result['sensor_results']]
        self.assertAlmostEqual(areas[0], areas[1], places=9)
        p0 = result['sensor_results'][0]['intersection_polygon_yz_m']
        p1 = result['sensor_results'][1]['intersection_polygon_yz_m']
        self.assertEqual(sorted(round(p[0], 8) for p in p0), sorted(round(-p[0], 8) for p in p1))

    def test_result_schema_and_all_authority_is_stopped(self):
        result = self.evaluate()
        required = {'face_area_m2', 'sensor_results', 'shared_intersection_area_m2',
                                       'union_intersection_area_m2', 'outside_both_assumed_envelopes_area_m2',
                                       'model_only', 'assumed_only', 'geometry_usable', 'coverage_qualified',
                                       'navigation_qualified', 'localization_qualified', 'source_binding_verified',
                                       'motion_authorized', 'physical_reference_verified', 'runtime_changed',
                                       'decision', 'stop', 'actuator_command', 'common_metric_grid',
                                       'hardware_actuator_connected'}
        self.assertTrue(required <= set(result))
        self.assertTrue(result['model_only'] and result['assumed_only'])
        self.assertEqual(result['decision'], 'STOP')
        self.assertTrue(result['stop'])
        self.assertEqual(result['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
        self.assertIsNone(result['common_metric_grid'])
        authority = ('geometry_usable', 'coverage_qualified', 'navigation_qualified',
                     'localization_qualified', 'source_binding_verified', 'motion_authorized',
                     'physical_reference_verified', 'runtime_changed', 'hardware_actuator_connected')
        self.assertTrue(all(result[key] is False for key in authority))
        self.assertEqual({item['name'] for item in result['sensor_results']}, {'front', 'rear'})
        self.assertTrue(all(set(item) >= {'name', 'intersection_area_m2', 'intersection_polygon_yz_m'}
                            for item in result['sensor_results']))

    def test_rejects_frame_shape_types_nonfinite_bounds_and_duplicates(self):
        bad_faces = [self.face(x_m=True), self.face(x_m='1'), self.face(width_m=0.), self.face(height_m=float('nan')),
                     self.face(center_y_m=11.), {'x_m': 1.}]
        for bad in bad_faces:
            with self.subTest(bad=bad):
                with self.assertRaises((TypeError, ValueError)):
                    self.evaluate(bad)
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(frame_id='base_footprint')
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(sensors=[self.sensor(), self.sensor('front')])

    def test_rejects_sensor_count_and_extra_fields(self):
        for sensors in ([], [self.sensor('a')], [self.sensor('a'), self.sensor('b'), self.sensor('c')]):
            with self.assertRaises((TypeError, ValueError)):
                self.evaluate(sensors=sensors)
        bad_face = self.face(extra=1)
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(bad_face)
        bad_sensor = self.sensor('a')
        bad_sensor['extra'] = 1
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(sensors=[bad_sensor, self.sensor('b')])

    def test_rejects_sensor_schema_values_and_aliases_inputs(self):
        base = [self.sensor('a'), self.sensor('b')]
        cases = [(0, 'name', ''), (0, 'origin', [0., 0.]), (0, 'origin', [11., 0., 0.]),
                 (0, 'yaw_degrees', 181.), (0, 'horizontal_fov_degrees', 0.),
                 (0, 'vertical_fov_degrees', float('inf'))]
        for index, key, value in cases:
            candidate = copy.deepcopy(base)
            candidate[index][key] = value
            with self.subTest(key=key, value=value):
                with self.assertRaises((TypeError, ValueError)):
                    self.evaluate(sensors=candidate)
        candidate = self.face()
        sensors = [self.sensor('a'), self.sensor('b')]
        result = self.evaluate(candidate, sensors)
        candidate['x_m'] = 9.; sensors[0]['origin'][0] = 9.
        self.assertEqual(result['face_area_m2'], 16.)
        self.assertEqual(result['sensor_results'][0]['name'], 'a')

    def test_outputs_do_not_alias_input_geometry_or_polygons(self):
        face, sensors = self.face(), [self.sensor('a'), self.sensor('b')]
        result = self.evaluate(face, sensors)
        result['sensor_results'][0]['intersection_polygon_yz_m'].append([99., 99.])
        self.assertEqual(face, self.face())
        self.assertEqual(sensors[0], self.sensor('a'))

    def test_mirror_sensor_is_not_forward_coverage(self):
        sensors = [self.sensor('forward'), self.sensor('rear')]
        sensors[1]['yaw_degrees'] = 180.
        result = self.evaluate(self.face(width_m=2.), sensors)
        self.assertAlmostEqual(result['sensor_results'][0]['intersection_area_m2'], 4.)
        self.assertAlmostEqual(result['sensor_results'][1]['intersection_area_m2'], 0.)
        self.assertAlmostEqual(result['union_intersection_area_m2'], 4.)

    def test_behind_sensor_and_apex_are_rejected_or_empty(self):
        sensors = [self.sensor('a'), self.sensor('b')]
        sensors[0]['origin'][0] = 2.
        result = self.evaluate(self.face(x_m=1., width_m=.1, height_m=.1), sensors)
        self.assertAlmostEqual(result['sensor_results'][0]['intersection_area_m2'], 0.)
        apex = self.evaluate(self.face(x_m=0., width_m=.1, height_m=.1), [self.sensor('a'), self.sensor('b')])
        self.assertTrue(all(item['intersection_area_m2'] == 0. for item in apex['sensor_results']))

    def test_forward_face_is_empty_when_both_origins_are_behind_it(self):
        sensors = [self.sensor('a'), self.sensor('b')]
        sensors[0]['origin'][0] = sensors[1]['origin'][0] = 2.
        result = self.evaluate(self.face(x_m=1., bottom_z_m=-.05, width_m=.1, height_m=.1), sensors)
        self.assertTrue(all(item['intersection_area_m2'] == 0. for item in result['sensor_results']))
        self.assertEqual(result['union_intersection_area_m2'], 0.)

    def test_tan90_overlap_and_disjoint_area_conservation(self):
        for offset, shared, union, outside in ((.5, 2., 6., 10.), (1., 0., 8., 8.)):
            sensors = [self.sensor('a'), self.sensor('b')]
            sensors[0]['origin'][1], sensors[1]['origin'][1] = offset, -offset
            result = self.evaluate(self.face(), sensors)
            self.assertAlmostEqual(result['shared_intersection_area_m2'], shared)
            self.assertAlmostEqual(result['union_intersection_area_m2'], union)
            self.assertAlmostEqual(result['outside_both_assumed_envelopes_area_m2'], outside)

    def test_narrower_fov_reduces_intersection(self):
        wide = self.evaluate()
        sensors = [self.sensor('a'), self.sensor('b')]
        for sensor in sensors:
            sensor['horizontal_fov_degrees'] = sensor['vertical_fov_degrees'] = 45.
        narrow = self.evaluate(sensors=sensors)
        self.assertLess(narrow['union_intersection_area_m2'], wide['union_intersection_area_m2'])

    def test_sensor_order_does_not_change_aggregate_geometry(self):
        sensors = [self.sensor('a'), self.sensor('b')]
        sensors[0]['origin'][1] = .5
        sensors[1]['origin'][1] = -.5
        first = self.evaluate(sensors=sensors)
        second = self.evaluate(sensors=list(reversed(sensors)))
        for key in ('shared_intersection_area_m2', 'union_intersection_area_m2',
                    'outside_both_assumed_envelopes_area_m2'):
            self.assertAlmostEqual(first[key], second[key])

    def test_inclusive_horizontal_fov_edge_keeps_thin_face_inside(self):
        center = 1. - 5e-13
        width = 1e-12
        sensors = [self.sensor('a'), self.sensor('b')]
        face = self.face(x_m=1., center_y_m=center, width_m=width,
                         bottom_z_m=0., height_m=1.)
        result = self.evaluate(face, sensors)
        represented_width = (center + width / 2.) - (center - width / 2.)
        expected = represented_width * 1.
        for item in result['sensor_results']:
            self.assertAlmostEqual(item['intersection_area_m2'], expected, delta=1e-16)
        self.assertAlmostEqual(result['union_intersection_area_m2'], expected, delta=1e-16)

    def test_face_endpoints_must_remain_bounded(self):
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(self.face(center_y_m=9.5, width_m=2.))
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(self.face(bottom_z_m=-10.1, height_m=2.))

    def test_rejects_huge_integer_nonfinite_and_boolean_sensor_scalars(self):
        for key, value in [('x_m', 10**100), ('center_y_m', float('inf')), ('bottom_z_m', float('-inf')),
                           ('width_m', True), ('height_m', 10**100)]:
            with self.subTest(key=key):
                with self.assertRaises((TypeError, ValueError)):
                    self.evaluate(self.face(**{key: value}))
        for key, value in [('yaw_degrees', True), ('horizontal_fov_degrees', float('nan')),
                           ('vertical_fov_degrees', 10**100)]:
            candidate = [self.sensor('a'), self.sensor('b')]
            candidate[0][key] = value
            with self.subTest(key=key):
                with self.assertRaises((TypeError, ValueError)):
                    self.evaluate(sensors=candidate)

    def test_rejects_origin_boolean_nonfinite_and_subclass_scalars(self):
        candidate = [self.sensor('a'), self.sensor('b')]
        candidate[0]['origin'] = [True, 0., 0.]
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(sensors=candidate)
        candidate[0]['origin'] = [float('nan'), 0., 0.]
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(sensors=candidate)

        class FloatSubclass(float):
            pass
        with self.assertRaises((TypeError, ValueError)):
            self.evaluate(self.face(x_m=FloatSubclass(1.)))

    def test_area_conservation(self):
        result = self.evaluate()
        self.assertAlmostEqual(result['outside_both_assumed_envelopes_area_m2'] +
                               result['union_intersection_area_m2'], result['face_area_m2'])


if __name__ == '__main__':
    unittest.main()
