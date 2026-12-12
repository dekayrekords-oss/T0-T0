import copy
import struct
import math
import builtins
import unittest
from unittest.mock import patch
from bounded_route_planner import plan_route

import kinect_obstacle_overlay as overlay
import test_kinect_metric_projection as fx
import kinect_metric_projection as metric


def setup():
    c, pins, md = fx.fixture()
    g = dict(session='MAP', frame_id='toto_map', age_s=.1, width=10, height=10,
             resolution=1., origin_x=0., origin_y=0., origin_yaw=0., cells=[0]*100)
    p = dict(session='MAP', frame_id='toto_map', boot=fx.BOOT, x=0., y=0., yaw=0., age_s=.1)
    return c, pins, md, g, p


class OverlayTests(unittest.TestCase):
    def call(self, pixels=((320, 240),), **kw):
        c, pins, md, g, p = setup(); kw.setdefault('grid', g); kw.setdefault('pose', p)
        kw.setdefault('metadata', md); kw.setdefault('calibration', c)
        kw.setdefault('expected', pins); kw.setdefault('expected_map_session', 'MAP')
        kw.setdefault('clock', lambda:10.)
        raw = kw.pop('raw', struct.pack('<H', 2000)*640*480)
        return overlay.overlay_depth_hits(raw, pixels, **kw)

    def test_axis_endpoint_and_rotation_origin(self):
        out = self.call(); self.assertTrue(out['overlay_valid']); self.assertEqual(out['changed_cells'], [2])
        _, _, _, g, p = setup(); p['yaw'] = 1.5707963267948966
        p.update(x=3., y=1.)
        g.update(origin_x=3., origin_y=1., origin_yaw=math.pi/2)
        out = self.call(grid=g,pose=p); self.assertTrue(out['overlay_valid'])
        self.assertEqual(out['changed_cells'], [2])
        g.update(origin_x=0., origin_y=0., origin_yaw=0.)
        out = self.call(grid=g,pose=p)
        self.assertEqual(out['changed_cells'], [32])  # world (2.8,3.1)

    def test_radius_boundary_marks_touching_cells(self):
        out = self.call(hit_radius_m=.5); self.assertEqual(out['changed_cells'], [1, 2])

    def test_preserves_unknown_and_occupied_and_never_clears(self):
        c, pins, md, g, p = setup(); g['cells'][2] = -1; g['cells'][3] = 77
        before = copy.deepcopy(g); out = self.call(grid=g, pose=p)
        self.assertTrue(out['overlay_valid']); self.assertEqual(out['grid']['cells'][2:4], [100, 77]); self.assertEqual(g, before)

    def test_unknown_depth_is_not_hit(self):
        raw = bytearray(struct.pack('<H', 2000)*640*480); struct.pack_into('<H', raw, (240*640+320)*2, 0)
        c, pins, md, g, p = setup(); out = overlay.overlay_depth_hits(raw, ((320,240),), grid=g, pose=p, metadata=md, calibration=c, expected=pins, expected_map_session='MAP', clock=lambda:10.)
        self.assertTrue(out['overlay_valid']); self.assertEqual(out['unknown_count'], 1); self.assertEqual(out['changed_cells'], [])

    def test_bad_contracts_atomic(self):
        for edit in ({'age_s': -1}, {'frame_id':'bad'}, {'resolution': 0}, {'cells':[0]}):
            c,p,m,g,pose=setup(); g.update(edit); out=self.call(grid=g, pose=pose); self.assertFalse(out['overlay_valid']); self.assertIsNone(out['grid'])

    def test_mismatch_and_resource_budget(self):
        c,p,m,g,pose=setup(); pose['session']='other'; self.assertFalse(self.call(pose=pose)['overlay_valid'])
        g['width']=500; g['height']=500; g['cells']=[0]*250000; self.assertFalse(self.call(grid=g)['overlay_valid'])

    def test_inputs_actually_passed_are_unchanged(self):
        c,p,m,g,pose=setup(); snap=(copy.deepcopy(c),copy.deepcopy(p),copy.deepcopy(m),copy.deepcopy(g),copy.deepcopy(pose))
        out=self.call(calibration=c,expected=p,metadata=m,grid=g,pose=pose)
        self.assertEqual((c,p,m,g,pose), snap); self.assertTrue(out['overlay_valid'])

    def test_clock_backwards(self):
        c,p,m,g,pose=setup(); vals=iter([10., 9.])
        out=overlay.overlay_depth_hits(struct.pack('<H',2000)*640*480, ((320,240),), grid=g, pose=pose, metadata=m, calibration=c, expected=p, expected_map_session='MAP', clock=lambda:next(vals))
        self.assertFalse(out['overlay_valid'])

    def test_radius_zero_marks_all_closed_corner_neighbors(self):
        _,_,_,g,p=setup(); p.update(x=-.1,y=.8)  # endpoint exactly (2,1)
        out=self.call(grid=g,pose=p,hit_radius_m=0.)
        self.assertTrue(out['overlay_valid'],out)
        self.assertEqual(out['changed_cells'],[1,2,11,12])

    def test_zero_saturated_and_outside_never_create_free_space(self):
        for value in (0,10000):
            _,_,_,g,p=setup(); g['cells']=[-1]*100
            out=self.call(grid=g,pose=p,raw=struct.pack('<H',value)*640*480)
            self.assertTrue(out['overlay_valid'],out)
            self.assertEqual(out['unknown_count'],1)
            self.assertEqual(out['changed_cells'],[])
            self.assertEqual(out['grid']['cells'],[-1]*100)
        _,_,_,g,p=setup(); g['cells']=[-1]*100; p['x']=-5.
        out=self.call(grid=g,pose=p)
        self.assertTrue(out['overlay_valid'],out)
        self.assertEqual(out['outside_count'],1)
        self.assertEqual(out['grid']['cells'],[-1]*100)

    def test_fresh_depth_and_pose_ages_independent_not_summed(self):
        _,_,m,g,p=setup(); m.update(receipt_age_s=.4,source_age_s=.4); p['age_s']=.4
        out=self.call(metadata=m,grid=g,pose=p)
        self.assertTrue(out['overlay_valid'],out)
        self.assertAlmostEqual(out['grid']['age_s'],.4)

    def test_processing_is_counted_once_and_older_map_age_retained(self):
        _,_,m,g,p=setup(); m.update(receipt_age_s=.4,source_age_s=.4); p['age_s']=.4
        ticks=iter((10.,10.,10.,10.05,10.05))
        out=self.call(metadata=m,grid=g,pose=p,clock=lambda:next(ticks))
        self.assertTrue(out['overlay_valid'],out)
        self.assertAlmostEqual(out['grid']['age_s'],.45)
        g['age_s']=2.8
        self.assertAlmostEqual(self.call(metadata=m,grid=g,pose=p)['grid']['age_s'],2.8)

    def test_preprojection_latency_reaches_actual_projector(self):
        _,_,m,_,_=setup(); m['source_age_s']=.4
        ticks=iter((10.,10.2,10.2,10.2))
        with patch('kinect_obstacle_overlay.project_depth_points',wraps=overlay.project_depth_points) as project:
            out=self.call(metadata=m,clock=lambda:next(ticks))
        self.assertFalse(out['overlay_valid'])
        self.assertIsNone(out['grid'])
        self.assertAlmostEqual(project.call_args.kwargs['metadata']['source_age_s'],.6)

    def test_stale_sources_pose_map_and_wrong_boot_each_rejected(self):
        for target,key,value in (('pose','age_s',.51),('grid','age_s',3.01),
            ('metadata','source_age_s',.51),('metadata','receipt_age_s',.51),
            ('pose','boot',fx.SESSION),('metadata','serial','wrong')):
            c,p,m,g,pose=setup(); options=dict(calibration=c,expected=p,metadata=m,grid=g,pose=pose)
            options[target][key]=value
            out=self.call(**options)
            self.assertFalse(out['overlay_valid'],(target,key,out))
            self.assertIsNone(out['grid'])
            self.assertEqual(out['changed_cells'],[])

    def test_mutation_during_projection_does_not_change_snapshotted_map_pose(self):
        _,_,_,g,p=setup(); g['cells'][3]=77
        original=overlay.project_depth_points
        def mutate(*args,**kwargs):
            out=original(*args,**kwargs)
            g['cells'][:]=[100]*100; p.update(x=100.,boot='wrong')
            return out
        with patch('kinect_obstacle_overlay.project_depth_points',side_effect=mutate):
            out=self.call(grid=g,pose=p)
        self.assertTrue(out['overlay_valid'],out)
        self.assertEqual(out['changed_cells'],[2])
        self.assertEqual(out['grid']['cells'][:4],[0,0,100,77])

    def test_intermediate_clock_rollback_and_nonfinite_numbers(self):
        ticks=iter((10.,10.1,10.05))
        out=self.call(clock=lambda:next(ticks))
        self.assertFalse(out['overlay_valid']); self.assertIsNone(out['grid'])
        for value in (True,-1.,float('nan'),float('inf'),10**1000):
            out=self.call(clock=lambda:value)
            self.assertFalse(out['overlay_valid']); self.assertIsNone(out['grid'])

    def test_check_limit_is_atomic_after_partial_work(self):
        _,_,_,g,p=setup(); before=copy.deepcopy(g)
        with patch.object(overlay,'MAX_CHECKS',3):
            out=self.call(grid=g,pose=p,hit_radius_m=1.)
        self.assertFalse(out['overlay_valid'])
        self.assertEqual(out['reason'],'overlay cell-check budget exceeded')
        self.assertIsNone(out['grid']); self.assertEqual(out['changed_cells'],[])
        self.assertEqual(g,before)

    def test_bounded_shapes_bad_numbers_and_no_recursive_copy(self):
        class DoNotCopy:
            def __deepcopy__(self,memo): raise AssertionError('recursive copy')
        for target,key,value in (('pose','x',float('nan')),('pose','yaw',True),
            ('grid','width',True),('grid','resolution',0),('grid','age_s',10**1000),
            ('calibration','model',DoNotCopy())):
            c,p,m,g,pose=setup(); options=dict(calibration=c,expected=p,metadata=m,grid=g,pose=pose)
            options[target][key]=value
            out=self.call(**options)
            self.assertFalse(out['overlay_valid']); self.assertIsNone(out['grid'])
            self.assertNotIn('recursive copy',out['reason'])
        for changes in ({'expected_map_session':'x'*129},{'hit_radius_m':True},
            {'pixels':[(320,240)]*4097},{'raw':b'0'*(overlay.MAX_BYTES+1)}):
            self.assertFalse(self.call(**changes)['overlay_valid'])

    def test_real_planner_candidate_is_blocked_by_actual_endpoint_overlay(self):
        _,_,_,g,p=setup(); g.update(width=40,height=20,resolution=.1,cells=[0]*800)
        footprint=[(-.02,-.02),(.02,-.02),(.02,.02),(-.02,.02)]
        start,goal=(1.75,.25,0.),(2.15,.25,0.)
        before=plan_route(g,footprint,start,goal,expected_session='MAP')
        self.assertTrue(before['route_found'],before)
        out=self.call(grid=g,pose=p)
        self.assertTrue(out['overlay_valid'],out)
        after=plan_route(out['grid'],footprint,start,goal,expected_session='MAP')
        self.assertFalse(after['route_found'],after)
        self.assertFalse(after['motion_authorized'])
        self.assertTrue(out['stop']); self.assertEqual(out['decision'],'STOP')
        for key in ('motion_authorized','navigation_valid','source_binding_verified',
                    'geometry_usable','coverage_qualified','navigation_qualified'):
            self.assertIs(out[key],False)

    def test_sequence_growth_after_length_probe_still_copies_bounded_slice(self):
        values=[1,2,3]; grew=[False]; copied=[]
        def length_then_grow(value):
            size=builtins.len(value)
            if value is values and not grew[0]:
                grew[0]=True; values.extend([9]*10000)
            return size
        def record_copy(value):
            copied.append(builtins.len(value))
            return builtins.tuple(value)
        with patch('kinect_obstacle_overlay.len',side_effect=length_then_grow,create=True), \
                patch('kinect_obstacle_overlay.tuple',side_effect=record_copy):
            with self.assertRaisesRegex(ValueError,'sequence grew'):
                overlay._bounded_tuple(values,3)
        self.assertEqual(copied,[4])

    def test_dictionary_growth_during_schema_probe_never_traverses_caller_keys(self):
        values={'a':1,'b':2}; grew=[False]
        def length_then_grow(value):
            size=builtins.len(value)
            if value is values and not grew[0]:
                grew[0]=True; values.update({str(i):i for i in range(10000)})
            return size
        with patch('kinect_obstacle_overlay.len',side_effect=length_then_grow,create=True), \
                patch('kinect_obstacle_overlay.set',side_effect=AssertionError('key traversal'),create=True):
            with self.assertRaisesRegex(ValueError,'dictionary changed'):
                overlay._fixed_dict(values,('a','b'))

    def test_buffer_growth_before_export_is_rejected_before_copy(self):
        raw=bytearray(b'0')
        def grow_then_export(value):
            value.extend(b'0'*overlay.MAX_BYTES)
            return builtins.memoryview(value)
        with patch('kinect_obstacle_overlay.memoryview',side_effect=grow_then_export,create=True), \
                patch('kinect_obstacle_overlay.bytes',wraps=bytes) as copied:
            with self.assertRaisesRegex(ValueError,'depth buffer exceeds bound'):
                overlay._depth_snapshot(raw)
            copied.assert_not_called()


if __name__ == '__main__': unittest.main()
