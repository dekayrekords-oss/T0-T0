import io
import subprocess
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import voice_render_client as client


def wav_bytes(rate=22050, channels=1, width=2, frames=10):
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setnchannels(channels); wav.setsampwidth(width); wav.setframerate(rate)
        wav.writeframes(b'\0' * frames * channels * width)
    return out.getvalue()


class FakeProc:
    def __init__(self, output, code=0):
        self.output, self.returncode, self.pid = output, code, 1234
        self.stdin = self
    def write(self, data): self.data = data
    def close(self): pass
    def poll(self): return self.returncode
    def wait(self, timeout=None): return self.returncode
    def communicate(self):
        return b'secret stdout', b'secret stderr'


class VoiceRenderClientTests(unittest.TestCase):
    args = dict(python_path='/usr/bin/python3', renderer_path='/tmp/r', model_path='/tmp/m')
    def test_validates_text_and_timeout(self):
        for text in ('', 'x' * 601, 'bad\x00text'):
            with self.assertRaises(ValueError):
                client.render_wav(text, **self.args)
        with self.assertRaises(ValueError):
            client.render_wav('ok', **self.args, timeout_s=46)

    def test_valid_wav_and_invalid_shape(self):
        def launch(*args, **kwargs):
            p = FakeProc(wav_bytes()); p.path = args[0][args[0].index('--out') + 1]; Path(p.path).write_bytes(p.output); return p
        with patch.object(client.subprocess, 'Popen', side_effect=launch):
            self.assertEqual(client.render_wav('ok', **self.args), wav_bytes())
        def bad(*args, **kwargs):
            p = FakeProc(wav_bytes(rate=16000)); p.path = args[0][args[0].index('--out') + 1]; Path(p.path).write_bytes(p.output); return p
        with patch.object(client.subprocess, 'Popen', side_effect=bad), self.assertRaises(client.RenderUnavailable):
            client.render_wav('ok', **self.args)

    def test_single_flight(self):
        self.assertTrue(client._BUSY.acquire(False))
        try:
            with self.assertRaises(client.RenderBusy):
                client.render_wav('ok', **self.args)
        finally:
            client._BUSY.release()

    def assert_unlocked(self):
        self.assertTrue(client._BUSY.acquire(False)); client._BUSY.release()

    def test_all_timeout_bounds_before_spawning(self):
        with patch.object(client.subprocess, 'Popen') as child:
            for timeout in (True, float('nan'), float('inf'), 0, -1, 46, '30'):
                with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                    client.render_wav('ok', **self.args, timeout_s=timeout)
            child.assert_not_called()
        self.assert_unlocked()

    def test_path_validation(self):
        with patch.object(client.subprocess, 'Popen') as child:
            for key in self.args:
                for path in ('relative', '/bad\0path', '/bad\npath', '/' + 'x'*4097, None):
                    with self.subTest(key=key, path=str(path)[:20]), self.assertRaises(ValueError):
                        client.render_wav('ok', **dict(self.args, **{key: path}))
            child.assert_not_called()

    def test_precancelled_does_not_spawn_and_releases_lock(self):
        event = threading.Event(); event.set()
        with patch.object(client.subprocess, 'Popen') as child, self.assertRaises(client.RenderUnavailable):
            client.render_wav('ok', **self.args, cancel_event=event)
        child.assert_not_called(); self.assert_unlocked()

    def test_postexit_cancellation_rejects_valid_output(self):
        event = threading.Event()
        def launch(argv, **kwargs):
            proc = FakeProc(wav_bytes()); Path(argv[argv.index('--out')+1]).write_bytes(proc.output)
            event.set(); return proc
        with patch.object(client.subprocess, 'Popen', side_effect=launch), self.assertRaises(client.RenderUnavailable):
            client.render_wav('ok', **self.args, cancel_event=event)
        self.assert_unlocked()

    def test_stdin_only_private_args_and_no_pipe_deadlock(self):
        launched = []
        def launch(argv, **kwargs):
            proc = FakeProc(wav_bytes()); Path(argv[argv.index('--out')+1]).write_bytes(proc.output)
            launched.append((argv, kwargs, proc)); return proc
        with patch.object(client.subprocess, 'Popen', side_effect=launch):
            client.render_wav('private spoken words', **self.args)
        argv, kwargs, proc = launched[0]
        self.assertNotIn('private spoken words', argv); self.assertIn('--text-stdin', argv)
        self.assertEqual(proc.data, b'private spoken words')
        self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        self.assertTrue(kwargs['start_new_session'])
        self.assertFalse(Path(argv[argv.index('--out')+1]).exists())

    def test_spawn_failure_is_sanitized_and_releases_lock(self):
        with patch.object(client.subprocess, 'Popen', side_effect=OSError('private path')):
            with self.assertRaises(client.RenderUnavailable) as error:
                client.render_wav('ok', **self.args)
        self.assertNotIn('private path', str(error.exception)); self.assert_unlocked()

    def test_failed_missing_and_oversized_outputs(self):
        for output, code in ((None, 0), (wav_bytes(), 1), (b'x'*(client.MAX_WAV_BYTES+1), 0)):
            def launch(argv, **kwargs):
                proc = FakeProc(output, code)
                if output is not None: Path(argv[argv.index('--out')+1]).write_bytes(output)
                return proc
            with self.subTest(size=None if output is None else len(output)), \
                    patch.object(client.subprocess, 'Popen', side_effect=launch), self.assertRaises(client.RenderUnavailable):
                client.render_wav('ok', **self.args)
            self.assert_unlocked()

    def test_reject_empty_truncated_bad_format_and_long_wavs(self):
        for data in (b'', b'not wav', wav_bytes(frames=0), wav_bytes()[:-1],
                     wav_bytes(channels=2), wav_bytes(width=1), wav_bytes(rate=48000),
                     wav_bytes(frames=30*22050+1)):
            with self.subTest(size=len(data)), self.assertRaises(client.RenderUnavailable):
                client._validate_wav(data)

    def running(self):
        proc = FakeProc(None, code=None)
        def wait(timeout=None):
            if proc.returncode is None: raise subprocess.TimeoutExpired('private', timeout)
            return proc.returncode
        proc.wait = wait
        return proc

    def test_cancel_and_timeout_terminate_only_own_group_and_reap(self):
        for cancel in (True, False):
            proc = self.running()
            event = type('Event', (), {'is_set': lambda self: next(self.states)})()
            event.states = iter([False, True])
            kills = []
            def kill(pid, sig):
                kills.append((pid, sig)); proc.returncode = -sig
            with patch.object(client.subprocess, 'Popen', return_value=proc), \
                    patch.object(client.os, 'killpg', side_effect=kill), \
                    patch.object(client.time, 'monotonic', side_effect=[0, 2]), self.assertRaises(client.RenderUnavailable):
                client.render_wav('ok', **self.args, timeout_s=1, cancel_event=event if cancel else None)
            self.assertEqual(kills, [(1234, client.signal.SIGTERM)])
            self.assertIsNotNone(proc.returncode); self.assert_unlocked()

    def test_unresponsive_child_escalates_and_reaps_own_group(self):
        proc = self.running(); kills = []
        def kill(pid, sig):
            kills.append((pid, sig))
            if sig == client.signal.SIGKILL: proc.returncode = -sig
        with patch.object(client.os, 'killpg', side_effect=kill): client._stop(proc)
        self.assertEqual(kills, [(1234, client.signal.SIGTERM), (1234, client.signal.SIGKILL)])
        self.assertEqual(proc.returncode, -client.signal.SIGKILL)


if __name__ == '__main__':
    unittest.main()
