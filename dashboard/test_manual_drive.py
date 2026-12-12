import http.client
import json
import threading
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import manual_drive
import server


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.http.authorization = b'Basic manual-test'
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close()

    def request(self, path, data=None, auth=True, marker=True, origin=None):
        headers = {'Content-Type': 'application/json'}
        if auth: headers['Authorization'] = 'Basic manual-test'
        if marker: headers['X-Toto-Request'] = '1'
        if origin: headers['Origin'] = origin
        c = http.client.HTTPConnection(*self.http.server_address)
        try:
            c.request('GET' if data is None else 'POST', path,
                      None if data is None else json.dumps(data), headers)
            r = c.getresponse(); return r.status, r.read()
        finally: c.close()

    def test_locked_by_default_and_not_queued(self):
        for action, data in [('press', {'direction':d}) for d in manual_drive.DIRECTIONS]+[('stop', {}), ('release', {})]:
            code, body = self.request('/api/manual/'+action, data)
            self.assertEqual(code, 423 if action == 'press' else 503)
            value = json.loads(body)
            self.assertFalse(value['physical_output_enabled'])
            self.assertFalse(value['hardware_stop_available'])
            self.assertEqual(value['commands_queued'], 0)

    def test_auth_and_csrf(self):
        for path in ('/api/manual/status', '/manual-drive.js', '/manual-drive.css'):
            self.assertEqual(self.request(path, auth=False)[0], 401)
        self.assertEqual(self.request('/api/manual/press', {'direction':'forward'}, auth=False)[0], 401)
        self.assertEqual(self.request('/api/manual/stop', {}, marker=False)[0], 403)
        self.assertEqual(self.request('/api/manual/stop', {}, origin='https://evil.example')[0], 403)

    def test_no_browser_unlock_or_speed_override(self):
        for data in ({'direction':'forward','enabled':True}, {'direction':'forward','speed':500},
                     {'direction':None}, {'direction':'dock'}, {}):
            self.assertEqual(self.request('/api/manual/press', data)[0], 400)
        self.assertEqual(self.request('/api/manual/stop', {'enabled':True})[0], 400)
        self.assertEqual(self.request('/api/manual/unlock', {})[0], 404)
        self.assertFalse(manual_drive.status()['physical_output_enabled'])

    def test_assets_and_status(self):
        for path in ('/manual-drive.js', '/manual-drive.css', '/api/manual/status'):
            self.assertEqual(self.request(path)[0], 200)
        body = self.request('/')[1].decode()
        self.assertIn('id="manual-drive"', body)
        self.assertIn('STOP cancels an active supervised test', body)

    def test_stop_only_acknowledges_request_not_physical_stop(self):
        with patch.object(manual_drive, 'stop_request', return_value=dict(active=True,stop_requested=True,physical_stop_confirmed=False)) as request:
            code, body = self.request('/api/manual/stop', {})
        self.assertEqual(code, 202); request.assert_called_once_with('STOP')
        result=json.loads(body)
        self.assertTrue(result['stop_request_accepted'])
        self.assertFalse(result['physical_stop_confirmed'])
        self.assertFalse(result['physical_output_enabled'])

    def test_press_never_contacts_stop_channel_or_starts_driving(self):
        with patch.object(manual_drive, 'stop_request') as request:
            self.assertEqual(self.request('/api/manual/press', {'direction':'forward'})[0],423)
        request.assert_not_called()


if __name__ == '__main__': unittest.main()
