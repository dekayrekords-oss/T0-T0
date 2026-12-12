import json
import tempfile
import unittest
from pathlib import Path

from identity_memory import IdentityMemory
from face_memory import FaceMemory, FaceMemoryUnavailable


def v(n=0):
    x = [0.0] * 128; x[n] = 1.0; return x


class FaceMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        self.ids = IdentityMemory(root / 'ids.json')
        self.ids.enroll(name='Alex', kind='person', role='visitor', approval='person_explicit', revision=0)
        self.ident = self.ids.snapshot()['profiles'][0]['id']
        self.fm = FaceMemory(root / 'faces.json', self.ids)

    def tearDown(self): self.tmp.cleanup()

    def enroll(self):
        self.fm.enroll(identity_id=self.ident, embedding=v(), model_id='m1', consent=True, revision=0)

    def test_requires_consent_and_identity(self):
        with self.assertRaises(ValueError):
            self.fm.enroll(identity_id=self.ident, embedding=v(), model_id='m1', consent=False, revision=0)
        with self.assertRaises(ValueError):
            self.fm.enroll(identity_id='deadbeef' * 4, embedding=v(), model_id='m1', consent=True, revision=0)

    def test_two_distinct_frames_and_replay(self):
        self.enroll()
        self.assertEqual(self.fm.match(embedding=v(), model_id='m1', frame_token='a', track_id='t', observed_at=1, now=1.1)['status'], 'pending')
        self.assertEqual(self.fm.match(embedding=v(), model_id='m1', frame_token='a', track_id='t', observed_at=1.1, now=1.2)['status'], 'unknown')
        self.assertEqual(self.fm.match(embedding=v(), model_id='m1', frame_token='b', track_id='t', observed_at=1.2, now=1.3)['status'], 'pending')
        self.assertEqual(self.fm.match(embedding=v(), model_id='m1', frame_token='c', track_id='t', observed_at=1.3, now=1.4)['status'], 'match')

    def test_model_and_ambiguous_unknown(self):
        self.enroll()
        self.assertEqual(self.fm.match(embedding=v(), model_id='other', frame_token='a', track_id='t', observed_at=1, now=1.1)['status'], 'unknown')
        self.assertEqual(self.fm.match(embedding=v(2), model_id='m1', frame_token='x', track_id='t', observed_at=1, now=1.1)['status'], 'unknown')

    def test_forget_and_corrupt_fail_closed(self):
        self.enroll(); self.fm.forget(identity_id=self.ident, revision=1)
        self.assertEqual(self.fm.match(embedding=v(), model_id='m1', frame_token='a', track_id='t', observed_at=1, now=1.1)['status'], 'unknown')
        self.fm.path.write_text('{bad')
        with self.assertRaises(FaceMemoryUnavailable): self.fm.snapshot()

    def test_sample_cap_and_revision_conflict(self):
        self.enroll()
        with self.assertRaises(Exception): self.fm.add_sample(identity_id=self.ident, embedding=v(), model_id='m1', consent=True, revision=0)
        for i in range(4): self.fm.add_sample(identity_id=self.ident, embedding=v((i + 1) % 128), model_id='m1', consent=True, revision=i + 1)
        with self.assertRaises(ValueError): self.fm.add_sample(identity_id=self.ident, embedding=v(), model_id='m1', consent=True, revision=5)


if __name__ == '__main__': unittest.main()
