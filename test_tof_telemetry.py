import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import tof_telemetry as tof
from dashboard import tof_status
from usb_identity import validate_fd


def frame(values=None):
    values = values or [20, 3500, 0, 4000, 19, 3501, 50, 65535]
    return b''.join(('y{}: {},\r\n'.format(i, ','.join(map(str, values)))).encode()
                    for i in range(8))


class Tests(unittest.TestCase):
    def test_mount_metadata_is_local_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tof-mounts.json'
            valid = {'schema': 1, 'mounts': {
                tof.SERIALS['1']: {'observed_mount_label': 'robot_right', 'location_identified': True},
                tof.SERIALS['2']: {'observed_mount_label': 'robot_left', 'location_identified': True}}}
            path.write_text(json.dumps(valid))
            labels = tof.mount_metadata(path)
            self.assertEqual(labels[tof.SERIALS['1']]['observed_mount_label'], 'robot_right')
            self.assertTrue(labels[tof.SERIALS['2']]['location_identified'])
            for bad in ({'schema': 2, 'mounts': valid['mounts']},
                        {'schema': True, 'mounts': valid['mounts']},
                        {'schema': 1, 'mounts': {'wrong': valid['mounts'][tof.SERIALS['1']]}},
                        {'schema': 1, 'mounts': {
                            tof.SERIALS['1']: valid['mounts'][tof.SERIALS['1']],
                            tof.SERIALS['2']: valid['mounts'][tof.SERIALS['1']]}}):
                path.write_text(json.dumps(bad))
                self.assertTrue(all(v['observed_mount_label'] is None
                                    for v in tof.mount_metadata(path).values()))
            path.write_text(json.dumps({'schema': 1, 'mounts': {
                tof.SERIALS['1']: valid['mounts'][tof.SERIALS['1']]}}))
            self.assertTrue(all(v['observed_mount_label'] is None for v in tof.mount_metadata(path).values()))
            path.write_text('{"schema":1,"mounts":{"%s":{"observed_mount_label":"robot_right","location_identified":true},"%s":{"observed_mount_label":"robot_left","location_identified":true},"%s":1}' % (tof.SERIALS['1'], tof.SERIALS['2'], tof.SERIALS['1']))
            self.assertTrue(all(v['observed_mount_label'] is None for v in tof.mount_metadata(path).values()))

    def test_chunked_grid_and_unknowns(self):
        parser = tof.GridParser(); grids = []
        for byte in frame():
            grids.extend(parser.feed(bytes((byte,))))
        self.assertEqual(len(grids), 1)
        self.assertEqual(grids[0][0], [20, 3500, None, None, None, None, 50, None])

    def test_incomplete_out_of_order_garbage_and_recovery(self):
        for bad in (b'y2: 1,1,1,1,1,1,1,1\n', b'y0: 100,100\n', b'x'*20000+b'\n'):
            parser = tof.GridParser()
            self.assertEqual(parser.feed(frame().split(b'y3:')[0]+bad), [])
            self.assertLessEqual(len(parser.buffer), 256)
            self.assertEqual(len(parser.feed(frame())), 1)
        self.assertEqual(tof.GridParser().feed(frame()[:-1]), [])

    def test_duplicate_row_does_not_mix_grids(self):
        parser = tof.GridParser()
        rows = frame().splitlines(keepends=True)
        self.assertEqual(parser.feed(b''.join(rows[:3])+rows[2]+b''.join(rows[3:])), [])
        self.assertEqual(len(parser.feed(frame())), 1)

    def test_fresh_stale_disconnected_boot_identity_and_bad_grid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'tof-1.json'
            data = dict(usb_serial=tof.SERIALS['1'], board='1', boot_id='boot',
                        sampled_monotonic=100, connected=True,
                        grid_mm=[[20]*8 for _ in range(8)])
            tof.atomic_write(path, data)
            def load(now=100.5): return tof_status.load(directory, now, 'boot')[0]
            self.assertTrue(load()['fresh'])
            for now in (101, 99):
                self.assertFalse(load(now)['fresh']); self.assertIsNone(load(now)['grid_mm'])
            for key, value in [('connected', False), ('boot_id', 'old'), ('usb_serial', tof.SERIALS['2']),
                               ('board', '2'), ('grid_mm', [[4000]*8]*8),
                               ('grid_mm', [[True]*8]*8), ('grid_mm', [[20]*7]*8),
                               ('sampled_monotonic', float('nan'))]:
                changed = dict(data); changed[key] = value
                path.write_text(json.dumps(changed))
                self.assertFalse(load()['fresh']); self.assertIsNone(load()['grid_mm'])
            for content in ('{', '[]', 'x'*8193):
                path.write_text(content); self.assertFalse(load()['fresh'])

    def test_dashboard_mount_labels_fail_closed_and_safety_flags_stay_false(self):
        with tempfile.TemporaryDirectory() as directory:
            for board, serial, label in [('1', tof.SERIALS['1'], 'robot_right'),
                                         ('2', tof.SERIALS['2'], 'robot_left')]:
                tof.atomic_write(Path(directory)/('tof-'+board+'.json'), {
                    'usb_serial': serial, 'board': board, 'boot_id': 'boot',
                    'sampled_monotonic': 100, 'connected': True,
                    'grid_mm': [[20]*8 for _ in range(8)],
                    'observed_mount_label': label, 'location_identified': True,
                    'orientation_verified': True, 'navigation_enabled': True})
            data = tof_status.load(directory, 100.2, 'boot')
            self.assertEqual([x['observed_mount_label'] for x in data], ['robot_right', 'robot_left'])
            self.assertTrue(all(not x['orientation_verified'] and not x['navigation_enabled'] for x in data))
            Path(directory, 'tof-2.json').write_text(json.dumps({
                'usb_serial': tof.SERIALS['2'], 'board': '2', 'boot_id': 'boot',
                'sampled_monotonic': 100, 'connected': True,
                'grid_mm': [[20]*8 for _ in range(8)],
                'observed_mount_label': 'robot_right', 'location_identified': True}))
            data = tof_status.load(directory, 100.2, 'boot')
            self.assertTrue(all(x['observed_mount_label'] is None for x in data))
            self.assertTrue(all(x['orientation_verified'] is False and x['navigation_enabled'] is False for x in data))
            self.assertIsNone(tof_status.load(directory, 102, 'boot')[0]['grid_mm'])

    def test_open_is_read_only_and_rejects_wrong_identity(self):
        with patch.object(tof.subprocess, 'run', return_value=MagicMock(returncode=1, stdout=b'', stderr=b'')), \
                patch.object(tof.os, 'open', return_value=8) as opened, \
                patch.object(tof.os, 'close') as closed, patch.object(tof.fcntl, 'ioctl'), \
                patch.object(tof, 'validate_fd', side_effect=ValueError('Wrong board')):
            with self.assertRaises(ValueError): tof.open_sensor('1')
            self.assertEqual(opened.call_args[0][1] & os_access_mask(), 0)
            closed.assert_called_once_with(8)

    def test_identity_gate_checks_open_fd_properties(self):
        import os, stat
        expected = {'ID_SERIAL_SHORT': 'expected'}
        with patch('usb_identity.os.fstat', return_value=MagicMock(st_mode=stat.S_IFCHR, st_rdev=1)), \
                patch('usb_identity.os.major', return_value=166), patch('usb_identity.os.minor', return_value=1), \
                patch('usb_identity.subprocess.run', return_value=MagicMock(stdout='ID_SERIAL_SHORT=other\n')):
            with self.assertRaises(ValueError): validate_fd(8, expected)

    def test_owned_port_never_opened(self):
        with patch.object(tof.subprocess, 'run', return_value=MagicMock(returncode=0, stdout=b'42', stderr=b'')), \
                patch.object(tof.os, 'open') as opened:
            with self.assertRaises(ValueError): tof.open_sensor('2')
            opened.assert_not_called()

    def test_failure_and_shutdown_clear_grid(self):
        import threading
        stop = threading.Event(); emitted = []
        with patch.object(tof, 'STOP', stop), patch.object(stop, 'wait', side_effect=lambda _: stop.set()), \
                patch.object(tof.Path, 'read_text', return_value='boot'), \
                patch.object(tof, 'open_sensor', side_effect=OSError('Disconnected')), \
                patch.object(tof, 'atomic_write', side_effect=lambda p, data: emitted.append(data)):
            tof.run('1', Path('unused'))
        self.assertEqual(emitted[0]['errors'], 1)
        self.assertTrue(all(d['grid_mm'] is None and not d['connected'] for d in emitted))
        self.assertTrue(all(d['serial_bytes_sent'] == 0 for d in emitted))


def os_access_mask():
    import os
    return os.O_ACCMODE


if __name__ == '__main__': unittest.main()
