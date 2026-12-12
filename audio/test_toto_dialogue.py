import ast
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import lion_voice_stream as stream
import toto_dialogue as policy
import toto_fast_chat as chat
import voice_output
from name_only_speech import route_name_only
from test_voice_render_client import wav_bytes

ROOT = Path(__file__).resolve().parents[1]


def score(d):
    if not policy.should_answer(d['text'],invited=d['invited'],followup=d.get('followup',False),
            overlap=d['overlap'],withdraw=d['withdraw'],other_speaker=d.get('other_speaker',False),
            gap_ms=d['gap_ms']):
        return 'quiet'
    return policy.assess(d['text'],d['candidate'],[m['text'] for m in d['history'] if m['speaker']=='Toto'])


class ConversationTests(unittest.TestCase):
    def test_conversation_examples(self):
        cases=json.loads((ROOT/'social-lab/dialogue-fixtures.json').read_text())
        self.assertGreaterEqual(len(cases),32)
        for case in cases:
            with self.subTest(case=case['id']):
                self.assertEqual(score(case),case['expected'])

    def test_fresh_conversation_lease(self):
        matched=route_name_only(dict(wake_detected=True, speaker_focus='matched',
                                     query_text='When?',command=None),conversation_active=True)
        self.assertTrue(policy.admit(matched, {}, 'Could we do that later?', 100, [{}], 113))
        self.assertFalse(policy.admit(matched, {}, 'Could we do that later?', 100, [{}], 128))
        self.assertFalse(policy.admit({}, {}, 'Could we do that later?', 100, [{}], 113))
        self.assertFalse(policy.admit({'ambient':True}, {}, 'You know what I mean?', 100, [{}], 101))
        self.assertTrue(policy.admit(matched, {}, 'How long is the movie?', 0, [], 120, just_called=True))
        self.assertTrue(policy.admit({'wake_word_matched':True}, {}, 'Is it funny?', 0, [], 120))
        self.assertFalse(policy.admit({}, {}, 'Who is talking?', 0, [], 120, just_called=True))
        self.assertFalse(policy.admit({'speaker_focus':'ignored_other_or_uncertain_voice'}, {}, 'Really?', 90,[{}],99))
        rejected=dict(matched,speaker_focus='ignored_other_or_uncertain_voice')
        self.assertFalse(policy.admit(rejected, {}, 'Really?', 90,[{}],99,just_called=True))

    def test_identity_is_current_and_distinct_from_visual_detail(self):
        for claim in ('Good to see you again, Alice.', 'You must be Alice.', 'Your name is Alice.'):
            self.assertEqual(policy.assess('Who am I?',claim,visual=True),'ungrounded')
        gate=policy.Dialogue()
        with patch.object(policy,'current_owner',return_value='Alice'):
            self.assertEqual(gate.consider('Who am I?', 'Your name is Alice.', [], verified=True),'allow')
            self.assertEqual(gate.consider('Who am I?', 'Your name is Bob.', [], verified=True),'ungrounded')
            self.assertEqual(gate.consider('What can you see?', 'You are wearing red.', [], verified=True),'ungrounded')
        with patch.object(policy,'current_owner',return_value=''):
            self.assertEqual(gate.consider('Is it me?', 'I recognize you.', [], verified=True),'ungrounded')

    def test_no_new_stock_replies(self):
        gate=policy.Dialogue()
        self.assertEqual(gate.consider('Morning', 'How are you doing?', []),'stock_check_in')
        self.assertEqual(gate.consider('What happened?', 'The battery is at 42 percent.', []),'allow')
        self.assertEqual(gate.consider('And now?', 'The battery is at 43 percent.', []),'allow')
        self.assertEqual(gate.consider('Again?', 'The battery is at 43 percent!', []),'repeat')
        self.assertEqual(gate.consider('Why?', 'I know exactly who you are.', [],visual=True),'ungrounded')

    def test_only_quick_generic_text_uses_existing_retry(self):
        heard = 'The cat finally came home.'
        candidate = dict(provider='jetson', reply='How have you been?',reply_seconds=.52)
        self.assertTrue(policy.regenerate(heard, candidate, []))
        self.assertFalse(policy.regenerate(heard, dict(candidate,reply_seconds=2.1), []))
        self.assertFalse(policy.regenerate(heard, dict(candidate,provider='sensor_context'), []))
        self.assertFalse(policy.regenerate(heard, dict(candidate,reply='That must be such a relief.'), []))

    def test_body_context_only_when_relevant(self):
        def run(text, history):
            stream_data = b'data: '+json.dumps({'choices':[{'delta':{'content':'It went well.'}}]}).encode()+b'\n'
            client = chat.FastChat.__new__(chat.FastChat)
            client.provider='jetson';client.model='test'
            client.opener=Mock()
            client.opener.open.return_value=io.BytesIO(stream_data)
            client.body_context=Mock()
            client.body_context.context.return_value='body data'
            client.chat(dict(text=text,vision=False,history=history))
            req=json.loads(client.opener.open.call_args.args[0].data)
            self.assertIn(policy.DELIVERY,req['messages'][0]['content'])
            return client.body_context.context.called
        self.assertFalse(run('The show was really funny.',[]))
        self.assertTrue(run('How is your battery?',[]))
        self.assertTrue(run('And now?',[{'role':'user','content':'How is your battery?'}]))

    def test_route_preserves_stop_and_followup(self):
        tree=ast.parse((ROOT/'audio/toto_attention_listener.py').read_text())
        node=next(n for n in tree.body if getattr(n,'name',None)=='route_always_on')
        scope={'dialogue':policy}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'route','exec'),scope)
        route=scope['route_always_on']
        self.assertEqual(route(dict(command='stop'),'stop',addressed=False)['command'],'halt')
        self.assertFalse(route(dict(normalized_text='is anyone there'),'Is anyone there?',addressed=False)['wake_detected'])
        self.assertTrue(route(dict(normalized_text='and tomorrow'),'And tomorrow?',addressed=False,conversation_active=True)['wake_detected'])


class StreamRoutingTests(unittest.TestCase):
    def setUp(self):
        self.runner = Mock(return_value=SimpleNamespace(returncode=0,poll=lambda:0))
        self.voice=voice_output.VoiceOutput(python_path='/tmp/py',renderer_path='/tmp/render',
            model_path='/tmp/model',sink='alsa:plughw:CARD=M1A,DEV=0',playback_runner=self.runner,
            english_provider='lion',lion_config_path='/tmp/example.json')
        environ=patch.dict(os.environ,TOTO_STREAM_VOICE='1')
        environ.start();self.addCleanup(environ.stop)

    def speak(self,**kwargs):
        return self.voice.respond('A rainstorm. Nice timing.',mode='english',quiet=False,**kwargs)

    def test_stream_is_once_per_response(self):
        with patch.object(stream,'play',return_value=True) as play, patch.object(voice_output,'render_lion_wav') as wav:
            self.assertTrue(self.speak(render_deadline=time.monotonic()+.8))
            play.assert_called_once()
            self.assertLessEqual(play.call_args.kwargs['render_budget'],.8)
            self.assertEqual(play.call_args.args[1],'A rainstorm. Nice timing.')
            wav.assert_not_called();self.runner.assert_not_called()

    def test_no_restart_on_partial_play(self):
        with patch.object(stream,'play',side_effect=stream.RenderUnavailable()),patch.object(voice_output,'render_lion_wav') as wav:
            with self.assertRaises(stream.RenderUnavailable):
                self.speak()
            wav.assert_not_called()
        with patch.object(stream,'play',side_effect=stream.BeforePlayback()),patch.object(voice_output,'render_lion_wav',return_value=wav_bytes()) as wav:
            self.assertTrue(self.speak())
            self.assertEqual(wav.call_count,2)

    def test_stale_stream_cannot_claim(self):
        def try_claim(*args,**kw):
            return kw['before_play']()
        with patch.object(stream,'play',side_effect=try_claim):
            self.assertFalse(self.speak(playback_eligible=lambda:False))
            self.assertFalse(self.speak(before_play=lambda:False))
            self.assertTrue(self.speak(before_play=lambda:True,playback_eligible=lambda:True))
