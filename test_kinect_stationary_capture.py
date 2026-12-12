import hashlib
import json
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest.mock import patch

from kinect_stationary_capture import (StationaryCapture, save_capture, AUTHORITY,
    require_ros_environment, validate_output_directory, ROS_ENV)
from test_kinect_depth_probe import BOOT, msg, runtime


def policy(**updates):
    result = runtime(drive_gate_absent=True)
    result.update(updates)
    return result


class CaptureTests(unittest.TestCase):
    def capture(self, samples=1, node_clock=lambda: 100.1):
        return StationaryCapture(BOOT, samples=samples, clock=lambda: 1., node_clock=node_clock)

    def test_exact_bytes_and_metadata(self):
        capture = self.capture()
        image = msg(1500, endian=True)
        metadata = capture.receive(image, policy)
        self.assertTrue(capture.completed)
        self.assertTrue(metadata['is_bigendian'])
        self.assertEqual(metadata['sha256'], hashlib.sha256(image.data).hexdigest())
        self.assertEqual(capture.frames[0]['data'], image.data)

    def test_ros_domain_and_local_transport_fail_closed(self):
        environment = {}
        require_ros_environment(environment)
        self.assertEqual(environment, ROS_ENV)
        require_ros_environment(environment)
        for key in ROS_ENV:
            with self.subTest(key=key):
                bad = dict(ROS_ENV, **{key:'unexpected'})
                with self.assertRaises(ValueError):
                    require_ros_environment(bad)

    def test_output_is_new_direct_child_of_private_evidence_parent(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp).resolve()
            output = parent/'stationary-depth-capture.ABC123'
            self.assertEqual(validate_output_directory(output, parent), output)
            for bad in (parent/'arbitrary', parent/'nested'/'stationary-depth-capture.ABC123',
                        parent.parent/'stationary-depth-capture.ABC123', Path('relative')):
                with self.assertRaises(ValueError):
                    validate_output_directory(bad,parent)
            output.mkdir()
            with self.assertRaises(ValueError):
                validate_output_directory(output,parent)

    def test_symlink_evidence_parent_or_output_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            real = root/'real'
            real.mkdir()
            link = root/'link'
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(ValueError):
                validate_output_directory(link/'stationary-depth-capture.ABC123',link)
            output = real/'stationary-depth-capture.ABC123'
            output.symlink_to(root/'missing')
            with self.assertRaises(ValueError):
                validate_output_directory(output,real)

    def test_freezes_mutable_ros_byte_array(self):
        raw = array('B', msg().data)
        capture = self.capture()
        capture.receive(msg(data=raw), policy)
        raw[0] = 1
        self.assertNotEqual(capture.frames[0]['data'][0], raw[0])

    def test_repeated_and_backward_stamps_are_terminal(self):
        for stamp in (100., 99.99):
            with self.subTest(stamp=stamp):
                capture = self.capture(samples=3)
                self.assertIsNotNone(capture.receive(msg(), policy))
                self.assertIsNone(capture.receive(msg(stamp=stamp), policy))
                self.assertIsNone(capture.receive(msg(stamp=100.05), policy))
                self.assertFalse(capture.completed)

    def test_bad_policy_before_analysis(self):
        for updates in ({'motion_enabled': True}, {'firmware_block': False},
                        {'boot': 'changed'}, {'drive_gate_absent': False}):
            with patch('kinect_depth_probe.assess_depth', side_effect=AssertionError('must not analyze')):
                capture = self.capture()
                self.assertIsNone(capture.receive(msg(), lambda: policy(**updates)))

    def test_policy_change_after_analysis(self):
        capture = self.capture()
        policies = iter((policy(), policy(), policy(motion_enabled=True)))
        self.assertIsNone(capture.receive(msg(), lambda: next(policies)))
        self.assertFalse(capture.completed)

    def test_stale_future_or_malformed_rejected(self):
        for image in (msg(stamp=99.), msg(stamp=101.), msg(encoding='32FC1'),
                      msg(data=b'\x00'), msg(data=array('H', [1000])), msg(data='bad')):
            capture = self.capture()
            self.assertIsNone(capture.receive(image, policy))
            self.assertFalse(capture.completed)

    def test_bounds_and_endian(self):
        for samples in (True, 0, 4):
            with self.assertRaises(ValueError):
                self.capture(samples=samples)
        capture = self.capture()
        image = msg()
        image.is_bigendian = 2
        self.assertIsNone(capture.receive(image, policy))

    def test_clock_change_after_validation_is_rejected(self):
        for final in (float('nan'), float('inf'), 99., 101.):
            ticks = iter((100.1, 100.1, final))
            capture = self.capture(node_clock=lambda: next(ticks))
            self.assertIsNone(capture.receive(msg(), policy))
            self.assertFalse(capture.completed)

    def test_archive_exclusive_complete_and_authority(self):
        capture = self.capture()
        capture.receive(msg(), policy)
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / 'capture'
            result = save_capture(capture, directory, policy)
            self.assertTrue(result['completed'])
            self.assertEqual(result['evidence_kind'], 'offline_archive')
            self.assertEqual(result['frames'][0]['metadata']['sha256'],
                             hashlib.sha256((directory / 'frame-001.depth16').read_bytes()).hexdigest())
            self.assertEqual(json.loads((directory / 'manifest.json').read_text()), result)
            self.assertTrue(all(result[k] is False for k in AUTHORITY))
            with self.assertRaises(FileExistsError):
                save_capture(capture, directory, policy)

    def test_incomplete_and_changed_policy_cannot_save(self):
        capture = self.capture()
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / 'capture'
            with self.assertRaises(ValueError):
                save_capture(capture, directory, policy)
            self.assertFalse(directory.exists())
            capture.receive(msg(), policy)
            with self.assertRaises(ValueError):
                save_capture(capture, directory, lambda: policy(motion_enabled=True))
            self.assertFalse(directory.exists())

    def test_save_policy_change_retains_unaccepted_partial_data(self):
        capture = self.capture()
        capture.receive(msg(), policy)
        policies = iter((policy(), policy(motion_enabled=True)))
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / 'capture'
            with self.assertRaises(ValueError):
                save_capture(capture, directory, lambda: next(policies))
            self.assertTrue((directory / 'frame-001.depth16').is_file())
            self.assertFalse((directory / 'manifest.json').exists())


if __name__ == '__main__':
    unittest.main()
