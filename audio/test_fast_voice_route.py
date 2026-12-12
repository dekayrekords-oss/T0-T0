import io
import json
import os
import unittest
from unittest.mock import patch

from toto_fast_chat import FastChat, BODY
import spoken_client
from companion_facts import guard_reply


class FastVoiceTest(unittest.TestCase):
    def client(self):
        client = FastChat.__new__(FastChat)
        client.provider = 'jetson'
        client.model = 'toto-local'
        client.guard = guard_reply
        return client

    def test_compact_regular_and_sensor_prompts(self):
        requests = []
        class Opener:
            def open(self, request, timeout):
                requests.append(json.loads(request.data))
                return io.BytesIO(b'data: {"choices":[{"delta":{"content":"A short answer."}}]}\n\n')
        c = self.client()
        c.opener = Opener()
        for text in ('Why does water evaporate?', 'Can you see anything with your camera?'):
            c.chat(dict(text=text,vision=False))
        self.assertNotIn(BODY,requests[0]['messages'][0]['content'])
        self.assertIn(BODY,requests[1]['messages'][0]['content'])
        for body in requests:
            self.assertTrue(body['cache_prompt'])
            self.assertIn('no action tools',body['messages'][0]['content'])

    def test_explicit_qwen_route_and_context(self):
        tag = 'qwen4:35b-a3b-q4_k_m'
        def request(path, payload=None, on_delta=None, max_seconds=None):
            if path == '/ready':
                return dict(ready=True,model=tag,motion_enabled=False)
            self.assertEqual(path,'/chat-stream')
            self.assertTrue(0 < max_seconds <= 8)
            self.assertEqual(payload['messages'][0]['content'],'And snow?')
            self.assertEqual(payload['context']['prior_turns'], prior)
            on_delta('Ice')
            return dict(reply='Ice crystals form.',model=tag,motion_enabled=False)
        prior = [dict(role='user',content='Explain rain.'),dict(role='assistant',content='Droplets fall.')]
        with patch.dict(os.environ, TOTO_SPOKEN_CONFIG='fixture'), patch.object(spoken_client,'request',side_effect=request):
            c=self.client()
            result=c.chat(dict(text='Ask Qwen four. And snow?',vision=False,history=prior))
            self.assertEqual(result['model'],tag)
            self.assertEqual(result['reply'],'Ice crystals form.')
            self.assertNotIn('reply',c.last_metrics)

    def test_explicit_qwen_opens_with_fast_local_reply_when_runtime_exists(self):
        c = self.client()
        c._detail = spoken_client.SpokenDetail()
        opened = []
        with patch.object(c, '_background_qwen', side_effect=lambda generation, messages: opened.append(messages[-1]['content'])), \
             patch.object(c, '_generate', return_value={'reply':'Fast answer.', 'provider':'jetson'} ) as fast:
            started = __import__('time').monotonic()
            result = c.chat(dict(text='Use Qwen 4. Why is the sky blue?', vision=False))
            elapsed = __import__('time').monotonic() - started
        self.assertLess(elapsed, .2)
        self.assertEqual(opened, ['Why is the sky blue?'])
        self.assertEqual(result['reply'], 'Fast answer.')
        self.assertEqual(fast.call_args.args[3:5], ('jetson', 'toto-local'))

    def test_background_qwen_can_supply_one_turn_scoped_more_detail(self):
        c = self.client()
        import threading, time
        c._detail = spoken_client.SpokenDetail()
        slow, entered = threading.Event(), threading.Event()
        def qwen(messages, guard, *, budget):
            entered.set()
            slow.wait(2)
            return dict(reply='A longer local explanation.', model='qwen4:local')
        with patch('toto_fast_chat._qwen_turn', side_effect=qwen), patch.object(
                c, '_generate', return_value=dict(reply='Quick.', provider='jetson')):
            result = c.chat(dict(text='Why is snow white?', vision=False))
            self.assertTrue(entered.wait(1))
            self.assertEqual(result['reply'], 'Quick.')
            slow.set()
            for _ in range(150):
                if not c._detail._busy: break
                time.sleep(.005)
            history = [dict(role='user', content='Why is snow white?'), dict(role='assistant', content='Quick.')]
            result = c.chat(dict(text='More detail.', vision=False, history=history))
            self.assertEqual(result['reply'], 'A longer local explanation.')
            self.assertTrue(result['background_used'])
            self.assertEqual(c.chat(dict(text='More detail.', vision=False, history=history))['reply'], 'Quick.')

    def test_unrelated_turn_invalidates_in_flight_answer(self):
        import threading, time
        detail = spoken_client.SpokenDetail()
        gate = threading.Event()
        turn, _ = detail.begin()
        detail.commit(turn, None, 'old', 'short')
        self.assertTrue(detail.start(turn, lambda: (gate.wait(2), dict(reply='old detail'))[1]))
        fresh, _ = detail.begin('a different topic')
        self.assertFalse(detail.start(fresh, lambda: dict(reply='other')))
        gate.set()
        for _ in range(150):
            if not detail._busy: break
            time.sleep(.005)
        self.assertFalse(detail._busy)
        self.assertIsNone(detail._answer)

    def test_wrong_model_never_sends_question_or_uses_alternate_provider(self):
        c=self.client()
        with patch.dict(os.environ,TOTO_SPOKEN_CONFIG='fixture'), patch.object(
                spoken_client,'request',return_value=dict(ready=True,model='qwen3:8b',motion_enabled=False)) as req:
            with self.assertRaisesRegex(RuntimeError,'conversation unavailable'):
                c.chat(dict(text='Use Qwen 4. What is a cloud?',vision=False))
            req.assert_called_once_with('/ready')
