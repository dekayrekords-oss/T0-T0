import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import http.client
import ssl
import threading
from subprocess import run

import identity_profiles_http as api
from identity_memory import IdentityMemory
import server


class ProfileRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'identities.json'
        self.memory = IdentityMemory(self.path)
        self.addCleanup(self.tmp.cleanup)

    def test_mutate_add_edit_forget_requires_consent_and_revision(self):
        with self.assertRaises(ValueError):
            api.mutate(self.memory, {'action':'add','revision':0,'consent':False,
                                     'name':'Rover','kind':'dog','role':'visiting_pet','description':'dog'})
        result = api.mutate(self.memory, {'action':'add','revision':0,'consent':True,
            'name':'Rover','kind':'dog','role':'visiting_pet','description':'dog'})
        ident = result['profiles'][0]['id']
        self.assertFalse(result['recognition_available'])
        self.assertEqual(api.mutate(self.memory, {'action':'edit','revision':1,'consent':True,
            'id':ident,'name':'Rover','description':'friendly dog'})['profiles'][0]['description'], 'friendly dog')
        self.assertEqual(api.mutate(self.memory, {'action':'forget','revision':2,'consent':True,
            'id':ident})['profiles'], [])

    def test_strict_mutation_rejects_duplicate_nan_unknown_owner_and_stale(self):
        with self.assertRaises(ValueError):
            api.mutate(self.memory, {'action':'add','revision':0,'consent':True,'name':'Rover',
                'kind':'dog','role':'owner','description':'dog'})
        with self.assertRaises(Exception):
            api.mutate(self.memory, {'action':'add','revision':1,'consent':True,'name':'Rover',
                'kind':'dog','role':'visiting_pet','description':'dog'})
        self.assertEqual(self.memory.snapshot()['profiles'], [])

    def test_snapshot_is_read_only_and_corrupt_store_preserved(self):
        self.memory.enroll(name='Rover', kind='dog', role='visiting_pet', approval='owner_explicit', revision=0)
        snap = api.snapshot(self.memory)
        snap['profiles'][0]['name'] = 'tampered'
        self.assertEqual(self.memory.snapshot()['profiles'][0]['name'], 'Rover')
        self.path.write_text('{broken')
        with self.assertRaises(Exception): api.snapshot(IdentityMemory(self.path))
        self.assertEqual(self.path.read_text(), '{broken')


class TLSProfileRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='toto-profile-tls-')
        cert, key = Path(cls.tmp.name)/'cert.pem', Path(cls.tmp.name)/'key.pem'
        run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=localhost',
             '-keyout',str(key),'-out',str(cert)], check=True, capture_output=True)
        cls.httpd = server.Server(('127.0.0.1', 0), server.Handler)
        cls.httpd.authorization = b'Basic profile-test'
        cls.origin = 'https://127.0.0.1:%d' % cls.httpd.server_port
        cls.httpd.allowed_origins = [cls.origin]
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls.load_cert_chain(cert, key); cls.httpd.tls = tls
        cls.client = ssl.create_default_context(cafile=str(cert)); cls.client.check_hostname = False
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True); cls.thread.start()
        cls.addClassCleanup(cls.httpd.shutdown); cls.addClassCleanup(cls.httpd.server_close); cls.addClassCleanup(cls.tmp.cleanup)

    def setUp(self):
        self.store = tempfile.TemporaryDirectory(prefix='toto-profile-store-'); self.addCleanup(self.store.cleanup)
        self.path = Path(self.store.name) / 'identities.json'
        self.env = patch.dict('os.environ', TOTO_IDENTITY_DATA=str(self.path)); self.env.start(); self.addCleanup(self.env.stop)

    def wire(self, *, method='GET', raw=b'', headers=None):
        body = raw if raw else (b'{}' if method == 'POST' else b'')
        base = [('Authorization','Basic profile-test'), ('Origin',self.origin)]
        if method == 'POST': base += [('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(body)))]
        conn = http.client.HTTPSConnection(*self.httpd.server_address, context=self.client, timeout=4)
        try:
            conn.putrequest(method, '/api/companion/profiles')
            for k,v in (headers if headers is not None else base): conn.putheader(k,v)
            conn.endheaders(body); response=conn.getresponse(); data=response.read()
            return response.status, json.loads(data)
        finally: conn.close()

    def test_get_is_read_only_and_post_round_trip(self):
        self.assertEqual(self.wire()[0], 200); self.assertFalse(self.path.exists())
        body = json.dumps({'action':'add','revision':0,'consent':True,'name':'Rover','kind':'dog','role':'visiting_pet','description':'dog'}).encode()
        code, data = self.wire(method='POST', raw=body); self.assertEqual(code,200); self.assertEqual(data['profiles'][0]['name'],'Rover')

    def test_auth_origin_and_strict_headers(self):
        valid=[('Authorization','Basic profile-test'),('Origin',self.origin),('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length','2')]
        for removed in ('Authorization','Origin','Content-Type','X-Toto-Request','Content-Length'):
            self.assertIn(self.wire(method='POST', raw=b'{}', headers=[x for x in valid if x[0]!=removed])[0], (400,403,401))
        self.assertEqual(self.wire(method='POST',raw=b'{}',headers=valid+[('Authorization','Basic profile-test')])[0],401)

    def test_bad_json_bounds_stale_and_corrupt_preservation(self):
        for raw in (b'{"consent":true,"consent":false}', b'{"consent":NaN}', b'x'*4097):
            self.assertIn(self.wire(method='POST',raw=raw)[0], (400,413))
        body=json.dumps({'action':'add','revision':0,'consent':True,'name':'Rover','kind':'dog','role':'visiting_pet','description':'dog'}).encode()
        self.assertEqual(self.wire(method='POST',raw=body)[0],200)
        stale=dict(json.loads(body), name='Other'); self.assertEqual(self.wire(method='POST',raw=json.dumps(stale).encode())[0],409)
        self.path.write_text('{broken'); before=self.path.read_bytes(); self.assertEqual(self.wire()[0],503); self.assertEqual(self.path.read_bytes(),before)


if __name__ == '__main__':
    unittest.main()
