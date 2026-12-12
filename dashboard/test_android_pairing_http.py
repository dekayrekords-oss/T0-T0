"""Pairing transport tests use synthetic tokens and loopback only; no sensors."""
import base64
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from android_pairing_http import AndroidPairingHTTP, MAX_BODY, PREFIX
import server

OWNER = 'Basic ' + base64.b64encode(b'robot:synthetic-test-only').decode()


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000_000
        self.http = AndroidPairingHTTP(owner_authorization=OWNER.encode(), clock_ns=lambda: self.now)

    def request(self, name, data, authorization='', *, method='POST', secure=True, raw=None):
        return self.http.dispatch(method, PREFIX + name, authorization,
            json.dumps(data).encode() if raw is None else raw, secure_transport=secure)

    def invite(self):
        return self.request('invite', {}, OWNER).data['challenge']

    def pair(self):
        challenge = self.invite()
        presented = self.request('present', {'challenge': challenge}).data
        self.now += 20_000_000
        completed = self.request('complete', dict(presented, client_times=[5_000_000_000, 5_001_000_000],
                                                 camera=False, imu=False))
        self.assertEqual(completed.status, 200)
        return completed.data

    def test_explicit_server_owned_auth_required(self):
        for auth in (None, '', b'', b'Bearer secret', 'Basic secret'):
            with self.subTest(auth=auth), self.assertRaises(ValueError):
                AndroidPairingHTTP(owner_authorization=auth)

    def test_unknown_insecure_and_wrong_method_denied(self):
        self.assertEqual(self.request('capture', {}).status, 404)
        self.assertEqual(self.request('invite', {}, OWNER, secure=False).status, 403)
        self.assertEqual(self.request('invite', {}, OWNER, method='GET').status, 405)
        self.assertIsNone(self.http.api.coordinator.invitation)

    def test_owner_routes_need_exact_owner_auth_and_empty_body(self):
        for name in ('invite', 'revoke'):
            for auth in ('', OWNER + 'x', 'Bearer ' + 'A' * 43):
                self.assertEqual(self.request(name, {}, auth).status, 401)
            self.assertEqual(self.request(name, {'owner_authenticated': True}, OWNER).status, 400)

    def test_strict_bounded_json_rejects_duplicate_nonfinite_and_bad_utf8(self):
        for raw in (b'', b'[]', b'{', b'\xff', b'{"challenge":"a","challenge":"b"}',
                    b'{"challenge":NaN}', b'{"challenge":Infinity}', b'x' * (MAX_BODY + 1)):
            with self.subTest(raw=raw[:60]):
                self.assertIn(self.request('present', {}, raw=raw).status, (400, 413))
        self.assertIsNone(self.http.api.coordinator.session)

    def test_present_and_complete_reject_ambient_credentials(self):
        challenge = self.invite()
        for auth in (OWNER, 'Bearer ' + 'A' * 43):
            self.assertEqual(self.request('present', {'challenge': challenge}, auth).status, 401)
            self.assertEqual(self.request('complete', {}, auth).status, 401)

    def test_handshake_sensor_disabled_and_status_has_no_token_or_server_clock(self):
        result = self.pair()
        status = self.request('status', {'epoch': result['epoch']}, 'Bearer ' + result['token'])
        self.assertEqual(status.status, 200)
        self.assertTrue(status.data['active'])
        self.assertTrue(status.data['handshake_only'])
        self.assertFalse(status.data['camera_consent'])
        self.assertFalse(status.data['imu_consent'])
        self.assertFalse(status.data['capture_enabled'])
        self.assertFalse(status.data['localization_authority'])
        self.assertNotIn(result['token'], json.dumps(status.data))
        self.assertNotIn('expires_ns', status.data)

    def test_complete_never_enables_sensors_or_accepts_untrusted_time(self):
        challenge = self.invite()
        data = self.request('present', {'challenge': challenge}).data
        data.update(client_times=[5_000_000_000, 5_001_000_000], camera=False, imu=False)
        for key in ('camera', 'imu'):
            for value in (True, 1, 'false', None):
                self.assertEqual(self.request('complete', dict(data, **{key: value})).status, 400)
        self.assertEqual(self.request('complete', dict(data, server_times=[1, 2])).status, 400)
        self.assertEqual(self.request('complete', dict(data, now_ns=1)).status, 400)
        self.assertIsNone(self.http.api.coordinator.session)

    def test_present_complete_replay_and_expired_exchange(self):
        challenge = self.invite()
        data = self.request('present', {'challenge': challenge}).data
        self.now += 100_000_000
        data.update(client_times=[5_000_000_000, 5_001_000_000], camera=False, imu=False)
        self.assertEqual(self.request('complete', data).status, 409)
        result = self.pair()
        self.assertEqual(self.request('complete', data).status, 409)
        self.assertEqual(self.request('status', {'epoch': result['epoch'] - 1}, 'Bearer ' + result['token']).status, 400)

    def test_expiry_is_expected_after_thirty_seconds(self):
        result = self.pair()
        self.now += 30_000_000_000
        self.assertEqual(self.request('status', {'epoch': result['epoch']}, 'Bearer ' + result['token']).status, 401)
        self.assertIsNone(self.http.api.coordinator.session)

    def test_authentication_never_accepts_token_in_json_or_url(self):
        result = self.pair()
        self.assertEqual(self.request('status', result).status, 401)
        self.assertEqual(self.request('status?token=' + result['token'], {'epoch': result['epoch']}).status, 404)
        self.assertEqual(self.request('status', {'epoch': result['epoch'], 'token': result['token']},
                                      'Bearer ' + result['token']).status, 400)

    def test_phone_disconnect_preserves_new_owner_invitation(self):
        result = self.pair()
        invitation = self.invite()
        self.assertEqual(self.request('disconnect', {'epoch': result['epoch']}, 'Bearer ' + result['token']).status, 200)
        self.assertEqual(self.http.api.coordinator.invitation.challenge, invitation)
        self.assertEqual(self.request('present', {'challenge': invitation}).status, 200)
        self.assertEqual(self.request('status', {'epoch': result['epoch']}, 'Bearer ' + result['token']).status, 401)

    def test_other_phone_cannot_disconnect_and_owner_revoke_is_global(self):
        result = self.pair()
        self.invite()
        self.assertEqual(self.request('disconnect', {'epoch': result['epoch']}, 'Bearer ' + 'B' * 43).status, 401)
        self.assertEqual(self.request('revoke', {}, OWNER).status, 200)
        self.assertIsNone(self.http.api.coordinator.invitation)
        self.assertIsNone(self.http.api.coordinator.session)

    def test_malformed_request_latches_clock_rollback(self):
        result = self.pair()
        self.now -= 1
        self.assertEqual(self.request('present', {}, raw=b'bad').status, 400)
        self.now += 10
        self.assertEqual(self.request('status', {'epoch': result['epoch']}, 'Bearer ' + result['token']).status, 401)
        self.assertEqual(self.request('invite', {}, OWNER).status, 409)

    def test_errors_never_echo_sensitive_request_data(self):
        challenge = self.invite()
        result = self.request('present', {'challenge': challenge, 'token': 'SENSITIVE'})
        self.assertNotIn(challenge, json.dumps(result.data))
        self.assertNotIn('SENSITIVE', json.dumps(result.data))

    def test_success_repr_cannot_disclose_session_token(self):
        result = self.pair()
        self.assertNotIn(result['token'], repr(self.request('status', {'epoch': result['epoch']},
                                                        'Bearer ' + result['token'])))
        from android_pairing_http import Response
        self.assertNotIn(result['token'], repr(Response(200, result)))


class TLSHandlerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('openssl'):
            raise unittest.SkipTest('openssl unavailable')
        cls.temp = tempfile.TemporaryDirectory()
        p = Path(cls.temp.name)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', str(p / 'key.pem'), '-out', str(p / 'cert.pem'), '-days', '1',
            '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1'],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.context = ssl.create_default_context(cafile=str(p / 'cert.pem'))
        cls.http = server.Server(('127.0.0.1', 0), server.Handler)
        cls.http.authorization = OWNER.encode()
        cls.http.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.http.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        cls.http.tls.load_cert_chain(p / 'cert.pem', p / 'key.pem')
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close(); cls.thread.join(2)
        cls.temp.cleanup()

    def setUp(self):
        self.now = 1_000_000_000
        self.transport = AndroidPairingHTTP(owner_authorization=OWNER.encode(), clock_ns=lambda: self.now)
        self.http.android_pairing_http = self.transport

    def request(self, name, body=b'{}', headers=None, method='POST'):
        values = [('Content-Type', 'application/json'), ('X-Toto-Request', '1'),
                  ('Content-Length', str(len(body)))] if headers is None else headers
        connection = http.client.HTTPSConnection(*self.http.server_address, context=self.context, timeout=3)
        try:
            connection.putrequest(method, PREFIX + name)
            for key, value in values:
                connection.putheader(key, value)
            connection.endheaders(body)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_disabled_route_is_404_and_constructs_no_state(self):
        del self.http.android_pairing_http
        with patch('android_pairing_http.AndroidPairingAPI') as state:
            self.assertEqual(self.request('invite')[0], 404)
            state.assert_not_called()

    def test_real_pinned_tls_routing_with_synthetic_clocks(self):
        headers = [('Content-Type', 'application/json'), ('X-Toto-Request', '1'),
                   ('Content-Length', '2'), ('Authorization', OWNER)]
        code, invitation = self.request('invite', headers=headers)
        self.assertEqual(code, 200)
        self.assertNotIn('expires_ns', invitation)
        code, exchange = self.request('present', json.dumps({'challenge': invitation['challenge']}).encode())
        self.assertEqual(code, 200)
        self.now += 20_000_000
        data = dict(exchange, client_times=[6_000_000_000, 6_001_000_000], camera=False, imu=False)
        code, session = self.request('complete', json.dumps(data).encode())
        self.assertEqual(code, 200)
        body = json.dumps({'epoch': session['epoch']}).encode()
        headers[-2] = ('Content-Length', str(len(body)))
        headers[-1] = ('Authorization', 'Bearer ' + session['token'])
        code, status = self.request('status', body, headers)
        self.assertEqual(code, 200)
        self.assertFalse(status['capture_enabled'])

    def test_actual_plain_http_is_denied_before_body_read(self):
        plain = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        plain.authorization = OWNER.encode()
        plain.android_pairing_http = self.transport
        thread = threading.Thread(target=plain.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection(*plain.server_address, timeout=2)
        try:
            # No body is sent despite the announced length. This must not wait
            # for it or accept the credentials on an unencrypted connection.
            connection.putrequest('POST', PREFIX + 'invite')
            connection.putheader('Content-Length', '2')
            connection.putheader('Authorization', OWNER)
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
        finally:
            connection.close()
            plain.shutdown(); plain.server_close(); thread.join(2)
        self.assertIsNone(self.transport.api.coordinator.invitation)

    def test_duplicate_and_cross_origin_headers_rejected(self):
        base = [('Content-Type', 'application/json'), ('X-Toto-Request', '1'), ('Content-Length', '2')]
        for extra in ([('Authorization', OWNER), ('Authorization', OWNER)],
                      [('Content-Length', '2')], [('Content-Type', 'application/json')],
                      [('X-Toto-Request', '1')], [('Transfer-Encoding', 'chunked')],
                      [('Origin', 'https://elsewhere.invalid')]):
            with self.subTest(extra=extra):
                self.assertEqual(self.request('invite', headers=base + extra)[0], 400)
        self.assertIsNone(self.transport.api.coordinator.invitation)

    def test_framing_bounds_unknown_methods_and_missing_length(self):
        self.assertEqual(self.request('invite', headers=[])[0], 400)
        headers = [('Content-Type', 'application/json'), ('X-Toto-Request', '1'), ('Content-Length', str(MAX_BODY + 1))]
        self.assertEqual(self.request('invite', headers=headers)[0], 413)
        self.assertEqual(self.request('status', method='GET')[0], 405)
        self.assertEqual(self.request('observe')[0], 404)

    def test_busy_readers_reject_without_consuming_body(self):
        for _ in range(8):
            self.assertTrue(self.transport.readers.acquire(blocking=False))
        try:
            self.assertEqual(self.request('invite')[0], 429)
        finally:
            for _ in range(8):
                self.transport.readers.release()

    def test_trickled_body_has_absolute_deadline_and_releases_slot(self):
        connection = http.client.HTTPSConnection(*self.http.server_address, context=self.context, timeout=2)
        finished = threading.Event()
        writer = None
        try:
            with patch('android_pairing_http.BODY_TIMEOUT_S', .12):
                connection.putrequest('POST', PREFIX + 'invite')
                connection.putheader('Content-Type', 'application/json')
                connection.putheader('X-Toto-Request', '1')
                connection.putheader('Content-Length', '8000')
                connection.putheader('Authorization', OWNER)
                connection.endheaders(b'{')
                def trickle():
                    while not finished.wait(.02):
                        try:
                            connection.send(b' ')
                        except OSError:
                            return
                writer = threading.Thread(target=trickle, daemon=True)
                writer.start()
                start = time.monotonic()
                response = connection.getresponse()
                self.assertEqual(response.status, 400)
                response.read()
                self.assertLess(time.monotonic() - start, .9)
        finally:
            finished.set()
            if writer is not None:
                writer.join(1)
            connection.close()
        self.assertIsNone(self.transport.api.coordinator.invitation)
        for _ in range(8):
            self.assertTrue(self.transport.readers.acquire(blocking=False))
        for _ in range(8):
            self.transport.readers.release()


if __name__ == '__main__':
    unittest.main()
