"""TEST-ONLY received bytes -> conditional metric -> independent synthetic map.

No runtime bridge, calibration, sensor-to-map fusion, or motor authority.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kinect_metric_projection import project_depth_points, MODE
from kinect_receive_adapter import ReceiveAdapter
from kinect_replay_ledger import SqliteReplayLedger
from native_movement_fault import ABSENT_FAULT_SHA256, NativeMovementFaultReader
from shadow_navigation import ShadowNavigator
import test_kinect_factory_evidence as factory_fixture
import test_kinect_metric_projection as metric_fixture
from test_kinect_receive_adapter import image
import test_shadow_navigation as shadow_fixture


class ReceiveMetricShadowCapstoneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.native = self.root / 'native'
        self.native.mkdir(mode=0o700)
        self.boot = self.root / 'boot'
        self.boot.write_text(factory_fixture.PINS['boot'])
        self.fault = self.native / 'movement-fault.json'
        self.clock = dict(monotonic_s=10., source_clock_ns=123020000456,
            clock_domain='ros-system', monotonic_domain='host-monotonic',
            boot=factory_fixture.PINS['boot'])
        self.ledger = SqliteReplayLedger(str(self.root/'replay.db'),
            expected=factory_fixture.PINS, create=True)
        self.addCleanup(self.ledger.close)
        self.adapter = self.make_adapter(self.ledger)

    def make_adapter(self, ledger):
        reader = NativeMovementFaultReader(directory=str(self.native),
            expected_boot=factory_fixture.PINS['boot'], monotonic_domain='host-monotonic',
            boot_path=str(self.boot), clock=lambda:self.clock['monotonic_s'])
        return ReceiveAdapter(expected=factory_fixture.PINS, ledger=ledger,
            clock_sample=lambda:dict(self.clock), persistent_fault_snapshot=reader,
            expected_fault_sha256=ABSENT_FAULT_SHA256,
            expected_clock_domain='ros-system', expected_monotonic_domain='host-monotonic')

    def advance(self, seconds):
        self.clock['monotonic_s'] += seconds
        self.clock['source_clock_ns'] += round(seconds * 1e9)

    def pair(self, raw=None, sequence=1, model=None):
        stamp = dict(factory_fixture.STAMP)
        stamp['nanosec'] += sequence-1
        obj = factory_fixture.fixture()
        obj.update(stamp=stamp, sequence=sequence)
        if model is not None:
            obj['model'] = model
        args = dict(stamp=stamp)
        if raw is not None:
            args['data'] = raw
        self.assertFalse(self.adapter.accept_image(image(**args))['pair_valid'])
        return self.adapter.accept_factory(json.dumps(obj))

    def compose(self, received):
        """TEST ONLY: no caller-supplied age, independent all-free fixture map.

        Header/mode trust is limited to the existing validated pair contract.
        Supplied synthetic transform is never derived from factory readback.
        """
        cal, expected, _ = metric_fixture.fixture()
        pair = received.get('pair') if received.get('pair_valid') is True else None
        metadata = None
        metric = dict(projection_valid=False, points=[],source_binding_verified=False,
            geometry_usable=False,coverage_qualified=False,navigation_valid=False,
            motion_authorized=False)
        before = self.adapter.poll()
        assembled = self.clock['monotonic_s']
        native_blocked = before['fault_latched']
        if pair is not None:
            factory, frame = pair['factory'], pair['image']
            elapsed = assembled - pair['paired_at_monotonic']
            claims = {k:expected[k] for k in factory_fixture.PINS}
            metadata_ages = (pair['metadata_receipt_age_s']+elapsed,
                             pair['metadata_source_age_s']+elapsed)
            valid = (not native_blocked and elapsed >= 0 and
                factory['factory_contract_valid'] is True and
                factory['source_claims'] == claims and factory['model'] == cal['model'] and
                frame['stamp'] == factory['stamp'] and
                all(0 <= age <= .5 for age in metadata_ages))
            if valid:
                metadata = dict(factory['source_claims'], depth_mode=MODE,
                    **{k:frame[k] for k in ('frame_id','width','height','step',
                                             'encoding','is_bigendian')},
                    receipt_age_s=frame['receipt_age_s']+elapsed,
                    source_age_s=frame['source_age_s']+elapsed)
                metric = project_depth_points(frame['data'], calibration=cal,
                    expected=expected, metadata=metadata, pixels=((320,240),),
                    clock=lambda:self.clock['monotonic_s'])
        after = self.adapter.poll()
        native_blocked = native_blocked or after['fault_latched']
        sample = shadow_fixture.sample(captured_at=assembled,
            persistent_fault=native_blocked)
        # Input ages refer to assembled; ShadowNavigator adds processing elapsed
        # exactly once. Do not use metric's already-aged output at this anchor.
        sample['depth'] = (None if metadata is None or
            not metric['projection_valid'] or native_blocked else
            dict(sample['depth'], **{k:metadata[k] for k in
                ('frame_id','width','height','step','encoding','is_bigendian',
                 'receipt_age_s','source_age_s')}, data=pair['image']['data']))
        shadow = ShadowNavigator(clock=lambda:self.clock['monotonic_s'],
            expected_boot=shadow_fixture.BOOT, expected_session='S',
            tof_identities=shadow_fixture.IDS).ingest(sample)
        return dict(metric=metric, shadow=shadow, metadata=metadata, sample=sample)

    def assert_stop(self, received, result):
        self.assertTrue(received['stop'])
        self.assertEqual(received['decision'],'STOP')
        for out in (received, result['metric']):
            for key in ('source_binding_verified','geometry_usable',
                        'coverage_qualified','navigation_valid','motion_authorized'):
                self.assertIs(out[key],False)
        shadow = result['shadow']
        self.assertIs(shadow['motion_authorized'],False)
        self.assertIs(shadow['navigation_qualified'],False)
        self.assertTrue(shadow['stop'])
        self.assertEqual(shadow['decision'],'STOP')
        self.assertFalse(shadow['route_found'])
        self.assertIsNone(shadow['physical_distance_m'])

    def test_same_received_bytes_reach_metric_and_shadow_but_never_motion(self):
        raw = (1800).to_bytes(2,'little')*(640*480)
        received = self.pair(raw=raw)
        self.assertIs(received['pair']['image']['data'],raw)
        with patch(__name__+'.project_depth_points', wraps=project_depth_points) as project:
            result = self.compose(received)
        self.assertIs(project.call_args.args[0],raw)
        self.assertIs(result['sample']['depth']['data'],raw)
        self.assertTrue(result['metric']['projection_valid'])
        self.assertEqual(result['metric']['points'][0]['status'],'conditional_metric_point')
        self.assertEqual(result['metric']['points'][0]['optical_xyz_m'][2],1.8)
        self.assertTrue(result['shadow']['synthetic_route_found'])
        self.assertEqual(result['metadata']['source_age_s'],.02)
        self.assert_stop(received,result)
        for key in ('source_binding_verified','geometry_usable','coverage_qualified',
                    'navigation_valid','motion_authorized'):
            self.assertIs(received['pair']['factory'][key],False)

    def test_unknown_and_saturated_bytes_block_synthetic_candidate(self):
        for seq,value in enumerate((0,10000),1):
            raw = value.to_bytes(2,'little')*(640*480)
            received = self.pair(raw=raw,sequence=seq)
            self.assertTrue(received['pair_valid'])
            result = self.compose(received)
            self.assertTrue(result['metric']['projection_valid'])
            self.assertEqual(result['metric']['points'][0]['status'],'unknown')
            self.assertIs(result['sample']['depth']['data'],received['pair']['image']['data'])
            self.assertFalse(result['shadow']['synthetic_route_found'])
            self.assert_stop(received,result)

    def test_missing_pair_and_poll_result_never_enter_metric(self):
        missing = self.adapter.poll()
        with patch(__name__+'.project_depth_points', side_effect=AssertionError('no pair')):
            result = self.compose(missing)
        self.assertIsNone(result['sample']['depth'])
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assert_stop(missing,result)

    def test_fault_before_pair_and_after_temp_removal_remains_blocked(self):
        self.fault.write_bytes(b'native fault')
        received = self.adapter.accept_image(image())
        self.assertTrue(received['fault_latched'])
        result = self.compose(received)
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assert_stop(received,result)
        self.fault.unlink()  # Temporary fixture only; no runtime reset API.
        self.assertTrue(self.adapter.poll()['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_fault_after_cas_preserves_consumption_and_blocks_downstream(self):
        original = self.ledger.consume
        def commit_then_fault(**kw):
            accepted = original(**kw)
            self.fault.write_bytes(b'after CAS')
            return accepted
        with patch.object(self.ledger,'consume',side_effect=commit_then_fault):
            received = self.pair()
        self.assertTrue(received['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],1)
        result = self.compose(received)
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assert_stop(received,result)

    def test_fault_after_accepted_pair_blocks_detached_downstream_pair(self):
        received = self.pair()
        self.fault.write_bytes(b'after receive returned')
        result = self.compose(received)
        self.assertIsNone(result['sample']['depth'])
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assert_stop(received,result)

    def test_native_fault_during_projection_suppresses_candidate(self):
        received = self.pair()
        original = project_depth_points
        def project_then_fault(*args,**kwargs):
            projected = original(*args,**kwargs)
            self.fault.write_bytes(b'fault during metric processing')
            return projected
        with patch(__name__+'.project_depth_points',side_effect=project_then_fault):
            result = self.compose(received)
        self.assertTrue(result['metric']['projection_valid'])
        self.assertIsNone(result['sample']['depth'])
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assertEqual(self.ledger.read()['sequence'],1)
        self.assert_stop(received,result)

    def test_receiver_accepts_valid_other_model_but_projection_gate_refuses(self):
        model = factory_fixture.fixture()['model']
        model['reference_pixel_size_mm'] = .11
        received = self.pair(model=model)
        self.assertTrue(received['pair_valid'])
        self.assertTrue(received['pair']['factory']['factory_contract_valid'])
        with patch(__name__+'.project_depth_points',side_effect=AssertionError('model mismatch')):
            result = self.compose(received)
        self.assertFalse(result['metric']['projection_valid'])
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assert_stop(received,result)

    def test_poll_and_reopened_ledger_cannot_replay_frame(self):
        received = self.pair()
        self.assertTrue(received['pair_valid'])
        self.assertFalse(self.adapter.poll()['pair_valid'])
        with SqliteReplayLedger(str(self.root/'replay.db'),expected=factory_fixture.PINS) as reopened:
            replay = self.make_adapter(reopened)
            self.assertFalse(replay.accept_image(image())['pair_valid'])
            result = replay.accept_factory(json.dumps(factory_fixture.fixture()))
            self.assertFalse(result['pair_valid'])
            self.assertTrue(result['fault_latched'])
            self.assertEqual(reopened.read()['sequence'],1)

    def test_actual_pair_anchor_ages_once_and_stale_pair_is_not_freshened(self):
        received = self.pair()
        before = copy.deepcopy(received)
        self.advance(.1)
        result = self.compose(received)
        self.assertAlmostEqual(result['metadata']['receipt_age_s'],.1)
        self.assertAlmostEqual(result['metadata']['source_age_s'],.12)
        self.assertAlmostEqual(result['shadow']['depth']['receipt_age_s'],.1)
        self.assertTrue(result['shadow']['synthetic_route_found'])
        self.assertEqual(received,before)
        self.assert_stop(received,result)
        self.advance(.5)
        result = self.compose(received)
        self.assertFalse(result['metric']['projection_valid'])
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assertIsNone(result['sample']['depth'])
        self.assertEqual(self.ledger.read()['sequence'],1)
        self.assert_stop(received,result)

    def test_metric_processing_latency_reaches_shadow_exactly_once(self):
        received = self.pair()
        self.advance(.1)
        original = project_depth_points
        def delayed_projection(*args,**kwargs):
            calls = [0]
            def metric_clock():
                if calls[0]:
                    self.advance(.05)
                calls[0] += 1
                return self.clock['monotonic_s']
            kwargs['clock'] = metric_clock
            return original(*args,**kwargs)
        with patch(__name__+'.project_depth_points',side_effect=delayed_projection):
            result = self.compose(received)
        self.assertAlmostEqual(result['metadata']['source_age_s'],.12)
        self.assertAlmostEqual(result['metric']['source_age_s'],.17)
        self.assertAlmostEqual(result['shadow']['depth']['source_age_s'],.17)
        self.assertAlmostEqual(result['shadow']['depth']['receipt_age_s'],.15)
        self.assertTrue(result['shadow']['synthetic_route_found'])
        self.assert_stop(received,result)

    def test_pre_gate_latency_cannot_rejuvenate_metric_metadata(self):
        received = self.pair()
        self.advance(.4)
        original = self.adapter.poll
        calls = [0]
        def slow_poll():
            result = original()
            if calls[0] == 0:
                self.advance(.2)
            calls[0] += 1
            return result
        with patch.object(self.adapter,'poll',side_effect=slow_poll), patch(
                __name__+'.project_depth_points',side_effect=AssertionError('stale gate')):
            result = self.compose(received)
        self.assertIs(result['sample']['persistent_fault'],False)
        self.assertIsNone(result['shadow']['fault'])
        self.assertFalse(result['metric']['projection_valid'])
        self.assertFalse(result['shadow']['synthetic_route_found'])
        self.assertIsNone(result['sample']['depth'])
        self.assert_stop(received,result)


if __name__ == '__main__':
    unittest.main()
