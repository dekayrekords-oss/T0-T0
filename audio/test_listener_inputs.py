import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import listener_inputs as li
import whistle_private_worker as child

PCM = struct.pack('<hh', -800, 800) * 2400


class InputTests(unittest.TestCase):
    def test_energy_and_non_speech_noise(self):
        self.assertTrue(li.energy_gate(PCM))
        for pcm in (b'\0' * 9600, struct.pack('<h', 800) * 4800,
                    struct.pack('<h', 32767) + b'\0' * 9598):
            self.assertFalse(li.energy_gate(pcm))

    def test_energy_requires_five_full_frames(self):
        self.assertFalse(li.energy_gate(PCM[:4*960*2] + b'\0' * (960*2)))

    def test_pcm_type_and_bounds(self):
        for pcm in (None, 'x', bytearray(9600), b'\0' * 9598, b'\0' * (li.MAX_PCM+2), b'\0' * 9601):
            with self.subTest(pcm_type=type(pcm)), self.assertRaises(ValueError):
                li.energy_gate(pcm)

    def test_format_strict(self):
        for kwargs in ({'rate': 16000}, {'rate': 48000.0}, {'sample_width': True}, {'channels': True}):
            with self.assertRaises(ValueError):
                li.energy_gate(PCM, **kwargs)

    def test_capture_config(self):
        for n in (0, 4, True, 3.0, float('nan')):
            with self.assertRaises(ValueError):
                li.M1ACapture(seconds=n)
        with self.assertRaises(ValueError):
            li.M1ACapture(device='default')

    def capture(self, chunks, *, ready=True, running=False):
        stream = Mock()
        stream.fileno.return_value = 123
        proc = Mock(pid=321)
        proc.stdout = stream
        proc.poll.return_value = None if running else 0
        proc.wait.return_value = 0
        with patch.object(li.subprocess, 'Popen', return_value=proc) as launch, \
                patch.object(li.os, 'set_blocking'), \
                patch.object(li.select, 'select', return_value=([123] if ready else [], [], [])), \
                patch.object(li.os, 'read', side_effect=chunks), \
                patch.object(li.os, 'killpg') as kill:
            try:
                result = li.M1ACapture(seconds=1).capture()
            except Exception:
                stream.close.assert_called_once()
                if running:
                    kill.assert_called_once_with(321, 9)
                self.assertGreaterEqual(proc.wait.call_count, 1)
                raise
            stream.close.assert_called_once()
            self.assertEqual(launch.call_args.args[0], ['arecord', '-q', '-D', li.DEVICE,
                             '-f', 'S16_LE', '-c', '1', '-r', '48000', '-t', 'raw', '-d', '1'])
            self.assertEqual(launch.call_args.kwargs['stderr'], subprocess.DEVNULL)
            self.assertTrue(launch.call_args.kwargs['start_new_session'])
            return result

    def test_capture_exact(self):
        pcm = b'\0' * 96000
        self.assertEqual(self.capture([pcm, b'']), pcm)

    def test_capture_incomplete(self):
        with self.assertRaises(li.InputError):
            self.capture([b'\0' * 200, b''])

    def test_capture_oversize(self):
        with self.assertRaises(li.InputError):
            self.capture([b'\0' * 96001], running=True)

    def test_capture_timeout_reaps_owned_child(self):
        with self.assertRaises(li.InputError):
            self.capture([], ready=False, running=True)

    def test_wav_average_and_permissions_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = li._wav16k(struct.pack('<hhh', 0, 3, 6) * 1600, Path(directory))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with wave.open(str(path)) as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()),
                                 (1, 2, 16000, 1600))
                self.assertEqual(wav.readframes(1), struct.pack('<h', 3))
            with self.assertRaises(FileExistsError):
                li._wav16k(PCM, Path(directory))

    def test_constructor_no_io(self):
        with patch.object(li.tempfile, 'TemporaryDirectory') as create, patch.object(li.subprocess, 'Popen') as launch:
            worker = li.WhistlePrivateWorker()
            self.assertIsNone(worker.temp)
        create.assert_not_called()
        launch.assert_not_called()

    def test_silence_never_starts_worker(self):
        worker = li.WhistlePrivateWorker()
        with patch.object(worker, 'start') as start:
            self.assertEqual(worker.transcribe(b'\0' * 9600), '')
        start.assert_not_called()
        self.assertIsNone(worker.temp)

    def test_timeout_bounds(self):
        for key, value in (('startup_timeout', 31), ('response_timeout', 9),
                           ('response_timeout', True), ('response_timeout', float('nan')),
                           ('response_timeout', 0)):
            with self.assertRaises(ValueError):
                li.WhistlePrivateWorker(**{key: value})


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.workers = []
        self.children = []
        self.real_popen = subprocess.Popen

    def tearDown(self):
        for worker in self.workers:
            worker.close()
        self.directory.cleanup()

    def make(self, body, *, startup="print(json.dumps({'ready':True}),flush=True)\n"):
        path = Path(self.directory.name) / ('fake%d.py' % len(self.workers))
        path.write_text('import json,sys,time\n' + startup +
                        'for line in sys.stdin:\n r=json.loads(line)\n ' + body.replace('\n', '\n ') + '\n')
        worker = li.WhistlePrivateWorker(python=sys.executable, worker=str(path),
                                         startup_timeout=.15, response_timeout=.15)
        self.workers.append(worker)
        return worker

    def track(self, *args, **kwargs):
        proc = self.real_popen(*args, **kwargs)
        self.children.append(proc)
        return proc

    def fail_case(self, body, startup=None):
        worker = self.make(body, **({} if startup is None else {'startup': startup}))
        started = time.monotonic()
        with patch.object(li.subprocess, 'Popen', side_effect=self.track):
            with self.assertRaises((li.InputError, OSError, ValueError)):
                worker.transcribe(PCM)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIsNone(worker.temp)
        self.assertIsNone(worker.proc)
        self.assertTrue(self.children)
        self.assertIsNotNone(self.children[-1].poll())
        self.assertTrue(self.children[-1].stdin.closed)
        self.assertTrue(self.children[-1].stdout.closed)

    def test_success_per_turn_cleanup_and_reuse(self):
        worker = self.make("print(json.dumps({'id':r['id'],'text':'ok'}),flush=True)")
        self.assertEqual(worker.transcribe(PCM), 'ok')
        proc = worker.proc
        root = worker.temp
        self.assertEqual(root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(root.iterdir()), [])
        self.assertEqual(worker.transcribe(PCM), 'ok')
        self.assertIs(worker.proc, proc)
        worker.close()
        self.assertIsNotNone(proc.returncode)
        self.assertFalse(root.exists())

    def test_partial_startup_line_timeout(self):
        self.fail_case('pass', startup="sys.stdout.write('{\"ready\"');sys.stdout.flush();time.sleep(5)\n")

    def test_startup_and_reply_share_one_turn_deadline(self):
        worker = self.make("time.sleep(.16);print(json.dumps({'id':r['id'],'text':'late'}),flush=True)",
                           startup="time.sleep(.15);print(json.dumps({'ready':True}),flush=True)\n")
        worker.startup_timeout = .5
        worker.response_timeout = .25
        with patch.object(li.subprocess, 'Popen', side_effect=self.track):
            with self.assertRaises(li.InputError):
                worker.transcribe(PCM)
        self.assertIsNone(worker.temp)
        self.assertIsNone(worker.proc)
        self.assertIsNotNone(self.children[-1].poll())

    def test_partial_reply_line_timeout(self):
        self.fail_case("sys.stdout.write('{\"id\"');sys.stdout.flush();time.sleep(5)")

    def test_malformed_response(self):
        self.fail_case("print('not json',flush=True)")

    def test_wrong_integer_id(self):
        self.fail_case("print(json.dumps({'id':999,'text':'ok'}),flush=True)")

    def test_boolean_id_not_integer(self):
        self.fail_case("print(json.dumps({'id':True,'text':'ok'}),flush=True)")

    def test_oversize_response(self):
        self.fail_case("print('x'*20000,flush=True)")

    def test_eof_response(self):
        self.fail_case('sys.exit(0)')

    def test_control_char_response(self):
        self.fail_case("print(json.dumps({'id':r['id'],'text':'x\\x7f'}),flush=True)")

    def test_oversize_transcript(self):
        self.fail_case("print(json.dumps({'id':r['id'],'text':'x'*1501}),flush=True)")

    def test_nonready_child(self):
        self.fail_case('pass', startup="print(json.dumps({'ready':False}),flush=True)\n")

    def test_unsolicited_extra_output(self):
        self.fail_case("sys.stdout.write('{}\\n{}\\n');sys.stdout.flush()")


class PrivateChildTests(unittest.TestCase):
    def test_valid_private_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = li._wav16k(PCM, root)
            self.assertEqual(child.validate_request({'id': 1, 'wav': str(path)}, root), path)

    def test_symlink_and_external_rejected(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as other:
            root = Path(directory).resolve()
            path = li._wav16k(PCM, root)
            link = root / 'link.wav'
            link.symlink_to(path)
            for candidate in (link, Path(other).resolve() / 'input.wav'):
                with self.assertRaises((ValueError, OSError)):
                    child.validate_request({'id': 1, 'wav': str(candidate)}, root)

    def test_request_schema_and_id(self):
        for request in (None, {}, {'id': True, 'wav': 'x'}, {'id': 0, 'wav': 'x'},
                        {'id': 1, 'wav': None}, {'id': 1, 'wav': 'x', 'extra': 1}):
            with self.assertRaises(ValueError):
                child.validate_request(request, Path('/tmp'))

    def test_reply_bounded_not_truncated_or_coerced(self):
        for reply in (None, {'text': 1}, {'text': 'x'*1501}, {'text': '\x00'}):
            with self.assertRaises(ValueError):
                child.clean_reply(reply)


if __name__ == '__main__':
    unittest.main()
