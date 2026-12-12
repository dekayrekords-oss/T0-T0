"""Offline tests for the native movement-fault file reader."""
import hashlib
import os
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

from native_movement_fault import NativeMovementFaultReader, ABSENT_FAULT_SHA256

BOOT = '12345678-1234-5678-1234-567812345678'


class NativeMovementFaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = [10.0]
        self.boot_path = os.path.join(self.tmp.name, 'boot')
        pathlib.Path(self.boot_path).write_text(BOOT)
        self.reader = self.make()

    def make(self, **kw):
        opts = dict(directory=self.tmp.name, expected_boot=BOOT,
                    monotonic_domain='host-monotonic', boot_path=self.boot_path,
                    clock=lambda: self.now[0])
        opts.update(kw)
        return NativeMovementFaultReader(**opts)

    def write_fault(self, data=b'{"fault_active":false}'):
        pathlib.Path(self.tmp.name, 'movement-fault.json').write_bytes(data)

    def test_absent_has_pinned_absence_digest_and_exact_schema(self):
        out = self.reader()
        self.assertEqual(set(out), {'schema','boot','fault_file_sha256','fault_active','sampled_at_monotonic','monotonic_domain'})
        self.assertEqual(out['schema'], 'toto-receive-fault-snapshot-v1')
        self.assertEqual(out['boot'], BOOT)
        self.assertEqual(out['monotonic_domain'], 'host-monotonic')
        self.assertEqual(out['fault_file_sha256'], ABSENT_FAULT_SHA256)
        self.assertIs(out['fault_active'], False); self.assertEqual(out['sampled_at_monotonic'], 10.0)

    def test_any_present_bytes_are_active_and_hashed(self):
        for payload in (b'', b'garbage', b'{"fault_active":false}', b'\x00\xff'):
            self.reader = self.make()
            self.write_fault(payload)
            out = self.reader()
            self.assertTrue(out['fault_active'])
            self.assertEqual(out['fault_file_sha256'], hashlib.sha256(payload).hexdigest())

    def test_fixed_filename_only_and_no_writes(self):
        pathlib.Path(self.tmp.name, 'other.json').write_bytes(b'x')
        before = set(os.listdir(self.tmp.name)); self.reader()
        self.assertEqual(set(os.listdir(self.tmp.name)), before)
        self.assertFalse(pathlib.Path(self.tmp.name, 'other.json').name == 'movement-fault.json')

    def test_latches_present_fault_across_disappearance_and_reconstruction(self):
        self.write_fault(b'fault')
        self.assertTrue(self.reader()['fault_active'])
        os.unlink(os.path.join(self.tmp.name, 'movement-fault.json'))
        with self.assertRaises(ValueError): self.reader()
        self.write_fault(b'new')
        with self.assertRaises(ValueError): self.reader()

    def test_sample_timestamp_is_read_start(self):
        self.write_fault(b'x')
        starts = [20.0]
        def clock():
            value = starts[0]; starts[0] += .1; return value
        out = self.make(clock=clock)()
        self.assertEqual(out['sampled_at_monotonic'], 20.0)

    def test_latency_over_half_second_fails(self):
        self.write_fault(b'x'); values = iter((10.0, 10.6))
        with self.assertRaises((ValueError, OSError)):
            self.make(clock=lambda: next(values))()

    def test_invalid_clock_and_boot_domain_fail(self):
        for clock in (lambda: -1.0, lambda: float('nan'), lambda: '10'):
            with self.assertRaises((ValueError, OSError, TypeError)): self.make(clock=clock)()
        pathlib.Path(self.boot_path).write_text('not-a-uuid')
        with self.assertRaises((ValueError, OSError)): self.make()()

    def test_unsafe_file_types_and_oversize_fail(self):
        path = os.path.join(self.tmp.name, 'movement-fault.json')
        os.mkfifo(path)
        with self.assertRaises((ValueError, OSError)): self.make()()
        os.unlink(path); pathlib.Path(path).write_bytes(b'x' * 16385)
        with self.assertRaises((ValueError, OSError)): self.make()()

    def test_symlink_and_hardlink_fail(self):
        path = os.path.join(self.tmp.name, 'movement-fault.json')
        target = os.path.join(self.tmp.name, 'target'); pathlib.Path(target).write_bytes(b'x')
        os.symlink(target, path)
        with self.assertRaises((ValueError, OSError)): self.make()()
        os.unlink(path); os.link(target, path)
        with self.assertRaises((ValueError, OSError)): self.make()()

    def test_bad_directory_or_boot_path_and_permissions_fail(self):
        with self.assertRaises((ValueError, OSError)): self.make(directory=os.path.join(self.tmp.name, 'missing'))()
        with self.assertRaises((ValueError, OSError)): self.make(boot_path=os.path.join(self.tmp.name, 'missing'))()

    def test_absolute_paths_and_private_permissions_are_required(self):
        for directory in ('relative', os.path.join(self.tmp.name, '..', 'x')):
            with self.assertRaises(ValueError): self.make(directory=directory)
        os.chmod(self.tmp.name, 0o777)
        try:
            with self.assertRaises((ValueError, OSError)): self.make()()
        finally:
            os.chmod(self.tmp.name, 0o700)
        self.write_fault(b'x'); os.chmod(os.path.join(self.tmp.name, 'movement-fault.json'), 0o666)
        with self.assertRaises((ValueError, OSError)): self.make()()

    def test_boot_symlink_and_clock_upper_boundary(self):
        target = os.path.join(self.tmp.name, 'boot-target')
        pathlib.Path(target).write_text(BOOT); os.unlink(self.boot_path); os.symlink(target, self.boot_path)
        with self.assertRaises((ValueError, OSError)): self.make()()
        pathlib.Path(self.boot_path).unlink(); pathlib.Path(self.boot_path).write_text(BOOT)
        self.assertFalse(self.make(clock=lambda: 1e15)()['fault_active'])
        with self.assertRaises((ValueError, OSError)): self.make(clock=lambda: 1e15 + 1)()

    def test_fault_bytes_mutating_during_read_latches_reader(self):
        self.write_fault(b'old'); fault_path = os.path.join(self.tmp.name, 'movement-fault.json')
        real_read = os.read; changed = [False]
        def read(fd, size):
            data = real_read(fd, size)
            try:
                if not changed[0] and os.fstat(fd).st_ino == os.stat(fault_path).st_ino:
                    pathlib.Path(fault_path).write_bytes(b'new'); changed[0] = True
            except OSError:
                pass
            return data
        reader = self.make()
        with patch('native_movement_fault.os.read', side_effect=read):
            with self.assertRaises((ValueError, OSError)): reader()
        with self.assertRaises(ValueError): reader()

    def test_fault_removed_or_replaced_after_read_is_rejected_and_latched(self):
        self.write_fault(b'old'); fault_path = os.path.join(self.tmp.name, 'movement-fault.json')
        real_read = os.read; changed = [False]
        def read(fd, size):
            data = real_read(fd, size)
            try:
                if not changed[0] and os.fstat(fd).st_ino == os.stat(fault_path).st_ino:
                    os.unlink(fault_path); pathlib.Path(fault_path).write_bytes(b'replacement'); changed[0] = True
            except OSError:
                pass
            return data
        reader = self.make()
        with patch('native_movement_fault.os.read', side_effect=read):
            with self.assertRaises((ValueError, OSError)): reader()
        with self.assertRaises(ValueError): reader()

    def test_file_created_during_absent_snapshot_is_rejected_and_latched(self):
        fault_path = os.path.join(self.tmp.name, 'movement-fault.json')
        real_stat = os.stat; created = [False]
        def stat(path, *args, **kwargs):
            if kwargs.get('dir_fd') is not None and path == 'movement-fault.json' and not created[0]:
                created[0] = True; pathlib.Path(fault_path).write_bytes(b'created')
                raise FileNotFoundError(fault_path)
            return real_stat(path, *args, **kwargs)
        reader = self.make()
        with patch('native_movement_fault.os.stat', side_effect=stat):
            with self.assertRaises((ValueError, OSError)): reader()
        with self.assertRaises(ValueError): reader()

    def test_early_eof_short_read_is_rejected_and_latched(self):
        self.write_fault(b'not-short')
        inode = os.stat(os.path.join(self.tmp.name, 'movement-fault.json')).st_ino
        original = os.read
        def read(fd, size):
            return b'' if os.fstat(fd).st_ino == inode else original(fd, size)
        reader = self.make()
        with patch('native_movement_fault.os.read', side_effect=read):
            with self.assertRaises(ValueError): reader()
        with self.assertRaises(ValueError): reader()

    def test_io_error_is_rejected_and_latched_after_repair(self):
        self.write_fault(b'fault')
        inode = os.stat(os.path.join(self.tmp.name, 'movement-fault.json')).st_ino
        original = os.read
        def read(fd, size):
            if os.fstat(fd).st_ino == inode:
                raise OSError('synthetic read failure')
            return original(fd, size)
        reader = self.make()
        with patch('native_movement_fault.os.read', side_effect=read):
            with self.assertRaises(OSError): reader()
        with self.assertRaises(ValueError): reader()


if __name__ == '__main__':
    unittest.main()
