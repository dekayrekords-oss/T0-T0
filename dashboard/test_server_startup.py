"""Execute dashboard lifecycle with fake transport; never start a sensor owner."""
import contextlib
import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import server


class SubscriberOnlyStartupTests(unittest.TestCase):
    def run_startup(self, *, present=True, serve_error=None, setup_error=None,
                    health_setup_error=None):
        host = SimpleNamespace(serve_forever=Mock(side_effect=serve_error),
                               server_close=Mock())
        children = SimpleNamespace(Popen=Mock(side_effect=AssertionError('no sensor child')))
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {}, clear=True))
            stack.enter_context(patch.object(server, 'dashboard_allowed_origins',
                                             return_value=['https://127.0.0.1:8443']))
            stack.enter_context(patch.object(Path, 'read_text', return_value='synthetic-secret'))
            server_factory = stack.enter_context(patch.object(server, 'Server', return_value=host))
            tls = stack.enter_context(patch.object(server.ssl, 'SSLContext'))
            sensor_paths = stack.enter_context(patch.object(server.os.path, 'exists', return_value=present))
            stack.enter_context(patch.object(server, 'subprocess', children, create=True))
            signal = stack.enter_context(patch.object(server.signal, 'signal'))
            kill = stack.enter_context(patch.object(server.os, 'killpg'))
            opens = stack.enter_context(patch('builtins.open'))
            thread = stack.enter_context(patch.object(server.threading, 'Thread'))
            curiosity = stack.enter_context(patch.object(server, 'configure_curiosity', side_effect=setup_error))
            health = stack.enter_context(patch.object(server, 'configure_house_health',
                                                      side_effect=health_setup_error))
            cleanup = stack.enter_context(patch.object(server, 'stop_house_health'))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            expected = setup_error or health_setup_error or (
                serve_error if not isinstance(serve_error, KeyboardInterrupt) else None)
            if expected is None:
                server.main()
            else:
                with self.assertRaises(type(expected)):
                    server.main()
            children.Popen.assert_not_called()
            sensor_paths.assert_not_called()  # Device presence cannot confer ownership.
            opens.assert_not_called()  # No driver log/device opened by this lifecycle.
            kill.assert_not_called()  # Never signal canonical or inferred sensor owners.
            server_factory.assert_called_once_with(('127.0.0.1', 8443), server.Handler)
            tls.return_value.load_cert_chain.assert_called_once()
            signal.assert_called_once()
            curiosity.assert_called_once_with(host)
            cleanup.assert_called_once_with(host)
            host.server_close.assert_called_once_with()
            if setup_error is None:
                health.assert_called_once_with(host)
                if health_setup_error is None:
                    thread.assert_called_once_with(target=server.ros_reader, daemon=True)
                    thread.return_value.start.assert_called_once_with()
                    host.serve_forever.assert_called_once_with(poll_interval=0.5)
                else:
                    thread.assert_not_called()
                    host.serve_forever.assert_not_called()
            else:
                health.assert_not_called()
                thread.assert_not_called()
                host.serve_forever.assert_not_called()

    def test_present_device_aliases_do_not_launch_or_replace_owners(self):
        self.run_startup(present=True)

    def test_absent_devices_have_no_automatic_sensor_fallback(self):
        self.run_startup(present=False)

    def test_interrupt_closes_only_dashboard_owned_resources(self):
        self.run_startup(serve_error=KeyboardInterrupt())

    def test_serve_failure_cleans_up_without_signalling_sensor_owners(self):
        self.run_startup(serve_error=RuntimeError('synthetic serve failure'))

    def test_feature_setup_failure_never_launches_a_sensor_or_reader(self):
        self.run_startup(setup_error=RuntimeError('synthetic opt-in setup failure'))

    def test_health_setup_failure_closes_dashboard_without_launching_reader(self):
        self.run_startup(health_setup_error=RuntimeError('synthetic health setup failure'))


if __name__ == '__main__':
    unittest.main()
