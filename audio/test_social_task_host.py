import tempfile
import threading
import unittest
from pathlib import Path

from dashboard.identity_memory import IdentityMemory
from social_task_host import SocialTaskHost


FEATURE = dict(bbox=dict(x=250,y=100,w=80,h=90), status='detected', embedding=[1.] + [0.]*127, model_id='test', frame_token='1', observed_at=1.)

FACE = dict(looking=True, faces_count=1, method='frontal_haar',
            best_face=dict(x=250, y=100, w=80, h=90))


class SocialHostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.mem = IdentityMemory(Path(self.tmp.name) / 'ids.json')
        self.done = threading.Event(); self.stopped = []

    def host(self, result):
        self.current_result = result
        def run(_args, **kwargs): self.done.wait(.2); return result
        return SocialTaskHost(self.mem, run_nav=run, stop_nav=lambda: self.stopped.append(True), clock=lambda: 4.)

    def begin(self, h):
        for n in (1., 2., 3.): h.observe(FACE, now=n, features=dict(FEATURE, observed_at=n, frame_token=str(n)))

    def test_only_verified_mission_arrives(self):
        h = self.host({'nav_rc': 0, 'motion_stopped': True, 'mission': {'source':'native_navigator','stop_reason': 'social_arrived', 'motion_stopped': True,
                                              'social_target': {'track_id': None, 'observed_at': 4., 'dist_m': 1.5}}})
        for n in (1., 2., 3.):
            r = h.observe(FACE, now=n, features=dict(FEATURE, observed_at=n, frame_token=str(n)))
        self.current_result['mission']['social_target']['track_id'] = h._track
        self.done.set(); h._worker.join(1)
        self.assertEqual(h.poll(now=4.)['action'], 'ask_name')

    def test_missing_mission_or_nonzero_rc_cancels(self):
        for result in ({'nav_rc': 1}, {'nav_rc': 0}):
            h = self.host(result); self.begin(h); self.done.set(); h._worker.join(1)
            self.assertEqual(h.poll(now=4.)['action'], 'cancel_approach')

    def test_cancel_invalidates_late_worker(self):
        h = self.host({'nav_rc': 0, 'motion_stopped': True, 'mission': {'source':'native_navigator','stop_reason': 'social_arrived', 'motion_stopped': True,
                                              'social_target': {'track_id': 'x', 'observed_at': 4., 'dist_m': 1.5}}})
        self.begin(h); self.assertTrue(h.motion_pending); h.cancel(); self.done.set()
        self.assertTrue(self.stopped); self.assertEqual(h.poll(now=4.)['action'], 'none')

    def test_quiet_cancels_and_stops_worker(self):
        h = self.host({'nav_rc': 0}); self.begin(h)
        self.assertEqual(h.observe(FACE, now=4., quiet=True)['action'], 'cancel_approach')
        self.assertTrue(self.stopped)

    def test_live_cancelled_worker_blocks_second_submission(self):
        gate = threading.Event()
        result = {'nav_rc': 0}
        h = SocialTaskHost(self.mem, run_nav=lambda _args, **kwargs: (gate.wait(1), result)[1],
                           stop_nav=lambda: self.stopped.append(True), clock=lambda: 4.)
        self.begin(h); self.assertEqual(h.observe(FACE, now=4., quiet=True)['action'], 'cancel_approach')
        # The old worker is still alive; a new approach must not be submitted in parallel.
        self.assertIsNotNone(h._worker); self.assertTrue(h._worker.is_alive())
        self.assertEqual(h.observe(FACE, now=5.)['action'], 'none')
        gate.set(); h._worker.join(1)

    def test_unconfirmed_exit_keeps_other_movement_blocked(self):
        h = self.host({'nav_rc': 4}); self.begin(h)
        self.done.set(); h._worker.join(1); h.poll(now=4.)
        self.assertFalse(h.motion_pending)
        self.assertTrue(h.movement_blocked)

    def test_cancel_event_survives_worker_submission_race(self):
        entered = threading.Event(); release = threading.Event(); seen = []
        def run(args, *, appearance, cancel_event):
            entered.set(); release.wait(1)
            seen.append(cancel_event.is_set())
            return {'nav_rc':4,'motion_stopped':True}
        h=SocialTaskHost(self.mem,run_nav=run,stop_nav=lambda:None)
        self.begin(h); self.assertTrue(entered.wait(1)); h.cancel(); release.set(); h._worker.join(1)
        self.assertEqual(seen,[True]);self.assertFalse(h.movement_blocked)

