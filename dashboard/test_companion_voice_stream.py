"""Real authenticated dashboard transport with local, deterministic model events."""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import companion
import server
import spoken_client
import spoken_backend
from character import Character


class ConversationStream(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.http.authorization = b'Basic stream-test'
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.actor = Character(Path(tmp.name) / 'character.json')
        for mock in (patch.object(companion, 'CHARACTER', self.actor),
                     patch.object(companion, 'settings', return_value=dict(companion.DEFAULTS)),
                     patch.object(server, 'companion_context', return_value={}),
                     patch.dict(os.environ, {'TOTO_SPOKEN_CONFIG': 'test-only'})):
            mock.start()
            self.addCleanup(mock.stop)

    def request(self, authorized=True):
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=6)
        self.addCleanup(conn.close)
        headers = {'Content-Type':'application/json','X-Toto-Request':'1'}
        if authorized:
            headers['Authorization'] = 'Basic stream-test'
        conn.request('POST', '/api/companion/chat-stream',
                     json.dumps({'text':'Why does it rain?', 'vision':False}), headers)
        return conn.getresponse()

    def test_stream_starts_before_model_can_complete(self):
        release = threading.Event()
        def model(payload, on_delta):
            self.assertEqual(payload['messages'][-1]['content'], 'Why does it rain?')
            on_delta('Droplets get heavy.')
            on_delta(' They fall.')
            if not release.wait(4):
                raise AssertionError('first sentence blocked by final')
            return dict(reply='Droplets get heavy. They fall.', model_seconds=.3)
        with patch.object(spoken_client, 'ask_model', side_effect=model) as call:
            try:
                response = self.request()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.readline()), {'delta':'Droplets get heavy.'})
            finally:
                release.set()
            final = json.loads(response.readline())
            self.assertTrue(final['done'])
            self.assertEqual(final['result']['reply'], 'Droplets get heavy. They fall.')
            self.assertEqual(response.read(), b'')
            call.assert_called_once()

    def test_guard_before_any_early_speech(self):
        def model(payload, on_delta):
            bad = "I've saved that to memory. You can ask again."
            on_delta(bad)
            return dict(reply=bad)
        with patch.object(spoken_client, 'ask_model', side_effect=model):
            lines = self.request().read().splitlines()
            self.assertEqual(len(lines), 1)
            final = json.loads(lines[0])
            self.assertTrue(final['done'])
            self.assertNotIn("I've saved", final['result']['reply'])

    def test_failure_after_headers_is_only_an_error_event(self):
        with patch.object(spoken_client, 'ask_model', side_effect=RuntimeError('secret text')):
            response = self.request()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {'error':'stream failed'})

    def test_authorization_and_no_model_replay(self):
        with patch.object(spoken_client, 'ask_model') as model:
            self.assertEqual(self.request(authorized=False).status, 401)
            model.assert_not_called()

    def test_qwen4_selected_model_stream_has_room_for_first_token(self):
        class Model:
            def __call__(self, path, payload, deadline):
                assert path == '/api/ps'
                return {'models':[{'name':spoken_backend.MODEL, 'context_length':8192}]}
            def stream_chat(self, payload, deadline):
                assert payload['model'] == 'qwen4:35b-a3b-q4_k_m'
                assert payload['stream'] is True
                assert 40 < deadline - time.monotonic() < 90
                yield {'message':{'content':'Rain falls.'}, 'done':True, 'done_reason':'stop'}
        with patch.object(spoken_backend,'MODEL','qwen4:35b-a3b-q4_k_m'):
            backend = spoken_backend.SpokenBackend(Model())
            backend.ready_until = time.monotonic() + 45
            result = list(backend.chat_stream({'messages':[
                {'role':'system','content':'x'}, {'role':'user','content':'Why does it rain?'}]}))
            self.assertEqual(result[-1]['result']['model'], spoken_backend.MODEL)

    def test_two_http_hops_deliver_before_backend_is_released(self):
        gate = threading.Event()
        class BlockedModel:
            def __call__(self, path, payload, deadline):
                assert path == '/api/ps'
                return {'models':[{'name':spoken_backend.MODEL, 'context_length':8192}]}
            def stream_chat(self, payload, deadline):
                assert payload['stream'] and payload['model'] == 'qwen4:35b-a3b-q4_k_m'
                assert payload['messages'][-1]['content'] == 'Why does it rain?'
                yield {'message':{'content':'Drops grow.'},'done':False}
                yield {'message':{'content':' Then'},'done':False}
                assert gate.wait(4), 'dashboard waited for the entire reply'
                yield {'message':{'content':' they fall.'},'done':True,'done_reason':'stop'}
        service = ThreadingHTTPServer(('127.0.0.1',0), spoken_backend.Handler)
        service.authorization = b'Bearer loopback-test'
        service.backend = spoken_backend.SpokenBackend(BlockedModel())
        service.backend.ready_until = time.monotonic() + 45
        threading.Thread(target=service.serve_forever,daemon=True).start()
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        config = ('http://127.0.0.1:%d' % service.server_port,'loopback-test',None)
        with patch.object(spoken_client,'configuration', return_value=config), \
                patch.object(spoken_backend,'MODEL','qwen4:35b-a3b-q4_k_m'):
            try:
                response = self.request()
                self.assertEqual(json.loads(response.readline()),{'delta':'Drops grow.'})
            finally:
                gate.set()
            final = json.loads(response.readline())
            self.assertTrue(final['done'])
            self.assertEqual(final['result']['reply'],'Drops grow. Then they fall.')
            self.assertEqual(response.read(),b'')
