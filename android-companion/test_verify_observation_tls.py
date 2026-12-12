"""Host-only harness guards and setup-failure cleanup; no adb/emulator use."""
import subprocess
import threading
import unittest
from unittest.mock import patch

import verify_observation_tls as harness


class HarnessTests(unittest.TestCase):
    def invoke(self, failure, permissions='android.permission.CAMERA: granted=false'):
        original_run, original_server = subprocess.run, harness.server.Server
        servers, threads = [], []

        def command(args, **kwargs):
            if args[0] != 'synthetic-adb':
                return original_run(args, **kwargs)  # ephemeral OpenSSL fixture only
            tail = args[3:]
            if tail == ['shell', 'getprop', 'ro.kernel.qemu']:
                return subprocess.CompletedProcess(args, 0, '1\n')
            if tail == ['shell', 'dumpsys', 'package', 'com.toto.companion']:
                return subprocess.CompletedProcess(args, 0, permissions)
            if tail == ['reverse', '--list']:
                raise RuntimeError('synthetic reverse failure')
            raise AssertionError('unexpected adb invocation')

        def server(*args, **kwargs):
            instance = original_server(*args, **kwargs)
            servers.append(instance)
            return instance

        original_start = threading.Thread.start

        def start(thread):
            threads.append(thread)
            if failure == 'thread':
                raise RuntimeError('synthetic thread failure')
            return original_start(thread)

        with patch.object(harness.subprocess, 'run', side_effect=command), \
             patch.object(harness.server, 'Server', side_effect=server), \
             patch.object(harness.threading.Thread, 'start', start):
            if failure == 'tls':
                with patch.object(harness.ssl.SSLContext, 'load_cert_chain',
                                  side_effect=RuntimeError('synthetic TLS failure')):
                    with self.assertRaisesRegex(RuntimeError, 'synthetic TLS failure'):
                        harness.run('synthetic-adb', 'emulator-5590')
            else:
                expected = {'thread': 'synthetic thread failure',
                            'reverse': 'synthetic reverse failure',
                            'camera': 'camera permission',
                            'microphone': 'microphone permission'}[failure]
                with self.assertRaisesRegex(RuntimeError, expected):
                    harness.run('synthetic-adb', 'emulator-5590')
        for instance in servers:
            self.assertEqual(-1, instance.socket.fileno(), 'loopback listener leaked')
        for thread in threads:
            self.assertFalse(thread.is_alive(), 'HTTP worker leaked')
        return servers

    def test_tls_setup_failure_closes_listener(self):
        self.assertEqual(1, len(self.invoke('tls')))

    def test_thread_start_failure_closes_listener(self):
        self.assertEqual(1, len(self.invoke('thread')))

    def test_reverse_setup_failure_stops_and_closes_listener(self):
        self.assertEqual(1, len(self.invoke('reverse')))

    def test_camera_must_be_explicitly_denied(self):
        self.assertEqual([], self.invoke('camera', 'android.permission.CAMERA: granted=true'))
        self.assertEqual([], self.invoke('camera', 'requested permissions: android.permission.CAMERA'))

    def test_microphone_must_be_absent_or_explicitly_denied(self):
        self.assertEqual([], self.invoke('microphone', 'android.permission.CAMERA: granted=false\n'
                                        'android.permission.RECORD_AUDIO: granted=true'))
        self.assertEqual([], self.invoke('microphone', 'android.permission.CAMERA: granted=false\n'
                                        'requested permissions: android.permission.RECORD_AUDIO'))
        self.assertEqual(1, len(self.invoke('reverse', 'android.permission.CAMERA: granted=false\n'
                                            'android.permission.RECORD_AUDIO: granted=false')))


if __name__ == '__main__':
    unittest.main()
