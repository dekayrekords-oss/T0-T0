"""Actual owning-child IPC + synthetic pinned TLS dashboard; no model or devices."""
import base64
import http.client
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import listener_chat as lc
import server
import spoken_client


class TLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cert, key, password = (root / name for name in ('cert.pem', 'key.pem', 'password'))
        password.write_text('synthetic-password\n'); password.chmod(0o600)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-subj', '/CN=127.0.0.1', '-keyout', str(key), '-out', str(cert)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.http.authorization = ('Basic ' + base64.b64encode(b'robot:synthetic-password').decode()).encode()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
        cls.http.socket = context.wrap_socket(cls.http.socket, server_side=True)
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()
        base = 'https://127.0.0.1:%d/api/companion/' % cls.http.server_address[1]
        cls.launcher = root / 'listener_launcher.py'
        cls.launcher.write_text(
            'import sys, listener_chat as c\n'
            + f'c.CERT={str(cert)!r}\nc.PASSWORD={str(password)!r}\n'
            + f'c.SPOKEN_AVAILABILITY_URL={base + "spoken-availability"!r}\n'
            + f'c.SPOKEN_PREPARE_URL={base + "spoken-prepare"!r}\n'
            + 'raise SystemExit(c._child(spoken=True, '
              'availability=sys.argv[1]=="--spoken-availability-child", '
              'prepare=sys.argv[1]=="--spoken-prepare-child"))\n')

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close(); cls.thread.join(2); cls.tmp.cleanup()

    @staticmethod
    def evidence(reason='preparation_required', **changes):
        diagnostic = dict(schema='spoken-availability-v1', reason=reason, phase='status',
                          inference_state='not_started', http_status=503, quarantined=False)
        diagnostic.update(changes)
        return dict(ready=False, state='prepare_required' if reason == 'preparation_required' and
                    not changes else 'unavailable', diagnostics=diagnostic, motion_enabled=False)

    def api(self):
        return lc.DashboardChat(python=sys.executable, worker=str(self.launcher), spoken=True, timeout=4)

    def test_prepared_does_not_prepare_or_chat(self):
        ready = dict(ready=True, state='prepared', diagnostics=None, motion_enabled=False)
        made, original = [], lc.subprocess.Popen
        def spawn(*args, **kwargs):
            process = original(*args, **kwargs)
            made.append(process)
            return process
        with patch.object(spoken_client, 'availability', return_value=ready) as status, \
             patch.object(spoken_client, 'prepare') as prepare, \
             patch.object(spoken_client, 'ask_model') as infer, \
             patch.object(lc.subprocess, 'Popen', side_effect=spawn):
            self.assertTrue(self.api().ensure_ready())
        status.assert_called_once_with(); prepare.assert_not_called(); infer.assert_not_called()
        self.assertEqual(len(made), 1)
        self.assertIsNotNone(made[0].poll())
        self.assertTrue(made[0].stdin.closed); self.assertTrue(made[0].stdout.closed)

    def test_explicit_preparation_only_once(self):
        with patch.object(spoken_client, 'availability', return_value=self.evidence()) as status, \
             patch.object(spoken_client, 'prepare', return_value={'ready':True,'motion_enabled':False}) as prepare, \
             patch.object(spoken_client, 'ask_model') as infer:
            self.assertTrue(self.api().ensure_ready())
        status.assert_called_once_with(); prepare.assert_called_once_with(); infer.assert_not_called()

    def test_ambiguous_busy_quarantine_transport_never_prepare(self):
        cases = [dict(ready=False, state='unavailable', diagnostics=None, motion_enabled=False),
                 self.evidence('busy'), self.evidence('quarantine_active', quarantined=True),
                 self.evidence(inference_state='unknown'),
                 self.evidence('transport_unavailable', phase='transport', http_status=None, quarantined=None)]
        for evidence in cases:
            with self.subTest(evidence=evidence), \
                 patch.object(spoken_client, 'availability', return_value=evidence), \
                 patch.object(spoken_client, 'prepare') as prepare:
                self.assertFalse(self.api().ensure_ready()); prepare.assert_not_called()

    def test_status_body_mismatch_and_duplicate_json_fail_closed(self):
        prepared = dict(ready=True, state='prepared', diagnostics=None, motion_enabled=False)
        cases = [(503, json.dumps(prepared).encode()), (200, json.dumps(self.evidence()).encode()),
                 (200, b'{"ready":false,"ready":true,"state":"prepared","diagnostics":null,"motion_enabled":false}'),
                 (503, b'{"ready":false,"state":"unavailable","diagnostics":NaN,"motion_enabled":false}')]
        original = server.Handler.reply
        for status, raw in cases:
            def reply(handler, code, data, content_type):
                return original(handler, status, raw, content_type)
            with self.subTest(status=status, raw=raw), \
                 patch.object(spoken_client, 'availability', return_value=prepared), \
                 patch.object(server.Handler, 'reply', reply), \
                 patch.object(spoken_client, 'prepare') as prepare:
                self.assertFalse(self.api().ensure_ready()); prepare.assert_not_called()

    def test_authentication_is_required(self):
        context = ssl.create_default_context(cafile=str(Path(self.tmp.name) / 'cert.pem'))
        context.check_hostname = False
        connection = http.client.HTTPSConnection('127.0.0.1', self.http.server_address[1], context=context, timeout=2)
        try:
            connection.request('GET', '/api/companion/spoken-availability')
            response = connection.getresponse()
            self.assertEqual(response.status, 401); response.read()
        finally:
            connection.close()


if __name__ == '__main__':
    unittest.main()
