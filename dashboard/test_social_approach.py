import unittest
from social_approach import SocialApproach


def obs(seq=1, now=None, dist=2.0, bearing=0.0, track='p1', source='rgb_face_depth'):
    if now is None:
        now = 10.0 + 0.1 * (seq - 1)
    return dict(track_id=track, sequence=seq, observed_at=now, source=source,
                detected=True, faces_count=1, dist_m=dist, bearing_deg=bearing,
                box={'x': .4, 'y': .2, 'w': .2, 'h': .3})


class SocialApproachTests(unittest.TestCase):
    def test_requires_two_consistent_fused_frames(self):
        a = SocialApproach()
        self.assertEqual(a.observe(obs(), now=10.0)['action'], 'hold')
        self.assertEqual(a.observe(obs(2), now=10.1)['action'], 'forward')

    def test_bounds_forward_and_turn(self):
        a = SocialApproach(); a.observe(obs(), now=10); r = a.observe(obs(2, bearing=40), now=10.1)
        self.assertEqual(r['action'], 'turn'); self.assertEqual(r['turn_deg'], 12.0)
        a = SocialApproach(); a.observe(obs(), now=10); r = a.observe(obs(2, dist=4), now=10.1)
        self.assertEqual(r['step_m'], .15)

    def test_arrival_close_and_centered(self):
        a = SocialApproach(); a.observe(obs(), now=10)
        self.assertEqual(a.observe(obs(2, dist=1.4), now=10.1)['action'], 'arrived')

    def test_rejects_depth_only_ambiguous_switch_jump_and_stale(self):
        for change in (
            {'source': 'depth_torso'}, {'faces_count': 2}, {'track': 'p2'},
        ):
            a = SocialApproach(); a.observe(obs(), now=10)
            o = obs(2, now=10.1, track=change.get('track', 'p1'), source=change.get('source', 'rgb_face_depth'))
            o['faces_count'] = change.get('faces_count', 1)
            self.assertEqual(a.observe(o, now=10.1)['action'], 'abort')
        a = SocialApproach(); a.observe(obs(), now=10)
        self.assertEqual(a.observe(obs(2, now=9), now=10)['action'], 'abort')

    def test_loss_stop_and_no_backing(self):
        a = SocialApproach(); a.observe(obs(), now=10)
        self.assertEqual(a.tick(now=11)['action'], 'abort')
        self.assertEqual(a.stop()['action'], 'abort')
        self.assertEqual(a.observe(obs(2), now=10.1)['action'], 'abort')

    def test_abort_is_terminal_and_box_is_normalized(self):
        a = SocialApproach()
        bad = obs(); bad['box'] = {'x': 2, 'y': 0, 'w': .2, 'h': .3}
        self.assertEqual(a.observe(bad, now=10)['action'], 'abort')
        self.assertEqual(a.observe(obs(2), now=10.1)['action'], 'abort')

    def test_requires_explicit_detection_and_strict_time(self):
        a = SocialApproach(); o = obs(); o.pop('detected')
        self.assertEqual(a.observe(o, now=10)['action'], 'abort')
        a = SocialApproach(); a.observe(obs(), now=10)
        self.assertEqual(a.observe(obs(2, now=10), now=10.1)['action'], 'abort')


if __name__ == '__main__':
    unittest.main()
