"""Optional character publication: no HTTP server, model or hardware required."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from character import Character, EVENTS
import companion
from reactions.publication import ReactionPublication
from reactions.events import EVENT_FAMILIES


class ReactionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.wall, self.mono = 1000., 20.
        self.actor = Character(Path(self.temp.name) / 'character.json', lambda: self.wall)
        self.publisher = ReactionPublication(lambda: self.mono, 'a' * 32)
        self.addCleanup(patch.stopall)
        patch.object(companion, 'CHARACTER', self.actor).start()
        patch.object(companion, 'REACTIONS', self.publisher).start()
        patch.object(companion, 'settings', return_value=dict(companion.DEFAULTS)).start()

    def test_disabled_preserves_response_shape(self):
        with patch.object(companion, 'REACTIONS', None):
            result = companion.character_event({'event': 'greeting'})
            self.assertNotIn('reaction', result)
            self.assertEqual(result['event_id'], 1)
            self.assertIs(result['thinking'], False)
        self.assertIsNone(self.publisher.snapshot())

    def test_every_character_event_has_a_finite_reaction_mapping(self):
        self.assertFalse(set(EVENTS) - set(EVENT_FAMILIES))

    def test_startup_flag_is_explicit_and_does_not_replay(self):
        for flag in (None, '0', 'true', '1'):
            with self.subTest(flag=flag):
                env = dict(os.environ, COMPANION_DATA=self.temp.name)
                env.pop('TOTO_REACTIONS', None)
                if flag is not None:
                    env['TOTO_REACTIONS'] = flag
                result = subprocess.run([sys.executable, '-c',
                    'import json,sys,companion; print(json.dumps({'
                    '"enabled":companion.REACTIONS is not None,'
                    '"reaction_imported":"reactions.publication" in sys.modules,'
                    '"status":companion.character_status()}))'],
                    env=env, capture_output=True, text=True, timeout=5, check=True)
                data = json.loads(result.stdout)
                self.assertEqual(data['enabled'], flag == '1')
                self.assertEqual(data['reaction_imported'], flag == '1')
                self.assertEqual('reaction' in data['status'], flag == '1')
                self.assertIsNone(data['status'].get('reaction'))

    def test_new_event_has_metadata_only(self):
        result = companion.character_event({'event': 'greeting'})
        self.assertEqual(result['reaction']['event_token'], 'a' * 32 + ':1')
        self.assertTrue(result['reaction']['expression_only'])
        self.assertFalse(result['reaction']['motion_enabled'])
        for key in ('body', 'sound', 'display', 'actuator_commands'):
            self.assertNotIn(key, result['reaction'])
        saved = json.loads(self.actor.path.read_text())
        self.assertNotIn('reaction', saved)
        self.assertEqual(saved['schema'], 1)

    def test_reads_never_replay_saved_events(self):
        self.actor.event('greeting')
        for _ in range(3):
            self.assertIsNone(companion.character_status()['reaction'])
        self.assertEqual(self.actor.data['event_id'], 1)

    def test_duplicate_does_not_restart_lease(self):
        companion.character_event({'event': 'greeting'})
        self.mono += .5
        result = companion.character_event({'event': 'greeting'})
        self.assertEqual(result['event_id'], 1)
        self.assertEqual(result['reaction']['age_ms'], 500)

    def test_reset_cancels_without_replaying(self):
        companion.character_event({'event': 'greeting'})
        result = companion.character_event({'event': 'reset'})
        self.assertEqual(result['event_id'], 2)
        self.assertIsNone(result['reaction'])
        self.assertFalse(self.publisher.publish('greeting', 1))

    def test_late_reply_cannot_override_settle(self):
        event_id = companion._character_event('engage')
        companion.character_event({'event': 'settle'})
        token = companion.character_status()['reaction']['event_token']
        companion._character_event('replied', expected_event_id=event_id)
        self.assertEqual(companion.character_status()['reaction']['event_token'], token)
        self.assertEqual(self.actor.data['last_event']['kind'], 'settle')

    def test_expired_and_faulted_reactions_not_revived(self):
        companion.character_event({'event': 'greeting'})
        self.mono += 3
        self.assertIsNone(companion.character_status()['reaction'])
        self.mono -= 1
        self.assertIsNone(companion.character_status()['reaction'])
        companion.character_event({'event': 'appreciation'})
        self.assertIsNone(companion.character_status()['reaction'])

    def test_unknown_public_event_cannot_select_reaction(self):
        for value in ('cat_nearby', 'drive', 'greeting-01', 'thinking'):
            with self.assertRaises(ValueError):
                companion.character_event({'event': value})
        self.assertIsNone(self.publisher.snapshot())

    def chat(self, model):
        with patch.object(companion, 'fact_reply', return_value=None), \
                patch.object(companion, 'build_policy', return_value='Reply only.'), \
                patch.object(companion, 'guard_reply', return_value={
                    'reply': 'Hello there.', 'response_source': 'model'}):
            return companion.chat({'text': 'Hello there'}, None, model_fn=model)

    def test_chat_publishes_engage_then_reply_and_ignores_model_actions(self):
        def model(payload):
            state = companion.character_status()
            self.assertTrue(state['thinking'])
            self.assertEqual(self.actor.data['last_event']['kind'], 'engage')
            self.assertNotIn('reaction', payload['messages'][0]['content'])
            return {'reply': 'Hello there.', 'actions': ['drive', 'reset']}
        result = self.chat(model)
        self.assertEqual(result['character']['event_id'], 2)
        self.assertEqual(result['character']['reaction']['event_token'], 'a' * 32 + ':2')
        self.assertNotIn('thinking', result['character'])  # Preserve chat's existing shape.
        self.assertFalse(result['motion_enabled'])
        self.assertNotIn('actions', result)

    def test_model_failure_publishes_uncertainty_and_releases_gate(self):
        def fail(_):
            raise RuntimeError('test failure')
        with self.assertRaisesRegex(RuntimeError, 'test failure'):
            self.chat(fail)
        self.assertFalse(companion.GATE.locked())
        self.assertEqual(self.actor.data['last_event']['kind'], 'model_error')
        self.assertTrue(companion.character_status()['reaction']['reaction_id'].startswith('uncertainty-'))

    def test_quiet_during_model_wins_over_late_reply(self):
        def model(_):
            companion.character_event({'event': 'settle'})
            return {'reply': 'Hello there.'}
        result = self.chat(model)
        self.assertEqual(self.actor.data['last_event']['kind'], 'settle')
        self.assertEqual(result['character']['reaction']['event_token'], 'a' * 32 + ':2')


if __name__ == '__main__':
    unittest.main()
