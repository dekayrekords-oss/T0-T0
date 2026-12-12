"""Disconnected fixtures; never read runtime files or import ROS/device owners."""
import copy
import importlib
import math
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from live_sensor_shadow import LiveSensorShadow, SERIALS, LABELS

BOOT = '12345678-1234-5678-1234-567812345678'
HASH = 'a'*64


class Clock:
    mono = 10.
    source = 1000.
    def advance(self, seconds):
        self.mono += seconds
        self.source += seconds


def runtime(**changes):
    out = dict(host='toto-orin', boot=BOOT, motion_enabled=False, firmware_block=True,
               drive_gate_absent=True, fault_active=True, fault_sha256=HASH,
               sampled_at_monotonic=10.)
    out.update(changes)
    return out


def depth(clock, **changes):
    out = dict(data=(1000).to_bytes(2,'little')*(640*480), width=640,height=480,
               encoding='16UC1',step=1280,is_bigendian=False,
               frame_id='kinect_depth_optical_frame',source_stamp_s=clock.source-.01)
    out.update(changes)
    return out


def scan(clock, **changes):
    out = dict(ranges=[1.]*60,angle_min=0.,angle_increment=.1,range_min=.02,
               range_max=12.,frame_id='laser',source_stamp_s=clock.source-.01,scan_time=.1)
    out.update(changes)
    return out


def tofs(clock):
    return [dict(board=b,usb_serial=SERIALS[b],observed_mount_label=LABELS[b],
                 boot_id=BOOT,sampled_monotonic=clock.mono-.05,connected=True,
                 grids=1,connections=1,
                 location_identified=True,grid_mm=[[800]*8 for _ in range(8)]) for b in ('1','2')]


class LiveShadowTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.bridge = LiveSensorShadow(expected_boot=BOOT,session='live-test',
            expected_fault_sha256=HASH,clock=lambda:self.clock.mono,
            source_clock=lambda:self.clock.source,backend='numpy')

    def feed(self):
        self.assertTrue(self.bridge.receive_depth(depth(self.clock)))
        self.assertTrue(self.bridge.receive_scan(scan(self.clock)))

    def stopped(self, out):
        self.assertEqual(out['decision'], 'STOP')
        self.assertEqual(out['actuator_command'], {'left_m_s':0.,'right_m_s':0.})
        for key in ('motion_authorized','navigation_qualified','geometry_usable',
                    'coverage_qualified','localization_qualified','source_binding_verified',
                    'device_opened','serial_opened','hardware_actuator_connected'):
            self.assertIs(out[key], False)
        self.assertFalse(out['planner']['route_found'])
        self.assertFalse(out['planner']['synthetic_route_found'])

    def test_real_input_shape_reaches_planner_with_native_fault_and_no_geometry(self):
        raw = depth(self.clock)
        self.bridge.receive_depth(raw)
        self.bridge.receive_scan(scan(self.clock))
        with patch.object(self.bridge.navigator,'ingest',wraps=self.bridge.navigator.ingest) as ingest:
            out = self.bridge.evaluate(tofs(self.clock),runtime())
        self.stopped(out)
        envelope = ingest.call_args.args[0]
        self.assertIs(envelope['depth']['data'],raw['data'])
        self.assertTrue(envelope['persistent_fault'])
        for key in ('grid','start','goal','footprint'):
            self.assertIsNone(envelope[key])
        self.assertTrue(out['depth']['payload_valid'])
        self.assertEqual(out['depth']['valid_pixels'],640*480)
        self.assertTrue(out['sensors']['sensor_payloads_valid'])
        self.assertIsNotNone(out['planner']['fault'])

    def test_all_fresh_sensors_do_not_create_free_map_or_pose(self):
        self.feed()
        out = self.bridge.evaluate(tofs(self.clock),runtime(fault_active=False))
        self.stopped(out)
        self.assertEqual(out['planner']['reason'],'Occupancy geometry unavailable')

    def test_native_fault_latches_even_if_reader_later_claims_absent(self):
        self.feed()
        first = self.bridge.evaluate(tofs(self.clock),runtime())
        later = self.bridge.evaluate(tofs(self.clock),runtime(fault_active=False))
        self.stopped(later)
        self.assertEqual(later['planner']['fault'],first['planner']['fault'])

    def test_unknown_depth_lidar_and_tof_never_turn_into_clearance(self):
        raw = depth(self.clock)
        raw['data'] = b'\0\0'+raw['data'][2:]
        self.bridge.receive_depth(raw)
        self.bridge.receive_scan(scan(self.clock,ranges=[math.inf]+[1.]*59))
        boards=tofs(self.clock); boards[0]['grid_mm'][0][0]=None
        out = self.bridge.evaluate(boards,runtime(fault_active=False))
        self.stopped(out)
        self.assertEqual(out['depth']['unknown_pixels'],1)
        self.assertEqual(out['sensors']['scan']['unknown_rays'],1)
        self.assertEqual(out['sensors']['tof']['unknown_cells'],1)

    def test_dropout_ages_cached_sources_and_stale_boards_to_unknown(self):
        self.feed(); boards=tofs(self.clock)
        self.clock.advance(1.1)
        out = self.bridge.evaluate(boards,runtime())
        self.stopped(out)
        self.assertFalse(out['depth']['payload_valid'])
        self.assertFalse(out['sensors']['sensor_payloads_valid'])
        self.assertEqual(out['sensors']['tof']['unknown_cells'],128)

    def test_old_header_not_freshened_by_new_receipt_and_repeat_clears_cache(self):
        self.assertFalse(self.bridge.receive_depth(depth(self.clock,source_stamp_s=999.)))
        self.assertTrue(self.bridge.receive_depth(depth(self.clock)))
        self.assertFalse(self.bridge.receive_depth(depth(self.clock)))
        out=self.bridge.evaluate(tofs(self.clock),runtime())
        self.stopped(out)
        self.assertIsNone(out['depth'])

    def test_clock_discontinuity_and_invalid_clock_latch(self):
        for bad in ('regress','drift','nan','huge'):
            with self.subTest(bad=bad):
                self.setUp();self.feed()
                if bad=='regress':self.clock.mono-=.001
                elif bad=='drift':self.clock.source+=.1
                elif bad=='nan':self.clock.mono=float('nan')
                else:self.clock.source=1e308
                out=self.bridge.evaluate(tofs(self.clock),runtime())
                self.stopped(out)
                self.assertIsNotNone(out['bridge_fault'])

    def test_runtime_pin_identity_motion_and_firmware_changes_latch(self):
        for changes in ({'boot':'other'}, {'motion_enabled':True}, {'firmware_block':False},
                        {'drive_gate_absent':False}, {'fault_sha256':'b'*64},
                        {'fault_active':None}, {'host':'other'}):
            with self.subTest(changes=changes):
                self.setUp();self.feed()
                out=self.bridge.evaluate(tofs(self.clock),runtime(**changes))
                self.stopped(out)
                self.assertIsNotNone(out['bridge_fault'])

    def test_tof_wrong_boot_identity_label_or_future_stamp_is_unknown(self):
        for key,value in (('boot_id','other'),('usb_serial','other'),('board','2'),
                          ('observed_mount_label','robot_left'),('sampled_monotonic',11.),
                          ('connected',False),('grid_mm',[[True]*8]*8)):
            with self.subTest(key=key):
                boards=tofs(self.clock); boards[0][key]=value
                self.feed()
                out=self.bridge.evaluate(boards,runtime())
                self.stopped(out)
                self.assertFalse(out['sensors']['tof']['valid'])
                self.assertGreaterEqual(out['sensors']['tof']['unknown_cells'],64)
                self.setUp()

    def test_rejected_oversize_scan_or_depth_does_not_keep_last_value(self):
        self.feed()
        self.assertFalse(self.bridge.receive_scan(scan(self.clock,ranges=[1.]*10001)))
        self.assertFalse(self.bridge.receive_depth(depth(self.clock,data=b'')))
        out=self.bridge.evaluate(tofs(self.clock),runtime())
        self.stopped(out)
        self.assertIsNone(out['depth'])
        self.assertFalse(out['sensors']['scan']['valid'])

    def test_mutable_inputs_are_detached_and_no_input_is_modified(self):
        raw=depth(self.clock,data=bytearray((1000).to_bytes(2,'little')*640*480))
        self.bridge.receive_depth(raw)
        raw['data'][0:2]=b'\0\0'
        boards=tofs(self.clock);before=copy.deepcopy(boards)
        out=self.bridge.evaluate(boards,runtime())
        self.assertEqual(out['depth']['unknown_pixels'],0)
        self.assertEqual(boards,before)

    def test_processing_delay_invalidates_expired_diagnostics(self):
        self.feed();boards=tofs(self.clock)
        boards[0]['sampled_monotonic']=self.clock.mono-.995
        from live_sensor_shadow import assess_depth
        def delayed(*args,**kwargs):
            out=assess_depth(*args,**kwargs);self.clock.advance(.02);return out
        with patch('live_sensor_shadow.assess_depth',delayed):
            out=self.bridge.evaluate(boards,runtime())
        self.stopped(out)
        self.assertFalse(out['sensors']['tof']['valid'])
        self.assertIn('ToF expired during assessment',out['blockers'])

    def test_tof_timestamp_only_renewal_and_counter_regression_are_rejected(self):
        self.feed();boards=tofs(self.clock)
        self.bridge.evaluate(boards,runtime())
        for changes in ({'sampled_monotonic':9.99}, {'grids':0},
                        {'grids':2}, {'connections':2}, {'grid_mm':[[900]*8]*8}):
            with self.subTest(changes=changes):
                changed=copy.deepcopy(boards);changed[0].update(changes)
                out=self.bridge.evaluate(changed,runtime())
                self.stopped(out)
                self.assertFalse(out['sensors']['tof']['valid'])
        self.clock.advance(.1)
        boards[0].update(grids=2,sampled_monotonic=self.clock.mono-.01)
        out=self.bridge.evaluate(boards,runtime())
        self.assertTrue(out['sensors']['tof']['valid'])

    def test_same_tof_sample_can_only_age_not_be_refreshed(self):
        self.feed();boards=tofs(self.clock)
        first=self.bridge.evaluate(boards,runtime())
        self.assertTrue(first['sensors']['tof']['valid'])
        self.clock.advance(.96)
        out=self.bridge.evaluate(boards,runtime(sampled_at_monotonic=self.clock.mono))
        self.stopped(out)
        self.assertFalse(out['sensors']['tof']['valid'])

    def test_stale_or_missing_runtime_snapshot_never_clears_native_fault(self):
        for value in (None,9.,11.,float('nan')):
            self.setUp();self.feed()
            out=self.bridge.evaluate(tofs(self.clock),runtime(fault_active=False,sampled_at_monotonic=value))
            self.stopped(out)
            self.assertIsNotNone(out['bridge_fault'])

    def test_concurrent_receive_cannot_tear_an_assessment_snapshot(self):
        self.feed()
        from live_sensor_shadow import assess_depth
        entered, release, sender_started = threading.Event(), threading.Event(), threading.Event()
        def delayed(*args,**kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return assess_depth(*args,**kwargs)
        def receive():
            sender_started.set()
            return self.bridge.receive_depth(depth(self.clock))  # duplicate clears next cache
        with patch('live_sensor_shadow.assess_depth',delayed), ThreadPoolExecutor(2) as pool:
            assessment=pool.submit(self.bridge.evaluate,tofs(self.clock),runtime(fault_active=False))
            self.assertTrue(entered.wait(2))
            sender=pool.submit(receive)
            self.assertTrue(sender_started.wait(2))
            self.assertFalse(sender.done())
            release.set()
            out=assessment.result(timeout=2)
            self.assertFalse(sender.result(timeout=2))
        self.stopped(out)
        self.assertIsNone(out['bridge_fault'])
        self.assertEqual(out['depth']['valid_pixels'],640*480)

    def test_pure_bridge_import_has_no_hardware_or_ros_dependencies(self):
        import builtins
        import live_sensor_shadow
        original=builtins.__import__
        forbidden={'rclpy','rospy','serial','socket'}
        def guarded(name,*args,**kwargs):
            if name.split('.')[0] in forbidden:
                raise AssertionError('Hardware/ROS dependency: '+name)
            return original(name,*args,**kwargs)
        with patch('builtins.__import__',guarded):
            importlib.reload(live_sensor_shadow)

    def test_runtime_snapshot_expiring_during_assessment_is_terminal(self):
        self.feed()
        from live_sensor_shadow import assess_depth
        def delayed(*args,**kwargs):
            out=assess_depth(*args,**kwargs);self.clock.advance(.02);return out
        with patch('live_sensor_shadow.assess_depth',delayed):
            out=self.bridge.evaluate(tofs(self.clock),runtime(fault_active=False,sampled_at_monotonic=9.51))
        self.stopped(out)
        self.assertIn('snapshot expired',out['bridge_fault'])

    def test_planner_sample_bound_latches_without_reset(self):
        self.feed()
        boards = tofs(self.clock)
        for _ in range(101):
            out = self.bridge.evaluate(boards, runtime(fault_active=False,
                sampled_at_monotonic=self.clock.mono))
            self.clock.advance(.001)
        self.stopped(out)
        self.assertEqual(out['planner']['fault'], 'Replay sample bound exhausted')
        self.assertEqual(out['planner_fault'], 'Replay sample bound exhausted')
        self.assertIn('Shadow planner terminal fault: Replay sample bound exhausted', out['blockers'])
        self.assertIsNone(out['bridge_fault'])
        later = self.bridge.evaluate(boards, runtime(fault_active=False,
            sampled_at_monotonic=self.clock.mono))
        self.stopped(later)
        self.assertEqual(later['planner']['fault'], out['planner']['fault'])
        self.assertEqual(later['planner_fault'], out['planner_fault'])

    def test_absent_sources_stay_unknown(self):
        out=self.bridge.evaluate(None,runtime())
        self.stopped(out)
        self.assertIsNone(out['depth'])
        self.assertFalse(out['sensors']['sensor_payloads_valid'])


if __name__=='__main__': unittest.main()
