"""Real listener reaction branches must leave the base available for voice turns."""
import ast
import json
import os
from pathlib import Path
from types import ModuleType, SimpleNamespace
import sys
import time


def listener_node(name):
    tree=ast.parse(Path(__file__).with_name('toto_attention_listener.py').read_text())
    node=next(n for n in ast.walk(tree) if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name==name)
    return compile(ast.Module(body=[node],type_ignores=[]),'<listener reaction>','exec')


def test_bridge_rechecks_body_permission_for_every_reaction(monkeypatch):
    calls=[];allowed=[False]
    body=ModuleType('behaviour.body');body.execute_body_expression=lambda *a,**kw:calls.append((a,kw))
    package=ModuleType('behaviour');package.__path__=[]
    monkeypatch.setitem(sys.modules,'behaviour',package);monkeypatch.setitem(sys.modules,'behaviour.body',body)
    ns={};exec(listener_node('_ReactionBridgeHelper'),ns)
    cls=ns['_ReactionBridgeHelper'];bridge=cls.__new__(cls)
    bridge.pub=bridge.client=bridge.neck_ctl=bridge._reaction_to_v14=None
    bridge.move_body=True;bridge.body_allowed=lambda:allowed[0]
    bridge.trigger('curiosity');assert not calls
    allowed[0]=True;bridge.trigger('curiosity');assert len(calls)==1
    allowed[0]=False;bridge.trigger('delight');assert len(calls)==1


def test_behaviour_engine_keeps_eye_output_without_body_motion(monkeypatch,tmp_path):
    monkeypatch.setenv('TOTO_BEHAVIOUR_ENGINE','1');(tmp_path/'artifacts').mkdir()
    calls=[]
    ns=dict(os=os,json=json,time=time,stage_dir=str(tmp_path),quiet_muted=True,
            last_activity_ts=time.time(),gaze_info=None,dry_run=False,
            behaviour_engine=SimpleNamespace(handle=lambda *a,**kw:{'eye':'think','neck':{'gesture':'side_peek'}}),
            behaviour_body_move=lambda *a,**kw:calls.append((a,kw)),
            voice_attention=SimpleNamespace(allow_idle_roaming=lambda:False))
    exec(listener_node('_run_behaviour_event'),ns)
    result=ns['_run_behaviour_event']({'type':'heard','text':'Toto'})
    assert result and not calls and 'body' not in result
    assert json.loads((tmp_path/'artifacts/eye-override.json').read_text())['state']=='think'
