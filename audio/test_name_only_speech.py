import ast
from pathlib import Path
import re
import threading
from types import SimpleNamespace
import unittest
from name_only_speech import NameOnlySpeech, route_name_only

SOURCE=Path(__file__).with_name('toto_attention_listener.py')
module=ast.parse(SOURCE.read_text())
nodes=[n for n in module.body if (isinstance(n,ast.FunctionDef) and n.name=='parse_wake_and_command') or
       (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in ('WAKE_PATTERNS','COMMAND_PATTERNS','WHISPER_HALLUCINATIONS') for t in n.targets))]
namespace={'re':re};exec(compile(ast.Module(body=nodes,type_ignores=[]),'parser','exec'),namespace)
parse=namespace['parse_wake_and_command']

class Tests(unittest.TestCase):
    def test_ordinary_speech_and_questions_never_open_chat(self):
        for text in ('Why is the sky blue?','What sensors do you have?','Tell me a story','look for me and talk to me'):
            for awake in (False,True):
                result=route_name_only(parse(text,awake=awake))
                self.assertFalse(result['wake_detected'],text)
                self.assertFalse(result['speech_addressed']);self.assertEqual(result['query_text'],'')
                self.assertEqual(result['normalized_text'],'');self.assertIsNone(result['command'])

    def test_name_question_and_one_prompt_after_name(self):
        result=route_name_only(parse('Toto why is the sky blue?'))
        self.assertTrue(result['speech_addressed']);self.assertIn('why',result['query_text'])
        result=route_name_only(parse('Why is the sky blue?',awake=True),name_prompt=True)
        self.assertTrue(result['speech_addressed'])
        again=route_name_only(parse('Why red at sunset?',awake=True))
        self.assertFalse(again['speech_addressed']);self.assertFalse(again['wake_detected'])

    def test_rejected_speaker_cannot_use_name_prompt(self):
        rejected=dict(wake_detected=False,wake_word_matched=False,command=None,query_text='',normalized_text='')
        self.assertFalse(route_name_only(rejected,name_prompt=True)['speech_addressed'])

    def test_emergency_stop_and_quiet_remain_silent(self):
        for text,command in [('stop','halt'),('be quiet','quiet')]:
            result=route_name_only(parse(text,awake=True))
            self.assertEqual(result['command'],command);self.assertTrue(result['wake_detected'])
            self.assertFalse(result['speech_addressed']);self.assertFalse(result['barge_in'])
            self.assertEqual(result['query_text'],'')

    def controller(self):
        self.calls=[]
        controller=SimpleNamespace(speak_text=lambda text,**kwargs:self.calls.append(text) or {'played':True})
        gate=NameOnlySpeech();gate.attach(controller)
        return controller,gate

    def test_background_dashboard_visual_and_mission_speech_are_blocked(self):
        controller,gate=self.controller()
        for text in ('Hello person','I am back at the dock','Dashboard phrase'):
            self.assertFalse(controller.speak_text(text)['played'])
        self.assertEqual(self.calls,[])

    def test_permission_is_per_reply_and_resets_on_error(self):
        controller,gate=self.controller()
        with gate.reply():self.assertTrue(controller.speak_text('Called reply')['played'])
        self.assertFalse(controller.speak_text('Uncalled reply')['played'])
        try:
            with gate.reply():raise RuntimeError()
        except RuntimeError:pass
        self.assertFalse(controller.speak_text('After failure')['played'])
        self.assertEqual(self.calls,['Called reply'])

    def test_background_thread_cannot_borrow_addressed_reply(self):
        controller,gate=self.controller()
        with gate.reply():
            thread=threading.Thread(target=lambda:controller.speak_text('Unasked background'))
            thread.start();thread.join()
            controller.speak_text('Named reply')
        self.assertEqual(self.calls,['Named reply'])

    def test_utterance_receives_permission_only_when_admitted(self):
        controller,gate=self.controller()
        @gate.utterance
        def handle(parsed):return controller.speak_text('Answer')
        self.assertFalse(handle({'wake_detected':True})['played'])
        self.assertTrue(handle({'speech_addressed':True})['played'])
        self.assertFalse(controller.speak_text('After reply')['played'])

    def test_live_loop_uses_name_route_and_no_camera_admission(self):
        run=next(n for n in module.body if isinstance(n,ast.FunctionDef) and n.name=='run_attention_session')
        calls=[n for n in ast.walk(run) if isinstance(n,ast.Call)]
        self.assertFalse(any(isinstance(c.func,ast.Name) and c.func.id=='route_always_on' for c in calls))
        routes=[c for c in calls if isinstance(c.func,ast.Name) and c.func.id=='route_name_only']
        self.assertEqual(len(routes),2)
        admits=[c for c in calls if isinstance(c.func,ast.Attribute) and c.func.attr=='admit']
        self.assertTrue(any(any(k.arg=='camera_visible' and isinstance(k.value,ast.Constant) and k.value.value is False for k in c.keywords) for c in admits))
        self.assertFalse(any(isinstance(c.func,ast.Attribute) and c.func.attr=='take' and isinstance(c.func.value,ast.Name) and c.func.value.id=='visual_speech' for c in calls))

if __name__=='__main__':unittest.main()
