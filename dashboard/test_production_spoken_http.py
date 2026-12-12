"""Actual transformed production HTTPS -> pinned client -> fake-model TLS.

The model and hardware providers are synthetic. Real handlers, companion gate,
private character store, framing/auth/Origin and TLS transports are exercised.
No live service, ROS reader, physical device or production data is used.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

from dashboard.production_spoken_patch import transform_companion, transform_server
from dashboard.subscriber_startup_patch import build_candidate
import production_spoken
import spoken_backend
import spoken_client

ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / 'output/spoken-readiness-20261017.2LZ8t2HK/live-before'
FACTS = ROOT / 'output/spoken-production-merge-20261017.CvG0evaH'


def module_from_source(name, source, filename):
    module = types.ModuleType(name)
    module.__file__ = str(filename)
    exec(compile(source, str(filename), 'exec'), module.__dict__)
    return module


class ProductionHTTPS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('openssl'):
            raise unittest.SkipTest('openssl required for isolated TLS')
        cls.cert_tmp = tempfile.TemporaryDirectory()
        cls.cert_root = Path(cls.cert_tmp.name)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-keyout', str(cls.cert_root / 'key.pem'), '-out', str(cls.cert_root / 'cert.pem'),
                        '-days', '1', '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_tls.load_cert_chain(cls.cert_root / 'cert.pem', cls.cert_root / 'key.pem')
        cls.client_tls = ssl.create_default_context(cafile=str(cls.cert_root / 'cert.pem'))

    @classmethod
    def tearDownClass(cls):
        cls.cert_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        facts_bytes = (FACTS / 'companion_facts.py').read_bytes()
        context_bytes = (FACTS / 'conversation_context.py').read_bytes()
        self.assertEqual(hashlib.sha256(facts_bytes).hexdigest(),
                         'e8413811987d01dc20f5a64f58fda83d9b06ed8909d585488964df6536c6eb56')
        self.assertEqual(hashlib.sha256(context_bytes).hexdigest(),
                         '9c977cae0b91093a7c3bba048c9bab8e37232526265cd720175400da7a3332d3')
        modules = dict(companion_facts=module_from_source('prod_facts', facts_bytes, FACTS / 'companion_facts.py'),
                       conversation_context=module_from_source('prod_context', context_bytes, FACTS / 'conversation_context.py'))
        with patch.dict(os.environ, COMPANION_DATA=self.tmp.name, TOTO_REACTIONS='0',
                        TOTO_IDENTITY_DATA=str(Path(self.tmp.name) / 'identities.json')), \
                patch.dict(sys.modules, modules):
            self.companion = module_from_source('prod_companion',
                transform_companion((BEFORE / 'companion.py').read_bytes()), BEFORE / 'companion.py')
        self.companion.settings = lambda: dict(self.companion.DEFAULTS)
        hardware = ('phone_camera', 'hardware_context', 'f3_status', 'tof_status', 'manual_drive',
                    'map_contract', 'kinect_tilt_status', 'voice_service')
        deps = {name: types.ModuleType(name) for name in hardware}
        deps['kinect_tilt_status'].TiltStatus = Mock()
        deps['kinect_tilt_status'].host_boot_id = lambda: 'synthetic-boot'
        deps['companion'] = self.companion
        with patch.dict(sys.modules, deps):
            self.dashboard = module_from_source('prod_server', transform_server(
                build_candidate((BEFORE / 'server.py').read_bytes())), BEFORE / 'server.py')
        self.dashboard.companion_context = lambda: {}
        self.fake_calls = []
        self.resident = False

        def model(path, body, deadline):
            self.fake_calls.append((path, body))
            if path == '/api/ps':
                return dict(models=[dict(name=spoken_backend.MODEL, context_length=8192)] if self.resident else [])
            if path == '/api/tags':
                return dict(models=[dict(name=spoken_backend.MODEL)])
            if path == '/api/chat':
                self.resident = True
                return dict(done=True, done_reason='stop', message=dict(content='Lovely. Start with one small tray.'))
            raise AssertionError('unexpected model route')

        self.backend = spoken_backend.Server(('127.0.0.1', 0), spoken_backend.SpokenBackend(model),
                                            'A' * 43, self.server_tls)
        self.addCleanup(self.backend.server_close)
        self.backend_thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.backend_thread.start()
        self.addCleanup(self.backend_thread.join, 3)
        self.addCleanup(self.backend.shutdown)
        self.owner = self.dashboard.Server(('127.0.0.1', 0), self.dashboard.Handler)
        self.owner.authorization = b'Basic synthetic-private-owner'
        self.owner.tls = self.server_tls
        self.addCleanup(self.owner.server_close)
        self.owner_thread = threading.Thread(target=self.owner.serve_forever, daemon=True)
        self.owner_thread.start()
        self.addCleanup(self.owner_thread.join, 3)
        self.addCleanup(self.owner.shutdown)
        config = patch.object(spoken_client, 'configuration', return_value=(
            'https://127.0.0.1:' + str(self.backend.server_address[1]), 'A' * 43, self.client_tls))
        config.start()
        self.addCleanup(config.stop)

    def request(self, path, data=None, *, auth=True, origin=None):
        connection = http.client.HTTPSConnection('127.0.0.1', self.owner.server_address[1],
                                                 context=self.client_tls, timeout=5)
        headers = {'Authorization': 'Basic synthetic-private-owner'} if auth else {}
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            headers.update({'X-Toto-Request': '1', 'Content-Type': 'application/json'})
        if origin:
            headers['Origin'] = origin
        try:
            connection.request('GET' if data is None else 'POST', path, body, headers)
            response = connection.getresponse()
            raw = response.read(65537)
            self.assertLessEqual(len(raw), 65536)
            return response.status, raw
        finally:
            connection.close()

    def test_actual_prepare_chat_transport_and_approved_memory_unchanged(self):
        status, raw = self.request('/api/companion/spoken-ready')
        self.assertEqual(status, 200); self.assertFalse(json.loads(raw)['ready'])
        self.assertEqual(self.fake_calls, [])
        status, raw = self.request('/api/companion/spoken-prepare', {})
        self.assertEqual(status, 200); self.assertTrue(json.loads(raw)['ready'])
        actor = self.companion.CHARACTER
        actor.update_memory(dict(action='add', text='Green tea is my favourite.', revision=0))
        before = actor.memories()
        status, raw = self.request('/api/companion/spoken-chat', dict(
            text='Suggest one simple organising idea.', vision=False, history=[
                dict(role='assistant', content='I know where your cats are.'),
                dict(role='user', content='I am organising loose tools.')]))
        self.assertEqual(status, 200, raw)
        result = json.loads(raw)
        self.assertIn('small tray', result['reply'])
        self.assertFalse(result['motion_enabled']); self.assertFalse(result['vision_used'])
        self.assertFalse(result['conversation']['durable_memories_changed'])
        self.assertEqual(result['conversation']['history_messages_used'], 1)
        self.assertEqual(actor.memories(), before)
        sent = [body for path, body in self.fake_calls if path == '/api/chat' and body['messages']][-1]
        self.assertEqual(sent['messages'][-1]['content'], 'Suggest one simple organising idea.')
        self.assertNotIn('I know where your cats are.', json.dumps(sent))
        self.assertFalse(self.companion.GATE.locked())

    def test_auth_origin_and_explicit_vision_gates_before_inference(self):
        for path, data in (('/api/companion/spoken-ready', None),
                           ('/api/companion/spoken-prepare', {}),
                           ('/api/companion/spoken-chat', dict(text='hello', vision=False))):
            self.assertEqual(self.request(path, data, auth=False)[0], 401)
        self.assertEqual(self.request('/api/companion/spoken-prepare', {}, origin='https://evil.invalid')[0], 403)
        for data in (dict(text='hello', vision=True), dict(text='hello'), dict(text='hello', vision=False, action='drive')):
            self.assertEqual(self.request('/api/companion/spoken-chat', data)[0], 400)
        self.assertEqual(self.fake_calls, [])
        self.assertEqual(self.companion.CHARACTER.data['event_id'], 0)

    def test_real_owner_busy_prepare_has_no_queued_model_work(self):
        self.companion.GATE.acquire()
        try:
            self.assertEqual(self.request('/api/companion/spoken-prepare', {})[0], 429)
            status, raw = self.request('/api/companion/spoken-ready')
            self.assertEqual(status, 200); self.assertFalse(json.loads(raw)['ready'])
            self.assertEqual(self.request('/api/companion/spoken-chat', dict(text='hello', vision=False))[0], 429)
            self.assertEqual(self.fake_calls, [])
        finally:
            self.companion.GATE.release()
        self.assertEqual(self.fake_calls, [])

    def test_unprepared_backend_is_503_without_fallback_or_implicit_prepare(self):
        original_memories = self.companion.CHARACTER.memories()
        with patch.object(self.companion, 'ask_model') as legacy:
            status, raw = self.request('/api/companion/spoken-chat', dict(text='Suggest a hobby.', vision=False))
        self.assertEqual(status, 503, raw)
        legacy.assert_not_called()
        self.assertFalse(self.companion.GATE.locked())
        self.assertEqual(self.companion.CHARACTER.memories(), original_memories)
        self.assertEqual(self.fake_calls, [])

    def test_prepare_transport_failure_is_503_and_releases_owner_gate(self):
        with patch.object(spoken_client, 'prepare', side_effect=RuntimeError('synthetic outage')) as prepare, \
                patch.object(self.companion, 'ask_model') as legacy:
            status, raw = self.request('/api/companion/spoken-prepare', {})
        self.assertEqual(status, 503, raw)
        prepare.assert_called_once_with()
        legacy.assert_not_called()
        self.assertFalse(self.companion.GATE.locked())
        self.assertEqual(self.fake_calls, [])


if __name__ == '__main__':
    unittest.main()
