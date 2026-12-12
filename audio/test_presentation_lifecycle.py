"""Synthetic listener/relay lifecycle only: no ALSA, microphone or device."""
import contextlib
import io
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import companion_listener as host
from presentation_client import PresentationClient
from dashboard.presentation_bridge import PresentationBridge
from reactions.publication import ReactionPublication


class LifecycleTests(unittest.TestCase):
    def test_disabled_is_inert_even_without_listener(self):
        with patch.object(host.threading, 'Thread') as worker:
            self.assertIsNone(host.start_presentation(None))
        worker.assert_not_called()

    def test_flag_requires_listen_and_audible_before_any_io(self):
        for args in (['--presentation-bridge'], ['--listen', '--presentation-bridge']):
            with patch.object(host, 'existing_input_owners') as owners, \
                    patch.object(host, 'M1ACapture') as capture, \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):host.main(args)
            owners.assert_not_called();capture.assert_not_called()

    def test_enabled_refuses_absent_feedback_or_already_stopped(self):
        for enabled in (1, 'true', None):
            with self.assertRaises(ValueError):host.start_presentation(None, enabled=enabled)
        listener = SimpleNamespace(_reactions=None, stopped=threading.Event())
        with self.assertRaises(ValueError):host.start_presentation(listener, enabled=True)
        listener._reactions = object();listener.stopped.set()
        with self.assertRaises(ValueError):host.start_presentation(listener, enabled=True)

    def test_existing_owner_refusal_does_not_start_relay(self):
        with patch.object(host, 'existing_input_owners', return_value=[123]), \
                patch.object(host, 'PlaybackLease') as lease, \
                patch.object(host, 'start_presentation') as start, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(host.main(['--listen', '--audible', '--playback-lease', '/unused',
                                        '--presentation-bridge']), 2)
        lease.assert_not_called();start.assert_not_called()

    def test_owned_worker_stops_and_closes_idempotently(self):
        entered = threading.Event()
        listener = SimpleNamespace(_reactions=object(), stopped=threading.Event(), reaction_snapshot=lambda:None)
        client = Mock()
        def run(source, stop):
            entered.set();stop.wait(2)
        client.run.side_effect = run
        relay = host.start_presentation(listener, enabled=True, client=client)
        self.assertTrue(entered.wait(1))
        self.assertTrue(relay.close());self.assertTrue(relay.close())
        self.assertFalse(relay._thread.is_alive());client.close.assert_called()

    def test_worker_exception_is_silent_and_closes(self):
        listener = SimpleNamespace(_reactions=object(), stopped=threading.Event(), reaction_snapshot=lambda:None)
        client = Mock();client.run.side_effect = ValueError('not logged private payload')
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            relay = host.start_presentation(listener, enabled=True, client=client)
            self.assertTrue(relay.close())
        self.assertEqual(stderr.getvalue(), '');client.close.assert_called()

    def test_duplicate_start_refuses_second_worker(self):
        entered = threading.Event()
        listener = SimpleNamespace(_reactions=object(), stopped=threading.Event(), reaction_snapshot=lambda:None)
        first, second = Mock(), Mock()
        first.run.side_effect = lambda source,stop:(entered.set(), stop.wait(2))
        relay = host.start_presentation(listener, enabled=True, client=first)
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaises(ValueError):host.start_presentation(listener, enabled=True, client=second)
            second.run.assert_not_called()
        finally:self.assertTrue(relay.close())

    def test_start_failure_closes_client_and_prevents_retry(self):
        listener = SimpleNamespace(_reactions=object(), stopped=threading.Event())
        client = Mock()
        with patch.object(host.PresentationRelay, 'start', side_effect=RuntimeError('fixture')):
            with self.assertRaises(RuntimeError):host.start_presentation(listener, enabled=True, client=client)
        self.assertTrue(listener.stopped.is_set());client.close.assert_called_once()
        with self.assertRaises(ValueError):host.start_presentation(listener, enabled=True, client=client)

    def test_blocked_worker_fallback_cancels_then_reaps(self):
        entered, released = threading.Event(), threading.Event()
        listener = SimpleNamespace(_reactions=object(), stopped=threading.Event(), reaction_snapshot=lambda:None)
        client = Mock()
        client.run.side_effect = lambda source,stop:(entered.set(), released.wait(4))
        client.close.side_effect = released.set
        relay = host.start_presentation(listener, enabled=True, client=client)
        try:
            self.assertTrue(entered.wait(1));started=time.monotonic()
            self.assertTrue(relay.close())
            self.assertLess(time.monotonic()-started,3.5)
        finally:released.set();relay._thread.join(1)

    def test_real_client_registry_same_token_and_final_null(self):
        bridge = PresentationBridge()
        publication = ReactionPublication()
        publication.publish_reaction('greeting-01', 1)
        token = publication.snapshot()['event_token']
        observed = threading.Event()
        class Transport:
            def post(self, route, data, deadline):
                value = bridge.begin(data) if route.endswith('/begin') else bridge.commit(data)
                if route.endswith('/commit') and data['reaction'] is not None:observed.set()
                return value
        listener = SimpleNamespace(_reactions=publication, stopped=threading.Event(),
                                   reaction_snapshot=publication.snapshot)
        client = PresentationClient(transport=Transport(), source_id='b'*32)
        relay = host.start_presentation(listener, enabled=True, client=client)
        try:
            self.assertTrue(observed.wait(1))
            self.assertEqual(bridge.snapshot()[1]['event_token'],token)
        finally:
            self.assertTrue(relay.close())
        self.assertEqual(bridge.snapshot(), (True, None))
        self.assertTrue(client._closed)

    def test_real_listener_callback_can_publish_without_relay_by_default(self):
        listener = host.NoMotionListener(Mock(), Mock(), Mock(), Mock(), quiet=False)
        self.assertIsNone(listener.reaction_snapshot())
        listener.close()


if __name__ == '__main__':unittest.main()
