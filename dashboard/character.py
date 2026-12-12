"""Persistent, bounded character state. No model-driven actions or hardware I/O."""
import copy
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid

BASE = dict(warmth=.35, curiosity=.3, energy=.25, confidence=.65)
EVENTS = {
    'greeting': (dict(warmth=.15, curiosity=.3, energy=.2), 'You said hello'),
    'engage': (dict(curiosity=.3, energy=.1), 'A conversation caught my attention'),
    'replied': (dict(warmth=.1, confidence=.08), 'We shared a conversation'),
    'look': (dict(curiosity=.4, energy=.15), 'We explored a requested snapshot'),
    'appreciation': (dict(warmth=.45, energy=.45, confidence=.15), 'You gave me encouragement'),
    'settle': (dict(curiosity=-.4, energy=-.4, warmth=.1), 'Quiet company was requested'),
    'model_error': (dict(confidence=-.45, energy=-.05), 'My conversation service could not answer'),
}
PUBLIC_EVENTS = frozenset(('greeting','appreciation','settle','reset'))

def decay_value(value, baseline, seconds):
    """The character state and no-new-event projection share the same time constant."""
    return baseline + (value - baseline) * math.exp(-seconds/600.)


class MemoryConflict(RuntimeError):
    pass

class CharacterUnavailable(RuntimeError):
    pass

class Character:
    def __init__(self, path, clock=time.time):
        self.path=Path(path); self.clock=clock; self.lock=threading.RLock(); self.storage_error=None
        self.data=self._default()
        if self.path.exists():
            try:
                if self.path.stat().st_size > 65536: raise ValueError('Store too large')
                value=json.loads(self.path.read_text())
                self._validate(value); self.data=value
            except (OSError,ValueError,KeyError,TypeError):
                self.storage_error='Saved character data could not be read; original file preserved.'

    def _default(self):
        return dict(schema=1, updated_at=self.clock(), values=dict(BASE), event_id=0,
            last_event=None, last_shared=None, memories=[], memory_revision=0)

    def _validate(self, value):
        if not isinstance(value,dict) or value.get('schema')!=1: raise ValueError('Invalid schema')
        for k in ('event_id','memory_revision'):
            if type(value[k]) is not int or value[k]<0: raise ValueError('Invalid revision')
        if not self._number(value['updated_at']): raise ValueError('Invalid timestamp')
        if not isinstance(value['values'],dict) or set(value['values'])!=set(BASE):
            raise ValueError('Invalid dimensions')
        if any(not self._number(v) or not 0<=v<=1 for v in value['values'].values()): raise ValueError('Invalid state')
        for key in ('last_event','last_shared'):
            event=value[key]
            if event is not None and (not isinstance(event,dict) or event.get('kind') not in EVENTS or
                    not self._number(event.get('at'))): raise ValueError('Invalid event')
        if not isinstance(value['memories'],list) or len(value['memories'])>24: raise ValueError('Invalid memories')
        ids=set()
        for memory in value['memories']:
            if (not isinstance(memory,dict) or not isinstance(memory.get('id'),str) or
                    len(memory['id'])!=32 or memory['id'] in ids or
                    not isinstance(memory.get('text'),str) or not 1<=len(memory['text'])<=300 or
                    not self._number(memory.get('updated_at'))): raise ValueError('Invalid memory')
            ids.add(memory['id'])

    @staticmethod
    def _number(value):
        return type(value) in (int,float) and math.isfinite(value)

    def _values(self, now):
        # Mood changes settle over minutes, not one reply. No penalty for absence.
        elapsed=max(0,min(86400,now-self.data['updated_at']))
        return {k:decay_value(v, BASE[k], elapsed) for k,v in self.data['values'].items()}

    def _save(self, data):
        if self.storage_error: raise CharacterUnavailable(self.storage_error)
        self._validate(data)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=None
        try:
            with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=str(self.path.parent),
                    prefix=self.path.name+'.',suffix='.tmp',delete=False) as stream:
                temp=stream.name; os.chmod(temp,0o600)
                json.dump(data,stream,allow_nan=False); stream.flush(); os.fsync(stream.fileno())
            os.replace(temp,str(self.path)); temp=None
            self.data=data
        finally:
            if temp:
                try: os.unlink(temp)
                except OSError: pass

    def event(self, kind, expected_event_id=None):
        if kind not in EVENTS and kind!='reset': raise ValueError('Unknown character event')
        with self.lock:
            if expected_event_id is not None and expected_event_id!=self.data['event_id']:
                return self.data['event_id']  # Do not overwrite a newer request for quiet.
            now=self.clock(); data=copy.deepcopy(self.data)
            if kind=='reset':
                data['values']=dict(BASE); data['last_event']=None; data['last_shared']=None
            else:
                last=data['last_event']
                if last and last['kind']==kind and 0<=now-last['at']<1: return data['event_id']
                data['values']=self._values(now)
                for key,delta in EVENTS[kind][0].items():
                    data['values'][key]=max(0,min(1,data['values'][key]+delta))
                data['last_event']=dict(kind=kind,at=now)
                if kind in ('replied','look','settle','appreciation','greeting'):
                    data['last_shared']=dict(kind=kind,at=now)
            data['updated_at']=now; data['event_id']+=1
            self._save(data); return data['event_id']

    def status(self, context=None):
        with self.lock:
            now=self.clock(); values=self._values(now)
            battery=((context or {}).get('body') or {}).get('battery') or {}
            low=battery.get('fresh') is True and (
                battery.get('reported_percent',100)<=25 or battery.get('voltage_v',100)<=13.3)
            if low: mood,reason='sleepy','The latest battery reading is low; safety shutdown is independent'
            elif values['confidence']<.4: mood,reason='uncertain','Recovering from a conversation-service error'
            elif values['warmth']>.65 and values['energy']>.55: mood,reason='delighted','Still enjoying your encouragement'
            elif values['curiosity']>.52: mood,reason='curious','Interested in what we are exploring'
            elif values['warmth']>.43: mood,reason='content','Settling into our shared time'
            else: mood,reason='calm','Comfortable being here without needing attention'
            last=copy.deepcopy(self.data['last_shared'])
            if last: last['age_s']=round(max(0,now-last['at']),1)
            return dict(name='Lumen',mood=mood,reason=reason,dimensions={k:round(v,3) for k,v in values.items()},
                event_id=self.data['event_id'],last_shared=last,memory_count=len(self.data['memories']),
                storage_error=self.storage_error,motion_enabled=False,
                expression_only=True,capabilities=context or {})

    def memories(self):
        with self.lock:
            return dict(revision=self.data['memory_revision'],items=copy.deepcopy(self.data['memories']),
                        storage_error=self.storage_error)

    def update_memory(self, payload):
        if not isinstance(payload,dict) or set(payload)-{'action','id','text','revision'}:
            raise ValueError('Unknown memory fields')
        if payload.get('action') not in ('add','update','delete'): raise ValueError('Unknown memory action')
        with self.lock:
            if type(payload.get('revision')) is not int or payload['revision']!=self.data['memory_revision']:
                raise MemoryConflict('Memories changed in another tab. Reload them before saving.')
            data=copy.deepcopy(self.data); action=payload['action']; text=payload.get('text')
            if action!='delete' and (not isinstance(text,str) or not 1<=len(text.strip())<=300):
                raise ValueError('Use a memory of 1–300 characters')
            if action=='add':
                if len(data['memories'])>=24: raise ValueError('Keep at most 24 approved memories')
                data['memories'].append(dict(id=uuid.uuid4().hex,text=text.strip(),updated_at=self.clock()))
            else:
                item=next((m for m in data['memories'] if m['id']==payload.get('id')),None)
                if item is None: raise ValueError('Memory not found')
                if action=='delete': data['memories'].remove(item)
                else: item.update(text=text.strip(),updated_at=self.clock())
            data['memory_revision']+=1; self._save(data)
            return self.memories()
