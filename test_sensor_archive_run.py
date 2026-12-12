"""Run actual optional ROS runner ONLY against in-process fake transport."""
from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import sensor_archive_run as runner
from sensor_archive_session import ArchiveSession, digest, json_bytes, source_inventory, verify_archive
from test_sensor_archive_session import Rig, image, scan, BOOT, FAULT, SOURCE_NS


class FakeROS:
    def __init__(self):
        self.subscriptions, self.nodes, self.initializations, self.shutdowns = [], [], [], 0
        self.spins, self.silent, self.cleanup_error = 0, False, False
        owner = self
        class Node:
            def __init__(self, name, **kwargs):
                owner.nodes.append(dict(name=name, options=kwargs, destroyed=False))
            def create_subscription(self, kind, topic, callback, qos):
                owner.subscriptions.append((kind, topic, callback, qos))
            def create_publisher(self, *_args, **_kwargs):
                raise AssertionError('Application publisher forbidden')
            def get_clock(self):
                return types.SimpleNamespace(now=lambda: types.SimpleNamespace(nanoseconds=SOURCE_NS + 10**7))
            def destroy_node(self):
                owner.nodes[-1]['destroyed'] = True
                if owner.cleanup_error:
                    raise RuntimeError('synthetic node cleanup error')
        class QoS:
            def __init__(self, **kwargs):
                self.fields = kwargs
        self.modules = {}
        for name in ('rclpy', 'rclpy.node', 'rclpy.qos', 'sensor_msgs', 'sensor_msgs.msg'):
            self.modules[name] = types.ModuleType(name)
        root = self.modules['rclpy']
        root.init = lambda **kwargs: self.initializations.append(kwargs)
        root.ok = lambda: True
        root.spin_once = self.spin
        root.shutdown = self.shutdown
        self.modules['rclpy.node'].Node = Node
        qos = self.modules['rclpy.qos']
        qos.QoSProfile = QoS
        for key, flag in (('ReliabilityPolicy', 'BEST_EFFORT'), ('DurabilityPolicy', 'VOLATILE'),
                          ('HistoryPolicy', 'KEEP_LAST')):
            setattr(qos, key, types.SimpleNamespace(**{flag: flag}))
        self.modules['sensor_msgs.msg'].Image = type('Image', (), {})
        self.modules['sensor_msgs.msg'].LaserScan = type('LaserScan', (), {})

    def spin(self, node, timeout_sec):
        if timeout_sec != .02:
            raise AssertionError('Unbounded spin')
        self.spins += 1
        if self.silent:
            self.rig.now += 16 * 10**9
        elif self.spins <= 2:
            self.subscriptions[self.spins - 1][2](image() if self.spins == 1 else scan(SOURCE_NS + 1))

    def shutdown(self):
        self.shutdowns += 1


class ArchiveRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.rig, self.fake = Rig(self.temp.name), FakeROS()
        self.fake.rig = self.rig
        self.output = self.rig.parent / 'sensor-raw-capture.mockros1'
        self.setup = json_bytes(dict(schema='toto-raw-scene-description-v1',
            scene_label='synthetic transport only', reported_context={},
            placement_verified=False, motion_authorized=False))
        self.setup_path = self.rig.parent / 'sensor-raw-setup.mockros1.json'
        self.setup_path.write_bytes(self.setup)

    def tearDown(self):
        self.rig.close()
        self.temp.cleanup()

    def args(self):
        return ['capture', '--live-read-only', '--expected-boot', BOOT,
            '--expected-fault-sha256', FAULT, '--setup', str(self.setup_path),
            '--expected-setup-sha256', digest(self.setup), '--expected-code-sha256',
            digest(json_bytes(source_inventory())), '--output-dir', str(self.output), '--samples', '1']

    def execute(self):
        def construct(*args, **kwargs):
            kwargs.update(parent=self.rig.parent, runtime_reader=self.rig.runtime, clock=self.rig.clock)
            session = ArchiveSession(*args, **kwargs)
            self.rig.sessions.append(session)
            return session
        stdout = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, self.fake.modules))
            stack.enter_context(patch.object(runner, 'PARENT', self.rig.parent))
            stack.enter_context(patch.object(runner, 'ArchiveSession', side_effect=construct))
            stack.enter_context(patch.object(runner, 'require_ros_environment'))
            stack.enter_context(patch.object(runner.time, 'monotonic_ns', side_effect=self.rig.clock))
            stack.enter_context(redirect_stdout(stdout))
            status = runner.main(self.args())
        return status, json.loads(stdout.getvalue())

    def test_real_runner_fake_ros_only_two_receive_subscriptions(self):
        status, receipt = self.execute()
        self.assertEqual(status, 0)
        self.assertTrue(receipt['completed'])
        self.assertEqual([s[1] for s in self.fake.subscriptions], ['/depth/image_raw', '/scan'])
        self.assertEqual(self.fake.initializations, [dict(args=[])])
        self.assertEqual(self.fake.nodes[0]['options'], dict(enable_rosout=False,
            start_parameter_services=False, use_global_arguments=False))
        for _, _, _, qos in self.fake.subscriptions:
            self.assertEqual(qos.fields, dict(depth=1, history='KEEP_LAST',
                reliability='BEST_EFFORT', durability='VOLATILE'))
        self.assertTrue(self.fake.nodes[0]['destroyed'])
        self.assertEqual(self.fake.shutdowns, 1)
        self.assertTrue(all(session.fd is None for session in self.rig.sessions))
        report = verify_archive(self.output, receipt['manifest_sha256'])
        self.assertFalse(report['current_live_evidence'])
        self.assertFalse(report['authority']['motion_authorized'])

    def test_silence_deadline_retains_partial_attempt_and_closes(self):
        self.fake.silent = True
        status, receipt = self.execute()
        self.assertEqual(status, 1)
        self.assertFalse(receipt['completed'])
        self.assertTrue((self.output / 'attempt.json').is_file())
        self.assertTrue((self.output / 'failure.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())
        self.assertTrue(self.fake.nodes[0]['destroyed'])
        self.assertEqual(self.fake.shutdowns, 1)

    def test_guard_failure_prevents_ros_import_and_attempt(self):
        self.rig.updates = {'motion_enabled': True}
        status, receipt = self.execute()
        self.assertEqual(status, 1)
        self.assertFalse(receipt['completed'])
        self.assertEqual(self.fake.nodes, [])
        self.assertEqual(self.fake.initializations, [])
        self.assertFalse(self.output.exists())

    def test_cleanup_failure_cannot_emit_success(self):
        self.fake.cleanup_error = True
        status, receipt = self.execute()
        self.assertEqual(status, 1)
        self.assertFalse(receipt['completed'])
        self.assertEqual(self.fake.shutdowns, 1)
        failure = json.loads((self.output / 'failure.json').read_bytes())
        self.assertEqual(failure['commit_state'], 'unaccepted_after_receiver_cleanup_failure')
        self.assertIs(failure['manifest_may_exist_after_io_failure'], True)
        self.assertTrue((self.output / 'failure.json').exists())
        self.assertTrue(all(session.fd is None for session in self.rig.sessions))
        raw = (self.output / 'manifest.json').read_bytes()
        with self.assertRaises(ValueError):
            verify_archive(self.output, digest(raw))

    def test_wrong_software_hash_prevents_ros_and_attempt(self):
        real_args = self.args()
        real_args[real_args.index('--expected-code-sha256') + 1] = '0' * 64
        with patch.object(self, 'args', return_value=real_args):
            status, receipt = self.execute()
        self.assertEqual(status, 1)
        self.assertEqual(self.fake.nodes, [])
        self.assertFalse(self.output.exists())

    def test_fingerprint_does_not_initialize_ros(self):
        stdout = io.StringIO()
        with patch.dict(sys.modules, {'rclpy': None}), redirect_stdout(stdout):
            self.assertEqual(runner.main(['fingerprint']), 0)
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['source_inventory_sha256'], digest(json_bytes(source_inventory())))


if __name__ == '__main__':
    unittest.main()
