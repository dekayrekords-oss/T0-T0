import base64, io, json, unittest
from unittest.mock import patch
import audio.presentation_client as pc

class Headers:
    def __init__(self, values): self.v=values
    def get_all(self,k,default=None): return self.v.get(k,default or [])
class Resp:
    status=200
    def __init__(self, body=b'{"ok":1}', headers=None): self.headers=Headers(headers or {'Content-Length':[str(len(body))],'Content-Type':['application/json']}); self.body=body
    def read1(self,n): x,self.body=self.body[:n],self.body[n:]; return x
    def close(self):pass
class Conn:
    last=None
    def __init__(self,*a,**kw): self.args=a; self.kw=kw; self.sock=None; self.req=None; self.closed=False; Conn.last=self
    def request(self,m,r,body,headers): self.req=(m,r,body,headers)
    def getresponse(self): return Resp()
    def close(self): self.closed=True
class NativeTests(unittest.TestCase):
    def setUp(self):
        # Each fixture starts from the clean response implementation; individual
        # malformed-response tests patch this only for their own method.
        Conn.getresponse=lambda s: Resp()
        self.files={pc._CERT:b'CERT',pc._PASSWORD:b'pw'}
        self.open=patch('builtins.open',side_effect=lambda p,*a,**k:io.BytesIO(self.files[p])); self.open_mock=self.open.start()
        self.ssl=patch.object(pc.ssl,'create_default_context',return_value=type('C',(),{})()); self.ssl.start()
        self.conn=patch.object(pc.http.client,'HTTPSConnection',Conn); self.conn.start()
    def tearDown(self): self.conn.stop(); self.ssl.stop(); self.open.stop()
    def test_basic_auth_and_fixed_endpoint(self):
        pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8); c=Conn.last; self.assertEqual(c.args[:2],('127.0.0.1',8443)); self.assertEqual(c.req[1],pc._BEGIN); self.assertEqual(c.req[3]['Authorization'],'Basic '+base64.b64encode(b'robot:pw').decode()); self.assertNotIn('Origin',c.req[3]); self.assertTrue(c.closed)
    def test_cert_required_and_tls12(self):
        ctx=type('C',(),{})();
        with patch.object(pc.ssl,'create_default_context',return_value=ctx): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
        self.assertEqual(ctx.verify_mode,pc.ssl.CERT_REQUIRED); self.assertFalse(ctx.check_hostname); self.assertEqual(ctx.minimum_version,pc.ssl.TLSVersion.TLSv1_2)
    def test_duplicate_headers_rejected(self):
        Conn.getresponse=lambda s:Resp(headers={'Content-Length':['1','1'],'Content-Type':['application/json']})
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
    def test_transfer_encoding_rejected(self):
        Conn.getresponse=lambda s:Resp(headers={'Content-Length':['1'],'Content-Type':['application/json'],'Transfer-Encoding':['chunked']})
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
    def test_negative_length_rejected(self):
        Conn.getresponse=lambda s:Resp(headers={'Content-Length':['-1'],'Content-Type':['application/json']})
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
    def test_duplicate_json_rejected(self):
        Conn.getresponse=lambda s:Resp(body=b'{"a":1,"a":2}')
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
    def test_nonfinite_json_rejected(self):
        Conn.getresponse=lambda s:Resp(body=b'{"a":NaN}')
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
    def test_oversize_request_before_credentials(self):
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':'x'*2000},pc.time.monotonic()+.8)
        self.assertEqual(self.open_mock.call_count,0)
    def test_expired_admission_before_credentials(self):
        with self.assertRaises(TimeoutError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()-.01)
        self.assertEqual(self.open_mock.call_count,0)
    def test_status_redirect_rejected_and_closed(self):
        Conn.getresponse=lambda s: type('R',(Resp,),{'status':302})()
        with self.assertRaises(ValueError): pc._NativeTransport().post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8)
        self.assertTrue(Conn.last.closed)

    def test_fixture_isolation_after_malformed_response(self):
        # This deliberately follows tests that replace getresponse: setUp must
        # restore a valid response rather than leaking global test state.
        c=pc._NativeTransport(); self.assertEqual(c.post(pc._BEGIN,{'x':1},pc.time.monotonic()+.8),{'ok':1})

    def test_route_is_always_fixed_and_no_redirect_api(self):
        pc._NativeTransport().post(pc._COMMIT,{'x':1},pc.time.monotonic()+.8)
        self.assertEqual(Conn.last.req[1],pc._COMMIT)
        self.assertFalse(hasattr(Conn.last,'redirect'))

if __name__=='__main__': unittest.main()
