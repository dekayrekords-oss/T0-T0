"""Offline synthetic frame/pair/replay tests, NOT physical camera acceptance."""
import copy
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from kinect_frame_pairing import FramePairer
from kinect_replay_ledger import SqliteReplayLedger
from test_kinect_factory_evidence import fixture, PINS, STAMP
from test_kinect_metric_projection import RAW


def image(**changes):
    value = dict(stamp=dict(STAMP), data=RAW, width=640, height=480,
        encoding='16UC1', step=1280, is_bigendian=False,
        frame_id='kinect_depth_optical_frame', receipt_age_s=.01, source_age_s=.02)
    value.update(changes)
    return value


def metadata(**changes):
    obj = fixture(); obj.update(changes)
    return json.dumps(obj)


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'ledger.db')
        self.ledger = SqliteReplayLedger(self.path, expected=PINS, create=True)
        self.addCleanup(self.ledger.close)
        self.now = 10.
        self.pairer = self.new_pairer()

    def new_pairer(self, **kw):
        options = dict(expected=dict(PINS), ledger=self.ledger, clock=lambda:self.now)
        options.update(kw)
        return FramePairer(**options)

    def meta(self, pairer=None, raw=None, **ages):
        return (pairer or self.pairer).push_metadata(metadata() if raw is None else raw,
            receipt_age_s=ages.get('receipt_age_s',.01), source_age_s=ages.get('source_age_s',.02))

    def assert_stop(self, out):
        for key in ('motion_authorized','navigation_valid','geometry_usable',
                    'coverage_qualified','source_binding_verified'):
            self.assertIs(out[key], False)
        self.assertIs(out['stop'], True)
        self.assertEqual(out['decision'], 'STOP')

    def assert_empty(self, out):
        self.assert_stop(out); self.assertIsNone(out['pair']); self.assertFalse(out['pair_valid'])

    def test_image_first_consumes_once_no_cached_pair(self):
        self.assert_empty(self.pairer.push_image(image()))
        out = self.meta(); self.assert_stop(out); self.assertTrue(out['pair_valid'])
        self.assertEqual(out['pair']['image']['data'], RAW)
        self.assertEqual(out['pair']['paired_at_monotonic'],10.)
        self.assertEqual(self.ledger.read(),dict(sequence=1,stamp_ns=123000000456))
        self.assert_empty(self.pairer.poll())
        self.assertEqual(out['pending_images']+out['pending_metadata'],0)

    def test_metadata_first_same_outcome(self):
        self.assert_empty(self.meta())
        out = self.pairer.push_image(image())
        self.assertTrue(out['pair_valid']); self.assert_stop(out)
        self.assertEqual(out['pair']['valid_pixels'],307200)

    def test_exact_stamp_not_nearby_or_fifo(self):
        self.meta(raw=metadata(stamp=dict(sec=123,nanosec=457)))
        self.assert_empty(self.pairer.push_image(image()))
        self.assertEqual(self.ledger.read()['sequence'],0)
        out = self.pairer.push_image(image(stamp=dict(sec=123,nanosec=457)))
        self.assertTrue(out['pair_valid'])

    def test_pending_entries_expire_without_reusing_frames(self):
        self.pairer.push_image(image()); self.now += .49
        self.assert_empty(self.meta()); self.assertEqual(self.ledger.read()['sequence'],0)
        self.assertEqual(self.pairer.poll()['pending_images'],0)

    def test_unknown_saturation_retained_as_unknown_not_coverage(self):
        self.meta()
        out = self.pairer.push_image(image(data=b'\x10\x27'*307200))
        self.assertTrue(out['pair_valid']); self.assert_stop(out)
        self.assertEqual(out['pair']['valid_pixels'],0)
        self.assertEqual(out['pair']['unknown_pixels'],307200)

    def test_out_of_range_payload_never_consumed(self):
        self.meta(); out=self.pairer.push_image(image(data=b'\x11\x27'*307200))
        self.assert_empty(out); self.assertTrue(out['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_source_model_authority_or_schema_mismatch_faults(self):
        for changes in (dict(serial='OTHER'),dict(session=PINS['boot']),
                        dict(driver_sha256='e'*64),dict(model=None),
                        dict(motion_authorized=True),dict(extra=1)):
            with self.subTest(changes=changes):
                pairer=self.new_pairer()
                self.assertTrue(self.meta(pairer,metadata(**changes))['fault_latched'])
                self.assert_empty(pairer.push_image(image()))

    def test_bad_envelope_is_bounded_and_fail_closed(self):
        for raw in ('x'*8193,'{"stamp":1,"stamp":2}',b'\xff', 'NaN', '[]'):
            pairer=self.new_pairer(); self.assert_empty(self.meta(pairer,raw))
            self.assertTrue(pairer.poll()['fault_latched'])
        for changes in (dict(data=b''),dict(data=b'x'*(800000)),dict(width=True),
                        dict(step=1281),dict(is_bigendian=0),dict(stamp={}),dict(extra=1)):
            self.assertTrue(self.new_pairer().push_image(image(**changes))['fault_latched'])

    def test_mutable_inputs_snapshotted_and_outputs_detached(self):
        raw=bytearray(RAW); img=image(data=raw); self.pairer.push_image(img)
        raw[:2]=b'\xff\xff'; img['stamp']['sec']=1; img['width']=1
        out=self.meta(); self.assertTrue(out['pair_valid'])
        self.assertEqual(out['pair']['image']['data'],RAW)
        out['pair']['factory']['source_claims']['serial']='changed'
        self.assertEqual(self.ledger.source_pins,PINS)
        raw=bytearray(metadata().encode()); p=self.new_pairer()
        # New ledger at same consumed stream intentionally rejects replay.
        self.assertTrue(self.meta(p,raw)['fault_latched'])

    def test_duplicate_and_conflicting_pending_inputs_latch(self):
        for is_meta in (True,False):
            p=self.new_pairer()
            if is_meta:
                self.meta(p); out=self.meta(p)
            else:
                p.push_image(image()); out=p.push_image(image(data=b'\0\0'*307200))
            self.assertTrue(out['fault_latched']); self.assert_empty(out)

    def test_queue_overflow_never_evicts_silently(self):
        for side in ('image','metadata'):
            p=self.new_pairer(max_pending=1)
            if side=='image':
                p.push_image(image()); out=p.push_image(image(stamp=dict(sec=124,nanosec=0)))
            else:
                self.meta(p); out=self.meta(p,metadata(sequence=2,stamp=dict(sec=124,nanosec=0)))
            self.assertTrue(out['fault_latched'])
            self.assertEqual(out['pending_images']+out['pending_metadata'],0)

    def test_monotonic_forward_sequences_and_stamps_required(self):
        self.meta(); self.assertTrue(self.pairer.push_image(image())['pair_valid'])
        p=self.new_pairer()
        out=self.meta(p,metadata(sequence=2,stamp=dict(sec=122,nanosec=0)))
        self.assertTrue(out['fault_latched'])
        p=self.new_pairer(); self.meta(p,metadata(sequence=2,stamp=dict(sec=124,nanosec=0)))
        self.assertTrue(p.push_image(image(stamp=dict(sec=124,nanosec=0)))['pair_valid'])

    def test_consumer_restart_cannot_replay_consumed_frame(self):
        self.meta(); self.pairer.push_image(image()); self.ledger.close()
        self.ledger=SqliteReplayLedger(self.path,expected=PINS); self.addCleanup(self.ledger.close)
        p=self.new_pairer(); self.assertTrue(self.meta(p)['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],1)

    def test_two_consumers_exactly_one_pair(self):
        second=SqliteReplayLedger(self.path,expected=PINS); self.addCleanup(second.close)
        p2=self.new_pairer(ledger=second)
        self.meta(); self.meta(p2)
        outputs=[]
        threads=[threading.Thread(target=lambda p=p:outputs.append(p.push_image(image())))
                 for p in (self.pairer,p2)]
        for t in threads:t.start()
        for t in threads:t.join(timeout=5)
        self.assertEqual(len(outputs),2)
        self.assertEqual(sum(o['pair_valid'] for o in outputs),1)
        for out in outputs:self.assert_stop(out)

    def test_storage_failure_and_cas_loss_expose_no_pair(self):
        for outcome in ('error','cas'):
            p=self.new_pairer(); self.meta(p)
            with patch.object(self.ledger,'consume',side_effect=OSError('disk') if outcome=='error' else None,
                              return_value=False):
                out=p.push_image(image())
            self.assert_empty(out); self.assertTrue(out['fault_latched'])
            self.assertEqual(self.ledger.read()['sequence'],0)

    def test_commit_latency_may_consume_but_never_release_stale_pair(self):
        self.meta(); consume=self.ledger.consume
        def delayed(**kw):
            accepted=consume(**kw); self.now+=.6; return accepted
        with patch.object(self.ledger,'consume',side_effect=delayed):
            out=self.pairer.push_image(image())
        self.assert_empty(out); self.assertEqual(self.ledger.read()['sequence'],1)

    def test_uncertain_commit_exposes_no_pair_and_cannot_be_replayed(self):
        self.meta(); consume=self.ledger.consume
        def uncertain(**kw):
            consume(**kw); raise OSError('simulated response lost after commit')
        with patch.object(self.ledger,'consume',side_effect=uncertain):
            out=self.pairer.push_image(image())
        self.assert_empty(out);self.assertTrue(out['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],1)
        self.assertTrue(self.meta(self.new_pairer())['fault_latched'])

    def test_metadata_bytearray_snapshot_and_waiting_ages(self):
        raw=bytearray(metadata().encode());self.meta(raw=raw)
        raw[:]=b'corrupted after callback';self.now+=.1
        out=self.pairer.push_image(image())
        self.assertTrue(out['pair_valid'])
        self.assertAlmostEqual(out['pair']['metadata_source_age_s'],.12)
        self.assertAlmostEqual(out['pair']['image']['source_age_s'],.02)

    def test_paired_payload_composes_with_metric_and_raw_shadow_stop_only(self):
        from kinect_metric_projection import project_depth_points
        from test_kinect_metric_projection import fixture as calibration_fixture
        from test_factory_metric_shadow import FactoryMetricShadowIntegrationTests
        self.meta();paired=self.pairer.push_image(image())
        cal,pins,meta=calibration_fixture()
        pair=paired['pair'];self.assertEqual(pair['factory']['model'],cal['model'])
        meta.update(receipt_age_s=pair['image']['receipt_age_s'],
                    source_age_s=pair['image']['source_age_s'])
        metric=project_depth_points(pair['image']['data'],calibration=cal,
            expected=pins,metadata=meta,pixels=((320,240),),clock=lambda:10.)
        self.assertTrue(metric['projection_valid']);self.assertIs(metric['motion_authorized'],False)
        # Existing TEST-ONLY raw-sensor harness receives the exact paired bytes.
        harness=FactoryMetricShadowIntegrationTests()
        _,_,shadow=harness.compose(raw=pair['image']['data'])
        harness.assert_stopped(shadow);self.assertTrue(shadow['synthetic_route_found'])
        self.assertFalse(self.pairer.poll()['pair_valid'])

    def test_processing_latency_and_reversed_clock_fail_closed(self):
        self.meta()
        from kinect_frame_pairing import assess_depth
        def slow(*a,**kw):
            result=assess_depth(*a,**kw); self.now+=.6; return result
        with patch('kinect_frame_pairing.assess_depth',side_effect=slow):
            self.assert_empty(self.pairer.push_image(image()))
        self.assertEqual(self.ledger.read()['sequence'],0)
        p=self.new_pairer(); p.poll(); self.now-=1
        self.assertTrue(p.poll()['fault_latched'])
        for value in (True,float('nan'),float('inf'),-1,1e16):
            self.assertTrue(self.new_pairer(clock=lambda:value).poll()['fault_latched'])

    def test_parser_clock_samples_participate_in_global_monotonic_latch(self):
        samples=iter((10.,10.2,10.2,10.1))
        p=self.new_pairer(clock=lambda:next(samples))
        out=self.meta(p)
        self.assert_empty(out);self.assertTrue(out['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_optional_adapter_age_anchor_counts_handoff_latency(self):
        self.now=10.2
        self.pairer.push_image(image(),ages_at_monotonic_s=10.)
        out=self.meta()
        self.assertTrue(out['pair_valid'])
        self.assertAlmostEqual(out['pair']['image']['receipt_age_s'],.21)
        self.assertAlmostEqual(out['pair']['image']['source_age_s'],.22)

    def test_stale_future_and_malformed_adapter_age_anchors(self):
        for anchor in (True,float('nan'),-1,10.1):
            out=self.new_pairer().push_image(image(),ages_at_monotonic_s=anchor)
            self.assert_empty(out);self.assertTrue(out['fault_latched'])
        self.assert_empty(self.new_pairer().push_image(image(),ages_at_monotonic_s=9.))
        p=self.new_pairer()
        out=p.push_metadata(metadata(),receipt_age_s=.01,source_age_s=.02,ages_at_monotonic_s=9.)
        self.assert_empty(out);self.assertEqual(self.ledger.read()['sequence'],0)

    def test_stale_or_missing_age_unknown_and_disconnect_latched(self):
        for age in (.51,-1,True,None,float('nan')):
            self.assert_empty(self.new_pairer().push_image(image(source_age_s=age)))
            self.assert_empty(self.meta(self.new_pairer(),source_age_s=age))
        self.pairer.push_image(image()); self.assertTrue(self.pairer.disconnect()['fault_latched'])
        self.assert_empty(self.meta()); self.assertEqual(self.ledger.read()['sequence'],0)

    def test_configuration_bounds_and_ledger_pins(self):
        for bound in (0,4,True,1.0):
            with self.assertRaises(ValueError):self.new_pairer(max_pending=bound)
        with self.assertRaises(ValueError):self.new_pairer(expected=dict(PINS,serial='OTHER'))
        with self.assertRaises(ValueError):self.new_pairer(ledger=object())
        for backend in ('auto','bad'):
            with self.assertRaises(ValueError):self.new_pairer(backend=backend)

    def test_optional_numpy_pairing_endian_padding_parity(self):
        try:import numpy  # noqa: F401 - optional backend is explicit, never silent.
        except ImportError:self.skipTest('NumPy not installed; Jetson parity required')
        import struct
        raw=(struct.pack('>H',2000)*640+b'\xff\xff')*480
        results=[]
        for backend in ('python','numpy'):
            path=os.path.join(self.tmp.name,backend+'.db')
            with SqliteReplayLedger(path,expected=PINS,create=True) as ledger:
                p=self.new_pairer(ledger=ledger,backend=backend)
                self.meta(p)
                out=p.push_image(image(data=raw,step=1282,is_bigendian=True))
                self.assertTrue(out['pair_valid']);self.assert_stop(out)
                results.append(out)
        self.assertEqual(results[0],results[1])


if __name__=='__main__':unittest.main()
