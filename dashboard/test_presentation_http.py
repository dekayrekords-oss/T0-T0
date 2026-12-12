"""Synthetic pinned loopback TLS only; never reads robot credentials or devices."""
import base64
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from character import Character
import companion
import presentation_http as transport
from presentation_bridge import PresentationBridge
from reactions.catalog import get_reaction
from reactions.publication import ReactionPublication
import server

OWNER = 'Basic ' + base64.b64encode(b'robot:presentation-synthetic-only').decode()


def envelope(sequence=1, age=0):
    duration = get_reaction('greeting-01')['duration_ms']
    return dict(schema=1, catalog_revision='toto-reactions-v1', event_token='a'*32+':'+str(sequence),
                reaction_id='greeting-01', age_ms=age, remaining_ms=duration-age,
                expression_only=True, motion_enabled=False)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.clock = 100.
        self.bridge = PresentationBridge(clock=lambda:self.clock)
        self.api = transport.PresentationHTTP(owner_authorization=OWNER.encode(), bridge=self.bridge)

    def request(self, name, data, **kwargs):
        return self.api.dispatch(kwargs.get('method', 'POST'), transport.PREFIX+name,
            kwargs.get('authorization', OWNER), kwargs.get('raw', json.dumps(data).encode()),
            secure_transport=kwargs.get('secure', True))

    def test_configuration_explicit_and_disabled_has_no_holder(self):
        host = SimpleNamespace(authorization=OWNER.encode())
        transport.configure(host)
        self.assertFalse(hasattr(host, 'presentation_bridge_http'))
        for value in (1, '1', None):
            with self.assertRaises(ValueError):transport.configure(host, value)
        transport.configure(host, True)
        self.assertEqual(host.presentation_bridge_http.snapshot(), (False, None))

    def test_exact_server_owned_authorization_required(self):
        for value in (None, '', b'', b'Bearer secret', OWNER):
            with self.assertRaises(ValueError):transport.PresentationHTTP(owner_authorization=value)
        for value in ('', None, b'', OWNER+'x', 'Bearer secret'):
            self.assertEqual(self.request('begin', {}, authorization=value).status, 401)
        self.assertEqual(self.bridge.snapshot(), (False, None))

    def test_secure_exact_routes_and_methods_only(self):
        self.assertEqual(self.request('drive', {}).status, 404)
        self.assertEqual(self.request('begin?token=anything', {}).status, 404)
        self.assertEqual(self.request('begin', {}, secure=False).status, 403)
        self.assertEqual(self.request('begin', {}, method='GET').status, 405)

    def test_duplicate_nonfinite_depth_shape_and_body_bounds(self):
        for raw in (b'[]', b'null', b'{', b'\xff', b'{"schema":1,"schema":1}',
                    b'{"schema":NaN}', b'{"schema":Infinity}', b'['*1200+b']'*1200):
            self.assertIn(self.request('begin', {}, raw=raw).status, (400,413))
        for raw in (b'', b'x'*1025):
            self.assertEqual(self.request('begin', {}, raw=raw).status, 413)
        self.assertEqual(self.bridge.snapshot(), (False,None))

    def test_ticket_commit_copy_has_no_text_action_or_timestamp(self):
        begin = self.request('begin', dict(schema=1,source_id='b'*32,sequence=1))
        self.assertEqual(begin.status,200)
        self.clock += .05
        self.assertEqual(self.request('commit',dict(schema=1,ticket=begin.data['ticket'],reaction=envelope())).status,200)
        owns, value = self.api.snapshot()
        self.assertTrue(owns)
        self.assertEqual(value['event_token'],envelope()['event_token'])
        self.assertGreaterEqual(value['age_ms'],50)
        self.assertEqual(value['age_ms']+value['remaining_ms'],get_reaction('greeting-01')['duration_ms'])
        for key in ('text','reply','pcm','body','pose','actions','clock','received_at','ticket'):
            self.assertNotIn(key,value)

    def test_arbitrary_payload_does_not_become_character_event(self):
        before=self.bridge.snapshot()
        for data in (dict(schema=1,source_id='b'*32,sequence=True),
                     dict(schema=1,source_id='b'*32,sequence=1,actions=['drive'])):
            self.assertEqual(self.request('begin',data).status,400)
        self.assertEqual(self.bridge.snapshot(),before)


class TLSRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory=tempfile.TemporaryDirectory()
        root=Path(cls.directory.name)
        cls.cert=root/'cert.pem';cls.key=root/'key.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
            '-subj','/CN=127.0.0.1','-addext','subjectAltName=IP:127.0.0.1',
            '-keyout',str(cls.key),'-out',str(cls.cert)],check=True,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        cls.http.authorization=OWNER.encode()
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version=ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(cls.cert),str(cls.key))
        cls.http.socket=context.wrap_socket(cls.http.socket,server_side=True)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()
        cls.client_tls=ssl.create_default_context(cafile=str(cls.cert))

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join(2);cls.directory.cleanup()

    def setUp(self):
        self.now=100.
        self.bridge=PresentationBridge(clock=lambda:self.now)
        self.api=transport.PresentationHTTP(owner_authorization=OWNER.encode(),bridge=self.bridge)
        self.http.presentation_bridge_http=self.api
        self.actor_dir=tempfile.TemporaryDirectory()
        self.actor=Character(Path(self.actor_dir.name)/'character.json')
        self.patches=[patch.object(companion,'CHARACTER',self.actor),
                      patch.object(server,'companion_context',return_value={}),
                      patch.object(companion,'REACTIONS',ReactionPublication(clock=lambda:self.now))]
        for item in self.patches:item.start()

    def tearDown(self):
        for item in reversed(self.patches):item.stop()
        if hasattr(self.http,'presentation_bridge_http'):del self.http.presentation_bridge_http
        self.actor_dir.cleanup()

    def request(self,path,data=None,*,method=None,auth=True,headers=None,raw=None):
        connection=http.client.HTTPSConnection(*self.http.server_address,context=self.client_tls,timeout=2)
        combined={'Content-Type':'application/json','X-Toto-Request':'1'}
        if auth:combined['Authorization']=OWNER
        if headers:combined.update(headers)
        body=(json.dumps(data).encode() if raw is None and data is not None else raw)
        connection.request(method or ('GET' if data is None else 'POST'),path,body,combined)
        result=connection.getresponse()
        status,body,received=result.status,result.read(4097),dict(result.getheaders())
        connection.close()
        return status,body,received

    def begin(self,sequence=1):
        code,raw,_=self.request(transport.PREFIX+'begin',dict(schema=1,source_id='b'*32,sequence=sequence))
        self.assertEqual(code,200)
        return json.loads(raw)['ticket']

    def commit(self,ticket,value):
        return self.request(transport.PREFIX+'commit',dict(schema=1,ticket=ticket,reaction=value))

    def test_disabled_routes_do_not_create_holder_or_reaction(self):
        del self.http.presentation_bridge_http
        self.assertEqual(self.request(transport.PREFIX+'begin',{})[0],404)
        self.assertEqual(self.request(transport.PREFIX+'begin')[0],404)
        self.assertFalse(hasattr(self.http,'presentation_bridge_http'))
        with patch.object(companion,'REACTIONS',None):
            self.assertNotIn('reaction',json.loads(self.request('/api/companion/character')[1]))

    def test_tls_auth_and_csrf_required_before_registry(self):
        for name in ('begin','commit'):
            self.assertEqual(self.request(transport.PREFIX+name,{},auth=False)[0],401)
            self.assertEqual(self.request(transport.PREFIX+name,{},headers={'X-Toto-Request':'0'})[0],403)
            self.assertEqual(self.request(transport.PREFIX+name,{},headers={'Origin':'https://untrusted.test'})[0],403)
            # Even allowlisted web origins cannot impersonate the native relay.
            self.assertEqual(self.request(transport.PREFIX+name,{},headers={'Origin':'https://toto.local:8443'})[0],400)
        self.assertEqual(self.bridge.snapshot(),(False,None))

    def test_character_endpoint_stays_authenticated(self):
        self.assertEqual(self.request('/api/companion/character',auth=False)[0],401)
        self.assertEqual(self.request(transport.PREFIX+'begin',method='GET')[0],405)
        self.assertEqual(self.request(transport.PREFIX+'begin?x=1',{})[0],404)

    def test_live_metadata_selected_without_mutating_character_or_publisher(self):
        companion.character_event({'event':'greeting'})
        original=companion.REACTIONS.snapshot()
        saved=self.actor.path.read_bytes()
        ticket=self.begin();self.now+=.015
        self.assertEqual(self.commit(ticket,envelope())[0],200)
        code,raw,headers=self.request('/api/companion/character')
        result=json.loads(raw)
        self.assertEqual(code,200)
        self.assertEqual(result['reaction']['event_token'],envelope()['event_token'])
        self.assertFalse(result['motion_enabled'])
        self.assertEqual(headers['Cache-Control'],'no-store')
        self.assertEqual(self.actor.path.read_bytes(),saved)
        self.assertEqual(companion.REACTIONS.snapshot()['event_token'],original['event_token'])

    def test_null_and_loss_do_not_resurrect_older_dashboard_reaction(self):
        companion.character_event({'event':'greeting'})
        self.commit(self.begin(),envelope())
        self.commit(self.begin(2),None)
        result=json.loads(self.request('/api/companion/character')[1])
        self.assertIsNone(result['reaction'])
        self.now+=.501
        self.assertIsNone(json.loads(self.request('/api/companion/character')[1])['reaction'])

    def test_claimed_listener_native_tls_character_get_lcd_pixels_and_cancel(self):
        import companion_listener
        import presentation_client as client_module
        from display.reaction_adapter import ReactionOverlay
        from PIL import Image
        self.bridge = PresentationBridge()
        self.http.presentation_bridge_http = transport.PresentationHTTP(
            owner_authorization=OWNER.encode(), bridge=self.bridge)
        capture, asr, voice = Mock(), Mock(), Mock()
        capture.capture.return_value = b'private synthetic pcm'
        asr.transcribe.return_value = 'Toto'
        def play(text, **kwargs):
            self.assertTrue(kwargs['before_play']())
            self.assertTrue(kwargs['on_playback_start']())
            kwargs['on_playback_end'](True)
            return True
        voice.respond.side_effect = play
        listener = companion_listener.NoMotionListener(capture, asr, Mock(), voice,
                                                       quiet=False, reaction_feedback=True)
        self.assertTrue(listener.step()['played'])
        issued = listener.reaction_snapshot()
        password = Path(self.actor_dir.name)/'native-fixture-password'
        password.write_bytes(b'presentation-synthetic-only')
        original = http.client.HTTPSConnection
        def connect(host, port, **kwargs):
            self.assertEqual((host,port), ('127.0.0.1',8443))
            return original(*self.http.server_address, **kwargs)
        native_http = SimpleNamespace(client=SimpleNamespace(HTTPSConnection=connect))
        client = client_module.PresentationClient(source_id='b'*32)
        overlay = ReactionOverlay()
        base = Image.new('RGB',(32,32),(1,2,3))
        try:
            with patch.object(client_module,'_CERT',str(self.cert)), \
                    patch.object(client_module,'_PASSWORD',str(password)), \
                    patch.object(client_module,'http',native_http):
                self.assertTrue(client.step(listener.reaction_snapshot))
                selected = json.loads(self.request('/api/companion/character')[1])['reaction']
                self.assertEqual(selected['event_token'],issued['event_token'])
                self.assertEqual(selected['reaction_id'],issued['reaction_id'])
                self.assertGreaterEqual(selected['age_ms'],issued['age_ms'])
                overlay.receive(selected)
                self.assertNotEqual(overlay.render(base).tobytes(),base.tobytes())
                listener.close()
                self.assertTrue(client.step(listener.reaction_snapshot))
                selected = json.loads(self.request('/api/companion/character')[1])['reaction']
                self.assertIsNone(selected)
                overlay.receive(selected)
                self.assertEqual(overlay.render(base).tobytes(),base.tobytes())
        finally:
            listener.close();client.close()
        self.assertFalse(self.actor.path.exists())

    def test_malformed_or_oversize_json_and_action_fields_rejected(self):
        for raw in (b'[]',b'{"schema":1,"schema":1}',b'{"schema":NaN}',b'\xff'):
            self.assertEqual(self.request(transport.PREFIX+'begin',{},raw=raw)[0],400)
        self.assertEqual(self.request(transport.PREFIX+'begin',{},raw=b'x'*1025)[0],413)
        self.assertEqual(self.request(transport.PREFIX+'begin',dict(schema=1,source_id='b'*32,sequence=1,drive=True))[0],400)
        self.assertFalse(self.actor.path.exists())

    def test_reader_saturation_bounded_and_released(self):
        self.api.readers.acquire();self.api.readers.acquire()
        try:self.assertEqual(self.request(transport.PREFIX+'begin',{})[0],429)
        finally:self.api.readers.release();self.api.readers.release()
        self.assertIsInstance(self.begin(),str)

    def test_duplicate_headers_and_chunked_framing_rejected(self):
        for extra in ('Authorization: '+OWNER,'Content-Length: 2','Content-Type: application/json',
                      'X-Toto-Request: 1','Transfer-Encoding: chunked'):
            raw=('POST '+transport.PREFIX+'begin HTTP/1.0\r\nAuthorization: '+OWNER+
                 '\r\nContent-Type: application/json\r\nX-Toto-Request: 1\r\nContent-Length: 2\r\n'+extra+'\r\n\r\n{}').encode()
            with socket.create_connection(self.http.server_address,timeout=2) as tcp:
                with self.client_tls.wrap_socket(tcp,server_hostname='127.0.0.1') as tls:
                    tls.sendall(raw)
                    line=tls.recv(1024).split(b'\r\n',1)[0]
                    self.assertIn(line.split()[1],(b'400',b'401'))
        self.assertEqual(self.bridge.snapshot(),(False,None))

    def test_slow_body_has_absolute_deadline_and_no_registry_admission(self):
        with patch.object(transport,'BODY_TIMEOUT_S',.08):
            raw=('POST '+transport.PREFIX+'begin HTTP/1.0\r\nAuthorization: '+OWNER+
                 '\r\nContent-Type: application/json\r\nX-Toto-Request: 1\r\nContent-Length: 200\r\n\r\n{').encode()
            started=time.monotonic()
            with socket.create_connection(self.http.server_address,timeout=2) as tcp:
                with self.client_tls.wrap_socket(tcp,server_hostname='127.0.0.1') as tls:
                    tls.sendall(raw)
                    line=tls.recv(1024).split(b'\r\n',1)[0]
                    self.assertEqual(line.split()[1],b'400')
            self.assertLess(time.monotonic()-started,1.)
        self.assertEqual(self.bridge.snapshot(),(False,None))
        self.assertIsInstance(self.begin(),str)


if __name__=='__main__':unittest.main()
