"""Real local child lifecycle tests, without Piper, sound or hardware."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import voice_render_client as client


STUB = '''import argparse, sys, time, wave
p = argparse.ArgumentParser()
p.add_argument('--model'); p.add_argument('--out'); p.add_argument('--text-stdin', action='store_true')
a = p.parse_args()
text = sys.stdin.read()
if text == 'wait':
    time.sleep(10)
else:
    if text != 'private words': sys.exit(7)
    with wave.open(a.out, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(bytes(200))
'''


class VoiceSubprocessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        script = Path(self.temp.name) / 'stub.py'
        script.write_text(STUB)
        self.args = dict(python_path=sys.executable, renderer_path=str(script),
                         model_path=str(Path(self.temp.name) / 'not-a-real-model'))
        self.children = []
        real_launch = subprocess.Popen

        def launch(*args, **kwargs):
            proc = real_launch(*args, **kwargs)
            self.children.append(proc)
            return proc

        self.launch_patch = patch.object(client.subprocess, 'Popen', side_effect=launch)
        self.launch_patch.start()
        self.addCleanup(self.launch_patch.stop)

    def assert_reaped_and_private_output_removed(self):
        self.assertEqual(len(self.children), 1)
        proc = self.children[0]
        self.assertIsNotNone(proc.returncode)
        self.assertNotIn('private words', proc.args)
        output = Path(proc.args[proc.args.index('--out') + 1])
        self.assertFalse(output.exists())
        if os.name == 'posix':
            with self.assertRaises(ChildProcessError):
                os.waitpid(proc.pid, os.WNOHANG)

    def test_real_stdin_render_and_cleanup(self):
        data = client.render_wav('private words', **self.args, timeout_s=3)
        self.assertTrue(data.startswith(b'RIFF'))
        self.assert_reaped_and_private_output_removed()

    def test_real_timeout_reaps_child(self):
        with self.assertRaises(client.RenderUnavailable):
            client.render_wav('wait', **self.args, timeout_s=.2)
        self.assert_reaped_and_private_output_removed()

    def test_real_cancel_reaps_child_and_releases_single_flight(self):
        cancelled = threading.Event()
        timer = threading.Timer(.2, cancelled.set)
        timer.start()
        try:
            with self.assertRaises(client.RenderUnavailable):
                client.render_wav('wait', **self.args, timeout_s=3, cancel_event=cancelled)
        finally:
            timer.cancel(); timer.join()
        self.assert_reaped_and_private_output_removed()
        self.assertTrue(client._BUSY.acquire(False)); client._BUSY.release()


if __name__ == '__main__': unittest.main()
