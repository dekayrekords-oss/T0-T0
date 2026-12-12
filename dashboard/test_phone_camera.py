import base64
import http.client
import json
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
import phone_camera as camera
import server

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.http.authorization = b'Basic test'
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def request(self, path, data=None, auth=True, origin=None, marker=True):
        c = http.client.HTTPConnection(*self.http.server_address)
        headers = {'Content-Type': 'application/json'}
        if auth: headers['Authorization'] = 'Basic test'
        if marker: headers['X-Toto-Request'] = '1'
        if origin: headers['Origin'] = origin
        try:
            c.request('GET' if data is None else 'POST', path,
                      None if data is None else json.dumps(data), headers)
            r = c.getresponse(); return r.status, r.read()
        finally:c.close()

    def test_auth_and_csrf(self):
        for path in ['/test-camera', '/phone.jpg', '/api/phone/status']:
            self.assertEqual(self.request(path, auth=False)[0], 401)
        self.assertEqual(self.request('/api/phone/start', {}, auth=False)[0], 401)
        self.assertEqual(self.request('/api/phone/start', {}, marker=False)[0], 403)
        self.assertEqual(self.request('/api/phone/start', {}, origin='https://evil.example')[0], 403)

    def test_session_stop_and_stale(self):
        token=json.loads(self.request('/api/phone/start', {})[1])['session']
        jpeg=base64.b64encode(b'\xff\xd8test\xff\xd9').decode()
        self.assertEqual(self.request('/api/phone/frame', {'session':token,'jpeg':jpeg})[0],200)
        self.assertEqual(self.request('/phone.jpg')[0],200)
        with camera.LOCK: camera.RECEIVED=time.monotonic()-10
        self.assertEqual(self.request('/phone.jpg')[0],503)
        self.assertEqual(self.request('/api/phone/stop',{'session':token})[0],200)
        self.assertIsNone(camera.FRAME)
        self.assertEqual(self.request('/api/phone/frame',{'session':token,'jpeg':jpeg})[0],400)

    def test_expiry_and_validation(self):
        token=camera.update('start',{})['session']
        old_ttl=camera.TTL
        try:
            camera.TTL=.05
            camera.update('frame',{'session':token,'jpeg':base64.b64encode(b'\xff\xd8test\xff\xd9').decode()})
            time.sleep(.1)
            self.assertIsNone(camera.FRAME)
        finally: camera.TTL=old_ttl
        self.assertEqual(self.request('/api/phone/frame',{'session':token,'jpeg':'bad'})[0],400)
        # The handler rejects oversized Content-Length before reading the body.
        # Sending the full body races its deliberate early connection close.
        c=http.client.HTTPConnection(*self.http.server_address)
        try:
            c.putrequest('POST','/api/phone/frame')
            for key,value in {'Authorization':'Basic test','X-Toto-Request':'1',
                              'Content-Type':'application/json','Content-Length':'300001'}.items():
                c.putheader(key,value)
            c.endheaders();response=c.getresponse()
            self.assertEqual(response.status,413);response.read()
        finally:c.close()
        camera.update('start',{})
        with self.assertRaises(ValueError):camera.update('stop',{'session':token})

if __name__=='__main__':unittest.main()
