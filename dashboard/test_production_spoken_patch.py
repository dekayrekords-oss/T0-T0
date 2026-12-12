import hashlib
import sys
import types
import unittest
from pathlib import Path
from dashboard.production_spoken_patch import transform_companion, transform_server
from dashboard.subscriber_startup_patch import build_candidate

ROOT = Path(__file__).parents[1] / 'output/spoken-readiness-20261017.2LZ8t2HK/live-before'

class ProductionSpokenPatchTests(unittest.TestCase):
    def _module(self):
        c = transform_companion((ROOT/'companion.py').read_bytes())
        char = types.ModuleType('character')
        class Character:
            def __init__(self,*a,**k): pass
        char.Character=Character; char.PUBLIC_EVENTS={'engage','replied','model_error','look'}
        char.MemoryConflict=type('MemoryConflict',(Exception,),{}); char.CharacterUnavailable=type('CharacterUnavailable',(Exception,),{})
        facts=types.ModuleType('companion_facts'); facts.fact_reply=lambda *a: None; facts.guard_reply=lambda r,v:{'reply':r,'response_source':'model'}
        conv=types.ModuleType('conversation_context'); conv.build_context=lambda *a,**k:{'memories':[],'memory_count':0,'style':{},'memory_draft':None,'prior_user_turns':[]}
        ident=types.ModuleType('identity_memory')
        class IdentityMemory:
            def __init__(self,*a): pass
            def conversation_context(self): return {}
        ident.IdentityMemory=IdentityMemory; ident.IdentityUnavailable=Exception
        personality=types.ModuleType('personality'); personality.DEFAULT_STYLE=''; personality.PROFILE_ID='p'; personality.policy=lambda:''; personality.turn_policy=lambda x:''
        old={k:sys.modules.get(k) for k in ('character','companion_facts','conversation_context','identity_memory','personality')}
        sys.modules.update({'character':char,'companion_facts':facts,'conversation_context':conv,'identity_memory':ident,'personality':personality})
        try:
            mod=types.ModuleType('prod_companion'); exec(compile(c,'prod_companion','exec'),mod.__dict__); return mod
        finally:
            for k,v in old.items():
                if v is None: sys.modules.pop(k,None)
                else: sys.modules[k]=v

    def test_exact_inputs_and_drift_rejection(self):
        c = (ROOT/'companion.py').read_bytes(); s = build_candidate((ROOT/'server.py').read_bytes())
        self.assertEqual(hashlib.sha256(c).hexdigest(), 'd5ee82f31895f02ab07c8c925ddfdd68995e286e547b34c2496e360ef8d4ea70')
        self.assertEqual(hashlib.sha256(s).hexdigest(), '46b0625f1ec45a268b71ddda463785934510e4d8a8097b729a73ee28f1238a24')
        with self.assertRaises(ValueError): transform_companion(c+b'\n')
        with self.assertRaises(ValueError): transform_server(s+b'\n')

    def test_candidates_compile_and_routes_are_narrow(self):
        c = transform_companion((ROOT/'companion.py').read_bytes()); s = transform_server(build_candidate((ROOT/'server.py').read_bytes()))
        self.assertIn(b'model_fn=None, payload_fn=None', c); self.assertIn(b'/api/companion/spoken-ready', s)
        compile(c, '<c>', 'exec'); compile(s, '<s>', 'exec')

    def test_transformed_custom_lifecycle_and_vision_gate(self):
        m=self._module(); events=[]; calls=[]
        class Ch:
            def status(self, c=None): return {'last_shared':None,'capabilities':{},'mood':'calm'}
            def event(self, kind, expected_event_id=None): events.append(kind); return 1
            def memories(self): return {'items':[]}
        m.CHARACTER=Ch(); m.settings=lambda:{'personality':'','memory':''}; m._character_event=lambda k,expected_event_id=None: events.append(k) or 1; m._character_snapshot=lambda c=None:{'last_shared':None}; m.build_context=lambda *a,**k:{'memories':[],'memory_count':0,'style':{'correction':''},'memory_draft':None}
        m.build_policy=lambda *a: (_ for _ in ()).throw(AssertionError('web policy built'))
        payload=lambda saved,current,turn,message: {'context':{'prior_user_turns':['a','b']},'messages':[message]}
        def model(p):
            calls.append(p); self.assertTrue(m.GATE.locked()); self.assertFalse(m.GATE.acquire(blocking=False)); return {'reply':'ok'}
        out=m.chat({'text':'hello','history':[]},None,model_fn=model,payload_fn=payload)
        self.assertEqual(out['reply'],'ok'); self.assertEqual(out['conversation']['history_messages_used'],2); self.assertEqual(len(calls),1)
        events.clear(); calls.clear()
        with self.assertRaises(ValueError): m.chat({'text':'hello','vision':True},b'x',model_fn=lambda p: calls.append(p),payload_fn=payload)
        self.assertEqual(events,[]); self.assertEqual(calls,[])

    def test_gate_releases_on_callback_and_payload_errors(self):
        m=self._module(); m.settings=lambda:{'personality':'','memory':''}; m.build_context=lambda *a,**k:{'memories':[],'memory_count':0,'style':{'correction':''},'memory_draft':None}
        class Ch:
            def status(self,c=None): return {'last_shared':None,'capabilities':{},'mood':'calm'}
            def event(self,*a,**k): return 1
            def memories(self): return {'items':[]}
        m.CHARACTER=Ch(); m._character_event=lambda *a,**k:1; m._character_snapshot=lambda c=None:{'last_shared':None}
        with self.assertRaises(RuntimeError): m.chat({'text':'x'},None,model_fn=lambda p: (_ for _ in ()).throw(RuntimeError('x')),payload_fn=lambda *a:{'messages':[]})
        self.assertFalse(m.GATE.locked())
        called=[]
        with self.assertRaises(ValueError): m.chat({'text':'x'},None,model_fn=lambda p: called.append(p),payload_fn=lambda *a: (_ for _ in ()).throw(ValueError('payload')))
        self.assertEqual(called, []); self.assertFalse(m.GATE.locked())

    def test_transformed_default_web_and_vision_paths(self):
        m=self._module(); m.settings=lambda:{'personality':'','memory':''}; m.build_context=lambda *a,**k:{'memories':[],'memory_count':0,'style':{'correction':''},'memory_draft':None}; m._character_event=lambda *a,**k:1; m._character_snapshot=lambda c=None:{'last_shared':None}
        class Ch:
            def status(self,c=None): return {'last_shared':None,'capabilities':{},'mood':'calm'}
            def event(self,*a,**k): return 1
            def memories(self): return {'items':[]}
        m.CHARACTER=Ch(); seen=[]
        original_policy=m.build_policy; original_payload=m.model_payload
        m.build_policy=lambda *a,**k: (seen.append('policy') or original_policy(*a,**k))
        m.model_payload=lambda *a,**k: (seen.append('payload') or original_payload(*a,**k))
        m.ask_model=lambda p: seen.append(('model',p)) or {'reply':'web','model_seconds':1.5}
        out=m.chat({'text':'hello'},None)
        self.assertEqual(out['reply'],'web'); self.assertEqual(out['model_seconds'],1.5); self.assertFalse(out['vision_used']); self.assertEqual(seen[:2],['policy','payload'])
        seen.clear(); out=m.chat({'text':'look','vision':True},b'jpeg')
        self.assertTrue(out['vision_used']); self.assertEqual(out['response_source'],'model'); self.assertEqual(seen[:2],['policy','payload'])

if __name__ == '__main__': unittest.main()
