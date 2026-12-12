import ast, copy, math, unittest
from lidar_alignment import estimate_alignment
SEL={'center_rad':0.,'half_width_rad':.30,'range_min_m':.2,'range_max_m':3.}
REF={'reference_id':'r1','method':'survey','panel_id':'p1','body_normal_rad':.1,'uncertainty_rad':math.radians(2),'panel_side':'front','normal_convention':'from_robot_toward_panel'}
def scans(n=12,normal=0.,rho=1.2,center=0.,mutate=None):
 out=[]
 for k in range(n):
  stamp=100+.1*k; amin,inc,count=-.6,.01,120; rr=[]
  for i in range(count):
   a=amin+i*inc; d=(a-center+math.pi)%(2*math.pi)-math.pi; rr.append(rho/math.cos(a-normal) if abs(d)<=.3 else None)
  s={'ranges':rr,'angle_min':amin,'angle_increment':inc,'range_min':.05,'range_max':10.,'frame_id':'ld19','source_stamp_s':stamp,'scan_time':.05}
  r={'scan':s,'source_now_s':stamp+.2,'receipt_monotonic_s':stamp+10.2}
  if mutate: mutate(r,k)
  out.append(r)
 return out
def result(records=None,selection=SEL,reference=REF): return estimate_alignment(scans() if records is None else records,selection,reference)
class LidarAlignmentTests(unittest.TestCase):
 def assert_rejected(self,**kw):
  x=result(**kw); self.assertEqual(x.get('status'),'REJECTED'); self.assertIsNone(x.get('yaw_candidate_rad'))
 def test_success_contract(self):
  x=result(); self.assertEqual(x['status'],'DIAGNOSTIC_ONLY'); self.assertIsNotNone(x['yaw_candidate_rad'])
  for k in ('qualified','navigation_qualified','source_binding_verified','motion_authorized','tf_published'): self.assertFalse(x[k])
 def test_yaw_sign(self): self.assertAlmostEqual(result()['yaw_candidate_rad'],.1,delta=.02)
 def test_wrap_sector(self): self.assert_rejected(selection={**SEL,'center_rad':math.pi-.02})
 def test_wrap_normal(self): self.assertAlmostEqual(result(reference={**REF,'body_normal_rad':-math.pi/6})['yaw_candidate_rad'],-math.pi/6,delta=.02)
 def test_record_lower_bound(self): self.assert_rejected(records=scans(7))
 def test_record_upper_bound(self): self.assert_rejected(records=scans(41))
 def test_duplicate_source(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan'].__setitem__('source_stamp_s',100.) if k==4 else None))
 def test_backward_receipt(self): self.assert_rejected(records=scans(mutate=lambda r,k:r.__setitem__('receipt_monotonic_s',10.) if k==4 else None))
 def test_clock_drift(self): self.assert_rejected(records=scans(mutate=lambda r,k:r.__setitem__('source_now_s',r['source_now_s']+.1) if k==5 else None))
 def test_stale_capture_age(self): self.assert_rejected(records=scans(mutate=lambda r,k:r.__setitem__('source_now_s',r['source_now_s']+1) if k==3 else None))
 def test_scan_time_bound(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan'].__setitem__('scan_time',.51) if k==2 else None))
 def test_wrong_frame(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan'].__setitem__('frame_id','base_link') if k==1 else None))
 def test_nan_range(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan']['ranges'].__setitem__(50,float('nan')) if k==1 else None))
 def test_bool_metadata(self): self.assert_rejected(records=scans(mutate=lambda r,k:r.__setitem__('source_now_s',True) if k==1 else None))
 def test_huge_range(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan']['ranges'].__setitem__(50,10**100) if k==1 else None))
 def test_invalid_selection_width(self): self.assert_rejected(selection={**SEL,'half_width_rad':.01})
 def test_invalid_selection_range(self): self.assert_rejected(selection={**SEL,'range_min_m':3.1})
 def test_reference_missing(self): self.assert_rejected(reference={})
 def test_reference_side(self): self.assert_rejected(reference={**REF,'panel_side':'back'})
 def test_reference_180(self): self.assert_rejected(reference={**REF,'body_normal_rad':math.pi})
 def test_reference_zero_uncertainty(self): self.assert_rejected(reference={**REF,'uncertainty_rad':0})
 def test_foreground_outlier(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan']['ranges'].__setitem__(60,.25) if k==2 else None))
 def test_two_surfaces(self): self.assert_rejected(records=scans(mutate=lambda r,k:[r['scan']['ranges'].__setitem__(i,1.8/math.cos(-.2)) for i in range(65,75)] if k==2 else None))
 def test_long_missing_hole(self): self.assert_rejected(records=scans(mutate=lambda r,k:[r['scan']['ranges'].__setitem__(i,None) for i in range(50,70)] if k==2 else None))
 def test_motion_repeatability(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan']['ranges'].__setitem__(60,.8) if k==8 else None))
 def test_wrap_both_edges(self):
  # Raw angles straddle -pi/+pi; selection is circular, not linear.
  self.assert_rejected(selection={**SEL,'center_rad':math.pi-.02})
  self.assert_rejected(selection={**SEL,'center_rad':-math.pi+.02})
 def test_huge_metadata(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan'].__setitem__('angle_min',10**100) if k==2 else None))
 def test_reference_bool_uncertainty(self): self.assert_rejected(reference={**REF,'uncertainty_rad':True})
 def test_reference_numeric_string(self): self.assert_rejected(reference={**REF,'uncertainty_rad':'0.01'})
 def test_invalid_angular_extent(self): self.assert_rejected(records=scans(mutate=lambda r,k:r['scan'].__setitem__('angle_increment',.5) if k==2 else None))
 def test_source_clock_regression(self): self.assert_rejected(records=scans(mutate=lambda r,k:r.__setitem__('source_now_s',r['source_now_s']-.3) if k==6 else None))
 def test_immutable_inputs(self):
  a=scans(); b=copy.deepcopy(a); s=copy.deepcopy(SEL); f=copy.deepcopy(REF); result(a,s,f); self.assertEqual(a,b); self.assertEqual(s,SEL); self.assertEqual(f,REF)
 def test_no_hardware_imports_ast(self):
  with open('lidar_alignment.py') as f: tree=ast.parse(f.read())
  names={n.names[0].name for n in ast.walk(tree) if isinstance(n,ast.Import) and n.names}; self.assertFalse(names & {'serial','rospy','rclpy','socket','requests'})
 def test_sha256_fields(self):
  x=result(); self.assertRegex(x['source_sha256'],r'^[0-9a-f]{64}$'); self.assertRegex(x['reference_sha256'],r'^[0-9a-f]{64}$')
 def test_uncertainty_not_certified(self): self.assertIsNone(result()['uncertainty_components']['certified_total_rad'])
if __name__=='__main__': unittest.main()
