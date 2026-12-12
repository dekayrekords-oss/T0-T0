"""Exercise the actual TLS worker, large WAV, deadlines and cancellation."""
import io, json, os, ssl, subprocess, tempfile, threading, time, unittest, wave
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import lion_voice_client as lion


def wav_bytes():
    result=io.BytesIO()
    with wave.open(result,'wb') as w:
        w.setparams((1,2,22050,0,'NONE','not compressed'));w.writeframes(b'\x01\0'*100000)
    return result.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        if self.path!='/speak' or self.headers.get('Authorization')!='Bearer unittest-only':
            self.send_error(401);return
        text=json.loads(self.rfile.read(int(self.headers['Content-Length'])))['text']
        if text in ('401','429'): self.send_error(int(text));return
        if text=='redirect':
            self.send_response(307);self.send_header('Location','https://127.0.0.1:1/forbidden');self.end_headers();return
        if text=='delay': time.sleep(2)
        body=self.server.wav
        if text=='truncated':body=body[:-3]
        if text=='oversize':body=b'x'*(lion.MAX_RESPONSE+1)
        self.send_response(200)
        self.send_header('Content-Type','text/plain' if text=='wrong-type' else 'audio/wav')
        self.send_header('Content-Length',str(len(body)));self.end_headers()
        if text=='slow-body':
            self.wfile.write(body[:10]);self.wfile.flush();time.sleep(2);self.wfile.write(body[10:])
        else:self.wfile.write(body)


class QuietServer(ThreadingHTTPServer):
    daemon_threads=True
    def handle_error(self,*args):pass


class LionVoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory=tempfile.TemporaryDirectory();root=Path(cls.directory.name).resolve()
        cls.cert=root/'cert.pem';key=root/'key.pem';conf=root/'openssl.cnf'
        conf.write_text('[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n')
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-keyout',str(key),'-out',str(cls.cert),'-config',str(conf)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
        cls.cert.chmod(0o644);ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(str(cls.cert),str(key))
        cls.server=QuietServer(('127.0.0.1',0),Handler);cls.server.socket=ctx.wrap_socket(cls.server.socket,server_side=True);cls.server.wav=wav_bytes()
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(2);cls.directory.cleanup()
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);root=Path(d.name).resolve()
        self.token=root/'token';self.token.write_text('unittest-only\n');self.token.chmod(0o600)
        self.cfg=root/'voice.json';self.settings={'base_url':'https://localhost:'+str(self.server.server_port),'certificate':str(self.cert),'token_file':str(self.token)};self.save()
    def save(self):self.cfg.write_text(json.dumps(self.settings));self.cfg.chmod(0o600)
    def render(self,text='hello',**kwargs):return lion.render_wav(text,config_path=self.cfg,**kwargs)
    def test_real_worker_large_wav_and_proxy_ignored(self):
        self.assertGreater(len(self.server.wav),150000)
        with patch.dict(os.environ,{'https_proxy':'http://127.0.0.1:1','HTTPS_PROXY':'http://127.0.0.1:1'}):self.assertEqual(self.render(),self.server.wav)
    def test_maximal_30_second_wav(self):
        previous=self.server.wav;data=io.BytesIO()
        with wave.open(data,'wb') as w:
            w.setparams((1,2,22050,0,'NONE','not compressed'));w.writeframes(b'\x01\0'*(22050*30))
        self.server.wav=data.getvalue()
        try:self.assertEqual(self.render(),self.server.wav)
        finally:self.server.wav=previous
    def test_failures_and_429(self):
        for text in ('401','wrong-type','truncated','oversize','redirect'):
            with self.subTest(text=text),self.assertRaises(lion.RenderUnavailable):self.render(text)
        with self.assertRaises(lion.RenderBusy):self.render('429')
        self.assertEqual(self.render(),self.server.wav)
    def test_deadline_cancel_reap_child_and_release_lock(self):
        real_popen=subprocess.Popen
        for text,cancel in (('delay',False),('slow-body',False),('delay',True)):
            children=[]
            def launch(*args,**kwargs):
                p=real_popen(*args,**kwargs);children.append(p);return p
            event=threading.Event();timer=threading.Timer(.25,event.set)
            if cancel:timer.start()
            start=time.monotonic()
            try:
                with patch.object(lion.subprocess,'Popen',side_effect=launch),self.assertRaises(lion.RenderUnavailable):self.render(text,timeout_s=3 if cancel else .25,cancel_event=event)
            finally:
                if cancel:timer.cancel();timer.join(2)
            self.assertLess(time.monotonic()-start,1.5);self.assertEqual(len(children),1);self.assertIsNotNone(children[0].poll())
            self.assertTrue(lion._BUSY.acquire(False));lion._BUSY.release()
        self.assertEqual(self.render(),self.server.wav)
    def test_precancelled_and_single_flight(self):
        event=threading.Event();event.set()
        with patch.object(lion.subprocess,'Popen') as child,self.assertRaises(lion.RenderUnavailable):self.render(cancel_event=event)
        child.assert_not_called();lion._BUSY.acquire()
        try:
            with self.assertRaises(lion.RenderBusy):self.render()
        finally:lion._BUSY.release()
    def test_permissions_and_url_validation(self):
        self.cfg.chmod(0o644)
        with self.assertRaises(lion.RenderUnavailable):lion._load_config(self.cfg)
        self.cfg.chmod(0o600);self.token.chmod(0o644)
        with self.assertRaises(lion.RenderUnavailable):lion._load_config(self.cfg)
        self.token.chmod(0o600);self.assertTrue(lion._load_config(self.cfg)[0].endswith('/speak'))
        for base in ('http://localhost','https://user:pass@localhost','https://localhost/?x=1','https://localhost/#x','https://localhost/other','https://localhost:99999'):
            self.settings['base_url']=base;self.save()
            with self.subTest(base=base),self.assertRaises(lion.RenderUnavailable):lion._load_config(self.cfg)
    def test_relative_symlink_and_wrong_certificate(self):
        self.settings['token_file']='relative';self.save()
        with self.assertRaises(lion.RenderUnavailable):lion._load_config(self.cfg)
        link=self.token.with_name('link');link.symlink_to(self.token);self.settings['token_file']=str(link);self.save()
        with self.assertRaises(lion.RenderUnavailable):lion._load_config(self.cfg)
        self.settings['token_file']=str(self.token);self.settings['certificate']=str(self.token);self.save()
        with self.assertRaises(lion.RenderUnavailable):self.render()
    def test_arguments_and_spawn_failure(self):
        for timeout in (0,-1,46,True,float('inf'),float('nan')):
            with self.subTest(timeout=timeout),self.assertRaises(ValueError):self.render(timeout_s=timeout)
        with self.assertRaises(ValueError):lion.render_wav('hello',config_path='relative')
        with patch.object(lion.subprocess,'Popen',side_effect=OSError('private-details')),self.assertRaises(lion.RenderUnavailable) as err:self.render()
        self.assertNotIn('private-details',str(err.exception));self.assertTrue(lion._BUSY.acquire(False));lion._BUSY.release()


if __name__=='__main__':unittest.main()
