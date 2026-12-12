"""Synthetic end-to-end archives only: no robot, ROS or device connection."""
import copy
import io
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from array import array

import sensor_archive_session as session_module
from sensor_archive_session import (ArchiveSession, digest, json_bytes,
                                    source_inventory, verify_archive)

BOOT = '12345678-1234-1234-1234-123456789abc'
FAULT = 'a' * 64
SOURCE_NS = 1_700_000_000_000_000_001


def image(stamp=SOURCE_NS, endian=False, padding=0):
    row = struct.pack(('>' if endian else '<') + '640H',
                      0, 10000, 10001, 1234, *([1500] * 636)) + b'\xde\xad' * (padding // 2)
    return dict(header=dict(frame_id='kinect_depth_optical_frame',
                            stamp=dict(sec=stamp // 10**9, nanosec=stamp % 10**9)),
                width=640, height=480, encoding='16UC1', step=1280 + padding,
                is_bigendian=endian, data=array('B', row * 480))


def scan(stamp=SOURCE_NS):
    return dict(header=dict(frame_id='laser', stamp=dict(sec=stamp // 10**9,
                nanosec=stamp % 10**9)), ranges=array('f', [1.] * 50),
                intensities=array('f'), angle_min=0., angle_max=.49,
                angle_increment=.01, time_increment=.0001, scan_time=.1,
                range_min=.1, range_max=10.)


class Rig:
    """Fresh fake guard samples, independently controlled header/ROS/mono clocks."""
    def __init__(self, parent):
        self.parent, self.now, self.source = Path(parent).resolve(), 10**9, SOURCE_NS + 10**7
        self.updates, self.sessions = {}, []

    def clock(self):
        self.now += 1_000_000
        return self.now

    def runtime(self):
        return dict(host='toto-orin', boot=BOOT, motion_enabled=False,
            firmware_block=True, drive_gate_absent=True, fault_sha256=FAULT,
            fault_active=True, sampled_at_monotonic=self.now / 1e9, **{}) | self.updates

    def start(self, samples=1, suffix='test0001'):
        setup = json_bytes(dict(schema='toto-raw-scene-description-v1',
            scene_label='SYNTHETIC SOFTWARE FIXTURE, NOT A REAL SCENE',
            reported_context={'synthetic': True}, placement_verified=False, motion_authorized=False))
        session = ArchiveSession(self.parent / ('sensor-raw-capture.' + suffix),
            expected_boot=BOOT, expected_fault_sha256=FAULT, setup_bytes=setup,
            expected_setup_sha256=digest(setup),
            expected_code_sha256=digest(json_bytes(source_inventory())),
            samples=samples, parent=self.parent, runtime_reader=self.runtime,
            clock=self.clock, source_clock=lambda: self.source)
        self.sessions.append(session)
        return session

    def receive(self, session, kind, stamp=SOURCE_NS):
        self.source = stamp + 10**7
        return session.receive(kind, image(stamp) if kind == 'depth' else scan(stamp))

    def complete(self, samples=1):
        session = self.start(samples)
        for index in range(samples):
            for kind in ('depth', 'scan'):
                # Distinct source stamps do NOT establish synchronization.
                self.receive(session, kind, SOURCE_NS + index * 10**7 + (kind == 'scan'))
        return session, session.seal()

    def close(self):
        for session in self.sessions:
            session.close()


class ArchiveSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.rig = Rig(self.temp.name)

    def tearDown(self):
        self.rig.close()
        self.temp.cleanup()

    def test_real_roundtrip_exact_bytes_and_historical_authority(self):
        session, receipt = self.rig.complete(3)
        report = verify_archive(session.path, receipt['manifest_sha256'])
        self.assertEqual(len(report['records']), 6)
        self.assertFalse(report['current_live_evidence'])
        self.assertFalse(report['synchronization_verified'])
        self.assertTrue(all(v is False for v in report['authority'].values()))
        self.assertEqual((session.path / '01-depth.bin').read_bytes(), image()['data'].tobytes())
        self.assertEqual(report['records'][0]['diagnostic']['summary'],
                         dict(unknown=960, invalid=480, returned=305760))
        self.assertTrue(all(record['runtime_pre']['fault_active'] is True for record in session.records))

    def test_copy_freezes_ros_mutable_buffers(self):
        session = self.rig.start()
        message = image()
        original = message['data'].tobytes()
        session.receive('depth', message)
        message['data'][0] ^= 1
        self.assertEqual((session.path / '01-depth.bin').read_bytes(), original)

    def test_no_retries_or_overwriting_attempt(self):
        session = self.rig.start()
        before = (session.path / 'attempt.json').read_bytes()
        with self.assertRaises(FileExistsError):
            self.rig.start()
        self.assertEqual((session.path / 'attempt.json').read_bytes(), before)

    def test_incomplete_or_communication_silence_does_not_seal(self):
        session = self.rig.start()
        self.rig.receive(session, 'depth')
        with self.assertRaises(ValueError):
            session.seal()
        self.assertTrue((session.path / 'failure.json').is_file())
        self.assertFalse((session.path / 'manifest.json').exists())
        failure = session_module.strict_json((session.path / 'failure.json').read_bytes())
        self.assertEqual(failure['commit_state'], 'partial_uncommitted')
        self.assertIs(failure['manifest_may_exist_after_io_failure'], False)

    def test_deadline_and_receipt_clock_rollback_terminal(self):
        for change in (lambda r: setattr(r, 'now', r.now + 16 * 10**9),
                       lambda r: setattr(r, 'now', 1)):
            session = self.rig.start(suffix='clock%03d' % len(self.rig.sessions))
            change(self.rig)
            with self.assertRaises(ValueError):
                self.rig.receive(session, 'scan')
            self.assertIsNotNone(session.error)
            self.assertFalse(session.completed)
            self.rig.now = 10**9

    def test_runtime_wrong_true_numeric_missing_are_terminal(self):
        for key, value in (('motion_enabled', True), ('motion_enabled', 0),
                ('fault_active', False), ('fault_active', 1), ('firmware_block', None),
                ('drive_gate_absent', False), ('boot', BOOT[:-1] + 'd'),
                ('fault_sha256', 'b' * 64), ('sampled_at_monotonic', -1)):
            session = self.rig.start(suffix='guards%03d' % len(self.rig.sessions))
            self.rig.updates = {key: value}
            with self.assertRaises(ValueError, msg=key):
                self.rig.receive(session, 'scan')
            self.assertFalse((session.path / 'manifest.json').exists())
            self.rig.updates = {}

    def test_mutated_source_inventory_prevents_commit(self):
        session = self.rig.start()
        self.rig.receive(session, 'depth')
        self.rig.receive(session, 'scan')
        with patch.object(session_module, 'source_inventory', return_value={}):
            with self.assertRaises(ValueError):
                session.seal()
        self.assertFalse((session.path / 'manifest.json').exists())

    def test_duplicates_backward_and_stale_retained_but_excluded(self):
        session = self.rig.start(3)
        for stamp in (SOURCE_NS, SOURCE_NS, SOURCE_NS - 1, SOURCE_NS + 1, SOURCE_NS + 2):
            self.rig.receive(session, 'scan', stamp)
        self.assertEqual(session.counts['scan'], 3)
        self.assertEqual([record['header_relation'] for record in session.records],
            ['first_observed_header', 'duplicate_observed_header', 'backward_observed_header',
             'increasing_observed_header', 'increasing_observed_header'])
        self.assertTrue(all((session.path / record['filename']).is_file() for record in session.records))
        session2 = self.rig.start(suffix='stale001')
        self.rig.source = SOURCE_NS + 10**9
        session2.receive('scan', scan())
        self.assertEqual(session2.counts['scan'], 0)
        self.assertEqual(session2.records[0]['metadata']['stamp_classification'], 'stale')

    def test_duplicate_flood_bounded_and_terminal(self):
        session = self.rig.start(3)
        for _ in range(6):
            self.rig.receive(session, 'scan')
        with self.assertRaises(ValueError):
            self.rig.receive(session, 'scan')
        self.assertEqual(len(session.records), 6)
        self.assertEqual(session.counts['scan'], 1)
        self.assertFalse(session.completed)

    def test_wrong_setup_or_code_digest_creates_no_attempt(self):
        setup = json_bytes(dict(schema='toto-raw-scene-description-v1', scene_label='synthetic',
            reported_context={}, placement_verified=False, motion_authorized=False))
        for setup_sha, code_sha in (('0' * 64, digest(json_bytes(source_inventory()))),
                                     (digest(setup), '0' * 64)):
            with self.assertRaises(ValueError):
                ArchiveSession(self.rig.parent / 'sensor-raw-capture.wrongpin',
                    expected_boot=BOOT, expected_fault_sha256=FAULT, setup_bytes=setup,
                    expected_setup_sha256=setup_sha, expected_code_sha256=code_sha,
                    parent=self.rig.parent, runtime_reader=self.rig.runtime, clock=self.rig.clock)
        self.assertEqual(list(self.rig.parent.iterdir()), [])

    def test_final_directory_fsync_failure_never_returns_success(self):
        session = self.rig.start()
        self.rig.receive(session, 'depth')
        self.rig.receive(session, 'scan')
        original, count = os.fsync, [0]
        def fail_final(fd):
            count[0] += 1
            if count[0] == 3:
                raise OSError('synthetic final directory durability failure')
            return original(fd)
        with patch.object(session_module.os, 'fsync', side_effect=fail_final):
            with self.assertRaises(OSError):
                session.seal()
        self.assertIsNotNone(session.error)
        self.assertTrue((session.path / 'failure.json').exists())
        failure = session_module.strict_json((session.path / 'failure.json').read_bytes())
        self.assertEqual(failure['commit_state'], 'uncertain_io_commit')
        self.assertIs(failure['manifest_may_exist_after_io_failure'], True)
        raw = (session.path / 'manifest.json').read_bytes()
        with self.assertRaises(ValueError):
            verify_archive(session.path, digest(raw))

    def test_private_directory_and_file_modes(self):
        session, receipt = self.rig.complete()
        self.assertEqual(session.path.stat().st_mode & 0o777, 0o700)
        for path in session.path.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(verify_archive(session.path, receipt['manifest_sha256']))

    def test_manifest_and_extra_member_rejection(self):
        session, receipt = self.rig.complete()
        with self.assertRaises(ValueError):
            verify_archive(session.path, '0' * 64)
        # A post-capture failure/unknown member invalidates a completed set.
        (session.path / 'unexpected').write_bytes(b'not a capture member')
        with self.assertRaises(ValueError):
            verify_archive(session.path, receipt['manifest_sha256'])

    def test_old_bundle_byte_integrity_is_separate_from_exact_reproduction(self):
        session, receipt = self.rig.complete()
        changed = dict(source_inventory(), **{'sensor_archive_run.py': 'b' * 64})
        with patch.object(session_module, 'source_inventory', return_value=changed):
            report = verify_archive(session.path, receipt['manifest_sha256'])
            self.assertTrue(report['verified_offline_integrity'])
            self.assertIs(report['exact_software_bundle_matches'], False)
            with self.assertRaises(ValueError):
                verify_archive(session.path, receipt['manifest_sha256'], require_same_code=True)


if __name__ == '__main__':
    unittest.main()
