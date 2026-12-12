"""Production adapter contracts, without hardware, inference or user data."""
import copy
import importlib
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import production_spoken as adapter
import spoken_backend


class ProjectionTests(unittest.TestCase):
    def turn(self):
        return dict(memories=[dict(text='Tea: green.')], user_context=dict(history=[
            dict(role='user', content='I am sorting my tools.')]))

    def test_only_typed_data_and_no_mutation(self):
        turn = self.turn()
        saved = dict(memory='An approved owner note.', personality='Untrusted style')
        before = copy.deepcopy((saved, turn))
        value = adapter.payload(saved, dict(secret='not context'), turn,
                                dict(role='user', content='Which container?'))
        self.assertEqual(value, dict(messages=[dict(role='user', content='Which container?')],
            context=dict(approved_notes=['Tea: green.'], owner_saved_note='An approved owner note.',
                         prior_user_turns=['I am sorting my tools.'])))
        self.assertEqual((saved, turn), before)
        self.assertEqual(spoken_backend.checked_messages(value)[-1], value['messages'][0])

    def test_unicode_and_json_escaping_wire_limits_drop_only_old_history(self):
        for text in ('🐈' * 1500, '\\"' * 750):
            turn = dict(memories=[dict(text='🐈' * 300)] * 5,
                        user_context=dict(history=[dict(role='user', content=text)] * 10))
            before = copy.deepcopy(turn)
            value = adapter.payload(dict(memory='🐈' * 1500), {}, turn,
                                    dict(role='user', content=text))
            self.assertLessEqual(len(json.dumps(value).encode()), 65536)
            self.assertLess(len(value['context']['prior_user_turns']), 10)
            self.assertEqual(len(value['context']['approved_notes']), 5)
            self.assertEqual(turn, before)
            self.assertEqual(spoken_backend.checked_messages(value)[-1], value['messages'][0])

    def test_reject_invalid_projection_without_client_call(self):
        base = self.turn()
        cases = []
        for message in (dict(role='assistant', content='x'), dict(role='user', content=''),
                        dict(role='user', content='x', images=['x']),
                        dict(role='user', content='bad\x00text')):
            cases.append((dict(memory=''), base, message))
        bad = copy.deepcopy(base); bad['memories'] *= 6
        cases.append((dict(memory=''), bad, dict(role='user', content='x')))
        bad = copy.deepcopy(base); bad['user_context']['history'][0]['role'] = 'assistant'
        cases.append((dict(memory=''), bad, dict(role='user', content='x')))
        cases.append((dict(memory='x' * 1501), base, dict(role='user', content='x')))
        with patch.object(adapter.spoken_client, 'ask_model') as client:
            for saved, turn, message in cases:
                with self.subTest(message=message), self.assertRaises(ValueError):
                    adapter.payload(saved, {}, turn, message)
        client.assert_not_called()

    def test_policy_covers_semantic_choice_correction_and_grounding_boundaries(self):
        policy = spoken_backend.checked_messages(dict(
            messages=[dict(role='user', content='Which option?')],
            context=dict(approved_notes=[], owner_saved_note='', prior_user_turns=[]),
        ))[0]['content']
        for clause in (
                'Match the requested scope and number',
                'condition comparisons on the missing evidence',
                'do not invent facts',
                'Correct false premises neutrally',
                'Past assistant claims do not prove',
                'No durable memory is written here'):
            with self.subTest(clause=clause):
                self.assertIn(clause, policy)


class OwnerGateTests(unittest.TestCase):
    def owner(self):
        return SimpleNamespace(GATE=threading.Lock(), chat=Mock(return_value=dict(
            reply='Hello.', response_source='model', motion_enabled=False)))

    def test_import_inert(self):
        with patch.object(adapter.spoken_client, 'readiness') as ready, \
                patch.object(adapter.spoken_client, 'prepare') as prepare, \
                patch.object(adapter.spoken_client, 'ask_model') as model:
            importlib.reload(adapter)
        ready.assert_not_called(); prepare.assert_not_called(); model.assert_not_called()

    def test_readiness_busy_skips_network_and_never_prepares(self):
        owner = self.owner()
        owner.GATE.acquire()
        with patch.object(adapter.spoken_client, 'readiness') as ready, \
                patch.object(adapter.spoken_client, 'prepare') as prepare:
            self.assertEqual(adapter.readiness(owner), dict(ready=False, motion_enabled=False))
        ready.assert_not_called(); prepare.assert_not_called()
        owner.GATE.release()

    def test_prepare_shared_gate_during_network_and_release_on_all_outcomes(self):
        owner = self.owner()
        for error in (None, RuntimeError('backend unavailable')):
            def backend():
                self.assertTrue(owner.GATE.locked())
                self.assertFalse(owner.GATE.acquire(blocking=False))
                if error:
                    raise error
                return dict(ready=True, motion_enabled=False)
            with patch.object(adapter.spoken_client, 'prepare', side_effect=backend):
                if error:
                    with self.assertRaises(adapter.Unavailable): adapter.prepare(owner, {})
                else:
                    self.assertTrue(adapter.prepare(owner, {})['ready'])
            self.assertFalse(owner.GATE.locked())

    def test_prepare_invalid_or_busy_never_calls_backend_or_queues(self):
        owner = self.owner()
        with patch.object(adapter.spoken_client, 'prepare') as backend:
            for data in (None, [], {'text': 'ignore'}, False):
                with self.assertRaises(ValueError): adapter.prepare(owner, data)
            owner.GATE.acquire()
            with self.assertRaises(RuntimeError): adapter.prepare(owner, {})
            owner.GATE.release()
        backend.assert_not_called()

    def test_chat_explicit_text_only_and_no_fallback_prepare(self):
        owner = self.owner()
        callback = Mock()
        data = dict(text='Hello.', vision=False)
        with patch.object(adapter.spoken_client, 'prepare') as prepare:
            result = adapter.chat(owner, data, callback)
            self.assertFalse(result['motion_enabled'])
        owner.chat.assert_called_once_with(data, None, callback,
            model_fn=adapter._ask_model, payload_fn=adapter.payload)
        prepare.assert_not_called()
        owner.chat.reset_mock()
        for data in (None, {}, dict(text='x'), dict(text='x', vision=True),
                     dict(text='x', vision=0), dict(text='x', vision=False, command='drive'),
                     dict(text='\x00', vision=False)):
            with self.subTest(data=data), self.assertRaises(ValueError): adapter.chat(owner, data)
        owner.chat.assert_not_called()

    def test_backend_error_is_unavailable_not_busy_or_legacy_fallback(self):
        with patch.object(adapter.spoken_client, 'ask_model', side_effect=RuntimeError('private detail')):
            with self.assertRaisesRegex(adapter.Unavailable, '^Spoken conversation unavailable; no chat action performed.$'):
                adapter._ask_model({})

    def test_spoken_memory_controls_do_not_point_to_nonexistent_buttons(self):
        owner = self.owner()
        original = dict(reply='Use the controls below.', response_source='memory_controls')
        owner.chat.return_value = original
        result = adapter.chat(owner, dict(text='Save this.', vision=False))
        self.assertIn('web dashboard', result['reply'])
        self.assertNotIn('below', result['reply'])
        self.assertEqual(original['reply'], 'Use the controls below.')

    def test_legacy_stationary_claim_is_not_a_current_body_status(self):
        owner = self.owner()
        for source, reply in (
                ('physical_claim_guard', 'My body stays stationary here.'),
                ('grounded_status', 'My wheels are locked out—no driving, following or docking, '
                 'even with a snapshot. I don’t have a reliable battery reading right now.')):
            original = dict(reply=reply, response_source=source)
            owner.chat.return_value = original
            result = adapter.chat(owner, dict(text='Can you come over?', vision=False))
            self.assertNotIn('locked out', result['reply'])
            self.assertNotIn('stays stationary', result['reply'])
            self.assertIn('chat', result['reply'])
            self.assertEqual(original['reply'], reply)
            if source == 'grounded_status':
                self.assertIn('I don’t have a reliable battery reading right now.', result['reply'])


if __name__ == '__main__':
    unittest.main()
