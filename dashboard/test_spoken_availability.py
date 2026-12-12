"""Actual loopback TLS diagnostic path, synthetic backend only: no Ollama/audio."""
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import spoken_backend as backend
import spoken_client as client


class AvailabilityWireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('openssl'):
            raise unittest.SkipTest('openssl unavailable')
        cls.directory = tempfile.TemporaryDirectory()
        cls.root = Path(cls.directory.name)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', str(cls.root / 'key.pem'), '-out', str(cls.root / 'cert.pem'),
            '-days', '1', '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1'],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        self.models, self.calls, self.outcome = [], [], 'success'
        self.api = backend.SpokenBackend(self.synthetic_request)
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(str(self.root / 'cert.pem'), str(self.root / 'key.pem'))
        self.server = backend.Server(('127.0.0.1', 0), self.api, 'A'*32, server_context)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        context = ssl.create_default_context(cafile=str(self.root / 'cert.pem'))
        self.config = patch.object(client, 'configuration', return_value=(
            'https://127.0.0.1:' + str(self.server.server_address[1]), 'A'*32, context))
        self.config.start()
        self.addCleanup(self.config.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def synthetic_request(self, path, payload, deadline):
        self.calls.append(path)
        if path == '/api/ps':
            return {'models': self.models}
        if path == '/api/tags':
            return {'models': [{'name': backend.MODEL}]}
        self.assertEqual(path, '/api/chat')
        if payload['messages'] == []:
            self.models = [{'name': backend.MODEL, 'context_length': 8192}]
            return {'done': True}
        if self.outcome == 'timeout':
            raise TimeoutError('SECRET credential/transcript/path')
        if self.outcome == 'bad_json':
            raise ValueError('SECRET backend parse body')
        if self.outcome == 'truncated':
            return {'done': True, 'done_reason': 'length', 'message': {'content': 'SECRET partial response'}}
        return {'done': True, 'done_reason': 'stop', 'message': {'content': 'A little company.'}}

    def chat(self):
        return client.ask_model({'messages': [{'role': 'system', 'content': 'synthetic'},
                                             {'role': 'user', 'content': 'Hello'}]})

    def test_ready_prepare_chat_real_pinned_tls_no_implicit_model_load(self):
        state = client.availability()
        self.assertEqual(state['state'], 'prepare_required')
        self.assertEqual(self.calls, [])
        self.assertTrue(client.prepare()['ready'])
        self.assertTrue(client.availability()['ready'])
        self.assertEqual(self.chat()['reply'], 'A little company.')

    def test_timeout_unknown_quarantine_survives_wire_without_retry(self):
        client.prepare(); self.outcome = 'timeout'
        with self.assertRaises(client.SpokenUnavailable) as caught:
            self.chat()
        value = client.failure_diagnostics(caught.exception)
        self.assertEqual(value['reason'], 'backend_timeout_uncertain')
        self.assertEqual(value['inference_state'], 'unknown')
        self.assertTrue(value['quarantined'])
        self.assertNotIn('SECRET', json.dumps(value))
        calls = len(self.calls)
        self.assertEqual(client.availability()['state'], 'unavailable')
        with self.assertRaises(client.SpokenUnavailable) as rejected:
            client.prepare()
        self.assertEqual(client.failure_diagnostics(rejected.exception)['reason'], 'quarantine_active')
        self.assertEqual(client.failure_diagnostics(rejected.exception)['inference_state'], 'not_started')
        self.assertEqual(len(self.calls), calls)

    def test_dispatch_schema_error_is_503_uncertain_not_client_400(self):
        client.prepare(); self.outcome = 'bad_json'
        with self.assertRaises(client.SpokenUnavailable) as caught:
            self.chat()
        value = client.failure_diagnostics(caught.exception)
        self.assertEqual(value['reason'], 'backend_schema_invalid')
        self.assertEqual(value['http_status'], 503)
        self.assertEqual(value['inference_state'], 'unknown')
        self.assertTrue(value['quarantined'])

    def test_completed_invalid_reply_not_uncertain_or_exposed(self):
        client.prepare(); self.outcome = 'truncated'
        with self.assertRaises(client.SpokenUnavailable) as caught:
            self.chat()
        value = client.failure_diagnostics(caught.exception)
        self.assertEqual(value['reason'], 'invalid_reply')
        self.assertEqual(value['inference_state'], 'completed')
        self.assertFalse(value['quarantined'])
        self.assertNotIn('SECRET', json.dumps(value))

    def test_busy_does_not_read_or_prepare_models(self):
        self.api.gate.acquire()
        try:
            state = client.availability()
            self.assertEqual(state['state'], 'unavailable')
            self.assertEqual(state['diagnostics']['reason'], 'busy')
            with self.assertRaises(client.SpokenUnavailable) as caught:
                client.prepare()
            self.assertEqual(client.failure_diagnostics(caught.exception)['reason'], 'busy')
            self.assertEqual(self.calls, [])
        finally:
            self.api.gate.release()


if __name__ == '__main__':
    unittest.main()
