import base64
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import lion_voice_stream as stream


def line(value):
    return json.dumps(value).encode() + b'\n'


PCM = b'\x10\x00' * 16000
FRAME = line({'pcm': base64.b64encode(PCM).decode()})


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.headers.get('Authorization') != 'Bearer test-stream-only':
            self.send_error(401); return
        text = json.loads(self.rfile.read(int(self.headers['Content-Length'])))['text']
        if self.path != '/speak-stream' or text == 'denied':
            self.send_error(401); return
        if text == 'delay':
            time.sleep(2)
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson')
        self.end_headers()
        self.wfile.write(line(stream.HEADER)); self.wfile.write(FRAME); self.wfile.flush()
        if text == 'gap':
            time.sleep(2)
        if text == 'truncated':
            return
        self.wfile.write(FRAME); self.wfile.write(line({'done': True})); self.wfile.flush()


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    def handle_error(self, *args):
        pass


class StreamingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name).resolve()
        cert, key, conf = root/'cert.pem', root/'key.pem', root/'openssl.cnf'
        conf.write_text('[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n')
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
            '-keyout',str(key),'-out',str(cert),'-config',str(conf)], check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        cert.chmod(0o644)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); context.load_cert_chain(cert, key)
        cls.server = QuietServer(('127.0.0.1', 0), Handler)
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True); cls.thread.start()
        token = root/'token'; token.write_text('test-stream-only'); token.chmod(0o600)
        cls.config = root/'config.json'
        cls.config.write_text(json.dumps({'base_url':f'https://localhost:{cls.server.server_port}',
            'certificate':str(cert),'token_file':str(token)})); cls.config.chmod(0o600)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(2); cls.temp.cleanup()

    def test_worker_streams_ordered_pcm_and_ignores_proxy(self):
        with patch.dict(os.environ, HTTPS_PROXY='http://127.0.0.1:1'):
            self.assertEqual(list(stream.chunks('test', config_path=self.config)), [PCM, PCM])

    def test_truncated_stream_is_not_success(self):
        received=[]
        with self.assertRaises(stream.RenderUnavailable):
            for pcm in stream.chunks('truncated',config_path=self.config): received.append(pcm)
        self.assertEqual(received,[PCM])

    def test_cancel_and_timeout_reap_worker(self):
        real = subprocess.Popen
        for text, cancel in [('delay',False),('gap',True)]:
            children=[]; event=threading.Event()
            def launch(*a,**kw):
                proc=real(*a,**kw);children.append(proc);return proc
            timer=threading.Timer(.3,event.set)
            if cancel:timer.start()
            started=time.monotonic()
            try:
                with patch.object(stream.subprocess,'Popen',side_effect=launch), self.assertRaises(stream.RenderUnavailable):
                    list(stream.chunks(text,config_path=self.config,timeout_s=3 if cancel else .3,cancel_event=event))
            finally:timer.cancel();timer.join() if cancel else None
            self.assertLess(time.monotonic()-started,1.5)
            self.assertTrue(children);self.assertIsNotNone(children[0].poll())

    def test_bad_protocol_and_bounds(self):
        cases=[line({'rate':22050}),line(dict(stream.HEADER,channels=True)),b'{}',b'x'*131073]
        for data in cases:
            with self.subTest(data=data[:70]),self.assertRaises(ValueError):stream.Decoder().feed(data)
        for value in [{'done':True},{'done':1},{'pcm':'?'},{'pcm':base64.b64encode(b'x').decode()}]:
            d=stream.Decoder();d.feed(line(stream.HEADER))
            with self.assertRaises(ValueError):d.feed(line(value))
        d=stream.Decoder();d.feed(line(stream.HEADER));d.total=stream.MAX_PCM
        with self.assertRaises(ValueError):d.feed(FRAME)

    def make_voice(self, runner):
        return SimpleNamespace(lion_config_path=self.config,timeout_s=5,playback_runner=runner)

    def test_player_receives_all_bytes_and_callbacks(self):
        with tempfile.TemporaryDirectory() as directory:
            destination=Path(directory)/'pcm';events=[];children=[]
            def launch(argv,**kw):
                self.assertIn('24000',argv)
                p=subprocess.Popen([sys.executable,'-c',
                    'import sys,pathlib;pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())',
                    str(destination)],**kw);children.append(p);return p
            result=stream.play(self.make_voice(launch),'test',render_budget=3,
                on_playback_start=lambda: events.append('start') or True,
                on_playback_end=lambda ok:events.append(ok))
            self.assertTrue(result);self.assertEqual(destination.read_bytes(),PCM+PCM)
            self.assertEqual(events,['start',True]);self.assertIsNotNone(children[0].poll())

    def test_blocked_player_can_be_cancelled_and_does_not_complete(self):
        children=[];events=[];cancel=threading.Event()
        def launch(argv,**kw):
            p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'],**kw)
            children.append(p);return p
        timer=threading.Timer(.4,cancel.set);timer.start();started=time.monotonic()
        try:
            with self.assertRaises(stream.RenderUnavailable):
                stream.play(self.make_voice(launch),'test',render_budget=3,cancel_event=cancel,
                    on_playback_start=lambda:events.append('start') or True,
                    on_playback_end=lambda ok:events.append(ok))
        finally:timer.cancel();timer.join()
        self.assertLess(time.monotonic()-started,1.5)
        self.assertEqual(events,['start',False]);self.assertIsNotNone(children[0].poll())

    def test_failed_claim_never_starts_player(self):
        def launch(*a,**kw):self.fail('player must not start')
        with self.assertRaises(stream.RenderUnavailable):
            stream.play(self.make_voice(launch),'test',render_budget=3,before_play=lambda:False)

    def test_missing_stream_allows_full_wav_retry_only_before_playback(self):
        def launch(*a,**kw):self.fail('player must not start')
        with self.assertRaises(stream.BeforePlayback):
            stream.play(self.make_voice(launch),'denied',render_budget=3)

    def test_midstream_failure_stops_player_without_permitting_replay(self):
        children=[];events=[]
        def launch(argv,**kw):
            p=subprocess.Popen([sys.executable,'-c','import sys;sys.stdin.buffer.read()'],**kw)
            children.append(p);return p
        with self.assertRaises(stream.RenderUnavailable) as error:
            stream.play(self.make_voice(launch),'truncated',render_budget=3,
                on_playback_start=lambda:True,on_playback_end=lambda ok:events.append(ok))
        self.assertNotIsInstance(error.exception,stream.BeforePlayback)
        self.assertEqual(events,[False]);self.assertIsNotNone(children[0].poll())


if __name__=='__main__':unittest.main()
