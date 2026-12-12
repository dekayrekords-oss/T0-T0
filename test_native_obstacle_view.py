"""Disconnected native-frame diagnostics and no-motion integration tests."""
import copy
import unittest
from unittest.mock import patch

from bounded_route_planner import plan_route
from combined_obstacle_map import merge_obstacle_layers
from live_sensor_shadow import LiveSensorShadow, IDS
from native_obstacle_view import native_sensor_layers, finish_native_layers
import test_live_sensor_shadow as fx
import test_shadow_navigation as route_fx


class NativeViewTests(unittest.TestCase):
    def setUp(self):
        self.clock = fx.Clock()

    def bridge(self, enabled=True):
        return LiveSensorShadow(expected_boot=fx.BOOT, session='native-test',
            expected_fault_sha256=fx.HASH, clock=lambda: self.clock.mono,
            source_clock=lambda: self.clock.source, native_diagnostics=enabled)

    def feed(self, bridge):
        bridge.receive_depth(fx.depth(self.clock))
        bridge.receive_scan(fx.scan(self.clock))

    def test_optional_view_does_not_change_real_planner_envelope(self):
        baseline, diagnostic = self.bridge(False), self.bridge(True)
        self.feed(baseline); self.feed(diagnostic)
        a = baseline.evaluate(fx.tofs(self.clock), fx.runtime())
        with patch.object(diagnostic.navigator, 'ingest', wraps=diagnostic.navigator.ingest) as ingest:
            b = diagnostic.evaluate(fx.tofs(self.clock), fx.runtime())
        view = b.pop('native_obstacle_view')
        self.assertEqual(a, b)
        self.assertIsNone(ingest.call_args.args[0]['grid'])
        self.assertIsNone(ingest.call_args.args[0]['footprint'])
        self.assertTrue(ingest.call_args.args[0]['persistent_fault'])
        self.assertIsNone(view['common_metric_grid'])
        self.assertFalse(view['sources_share_coordinates'])
        self.assertEqual(len(view['layers']['kinect']['tiles']), 300)
        self.assertEqual(view['layers']['tof_left']['valid_cells'], 64)

    def test_unknowns_retained_in_all_native_frames(self):
        bridge = self.bridge()
        depth = fx.depth(self.clock); depth['data'] = b'\0\0' + depth['data'][2:]
        bridge.receive_depth(depth); bridge.receive_scan(fx.scan(self.clock))
        boards = fx.tofs(self.clock); boards[0]['grid_mm'][0][0] = None
        out = bridge.evaluate(boards, fx.runtime(fault_active=False))
        layers = out['native_obstacle_view']['layers']
        self.assertEqual(layers['kinect']['unknown_pixels'], 1)
        self.assertIsNone(layers['tof_right']['grid_mm'][0][0])
        self.assertEqual(layers['tof_right']['unknown_cells'], 1)
        self.assertEqual(out['decision'], 'STOP')
        self.assertFalse(out['planner']['synthetic_route_found'])

    def test_stale_and_dropout_withdraw_native_layers(self):
        bridge = self.bridge(); self.feed(bridge)
        boards = fx.tofs(self.clock)
        bridge.evaluate(boards, fx.runtime())
        self.clock.advance(1.1)
        out = bridge.evaluate(boards, fx.runtime(sampled_at_monotonic=self.clock.mono))
        layers = out['native_obstacle_view']['layers']
        self.assertFalse(layers['kinect']['payload_valid'])
        self.assertEqual(layers['kinect']['tiles'], [])
        self.assertIsNone(layers['tof_left']['grid_mm'])
        self.assertEqual(layers['tof_left']['unknown_cells'], 64)

    def test_expiry_during_diagnostic_processing_withdraws_tiles(self):
        bridge = self.bridge(); self.feed(bridge)
        def delayed(*args, **kwargs):
            view = native_sensor_layers(*args, **kwargs)
            self.clock.advance(.6)
            return view
        with patch('native_obstacle_view.native_sensor_layers', side_effect=delayed):
            out = bridge.evaluate(fx.tofs(self.clock), fx.runtime())
        self.assertEqual(out['decision'], 'STOP')
        self.assertIsNotNone(out['bridge_fault'])
        view = out['native_obstacle_view']
        self.assertEqual(view['layers']['kinect']['tiles'], [])
        self.assertIsNone(view['layers']['tof_right']['grid_mm'])

    def test_mismatched_identity_or_replayed_tof_is_not_reused(self):
        for bad in ('identity', 'replay'):
            with self.subTest(bad=bad):
                bridge = self.bridge(); self.feed(bridge)
                boards = fx.tofs(self.clock)
                bridge.evaluate(boards, fx.runtime())
                if bad == 'identity':
                    boards[0]['usb_serial'] = boards[1]['usb_serial']
                else:
                    boards[0]['grid_mm'][0][0] = 900  # same counter/stamp changed bytes
                out = bridge.evaluate(boards, fx.runtime())
                self.assertIsNone(out['native_obstacle_view']['layers']['tof_right']['grid_mm'])

    def test_depth_expires_independently_while_runtime_remains_valid(self):
        bridge = self.bridge()
        depth = fx.depth(self.clock); depth['source_stamp_s'] = self.clock.source - .4
        bridge.receive_depth(depth); bridge.receive_scan(fx.scan(self.clock))
        def delayed(*args, **kwargs):
            view = native_sensor_layers(*args, **kwargs)
            self.clock.advance(.2)
            return view
        with patch('native_obstacle_view.native_sensor_layers', side_effect=delayed):
            out = bridge.evaluate(fx.tofs(self.clock), fx.runtime())
        self.assertIsNone(out['bridge_fault'])
        layers = out['native_obstacle_view']['layers']
        self.assertFalse(layers['kinect']['payload_valid'])
        self.assertEqual(layers['kinect']['tiles'], [])
        self.assertTrue(layers['tof_right']['payload_valid'])
        self.assertFalse(out['depth']['payload_valid'])

    def test_tof_expires_independently_while_depth_and_runtime_remain_valid(self):
        bridge = self.bridge(); self.feed(bridge)
        boards = fx.tofs(self.clock)
        for board in boards: board['sampled_monotonic'] = self.clock.mono - .9
        def delayed(*args, **kwargs):
            view = native_sensor_layers(*args, **kwargs)
            self.clock.advance(.2)
            return view
        with patch('native_obstacle_view.native_sensor_layers', side_effect=delayed):
            out = bridge.evaluate(boards, fx.runtime())
        self.assertIsNone(out['bridge_fault'])
        layers = out['native_obstacle_view']['layers']
        self.assertTrue(layers['kinect']['payload_valid'])
        self.assertFalse(layers['tof_right']['payload_valid'])
        self.assertIsNone(layers['tof_right']['grid_mm'])

    def test_malformed_or_duplicate_board_layer_stays_unknown(self):
        bridge = self.bridge()
        records = bridge._tofs(fx.tofs(self.clock), self.clock.mono)
        for mutate in ('duplicate', 'bool', 'oversize', 'stale'):
            with self.subTest(mutate=mutate):
                boards = copy.deepcopy(records)
                if mutate == 'duplicate': boards[1] = copy.deepcopy(boards[0])
                elif mutate == 'bool': boards[0]['grid_mm'][0][0] = True
                elif mutate == 'oversize': boards[0]['grid_mm'][0].append(1000)
                else: boards[0]['age_s'] = 1.
                out = native_sensor_layers(None, boards, expected_tof_identities=IDS)
                self.assertIsNone(out['layers']['tof_right']['grid_mm'])

    def test_report_and_inputs_detached(self):
        bridge = self.bridge(); self.feed(bridge)
        boards = fx.tofs(self.clock); before = copy.deepcopy(boards)
        out = bridge.evaluate(boards, fx.runtime())
        out['native_obstacle_view']['layers']['tof_left']['grid_mm'][0][0] = 1
        self.assertEqual(boards, before)
        later = bridge.evaluate(boards, fx.runtime())
        self.assertEqual(later['native_obstacle_view']['layers']['tof_left']['grid_mm'][0][0], 800)

    def test_policy_change_withdraws_view_without_clearing_fault(self):
        bridge = self.bridge(); self.feed(bridge)
        out = bridge.evaluate(fx.tofs(self.clock), fx.runtime(motion_enabled=True))
        self.assertIsNotNone(out['bridge_fault'])
        self.assertIsNone(out['native_obstacle_view']['layers']['tof_left']['grid_mm'])
        self.assertFalse(out['motion_authorized'])

    def test_fusion_unknown_grid_rejected_by_actual_route_planner(self):
        template = route_fx.sample()['grid']
        layers = []
        for source in ('lidar', 'kinect', 'tof_left', 'tof_right'):
            cells = [-1] * 600; cells[0] = 100
            layers.append(dict(source=source, **dict(template, cells=cells), reference_id='model',
                binding=dict(kind='explicit_model_grid_binding', binding_id=source)))
        out = merge_obstacle_layers(layers, expected_session='S', expected_frame='toto_map', expected_reference='model')
        self.assertTrue(out['complete'])
        self.assertEqual(out['merged_grid']['cells'].count(-1), 599)
        fixture = route_fx.sample()
        route = plan_route(out['merged_grid'], fixture['footprint'], fixture['start'], fixture['goal'],
                           expected_session='S', expected_frame='toto_map')
        self.assertFalse(route['route_found'])
        self.assertFalse(out['motion_authorized'])


if __name__ == '__main__':
    unittest.main()
