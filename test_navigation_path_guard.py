import copy
import math
import unittest
from unittest.mock import patch
import navigation_path_guard as guard


class Tests(unittest.TestCase):
    def setUp(self):
        self.grid=dict(session='s',frame_id='toto_map',age_s=.1,width=50,height=50,
            resolution=.1,origin_x=0.,origin_y=0.,origin_yaw=0.,cells=[0]*2500)
        self.footprint=[(-.1,-.1),(.1,-.1),(.1,.1),(-.1,.1)]

    def check(self,poses,grid=None,footprint=None,clearance=.0):
        result=guard.check_path(grid or self.grid,self.footprint if footprint is None else footprint,
            dict(session='s',frame_id='toto_map',poses=poses),expected_session='s',clearance_m=clearance)
        self.assertFalse(result['motion_authorized'])
        return result

    def test_clear_corridor_and_single_pose(self):
        for poses in ([(2.,2.,0.)],[(2.,2.,0.),(3.,2.,0.)]):
            self.assertTrue(self.check(poses)['path_geometry_clear'])

    def test_obstacle_between_clear_endpoints(self):
        self.grid['cells'][10*50+12]=100
        footprint=[(-.02,-.02),(.02,-.02),(.02,.02),(-.02,.02)]
        a,b=(1.05,1.05,0.),(1.45,1.05,0.)
        self.assertTrue(self.check([a],footprint=footprint)['path_geometry_clear'])
        self.assertTrue(self.check([b],footprint=footprint)['path_geometry_clear'])
        self.assertFalse(self.check([a,b],footprint=footprint)['path_geometry_clear'])

    def test_rotating_corner_collision_between_clear_endpoints(self):
        self.grid['cells'][22*50+22]=100
        footprint=[(-.4,-.1),(.4,-.1),(.4,.1),(-.4,.1)]
        a,b=(2.5,2.5,0.),(2.5,2.5,math.pi/2)
        self.assertTrue(self.check([a],footprint=footprint)['path_geometry_clear'])
        self.assertTrue(self.check([b],footprint=footprint)['path_geometry_clear'])
        result=self.check([a,b],footprint=footprint)
        self.assertFalse(result['path_geometry_clear'])
        self.assertEqual(result['blocked_cell'],[22,22])

    def test_unknown_and_uncertain_cells_block(self):
        for value in (-1,1,64,100):
            self.grid['cells'][20*50+20]=value
            with self.subTest(value=value):self.assertFalse(self.check([(2.05,2.05,0.)])['path_geometry_clear'])

    def test_exact_cell_boundary_blocks_contact(self):
        self.grid['cells'][20*50+10]=100
        result=self.check([(1.2,2.05,0.)])
        self.assertFalse(result['path_geometry_clear'])
        self.assertEqual(result['blocked_cell'],[10,20])

    def test_clearance_inflation(self):
        self.grid['cells'][20*50+22]=100
        self.assertTrue(self.check([(2.05,2.05,0.)])['path_geometry_clear'])
        self.assertFalse(self.check([(2.05,2.05,0.)],clearance=.06)['path_geometry_clear'])

    def test_map_boundary_exterior_and_nonfinite_path(self):
        for pose in ((.1,1.,0.),(-1.,1.,0.),(4.9,1.,0.),(2.,2.,float('nan')),
                     (2.,2.,float('inf')),(True,2.,0.)):
            with self.subTest(pose=pose):self.assertFalse(self.check([pose])['path_geometry_clear'])

    def test_rotated_map_origin_is_used(self):
        self.grid.update(origin_x=5.,origin_y=5.,origin_yaw=math.pi/2)
        self.assertTrue(self.check([(3.,7.,math.pi/2)])['path_geometry_clear'])
        self.grid['origin_yaw']=0.
        self.assertFalse(self.check([(3.,7.,math.pi/2)])['path_geometry_clear'])

    def test_stale_malformed_or_changed_map_fails_closed(self):
        for change in (dict(age_s=3.001),dict(age_s=-.1),dict(age_s=float('nan')),
                       dict(age_s=True),dict(session='old'),dict(frame_id='odom'),
                       dict(origin_yaw=None),dict(width=True),dict(cells=[]),
                       dict(resolution=0.),dict(resolution=float('inf'))):
            with self.subTest(change=change):
                grid={**self.grid,**change}
                self.assertFalse(self.check([(2.,2.,0.)],grid=grid)['path_geometry_clear'])
        for value in (True,None,-2,101,1.5):
            grid=copy.deepcopy(self.grid);grid['cells'][0]=value
            self.assertFalse(self.check([(2.,2.,0.)],grid=grid)['path_geometry_clear'])

    def test_invalid_footprint_and_empty_path(self):
        for footprint in ([],[(0,0),(1,0),(2,0)],[(0,0),(1,0),(1,1),(0,0)],
                          [(0,0),(1,0),(.1,.1),(1,1),(0,1)],
                          [(1,1),(2,1),(2,2),(1,2)]):
            with self.subTest(footprint=footprint):
                self.assertFalse(self.check([(2.,2.,0.)],footprint=footprint)['path_geometry_clear'])
        self.assertFalse(self.check([])['path_geometry_clear'])

    def test_path_frame_or_session_mismatch(self):
        for change in (dict(session='old'),dict(frame_id='base_footprint')):
            result=guard.check_path(self.grid,self.footprint,
                {**dict(session='s',frame_id='toto_map',poses=[(2.,2.,0.)]),**change},
                expected_session='s')
            self.assertFalse(result['path_geometry_clear'])

    def test_noncanonical_and_extreme_angles_fail_closed(self):
        for yaw in (math.pi+1e-6,-math.pi-1e-6,1e308,-1e308):
            with self.subTest(yaw=yaw):
                self.assertFalse(self.check([(2.,2.,yaw)])['path_geometry_clear'])
                grid={**self.grid,'origin_yaw':yaw}
                self.assertFalse(self.check([(2.,2.,0.)],grid=grid)['path_geometry_clear'])
        for yaw in (-math.pi,math.pi):
            self.assertTrue(self.check([(2.,2.,yaw)])['path_geometry_clear'])

    def test_huge_coordinates_reject_loss_of_subcell_precision(self):
        for coordinate in (10000.1,-10000.1,1e15,-1e15,1e308):
            with self.subTest(coordinate=coordinate):
                self.assertFalse(self.check([(coordinate,2.,0.)])['path_geometry_clear'])
                self.assertFalse(self.check([(2.,coordinate,0.)])['path_geometry_clear'])
                grid={**self.grid,'origin_x':coordinate}
                self.assertFalse(self.check([(2.,2.,0.)],grid=grid)['path_geometry_clear'])

    def test_shortest_yaw_arc_and_clockwise_footprint(self):
        self.assertTrue(self.check([(2.,2.,math.pi-.01),(2.,2.,-math.pi+.01)],
                                  footprint=list(reversed(self.footprint)))['path_geometry_clear'])

    def test_resource_limits_fail_closed(self):
        with patch.object(guard,'MAX_SAMPLES',2):
            result=self.check([(2.,2.,0.),(3.,2.,0.)])
            self.assertFalse(result['path_geometry_clear']);self.assertIn('budget',result['reason'])
        with patch.object(guard,'MAX_CELL_CHECKS',1):
            result=self.check([(2.,2.,0.)])
            self.assertFalse(result['path_geometry_clear']);self.assertIn('budget',result['reason'])


if __name__=='__main__':unittest.main()
