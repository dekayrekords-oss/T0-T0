"""Offline contract tests for the clock/fault pinned Kinect receive adapter."""
import copy
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from kinect_replay_ledger import SqliteReplayLedger
from test_kinect_factory_evidence import PINS, STAMP, fixture
from test_kinect_metric_projection import RAW
from kinect_receive_adapter import ReceiveAdapter


def image(**changes):
    value = dict(stamp=dict(STAMP), data=RAW, width=640, height=480,
                 encoding='16UC1', step=1280, is_bigendian=False,
                 frame_id='kinect_depth_optical_frame')
    value.update(changes)
    return value


class ReceiveAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = {'monotonic_s': 10.0, 'source_clock_ns': 123000000456 + 20_000_000,
                      'clock_domain': 'ros-system','monotonic_domain':'host-monotonic','boot':PINS['boot']}
        self.fault = {'schema': 'toto-receive-fault-snapshot-v1', 'boot': PINS['boot'],
                      'fault_file_sha256': 'f' * 64, 'fault_active': False,
                      'sampled_at_monotonic': 10.0,'monotonic_domain':'host-monotonic'}
        self.ledger = SqliteReplayLedger(os.path.join(self.tmp.name, 'replay.db'),
                                         expected=PINS, create=True)
        self.addCleanup(self.ledger.close)
        self.adapter = self.make()

    def make(self, **kw):
        opts = dict(expected=PINS, ledger=self.ledger,
                    clock_sample=lambda: dict(self.clock),
                    persistent_fault_snapshot=lambda: dict(self.fault),
                    expected_fault_sha256='f' * 64,
                    expected_clock_domain='ros-system',expected_monotonic_domain='host-monotonic', backend='python')
        opts.update(kw)
        return ReceiveAdapter(**opts)

    def accept_pair(self, adapter=None):
        a = adapter or self.adapter
        first = a.accept_image(image())
        self.assertFalse(first['pair_valid'])
        return a.accept_factory(json.dumps(fixture()))

    def assert_stop(self, out):
        self.assertTrue(out['stop']); self.assertEqual(out['decision'], 'STOP')
        for key in ('source_binding_verified', 'geometry_usable', 'coverage_qualified',
                    'navigation_valid', 'motion_authorized'):
            self.assertIs(out[key], False)

    def test_both_orders_derive_ages_and_never_authorize(self):
        out = self.accept_pair()
        self.assertTrue(out['pair_valid']); self.assert_stop(out)
        self.assertEqual(out['pair']['image']['receipt_age_s'], 0.0)
        self.assertEqual(out['pair']['image']['source_age_s'], .02)
        self.assertNotIn('receipt_age_s', image())
        path = os.path.join(self.tmp.name, 'reverse.db')
        ledger = SqliteReplayLedger(path, expected=PINS, create=True)
        self.addCleanup(ledger.close)
        other = self.make(ledger=ledger)
        out = other.accept_factory(json.dumps(fixture()))
        self.assertFalse(out['pair_valid'])
        out = other.accept_image(image())
        self.assertTrue(out['pair_valid'])

    def test_poll_has_no_cached_pair_and_disconnect_latches(self):
        self.assertTrue(self.accept_pair()['pair_valid'])
        self.assertFalse(self.adapter.poll()['pair_valid'])
        self.assertTrue(self.adapter.disconnect()['fault_latched'])
        self.assertTrue(self.adapter.poll()['fault_latched'])

    def test_raw_extra_or_age_fields_and_bad_stamp_fail_closed(self):
        for bad in (dict(image(), receipt_age_s=.1), dict(image(), extra=1),
                    dict(image(), stamp=dict(sec=123, nanosec=457)),
                    dict(image(), stamp=dict(sec=124, nanosec=0))):
            out = self.make().accept_image(bad)
            if bad['stamp']['nanosec'] == 457:
                self.assertFalse(out['pair_valid'])
            else:
                self.assert_stop(out); self.assertTrue(out['fault_latched'])

    def test_clock_domain_types_rollbacks_and_skew(self):
        for change in ({'monotonic_s': '10'}, {'source_clock_ns': True},
                       {'clock_domain': 'other'}):
            self.clock = {'monotonic_s': 10.0, 'source_clock_ns': 123000000456 + 20_000_000,
                          'clock_domain': 'ros-system','monotonic_domain':'host-monotonic','boot':PINS['boot']}
            a = self.make(); self.clock.update(change)
            self.assertTrue(a.poll()['fault_latched'])
        self.clock = {'monotonic_s': 10.0, 'source_clock_ns': 123000000456 + 20_000_000,
                      'clock_domain': 'ros-system','monotonic_domain':'host-monotonic','boot':PINS['boot']}
        a = self.make(); a.poll(); self.clock['monotonic_s'] = 9.0
        self.assertTrue(a.poll()['fault_latched'])
        self.clock = {'monotonic_s': 10.0, 'source_clock_ns': 123000000456 + 20_000_000,
                      'clock_domain': 'ros-system','monotonic_domain':'host-monotonic','boot':PINS['boot']}
        a = self.make(); a.poll(); self.clock['source_clock_ns'] += 100_000_000
        self.assertTrue(a.poll()['fault_latched'])

    def test_fault_snapshot_missing_malformed_active_hash_boot_stale_latches(self):
        for mutation in ({'fault_active': True}, {'boot': 'wrong'},
                         {'fault_file_sha256': 'e' * 64}, {'schema': 'wrong'},
                         {'sampled_at_monotonic': 9.0}, None):
            self.fault = {'schema': 'toto-receive-fault-snapshot-v1', 'boot': PINS['boot'],
                          'fault_file_sha256': 'f' * 64, 'fault_active': False,
                          'sampled_at_monotonic': 10.0,'monotonic_domain':'host-monotonic'}
            a = self.make()
            if mutation is None:
                a = self.make(persistent_fault_snapshot=lambda: None)
            else:
                self.fault.update(mutation)
            self.assertTrue(a.poll()['fault_latched'])

    def test_fault_change_during_pair_suppresses_output_and_no_retry(self):
        calls = [0]
        def snap():
            calls[0] += 1
            value = dict(self.fault)
            if calls[0] >= 3: value['fault_active'] = True
            return value
        a = self.make(persistent_fault_snapshot=snap)
        out = a.accept_image(image()); out = a.accept_factory(json.dumps(fixture()))
        self.assertFalse(out['pair_valid']); self.assertTrue(out['fault_latched'])
        self.assertFalse(a.poll()['pair_valid'])

    def test_active_fault_disappearing_stays_latched(self):
        self.fault['fault_active'] = True
        a = self.make(); self.assertTrue(a.poll()['fault_latched'])
        self.fault['fault_active'] = False
        self.assertTrue(a.accept_image(image())['fault_latched'])

    def test_duplicate_overflow_mutation_and_uncertain_commit_are_safe(self):
        a = self.make(); self.assertFalse(a.accept_image(image())['pair_valid'])
        self.assertTrue(a.accept_image(image())['fault_latched'])
        a = self.make(); a.accept_image(image()); changed = bytearray(RAW)
        out = a.accept_image(image(data=changed)); self.assertTrue(out['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'], 0)

    def test_factory_json_bytes_and_malformed_inputs(self):
        for raw in (b'not-json', b'{}', json.dumps(dict(fixture(), extra=1))):
            out = self.make().accept_factory(raw)
            self.assertTrue(out['fault_latched']); self.assertFalse(out['pair_valid'])

    def test_missing_callbacks_and_future_factory_stamp_are_stop_only(self):
        for name in ('clock_sample', 'persistent_fault_snapshot'):
            kw = {name: None}
            with self.assertRaises(ValueError): self.make(**kw)
        raw = json.dumps(dict(fixture(), stamp={'sec': 124, 'nanosec': 0}))
        a = self.make(); self.assertFalse(a.accept_factory(raw)['pair_valid'])
        self.assertTrue(a.poll()['fault_latched'])

    def test_source_age_comes_from_trusted_clock_not_caller_or_elapsed_wall_time(self):
        self.assertFalse(self.adapter.accept_image(image(source_age_s=.9))['pair_valid'])
        self.assertTrue(self.adapter.poll()['fault_latched'])
        self.clock['monotonic_s'] = 10.01
        self.assertTrue(self.adapter.poll()['fault_latched'])
        a=self.make();self.clock['source_clock_ns']+=10_000_000
        out=self.accept_pair(a)
        self.assertTrue(out['pair_valid']);self.assertAlmostEqual(out['pair']['image']['source_age_s'],.03)
        self.assertEqual(out['pair']['image']['receipt_age_s'],0.)

    def test_unique_pending_images_overflow_and_pending_payload_snapshot(self):
        a = self.make()
        for i in range(3):
            self.assertFalse(a.accept_image(image(stamp={'sec': 123, 'nanosec': 456+i}))['pair_valid'])
        out = a.accept_image(image(stamp={'sec': 123, 'nanosec': 459}))
        self.assertTrue(out['fault_latched'])
        b = self.make(); mutable = bytearray(RAW)
        b.accept_image(image(data=mutable)); mutable[:2] = b'\xff\xff'
        self.assertTrue(b.accept_factory(json.dumps(fixture()))['pair_valid'])
        self.assertEqual(b.accept_factory(json.dumps(fixture()))['fault_latched'], True)

    def test_uncertain_commit_exposes_no_pair_and_does_not_retry(self):
        original = self.ledger.consume
        def uncertain(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError('commit acknowledgement lost')
        self.ledger.consume = uncertain
        out = self.accept_pair()
        self.assertFalse(out['pair_valid']); self.assertTrue(out['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'], 1)
        self.assertFalse(self.adapter.poll()['pair_valid'])

    def test_callback_latency_can_expire_pair_before_release(self):
        ticks = [10.0]
        def clock():
            ticks[0] += .2
            self.clock['monotonic_s'] = ticks[0]
            self.clock['source_clock_ns'] = 123020000456+round((ticks[0]-10.)*1e9)
            self.fault['sampled_at_monotonic'] = ticks[0]
            return dict(self.clock)
        a = self.make(clock_sample=clock)
        out = a.accept_image(image())
        self.assertFalse(out['pair_valid'])
        out = a.accept_factory(json.dumps(fixture()))
        self.assertFalse(out['pair_valid']); self.assertIsNone(out['pair'])

    def test_numpy_backend_optional(self):
        try:import numpy  # noqa:F401 - explicit optional backend dependency.
        except ImportError:self.skipTest('NumPy not installed; Jetson parity required')
        a = self.make(backend='numpy')
        out = a.accept_image(image())
        self.assertTrue(out['stop'])
        out = a.accept_factory(json.dumps(fixture()))
        self.assertTrue(out['pair_valid'],out['reason']);self.assert_stop(out)

    def test_fault_arriving_after_commit_suppresses_pair_but_keeps_replay_state(self):
        original=self.ledger.consume
        def commit_then_fault(**kwargs):
            result=original(**kwargs);self.fault['fault_active']=True;return result
        self.adapter.accept_image(image())
        with patch.object(self.ledger,'consume',side_effect=commit_then_fault):
            out=self.adapter.accept_factory(json.dumps(fixture()))
        self.assert_stop(out);self.assertTrue(out['fault_latched']);self.assertIsNone(out['pair'])
        self.assertEqual(self.ledger.read()['sequence'],1)
        self.fault['fault_active']=False
        self.assertTrue(self.adapter.poll()['fault_latched'])
        self.assertFalse(self.accept_pair(self.make())['pair_valid'])

    def test_external_reader_exceptions_and_malformed_fields_fail_closed(self):
        def broken():raise OSError('unreadable snapshot')
        self.assertTrue(self.make(persistent_fault_snapshot=broken).poll()['fault_latched'])
        baseline=copy.deepcopy(self.fault)
        for change in ({'fault_active':0},{'sampled_at_monotonic':True},
                       {'sampled_at_monotonic':10.1},{'fault_file_sha256':'F'*64},
                       {'extra':False}):
            self.fault=dict(baseline,**change)
            self.assertTrue(self.make().poll()['fault_latched'])
        for key in baseline:
            self.fault=dict(baseline);del self.fault[key]
            self.assertTrue(self.make().poll()['fault_latched'])

    def test_source_regression_and_all_invalid_numeric_clock_shapes(self):
        self.adapter.poll();self.clock['source_clock_ns']-=1
        self.assertTrue(self.adapter.poll()['fault_latched'])
        baseline=dict(monotonic_s=10.,source_clock_ns=123020000456,clock_domain='ros-system',
                      monotonic_domain='host-monotonic',boot=PINS['boot'])
        for key,values in (('monotonic_s',(True,-1,float('nan'),float('inf'),1e16)),
                           ('source_clock_ns',(0,-1,123.0,None,2**31*10**9))):
            for value in values:
                self.clock=dict(baseline,**{key:value})
                self.assertTrue(self.make().poll()['fault_latched'])

    def test_old_and_future_source_stamps_are_never_clamped_to_fresh(self):
        for stamp in ({'sec':122,'nanosec':0},{'sec':124,'nanosec':0}):
            out=self.make().accept_image(image(stamp=stamp))
            self.assertTrue(out['fault_latched']);self.assertIsNone(out['pair'])
            out=self.make().accept_factory(json.dumps(dict(fixture(),stamp=stamp)))
            self.assertTrue(out['fault_latched']);self.assertIsNone(out['pair'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_post_commit_reader_latency_is_included_and_expiry_not_replayed(self):
        calls=[0]
        def reader():
            calls[0]+=1
            if calls[0]==4:
                self.clock['monotonic_s']+=.6;self.clock['source_clock_ns']+=600_000_000
            out=dict(self.fault,sampled_at_monotonic=self.clock['monotonic_s'])
            return out
        a=self.make(persistent_fault_snapshot=reader)
        out=self.accept_pair(a)
        self.assertTrue(out['fault_latched']);self.assertIsNone(out['pair'])
        self.assertEqual(self.ledger.read()['sequence'],1)

    def test_pairer_handoff_gap_is_measured_not_forgotten(self):
        # Pairer is private implementation detail: intercept only for deterministic
        # scheduling delay; no synthetic caller age enters the raw input.
        original=self.adapter._pairer.push_image
        def delayed(*args,**kwargs):
            self.clock['monotonic_s']+=.1;self.clock['source_clock_ns']+=100_000_000
            self.fault['sampled_at_monotonic']=self.clock['monotonic_s']
            return original(*args,**kwargs)
        with patch.object(self.adapter._pairer,'push_image',side_effect=delayed):
            self.adapter.accept_image(image())
        out=self.adapter.accept_factory(json.dumps(fixture()))
        self.assertTrue(out['pair_valid'],out['reason'])
        self.assertAlmostEqual(out['pair']['image']['receipt_age_s'],.1)
        self.assertAlmostEqual(out['pair']['image']['source_age_s'],.12)

    def test_pending_expiry_and_post_gate_ages_remain_monotonic(self):
        self.adapter.accept_image(image())
        self.clock['monotonic_s']+=.49;self.clock['source_clock_ns']+=490_000_000
        self.fault['sampled_at_monotonic']=self.clock['monotonic_s']
        out=self.adapter.accept_factory(json.dumps(fixture()))
        self.assertFalse(out['pair_valid']);self.assertIsNone(out['pair'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_adapter_pair_to_metric_shadow_remains_test_only_stop(self):
        from test_factory_metric_shadow import FactoryMetricShadowIntegrationTests
        harness=FactoryMetricShadowIntegrationTests()
        paired=self.accept_pair();self.assertTrue(paired['pair_valid'])
        factory,metric,shadow=harness.compose(raw=paired['pair']['image']['data'])
        self.assertEqual(factory['model'],paired['pair']['factory']['model'])
        self.assertTrue(metric['projection_valid']);self.assertTrue(shadow['synthetic_route_found'])
        harness.assert_stopped(shadow)
        self.assert_stop(paired)

    def test_cumulative_skew_cannot_evade_individually_valid_delta_checks(self):
        def slipping_clock():
            self.clock['monotonic_s']+=.001
            # Source clock intentionally stuck; each .001s step alone is <.05.
            return dict(self.clock)
        def fresh_fault():
            return dict(self.fault,sampled_at_monotonic=self.clock['monotonic_s'])
        a=self.make(clock_sample=slipping_clock,persistent_fault_snapshot=fresh_fault)
        fault_seen=False
        for _ in range(30):
            out=a.poll()
            if out['fault_latched']:fault_seen=True;break
        self.assertTrue(fault_seen)
        self.assertTrue(a.accept_image(image())['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_small_slow_clock_drift_never_rejuvenates_source_age(self):
        self.adapter.poll();self.clock['monotonic_s']+=.02
        out=self.accept_pair()
        self.assertTrue(out['pair_valid'],out['reason'])
        self.assertAlmostEqual(out['pair']['image']['source_age_s'],.04)
        self.assertAlmostEqual(out['pair']['metadata_source_age_s'],.04)

    def test_future_stamp_not_hidden_by_slow_clock_correction(self):
        self.adapter.poll();self.clock['monotonic_s']+=.04
        out=self.adapter.accept_image(image(stamp={'sec':123,'nanosec':30_000_456}))
        self.assertTrue(out['fault_latched']);self.assertIsNone(out['pair'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_clock_boot_and_both_domain_claims_must_match(self):
        baseline=dict(self.clock)
        for change in ({'boot':'other'},{'monotonic_domain':'other'},
                       {'clock_domain':'other'},{'monotonic_domain':None}):
            self.clock=dict(baseline,**change)
            self.assertTrue(self.make().poll()['fault_latched'])
        self.clock=dict(baseline)
        self.fault['monotonic_domain']='different-host-monotonic'
        self.assertTrue(self.make().poll()['fault_latched'])
        for domain in ('', 'x'*65, None, 'bad domain'):
            with self.assertRaises(ValueError):self.make(expected_monotonic_domain=domain)

    def test_post_commit_fault_reader_latency_is_added_to_all_ages(self):
        calls=[0]
        def reader():
            calls[0]+=1
            if calls[0]==4:
                self.clock['monotonic_s']+=.03;self.clock['source_clock_ns']+=30_000_000
            return dict(self.fault,sampled_at_monotonic=self.clock['monotonic_s'])
        out=self.accept_pair(self.make(persistent_fault_snapshot=reader))
        self.assertTrue(out['pair_valid'],out['reason'])
        pair=out['pair']
        self.assertAlmostEqual(pair['image']['receipt_age_s'],.03)
        self.assertAlmostEqual(pair['metadata_receipt_age_s'],.03)
        self.assertAlmostEqual(pair['image']['source_age_s'],.05)
        self.assertAlmostEqual(pair['metadata_source_age_s'],.05)
        self.assertEqual(pair['paired_at_monotonic'],self.clock['monotonic_s'])


if __name__ == '__main__':
    unittest.main()
