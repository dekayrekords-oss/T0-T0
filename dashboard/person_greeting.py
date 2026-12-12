"""Person greeting state machine used by the native listener.

Movement is an explicit request to the existing navigator. A successful task
result plus a fresh single-person sighting is required before asking a name.
"""
import math
import re
import uuid
from social_runtime import SocialRuntime
from face_association import same_appearance, same_face_bbox, validate_appearance


class PersonGreeting:
    def __init__(self, memory, *, face_memory=None):
        self.runtime = SocialRuntime(memory)
        self.face_memory = face_memory
        self.face_sample = None
        self.appearance = None
        self.face_consent_requested = False
        self.track = None
        self.box = None
        self.last_seen = None
        self.sequence = 0
        self.hits = 0
        self.state = 'idle'
        self.cooldown_until = 0.0
        self.prompt_at = None
        self.arrival_distance = None
        self.last_now = -1.0

    def _none(self, reason='waiting'):
        return dict(action='none', reason=reason)

    def cancel(self, reason='cancelled'):
        if self.track in self.runtime.coordinator.tracks:
            self.runtime.lost(self.track)
        self.state = 'done'
        self.face_sample = None
        self.appearance = None
        self.hits = 0
        return dict(action='cancel_approach', reason=reason)

    def observe(self, face, *, now, busy=False, quiet=False, features=None):
        if type(now) not in (int,float) or not math.isfinite(now) or now < self.last_now:
            return self.cancel('invalid_clock')
        self.last_now = now
        if quiet:
            return self.cancel('quiet')
        valid = (isinstance(face, dict) and type(face.get('faces_count')) is int
                 and face['faces_count'] == 1 and face.get('looking') is True
                 and face.get('method') in ('frontal_haar','frontal_haar_gamma','profile_haar','profile_haar_flipped')
                 and isinstance(face.get('best_face'), dict))
        if not valid:
            if self.state in ('naming','consent','approaching'):
                return self.cancel('target_lost_or_ambiguous')
            self.hits = 0
            return self._none('no_single_person')
        bf=face['best_face']
        try:
            box=tuple(float(bf[k])/d for k,d in zip(('x','y','w','h'),(640,480,640,480)))
        except (ValueError,TypeError,KeyError):
            return self.cancel('invalid_face')
        x,y,w,h=box
        if not all(math.isfinite(v) for v in box) or min(x,y)<0 or min(w,h)<=0 or x+w>1 or y+h>1:
            return self.cancel('invalid_face')
        gap = now-self.last_seen if self.last_seen is not None else 1e9
        if self.state == 'done' and gap < 60.0:
            self.last_seen=now
            return self._none('encounter_already_handled')
        if self.box and gap < 6 and max(abs(a-b) for a,b in zip(box,self.box))>.22:
            return self.cancel('target_changed')
        self.last_seen=now
        self.box=box
        if self.track is None or gap >= 60:
            self.track=uuid.uuid4().hex
            self.face_sample=None
            self.appearance=None
        if self.appearance is not None:
            if not isinstance(features, dict):
                return self.cancel('target_appearance_missing') if self.state in ('approaching','naming','consent') else self._none('appearance_missing')
            try:
                if 'bbox' not in features or not same_face_bbox(bf, features, threshold=.3):
                    raise ValueError('appearance face box mismatch')
                current = validate_appearance(features, now)
            except (ValueError, TypeError):
                return self.cancel('target_appearance_invalid') if self.state in ('approaching','naming','consent') else self._none('appearance_invalid')
            if not same_appearance(self.appearance, current, now=now):
                return self.cancel('target_appearance_changed')
            features = current
        elif isinstance(features, dict):
            try:
                if 'bbox' in features and not same_face_bbox(bf, features, threshold=.3):
                    raise ValueError('appearance face box mismatch')
                self.appearance = validate_appearance(features, now)
                features = self.appearance
            except (ValueError, TypeError):
                features = None
        if isinstance(features,dict) and self.face_memory is not None:
            try:
                match=self.face_memory.match(embedding=features['embedding'],model_id=features['model_id'],
                    frame_token=features['frame_token'],observed_at=features['observed_at'],track_id=self.track,now=now)
                self.face_sample=dict(features)
                if match.get('status')=='match' and self.state not in ('naming','consent','approaching'):
                    profile=next(p for p in self.runtime.coordinator.memory.snapshot()['profiles'] if p['id']==match['identity_id'])
                    self.state='done'
                    return dict(action='greet_known',text='Hello, '+profile['name']+'!',identity_id=profile['id'])
            except (ValueError,KeyError,RuntimeError,StopIteration):
                self.face_sample=None
        if self.state in ('naming','consent'):
            if now-self.prompt_at > 45:
                return self.cancel('reply_timeout')
            self.sequence+=1
            self.runtime.observe(track_id=self.track,kind='person',distance_m=self.arrival_distance,
                observed_at=now,sequence=self.sequence,now=now)
            return self._none('awaiting_reply')
        if self.state=='approaching':
            return self._none('approaching')
        if busy or now<self.cooldown_until:
            self.hits=0
            return self._none('controller_busy_or_cooldown')
        self.hits = self.hits+1 if gap<=6 else 1
        if self.hits<3:
            return self._none('confirming_person')
        self.sequence=0
        self.state='approaching'
        self.cooldown_until=now+300
        return dict(action='approach_person',track_id=self.track,box=box,appearance=dict(features) if isinstance(features,dict) else None,
                    navigator_args=['--introduce-person','--social-track-id',self.track,
                    '--social-target-box',*[str(v) for v in box], '--max-total-m','1.524',
                    '--max-segments','24','--step-m','0.15','--speed-mm-s','100'])

    def arrived(self, result, *, now):
        if (self.state!='approaching' or not isinstance(result,dict)
                or result.get('stop_reason')!='social_arrived'
                or result.get('track_id')!=self.track
                or result.get('motion_stopped') is not True):
            return self.cancel('approach_not_confirmed')
        distance=result.get('distance_m')
        stamp=result.get('observed_at')
        if (type(distance) not in (int,float) or not 1.0<distance<=1.65
                or type(stamp) not in (int,float) or not 0<=now-stamp<=1.0):
            return self.cancel('arrival_stale_or_invalid')
        self.state='naming';self.prompt_at=now
        self.arrival_distance=distance
        self.last_seen=now;self.sequence+=1
        return self.runtime.observe(track_id=self.track,kind='person',distance_m=distance,
            observed_at=now,sequence=self.sequence,now=now)

    def reply(self,text,*,now,attributed=False):
        if self.state not in ('naming','consent'):
            return self._none('no_question_pending')
        if (attributed is not True or self.last_seen is None or not 0<=now-self.last_seen<=1.0
                or not 0<=now-self.prompt_at<=45):
            return self._none('reply_not_attributed')
        if not isinstance(text,str) or len(text)>160:
            return self._none('invalid_reply')
        text=text.strip().rstrip('.!?')
        if re.fullmatch(r"(?:(?:hey )?toto[, ]+)?(?:stop|be quiet|leave me alone|no thanks)",text,re.I):
            return self.cancel('dismissed')
        if self.state=='naming':
            match=re.fullmatch(r"(?:(?:hey )?toto[, ]+)?(?:my name is|call me|i am|i'm) ([\w '\-]{1,60})",text,re.I)
            if not match:
                return dict(action='repeat_name',text="What name would you like me to remember? Say 'my name is', then your name.")
            name=match.group(1).strip()
            result=self.runtime.name_reply(track_id=self.track,name=name,now=now,addressed_track_id=self.track)
            self.state='consent'
            self.face_consent_requested = self.face_memory is not None and self.face_sample is not None
            if self.face_consent_requested:
                result['text']='May I remember your name and face so I can recognize you next time?'
            return result
        if re.fullmatch(r'(?:yes|yes please|yes remember me|please do|you may)',text,re.I):
            self.runtime.consent_reply(track_id=self.track,affirmative=True,now=now,addressed_track_id=self.track)
            result=self.runtime.confirm_remember(track_id=self.track,now=now)
            self.state='done'
            result['text']=f"Lovely to meet you, {result['name']}. I'll remember your name."
            result['face_enrolled']=False
            if self.face_consent_requested and self.face_sample is not None:
                try:
                    if not 0 <= now-self.face_sample['observed_at'] <= .5:
                        raise ValueError('Face sample expired')
                    self.face_memory.enroll(identity_id=result['identity_id'],embedding=self.face_sample['embedding'],
                        model_id=self.face_sample['model_id'],consent=True,revision=self.face_memory.snapshot()['revision'])
                    result['face_enrolled']=True
                    result['text']=f"Lovely to meet you, {result['name']}. I'll remember you for next time."
                except (ValueError,KeyError,RuntimeError):
                    result['text'] += ' Face enrollment did not finish; we can try that later.'
            self.face_sample=None
            return result
        if re.fullmatch(r'(?:no|no please|do not|don\x27t|no thank you)',text,re.I):
            self.runtime.consent_reply(track_id=self.track,affirmative=False,now=now,addressed_track_id=self.track)
            self.state='done'
            return dict(action='remember_declined',text="Of course. We can keep it casual.",durable_memory_changed=False)
        return dict(action='repeat_permission',text='May I remember your name? Please say yes or no.')
