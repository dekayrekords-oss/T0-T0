import copy
import unittest
from commission_session import validate_ack, validate_grid


class Tests(unittest.TestCase):
    def setUp(self):
        self.after=dict(count=3,started=100.,pose=(.01,0.,0.))
        self.mapping=dict(scans_incorporated=4,last_synchronized_scan_time_s=100.2,
                          last_synchronized_odom_pose=(.02,0.,0.))

    def test_new_scan_tied_to_movement(self):
        validate_ack(self.mapping,self.after)

    def test_stale_counter_stamp_or_unchanged_pose_refused(self):
        changes=(dict(scans_incorporated=3),dict(last_synchronized_scan_time_s=99.9),
                 dict(last_synchronized_odom_pose=(.01,0.,0.)),
                 dict(last_synchronized_scan_time_s=None),
                 dict(last_synchronized_odom_pose=None),
                 dict(last_synchronized_odom_pose=(float('nan'),0.,0.)))
        for change in changes:
            with self.subTest(change=change):
                data=copy.deepcopy(self.mapping);data.update(change)
                with self.assertRaises(RuntimeError):validate_ack(data,self.after)

    def test_pure_rotation_is_observed_displacement(self):
        self.mapping['last_synchronized_odom_pose']=(.01,0.,-.05)
        validate_ack(self.mapping,self.after)

    def test_actual_grid_required(self):
        grid=dict(session='s',age_s=.2,resolution=.05,width=2,height=2,cells=[-1,0,100,-1])
        self.assertEqual(validate_grid(grid,'s')['known_cells'],2)
        for change in (dict(session='old'),dict(age_s=3.1),dict(age_s=float('nan')),
                       dict(cells=[-1]*4),dict(cells=[0]),dict(cells=[0,0,0,101]),
                       dict(resolution=0),dict(width=True)):
            with self.subTest(change=change),self.assertRaises(RuntimeError):
                validate_grid({**grid,**change},'s')
        with self.assertRaises(RuntimeError):validate_grid(None,'s')


if __name__=='__main__':unittest.main()
