"""Actual read-only temp-file reader to offline receiver/replay integration."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kinect_receive_adapter import ReceiveAdapter
from kinect_replay_ledger import SqliteReplayLedger
from native_movement_fault import NativeMovementFaultReader, ABSENT_FAULT_SHA256
from test_kinect_factory_evidence import PINS, fixture
from test_kinect_receive_adapter import image


class NativeReceiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.native = self.root / 'native'
        self.native.mkdir(mode=0o700)
        self.boot = self.root / 'boot'
        self.boot.write_text(PINS['boot'])
        self.fault = self.native / 'movement-fault.json'
        self.consumed = self.native / 'consumed-requests.json'
        self.consumed.write_bytes(b'{"do-not-replay":"unchanged"}')
        self.clock = {'monotonic_s':10.,'source_clock_ns':123020000456,
                      'clock_domain':'ros-system','monotonic_domain':'host-monotonic',
                      'boot':PINS['boot']}
        self.reader = self.make_reader()
        self.ledger = SqliteReplayLedger(str(self.root/'replay.db'),expected=PINS,create=True)
        self.addCleanup(self.ledger.close)
        self.adapter = self.make_adapter(self.reader)

    def make_reader(self):
        return NativeMovementFaultReader(directory=str(self.native),expected_boot=PINS['boot'],
            monotonic_domain='host-monotonic',boot_path=str(self.boot),
            clock=lambda:self.clock['monotonic_s'])

    def make_adapter(self, reader):
        return ReceiveAdapter(expected=PINS,ledger=self.ledger,
            clock_sample=lambda:dict(self.clock),persistent_fault_snapshot=reader,
            expected_fault_sha256=ABSENT_FAULT_SHA256,
            expected_clock_domain='ros-system',expected_monotonic_domain='host-monotonic')

    def pair(self):
        self.adapter.accept_image(image())
        return self.adapter.accept_factory(json.dumps(fixture()))

    def assert_stop(self, result):
        self.assertTrue(result['stop'])
        self.assertEqual(result['decision'],'STOP')
        for key in ('source_binding_verified','geometry_usable','coverage_qualified',
                    'navigation_valid','motion_authorized'):
            self.assertIs(result[key],False)

    def test_absence_allows_only_offline_pair_no_native_request_writes(self):
        before = self.consumed.read_bytes()
        result = self.pair()
        self.assertTrue(result['pair_valid'])
        self.assert_stop(result)
        self.assertEqual(self.ledger.read()['sequence'],1)
        self.assertEqual(self.consumed.read_bytes(),before)
        self.assertFalse(self.fault.exists())
        self.assertEqual(set(os.listdir(self.native)),{'consumed-requests.json'})

    def test_present_completed_or_false_json_never_means_clear(self):
        for content in (b'{"event":"movement_complete"}',b'{"fault_active":false}',b''):
            self.fault.write_bytes(content)
            result = self.make_adapter(self.make_reader()).accept_image(image())
            self.assert_stop(result)
            self.assertTrue(result['fault_latched'])
            self.assertEqual(self.fault.read_bytes(),content)
            self.assertEqual(self.ledger.read()['sequence'],0)

    def test_appearance_after_pending_image_latches_and_removal_does_not_resume(self):
        self.assertFalse(self.adapter.accept_image(image())['pair_valid'])
        self.fault.write_bytes(b'native fault')
        result = self.adapter.accept_factory(json.dumps(fixture()))
        self.assert_stop(result)
        self.assertTrue(result['fault_latched'])
        self.fault.unlink()  # TEST fixture only; production reader never deletes.
        self.assertTrue(self.adapter.poll()['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_fault_after_commit_suppresses_output_without_undoing_consumption(self):
        original = self.ledger.consume
        def commit_then_fault(**kw):
            out = original(**kw)
            self.fault.write_bytes(b'fault after CAS')
            return out
        with patch.object(self.ledger,'consume',side_effect=commit_then_fault):
            result = self.pair()
        self.assert_stop(result)
        self.assertTrue(result['fault_latched'])
        self.assertFalse(result['pair_valid'])
        self.assertEqual(self.ledger.read()['sequence'],1)
        self.assertEqual(self.fault.read_bytes(),b'fault after CAS')

    def test_fault_stays_blocked_after_adapter_reader_reconstruction(self):
        self.fault.write_bytes(b'old fault')
        for _ in range(2):
            result = self.make_adapter(self.make_reader()).poll()
            self.assertTrue(result['fault_latched'])
            self.assert_stop(result)

    def test_boot_change_and_reader_error_latch_without_replay(self):
        self.adapter.poll()
        self.boot.write_text('22345678-1234-5678-1234-567812345678')
        self.assertTrue(self.adapter.poll()['fault_latched'])
        self.boot.write_text(PINS['boot'])
        self.assertTrue(self.adapter.poll()['fault_latched'])
        self.assertEqual(self.ledger.read()['sequence'],0)

    def test_directory_replacement_cannot_rejuvenate_existing_reader(self):
        self.adapter.poll()
        self.native.rename(self.root/'old-native')
        self.native.mkdir(mode=0o700)
        result = self.adapter.poll()
        self.assertTrue(result['fault_latched'])
        self.assert_stop(result)


if __name__ == '__main__':
    unittest.main()
