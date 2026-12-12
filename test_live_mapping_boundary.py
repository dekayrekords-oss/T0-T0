"""No ROS, no devices: map diagnostics never become planner inputs."""
import copy
import math
import unittest
from unittest.mock import patch
from live_sensor_shadow_run import MappingObserver
from test_live_sensor_shadow import Clock, BOOT, HASH, runtime, depth, scan, tofs
from live_sensor_shadow import LiveSensorShadow


class MapperStub:
    def __init__(self):
        self.inputs = []
    def ingest(self, spec):
        self.inputs.append(copy.deepcopy(spec))
    def snapshot(self):
        return dict(diagnostic_pose={'x': 9., 'y': 8., 'yaw': 0.},
                    mapping_qualified=True, motion_authorized=True)


class MappingBoundaryTests(unittest.TestCase):
    def test_detaches_input_and_does_not_reingest_without_new_callback(self):
        fake = MapperStub(); observer = MappingObserver(fake)
        raw = scan(Clock()); observer.receive(raw)
        raw['ranges'][0] = 9.
        first = observer.evaluate(); second = observer.evaluate()
        self.assertEqual(len(fake.inputs), 1)
        self.assertEqual(fake.inputs[0]['ranges'][0], 1.)
        self.assertEqual(first['raw_scan']['ranges'][0], 1.)
        self.assertIsNone(second['raw_scan'])

    def test_invalid_callback_withdraws_previous_sample(self):
        fake = MapperStub(); observer = MappingObserver(fake)
        observer.receive(scan(Clock())); observer.evaluate()
        observer.receive(None); out = observer.evaluate()
        self.assertIsNone(fake.inputs[-1])
        self.assertIsNone(out['raw_scan'])
        self.assertFalse(out['source_binding_verified'])

    def test_unknown_archive_values_stay_unknown(self):
        fake = MapperStub(); observer = MappingObserver(fake)
        raw = scan(Clock()); raw['ranges'][:3] = [math.inf, math.nan, None]
        observer.receive(raw); out = observer.evaluate()
        self.assertEqual(out['raw_scan']['ranges'][:3], [None, None, None])

    def test_malformed_oversize_input_is_not_copied(self):
        fake = MapperStub(); observer = MappingObserver(fake)
        observer.receive({'ranges': [1.]*10001}); observer.evaluate()
        self.assertIsNone(fake.inputs[-1])

    def test_diagnostic_authority_cannot_alter_native_fault_or_planner_envelope(self):
        clock = Clock()
        bridge = LiveSensorShadow(expected_boot=BOOT, session='boundary',
            expected_fault_sha256=HASH, clock=lambda: clock.mono, source_clock=lambda: clock.source)
        bridge.receive_depth(depth(clock)); bridge.receive_scan(scan(clock))
        observer = MappingObserver(MapperStub()); observer.receive(scan(clock))
        diagnostic = observer.evaluate()
        with patch.object(bridge.navigator, 'ingest', wraps=bridge.navigator.ingest) as spy:
            out = bridge.evaluate(tofs(clock), runtime())
        out['lidar_mapping_diagnostic'] = diagnostic
        envelope = spy.call_args.args[0]
        self.assertTrue(envelope['persistent_fault'])
        for field in ('grid', 'start', 'goal', 'footprint'):
            self.assertIsNone(envelope[field])
        self.assertFalse(out['motion_authorized'])
        self.assertFalse(out['planner']['motion_authorized'])
        self.assertEqual(out['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})


if __name__ == '__main__':
    unittest.main()
