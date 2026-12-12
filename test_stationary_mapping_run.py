"""No ROS, serial or subprocesses: stationary-map acceptance policy fixtures."""
import copy
import hashlib
from pathlib import Path
import tempfile
import unittest

from stationary_mapping_run import accept_evidence, checked_files


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(
            odom_received=100., status_received=100., map_received=100.,
            odom=dict(continuous=dict(origin='a'*32, valid_for_test=True, navigation_valid=False,
                stationary_only=True, reset_required=False, phase='idle', observation_time_s=99.9,
                x_m=0., y_m=0., yaw_rad=0., remaining_s=20.)),
            status=dict(origin='a'*32, session='b'*32, phase='mapping', navigation_enabled=False,
                reset_required=False, session_started_at_s=95., scans_forwarded=3,
                scans_incorporated=1, last_synchronized_scan_time_s=98.),
            map=dict(frame='toto_map', stamp=99.9, width=2, height=2, resolution=.05,
                origin=dict(x=-1., y=-1., z=0., qx=0., qy=0., qz=0., qw=1.), data=[-1, 0, 100, 0]),
            map_tf=dict(stamp=99.9, x=0., y=0., yaw=0.),
            odom_tf=dict(stamp=99.9, x=0., y=0., yaw=0.))

    def check(self, state):
        return accept_evidence(state, 100., 94.)

    def test_good_current_stationary_experiment_only(self):
        self.assertTrue(self.check(self.state))

    def test_exact_dependency_closure_and_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / 'source').write_text('example')
            digest = hashlib.sha256(b'example').hexdigest()
            checked_files(root, {'source': digest}, {'source'})
            for expected in ({}, {'extra': digest}, {'source': digest, 'extra': digest},
                             {'source': ''}, {'source': 'g'*64}, {'source': '0'*64}):
                with self.assertRaises(RuntimeError):
                    checked_files(root, expected, {'source'})

    def test_missing_malformed_and_stale_top_level(self):
        for key in self.state:
            state = copy.deepcopy(self.state)
            del state[key]
            self.assertFalse(self.check(state), key)
        for key in ('odom_received', 'status_received', 'map_received'):
            for value in (True, float('nan'), 98.9, 100.01, None):
                state = copy.deepcopy(self.state)
                state[key] = value
                self.assertFalse(self.check(state), (key, value))
        for state in (None, [], {'odom': []}):
            self.assertFalse(self.check(state))

    def test_odom_identity_flags_pose_and_freshness(self):
        cases = dict(origin='c'*32, valid_for_test=1, navigation_valid=True,
                     stationary_only=False, reset_required=True, phase='moving',
                     observation_time_s=99., x_m=.01, y_m=float('nan'),
                     yaw_rad=True, remaining_s=0)
        for key, value in cases.items():
            state = copy.deepcopy(self.state)
            state['odom']['continuous'][key] = value
            self.assertFalse(self.check(state), key)

    def test_map_session_flags_and_incorporation(self):
        cases = dict(origin='c'*32, session='', phase='halted', navigation_enabled=0,
                     reset_required=True, session_started_at_s=93., scans_forwarded=0,
                     scans_incorporated=True, last_synchronized_scan_time_s=94.)
        for key, value in cases.items():
            state = copy.deepcopy(self.state)
            state['status'][key] = value
            self.assertFalse(self.check(state), key)

    def test_grid_dimensions_cells_frame_clock_geometry(self):
        cases = dict(frame='map', stamp=93., width=True, height=0,
                     resolution=float('inf'), data=[-1]*4, origin=None)
        for key, value in cases.items():
            state = copy.deepcopy(self.state)
            state['map'][key] = value
            self.assertFalse(self.check(state), key)
        for value in ([0], [True, 0, 0, 0], [101, 0, 0, 0], None):
            state = copy.deepcopy(self.state)
            state['map']['data'] = value
            self.assertFalse(self.check(state))
        for key, value in (('z', .01), ('qw', 0.), ('x', float('nan'))):
            state = copy.deepcopy(self.state)
            state['map']['origin'][key] = value
            self.assertFalse(self.check(state))

    def test_tf_fresh_finite_and_wheel_pose_zero(self):
        for key in ('map_tf', 'odom_tf'):
            for field, value in (('stamp', 98.), ('stamp', 100.1), ('x', float('nan')), ('yaw', True)):
                state = copy.deepcopy(self.state)
                state[key][field] = value
                self.assertFalse(self.check(state))
        state = copy.deepcopy(self.state)
        state['odom_tf']['x'] = .01
        self.assertFalse(self.check(state))


if __name__ == '__main__':
    unittest.main()
