import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from character import Character
import companion
import server

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        cls.http.authorization=b'Basic character-test'
        threading.Thread(target=cls.http.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):cls.http.shutdown();cls.http.server_close()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'character.json'
        self.actor=Character(self.path)
        self.engine=patch.object(companion,'CHARACTER',self.actor);self.engine.start()
    def tearDown(self):self.engine.stop();self.temp.cleanup()
    def request(self,path,data=None,auth=True,marker=True,origin=None):
        c=http.client.HTTPConnection(*self.http.server_address)
        headers={'Content-Type':'application/json'}
        if auth:headers['Authorization']='Basic character-test'
        if marker:headers['X-Toto-Request']='1'
        if origin:headers['Origin']=origin
        c.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),headers)
        response=c.getresponse();result=response.status,response.read();c.close();return result
    def test_all_new_routes_are_authenticated_and_mutations_csrf_protected(self):
        for path in ('/api/companion/character','/api/companion/memories','/character.css'):
            self.assertEqual(self.request(path,auth=False)[0],401)
        for path in ('/api/companion/event','/api/companion/memories'):
            self.assertEqual(self.request(path,{},auth=False)[0],401)
            self.assertEqual(self.request(path,{},marker=False)[0],403)
            self.assertEqual(self.request(path,{},origin='https://other.example')[0],403)
        self.assertFalse(self.path.exists())
    def test_status_read_does_not_save_or_create_an_action(self):
        code,raw=self.request('/api/companion/character');data=json.loads(raw)
        self.assertEqual(code,200);self.assertFalse(data['motion_enabled']);self.assertFalse(self.path.exists())
    def test_origin_allowlist_can_be_configured_for_orin_without_trusting_host_header(self):
        origin='https://192.168.55.1:8443'
        self.assertEqual(self.request('/api/companion/event',{'event':'greeting'},origin=origin)[0],403)
        with patch.dict('os.environ',{'DASHBOARD_ALLOWED_ORIGINS':origin}):
            self.assertEqual(self.request('/api/companion/event',{'event':'greeting'},origin=origin)[0],200)
            self.assertEqual(self.request('/api/companion/event',{'event':'greeting'},origin='https://other.example')[0],403)
    def test_explicit_memory_crud_and_stale_revision_conflict(self):
        code,raw=self.request('/api/companion/memories',dict(action='add',text='Test memory',revision=0))
        self.assertEqual(code,200);item=json.loads(raw)['items'][0]
        self.assertEqual(self.request('/api/companion/memories',dict(action='add',text='Replay',revision=0))[0],409)
        self.assertEqual(self.request('/api/companion/memories',dict(action='update',id=item['id'],text='Edited',revision=1))[0],200)
        self.assertEqual(self.request('/api/companion/memories',dict(action='delete',id=item['id'],revision=2))[0],200)
        self.assertEqual(self.actor.memories()['items'],[])
    def test_only_known_expression_events_are_allowed(self):
        self.assertEqual(self.request('/api/companion/event',{'event':'appreciation'})[0],200)
        for event in ('drive','tilt','dock','wake',[],None):
            self.assertEqual(self.request('/api/companion/event',{'event':event})[0],400)
        self.assertEqual(self.request('/api/companion/event',{'event':'greeting','power':True})[0],400)
    def test_chat_cannot_supply_hardware_context_and_does_not_save_text(self):
        with patch.object(companion,'settings',return_value=dict(companion.DEFAULTS)),patch.object(companion,'ask_model',return_value={'reply':'Hello.'}):
            self.assertEqual(self.request('/api/companion/chat',{'text':'private test utterance'})[0],200)
            self.assertNotIn('private test utterance',self.path.read_text())
            self.assertEqual(self.request('/api/companion/chat',{'text':'hi','context':{'motion_enabled':True}})[0],400)
    def test_companion_model_error_never_hands_text_to_command_center(self):
        from unittest.mock import Mock
        commands = Mock()
        with patch.dict('sys.modules', {'toto_command_center_http': commands}), \
                patch.object(companion, 'chat', side_effect=OSError('offline')):
            self.assertEqual(self.request('/api/companion/chat',{'text':'hi'})[0],503)
            commands.local_chat_reply.assert_not_called()

    def test_corrupt_store_is_reported_and_preserved(self):
        self.path.write_text('not json')
        with patch.object(companion,'CHARACTER',Character(self.path)):
            self.assertEqual(self.request('/api/companion/event',{'event':'greeting'})[0],503)
        self.assertEqual(self.path.read_text(),'not json')
    def test_physical_command_endpoints_still_do_not_exist(self):
        for path in ('/cmd_vel','/tilt','/api/companion/drive','/api/companion/power'):
            self.assertEqual(self.request(path,{})[0],404)

if __name__=='__main__':unittest.main()
