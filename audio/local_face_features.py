"""Local YuNet/SFace feature extraction from an existing RGB frame.

This wrapper never opens a camera, downloads weights, or writes images. Model
paths are explicit and must be provisioned by the deployment owner.
"""
import hashlib
import math
from pathlib import Path


class FaceFeatureError(ValueError):
    pass


class LocalFaceFeatures:
    WIDTH = 640
    HEIGHT = 480
    MIN_SCORE = .90
    MIN_SIDE = 60

    def __init__(self, detector_model, recognizer_model, *, cv2_module=None):
        self.detector_model = Path(detector_model)
        self.recognizer_model = Path(recognizer_model)
        if not self.detector_model.is_file() or not self.recognizer_model.is_file():
            raise FaceFeatureError('Explicit YuNet and SFace model files are required')
        self.cv2 = cv2_module
        if self.cv2 is None:
            import cv2
            self.cv2 = cv2
        self.np = None
        self.model_id = self._model_id()
        self.detector = self.cv2.FaceDetectorYN_create(
            str(self.detector_model), '', (self.WIDTH, self.HEIGHT), .9, .3, 5000)
        self.recognizer = self.cv2.FaceRecognizerSF_create(str(self.recognizer_model), '')
        self.detector.setInputSize((self.WIDTH, self.HEIGHT))

    def _model_id(self):
        h = hashlib.sha256()
        for p in (self.detector_model, self.recognizer_model):
            h.update(p.name.encode()); h.update(p.read_bytes())
        return 'yunet-sface:' + h.hexdigest()[:24]

    def extract(self, rgb_bytes):
        if not isinstance(rgb_bytes, (bytes, bytearray, memoryview)) or len(rgb_bytes) != self.WIDTH * self.HEIGHT * 3:
            raise FaceFeatureError('Expected 640x480 RGB24 bytes')
        if self.np is None:
            import numpy as np
            self.np = np
        frame = self.np.frombuffer(bytes(rgb_bytes), dtype=self.np.uint8).reshape((self.HEIGHT, self.WIDTH, 3))
        bgr = frame[:, :, ::-1].copy()
        _, faces = self.detector.detect(bgr)
        if faces is None or len(faces) != 1:
            return {'status': 'unknown', 'reason': 'face_count', 'model_id': self.model_id}
        face = faces[0]
        if len(face) != 15 or not all(math.isfinite(float(v)) for v in face):
            return {'status': 'unknown', 'reason': 'nonfinite_detection', 'model_id': self.model_id}
        x, y, w, h, score = map(float, (face[0], face[1], face[2], face[3], face[14]))
        if score < self.MIN_SCORE or w < self.MIN_SIDE or h < self.MIN_SIDE:
            return {'status': 'unknown', 'reason': 'quality', 'model_id': self.model_id}
        if x < 0 or y < 0 or x + w > self.WIDTH or y + h > self.HEIGHT:
            return {'status': 'unknown', 'reason': 'bounds', 'model_id': self.model_id}
        aligned = self.recognizer.alignCrop(bgr, face)
        feature = self.recognizer.feature(aligned)
        vals = [float(v) for v in feature.reshape(-1)]
        if len(vals) != 128 or not all(math.isfinite(v) for v in vals):
            raise FaceFeatureError('Recognizer did not return a finite 128-d feature')
        norm = math.sqrt(sum(v * v for v in vals))
        if norm <= 1e-9 or not math.isfinite(norm):
            raise FaceFeatureError('Recognizer returned a zero feature')
        return {'status': 'detected', 'model_id': self.model_id,
                'embedding': [round(v / norm, 8) for v in vals],
                'bbox': {'x': round(x, 2), 'y': round(y, 2), 'w': round(w, 2), 'h': round(h, 2)},
                'score': round(score, 4)}
