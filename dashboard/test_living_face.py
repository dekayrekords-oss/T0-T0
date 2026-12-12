import base64
import hashlib
import http.client
from http.server import ThreadingHTTPServer
import json
import math
import re
import threading
import unittest
from pathlib import Path

import living_face_telemetry as lft
import server

ROOT = Path(__file__).resolve().parent
FACE_SHA256 = 'd177a1a0c4e84e3e864a3bfdc259d7543572fc33f77f4fbf6bd0a568134fe37c'
FACE_IDS = ['nyx', 'noctiluca', 'mizu', 'kibo', 'pip', 'vela', 'momo']


def odom(age=0.2, **result):
    base = dict(session='s1', phase='moving', valid_for_test=True, x_m=0.1, y_m=0.0, yaw_rad=0.2)
    base.update(result)
    return {'age_s': age, 'result': base}


def imu(fresh=True, roll=5.0, pitch=-2.0, accel=True):
    return {'fresh': fresh, 'sample': {'sensors': {'accelerometer': accel, 'gyroscope': True},
                                       'attitude_deg': {'roll': roll, 'pitch': pitch, 'yaw': 0}}}


class Telemetry(unittest.TestCase):
    def test_fresh_pose_and_attitude(self):
        t = lft.build({'odometry_preview': odom(), 'imu': imu()})
        self.assertEqual(t['pose']['x_m'], 0.1)
        self.assertAlmostEqual(t['attitude']['roll_rad'], math.radians(5))
        self.assertIsNone(t['bumper']); self.assertIsNone(t['lift'])
        self.assertTrue(t['display_only'])

    def test_stale_invalid_or_missing_data_is_none_not_guessed(self):
        for snap in ({}, None, {'odometry_preview': odom(age=3)}, {'odometry_preview': odom(valid_for_test=False)},
                     {'odometry_preview': odom(x_m=float('nan'))}, {'odometry_preview': {'age_s': True, 'result': {}}}):
            self.assertIsNone(lft.build(snap)['pose'], snap)
        for i in (imu(fresh=False), imu(accel=False), imu(roll=None), {'fresh': True, 'sample': None}):
            self.assertIsNone(lft.build({'imu': i})['attitude'])

    def test_prefers_valid_continuous_pose(self):
        snap = {'odometry_preview': odom(continuous=dict(valid_for_test=True, x_m=2.0, y_m=1.0, yaw_rad=0.0))}
        self.assertEqual(lft.build(snap)['pose']['source'], 'continuous')
        self.assertEqual(lft.build(snap)['pose']['x_m'], 2.0)

    def test_output_is_strict_json(self):
        json.dumps(lft.build({'odometry_preview': odom(), 'imu': imu()}), allow_nan=False)

    def test_fresh_and_stale_living_face_directive(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            dp = Path(tmp) / 'directive.json'
            self.assertIsNone(lft.build({}, directive_path=str(dp), now=1000.0)['directive'])
            dp.write_text(json.dumps({
                'seq': 7, 'mood': 'blissful', 'action': 'pet', 'intensity': 0.9,
                'reason': 'head pat', 'expires_at': 1005.0, 'gaze_x': 0.25, 'gaze_y': -0.1,
            }))
            got = lft.build({}, directive_path=str(dp), now=1001.0)['directive']
            self.assertEqual(got['seq'], 7)
            self.assertEqual(got['action'], 'pet')
            self.assertEqual(got['mood'], 'blissful')
            self.assertIsNone(lft.build({}, directive_path=str(dp), now=1006.0)['directive'])


class Files(unittest.TestCase):
    def test_face_is_the_published_file_byte_exact(self):
        self.assertEqual(hashlib.sha256((ROOT / 'living-face.html').read_bytes()).hexdigest(), FACE_SHA256)

    def test_csp_hashes_match_the_inline_blocks(self):
        html = (ROOT / 'living-face.html').read_bytes()
        for tag in (b'script', b'style'):
            blocks = re.findall(rb'<' + tag + rb'[^>]*>(.*?)</' + tag + rb'>', html, re.S)
            self.assertEqual(len(blocks), 1)
            digest = base64.b64encode(hashlib.sha256(blocks[0]).digest()).decode()
            self.assertIn("'sha256-%s'" % digest, server.LIVING_FACE_CSP)
        self.assertIn("img-src data:", server.LIVING_FACE_CSP)
        self.assertIn("connect-src 'none'", server.LIVING_FACE_CSP)
        self.assertIn("frame-ancestors 'self'", server.LIVING_FACE_CSP)

    def test_bridge_only_reads_and_never_commands(self):
        source = (ROOT / 'living-face-bridge.js').read_text()
        self.assertEqual(sorted(set(re.findall(r"get\('(/[^']+)'\)", source))),
                         ['/api/companion/character', '/api/living-face'])
        self.assertEqual(source.count('fetch('), 1)
        for forbidden in ('POST', 'method', 'XMLHttpRequest', 'WebSocket', 'sendBeacon', '/api/manual', 'cmd_vel',
                          'motor', 'drive('):
            self.assertNotIn(forbidden, source.replace('no POSTs', '').replace('no commands', ''))

    def test_picker_offers_every_face_and_taking_turns_with_nyx_default(self):
        host = (ROOT / 'living-face-host.html').read_text()
        options = re.findall(r'<option value="([a-z]+)"', host)
        self.assertEqual(options, FACE_IDS + ['turns'])
        self.assertIn('<option value="nyx" selected="">', host)
        bridge = (ROOT / 'living-face-bridge.js').read_text()
        self.assertIn("const IDS = [%s];" % ', '.join("'%s'" % i for i in FACE_IDS), bridge)
        self.assertIn("const TURN_SECONDS = 40;", bridge)
        self.assertIn("call('cycle', [choice.cycle])", bridge)
        face = (ROOT / 'living-face.html').read_text()
        for i in FACE_IDS:
            self.assertIn("'%s'" % i, face)
        self.assertEqual(len(re.findall(r"type:\s*'(?:mood|act)'", face)), 140)

    def test_lumen_is_kept_and_living_face_is_linked(self):
        html = (ROOT / 'index.html').read_text()
        self.assertIn('id="lumen-face"', html)
        self.assertIn('href="/living-face"', html)
        self.assertIn('src="/living-face.html?ch=nyx"', (ROOT / 'living-face-host.html').read_text())


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.auth = 'Basic ' + base64.b64encode(b'robot:test-password').decode()
        cls.http.authorization = cls.auth.encode()
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close()

    def get(self, path, auth=True):
        c = http.client.HTTPConnection(*self.http.server_address)
        c.request('GET', path, headers={'Authorization': self.auth} if auth else {})
        r = c.getresponse(); body = r.read(); csp = r.getheader('Content-Security-Policy'); c.close()
        return r.status, body, csp

    def test_routes_require_auth(self):
        for path in ('/living-face', '/living-face.html', '/living-face-bridge.js', '/api/living-face'):
            self.assertEqual(self.get(path, False)[0], 401, path)

    def test_face_served_byte_exact_with_its_own_csp(self):
        status, body, csp = self.get('/living-face.html?ch=toto')
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(body).hexdigest(), FACE_SHA256)
        self.assertEqual(csp, server.LIVING_FACE_CSP)
        self.assertIn("frame-ancestors 'none'", self.get('/living-face')[2])

    def test_telemetry_endpoint(self):
        status, body, _ = self.get('/api/living-face')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['schema'], lft.SCHEMA)


if __name__ == '__main__':
    unittest.main()
