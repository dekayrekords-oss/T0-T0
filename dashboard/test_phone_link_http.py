import json
import http.client
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from subprocess import run
from unittest.mock import patch

import server
from android_pairing_http import AndroidPairingHTTP
from android_expression_http import AndroidExpressionHTTP
from android_observation_http import AndroidObservationHTTP
from presentation_bridge import PresentationBridge
from phone_link_http import PhoneLinkHTTP, MAX_BODY, origins


OWNER = b"Basic owner-password"
AUTH = OWNER.decode()
ORIGIN = "https://127.0.0.1:8443"


class PhoneLinkTests(unittest.TestCase):
    def setUp(self):
        self.now = [1_000_000_000]
        self.pair = AndroidPairingHTTP(owner_authorization=OWNER, clock_ns=lambda: self.now[0])
        bridge = PresentationBridge(clock=lambda: self.now[0] / 1e9)
        self.expr = AndroidExpressionHTTP(owner_authorization=OWNER, pairing_api=self.pair.api, bridge=bridge)
        self.obs = AndroidObservationHTTP(owner_authorization=OWNER, pairing_api=self.pair.api)
        self.link = PhoneLinkHTTP(owner_authorization=OWNER, pairing=self.pair,
                                  allowed_origins=[ORIGIN], expression=self.expr,
                                  observation=self.obs)
    def call(self, path, body, auth=AUTH, origin=ORIGIN, secure=True):
        return self.link.dispatch("POST", path, auth, json.dumps(body).encode(),
                                  secure_transport=secure, origin=origin)
    def test_origin_configuration_and_fixed_dispatch(self):
        self.assertEqual(origins([ORIGIN]), frozenset([ORIGIN]))
        for value in ("http://127.0.0.1:8443", ORIGIN + "/x", ORIGIN + "?x=1", "https://user@127.0.0.1"):
            with self.assertRaises(ValueError): origins([value])
        self.assertEqual(self.call("/api/companion/phone-link/status", {}, auth="Bearer x").status, 401)
        self.assertEqual(self.call("/api/companion/phone-link/status", {}, origin="https://evil.test").status, 403)
        self.assertEqual(self.call("/api/companion/phone-link/status", {}, secure=False).status, 403)
        self.assertEqual(self.call("/api/companion/phone-link/status?x=1", {}).status, 404)
        self.assertEqual(self.call("/api/companion/phone-link/status", {}, auth=AUTH + " ").status, 401)
    def test_status_is_readonly_and_grant_requires_revision(self):
        before = self.call("/api/companion/phone-link/status", {}).data
        self.assertEqual(before["epoch"], None)
        self.assertEqual(self.call("/api/companion/phone-link/grant", {"epoch": 1, "approval_revision": 0}).status, 409)
        invite = self.call("/api/companion/phone-link/invite", {"camera": False, "imu": False})
        self.assertEqual(invite.status, 200)
        status = self.call("/api/companion/phone-link/status", {}).data
        self.assertEqual(status["epoch"], None)  # invitation alone is not a paired session
        self.assertEqual(status["motion_enabled"], False)
    def test_invite_routes_and_sensor_consent_are_separate(self):
        self.assertEqual(self.call("/api/companion/phone-link/invite", {"camera": False, "imu": False}).status, 200)
        self.assertEqual(self.call("/api/companion/phone-link/invite", {"camera": True, "imu": False}).status, 200)
        self.assertEqual(self.call("/api/companion/phone-link/invite", {"camera": False}).status, 400)
        self.assertEqual(self.call("/api/companion/phone-link/revoke-pairing", {}).status, 200)
        self.assertEqual(self.call("/api/companion/phone-link/revoke-pairing", {"x": 1}).status, 400)
    def test_body_bounds_duplicate_json_and_expression_absence(self):
        self.assertEqual(self.link.dispatch("POST", "/api/companion/phone-link/status", AUTH,
                                            b'{"x":1,"x":2}', secure_transport=True, origin=ORIGIN).status, 400)
        self.assertEqual(self.link.dispatch("POST", "/api/companion/phone-link/status", AUTH,
                                            b"x" * (MAX_BODY + 1), secure_transport=True, origin=ORIGIN).status, 413)
        noexpr = PhoneLinkHTTP(owner_authorization=OWNER, pairing=self.pair, allowed_origins=[ORIGIN])
        self.assertEqual(noexpr.dispatch("POST", "/api/companion/phone-link/status", AUTH, b"{}",
                                         secure_transport=True, origin=ORIGIN).status, 404)


class LoopbackTLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="toto-phone-link-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cert, key = Path(cls.tmp.name) / "cert.pem", Path(cls.tmp.name) / "key.pem"
        run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True)
        cls.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.origin = "https://127.0.0.1:%d" % cls.httpd.server_port
        cls.httpd.authorization = OWNER
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
        cls.httpd.tls = ctx
        cls.client_tls = ssl.create_default_context(cafile=str(cert))
        cls.client_tls.check_hostname = False  # Trust this generated fixture leaf only.
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True); cls.thread.start()
        def stop():
            cls.httpd.shutdown(); cls.thread.join(timeout=3)
        cls.addClassCleanup(stop)

    def setUp(self):
        self.now = [1_000_000_000]
        self.pair = AndroidPairingHTTP(owner_authorization=OWNER, clock_ns=lambda: self.now[0])
        self.expr = AndroidExpressionHTTP(owner_authorization=OWNER, pairing_api=self.pair.api,
            bridge=PresentationBridge(clock=lambda: self.now[0]/1e9))
        self.obs = AndroidObservationHTTP(owner_authorization=OWNER, pairing_api=self.pair.api)
        self.pair._observation_bind, self.pair._observation_clear = self.obs.bind_pairing, self.obs.clear
        self.httpd.android_pairing_http, self.httpd.android_expression_http = self.pair, self.expr
        self.httpd.android_observation_http = self.obs
        self.httpd.phone_link_http = PhoneLinkHTTP(owner_authorization=OWNER, pairing=self.pair,
            expression=self.expr, observation=self.obs, allowed_origins=[self.origin])

    def headers(self, body=b'{}', native=False, auth=AUTH):
        result = [('Authorization', auth), ('Content-Type', 'application/json'),
                  ('X-Toto-Request', '1'), ('Content-Length', str(len(body)))]
        return result if native else result + [('Origin', self.origin)]

    def wire(self, path='/api/companion/phone-link/status', body=b'{}', headers=None, method='POST'):
        conn = http.client.HTTPSConnection(*self.httpd.server_address, context=self.client_tls, timeout=4)
        try:
            conn.putrequest(method, path)
            for key, value in self.headers(body) if headers is None else headers:
                conn.putheader(key, value)
            conn.endheaders(body)
            response = conn.getresponse(); raw = response.read()
            return response.status, dict(response.getheaders()), raw
        finally:
            conn.close()

    def call(self, name, data):
        code, headers, raw = self.wire('/api/companion/phone-link/' + name, json.dumps(data).encode())
        self.assertEqual(code, 200, raw)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        return json.loads(raw)

    def native(self, name, data, auth=''):
        body = json.dumps(data).encode()
        code, _, raw = self.wire('/api/android/' + name, body, self.headers(body, native=True, auth=auth))
        self.assertEqual(code, 200, raw)
        return json.loads(raw)

    def paired(self, sensors=False):
        invitation = self.call('invite', {'camera': sensors, 'imu': sensors})
        pre = self.native('present', {'challenge': invitation['challenge']})
        self.now[0] += 20_000_000
        result = self.native('complete', dict(exchange_id=pre['exchange_id'], challenge=pre['challenge'],
            client_times=[self.now[0]-20_000_000, self.now[0]-19_000_000], camera=False, imu=False))
        if sensors:
            result = dict(result, **self.native('observation-begin', dict(epoch=result['epoch'], camera=True, imu=True),
                'Bearer ' + result['token']))
        return result

    def test_header_boundary_real_tls(self):
        base = self.headers()
        cases = []
        for key in ('Origin', 'Authorization', 'Content-Length', 'Content-Type', 'X-Toto-Request'):
            cases.append(([item for item in base if item[0] != key], 400))
            cases.append((base + [next(item for item in base if item[0] == key)], 400))
        for key, value, expected in (('Origin','https://evil.test',403), ('Authorization','Basic wrong',401),
                ('Origin','null',403), ('Origin',self.origin+'/',403), ('Content-Type','text/plain',400),
                ('X-Toto-Request','phone-expression-owner',400), ('Content-Length','-1',400),
                ('Content-Length','00002',400), ('Content-Length','4097',413), ('Content-Length','0',413)):
            cases.append(([(k, value if k == key else v) for k,v in base], expected))
        cases.append((base + [('Transfer-Encoding','chunked')],400))
        for headers, expected in cases:
            with self.subTest(headers=headers):
                code, reply, raw = self.wire(headers=headers)
                self.assertEqual(code, expected)
                self.assertEqual(reply['Cache-Control'], 'no-store')
                self.assertNotIn('Access-Control-Allow-Origin', reply)
                self.assertNotIn(b'owner-password', raw)
        self.assertIsNone(self.call('status', {})['epoch'])

    def test_default_origin_shared_with_general_dashboard_and_host_not_trusted(self):
        with patch.dict('os.environ', {}, clear=True):
            defaults = server.dashboard_allowed_origins()
        self.assertEqual(defaults, frozenset(('https://192.0.2.19:8443','https://toto.local:8443')))
        self.httpd.allowed_origins = defaults
        self.addCleanup(delattr, self.httpd, 'allowed_origins')
        self.httpd.phone_link_http.origins = defaults
        for origin in defaults:
            headers = [(k, origin if k == 'Origin' else v) for k,v in self.headers()]
            self.assertEqual(self.wire(headers=headers)[0], 200)
            # Generic POST passes origin gate, then rejects this unknown route.
            self.assertEqual(self.wire('/api/not-a-route', headers=headers)[0], 404)
        self.assertEqual(self.wire(headers=self.headers()+[('Host','192.0.2.19:8443')])[0], 403)

    def test_disabled_and_exact_path_method_static_auth(self):
        for path in ('/api/companion/phone-link/status?x=1','/api/companion/phone-link/status/','/api/companion/phone-link/nope'):
            self.assertEqual(self.wire(path)[0], 404)
        self.assertEqual(self.wire(method='GET')[0], 405)
        for path in ('/phone-link.js','/'):
            self.assertEqual(self.wire(path, headers=[], method='GET')[0], 401)
            self.assertEqual(self.wire(path, method='GET')[0], 200)
        saved = self.httpd.phone_link_http; del self.httpd.phone_link_http
        try: self.assertEqual(self.wire()[0], 404)
        finally: self.httpd.phone_link_http = saved

    def test_native_origin_policy_unchanged(self):
        for path in ('/api/android/expression-status','/api/android/invite','/api/android/observation-invite'):
            self.assertEqual(self.wire(path)[0], 400)

    def test_bounded_json_and_body_deadline(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'[]', b'null', b'\xff', b'{'):
            self.assertEqual(self.wire(body=raw)[0],400)
        # Actual server body deadline returns a framed rejection, not merely a socket error.
        self.assertEqual(self.wire(body=b'{', headers=self.headers(b'{}'))[0],400)

    def test_pair_grant_revision_and_observation_revoke_separation(self):
        result = self.paired(sensors=True); token, epoch = result['token'], result['epoch']
        before = self.pair.api.status(token,epoch)
        first = self.call('status',{}); self.now[0] += 250_000_000
        second = self.call('status',{})
        self.assertEqual(second['approval_revision'],first['approval_revision'])
        self.assertLess(second['lease_remaining_ms'],first['lease_remaining_ms'])
        self.assertNotIn(token,json.dumps(second)); self.assertNotIn('Basic',json.dumps(second))
        approval = dict(epoch=epoch,approval_revision=second['approval_revision'])
        self.assertTrue(self.call('grant',approval)['granted'])
        self.assertEqual(self.wire('/api/companion/phone-link/grant',json.dumps(approval).encode())[0],409)
        self.native('expression-begin',{'epoch':epoch},'Bearer '+token)
        self.assertTrue(self.call('status',{})['begun'])
        self.assertTrue(self.call('revoke',{})['revoked'])
        after = self.pair.api.status(token,epoch)
        self.assertTrue(before['camera_consent'] and before['imu_consent'])
        self.assertEqual((before['camera_consent'],before['imu_consent']),
            (after['camera_consent'],after['imu_consent']))
        self.assertEqual(after['epoch'],epoch)
        self.assertFalse(self.call('status',{})['granted'])
        self.call('revoke-pairing',{})
        self.assertIsNone(self.call('status',{})['epoch'])

    def test_same_epoch_replacement_rejects_prior_snapshot(self):
        first = self.paired(); snapshot = self.call('status',{})
        second = self.paired()
        self.assertEqual(first['epoch'],second['epoch'])
        approval = dict(epoch=first['epoch'],approval_revision=snapshot['approval_revision'])
        self.assertEqual(self.wire('/api/companion/phone-link/grant',json.dumps(approval).encode())[0],409)
        self.assertFalse(self.call('status',{})['granted'])
        fresh = self.call('status',{})
        self.call('grant',dict(epoch=second['epoch'],approval_revision=fresh['approval_revision']))
        self.now[0] += 31_000_000_000
        expired = self.call('status',{})
        self.assertIsNone(expired['epoch']); self.assertFalse(expired['granted'])


if __name__ == "__main__":
    unittest.main()
