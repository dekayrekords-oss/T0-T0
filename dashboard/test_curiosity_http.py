import http.client
import json
from pathlib import Path
import ssl
from subprocess import run
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from character import Character
from curiosity_http import CuriosityHTTP, MAX_BODY, PREFIX
from curiosity_runtime import CuriosityRuntime
import companion
import server

OWNER = b'Basic curiosity-test'
ORIGIN = 'https://127.0.0.1:8443'
START = dict(consent=True, quiet=False, sleeping=False, topics=['astronomy'])


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0]
        self.runtime = CuriosityRuntime(clock=lambda: self.clock[0])
        self.http = CuriosityHTTP(owner_authorization=OWNER, allowed_origins=[ORIGIN], runtime=self.runtime)

    def call(self, name, data, **extra):
        options = dict(secure_transport=True, origin=ORIGIN)
        options.update(extra)
        return self.http.dispatch('POST', PREFIX+name, OWNER.decode(), json.dumps(data).encode(), **options)

    def test_authority_and_fixed_routes(self):
        for method, path, auth, secure, origin, expected in (
            ('GET', PREFIX+'start', OWNER.decode(), True, ORIGIN, 405),
            ('POST', PREFIX+'start?x=1', OWNER.decode(), True, ORIGIN, 404),
            ('POST', PREFIX+'start', OWNER.decode(), False, ORIGIN, 403),
            ('POST', PREFIX+'start', OWNER.decode(), True, None, 403),
            ('POST', PREFIX+'start', OWNER.decode(), True, 'https://evil.test', 403),
            ('POST', PREFIX+'start', 'Basic wrong', True, ORIGIN, 401)):
            result = self.http.dispatch(method, path, auth, b'{}', secure_transport=secure, origin=origin)
            self.assertEqual(result.status, expected)
        self.assertIsNone(self.runtime._session)

    def test_strict_json_and_bounds(self):
        for body, expected in ((b'{"consent":true,"consent":false}',400), (b'{"quiet":NaN}',400),
                               (b'[]',400), (b'\xff',400), (b'x'*(MAX_BODY+1),413)):
            self.assertEqual(self.http.dispatch('POST', PREFIX+'start', OWNER.decode(), body,
                secure_transport=True, origin=ORIGIN).status, expected)
        self.assertIsNone(self.runtime._session)

    def test_explicit_consent_and_exact_fields(self):
        for data in ({}, dict(START, consent=1), dict(START, consent=False),
                     dict(START, quiet=0), dict(START, topics=['a\x00']), dict(START, execute=True)):
            self.assertEqual(self.call('start', data).status, 400)
        self.assertEqual(self.call('start', START).status, 200)
        self.assertEqual(self.call('start', START).status, 409)

    def test_startup_default_off_and_one_owned_runtime(self):
        fake = SimpleNamespace(authorization=OWNER, allowed_origins=[ORIGIN])
        with patch('curiosity_runtime.CuriosityRuntime', side_effect=AssertionError('must not instantiate')):
            self.assertIsNone(server.configure_curiosity(fake, environ={}))
            self.assertIsNone(server.configure_curiosity(fake, environ={'TOTO_CURIOSITY':'true'}))
        enabled = server.configure_curiosity(fake, environ={'TOTO_CURIOSITY':'1'})
        self.assertIsNone(enabled.runtime._session)  # Startup is not user consent.
        with self.assertRaises(RuntimeError): server.configure_curiosity(fake, environ={'TOTO_CURIOSITY':'1'})

    def test_transaction_schema_replay_and_global_recovery(self):
        state = self.call('start', START).data
        body = dict(session=state['session'], seq=1, quiet=False, sleeping=False)
        for invalid in (dict(body, seq=True), dict(body, token='unexpected'), dict(body, busy=False)):
            self.assertIn(self.call('poll', invalid).status, (400,409))
        self.assertEqual(self.call('poll', body).status, 200)
        self.assertEqual(self.call('poll', body).status, 409)
        self.assertEqual(self.call('revoke', {'consent':True}).status, 400)
        self.assertIsNone(self.call('revoke', {'consent':False}).data['session'])
        self.assertEqual(self.call('start', START).status, 200)


class TLSFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='toto-curiosity-tls-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cert, key = Path(cls.tmp.name)/'cert.pem', Path(cls.tmp.name)/'key.pem'
        run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
             '-subj','/CN=localhost','-keyout',str(key),'-out',str(cert)], check=True, capture_output=True)
        cls.httpd = server.Server(('127.0.0.1',0), server.Handler)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.origin = 'https://127.0.0.1:%d' % cls.httpd.server_port
        cls.httpd.authorization, cls.httpd.allowed_origins = OWNER, [cls.origin]
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls.load_cert_chain(cert,key)
        cls.httpd.tls = tls
        cls.client = ssl.create_default_context(cafile=str(cert)); cls.client.check_hostname=False
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True); cls.thread.start()
        def stop():
            cls.httpd.shutdown(); cls.thread.join(3)
        cls.addClassCleanup(stop)

    def setUp(self):
        self.clock = [1000.0]
        self.runtime = CuriosityRuntime(clock=lambda:self.clock[0], busy=companion.GATE.locked)
        self.httpd.curiosity_http = CuriosityHTTP(owner_authorization=OWNER,
            allowed_origins=[self.origin], runtime=self.runtime)

    def wire(self, name='start', data=None, *, headers=None, method='POST', path=None, raw=None):
        body = raw if raw is not None else json.dumps(START if data is None else data).encode()
        values = [('Authorization',OWNER.decode()), ('Origin',self.origin),
                  ('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(body)))]
        connection = http.client.HTTPSConnection(*self.httpd.server_address, context=self.client, timeout=4)
        try:
            connection.putrequest(method, path or PREFIX+name)
            for key,value in values if headers is None else headers: connection.putheader(key,value)
            connection.endheaders(body)
            response = connection.getresponse(); payload=response.read()
            return response.status, dict(response.getheaders()), json.loads(payload)
        finally: connection.close()

    def begin(self):
        code,_,state = self.wire()
        self.assertEqual(code,200)
        return dict(session=state['session'],seq=1,quiet=False,sleeping=False)

    def test_live_https_offer_accept_and_normal_chat(self):
        body = self.begin()
        with tempfile.TemporaryDirectory(prefix='toto-curiosity-chat-') as folder:
            actor = Character(Path(folder)/'character.json')
            with patch.object(companion,'CHARACTER',actor), patch.object(companion,'REACTIONS',None), \
                 patch.object(companion,'settings',return_value=dict(companion.DEFAULTS)), \
                 patch.object(server,'companion_context',return_value={}), \
                 patch.object(companion,'ask_model',return_value={'reply':'Let’s explore the stars.', 'model_seconds':0.1}) as model, \
                 patch.object(server.voice_service,'render',side_effect=AssertionError('no voice')):
                code,headers,offer = self.wire('poll',body)
                self.assertEqual(code,200); self.assertEqual(headers['Cache-Control'],'no-store')
                self.assertIsNone(actor.status()['last_shared']); self.assertFalse(model.called)
                question = offer['proposal']['question']; self.assertIn('astronomy',question)
                accept = dict(body,seq=2,token=offer['proposal']['token'])
                code,_,accepted = self.wire('accept',accept)
                self.assertEqual(code,200); self.assertEqual(accepted['accepted_question'],question)
                self.assertFalse(model.called); self.assertIsNone(actor.status()['last_shared'])
                code,_,reply = self.wire(data={'text':'Tell me about stars','vision':False,
                    'history':[{'role':'assistant','content':question}]},path='/api/companion/chat')
                self.assertEqual(code,200); self.assertFalse(reply['motion_enabled']); self.assertEqual(model.call_count,1)
                # Existing model_payload wraps earlier roles as untrusted quoted
                # data; do not promote an offer to a fresh user instruction.
                earlier=model.call_args.args[0]['messages'][1]['content']
                self.assertIn('Quoted earlier turn',earlier)
                self.assertIn(json.dumps({'role':'assistant','content':question}),earlier)
                self.assertEqual(actor.memories()['items'],[])
                self.assertEqual(self.wire('accept',accept)[0],409)

    def test_wire_headers_are_strict_and_auth_precedes_body(self):
        valid = [('Authorization',OWNER.decode()),('Origin',self.origin),('Content-Type','application/json'),
                 ('X-Toto-Request','1'),('Content-Length','2')]
        for name in ('Authorization','Origin','Content-Type','X-Toto-Request','Content-Length'):
            self.assertEqual(self.wire(raw=b'{}',headers=[v for v in valid if v[0]!=name])[0],400)
            self.assertEqual(self.wire(raw=b'{}',headers=valid+[(name,dict(valid)[name])])[0],400)
        self.assertEqual(self.wire(raw=b'{}',headers=valid+[('Transfer-Encoding','chunked')])[0],400)
        self.assertEqual(self.wire(raw=b'{}',headers=[(k,'Basic bad' if k=='Authorization' else v) for k,v in valid])[0],401)
        self.assertEqual(self.wire(raw=b'{}',headers=[(k,'https://evil.test' if k=='Origin' else v) for k,v in valid])[0],403)
        self.assertIsNone(self.runtime._session)

    def test_wire_disabled_fixed_route_get_and_reader_bound(self):
        self.assertEqual(self.wire(method='GET')[0],405)
        self.assertEqual(self.wire(path=PREFIX+'start?x=1')[0],404)
        transport=self.httpd.curiosity_http
        transport.readers.acquire(); transport.readers.acquire()
        try: self.assertEqual(self.wire()[0],429)
        finally: transport.readers.release(); transport.readers.release()
        self.httpd.curiosity_http=None
        self.assertEqual(self.wire()[0],404)

    def test_actual_conversation_gate_and_stale_presence(self):
        body=self.begin()
        companion.GATE.acquire()
        try: self.assertIsNone(self.wire('poll',body)[2]['proposal'])
        finally: companion.GATE.release()
        self.clock[0]+=60
        result=self.wire('poll',dict(body,seq=2))[2]
        self.assertFalse(result['presence_fresh']); self.assertIsNone(result['proposal'])


if __name__ == '__main__': unittest.main()
