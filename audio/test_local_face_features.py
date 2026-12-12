import tempfile
import unittest
from pathlib import Path
import types

from local_face_features import LocalFaceFeatures, FaceFeatureError


class FakeNP:
    pass


class FakeDetector:
    def __init__(self, faces): self.faces = faces
    def setInputSize(self, size): self.size = size
    def detect(self, image): return None, self.faces


class FakeRecognizer:
    def alignCrop(self, image, face): return image
    def feature(self, crop):
        class V:
            def reshape(self, *args): return [1.0] + [0.0] * 127
        return V()


class FakeCV2:
    def __init__(self, faces): self.faces = faces
    def FaceDetectorYN_create(self, *args): return FakeDetector(self.faces)
    def FaceRecognizerSF_create(self, *args): return FakeRecognizer()


class LocalFaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); p = Path(self.tmp.name)
        self.det, self.rec = p/'yunet.onnx', p/'sface.onnx'; self.det.write_bytes(b'd'); self.rec.write_bytes(b'r')
        self.rgb = bytes(640 * 480 * 3)
        self.face = [100, 100, 100, 100, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, .99]
    def tearDown(self): self.tmp.cleanup()
    def test_feature_and_model_hash(self):
        x = LocalFaceFeatures(self.det, self.rec, cv2_module=FakeCV2([self.face])).extract(self.rgb)
        self.assertEqual(x['status'], 'detected'); self.assertEqual(len(x['embedding']), 128)
        self.assertTrue(x['model_id'].startswith('yunet-sface:'))
    def test_quality_and_count(self):
        low = self.face[:14] + [.89]
        self.assertEqual(LocalFaceFeatures(self.det, self.rec, cv2_module=FakeCV2([low])).extract(self.rgb)['status'], 'unknown')
        self.assertEqual(LocalFaceFeatures(self.det, self.rec, cv2_module=FakeCV2([])).extract(self.rgb)['status'], 'unknown')
    def test_input_and_model_paths(self):
        with self.assertRaises(FaceFeatureError): LocalFaceFeatures(self.det, self.rec, cv2_module=FakeCV2([])).extract(b'bad')
        with self.assertRaises(FaceFeatureError): LocalFaceFeatures(self.det/'missing', self.rec, cv2_module=FakeCV2([]))

    def test_nonfinite_detection_is_not_aligned_or_enrolled(self):
        for index in (0, 4, 14):
            bad = list(self.face); bad[index] = float('nan')
            out = LocalFaceFeatures(self.det, self.rec, cv2_module=FakeCV2([bad])).extract(self.rgb)
            self.assertEqual(out['status'], 'unknown')


if __name__ == '__main__': unittest.main()
