import base64
import copy
import http.client
from http.server import ThreadingHTTPServer
import json
import threading
import time
from types import SimpleNamespace
import unittest
import server

BOOT = '973170ac-fdd6-45b9-aec0-d9f3111f596f'


def tilt_sample(**changes):
    data = dict(schema='toto-kinect-tilt-v1', observed_at_unix=time.time()-.1,
                boot_id=BOOT, camera_serial=server.kinect_tilt_status.SERIAL,
                sample_id=1, valid=True, error=None, angle_deg=3.5,
                angle_reference_unqualified=True, status=0, status_name='stopped',
                at_limit=False, raw10=[0]*8+[7, 0], read_only=True,
                geometry_usable=False, navigation_valid=False, motion_authorized=False)
    data.update(changes)
    return SimpleNamespace(data=json.dumps(data))

class Tests(unittest.TestCase):
    def setUp(self):
        with server.LOCK:
            self.previous_map=server.MAP
            self.previous_state=copy.deepcopy(server.STATE)
            self.previous_jpegs=dict(server.JPEGS)
            self.previous_tilt = server.KINECT_TILT
            self.previous_house_health = server.HOUSE_HEALTH
            server.HOUSE_HEALTH = None
            server.KINECT_TILT = server.kinect_tilt_status.TiltStatus(BOOT)

    def tearDown(self):
        with server.LOCK:
            server.MAP=self.previous_map
            server.STATE.clear();server.STATE.update(self.previous_state)
            server.JPEGS.clear();server.JPEGS.update(self.previous_jpegs)
            server.KINECT_TILT = self.previous_tilt
            server.HOUSE_HEALTH = self.previous_house_health

    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.auth = 'Basic ' + base64.b64encode(b'robot:test-password').decode()
        cls.http.authorization = cls.auth.encode()
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def request(self, path, auth=True, method='GET'):
        connection = http.client.HTTPConnection(*self.http.server_address)
        connection.request(method, path, headers={'Authorization': self.auth} if auth else {})
        response = connection.getresponse()
        result = response.status, response.read()
        connection.close()
        return result

    def test_all_get_routes_require_auth(self):
        for path in ['/', '/api/state', '/api/map', '/mapping.js', '/rgb.jpg', '/depth.jpg', '/app.js', '/binary_voice.js']:
            self.assertEqual(self.request(path, False)[0], 401)

    def test_house_health_default_off_and_authenticated_snapshot_only(self):
        from house_health_context import HealthContext
        from house_monitor import HouseholdMonitor
        self.assertNotIn('house_health', json.loads(self.request('/api/state')[1]))
        now = time.monotonic_ns()
        context = HealthContext(HouseholdMonitor({'brain': 'container'}))
        context.observe(dict(name='brain', status='healthy', reason='native_healthy', observed_ns=now), now)
        server.set_house_health(context)
        self.assertEqual(self.request('/api/state',False)[0],401)
        data = json.loads(self.request('/api/state')[1])
        self.assertEqual(data['house_health']['targets']['brain']['status'], 'healthy')
        facts = server.companion_context()
        self.assertEqual(facts['house_health']['targets']['brain']['status'], 'healthy')
        self.assertFalse(facts['motion_enabled']); self.assertFalse(facts['navigation_enabled'])
        server.set_house_health(None)
        self.assertNotIn('house_health', server.snapshot())

    def test_house_health_injection_rejects_callable_or_untrusted_provider(self):
        for value in (lambda: {'healthy': True}, {}, object()):
            with self.assertRaises(ValueError): server.set_house_health(value)

    def test_hardware_health_rejects_raw_provider_fields(self):
        facts = server.hardware_context.build({'house_health': {'healthy': True, 'token': 'SECRET'}})
        self.assertNotIn('house_health', facts)
        self.assertNotIn('SECRET', json.dumps(facts))

    def test_assets(self):
        for path in ['/', '/app.js', '/mapping.js', '/phone-link.js', '/style.css', '/binary_voice.js']:
            self.assertEqual(self.request(path)[0], 200)

    def test_phone_link_is_collapsed_details_with_explicit_default_off_controls(self):
        from html.parser import HTMLParser
        class Tags(HTMLParser):
            def __init__(self):
                super().__init__(); self.elements = {}; self.scripts = []
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if 'id' in attrs: self.elements[attrs['id']] = (tag, attrs)
                if tag == 'script': self.scripts.append(attrs.get('src'))
        tags = Tags(); tags.feed(self.request('/')[1].decode())
        kind, attrs = tags.elements['phone-link']
        self.assertEqual(kind, 'details'); self.assertNotIn('open',attrs)
        self.assertEqual(tags.elements['phone-link-heading'][0], 'summary')
        self.assertIn('/phone-link.js',tags.scripts)
        for name in ('camera','imu'):
            kind, attrs = tags.elements['phone-'+name]
            self.assertEqual((kind,attrs['type']),('input','checkbox'))
            self.assertNotIn('checked',attrs)
        self.assertIn('disabled',tags.elements['phone-approve'][1])
        self.assertNotIn('hidden',tags.elements['phone-refresh'][1])

    def test_binary_voice_asset_precedes_companion_and_is_data_only(self):
        html = self.request('/')[1].decode()
        self.assertLess(html.index('src="/binary_voice.js"'), html.index('src="/companion.js"'))
        source = self.request('/binary_voice.js')[1].decode()
        self.assertIn('getPattern', source)
        self.assertNotIn('fetch(', source)
        self.assertNotIn('AudioContext(', source)

    def test_served_page_uses_single_built_tilt_renderer(self):
        html = self.request('/')[1].decode()
        self.assertIn('id="kinect-tilt-status"', html)
        self.assertIn('src="/app.js"', html)
        self.assertNotIn('src="/live_view.js"', html)
        bundle = self.request('/app.js')[1].decode()
        source = (server.ROOT/'live_view.js').read_text()
        simulator = (server.ROOT/'simulator.js').read_text()
        self.assertEqual(bundle, source+'\n'+simulator)
        self.assertEqual(bundle.count('function kinectTiltPreview(){'), 1)
        self.assertIn('tiltStateObservedAt=null', bundle)

    def test_map_metadata(self):
        now=time.monotonic();wall=time.time()
        with server.LOCK:
            server.STATE['mapping']=dict(received=now,result=dict(session='test',phase='mapping'))
            server.MAP = dict(received=now,observation_time_s=wall,session_started_at_s=wall-.1,
                              width=2,height=1,resolution=.05,cells=[-1,100],session='test',
                              frame_id='toto_map',origin_x=0.,origin_y=0.,origin_yaw=0.)
        status, body = self.request('/api/map')
        self.assertEqual(status, 200)
        data=json.loads(body);self.assertNotIn('received',data)
        self.assertEqual(data['cells'],[-1,100]);self.assertIn('age_s',data)
        self.assertEqual(data['frame_id'],'toto_map');self.assertEqual(data['origin_yaw'],0.)
        self.assertEqual(data['observation_time_s'],wall)

    def test_map_route_does_not_refresh_old_source(self):
        now=time.monotonic();wall=time.time()
        with server.LOCK:
            server.STATE['mapping']=dict(received=now,result=dict(session='test',phase='mapping'))
            server.MAP=dict(received=now,observation_time_s=wall-4.,session='test')
        self.assertEqual(self.request('/api/map'),(200,b'null'))

    def test_map_route_requires_current_matching_mapping_session(self):
        now=time.monotonic();wall=time.time()
        with server.LOCK:
            server.MAP=dict(received=now,observation_time_s=wall,session='test')
        for mapping in (None,dict(received=now,result=dict(session='old',phase='mapping')),
                        dict(received=now,result=dict(session='test',phase='halted')),
                        dict(received=now-2,result=dict(session='test',phase='mapping'))):
            with server.LOCK:server.STATE['mapping']=mapping
            with self.subTest(mapping=mapping):self.assertEqual(self.request('/api/map'),(200,b'null'))

    def test_no_command_or_file_routes(self):
        for path in ['/cmd_vel', '/tilt', '/../secrets/password']:
            self.assertEqual(self.request(path)[0], 404)
        self.assertEqual(self.request('/api/state', method='POST')[0], 403)

    def test_freshness(self):
        with server.LOCK:
            server.STATE['rgb'] = {'received': time.monotonic()-10}
            server.JPEGS['rgb'] = b'test'
        self.assertEqual(self.request('/rgb.jpg')[0], 503)
        data = json.loads(self.request('/api/state')[1])
        self.assertGreater(data['rgb']['age_s'], 9)
        self.assertNotIn('received', data['rgb'])
        with server.LOCK:
            server.STATE['rgb']['received'] = time.monotonic()
        self.assertEqual(self.request('/rgb.jpg'), (200, b'test'))

    def tilt_state(self):
        status, body = self.request('/api/state')
        self.assertEqual(status, 200)
        return json.loads(body)['kinect_tilt']

    def assert_tilt_unknown(self):
        data = self.tilt_state()
        self.assertIs(data['fresh'], False)
        self.assertIs(data['valid'], False)
        self.assertIsNone(data['angle_deg'])
        for key in ('geometry_usable', 'navigation_valid', 'motion_authorized',
                    'source_binding_verified'):
            self.assertIs(data[key], False)
        self.assertIsNone(data['body_pitch_deg'])
        self.assertIsNone(data['base_from_optical'])

    def test_tilt_callback_to_authenticated_state_is_display_only(self):
        self.assert_tilt_unknown()
        server.receive_kinect_tilt(tilt_sample())
        data = self.tilt_state()
        self.assertIs(data['fresh'], True)
        self.assertEqual(data['angle_deg'], 3.5)
        self.assertEqual(data['status_name'], 'stopped')
        self.assertIs(data['read_only'], True)
        self.assertIs(data['angle_reference_unqualified'], True)
        for key in ('geometry_usable', 'navigation_valid', 'motion_authorized',
                    'source_binding_verified'):
            self.assertIs(data[key], False)
        for private in ('raw10', 'boot_id', 'camera_serial', 'received_wall',
                        'received_monotonic', 'accel_counts'):
            self.assertNotIn(private, data)
        self.assertEqual(self.request('/api/state', auth=False)[0], 401)

    def test_tilt_bad_read_or_replay_erases_prior_angle(self):
        for bad in (SimpleNamespace(data='not JSON'), SimpleNamespace(),
                    tilt_sample(valid=False), tilt_sample(error='read_failed'),
                    tilt_sample(boot_id='other-boot'),
                    tilt_sample(sample_id=1)):
            with self.subTest(bad=bad):
                server.KINECT_TILT = server.kinect_tilt_status.TiltStatus(BOOT)
                server.receive_kinect_tilt(tilt_sample())
                self.assertIs(self.tilt_state()['fresh'], True)
                server.receive_kinect_tilt(bad)
                self.assert_tilt_unknown()

    def test_tilt_state_expires_without_new_read(self):
        server.receive_kinect_tilt(tilt_sample())
        with server.LOCK:
            server.KINECT_TILT.sample['received_monotonic'] -= 3.
        self.assert_tilt_unknown()

    def test_tilt_missing_host_identity_cannot_display(self):
        with server.LOCK:
            server.KINECT_TILT = server.kinect_tilt_status.TiltStatus(None)
        server.receive_kinect_tilt(tilt_sample())
        self.assert_tilt_unknown()

if __name__ == '__main__':
    unittest.main()
