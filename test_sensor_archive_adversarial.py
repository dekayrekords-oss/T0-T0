import os,json,tempfile,unittest
from unittest.mock import patch
from test_sensor_archive_session import Rig,image
import sensor_archive_session as sm
class AdversarialSession(unittest.TestCase):
 def setUp(self): self.t=tempfile.TemporaryDirectory(); self.r=Rig(self.t.name)
 def tearDown(self): self.r.close(); self.t.cleanup()
 def test_symlink_hardlink_missing_payloads(self):
  for i,mode in enumerate(('symlink','hardlink','missing')):
   sub=__import__('pathlib').Path(self.t.name)/mode; sub.mkdir(); rr=Rig(sub); s,receipt=rr.complete(); p=s.path/'01-depth.bin'; p.unlink()
   if mode=='symlink': p.symlink_to(s.path/'02-scan.bin')
   if mode=='hardlink': os.link(s.path/'02-scan.bin',p)
   with self.assertRaises((ValueError,OSError)): sm.verify_archive(s.path,receipt['manifest_sha256'])
   rr.close()
 def test_unknown_file(self):
  s,r=self.r.complete(); (s.path/'junk').write_bytes(b'x')
  with self.assertRaises(ValueError): sm.verify_archive(s.path,r['manifest_sha256'])
 def test_repinned_authority(self):
  s,r=self.r.complete(); p=s.path/'manifest.json'; o=json.loads(p.read_text()); o['authority']['motion_authorized']=True; p.write_bytes(sm.json_bytes(o))
  with self.assertRaises(ValueError): sm.verify_archive(s.path,sm.digest(p.read_bytes()))
 def test_repinned_observer_and_counts(self):
  for i,(key,val) in enumerate([('observer_sequence',True),('header_plausibility_receipts',{'depth':True,'scan':1})]):
   s=self.r.start(suffix='tamper%02d'%i)
   self.r.receive(s,'depth'); self.r.receive(s,'scan'); s.seal(); p=s.path/'manifest.json'; o=json.loads(p.read_text());
   if key=='observer_sequence': o['records'][0][key]=val
   else: o[key]=val
   p.write_bytes(sm.json_bytes(o))
   with self.assertRaises(ValueError): sm.verify_archive(s.path,sm.digest(p.read_bytes()))
   self.r.close(); self.r=Rig(self.t.name)
 def test_attempt_schema_tamper(self):
  s=self.r.start(); p=s.path/'attempt.json'; o=json.loads(p.read_text()); o['schema']='evil'; p.write_bytes(sm.json_bytes(o)); self.r.receive(s,'depth'); self.r.receive(s,'scan')
  with self.assertRaises(ValueError): s.seal()
 def test_runtime_post_write_change(self):
  s=self.r.start(); oldwrite=sm._write_at
  def write(fd,name,payload):
   oldwrite(fd,name,payload)
   if name.endswith('.bin'): self.r.updates={'fault_active':False}
  with patch.object(sm,'_write_at',write):
   with self.assertRaises(ValueError): s.receive('depth',image())
  self.assertFalse(s.completed)
 def test_stale_excluded(self):
  s=self.r.start(); self.r.source+=2_000_000_000; s.receive('scan',__import__('test_sensor_archive_session').scan()); self.assertEqual(s.counts['scan'],0)
 def test_seal_not_repeatable(self):
  s,r=self.r.complete()
  before={p.name:p.read_bytes() for p in s.path.iterdir()}
  with self.assertRaises(ValueError): s.seal()
  self.assertEqual(before,{p.name:p.read_bytes() for p in s.path.iterdir()})
  self.assertNotIn('failure.json',before)
  self.assertTrue(sm.verify_archive(s.path,r['manifest_sha256'])['verified_offline_integrity'])
if __name__=='__main__': unittest.main()
