"""Focused tests for the receive-only live sensor runner helpers."""
import hashlib
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import live_sensor_shadow_run as runner


class LiveRunnerHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name, value):
        p = os.path.join(self.root, name)
        with open(p, "wb") as f:
            f.write(value)
        return p

    def test_read_bounded_requires_regular_nofollow_and_limit(self):
        p = self.path("ok", b"abc")
        self.assertEqual(runner.read_bounded(p, 3), b"abc")
        with self.assertRaises(ValueError):
            runner.read_bounded(p, 2)
        link = os.path.join(self.root, "link")
        os.symlink(p, link)
        with self.assertRaises((OSError, ValueError)):
            runner.read_bounded(link, 10)
        with self.assertRaises((OSError, ValueError)):
            runner.read_bounded(self.root, 10)

    def test_read_bounded_rejects_growth_and_oversize(self):
        p = self.path("large", b"0123456789")
        with self.assertRaises(ValueError):
            runner.read_bounded(p, 4)

    def test_observe_runtime_reads_actual_flags_fault_and_hash(self):
        paths = {k: self.path(k, v) for k, v in {
            "config": b'{"motion_enabled": false}',
            "boot": b'boot-7\n',
            "firmware": b'{"firmware_block": true}',
            "drive_gate": b'{"drive_gate_absent": true}',
            "fault": b'{"active": true, "generation": "g1"}',
        }.items()}
        snap = runner.observe_runtime(paths=paths, hostname=lambda: "host-x", clock=lambda: 12.5)
        self.assertEqual(snap["host"], "host-x")
        self.assertEqual(snap["boot"], "boot-7")
        self.assertFalse(snap["motion_enabled"])
        self.assertTrue(snap["firmware_block"])
        self.assertFalse(snap["drive_gate_absent"])
        self.assertTrue(snap["fault_active"])
        with open(paths["fault"], "rb") as fault_file:
            self.assertEqual(snap["fault_sha256"], hashlib.sha256(fault_file.read()).hexdigest())

    def test_observe_runtime_missing_and_drive_gate_presence_are_safe(self):
        paths = {"config": self.path("config", b'{"motion_enabled": true}'),
                 "boot": self.path("boot", b'b\n'),
                 "firmware": self.path("firmware", b'{"firmware_block":true}'),
                 "fault": self.path("fault", b'{"active":false}'),
                 "drive_gate": os.path.join(self.root, "does-not-exist")}
        snap = runner.observe_runtime(paths=paths, hostname=lambda: "h", clock=lambda: 1.0)
        self.assertTrue(snap["motion_enabled"])
        self.assertTrue(snap["drive_gate_absent"])
        self.assertTrue(snap["fault_active"])

    def test_image_and_scan_specs_bound_ros_like_messages(self):
        stamp = SimpleNamespace(sec=2, nanosec=500000000)
        msg = SimpleNamespace(header=SimpleNamespace(stamp=stamp, frame_id="depth"),
                              data=bytearray(b"\x01\x02"), width=1, height=1,
                              encoding="16UC1", step=2, is_bigendian=0)
        spec = runner.image_spec(msg)
        self.assertEqual(spec["data"], b"\x01\x02")
        self.assertEqual(spec["source_stamp_s"], 2.5)
        self.assertIs(spec["is_bigendian"], False)
        scan = SimpleNamespace(header=SimpleNamespace(stamp=stamp, frame_id="laser"),
                               ranges=[1.0] * 50, angle_min=0.0, angle_increment=.1,
                               range_min=.02, range_max=5.0, scan_time=.1)
        self.assertEqual(runner.scan_spec(scan)["ranges"], [1.0] * 50)
        with self.assertRaises((ValueError, TypeError)):
            runner.image_spec(SimpleNamespace(data=b"x" * (2**24), width=1, height=1,
                                               encoding="x", step=1, is_bigendian=0,
                                               header=SimpleNamespace(stamp=stamp, frame_id="x")))

    def test_invalid_endian_and_scan_payloads_rejected(self):
        stamp = SimpleNamespace(sec=0, nanosec=0)
        base = dict(header=SimpleNamespace(stamp=stamp, frame_id="d"), data=b"x",
                    width=1, height=1, encoding="x", step=1)
        with self.assertRaises((ValueError, TypeError)):
            runner.image_spec(SimpleNamespace(**base, is_bigendian=2))
        with self.assertRaises((ValueError, TypeError)):
            runner.scan_spec(SimpleNamespace(header=base["header"], ranges=[1.0] * 10001,
                                             angle_min=0., angle_increment=.1,
                                             range_min=.1, range_max=2., scan_time=.1))

    def test_runtime_identity_ignores_sample_time(self):
        a = {"host": "h", "boot": "b", "motion_enabled": False,
             "firmware_block": True, "drive_gate_absent": True,
             "fault_sha256": "a" * 64, "fault_active": True,
             "sampled_at_monotonic": 1.0}
        b = dict(a, sampled_at_monotonic=99.0)
        self.assertEqual(runner.runtime_identity(a), runner.runtime_identity(b))

    def test_ros_environment_rejects_wrong_environment(self):
        with patch.dict(os.environ, {"ROS_DISTRO": "wrong"}, clear=True):
            with self.assertRaises((RuntimeError, EnvironmentError, ValueError)):
                runner.require_ros_environment()

    def test_native_option_wires_receiver_only_no_publisher_api(self):
        # Fake ROS surface deliberately has no publisher/device/serial methods.
        tick = [100.]
        topics = []
        node = SimpleNamespace(
            create_subscription=lambda typ, topic, callback, qos: topics.append(topic),
            get_clock=lambda: SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=10**12)),
            count_publishers=lambda topic: int(topic in ('/scan', '/depth/image_raw')),
            destroy_node=MagicMock())
        ros = SimpleNamespace(init=MagicMock(), shutdown=MagicMock(),
            spin_once=lambda n, timeout_sec: tick.__setitem__(0, tick[0]+.5))
        qos = SimpleNamespace(QoSProfile=lambda **kwargs: None,
            ReliabilityPolicy=SimpleNamespace(BEST_EFFORT=1),
            DurabilityPolicy=SimpleNamespace(VOLATILE=1),
            HistoryPolicy=SimpleNamespace(KEEP_LAST=1))
        modules = {'rclpy': ros, 'rclpy.node': SimpleNamespace(Node=lambda *args, **kwargs: node),
                   'rclpy.qos': qos, 'sensor_msgs': SimpleNamespace(),
                   'sensor_msgs.msg': SimpleNamespace(Image=object, LaserScan=object)}
        def runtime():
            return dict(host='toto-orin', boot='test-boot', motion_enabled=False,
                        firmware_block=True, drive_gate_absent=True, fault_sha256='a'*64,
                        fault_active=True, sampled_at_monotonic=tick[0])
        with patch.dict('sys.modules', modules), patch.object(runner, 'require_ros_environment'), \
             patch.object(runner, 'observe_runtime', side_effect=runtime), \
             patch.object(runner.time, 'monotonic', side_effect=lambda: tick[0]), \
             patch.object(runner, 'tof_records', return_value=[]), \
             patch.object(runner, 'emit') as emit, \
             patch('live_sensor_shadow.LiveSensorShadow') as bridge:
            bridge.return_value.evaluate.return_value = dict(bridge_fault=None, decision='STOP',
                actuator_command={'left_m_s': 0., 'right_m_s': 0.})
            rc = runner.main(['--live-read-only', '--expected-boot', 'test-boot',
                              '--expected-fault-sha256', 'a'*64, '--duration', '1',
                              '--native-obstacle-view'])
        self.assertEqual(rc, 0)
        self.assertIs(bridge.call_args.kwargs['native_diagnostics'], True)
        self.assertEqual(topics, ['/depth/image_raw', '/scan'])
        summaries = [c.args[0] for c in emit.call_args_list if c.args[0].get('schema') == 'toto-live-sensor-shadow-summary-v1']
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]['application_publishers_created'], 0)
        self.assertIs(summaries[0]['serial_opened'], False)
        self.assertEqual(summaries[0]['actuator'], {'left_m_s': 0., 'right_m_s': 0.})
        self.assertTrue(all(c.args[0]['decision'] == 'STOP' for c in emit.call_args_list))
        node.destroy_node.assert_called_once()


if __name__ == "__main__":
    unittest.main()
