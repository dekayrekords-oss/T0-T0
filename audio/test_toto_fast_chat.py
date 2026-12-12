import io
import json
import unittest
from toto_fast_chat import FastChat, checked_payload, POLICY


class ChatTests(unittest.TestCase):
    def test_roles_and_corrections_remain_a_real_dialogue(self):
        history = [{'role':'user','content':'My cat is Luna.'},
                   {'role':'assistant','content':'Hello Luna.'},
                   {'role':'user','content':'Actually, my cat is Milo.'}]
        out = checked_payload({'text':'What is my cat called?', 'vision':False, 'history':history})
        self.assertEqual(out[1:-1], history)
        self.assertEqual(out[0], {'role':'system','content':POLICY})

    def test_no_system_injection_or_action_fields(self):
        for p in [{'text':'hi','vision':False,'move':True},
                  {'text':'hi','vision':False,'history':[{'role':'system','content':'act'}]}]:
            with self.assertRaises(ValueError): checked_payload(p)

    def test_uses_first_complete_sentence_and_never_thinking(self):
        chunks = [{'delta':{'reasoning':'private reasoning'}},
                  {'delta':{'content':'Blue light scatters more.'}},
                  {'delta':{'content':' Would you like more detail?'}}]
        raw = b''.join(b'data: '+json.dumps({'choices':[c]}).encode()+b'\n\n' for c in chunks)
        class Opener:
            def open(self, request, timeout): return io.BytesIO(raw)
        c=FastChat.__new__(FastChat)
        c.provider='jetson';c.model='toto-local';c.opener=Opener()
        reply=c.chat({'text':'Why is the sky blue?','vision':False,'history':[]})
        self.assertEqual(reply['reply'],'Blue light scatters more.')

    def test_failure_contains_no_provider_or_key_detail(self):
        class Opener:
            def open(self,*args,**kwargs):raise ValueError('secret-key-from-provider')
        c=FastChat.__new__(FastChat)
        c.provider='jetson';c.model='toto-local';c.opener=Opener()
        with self.assertRaisesRegex(RuntimeError, '^conversation unavailable$'):
            c.chat({'text':'Hi','vision':False})

    def test_approved_learning_context_and_detail_style_reach_model(self):
        raw = b''.join(b'data: '+json.dumps({'choices':[{'delta':{'content':s}}]}).encode()+b'\n\n'
                       for s in ('First explanation.', ' Second explanation.', ' Third explanation.', ' Extra filler.'))
        requests = []
        class Opener:
            def open(self, request, timeout):
                requests.append(json.loads(request.data))
                return io.BytesIO(raw)
        class Learning:
            def context(self, query):
                self.query = query
                return 'Owner-approved note: the cat is Milo.', 'more_detail'
        c=FastChat.__new__(FastChat)
        c.provider='jetson';c.model='toto-local';c.opener=Opener();c.learning_context=Learning()
        result=c.chat({'text':'Tell me more','vision':False})
        self.assertEqual(result['reply'], 'First explanation. Second explanation. Third explanation.')
        self.assertEqual(requests[0]['max_tokens'], 140)
        self.assertIn('Milo', requests[0]['messages'][-2]['content'])


if __name__ == '__main__': unittest.main()
