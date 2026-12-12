"""Read-only HTTP/face integration; no display or other device is opened."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from face_runtime import CompanionExpression, run
from reaction_adapter import ReactionOverlay
from reactions.catalog import get_reaction


class ReactionRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.125
        self.source = CompanionExpression.__new__(CompanionExpression)
        self.source.tls, self.source.authorization = Mock(), 'test-only'
        self.source.lock = threading.Lock()
        self.source.current, self.source.received = ('uncertain', False), 0
        self.source.reaction_previews = True
        self.source.reactions = ReactionOverlay(lambda: self.now)
        self.base = Image.new('RGB', (240, 240))

    def payload(self, age=0):
        duration = get_reaction('greeting-01')['duration_ms']
        return {'expression_only': True, 'thinking': False, 'mood': 'content',
                'reaction': {'schema': 1, 'catalog_revision': 'toto-reactions-v1',
                             'event_token': 'a' * 32 + ':1', 'reaction_id': 'greeting-01',
                             'age_ms': age, 'remaining_ms': duration - age,
                             'expression_only': True, 'motion_enabled': False}}

    def fetch(self, payload, *, started=10., finished=10.125, status=200):
        response = Mock(status=status, read=Mock(return_value=json.dumps(payload).encode()))
        connection = Mock(getresponse=Mock(return_value=response))
        with patch('face_runtime.http.client.HTTPSConnection', return_value=connection), \
                patch('face_runtime.time.monotonic', side_effect=[started, finished]):
            self.source.fetch()
        connection.close.assert_called_once()
        return connection

    def test_valid_overlay_uses_fixed_read_only_route(self):
        connection = self.fetch(self.payload())
        self.assertEqual(connection.request.call_args.args, ('GET', '/api/companion/character'))
        self.assertIsNot(self.source.render_reaction(self.base), self.base)
        self.assertEqual(self.source.current, ('content', False))

    def test_full_roundtrip_shortens_lease(self):
        payload = self.payload()
        self.fetch(payload)
        duration = payload['reaction']['remaining_ms']
        self.now += (duration - 125) / 1000 + .001
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_transport_expired_event_never_renders(self):
        duration = get_reaction('greeting-01')['duration_ms']
        self.fetch(self.payload(duration - 100))
        self.assertIs(self.source.render_reaction(self.base), self.base)
        self.fetch(self.payload(duration - 100))
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_repeated_status_does_not_extend_animation(self):
        payload = self.payload()
        self.fetch(payload)
        self.now += .25
        self.fetch(self.payload(250), started=10.25, finished=10.375)
        self.assertIsNot(self.source.render_reaction(self.base), self.base)
        self.now = 10.125 + (payload['reaction']['remaining_ms'] - 125) / 1000 + .001
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_absent_reaction_cancels_without_altering_base_mood(self):
        self.fetch(self.payload())
        self.fetch({'expression_only': True, 'thinking': True, 'mood': 'curious'})
        self.assertIs(self.source.render_reaction(self.base), self.base)
        self.assertEqual(self.source.current, ('curious', True))

    def test_invalid_envelope_cancels_previous_output(self):
        self.fetch(self.payload())
        invalid = self.payload()
        invalid['reaction']['motion_enabled'] = True
        with self.assertRaises(ValueError):
            self.fetch(invalid)
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_http_error_cancels_and_closes(self):
        self.fetch(self.payload())
        connection = Mock(getresponse=Mock(return_value=Mock(status=503)))
        with patch('face_runtime.http.client.HTTPSConnection', return_value=connection):
            with self.assertRaises(ValueError):
                self.source.fetch()
        connection.close.assert_called_once()
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_negative_roundtrip_cancels(self):
        self.fetch(self.payload())
        with self.assertRaises(ValueError):
            self.fetch(self.payload(), started=11., finished=10.)
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_disabled_ignores_new_metadata_and_preserves_base(self):
        self.source.reaction_previews = False
        payload = self.payload()
        payload['reaction'] = {'untrusted': 'not interpreted'}
        self.fetch(payload)
        self.assertIs(self.source.render_reaction(self.base), self.base)

    def test_run_renders_overlay_only_when_opted_in(self):
        for enabled in (False, True):
            stop = threading.Event()
            stop.wait = Mock(side_effect=lambda _: stop.set())
            source = Mock(reaction_previews=enabled, snapshot=Mock(return_value=('calm', False)))
            source.render_reaction.return_value = self.base
            display = Mock()
            with patch('face_runtime.MOTION_GATE', Mock(exists=Mock(return_value=False))):
                self.assertEqual(run(display, source, stop), 1)
            self.assertEqual(source.render_reaction.call_count, int(enabled))
            self.assertEqual(display.show_region.call_count, 1)


if __name__ == '__main__':
    unittest.main()
