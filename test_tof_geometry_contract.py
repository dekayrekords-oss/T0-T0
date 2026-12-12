"""Offline adversarial tests for the unverified ToF geometry-model contract."""
import copy
import math
import unittest

from tof_geometry_contract import (AUTHORITY, CONVENTION, FRAME, KIND,
                                   RANGE_SEMANTICS, SCHEMA, manifest_digest,
                                   validate_tof_geometry)


def model_contract():
    boards = []
    for board, serial, mount in (
            ('1', 'E66554A14B174023', 'robot_right'),
            ('2', 'E66554A14B623A23', 'robot_left')):
        rays = []
        for row in range(8):
            for col in range(8):
                yaw = (col - 3.5) * .01
                pitch = (row - 3.5) * .01
                x = math.cos(pitch) * math.cos(yaw)
                rays.append(dict(raw_row=row, raw_col=col,
                    direction_base_xyz=[x, math.cos(pitch) * math.sin(yaw), math.sin(pitch)],
                    angular_half_width_rad=.01))
        boards.append(dict(board=board, usb_serial=serial,
            observed_mount_label=mount, source_config_sha256=board * 64,
            mount_revision='synthetic-fixture-' + board,
            origin_xyz_m=[.1, .02 if board == '1' else -.02, .05],
            origin_uncertainty_m=.01, ray_uncertainty_rad=.02,
            range_uncertainty_mm=25., rays=rays,
            evidence_ids=['fixture-' + board]))
    return dict(schema=SCHEMA, kind=KIND, frame_id=FRAME,
                coordinate_convention=CONVENTION, range_semantics=RANGE_SEMANTICS,
                boards=boards)


def expected_for(contract):
    return dict(schema=SCHEMA, kind=KIND, frame_id=FRAME,
                coordinate_convention=CONVENTION, range_semantics=RANGE_SEMANTICS,
                manifest_sha256=manifest_digest(contract), pins={
                    board['board']: {key: board[key] for key in
                                     ('usb_serial', 'observed_mount_label',
                                      'source_config_sha256', 'mount_revision')}
                    for board in contract['boards']})


class ToFGeometryContractTests(unittest.TestCase):
    def assert_stop_only(self, result):
        self.assertEqual(result['decision'], 'STOP')
        self.assertTrue(result['stop'])
        self.assertEqual(result['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
        self.assertIsNone(result['common_metric_grid'])
        self.assertTrue(result['model_only'])
        self.assertEqual(result['provenance'], 'UNVERIFIED_MODEL')
        self.assertTrue(all(result[key] is False for key in AUTHORITY))

    def test_missing_geometry_is_stopped(self):
        result = validate_tof_geometry(None, expected={})
        self.assert_stop_only(result)
        self.assertFalse(result['contract_valid'])
        self.assertEqual(result['reason'], 'missing geometry')

    def test_complete_synthetic_model_is_still_unverified_and_detached(self):
        contract = model_contract()
        source = copy.deepcopy(contract)
        result = validate_tof_geometry(contract, expected=expected_for(contract))
        self.assert_stop_only(result)
        self.assertTrue(result['contract_valid'])
        self.assertEqual(contract, source)
        result['manifest']['boards'][0]['origin_xyz_m'][0] = 9.
        self.assertEqual(contract, source)

    def test_swapped_identity_config_and_manifest_hash_are_rejected(self):
        contract = model_contract()
        for mutate in ('serial', 'mount', 'config', 'hash'):
            with self.subTest(mutate=mutate):
                candidate, expected = copy.deepcopy(contract), expected_for(contract)
                if mutate == 'serial':
                    candidate['boards'][0]['usb_serial'] = candidate['boards'][1]['usb_serial']
                elif mutate == 'mount':
                    candidate['boards'][0]['observed_mount_label'] = 'robot_left'
                elif mutate == 'config':
                    candidate['boards'][0]['source_config_sha256'] = 'f' * 64
                else:
                    expected['manifest_sha256'] = '0' * 64
                result = validate_tof_geometry(candidate, expected=expected)
                self.assert_stop_only(result)
                self.assertFalse(result['contract_valid'])

    def test_missing_duplicate_and_wrong_ray_layout_is_rejected(self):
        contract = model_contract()
        for mutate in ('short', 'duplicate', 'bad_index'):
            with self.subTest(mutate=mutate):
                candidate = copy.deepcopy(contract)
                if mutate == 'short':
                    candidate['boards'][0]['rays'].pop()
                elif mutate == 'duplicate':
                    candidate['boards'][0]['rays'][1]['raw_col'] = 0
                else:
                    candidate['boards'][0]['rays'][0]['raw_row'] = 8
                result = validate_tof_geometry(candidate, expected=expected_for(contract))
                self.assertFalse(result['contract_valid'])
                self.assert_stop_only(result)

    def test_nonunit_nonfinite_huge_bool_and_oversize_values_are_rejected(self):
        contract = model_contract()
        cases = {
            'nonunit': lambda c: c['boards'][0]['rays'][0].update(direction_base_xyz=[.5, 0., 0.]),
            'nonfinite': lambda c: c['boards'][0]['rays'][0].update(angular_half_width_rad=float('nan')),
            'huge': lambda c: c['boards'][0].update(origin_xyz_m=[11., 0., 0.]),
            'bool': lambda c: c['boards'][0].update(origin_uncertainty_m=True),
            'oversize': lambda c: c['boards'][0].update(evidence_ids=['x' * 161]),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                candidate = copy.deepcopy(contract)
                mutate(candidate)
                result = validate_tof_geometry(candidate, expected=expected_for(contract))
                self.assertFalse(result['contract_valid'])
                self.assert_stop_only(result)

    def test_expected_schema_must_be_exact_and_manifest_digest_is_bounded(self):
        contract = model_contract()
        expected = expected_for(contract)
        expected['extra'] = None
        self.assertFalse(validate_tof_geometry(contract, expected=expected)['contract_valid'])
        bad = copy.deepcopy(contract)
        bad['boards'].append(copy.deepcopy(bad['boards'][0]))
        with self.assertRaises(ValueError):
            manifest_digest(bad)

    def test_wrong_pin_rejected(self):
        contract = model_contract()
        expected = expected_for(contract)
        expected['pins']['1']['mount_revision'] = 'different-revision'
        result = validate_tof_geometry(contract, expected=expected)
        self.assertFalse(result['contract_valid'])
        self.assert_stop_only(result)

    def test_huge_integer_is_rejected_by_digest_and_validator(self):
        contract = model_contract()
        contract['boards'][0]['range_uncertainty_mm'] = 10 ** 1000
        with self.assertRaises(ValueError):
            manifest_digest(contract)
        self.assertFalse(validate_tof_geometry(contract,
                         expected=expected_for(model_contract()))['contract_valid'])

    def test_permuted_but_complete_raster_is_rejected(self):
        contract = model_contract()
        contract['boards'][0]['rays'][0], contract['boards'][0]['rays'][1] = (
            contract['boards'][0]['rays'][1], contract['boards'][0]['rays'][0])
        self.assertFalse(validate_tof_geometry(contract,
                         expected=expected_for(model_contract()))['contract_valid'])

    def test_oversize_expected_pins_are_rejected_before_key_traversal(self):
        contract = model_contract()
        expected = expected_for(contract)
        expected['pins']['extra'] = copy.deepcopy(expected['pins']['1'])
        self.assertFalse(validate_tof_geometry(contract, expected=expected)['contract_valid'])

    def test_boolean_raster_index_is_rejected(self):
        contract = model_contract()
        contract['boards'][0]['rays'][0]['raw_row'] = False
        self.assertFalse(validate_tof_geometry(contract,
                         expected=expected_for(model_contract()))['contract_valid'])

    def test_unknown_contract_field_is_rejected(self):
        contract = model_contract()
        contract['untrusted_extra'] = 'ignored fields are not allowed'
        self.assertFalse(validate_tof_geometry(contract,
                         expected=expected_for(model_contract()))['contract_valid'])

    def test_arbitrary_mount_label_is_rejected_in_contract_and_expected_pin(self):
        contract = model_contract()
        contract['boards'][0]['observed_mount_label'] = 'somewhere_else'
        self.assertFalse(validate_tof_geometry(contract,
                         expected=expected_for(model_contract()))['contract_valid'])
        expected = expected_for(model_contract())
        expected['pins']['1']['observed_mount_label'] = 'somewhere_else'
        self.assertFalse(validate_tof_geometry(model_contract(), expected=expected)['contract_valid'])


if __name__ == '__main__':
    unittest.main()
