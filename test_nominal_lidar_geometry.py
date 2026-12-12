import copy,math,unittest
from nominal_lidar_geometry import *
C={'reference_id':'factory-stock','provenance':'official nominal diagram; caller supplied','x_m':.0508,'y_m':0.,'yaw_rad':-math.pi/2,'uncertainty_rad':None}
class T(unittest.TestCase):
 def test_build(self):
  t=build_nominal_transform(C); self.assertFalse(t.navigation_qualified); self.assertIsNone(t.uncertainty_rad)
 def test_wrap(self): self.assertAlmostEqual(build_nominal_transform({**C,'yaw_rad':math.pi+.2}).yaw_rad,-math.pi+.2)
 def test_scan_and_unknown(self):
  t=build_nominal_transform(C); x=transform_scan({'ranges':[1.]*50,'angle_min':0.,'angle_increment':.01,'range_min':.01,'range_max':10.,'frame_id':'ld19'},t); self.assertAlmostEqual(x['endpoints'][0]['x_m'],.0508,places=5)
 def test_pose(self):
  t=build_nominal_transform({**C,'yaw_rad':0.}); p=conjugate_lidar_pose({'x_m':0.,'y_m':0.,'yaw_rad':0.},t); self.assertAlmostEqual(p['x_m'],0.); self.assertAlmostEqual(p['y_m'],0.)
 def test_immutable(self):
  c=copy.deepcopy(C); build_nominal_transform(c); self.assertEqual(c,C)
 def test_reject_bool(self): self.assertRaises(ValueError,build_nominal_transform,{**C,'x_m':True})
 def test_reject_missing(self): self.assertRaises(ValueError,build_nominal_transform,dict(C,x_m=None))
 def test_no_authority(self):
  t=build_nominal_transform(C); self.assertFalse(t.physical_reference_verified); self.assertFalse(t.motion_authorized); self.assertFalse(t.tf_published)
 def test_quarter_turn_oracle(self):
  t=build_nominal_transform({**C,'yaw_rad':-math.pi/2}); p=conjugate_lidar_pose({'x_m':1.,'y_m':0.,'yaw_rad':0.},t); self.assertAlmostEqual(p['x_m'],0.,places=6); self.assertAlmostEqual(p['y_m'],-1.,places=6)
 def test_nonzero_lever_arm_rotation(self):
  t=build_nominal_transform({**C,'yaw_rad':math.pi/2,'x_m':.2,'y_m':.3}); p=conjugate_lidar_pose({'x_m':0.,'y_m':0.,'yaw_rad':math.pi/2},t); self.assertAlmostEqual(p['x_m'],.5,places=6); self.assertAlmostEqual(p['y_m'],.1,places=6)
 def test_identity_any_mount(self):
  t=build_nominal_transform({**C,'yaw_rad':1.2,'x_m':1.,'y_m':-1.}); self.assertEqual(conjugate_lidar_pose({'x_m':0.,'y_m':0.,'yaw_rad':0.},t)['yaw_rad'],0.)
 def test_pose_output_flags(self): self.assertFalse(conjugate_lidar_pose({'x_m':0.,'y_m':0.,'yaw_rad':0.},build_nominal_transform(C))['tf_published'])
 def test_direct_constructor_poison(self):
  with self.assertRaises(ValueError): NominalTransform('x','x',0,0,0,motion_authorized=True)
 def test_direct_constructor_nan(self): self.assertRaises(ValueError,NominalTransform,'x','x',float('nan'),0,0,None)
 def test_wrong_transform_dict(self): self.assertRaises(ValueError,conjugate_lidar_pose,{'x_m':0.,'y_m':0.,'yaw_rad':0.},dict(build_nominal_transform(C).__dict__))
 def test_huge_integer(self): self.assertRaises(ValueError,build_nominal_transform,{**C,'x_m':10**1000})
 def test_negative_uncertainty(self): self.assertRaises(ValueError,build_nominal_transform,{**C,'uncertainty_rad':-1})
 def test_bad_frame(self): self.assertRaises(ValueError,transform_scan,{'ranges':[1.]*50,'angle_min':0.,'angle_increment':.01,'range_min':.01,'range_max':10.,'frame_id':'base'},build_nominal_transform(C))
 def test_bad_angle_min(self): self.assertRaises(ValueError,transform_scan,{'ranges':[1.]*50,'angle_min':10**9,'angle_increment':.01,'range_min':.01,'range_max':10.,'frame_id':'ld19'},build_nominal_transform(C))
 def test_bad_angle_increment(self): self.assertRaises(ValueError,transform_scan,{'ranges':[1.]*50,'angle_min':0.,'angle_increment':1.,'range_min':.01,'range_max':10.,'frame_id':'ld19'},build_nominal_transform(C))
 def test_out_of_range(self): self.assertRaises(ValueError,transform_scan,{'ranges':[1.]*49,'angle_min':0.,'angle_increment':.01,'range_min':.01,'range_max':10.,'frame_id':'ld19'},build_nominal_transform(C))
 def test_unknown_preserved(self):
  x=transform_scan({'ranges':[None]*50,'angle_min':0.,'angle_increment':.01,'range_min':.01,'range_max':10.,'frame_id':'ld19'},build_nominal_transform(C)); self.assertEqual(x['endpoints'].count(None),50)
 def test_pose_schema(self): self.assertRaises(ValueError,conjugate_lidar_pose,{'x_m':0.,'y_m':0.},build_nominal_transform(C))
 def test_scan_bool_range(self): self.assertRaises(ValueError,transform_scan,{'ranges':[True]+[1.]*49,'angle_min':0.,'angle_increment':.01,'range_min':.01,'range_max':10.,'frame_id':'ld19'},build_nominal_transform(C))
 def test_config_extra(self): self.assertRaises(ValueError,build_nominal_transform,{**C,'extra':1})
 def test_config_string_number(self): self.assertRaises(ValueError,build_nominal_transform,{**C,'x_m':'0.1'})
 def test_input_immutable_pose(self):
  p={'x_m':1.,'y_m':2.,'yaw_rad':.3}; q=dict(p); conjugate_lidar_pose(p,build_nominal_transform(C)); self.assertEqual(p,q)
 def test_direct_bad_reference(self): self.assertRaises(ValueError,NominalTransform,None,'p',0.,0.,0.,None)
 def test_direct_control_provenance(self): self.assertRaises(ValueError,NominalTransform,'id','bad\nvalue',0.,0.,0.,None)
 def test_direct_bad_uncertainty(self): self.assertRaises(ValueError,NominalTransform,'id','p',0.,0.,0.,0.)
 def test_direct_yaw_normalizes(self): self.assertAlmostEqual(NominalTransform('id','p',0.,0.,math.pi+.4,None).yaw_rad,-math.pi+.4)
if __name__=='__main__': unittest.main()
