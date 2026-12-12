"""Synthetic local admission/slow-header tests; no production process is used."""
import http.client
from http.server import ThreadingHTTPServer
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import server


class BoundTests(unittest.TestCase):
    def test_invalid_bounds_rejected_before_socket_creation(self):
        for kwargs in ({'max_workers': True}, {'max_workers': 0}, {'max_workers': 65},
                       {'header_timeout_s': False}, {'header_timeout_s': 0},
                       {'header_timeout_s': float('inf')}, {'header_timeout_s': 11}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                server.Server(('127.0.0.1', 0), server.Handler, **kwargs)

    def test_excess_connection_closed_before_thread_dispatch(self):
        host = server.Server(('127.0.0.1', 0), server.Handler, max_workers=1)
        try:
            self.assertTrue(host._workers.acquire(blocking=False))
            request = Mock()
            with patch.object(host, 'shutdown_request') as close, \
                    patch.object(ThreadingHTTPServer, 'process_request') as dispatch:
                host.process_request(request, ('127.0.0.1', 1))
                close.assert_called_once_with(request)
                dispatch.assert_not_called()
            host._workers.release()
        finally:
            host.server_close()

    def test_thread_start_failure_releases_admission(self):
        host = server.Server(('127.0.0.1', 0), server.Handler, max_workers=1)
        try:
            with patch.object(ThreadingHTTPServer, 'process_request', side_effect=RuntimeError('synthetic')):
                with self.assertRaises(RuntimeError):
                    host.process_request(Mock(), ('127.0.0.1', 1))
            self.assertTrue(host._workers.acquire(blocking=False))
            host._workers.release()
        finally:
            host.server_close()

    def test_handler_failure_releases_admission(self):
        host = server.Server(('127.0.0.1', 0), server.Handler, max_workers=1)
        try:
            host._workers.acquire()
            with patch.object(ThreadingHTTPServer, 'process_request_thread', side_effect=RuntimeError('synthetic')):
                with self.assertRaises(RuntimeError):
                    host.process_request_thread(Mock(), ('127.0.0.1', 1))
            self.assertTrue(host._workers.acquire(blocking=False))
            host._workers.release()
        finally:
            host.server_close()


class TLSDeadlineTests(unittest.TestCase):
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
        cls.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.tls.load_cert_chain(p / 'cert.pem', p / 'key.pem')
        cls.client = ssl.create_default_context(cafile=str(p / 'cert.pem'))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.host = server.Server(('127.0.0.1', 0), server.Handler,
                                  max_workers=2, header_timeout_s=.18)
        self.host.tls = self.tls
        self.host.authorization = b'Basic synthetic-only'
        self.thread = threading.Thread(target=self.host.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.host.shutdown(); self.host.server_close(); self.thread.join(2)

    def wait_for_worker_release(self):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            if self.host._workers.acquire(blocking=False):
                self.host._workers.release()
                return
            time.sleep(.01)
        self.fail('header timeout did not release a worker')

    def test_no_tls_handshake_cannot_hold_worker(self):
        raw = socket.create_connection(self.host.server_address, timeout=1)
        try:
            start = time.monotonic()
            self.assertEqual(raw.recv(1), b'')
            self.assertLess(time.monotonic() - start, 1)
        finally:
            raw.close()

    def test_trickled_request_line_and_headers_expire_absolutely(self):
        for initial in (b'G', b'GET / HTTP/1.0\r\nX-Slow: '):
            with self.subTest(initial=initial):
                stream = self.client.wrap_socket(socket.create_connection(self.host.server_address, timeout=1),
                                                 server_hostname='127.0.0.1')
                done = threading.Event()
                stream.sendall(initial)
                def trickle():
                    while not done.wait(.02):
                        try:
                            stream.sendall(b' ')
                        except OSError:
                            return
                writer = threading.Thread(target=trickle, daemon=True)
                writer.start()
                try:
                    start = time.monotonic()
                    try:
                        terminal = stream.recv(1)
                    except ConnectionResetError:
                        # OpenSSL may surface the server's absolute-timeout
                        # close as a reset instead of a clean TLS EOF.
                        terminal = b''
                    self.assertEqual(terminal, b'')
                    self.assertLess(time.monotonic() - start, 1)
                finally:
                    done.set(); writer.join(1); stream.close()

    def test_slow_connections_are_capped_before_handshake(self):
        held = []
        # Longer deadline only for this capacity test; no indefinite waiting.
        self.host.header_timeout_s = .6
        try:
            for _ in range(2):
                held.append(socket.create_connection(self.host.server_address, timeout=1))
            deadline = time.monotonic() + .4
            while time.monotonic() < deadline:
                if not self.host._workers.acquire(blocking=False):
                    break
                self.host._workers.release()
                time.sleep(.01)
            else:
                self.fail('synthetic held clients not admitted')
            extra = socket.create_connection(self.host.server_address, timeout=1)
            try:
                self.assertEqual(extra.recv(1), b'')
            finally:
                extra.close()
        finally:
            for stream in held:
                self.assertEqual(stream.recv(1), b'')
                stream.close()
        self.wait_for_worker_release()

    def test_completed_headers_cancel_deadline_for_authorized_handler(self):
        # A long authenticated model reply is not part of the header budget.
        original = server.Handler.do_GET
        def slow_reply(handler):
            time.sleep(.3)
            return original(handler)
        connection = http.client.HTTPSConnection(*self.host.server_address, context=self.client, timeout=2)
        try:
            with patch.object(server.Handler, 'do_GET', slow_reply):
                connection.request('GET', '/api/state', headers={'Authorization': 'Basic synthetic-only'})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
        finally:
            connection.close()
