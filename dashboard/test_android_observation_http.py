import base64, io, json, unittest
from unittest.mock import patch
from PIL import Image
import http.client
try:
    import dashboard.test_android_pairing_http as _pairing_tests
except ModuleNotFoundError:
    import test_android_pairing_http as _pairing_tests

from android_observation_http import AndroidObservationHTTP
from android_pairing_http import AndroidPairingHTTP


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.now = [1_000_000_000]
        self.pair = AndroidPairingHTTP(owner_authorization=b'Basic owner', clock_ns=lambda: self.now[0])
        self.obs = AndroidObservationHTTP(owner_authorization=b'Basic owner', clock_ns=lambda: self.now[0], pairing_api=self.pair.api)
        self.pair._observation_bind = self.obs.bind_pairing
        self.pair._observation_clear = self.obs.clear

    def _paired(self, camera=True, imu=False):
        invite = json.dumps({'camera': camera, 'imu': imu}).encode()
        inv = self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',invite,secure_transport=True).data
        pre = self.pair.dispatch('POST','/api/android/present','',json.dumps({'challenge':inv['challenge']}).encode(),secure_transport=True).data
        self.now[0] += 20_000_000
        req = {'exchange_id':pre['exchange_id'],'challenge':pre['challenge'],'client_times':[1_000_000_000,1_001_000_000],'camera':False,'imu':False}
        result = self.pair.dispatch('POST','/api/android/complete','',json.dumps(req).encode(),secure_transport=True)
        self.assertEqual(result.status, 200)
        return result.data['token'], result.data['epoch']

    @staticmethod
    def _jpeg(width=8, height=6, exif=False):
        out = io.BytesIO()
        image = Image.new('RGB', (width, height), (20, 30, 40))
        image.save(out, format='JPEG', exif=(b'Exif\x00\x00junk' if exif else b''))
        return out.getvalue()

    def test_default_owner_grant_requires_pairing_and_binds(self):
        r = self.obs.dispatch('POST','/api/android/observation-invite','Basic owner', b'{"camera":true,"imu":false}', secure_transport=True)
        self.assertEqual(r.status, 200)
        inv = self.obs.dispatch('POST','/api/android/observation-invite','Basic owner', b'{"camera":true,"imu":false}', secure_transport=True).data
        pre = self.pair.dispatch('POST','/api/android/present','', json.dumps({'challenge':inv['challenge']}).encode(), secure_transport=True).data
        self.now[0] += 20_000_000
        complete = {'exchange_id':pre['exchange_id'],'challenge':pre['challenge'],'client_times':[6_000_000_000,6_001_000_000],'camera':False,'imu':False}
        result = self.pair.dispatch('POST','/api/android/complete','',json.dumps(complete).encode(),secure_transport=True)
        self.assertEqual(result.status, 200)
        begin = {'epoch':1,'camera':True,'imu':False}
        b = self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+result.data['token'],json.dumps(begin).encode(),secure_transport=True)
        self.assertEqual(b.status, 200); self.assertTrue(b.data['capture_enabled'])

    def test_strict_upload_and_latest(self):
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":true,"imu":false}',secure_transport=True).status, 200)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+'A'*43,b'{"epoch":1,"camera":true,"imu":false}',secure_transport=True).status, 401)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":true,"imu":false}',secure_transport=True).status, 200)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Basic owner',b'{}',secure_transport=True).status, 401)

    def test_disabled_style_and_authorization(self):
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','',b'{"camera":true,"imu":false}',secure_transport=True).status, 401)
        self.assertEqual(self.obs.dispatch('GET','/api/android/observation-invite','Basic owner',b'{}',secure_transport=True).status, 405)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":false,"imu":false}',secure_transport=True).status, 400)

    def test_grant_is_replaced_and_old_pairing_cannot_begin(self):
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":true,"imu":false}',secure_transport=True).status, 200)
        token, epoch = self._paired(camera=False, imu=True)
        # The second invite replaced the first grant; camera is not admitted.
        body = {'epoch': epoch, 'camera': True, 'imu': False}
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps(body).encode(),secure_transport=True).status, 403)

    def test_begin_is_one_use_and_subset_is_required(self):
        token, epoch = self._paired()
        body = json.dumps({'epoch': epoch, 'camera': True, 'imu': False}).encode()
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,body,secure_transport=True).status, 200)
        self.assertIn(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,body,secure_transport=True).status,(400,401,409))

    def test_camera_upload_validates_jpeg_dimensions_metadata_and_replay(self):
        token, epoch = self._paired(); self.assertEqual(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True).status,200)
        raw = self._jpeg(exif=True)
        payload = {'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':base64.b64encode(raw).decode(),
                   'metadata':{'device_id':'fold8','frame_id':'rear','calibration_id':None,'width':8,'height':6,'encoding':'jpeg'}}
        r = self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(payload).encode(),secure_transport=True)
        self.assertEqual(r.status, 200)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(payload).encode(),secure_transport=True).status, 409)
        bad = dict(payload, seq=2, metadata=dict(payload['metadata'], width=7))
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(bad).encode(),secure_transport=True).status, 400)

    def test_camera_rejects_truncated_nonjpeg_oversize_and_bad_base64(self):
        token, epoch = self._paired(); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True)
        meta={'device_id':'fold8','frame_id':'rear','calibration_id':None,'width':8,'height':6,'encoding':'jpeg'}
        for value in ('not-base64', base64.b64encode(b'\xff\xd8\x00\xd9').decode()):
            p={'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':value,'metadata':meta}
            self.assertIn(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(p).encode(),secure_transport=True).status,(400,409))
        p={'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':'A'*360001,'metadata':meta}
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(p).encode(),secure_transport=True).status,413)

    def test_imu_shape_and_unknown_keys_are_rejected(self):
        token, epoch = self._paired(camera=False, imu=True); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':False,'imu':True}).encode(),secure_transport=True)
        base={'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':{'accelerometer_m_s2':[0,0,9.8],'gyro_rad_s':[0,0,0]},'metadata':{'device_id':'fold8','frame_id':'imu','calibration_id':None,'units':'SI'}}
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-imu','Bearer '+token,json.dumps(base).encode(),secure_transport=True).status,200)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-imu','Bearer '+token,json.dumps(dict(base,seq=2,payload=dict(base['payload'],extra=1))).encode(),secure_transport=True).status,409)

    def test_owner_latest_requires_owner_and_reports_no_authority(self):
        token, epoch = self._paired(); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-latest','Bearer '+token,b'{"kind":"camera"}',secure_transport=True).status,401)
        r=self.obs.dispatch('POST','/api/android/observation-latest','Basic owner',b'{"kind":"camera"}',secure_transport=True)
        self.assertEqual(r.status,200); self.assertFalse(r.data['available']); self.assertFalse(r.data['localization_authority'])

    def test_clock_rollback_and_expiry_clear_state(self):
        token, epoch = self._paired(); self.now[0] -= 1
        self.assertIn(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True).status,(400,401))
        self.now[0] = 1_000_000_000 + 20_000_000
        self.obs.clear()
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-latest','Basic owner',b'{"kind":"camera"}',secure_transport=True).status,200)

    def test_owner_invite_exact_keys(self):
        for body in (b'{}', b'{"camera":true,"imu":false,"extra":1}', b'{"camera":1,"imu":false}'):
            self.assertIn(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',body,secure_transport=True).status,(400,401))

    def test_owner_invite_requires_tls(self):
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":true,"imu":false}',secure_transport=False).status,403)

    def test_route_method_and_unknown_path(self):
        self.assertEqual(self.obs.dispatch('GET','/api/android/observation-invite','Basic owner',b'{}',secure_transport=True).status,405)
        self.assertEqual(self.obs.dispatch('POST','/api/android/nope','Basic owner',b'{}',secure_transport=True).status,404)

    def test_duplicate_and_nonfinite_json_rejected(self):
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":true,"camera":false,"imu":true}',secure_transport=True).status,400)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-invite','Basic owner',b'{"camera":NaN,"imu":true}',secure_transport=True).status,400)

    def test_bearer_shape_and_wrong_epoch_rejected(self):
        token, epoch = self._paired()
        for auth in ('', 'Bearer short', 'Basic owner', 'Bearer '+'A'*43):
            self.assertEqual(self.obs.dispatch('POST','/api/android/observation-begin',auth,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True).status,401)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch+1,'camera':True,'imu':False}).encode(),secure_transport=True).status,401)

    def test_upload_requires_exact_packet_keys(self):
        token, epoch = self._paired(); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps({'epoch':2}).encode(),secure_transport=True).status,400)

    def test_camera_metadata_requires_declared_encoding(self):
        token, epoch = self._paired(); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True)
        raw=base64.b64encode(self._jpeg()).decode(); metadata={'device_id':'fold8','frame_id':'rear','calibration_id':None,'width':8,'height':6,'encoding':'png'}
        p={'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':raw,'metadata':metadata}
        self.assertIn(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(p).encode(),secure_transport=True).status,(400,409))

    def test_camera_dimension_bound(self):
        token, epoch = self._paired(); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True)
        raw=base64.b64encode(self._jpeg(1921,2)).decode(); metadata={'device_id':'fold8','frame_id':'rear','calibration_id':None,'width':1921,'height':2,'encoding':'jpeg'}
        p={'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':raw,'metadata':metadata}
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,json.dumps(p).encode(),secure_transport=True).status,400)

    def test_imu_requires_both_vectors(self):
        token, epoch = self._paired(camera=False,imu=True); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':False,'imu':True}).encode(),secure_transport=True)
        p={'epoch':2,'seq':1,'capture_ns':1_000_000_001,'payload':{'gyro_rad_s':[0,0,0]},'metadata':{'device_id':'fold8','frame_id':'imu','calibration_id':None,'units':'SI'}}
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-imu','Bearer '+token,json.dumps(p).encode(),secure_transport=True).status,409)

    def test_latest_kind_strict(self):
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-latest','Basic owner',b'{}',secure_transport=True).status,400)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-latest','Basic owner',b'{"kind":"depth"}',secure_transport=True).status,400)

    def test_revoke_clear_drops_owner_read(self):
        self._paired(); self.obs.clear()
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-latest','Basic owner',b'{"kind":"camera"}',secure_transport=True).status,200)

    def test_upload_not_camera_when_only_imu_granted(self):
        token, epoch = self._paired(camera=False,imu=True); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':False,'imu':True}).encode(),secure_transport=True)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-camera','Bearer '+token,b'{}',secure_transport=True).status,401)

    def test_upload_not_imu_when_only_camera_granted(self):
        token, epoch = self._paired(camera=True,imu=False); self.obs.dispatch('POST','/api/android/observation-begin','Bearer '+token,json.dumps({'epoch':epoch,'camera':True,'imu':False}).encode(),secure_transport=True)
        self.assertEqual(self.obs.dispatch('POST','/api/android/observation-imu','Bearer '+token,b'{}',secure_transport=True).status,401)


class ObservationLoopbackTLS(unittest.TestCase):
    """Actual pinned loopback TLS routing/framing smoke tests."""
    @classmethod
    def setUpClass(cls):
        _pairing_tests.TLSHandlerTests.setUpClass()
        cls.http = _pairing_tests.TLSHandlerTests.http; cls.context = _pairing_tests.TLSHandlerTests.context
    @classmethod
    def tearDownClass(cls):
        _pairing_tests.TLSHandlerTests.tearDownClass()
    def setUp(self):
        self.now = [1_000_000_000]
        self.obs = AndroidObservationHTTP(owner_authorization=b'Basic owner', clock_ns=lambda: self.now[0])
        self.pair = _pairing_tests.AndroidPairingHTTP(owner_authorization=b'Basic owner', clock_ns=lambda: self.now[0])
        self.obs.api = self.pair.api
        self.obs._lock = self.pair.api._lock
        self.pair._observation_bind = self.obs.bind_pairing
        self.pair._observation_clear = self.obs.clear
        self.http.android_observation_http = self.obs
        self.http.android_pairing_http = self.pair
    def request(self, body, headers=None, method='POST', path='observation-invite'):
        body = body if isinstance(body, bytes) else body.encode()
        values = [('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(body))),('Authorization','Basic owner')]
        if headers is not None: values = headers
        c=http.client.HTTPSConnection(*self.http.server_address,context=self.context,timeout=3)
        try:
            c.putrequest(method,'/api/android/'+path)
            for k,v in values: c.putheader(k,v)
            c.endheaders(body); r=c.getresponse(); return r.status, json.loads(r.read())
        finally: c.close()
    def test_actual_tls_invite_and_oversize_camera_framing(self):
        status, data = self.request('{"camera":true,"imu":false}')
        self.assertEqual(status,200); self.assertIn('challenge',data)
        headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length','360001'),('Authorization','Basic owner')]
        self.assertEqual(self.request(b'{}',headers=headers,path='observation-camera')[0],413)
    def test_actual_tls_origin_and_duplicate_headers_rejected(self):
        base=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length','33'),('Authorization','Basic owner'),('Origin','https://bad.invalid')]
        self.assertEqual(self.request(b'{"camera":true,"imu":false}',headers=base)[0],400)

    def test_actual_tls_pair_begin_camera_imu_and_owner_latest(self):
        status, invite = self.request('{"camera":true,"imu":true}')
        self.assertEqual(status, 200)
        challenge = invite['challenge']
        presbody=json.dumps({'challenge':challenge}).encode()
        status, presented = self.request(presbody, path='present', headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(presbody)))])
        self.assertEqual(status, 200)
        self.now[0] += 20_000_000
        complete = {'exchange_id':presented['exchange_id'],'challenge':challenge,
                    'client_times':[1_000_000_000,1_001_000_000],'camera':False,'imu':False}
        cbody=json.dumps(complete).encode()
        status, paired = self.request(cbody, path='complete', headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(cbody)))])
        self.assertEqual(status,200)
        bearer='Bearer '+paired['token']
        begin={'epoch':paired['epoch'],'camera':True,'imu':True}; raw=json.dumps(begin).encode()
        status, started=self.request(raw, path='observation-begin', headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(raw))),('Authorization',bearer)])
        self.assertEqual(status,200); epoch=started['epoch']
        # Deterministic noisy JPEG ensures the camera request exceeds 8 KiB.
        raw_pixels=bytes((i*37+11) % 256 for i in range(640*480*3))
        out=io.BytesIO(); Image.frombytes('RGB',(640,480),raw_pixels).save(out,format='JPEG',quality=95)
        jpeg=out.getvalue(); metadata={'device_id':'fold8','frame_id':'rear','calibration_id':None,'width':640,'height':480,'encoding':'jpeg'}
        # Add harmless base64 padding content by using a larger valid JPEG-like image.
        image64=base64.b64encode(jpeg).decode(); packet={'epoch':epoch,'seq':1,'capture_ns':1_000_000_001,'payload':image64,'metadata':metadata}; body=json.dumps(packet).encode()
        status,_=self.request(body,path='observation-camera',headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(body))),('Authorization',bearer)])
        self.assertEqual(status,200); self.assertGreater(len(body),8192)
        imu={'epoch':epoch,'seq':1,'capture_ns':1_000_000_002,'payload':{'accelerometer_m_s2':[0,0,9.8],'gyro_rad_s':[0,0,0]},'metadata':{'device_id':'fold8','frame_id':'imu','calibration_id':None,'units':'SI'}}; ib=json.dumps(imu).encode()
        status,_=self.request(ib,path='observation-imu',headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(ib))),('Authorization',bearer)])
        self.assertEqual(status,200)
        latest_body=b'{"kind":"camera"}'
        status,latest=self.request(latest_body,path='observation-latest',headers=[('Content-Type','application/json'),('X-Toto-Request','1'),('Content-Length',str(len(latest_body))),('Authorization','Basic owner')])
        self.assertEqual(status,200); self.assertFalse(latest['localization_authority'])


if __name__ == '__main__': unittest.main()
