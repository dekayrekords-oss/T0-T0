import math
import os
from pathlib import Path
import tempfile
import unittest

import roam_sensor_preview as preview


BOOT = '12345678-1234-5678-1234-567812345678'
RIGHT, LEFT = preview.IDENTITIES['robot_right'], preview.IDENTITIES['robot_left']


def sensor_snapshot():
    return {'scan': {'ranges': [1.0] * 60, 'angle_min': -3.0,
                     'angle_increment': .1, 'age_s': .1},
            'tof': [
                {'board': '1', 'usb_serial': RIGHT, 'fresh': True, 'connected': True,
                 'age_s': .1, 'grid_mm': [[500] * 8 for _ in range(8)], 'observed_mount_label': 'robot_right',
                 'location_identified': True},
                {'board': '2', 'usb_serial': LEFT, 'fresh': True, 'connected': True,
                 'age_s': .1, 'grid_mm': [[600] * 8 for _ in range(8)], 'observed_mount_label': 'robot_left',
                 'location_identified': True}],
            'orientation_verified': True}


def runtime(now=100.0, **power):
    sample = {'sampled_at': now - .1, 'voltage_v': 19.0, 'valid': True,
              'failures': 0, 'movement_inhibited': False, 'shutdown_requested': False}
    sample.update(power)
    return {'host': 'toto-orin', 'boot': BOOT, 'observed_at': now,
            'power': sample, 'motion_enabled': False, 'firmware_block': True,
            'movement_fault_present': False}


class PreviewTests(unittest.TestCase):
    def run_preview(self, snapshots=None, runtimes=None, clock=None, sleep=None, **kw):
        snapshots = iter(snapshots or [sensor_snapshot()] * kw.get('samples', 2))
        runtimes = iter(runtimes or [runtime()] * (2 * kw.get('samples', 2)))
        return preview.run_preview(lambda: next(snapshots), lambda: next(runtimes),
                                   expected_boot=BOOT, clock=clock or (lambda: 10.0),
                                   sleep=sleep or (lambda _: None), **kw)

    def test_two_valid_samples_complete_but_never_authorize(self):
        report = self.run_preview(samples=2)
        self.assertTrue(report['completed']); self.assertEqual(len(report['records']), 2)
        self.assertFalse(report['motion_authorized']); self.assertFalse(report['navigation_valid'])
        self.assertFalse(report['records'][0]['evidence']['geometry_usable'])
        self.assertTrue(report['records'][0]['evidence']['sensor_payloads_valid'])

    def test_no_side_effects_and_power_distinctions(self):
        sleeps = []
        report = self.run_preview(samples=1, sleep=lambda value: sleeps.append(value))
        self.assertEqual((report['motor_commands_sent'], report['serial_opened'], report['services_started']), (0, False, False))
        self.assertTrue(report['records'][0]['power']['fresh_valid'])
        for changes, expected in [({'valid': False}, False), ({'failures': 1}, False),
                                  ({'voltage_v': 17.3}, False), ({'movement_inhibited': True}, False),
                                  ({'shutdown_requested': True}, False), ({'sampled_at': 99.0}, False),
                                  ({'voltage_v': float('nan')}, False),
                                  ({'failures': False}, False), ({'valid': 1}, False),
                                  ({'voltage_v': True}, False),
                                  ({'voltage_v': 10 ** 1000}, False),
                                  ({'sampled_at': 1e308}, False)]:
            self.assertEqual(preview.power_evidence(runtime(**changes))['fresh_valid'], expected)
        self.assertIsNone(preview.power_evidence(runtime(now=1e308, sampled_at=-1e308))['age_s'])

    def test_age_snapshot_only_increases_valid_ages(self):
        state = sensor_snapshot(); out = preview.age_snapshot(state, .2)
        self.assertAlmostEqual(out['scan']['age_s'], .31); self.assertAlmostEqual(out['tof'][0]['age_s'], .31)
        for age in (-1, float('nan'), float('inf')):
            state = sensor_snapshot(); state['scan']['age_s'] = age
            actual = preview.age_snapshot(state, .2)['scan']['age_s']
            self.assertTrue(math.isnan(actual) if math.isnan(age) else actual == age)
        with self.assertRaises(ValueError): preview.age_snapshot(sensor_snapshot(), float('nan'))

    def test_json_rejects_malformed_duplicate_oversize_and_nonfinite(self):
        for raw in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}', '{'):
            with self.assertRaises((ValueError, TypeError)): preview.decode_json(raw)
        with self.assertRaises(ValueError): preview.decode_json('x' * (preview.MAX_BYTES + 1))

    def test_redirect_refused(self):
        with self.assertRaises(ValueError): preview.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other/')

    def test_credential_read_is_bounded_and_regular(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'credential'
            path.write_bytes(b' test-value\n')
            self.assertEqual(preview.local_password(path), 'test-value')
            for value in (b'x' * 4097, b' \n', b'\xff'):
                path.write_bytes(value)
                with self.assertRaises(ValueError):
                    preview.local_password(path)
            alias = Path(directory) / 'alias'
            alias.symlink_to(path)
            with self.assertRaises(OSError):
                preview.local_password(alias)
            with self.assertRaises((OSError, ValueError)):
                preview.local_password(Path(directory))
            fifo = Path(directory) / 'fifo'
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                preview.local_password(fifo)

    def test_policy_identity_checks_fail_before_success(self):
        for changes in ({'host': 'other'}, {'boot': 'old'}, {'motion_enabled': True}, {'firmware_block': False}):
            report = self.run_preview(runtimes=[dict(runtime(), **changes)] * 2, samples=1)
            self.assertFalse(report['completed']); self.assertEqual(report['records'], [])

    def test_clock_backward_nonfinite_and_fetch_delay_fail(self):
        for values in ([10, 9, 9], [10, float('nan'), float('nan')], [10, 10, 13]):
            report = self.run_preview(samples=1, clock=iter(values).__next__)
            self.assertFalse(report['completed']); self.assertEqual(report['records'], [])

    def test_partial_failure_retains_records(self):
        report = self.run_preview(samples=2, snapshots=[sensor_snapshot(), []])
        self.assertFalse(report['completed']); self.assertEqual(len(report['records']), 1)

    def test_sample_budget_rejects_bool_and_out_of_range(self):
        for samples in (True, 0, 21):
            with self.assertRaises(ValueError): self.run_preview(samples=samples)


if __name__ == '__main__':
    unittest.main()
