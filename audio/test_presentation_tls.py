"""Real native-client TLS against an ephemeral synthetic loopback fixture."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import presentation_client as pc


class Fixture(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):pass

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.server.seen = (self.path, dict(self.headers))
        self.server.entered.set()
        try:
            if self.server.mode == 'header-trickle':
                # A socket inactivity timeout alone would keep being renewed.
                for value in b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n':
                    self.connection.sendall(bytes([value]));time.sleep(.025)
                return
            self.protocol_version = 'HTTP/1.0' if self.server.mode == 'http10-body-trickle' else 'HTTP/1.1'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            body = b'{"ok":1}'
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            for value in body:
                self.wfile.write(bytes([value]));self.wfile.flush()
                if self.server.mode in ('body-trickle', 'http10-body-trickle'):time.sleep(.2)
        except (OSError, ValueError):pass  # Expected deadline/cancel close.


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):pass  # Expected canceled fixture sockets.


class NativeTLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        cls.cert, cls.key, cls.password = root/'cert.pem', root/'key.pem', root/'password'
        cls.password.write_bytes(b'synthetic-password\n')  # Test fixture, never credentials.
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1',
            '-keyout', str(cls.key), '-out', str(cls.cert)], check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        cls.http = QuietServer(('127.0.0.1', 0), Fixture)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cls.cert), str(cls.key))
        cls.http.socket = context.wrap_socket(cls.http.socket, server_side=True)
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join(2);cls.directory.cleanup()

    def setUp(self):
        self.http.mode = 'valid';self.http.entered = threading.Event();self.http.seen = None
        original = http.client.HTTPSConnection
        self.connections = []
        def connection(host, port, **kwargs):
            self.assertEqual((host, port), ('127.0.0.1', 8443))
            value = original(*self.http.server_address, **kwargs)
            self.connections.append(value)
            return value
        self.patches = [patch.object(pc, '_CERT', str(self.cert)),
                        patch.object(pc, '_PASSWORD', str(self.password)),
                        patch.object(pc, 'http', SimpleNamespace(client=SimpleNamespace(HTTPSConnection=connection)))]
        for item in self.patches:item.start()
        self.native = pc._NativeTransport()

    def tearDown(self):
        self.native.cancel()
        for item in reversed(self.patches):item.stop()
        for connection in self.connections:self.assertIsNone(connection.sock)
        self.assertIsNone(self.native._connection)

    def post(self):
        return self.native.post(pc._BEGIN, {'schema':1}, time.monotonic()+.8)

    def test_real_tls_valid_basic_auth_fixed_route_and_cleanup(self):
        self.assertEqual(self.post(), {'ok':1})
        path, headers = self.http.seen
        self.assertEqual(path, pc._BEGIN)
        self.assertEqual(headers['Authorization'], 'Basic '+base64.b64encode(b'robot:synthetic-password').decode())
        self.assertEqual(headers['X-Toto-Request'], '1')
        self.assertNotIn('Origin', headers)

    def test_untrusted_certificate_is_rejected(self):
        # Empty trust store: the fixture's self-signed leaf must fail verification.
        def no_trust(**kwargs):return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch.object(pc.ssl, 'create_default_context', side_effect=no_trust):
            with self.assertRaises(ssl.SSLCertVerificationError):self.post()
        self.assertIsNone(self.http.seen)

    def test_header_trickle_has_absolute_budget(self):
        self.http.mode = 'header-trickle';start = time.monotonic()
        with self.assertRaises((OSError, ValueError, http.client.HTTPException)):self.post()
        self.assertLess(time.monotonic()-start, 1.5)

    def test_body_trickle_has_absolute_budget(self):
        self.http.mode = 'body-trickle';start = time.monotonic()
        with self.assertRaises((OSError, ValueError, http.client.HTTPException)):self.post()
        self.assertLess(time.monotonic()-start, 1.5)

    def test_http10_detached_body_socket_has_absolute_budget(self):
        self.http.mode = 'http10-body-trickle';start = time.monotonic()
        with self.assertRaises((OSError, ValueError, http.client.HTTPException)):self.post()
        self.assertLess(time.monotonic()-start, 1.5)

    def test_terminal_cancel_refuses_before_credential_reads(self):
        self.native.cancel()
        with patch('builtins.open') as opened:
            with self.assertRaises(ValueError):self.post()
        opened.assert_not_called()

    def test_cancel_interrupts_actual_blocked_socket(self):
        self.http.mode = 'header-trickle';results = []
        def run():
            try:results.append(self.post())
            except Exception:results.append('closed')
        thread = threading.Thread(target=run, daemon=True);thread.start()
        try:
            self.assertTrue(self.http.entered.wait(1))
            self.native.cancel();thread.join(1)
            self.assertFalse(thread.is_alive());self.assertEqual(results, ['closed'])
        finally:
            self.native.cancel();thread.join(1)


if __name__ == '__main__':unittest.main()
