import copy
import struct
import unittest
from unittest.mock import patch

from shadow_navigation import ShadowNavigator

BOOT = '12345678-1234-5678-1234-567812345678'
IDS = {'robot_left': 'L', 'robot_right': 'R'}
DEPTH = struct.pack('<H', 1000) * 640 * 480


def sample(seq=1, **changes):
    boards = [dict(board=str(i), usb_serial=serial, observed_mount_label=label,
                   fresh=True, connected=True, location_identified=True,
                   age_s=.1, grid_mm=[[500] * 8 for _ in range(8)])
              for i, serial, label in ((1, 'R', 'robot_right'), (2, 'L', 'robot_left'))]
    out = dict(boot=BOOT, session='S', sequence=seq, captured_at=10.,
               disconnected=False, persistent_fault=False,
               sensors=dict(scan=dict(ranges=[2.] * 60, angle_min=-1.,
                                      angle_increment=.03, age_s=.1), tof=boards),
               depth=dict(data=DEPTH, width=640, height=480, encoding='16UC1',
                          step=1280, is_bigendian=False, frame_id='kinect_depth_optical_frame',
                          receipt_age_s=.05, source_age_s=.1),
               grid=dict(session='S', frame_id='toto_map', age_s=.1, width=30, height=20,
                         resolution=.1, origin_x=0., origin_y=0., origin_yaw=0., cells=[0] * 600),
               footprint=[(-.02, -.02), (.02, -.02), (.02, .02), (-.02, .02)],
               start=(.35, .35, 0.), goal=(.65, .35, 0.))
    out.update(changes)
    return out


class ShadowTests(unittest.TestCase):
    def make(self, clock=lambda: 10., **kwargs):
        return ShadowNavigator(clock=clock, expected_boot=BOOT, expected_session='S',
                               tof_identities=IDS, **kwargs)

    def assertStopped(self, out):
        self.assertIs(out['motion_authorized'], False)
        self.assertIs(out['navigation_qualified'], False)
        self.assertIs(out['stop'], True)
        self.assertEqual(out['decision'], 'STOP')
        self.assertIsNone(out['physical_distance_m'])

    def test_full_raw_sensor_to_planner_candidate_never_motion(self):
        n = self.make()
        raw = sample()
        before = copy.deepcopy(raw)
        out = n.ingest(raw)
        self.assertStopped(out)
        self.assertTrue(out['synthetic_route_found'], out)
        self.assertTrue(out['candidate_route']['route_found'])
        self.assertAlmostEqual(out['model_space_simulated_distance_m'], .3)
        self.assertEqual(raw, before)
        self.assertEqual(set(n.history[0]), {'sequence', 'time', 'candidate'})

    def test_unknown_lidar_tof_and_depth_prevent_candidate(self):
        for source in ('scan', 'tof', 'depth'):
            raw = sample()
            if source == 'scan': raw['sensors']['scan']['ranges'][0] = None
            if source == 'tof': raw['sensors']['tof'][0]['grid_mm'][0][0] = None
            if source == 'depth': raw['depth']['data'] = bytes(len(DEPTH))
            out = self.make().ingest(raw)
            self.assertStopped(out)
            self.assertFalse(out['synthetic_route_found'])
            self.assertEqual(out['model_space_simulated_distance_m'], 0.)

    def test_envelope_identity_sequence_and_flags_are_terminal(self):
        for changes in ({'boot': 'other'}, {'session': 'other'}, {'sequence': True},
                        {'sequence': 2**54}, {'captured_at': 9.}, {'captured_at': 11.},
                        {'captured_at': -1.}, {'captured_at': True},
                        {'persistent_fault': True}, {'disconnected': True},
                        {'persistent_fault': 'false'}, {'disconnected': None}):
            n = self.make()
            out = n.ingest(sample(**changes))
            self.assertStopped(out)
            self.assertIsNotNone(out['fault'])
            self.assertEqual(n.ingest(sample(2))['fault'], out['fault'])
        n = self.make()
        n.ingest(sample())
        self.assertIsNotNone(n.ingest(sample())['fault'])

    def test_raw_depth_cannot_be_replaced_by_forged_qualification(self):
        for value in (None, {'payload_valid': True}, {'data': b''}):
            out = self.make().ingest(sample(depth=value, depth_assessment={'payload_valid': True},
                                           watchdog_ok=True, localization_ok=True, coverage_ok=True))
            self.assertStopped(out)
            self.assertFalse(out['synthetic_route_found'])

    def test_envelope_elapsed_increases_all_source_ages(self):
        for source in ('scan', 'tof', 'source_age_s', 'receipt_age_s', 'grid'):
            raw = sample(captured_at=9.8)
            if source == 'scan': raw['sensors']['scan']['age_s'] = .4
            elif source == 'tof': raw['sensors']['tof'][0]['age_s'] = .9
            elif source == 'grid': raw['grid']['age_s'] = 2.9
            else: raw['depth'][source] = .4
            out = self.make().ingest(raw)
            self.assertStopped(out)
            self.assertFalse(out['synthetic_route_found'], source)

    def test_processing_age_and_backward_or_invalid_clock(self):
        for ticks in ((10., 10.6), (10., 10., 10.6), (10., 9.)):
            values = iter(ticks)
            out = self.make(clock=lambda: next(values)).ingest(sample())
            self.assertStopped(out)
            self.assertFalse(out['synthetic_route_found'])
        for value in (True, -1., float('nan'), float('inf'), 10**1000):
            self.assertIsNotNone(self.make(clock=lambda: value).ingest(sample())['fault'])
        def unavailable(): raise RuntimeError('clock lost')
        self.assertIsNotNone(self.make(clock=unavailable).ingest(sample())['fault'])

    def test_bad_metadata_ages_and_map_are_not_authority(self):
        for target, key, value in (('depth', 'source_age_s', True),
                                   ('depth', 'receipt_age_s', None),
                                   ('depth', 'source_age_s', 10**1000),
                                   ('depth', 'frame_id', 'base_link'),
                                   ('depth', 'encoding', '32FC1'),
                                   ('grid', 'session', 'other'),
                                   ('grid', 'cells', [-1] * 600)):
            raw = sample(); raw[target][key] = value
            out = self.make().ingest(raw)
            self.assertStopped(out); self.assertFalse(out['synthetic_route_found'])

    def test_model_budget_is_cumulative_and_paths_cannot_teleport(self):
        n = self.make()
        start = (.35, .35, 0.)
        for seq in range(1, 4):
            goal = (start[0] + .4, .35, 0.)
            out = n.ingest(sample(seq, start=start, goal=goal))
            self.assertTrue(out['synthetic_route_found'], out)
            self.assertStopped(out)
            start = goal
        used = n.model_space_simulated_distance_m
        self.assertAlmostEqual(used, 1.2)
        out = n.ingest(sample(4, start=start, goal=(start[0] + .4, .35, 0.)))
        self.assertFalse(out['synthetic_route_found'])
        self.assertEqual(n.model_space_simulated_distance_m, used)
        self.assertFalse(n.ingest(sample(5))['synthetic_route_found'])

    def test_bounded_history_and_total_samples(self):
        n = self.make(max_history=3)
        for seq in range(100):
            self.assertStopped(n.ingest(sample(seq, depth=None)))
        self.assertEqual(len(n.history), 3)
        self.assertEqual(n.samples_processed, 100)
        out = n.ingest(sample(100, depth=None))
        self.assertIn('bound', out['reason'])
        self.assertEqual(n.samples_processed, 100)

    def test_oversized_map_stops_before_planner_validation(self):
        raw = sample()
        raw['grid'].update(width=200001, height=1, cells=[0] * 200001)
        with patch('shadow_navigation.plan_route', side_effect=AssertionError('must not scan map')):
            out = self.make().ingest(raw)
        self.assertStopped(out)
        self.assertIn('bound', out['reason'])

    def test_observation_recovery_is_not_hardware_fault_clearance(self):
        n = self.make()
        self.assertFalse(n.ingest(sample(depth=None))['synthetic_route_found'])
        recovered = n.ingest(sample(2))
        self.assertTrue(recovered['synthetic_route_found'])
        self.assertStopped(recovered)
        n = self.make()
        n.ingest(sample(persistent_fault=True))
        self.assertIsNotNone(n.ingest(sample(2))['fault'])

    def test_constructor_rejects_unbounded_or_ambiguous_contract(self):
        for value in (True, -1, float('nan'), float('inf'), 10**1000, 1.525):
            with self.assertRaises(ValueError): self.make(route_budget_m=value)
        for value in (True, 0, 101):
            with self.assertRaises(ValueError): self.make(max_history=value)
        for boot in ('B', '', None):
            with self.assertRaises(ValueError):
                ShadowNavigator(clock=lambda: 10., expected_boot=boot, expected_session='S',
                                tof_identities=IDS)


if __name__ == '__main__':
    unittest.main()

