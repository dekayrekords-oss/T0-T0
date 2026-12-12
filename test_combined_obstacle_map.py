import copy
import unittest
from combined_obstacle_map import merge_obstacle_layers

S = dict(session='s', frame_id='map', reference_id='r', width=2, height=2,
         resolution=.1, origin_x=0., origin_y=0., origin_yaw=0.)

def layer(source, cells=None, **kw):
    x = dict(source=source, **S, age_s=.1, cells=[-1, -1, -1, -1] if cells is None else cells,
             binding={'kind':'explicit_model_grid_binding','binding_id':source+'-id'})
    x.update(kw); return x

def all_layers():
    return [layer('lidar',[100,-1,-1,-1]), layer('kinect',[-1,100,-1,-1]),
            layer('tof_left',[-1,-1,100,-1]), layer('tof_right',[-1,-1,-1,100])]

class CombinedTests(unittest.TestCase):
    def call(self, ls): return merge_obstacle_layers(ls, expected_session='s', expected_frame='map', expected_reference='r')
    def test_union_and_unknown(self):
        out=self.call(all_layers()); self.assertTrue(out['complete']); self.assertEqual(out['merged_grid']['cells'],[100]*4); self.assertEqual(out['merged_grid']['free_cells'],0)
    def test_missing_each_source_is_partial(self):
        for i in range(4):
            out=self.call(all_layers()[:i]+all_layers()[i+1:]); self.assertIsNone(out['merged_grid']); self.assertIn(['lidar','kinect','tof_left','tof_right'][i],out['missing_sources'])
    def test_invalid_is_atomic(self):
        for edit in ({'cells':[0,-1,-1,-1]}, {'source':'bad'}, {'session':'x'}, {'origin_x':1}, {'resolution':.2}, {'age_s':.6}, {'binding':{}}):
            ls=all_layers(); ls[0].update(edit); out=self.call(ls); self.assertIsNone(out['merged_grid']); self.assertEqual(out['received_sources'],[])
    def test_each_source_stale_and_max_age_is_conservative(self):
        for i in range(4):
            ls=all_layers(); ls[i]['age_s']=.501
            out=self.call(ls); self.assertIsNone(out['merged_grid'])
        ls=all_layers(); ls[0]['age_s']=.5; ls[1]['age_s']=.2
        out=self.call(ls); self.assertEqual(out['merged_grid']['age_s'],.5)
    def test_duplicate_and_poisoned_authority(self):
        ls=all_layers(); ls[1]['source']='lidar'; self.assertIsNone(self.call(ls)['merged_grid'])
        out=self.call(all_layers()); self.assertFalse(out['motion_authorized']); self.assertFalse(out['source_binding_verified'])
    def test_detached_and_bounds(self):
        ls=all_layers(); out=self.call(ls); before=copy.deepcopy(ls); out['merged_grid']['cells'][0]=-1; self.assertEqual(ls,before)
        ls[0]['cells']=[-1]*200001; self.assertIsNone(self.call(ls)['merged_grid'])

    def test_foreign_native_shapes_and_binding_missing_rejected(self):
        for bad in ({'data': b'raw'}, {'grid_mm': [[800]*8 for _ in range(8)]},
                    {'evidence_kind':'unqualified_historical_endpoint_hits'}):
            ls=all_layers(); ls[0].update(bad); self.assertIsNone(self.call(ls)['merged_grid'])
        ls=all_layers(); del ls[0]['binding']; self.assertIsNone(self.call(ls)['merged_grid'])

    def test_authority_poisoning_and_numeric_edge_cases_are_atomic(self):
        for key in ('motion_authorized', 'geometry_usable', 'coverage_qualified',
                    'navigation_qualified', 'source_binding_verified'):
            ls = all_layers(); ls[2][key] = True
            self.assertEqual(self.call(ls)['status'], 'INVALID')
        for key, value in (('age_s', True), ('age_s', float('nan')),
                           ('age_s', -.1), ('origin_x', 10**400),
                           ('width', True), ('origin_yaw', 4.),
                           ('frame_id', 'other'), ('reference_id', 'other')):
            with self.subTest(key=key, value_type=type(value).__name__):
                ls = all_layers(); ls[3][key] = value
                out = self.call(ls)
                self.assertEqual(out['status'], 'INVALID')
                self.assertIsNone(out['merged_grid'])
                self.assertEqual(out['contributor_hit_counts'], {})

    def test_empty_unknown_contributions_cannot_create_free_cells(self):
        ls = [layer(source) for source in ('lidar', 'kinect', 'tof_left', 'tof_right')]
        out = self.call(ls)
        self.assertTrue(out['complete'])
        self.assertEqual(out['merged_grid']['cells'], [-1]*4)
        for key in ('geometry_usable', 'coverage_qualified', 'localization_qualified',
                    'navigation_valid', 'navigation_qualified', 'motion_authorized',
                    'source_binding_verified', 'hardware_actuator_connected'):
            self.assertIs(out[key], False)

    def test_explicit_age_limit_cannot_be_relaxed(self):
        out = merge_obstacle_layers(all_layers(), expected_session='s', expected_frame='map',
                                    expected_reference='r', max_age_s=1.)
        self.assertEqual(out['status'], 'INVALID')

if __name__ == '__main__': unittest.main()
