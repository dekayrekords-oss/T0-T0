import io
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
import conversation_settings as settings
from toto_fast_chat import FastChat

ROUTER_KEY='router-synthetic-key-only'
OPENAI_KEY='openai-synthetic-key-only'

class OpenAITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=settings.Settings(Path(self.temp.name)/'private/settings.json')

    def save(self, provider='openrouter', key=ROUTER_KEY):
        payload=dict(action='save',provider=provider,
            model=settings.OPENAI_MODEL if provider=='openai' else settings.DEFAULT_MODEL,
            allow_paid=provider=='openai')
        if key is not None:payload['api_key']=key
        return self.store.update(payload,tester=lambda data:.1)

    def test_migrates_legacy_openrouter_only_file_without_rewriting_on_read(self):
        self.store.path.parent.mkdir(mode=0o700)
        old=dict(enabled=True,model='vendor/old:free',api_key=ROUTER_KEY,allow_paid=False)
        self.store.path.write_text(json.dumps(old));self.store.path.chmod(0o600)
        original=self.store.path.read_bytes()
        current=self.store.active()
        self.assertEqual(current['provider'],'openrouter')
        self.assertEqual(current['api_key'],ROUTER_KEY)
        self.assertEqual(self.store.path.read_bytes(),original)
        self.save('openai',OPENAI_KEY)
        self.assertEqual(self.store.load()['profiles']['openrouter']['api_key'],ROUTER_KEY)
        self.assertEqual(self.store.load()['version'],2)

    def test_separate_keys_switch_reuse_remove_and_local_mode(self):
        self.save()
        self.save('openai',OPENAI_KEY)
        self.assertEqual(self.store.active()['provider'],'openai')
        status=self.store.status()
        self.assertTrue(status['profiles']['openrouter']['key_saved'])
        self.assertTrue(status['profiles']['openai']['key_saved'])
        for key in (ROUTER_KEY,OPENAI_KEY):self.assertNotIn(key,json.dumps(status))
        self.save('openrouter',None)
        self.assertEqual(self.store.active()['api_key'],ROUTER_KEY)
        self.store.update({'action':'remove','provider':'openai'})
        self.assertEqual(self.store.active()['api_key'],ROUTER_KEY)
        self.assertFalse(self.store.status()['profiles']['openai']['key_saved'])
        self.save('openai',OPENAI_KEY)
        self.store.update({'action':'local'})
        self.assertFalse(self.store.active()['enabled'])
        self.assertTrue(all(p['key_saved'] for p in self.store.status()['profiles'].values()))
        self.save('openai',None)
        self.store.update({'action':'remove','provider':'openai'})
        self.assertEqual(self.store.active()['provider'],'jetson')
        self.assertTrue(self.store.status()['profiles']['openrouter']['key_saved'])

    def test_openai_never_reuses_router_key_or_enables_without_credit_permission(self):
        self.save()
        base=dict(action='save',provider='openai',model=settings.OPENAI_MODEL,allow_paid=True)
        calls=[]
        for payload in [base,dict(base,provider='evil')]:
            with self.assertRaises(ValueError):self.store.update(payload,tester=lambda data:calls.append(data))
        result=self.store.update(dict(base,api_key=OPENAI_KEY,allow_paid=False),tester=lambda data:calls.append(data))
        self.assertTrue(result['saved']);self.assertFalse(result['tested'])
        self.assertIn('permission',result['test_error'])
        self.assertEqual(calls,[])
        self.assertEqual(self.store.active()['provider'],'openrouter')

    def test_openai_failed_probe_keeps_active_router_and_both_profiles(self):
        self.save()
        def failed(data):raise ValueError('OpenAI test failed')
        result=self.store.update(dict(action='save',provider='openai',model=settings.OPENAI_MODEL,
            api_key=OPENAI_KEY,allow_paid=True),tester=failed)
        self.assertTrue(result['saved']);self.assertFalse(result['tested'])
        self.assertEqual(result['provider'],'openrouter')
        self.assertEqual(self.store.load()['profiles']['openai']['api_key'],OPENAI_KEY)
        self.assertEqual(self.store.load()['profiles']['openrouter']['api_key'],ROUTER_KEY)
        self.assertNotIn(OPENAI_KEY,json.dumps(result))

    def test_openai_probe_uses_own_endpoint_parameters_and_key(self):
        calls=[]
        def opened(request,timeout):
            calls.append(request)
            return io.BytesIO(b'{"choices":[{"message":{"content":"READY"}}]}')
        settings.probe(dict(enabled=True,provider='openai',model=settings.OPENAI_MODEL,
            api_key=OPENAI_KEY,allow_paid=True),opener=SimpleNamespace(open=opened))
        request=calls[0];body=json.loads(request.data)
        self.assertEqual(request.full_url,settings.OPENAI_URL)
        self.assertEqual(request.get_header('Authorization'),'Bearer '+OPENAI_KEY)
        self.assertEqual(body['reasoning_effort'],'none');self.assertFalse(body['store'])
        self.assertIn('max_completion_tokens',body)
        self.assertFalse({'provider','reasoning','temperature','max_tokens','chat_template_kwargs'} & body.keys())
        self.assertEqual(body['messages'],[{'role':'user','content':'Reply with READY.'}])

    def test_actual_fast_chat_selects_openai_and_keeps_guard_local_fallback(self):
        self.save();self.save('openai',OPENAI_KEY)
        c=FastChat.__new__(FastChat);c.provider='jetson';c.model='toto-local';c.key=None;c.settings=self.store
        c.guard=lambda text,vision,request:dict(reply='Guarded answer.')
        calls=[]
        def opened(request,timeout):
            calls.append(request)
            return io.BytesIO(b'data: {"choices":[{"delta":{"content":"A short answer."}}]}\n')
        c.opener=SimpleNamespace(open=opened)
        result=c.chat({'text':'Why blue?', 'vision':False})
        self.assertEqual(result['provider'],'openai');self.assertEqual(result['reply'],'Guarded answer.')
        self.assertEqual(calls[-1].get_header('Authorization'),'Bearer '+OPENAI_KEY)
        self.assertNotIn(ROUTER_KEY,json.dumps(json.loads(calls[-1].data)))
        def failing(request,timeout):
            calls.append(request)
            if request.full_url==settings.OPENAI_URL:raise TimeoutError('provider timed out')
            return io.BytesIO(b'data: {"choices":[{"delta":{"content":"Local answer."}}]}\n')
        c.opener=SimpleNamespace(open=failing)
        result=c.chat({'text':'Why red?', 'vision':False})
        self.assertTrue(result['fallback']);self.assertEqual(result['configured_provider'],'openai')
        self.assertIsNone(calls[-1].get_header('Authorization'))
        self.save('openrouter',None)
        c.opener=SimpleNamespace(open=opened)
        result=c.chat({'text':'What now?', 'vision':False})
        self.assertEqual(result['provider'],'openrouter')
        self.assertEqual(calls[-1].get_header('Authorization'),'Bearer '+ROUTER_KEY)

    def test_unknown_or_cross_provider_models_refused(self):
        for model in ('https://evil.example/chat','vendor/model:free','gpt-5.4-mini\n'):
            with self.assertRaises(ValueError):
                settings.checked(dict(enabled=True,provider='openai',model=model,api_key=OPENAI_KEY,allow_paid=True))
        with self.assertRaises(ValueError):settings.request_spec('evil','model',OPENAI_KEY,[],stream=True,max_tokens=20)

if __name__=='__main__':unittest.main()
