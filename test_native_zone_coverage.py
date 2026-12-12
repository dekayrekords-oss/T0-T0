import copy
import unittest

from native_zone_coverage import summarize_native_zones, FLAGS


def layer(*, grid=None, valid=True, identity=True, **changes):
    grid = [[1000] * 8 for _ in range(8)] if grid is None else grid
    known = sum(v is not None for row in grid for v in row)
    result = dict(native_frame='tof_robot_right_unverified_row_col', rows=8, cols=8,
        payload_valid=valid, grid_mm=grid if valid else None,
        valid_cells=known if valid else 0, unknown_cells=64-known if valid else 64,
        age_s_at_snapshot=.1, **{key: False for key in FLAGS})
    if identity:
        result.update(usb_serial='R', observed_mount_label='robot_right')
    result.update(changes)
    return result


def samples(*layers):
    return [{'sequence': i+1, 'layer': value} for i, value in enumerate(layers)]


class NativeZoneTests(unittest.TestCase):
    def run_summary(self, records, **changes):
        args = dict(expected_serial='R', expected_mount='robot_right')
        args.update(changes)
        return summarize_native_zones(records, **args)

    def test_known_unknown_near_counts_exclude_withheld(self):
        grid = [[None]*8 for _ in range(8)]
        grid[0][0] = 250
        result = self.run_summary(samples(layer(), layer(grid=grid), layer(valid=False)))
        self.assertEqual((result['valid_samples'], result['withheld_samples']), (2, 1))
        self.assertEqual(result['zones'][0]['near_count'], 1)
        self.assertEqual(result['zones'][1]['unknown_count'], 1)
        self.assertFalse(result['persistent_unknown_mask'][0])

    def test_withheld_without_identity_is_not_optical_unknown(self):
        result = self.run_summary(samples(layer(valid=False, identity=False)))
        self.assertEqual(result['withheld_sequences'], [1])
        self.assertIsNone(result['persistent_unknown_mask'])
        self.assertTrue(all(z['unknown_count'] == 0 for z in result['zones']))

    def test_measured_all_unknown_has_true_mask(self):
        result = self.run_summary(samples(layer(grid=[[None]*8 for _ in range(8)])))
        self.assertEqual(result['valid_samples'], 1)
        self.assertTrue(all(result['persistent_unknown_mask']))
        self.assertTrue(all(z['unknown_count'] == 1 for z in result['zones']))

    def test_empty_input_has_no_optical_denominator(self):
        result = self.run_summary([])
        self.assertIsNone(result['threshold_samples'])
        self.assertIsNone(result['persistent_known_mask'])

    def test_withheld_expired_age_permitted_without_renewal(self):
        for age in (None, 1., 10.):
            result = self.run_summary(samples(layer(valid=False, identity=False, age_s_at_snapshot=age)))
            self.assertEqual(result['valid_samples'], 0)
            self.assertFalse(result['current_freshness_claim'])

    def test_withheld_grid_or_count_rejected(self):
        for patch in ({'grid_mm': [[None]*8 for _ in range(8)]}, {'valid_cells': 1},
                      {'unknown_cells': True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.run_summary(samples(layer(valid=False, **patch)))

    def test_missing_or_extra_layer_keys_rejected(self):
        for change in ('missing', 'extra', 'one_identity'):
            value = layer()
            if change == 'missing':
                del value['rows']
            elif change == 'extra':
                value['extra'] = 1
            else:
                del value['usb_serial']
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.run_summary(samples(value))

    def test_wrong_serial_mount_and_frame_rejected(self):
        for patch in ({'usb_serial': 'X'}, {'observed_mount_label': 'robot_left'},
                      {'native_frame': 'tof_robot_left_unverified_row_col'}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.run_summary(samples(layer(**patch)))

    def test_valid_payload_requires_identity(self):
        with self.assertRaises(ValueError):
            self.run_summary(samples(layer(identity=False)))

    def test_dimensions_and_counts_are_strict_integers(self):
        for key, value in (('rows', 8.), ('cols', 8.), ('valid_cells', 64.),
                           ('unknown_cells', False), ('payload_valid', 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.run_summary(samples(layer(**{key: value})))

    def test_count_conservation_rejected(self):
        with self.assertRaises(ValueError):
            self.run_summary(samples(layer(valid_cells=63, unknown_cells=1)))

    def test_grid_values_and_shape_rejected(self):
        for value in (True, 19, 3501, float('nan'), 1000.):
            grid = [[1000]*8 for _ in range(8)]
            grid[0][0] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.run_summary(samples(layer(grid=grid)))
        value = layer()
        value['grid_mm'][0].append(1000)
        with self.assertRaises(ValueError):
            self.run_summary(samples(value))

    def test_all_flags_must_be_explicit_false(self):
        for key in FLAGS:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.run_summary(samples(layer(**{key: True})))

    def test_age_boundary_nonfinite_bool_and_huge_integer_rejected(self):
        for age in (1., -.001, True, float('nan'), float('inf'), 10**1000):
            with self.subTest(age_type=type(age).__name__), self.assertRaises(ValueError):
                self.run_summary(samples(layer(age_s_at_snapshot=age)))

    def test_limits_and_expected_identity_rejected(self):
        for kwargs in ({'max_age_s': 10**1000}, {'persistence_fraction': 10**1000},
                       {'expected_serial': ''}, {'expected_serial': 'x\n'},
                       {'expected_mount': 'left'}, {'near_mm': (0, 500)},
                       {'persistence_fraction': 0}, {'max_age_s': 1.01}):
            with self.subTest(keys=list(kwargs)), self.assertRaises(ValueError):
                self.run_summary(samples(layer()), **kwargs)

    def test_sequence_bounds_order_and_schema_rejected(self):
        for sequence in (0, True, 10**9+1):
            with self.subTest(sequence=sequence), self.assertRaises(ValueError):
                self.run_summary([{'sequence': sequence, 'layer': layer()}])
        with self.assertRaises(ValueError):
            self.run_summary([{'sequence': 1, 'layer': layer()}]*2)
        with self.assertRaises(ValueError):
            self.run_summary([{'sequence': 1, 'layer': layer(), 'extra': 1}])

    def test_maximum_size_and_oversize_bound(self):
        value = layer(valid=False, identity=False)
        result = self.run_summary([{'sequence': i+1, 'layer': value} for i in range(4096)])
        self.assertEqual(result['withheld_samples'], 4096)
        with self.assertRaises(ValueError):
            self.run_summary([{'sequence': 1, 'layer': value}]*4097)

    def test_threshold_rounding_and_range_endpoints(self):
        grid = [[200]*8 for _ in range(8)]
        result = self.run_summary(samples(layer(grid=grid), layer(grid=grid), layer()),
                                  persistence_fraction=.8)
        self.assertEqual(result['threshold_samples'], 3)
        self.assertEqual(result['zones'][0]['near_count'], 2)
        self.assertTrue(all(result['persistent_known_mask']))

    def test_no_mutation_and_no_authority_even_all_known(self):
        records = samples(layer())
        before = copy.deepcopy(records)
        result = self.run_summary(records)
        result['zones'][0]['known_count'] = -1
        self.assertEqual(records, before)
        self.assertEqual(self.run_summary(records)['zones'][0]['known_count'], 1)
        self.assertTrue(all(v is False for v in result['authority'].values()))
        self.assertIsNone(result['common_metric_grid'])
        self.assertFalse(result['free_space_inferred'])


if __name__ == '__main__':
    unittest.main()
