import json, math, random, unittest
from unittest.mock import patch
from kinect_plane_fit import fit_optical_plane, RESIDUAL_TOL

AUTH=("floor_qualified","geometry_usable","coverage_qualified","localization_qualified","navigation_valid","motion_authorized")
def cloud(n=80, fn=lambda x,z: 2.0):
    return [(x,fn(x,z),z) for i in range(n) for x,z in [((i%10-5)*.08, 2+(i//10-4)*.08)]]

class PlaneTests(unittest.TestCase):
 def test_horizontal(self):
  r=fit_optical_plane(cloud()); self.assertTrue(r['plane_fit_valid']); self.assertTrue(r['candidate_floor_compatible'])
 def test_tilted(self):
  r=fit_optical_plane(cloud(fn=lambda x,z:2+.25*x+.1*z)); self.assertTrue(r['plane_fit_valid'])
 def test_wall_not_floor(self):
  r=fit_optical_plane([(2,y,z) for i in range(80) for y,z in [((i%10-5)*.08,3+(i//10)*.03)] ]); self.assertFalse(r['candidate_floor_compatible'])
 def test_noise_outliers(self):
  p=cloud()+[(8,8,1),(7,-7,8),(9,4,2)]; r=fit_optical_plane(p); self.assertTrue(r['plane_fit_valid']); self.assertLess(r['inlier_count'],r['total'])
 def test_dominant_wall(self):
  wall=[(2,y,z) for i in range(100) for y,z in [((i%10-5)*.08,3+(i//10)*.03)]]; floor=cloud(20); r=fit_optical_plane(wall+floor); self.assertFalse(r['candidate_floor_compatible'])
 def test_bad_inputs(self):
  for p in [[], list(range(3)), [(0,0,2)]*32, [(0,0,2),(1,1,2)]*16, [(0,0,2),(1,1,2),(2,2,2)]*11, [(0,0,float('nan'))]*32, [(0,0,2)]*31, [(0,0,2)]*4097, [(True,0,2)]*32, [('x',0,2)]*32, [(0,0,0)]*32]:
   r=fit_optical_plane(p); self.assertFalse(r['plane_fit_valid'])
 def test_deterministic_json(self):
  a=fit_optical_plane(cloud()); b=fit_optical_plane(cloud()); self.assertEqual(a,b); json.dumps(a,allow_nan=False)
 def test_authority(self):
  r=fit_optical_plane(cloud()); self.assertTrue(all(r[k] is False for k in AUTH))
 def test_out_of_range(self): self.assertFalse(fit_optical_plane([(21,0,2)]*32)['plane_fit_valid'])
 def test_keys(self): self.assertEqual(set(fit_optical_plane(cloud())), {'plane_fit_valid','normal_optical','d','inlier_count','total','inlier_ratio','rms_residual_m','max_residual_m','candidate_floor_compatible',*AUTH})
 def test_final_consensus_statistics_match_reported_plane(self):
  rng=random.Random(4)
  points=[((i%20-10)*.08,1+rng.gauss(0,.014),1+(i//20)*.08) for i in range(200)]
  result=fit_optical_plane(points); self.assertTrue(result['plane_fit_valid'])
  residuals=[abs(sum(a*b for a,b in zip(result['normal_optical'],p))+result['d']) for p in points]
  residuals=[r for r in residuals if r<=RESIDUAL_TOL]
  self.assertEqual(result['inlier_count'],len(residuals))
  self.assertEqual(result['inlier_ratio'],len(residuals)/len(points))
  self.assertAlmostEqual(result['max_residual_m'],max(residuals))
  self.assertAlmostEqual(result['rms_residual_m'],math.sqrt(sum(r*r for r in residuals)/len(residuals)))
  self.assertLessEqual(result['max_residual_m'],RESIDUAL_TOL)
 def test_oblique_noisy_plane_normal_not_axis_fallback(self):
  rng=random.Random(8)
  points=[(x,1+.25*x+.1*z+rng.gauss(0,.003),z) for i in range(200)
          for x,z in [((i%20-10)*.08,1+(i//20)*.08)]]
  result=fit_optical_plane(points); self.assertTrue(result['plane_fit_valid'])
  expected=(-.25,1,-.1); norm=math.sqrt(sum(v*v for v in expected))
  dot=sum(a*b/norm for a,b in zip(result['normal_optical'],expected))
  self.assertGreater(dot,math.cos(math.radians(1)))
 def test_equal_floor_wall_ambiguity_rejects_input_orders(self):
  floor=cloud(80); wall=[(2,y,z) for i in range(80) for y,z in [((i%10-5)*.08,3+(i//10)*.08)]]
  mixed=floor+wall; shuffled=list(mixed); random.Random(7).shuffle(shuffled)
  for points in (mixed,wall+floor,list(reversed(mixed)),shuffled):
   with self.subTest(order=points[:2]): self.assertFalse(fit_optical_plane(points)['plane_fit_valid'])
 def test_equal_parallel_surfaces_are_ambiguous(self):
  floor=cloud(80); raised=[(x,y+.2,z) for x,y,z in floor]
  mixed=floor+raised; shuffled=list(mixed); random.Random(11).shuffle(shuffled)
  for points in (mixed,raised+floor,list(reversed(mixed)),shuffled):
   with self.subTest(order=points[:2]): self.assertFalse(fit_optical_plane(points)['plane_fit_valid'])
 def test_membership_cycle_rejects_with_bounded_refits(self):
  points=[((i%20-10)*.08,1+.01*(i%3-1),1+(i//20)*.08) for i in range(200)]
  count=[0]
  def oscillate(unused):
   count[0]+=1
   return ((0.,1.,0.),-(1+(.024 if count[0]%2 else -.024)))
  with patch('kinect_plane_fit._refit',side_effect=oscillate):
   self.assertFalse(fit_optical_plane(points)['plane_fit_valid'])
  self.assertEqual(count[0],9)

if __name__=='__main__': unittest.main()
