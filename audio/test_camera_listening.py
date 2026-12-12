import unittest
from camera_listening import CameraListening


def face(method='frontal_haar', **kwargs):
    return dict(looking=True, method=method,
                best_face=dict(x=100, y=80, w=60, h=80), **kwargs)


class CameraListeningTests(unittest.TestCase):
    def setUp(self):
        self.policy = CameraListening()

    def confirm(self):
        self.policy.observe(10., face())
        self.policy.observe(12., face())

    def test_first_valid_frame_opens_chat_immediately(self):
        self.policy.observe(10., face())
        self.assertTrue(self.policy.visible(10.))
        self.policy.observe(10., face())
        self.assertTrue(self.policy.visible(10.))

    def test_two_fresh_faces_open_without_needing_visible_eyes(self):
        self.confirm()
        self.assertTrue(self.policy.visible(12.))

    def test_profile_presence_is_supported(self):
        for stamp in (10., 12.):
            self.policy.observe(stamp, face('profile_haar'))
        self.assertTrue(self.policy.visible(12.))

    def test_camera_outage_expires_and_fresh_frame_reopens_immediately(self):
        self.confirm()
        self.policy.observe(19., None)
        self.assertTrue(self.policy.visible(19.))
        self.assertFalse(self.policy.visible(21.))
        self.policy.observe(22., face())
        self.assertTrue(self.policy.visible(22.))

    def test_brief_miss_does_not_close_but_absence_expires(self):
        self.confirm()
        self.policy.observe(13., {'looking': False})
        self.assertTrue(self.policy.visible(13.))
        self.policy.observe(21., {'looking': False})
        self.assertFalse(self.policy.visible(21.))

    def test_quiet_overrides_visible_person(self):
        self.confirm()
        self.assertFalse(self.policy.visible(12., quiet=True))

    def test_skin_blobs_and_invalid_boxes_are_not_people(self):
        for sample in (face('skin_head_fallback'), face('cat_haar'),
                       dict(face(), best_face={'x': float('nan')}),
                       dict(face(), best_face=dict(x=630, y=10, w=80, h=80))):
            self.policy.observe(10., sample)
            self.policy.observe(12., sample)
            self.assertFalse(self.policy.visible(12.))


if __name__ == '__main__':
    unittest.main()
