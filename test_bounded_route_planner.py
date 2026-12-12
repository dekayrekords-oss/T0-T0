import math
import unittest
from unittest.mock import patch
import bounded_route_planner as planner


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.grid = dict(session='s', frame_id='toto_map', age_s=.1, width=20, height=20,
                         resolution=.1, origin_x=0., origin_y=0., origin_yaw=0., cells=[0]*400)
        self.fp = [(-.02,-.02),(.02,-.02),(.02,.02),(-.02,.02)]
    def runp(self, a, b, **kw):
        return planner.plan_route(self.grid, self.fp, a, b, expected_session='s', **kw)
    def test_open_room_and_zero_authority(self):
        r=self.runp((.35,.35,0.), (.85,.85,0.))
        self.assertTrue(r['route_found']); self.assertFalse(r['motion_authorized']); self.assertGreater(len(r['poses']), 1)
    def test_detour_unknown_wall(self):
        for row in range(1,19): self.grid['cells'][row*20+8] = -1
        r=self.runp((.35,.35,0.), (1.25,.35,0.))
        self.assertFalse(r['route_found']); self.assertIn('No route', r['reason'])
    def test_budget_includes_connections(self):
        r=self.runp((.35,.35,0.), (1.25,.35,0.), remaining_budget_m=.2)
        self.assertFalse(r['route_found']); self.assertIn('budget', r['reason'].lower())
    def test_rotated_origin_and_stale_rejected(self):
        self.grid.update(origin_x=2., origin_y=3., origin_yaw=math.pi/2)
        r=self.runp((1.5,3.5,0.), (1.5,4.0,0.))
        self.assertTrue(r['route_found'])
        self.grid['age_s']=4.
        self.assertFalse(self.runp((1.5,3.5,0.), (1.5,4.0,0.))['route_found'])
    def test_cumulative_budget_cannot_be_reset(self):
        r=self.runp((.35,.35,0.), (.85,.35,0.), used_distance_m=1.4, remaining_budget_m=.5)
        self.assertFalse(r['route_found'])
        r=self.runp((.35,.35,0.), (.85,.35,0.), used_distance_m=1.4)
        self.assertFalse(r['route_found'])
    def test_detour_is_found_and_final_sweep_is_required(self):
        self.grid['cells'][5*20+7] = 100
        r=self.runp((.45,.55,0.), (1.05,.55,0.), clearance_m=0.)
        self.assertTrue(r['route_found'], r)
        self.assertGreater(r['planned_length_m'], .6)
        self.assertLessEqual(r['planned_length_m'], 1.524)
        with patch.object(planner.guard, 'check_path', return_value={'path_geometry_clear':False,'reason':'fixture sweep rejected'}):
            self.assertFalse(self.runp((.35,.35,0.), (.65,.35,0.))['route_found'])
    def test_search_and_collision_budget_fail_closed(self):
        with patch.object(planner, 'MAX_EXPANSIONS', 1):
            r=self.runp((.35,.35,0.), (.45,.35,0.))
            self.assertFalse(r['route_found']); self.assertIn('expansion budget', r['reason'])
        with patch.object(planner, 'MAX_SEARCH_CHECKS', 1):
            r=self.runp((.35,.35,0.), (.65,.35,0.))
            self.assertFalse(r['route_found']); self.assertIn('collision-check budget', r['reason'])
    def test_rotated_obstacle_indexes_local_grid(self):
        self.grid['cells'][5*20+7] = 100
        self.grid.update(origin_x=2., origin_y=3., origin_yaw=math.pi/2)
        r=self.runp((1.45,3.45,0.), (1.45,4.05,0.), clearance_m=0.)
        self.assertTrue(r['route_found'], r)
        self.assertGreater(r['planned_length_m'], .6)
    def test_invalid_budgets_and_same_pose(self):
        for value in (True, -.1, float('nan'), float('inf'), 10**1000):
            self.assertFalse(self.runp((.35,.35,0.), (.65,.35,0.), used_distance_m=value)['route_found'])
        r=self.runp((.35,.35,0.), (.35,.35,0.), used_distance_m=1.524)
        self.assertTrue(r['route_found']); self.assertEqual(r['planned_length_m'], 0.)
        r=self.runp((.35,.35,0.), (.3500000000005,.35,0.), used_distance_m=1.524)
        self.assertFalse(r['route_found'])
    def test_millimeter_grid_coalesces_without_skipping_sweep(self):
        self.grid.update(width=1300,height=10,resolution=.001,cells=[0]*13000)
        self.fp=[(-.0001,-.0001),(.0001,-.0001),(.0001,.0001),(-.0001,.0001)]
        r=self.runp((.0025,.0055,0.), (1.2025,.0055,0.), clearance_m=0.)
        self.assertTrue(r['route_found'], r)
        self.assertLessEqual(len(r['poses']), 4)
        self.assertAlmostEqual(r['planned_length_m'], 1.2)
        self.assertGreater(r['final_sweep_cell_checks'], 1000)
        # Extremely fine grids can exhaust the separate full-sweep budget.
        # Never split a verification to bypass its cumulative resource limit.
        self.grid.update(width=1600,cells=[0]*16000)
        r=self.runp((.0025,.0055,0.), (1.4025,.0055,0.), clearance_m=0.)
        self.assertFalse(r['route_found']); self.assertIn('sample budget', r['reason'])
    def test_exact_one_meter_budget_uses_integer_grid_cost(self):
        self.grid.update(width=110,height=10,resolution=.01,cells=[0]*1100)
        self.fp=[(-.001,-.001),(.001,-.001),(.001,.001),(-.001,.001)]
        r=self.runp((.025,.055,0.), (1.025,.055,0.), remaining_budget_m=1., clearance_m=0.)
        self.assertTrue(r['route_found'], r)
        self.assertLessEqual(r['planned_length_m'], 1.+planner.DISTANCE_EPS)


if __name__ == '__main__': unittest.main()
