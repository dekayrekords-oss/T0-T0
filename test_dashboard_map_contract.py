import copy
import math
from types import SimpleNamespace as NS
import unittest
from dashboard import map_contract
from navigation_path_guard import check_path


class Tests(unittest.TestCase):
    def setUp(self):
        self.status = dict(session='s', phase='mapping', reset_required=False, session_started_at_s=99.)
        self.msg = NS(header=NS(frame_id='toto_map', stamp=NS(sec=100, nanosec=0)),
                      info=NS(width=50, height=50, resolution=.1,
                              origin=NS(position=NS(x=0., y=0., z=0.),
                                        orientation=NS(x=0., y=0., z=0., w=1.))),
                      data=[0]*2500)

    def build(self, now=100.2, status=None):
        return map_contract.from_message(self.msg, self.status if status is None else status,
                                         now_s=now, received_s=20.)

    def test_full_contract_reaches_path_guard_without_motion(self):
        stored=self.build();self.assertIsNotNone(stored)
        grid=map_contract.snapshot(stored, now_s=100.3, received_clock_s=20.1)
        result=check_path(grid, [(-.1,-.1),(.1,-.1),(.1,.1),(-.1,.1)],
                          dict(session='s',frame_id='toto_map',poses=[(2.,2.,0.),(2.5,2.,0.)]),
                          expected_session='s')
        self.assertTrue(result['path_geometry_clear'])
        self.assertFalse(result['motion_authorized'])
        self.assertEqual(grid['observation_time_s'],100.)

    def test_rotated_origin_retained(self):
        q=self.msg.info.origin.orientation;q.z=q.w=math.sqrt(.5)
        self.assertAlmostEqual(self.build()['origin_yaw'],math.pi/2)
        q.z=-q.z;q.w=-q.w
        self.assertAlmostEqual(self.build()['origin_yaw'],math.pi/2)

    def test_old_transient_map_cannot_be_relabeled(self):
        self.assertIsNone(self.build(status={**self.status,'session':'new','session_started_at_s':100.1}))

    def test_bad_status_and_session_clocks(self):
        for change in (dict(phase='paused'),dict(reset_required=True),dict(reset_required=None),
                       dict(session=''),dict(session=True),dict(session_started_at_s=None),
                       dict(session_started_at_s=True),dict(session_started_at_s=float('nan')),
                       dict(session_started_at_s=101.)):
            with self.subTest(change=change):self.assertIsNone(self.build(status={**self.status,**change}))

    def test_bad_source_stamp_or_frame(self):
        for sec, ns in ((100,1000000000),(100,-1),(-1,0),(True,0),(100,True),(101,0),(96,0)):
            self.msg.header.stamp=NS(sec=sec,nanosec=ns)
            with self.subTest(sec=sec,ns=ns):self.assertIsNone(self.build())
        self.msg.header.stamp=NS(sec=100,nanosec=0)
        self.msg.header.frame_id='odom';self.assertIsNone(self.build())

    def test_bad_geometry_and_cell_values(self):
        original=copy.deepcopy(self.msg)
        for key,value in (('width',True),('height',0),('resolution',float('nan')),
                          ('resolution',0.),('width',1000001)):
            self.msg=copy.deepcopy(original);setattr(self.msg.info,key,value)
            with self.subTest(key=key,value=value):self.assertIsNone(self.build())
        for value in (True,-2,101,float('nan')):
            self.msg=copy.deepcopy(original);self.msg.data[0]=value
            self.assertIsNone(self.build())
        self.msg=copy.deepcopy(original);self.msg.data=[];self.assertIsNone(self.build())

    def test_invalid_nonplanar_origin_never_becomes_zero_yaw(self):
        original=copy.deepcopy(self.msg)
        for part,key,value in (('position','z',.01),('position','x',float('nan')),
                               ('position','x',1e15),('position','y',-10000.1),
                               ('orientation','w',0.),('orientation','w',2.),
                               ('orientation','x',.1),('orientation','y',True)):
            self.msg=copy.deepcopy(original);setattr(getattr(self.msg.info.origin,part),key,value)
            with self.subTest(part=part,key=key,value=value):self.assertIsNone(self.build())

    def test_aging_uses_source_not_new_receipt(self):
        self.msg.header.stamp=NS(sec=99,nanosec=0)
        stored=self.build();self.assertIsNotNone(stored)
        snap=map_contract.snapshot(stored,now_s=101.,received_clock_s=20.1)
        self.assertEqual(snap['age_s'],2.)
        self.assertIsNone(map_contract.snapshot(stored,now_s=102.01,received_clock_s=20.2))
        self.assertIsNone(map_contract.snapshot(stored,now_s=99.5,received_clock_s=23.01))

    def test_invalid_or_backward_clocks_reject(self):
        stored=self.build()
        for now in (True,float('nan'),float('inf'),99.9):
            self.assertIsNone(self.build(now=now))
            self.assertIsNone(map_contract.snapshot(stored,now_s=now,received_clock_s=20.1))
        for clock in (True,float('nan'),19.9):
            self.assertIsNone(map_contract.snapshot(stored,now_s=100.3,received_clock_s=clock))
        self.assertIsNone(map_contract.from_message(None,self.status,now_s=100.,received_s=20.))


if __name__=='__main__':unittest.main()
