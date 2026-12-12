import unittest
from face_association import validate_appearance, same_appearance


def feature(**overrides):
    value = dict(model_id='m1', frame_token='f1', observed_at=1.0, embedding=[1.0] + [0.0] * 127)
    value.update(overrides)
    return value


class FaceAssociationTests(unittest.TestCase):
    def test_normalizes_and_rejects_stale(self):
        got = validate_appearance(feature(embedding=[2.0] + [0.0] * 127), 1.2)
        self.assertEqual(got['embedding'][0], 1.0)
        with self.assertRaises(ValueError): validate_appearance(feature(observed_at=0.0), 1.0)

    def test_same_model_similarity_and_substitution(self):
        self.assertTrue(same_appearance(feature(), feature(frame_token='f2', observed_at=1.1), now=1.2))
        self.assertFalse(same_appearance(feature(), feature(model_id='other', frame_token='f2', observed_at=1.1), now=1.2))
        self.assertFalse(same_appearance(feature(), feature(embedding=[0.0, 1.0] + [0.0] * 126, frame_token='f2', observed_at=1.1), now=1.2))

    def test_missing_and_invalid_are_fail_closed(self):
        self.assertFalse(same_appearance(feature(), {}, now=1.1))
        self.assertFalse(same_appearance(feature(), feature(frame_token=''), now=1.1))
        self.assertFalse(same_appearance(feature(embedding=['1.0'] + [0.0] * 127), feature(), now=1.1))
        self.assertFalse(same_appearance(feature(embedding=[True] + [0.0] * 127), feature(), now=1.1))


if __name__ == '__main__': unittest.main()
