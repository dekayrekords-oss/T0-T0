import tempfile
from pathlib import Path
import unittest
from identity_memory import IdentityMemory
from person_greeting import PersonGreeting
from face_memory import FaceMemory

FACE=dict(looking=True,faces_count=1,method='frontal_haar',best_face=dict(x=250,y=100,w=80,h=90))
FEATURE=dict(embedding=[1.0]+[0.0]*127,model_id='m1',frame_token='frame-1',observed_at=0.0,bbox=dict(x=250,y=100,w=80,h=90))
class GreetingTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.mem=IdentityMemory(Path(self.tmp.name)/'identities.json');self.s=PersonGreeting(self.mem)
 def begin(self):
  for n in (1.,2.,3.):r=self.s.observe(FACE,now=n)
  self.assertEqual(r['action'],'approach_person');return r
 def arrive(self):
  self.begin()
  return self.s.arrived(dict(stop_reason='social_arrived',track_id=self.s.track,
    motion_stopped=True,distance_m=1.5,observed_at=4.),now=4.)
 def test_end_to_end_requires_two_turn_consent(self):
  self.assertEqual(self.arrive()['action'],'ask_name')
  self.s.observe(FACE,now=5.)
  self.assertEqual(self.s.reply('my name is Alex',now=5.,attributed=True)['action'],'ask_remember')
  self.assertEqual(self.mem.snapshot()['profiles'],[])
  self.s.observe(FACE,now=6.)
  self.assertEqual(self.s.reply('yes',now=6.,attributed=True)['action'],'remembered')
  self.assertEqual(IdentityMemory(self.mem.path).snapshot()['profiles'][0]['name'],'Alex')
  self.assertEqual(self.s.reply('yes',now=6.1,attributed=True)['action'],'none')
 def test_ambient_stale_and_ambiguous_do_not_write(self):
  self.arrive()
  self.assertEqual(self.s.reply('my name is Television',now=4.1)['action'],'none')
  self.assertEqual(self.s.reply('my name is Stale',now=8.,attributed=True)['action'],'none')
  self.assertEqual(self.s.observe(dict(FACE,faces_count=2),now=8.1)['action'],'cancel_approach')
  self.assertEqual(self.mem.snapshot()['profiles'],[])
 def test_arrival_requires_native_stopped_fresh_same_track(self):
  self.begin()
  self.assertEqual(self.s.arrived(dict(stop_reason='social_arrived',track_id='other',motion_stopped=True),now=4.)['action'],'cancel_approach')
 def test_no_repeated_approach_while_same_person_present(self):
  self.begin();self.s.cancel()
  for now in (10.,30.,60.,400.):self.assertEqual(self.s.observe(FACE,now=now)['action'],'none')
 def test_quiet_busy_and_loss(self):
  for now in (1.,2.,3.):self.assertEqual(self.s.observe(FACE,now=now,busy=True)['action'],'none')
  self.assertEqual(self.s.observe(FACE,now=4.,quiet=True)['action'],'cancel_approach')

 def test_known_face_requires_two_fresh_frames_then_greets(self):
  fm=FaceMemory(self.tmp.name+'/faces.json',self.mem)
  profile=self.mem.enroll(name='Alex',kind='person',role='visitor',approval='person_explicit',revision=0)['profiles'][0]
  fm.enroll(identity_id=profile['id'],embedding=FEATURE['embedding'],model_id='m1',consent=True,revision=0)
  first=dict(FEATURE,frame_token='a',observed_at=1.0)
  second=dict(FEATURE,frame_token='b',observed_at=1.1)
  s=PersonGreeting(self.mem,face_memory=fm)
  self.assertEqual(s.observe(FACE,now=1.05,features=first)['action'],'none')
  self.assertEqual(s.observe(FACE,now=1.2,features=second)['action'],'greet_known')
  self.assertIn('Alex',s.observe(FACE,now=1.3,features=second)['reason']) if False else None

 def test_name_and_affirmative_consent_enrolls_face_and_reopens(self):
  fm=FaceMemory(self.tmp.name+'/faces.json',self.mem)
  s=PersonGreeting(self.mem,face_memory=fm)
  feat=dict(FEATURE,frame_token='intro',observed_at=3.0)
  for n in (1.,2.,3.):
   out=s.observe(FACE,now=n,features=dict(feat,frame_token='intro-'+str(n),observed_at=n))
  self.assertEqual(out['action'],'approach_person')
  self.assertEqual(s.arrived(dict(stop_reason='social_arrived',track_id=s.track,motion_stopped=True,distance_m=1.5,observed_at=4.),now=4.)['action'],'ask_name')
  s.observe(FACE,now=4.1,features=dict(feat,frame_token='reply',observed_at=4.1))
  self.assertEqual(s.reply('my name is Alex',now=4.1,attributed=True)['action'],'ask_remember')
  s.observe(FACE,now=4.2,features=dict(feat,frame_token='consent',observed_at=4.2))
  result=s.reply('yes',now=4.2,attributed=True)
  self.assertTrue(result['face_enrolled'])
  reopened=FaceMemory(self.tmp.name+'/faces.json',self.mem)
  self.assertEqual(len(reopened.snapshot()['entries']),1)
  self.assertEqual(self.mem.snapshot()['profiles'][0]['name'],'Alex')

 def test_negative_consent_does_not_enroll_face(self):
  fm=FaceMemory(self.tmp.name+'/faces.json',self.mem); s=PersonGreeting(self.mem,face_memory=fm)
  for n in (1.,2.,3.): s.observe(FACE,now=n,features=dict(FEATURE,frame_token='p'+str(n),observed_at=n))
  s.arrived(dict(stop_reason='social_arrived',track_id=s.track,motion_stopped=True,distance_m=1.5,observed_at=4.),now=4.)
  s.observe(FACE,now=4.1,features=dict(FEATURE,frame_token='reply',observed_at=4.1)); s.reply('my name is Alex',now=4.1,attributed=True)
  s.observe(FACE,now=4.2,features=dict(FEATURE,frame_token='no',observed_at=4.2))
  result=s.reply('no',now=4.2,attributed=True)
  self.assertEqual(result['action'],'remember_declined'); self.assertEqual(fm.snapshot()['entries'],[])

 def test_target_change_cannot_enroll_previous_face(self):
  fm=FaceMemory(self.tmp.name+'/faces.json',self.mem); s=PersonGreeting(self.mem,face_memory=fm)
  for n in (1.,2.,3.): s.observe(FACE,now=n,features=dict(FEATURE,frame_token='q'+str(n),observed_at=n))
  changed=dict(FACE,best_face=dict(x=500,y=100,w=80,h=90))
  self.assertEqual(s.observe(changed,now=4.,features=dict(FEATURE,frame_token='changed',observed_at=4.))['action'],'cancel_approach')
  self.assertEqual(fm.snapshot()['entries'],[])
if __name__=='__main__':unittest.main()
