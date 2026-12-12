import unittest
from audio.social_target_monitor import SocialTargetMonitor


class SocialTargetMonitorTests(unittest.TestCase):
    def make(self, det=None, now=10.0):
        det = det or dict(detected=True, depth_measured=True, faces_count=1, detector_method="frontal_haar", bbox=(160, 100, 120, 240), dist_m=2.0, bearing_deg=0.0)
        def cap(): return (['scan'], [1, 2], b'rgb')
        def detect(rgb, depth): return det
        def meta(): return dict(rgb_observed_at=now, depth_observed_at=now, frame_sequence=1, capture_skew_s=0.01)
        return SocialTargetMonitor(cap, detect, meta, clock=lambda: now)

    def test_valid_snapshot_normalizes_bbox_and_source(self):
        m = self.make(); m.start(); got = m.capture_latest()
        self.assertEqual(got[0], ['scan']); self.assertEqual(m.target(now=10.0)['bbox'], (.25, 100/480, .1875, .5))
        self.assertEqual(m.target(now=10.0)['source'], 'rgb_face_depth'); m.stop()

    def test_invalid_stale_or_skin_fails_closed(self):
        m = self.make(det=dict(detected=True, depth_measured=True, faces_count=1, detector_method='skin', bbox=(0,0,10,10), dist_m=2.0, bearing_deg=0.0))
        m.start()
        with self.assertRaises(ValueError): m.capture_latest()
        self.assertIn('unapproved', m.fatal_reason); self.assertTrue(m.stop())

    def test_target_jump_is_terminal(self):
        state = {'n': 0, 'seq': 0}
        def det(rgb, depth):
            state['n'] += 1
            return dict(detected=True, depth_measured=True, faces_count=1, detector_method='frontal_haar', bbox=(160 if state['n']==1 else 500,100,120,240), dist_m=2.0, bearing_deg=0.0)
        m = self.make(); m.detect = det; m.interval=0; m.clock=lambda: 10.1
        def metadata():
            state['seq'] += 1; stamp = 10.0 + state['seq'] * .00001
            return dict(rgb_observed_at=stamp, depth_observed_at=stamp, frame_sequence=state['seq'], capture_skew_s=.01)
        m.metadata = metadata
        m.start()
        try: m.capture_latest()
        except ValueError: pass
        import time
        for _ in range(20):
            if m.fatal_reason: break
            time.sleep(.005)
        self.assertIn('target changed', m.fatal_reason); m.stop()

    def test_unsupported_or_missing_data_is_not_published(self):
        m = self.make(det=dict(detected=True, depth_measured=False, faces_count=1, detector_method='frontal_haar', bbox=(0,0,10,10), dist_m=2.0, bearing_deg=0.0))
        m.start()
        with self.assertRaises(ValueError): m.capture_latest()
        self.assertTrue(m.stop())

    def test_expected_appearance_rejects_same_box_substitution(self):
        expected = dict(model_id='m1', frame_token='seed', observed_at=10.0, embedding=[1.0] + [0.0] * 127)
        actual = dict(model_id='other', frame_token='frame', observed_at=10.0, embedding=[1.0] + [0.0] * 127, bbox=dict(x=160,y=100,w=120,h=240))
        def extract(_rgb): return actual
        m = SocialTargetMonitor(lambda: (['scan'], [1], b'rgb'),
            lambda rgb, depth: dict(detected=True, depth_measured=True, faces_count=1, detector_method='frontal_haar', bbox=(160,100,120,240), dist_m=2.0, bearing_deg=0.0),
            lambda: dict(rgb_observed_at=10.0, depth_observed_at=10.0, frame_sequence=1, capture_skew_s=.01),
            clock=lambda: 10.1, expected_appearance=expected, extract_features=extract)
        m.start()
        with self.assertRaises(ValueError): m.capture_latest()
        self.assertIn('appearance', m.fatal_reason); m.stop()

    def test_expected_appearance_requires_extractor_and_publishes(self):
        expected = dict(model_id='m1', frame_token='seed', observed_at=10.0, embedding=[1.0] + [0.0] * 127)
        with self.assertRaises(ValueError):
            SocialTargetMonitor(lambda: ([], [], b''), lambda *_: {}, lambda: {}, expected_appearance=expected)
        m = self.make(); m.expected_appearance = expected; m.extract_features = lambda _rgb: dict(expected, frame_token='new', observed_at=10.0, bbox=dict(x=160,y=100,w=120,h=240))
        m.start(); m.capture_latest(); published=m.target(now=10.0)
        self.assertTrue(published['appearance_verified'])
        self.assertNotIn('embedding', published)
        self.assertNotIn('appearance', published)
        m.stop()

if __name__ == '__main__': unittest.main()
