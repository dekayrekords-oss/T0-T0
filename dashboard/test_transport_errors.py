import ssl
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import server

class Tests(unittest.TestCase):
    def handle(self,error):
        instance=object.__new__(server.Server)
        with patch.object(ThreadingHTTPServer,'handle_error') as parent:
            try:raise error
            except Exception:instance.handle_error(None,('127.0.0.1',0))
            return parent.called
    def test_certificate_abort_counted(self):
        error=ssl.SSLError('certificate rejected');error.reason='SSLV3_ALERT_CERTIFICATE_UNKNOWN'
        self.assertFalse(self.handle(error))
        self.assertGreater(server.STATE['connection_events']['counts']['browser_rejected_certificate'],0)
    def test_disconnect_counted(self):self.assertFalse(self.handle(ConnectionResetError()))
    def test_unknown_ssl_not_hidden(self):self.assertTrue(self.handle(ssl.SSLError('unexpected')))
    def test_programming_error_not_hidden(self):self.assertTrue(self.handle(ValueError('bug')))
if __name__=='__main__':unittest.main()
