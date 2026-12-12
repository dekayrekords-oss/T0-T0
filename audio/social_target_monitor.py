"""Read-only person-target monitor for social behavior.

The producer owns only injected capture/detector callbacks.  It never opens a
device or emits a motion command; the navigation owner consumes its immutable
published snapshots.
"""
import copy
import math
import threading
import time
from face_association import same_appearance, same_face_bbox, validate_appearance


class SocialTargetMonitor:
    def __init__(self, capture, target_detector, capture_metadata, *, initial_box=None, track_id="person-1", clock=time.monotonic,
                 interval_s=0.02, max_age_s=0.35, max_skew_s=0.1, expected_appearance=None, extract_features=None):
        self.capture, self.detect, self.metadata = capture, target_detector, capture_metadata
        self.clock, self.interval = clock, interval_s
        self.track_id = track_id
        self.initial_box = tuple(initial_box) if initial_box is not None else None
        self.max_age, self.max_skew = max_age_s, max_skew_s
        if (expected_appearance is None) != (extract_features is None):
            raise ValueError('expected appearance and extractor must be supplied together')
        self.expected_appearance = (validate_appearance(expected_appearance, clock(), max_age=10**9)
                                    if expected_appearance is not None else None)
        self.extract_features = extract_features
        self._lock = threading.RLock(); self._condition = threading.Condition(self._lock)
        self._latest = None; self._target = None; self._fatal = None
        self._last_returned_seq = -1
        self._stop = threading.Event(); self._thread = None; self._stopped = False
        self._last_seq = -1; self._last_ro = -math.inf; self._last_do = -math.inf

    @staticmethod
    def _bbox(box):
        if not isinstance(box, (tuple, list)) or len(box) != 4 or any(type(v) not in (int, float) or not math.isfinite(v) for v in box):
            raise ValueError("invalid bbox")
        x, y, w, h = map(float, box)
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 640 or y + h > 480:
            raise ValueError("bbox outside 640x480 frame")
        return (x / 640, y / 480, w / 640, h / 480)

    @staticmethod
    def _iou(a, b):
        ax, ay, aw, ah = a; bx, by, bw, bh = b
        x1, y1 = max(ax, bx), max(ay, by); x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
        inter = max(0, x2-x1) * max(0, y2-y1)
        return inter / (aw*ah + bw*bh - inter) if inter else 0.0

    def _sample(self):
        scan, depths, rgb = self.capture()
        meta = self.metadata()
        if not isinstance(meta, dict): raise ValueError("invalid capture metadata")
        ro, do, seq, skew = (meta.get(k) for k in ("rgb_observed_at", "depth_observed_at", "frame_sequence", "capture_skew_s"))
        now = self.clock()
        if type(seq) is not int or seq < 0 or any(type(v) not in (int, float) or not math.isfinite(v) for v in (ro, do, skew)):
            raise ValueError("invalid capture metadata")
        if now - ro > self.max_age or now - do > self.max_age or now < ro or now < do or abs(skew) > self.max_skew:
            raise ValueError("stale or skewed capture")
        if seq <= self._last_seq or ro <= self._last_ro or do <= self._last_do:
            return
        det = self.detect(rgb, depths)
        if not isinstance(det, dict) or det.get("detected") is not True or det.get("depth_measured") is not True or type(det.get("faces_count")) is not int or det.get("faces_count") != 1:
            raise ValueError("no single depth-measured person")
        method = det.get("detector_method")
        if method not in {"frontal_haar", "frontal_haar_gamma", "profile_haar", "profile_haar_flipped", "frontal", "profile", "frontal_gamma", "haar"}:
            raise ValueError("unapproved detector method")
        if any(type(det.get(k)) not in (int, float) or not math.isfinite(det[k]) for k in ("dist_m", "bearing_deg")):
            raise ValueError("invalid target geometry")
        raw_box = det.get("bbox")
        if raw_box is None and isinstance(det.get("box"), dict):
            face=det["box"]; raw_box=tuple(face.get(k) for k in ("x","y","w","h"))
        if raw_box is None and isinstance(det.get("best_face"), dict):
            face = det["best_face"]; raw_box = (face.get("x"), face.get("y"), face.get("w"), face.get("h"))
        bbox = self._bbox(raw_box)
        appearance = None
        if self.expected_appearance is not None:
            appearance = self.extract_features(rgb)
            if not isinstance(appearance, dict) or 'bbox' not in appearance or not same_face_bbox(raw_box, appearance, threshold=.3):
                raise ValueError("target appearance face box mismatch")
            if not same_appearance(self.expected_appearance, appearance, now=now, max_age=self.max_age):
                raise ValueError("target appearance changed or unavailable")
        # Inference may consume time; enforce freshness after detector/extractor work.
        now = self.clock()
        if now - ro > self.max_age or now - do > self.max_age or now < ro or now < do:
            raise ValueError("stale capture after inference")
        with self._lock:
            if self._target is None and self.initial_box is not None:
                if self._iou(self.initial_box, bbox) < 0.3:
                    raise ValueError("initial target changed")
            if self._target is not None:
                old = self._target["bbox"]
                cx, cy = bbox[0]+bbox[2]/2, bbox[1]+bbox[3]/2
                ox, oy = old[0]+old[2]/2, old[1]+old[3]/2
                if self._iou(old, bbox) < 0.3 or math.hypot(cx-ox, cy-oy) > 0.35:
                    raise ValueError("target changed or jumped")
            target = {**copy.deepcopy(det), "bbox": bbox, "source": "rgb_face_depth", "detected": True, "detector_method": method,
                      "box": dict(zip(("x","y","w","h"), bbox)),
                      "frame_sequence": seq, "observed_at": min(ro,do), "sequence": seq,
                      "track_id": self.track_id, "rgb_observed_at": ro, "depth_observed_at": do}
            if appearance is not None:
                # Embeddings are volatile continuity evidence. Never serialize
                # them into the mission/target record, which may be retained.
                checked = validate_appearance(appearance, now, max_age=self.max_age)
                target['appearance_verified'] = True
                target['appearance_model_id'] = checked['model_id']
            self._target = target
            self._latest = {"scan": copy.deepcopy(scan), "depths": copy.deepcopy(depths), "rgb": copy.deepcopy(rgb), "target": copy.deepcopy(target)}
            self._last_seq, self._last_ro, self._last_do = seq, ro, do
            self._condition.notify_all()

    def _run(self):
        while not self._stop.is_set():
            try: self._sample()
            except Exception as exc:
                with self._lock: self._fatal = str(exc); self._condition.notify_all()
                return
            self._stop.wait(self.interval)

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive(): return False
            if self._fatal: return False
            self._stop.clear(); self._thread = threading.Thread(target=self._run, daemon=True, name="social-target-monitor"); self._thread.start(); return True

    def capture_latest(self, timeout_s=0.5):
        deadline = self.clock() + timeout_s
        with self._condition:
            while (self._latest is None or self._latest["target"]["sequence"] <= self._last_returned_seq) and self._fatal is None and not self._stop.is_set():
                left = deadline - self.clock()
                if left <= 0: break
                self._condition.wait(left)
            if self._fatal: raise ValueError(self._fatal)
            if self._latest is None or self._stopped or self._latest["target"]["sequence"] <= self._last_returned_seq:
                raise ValueError("target_not_ready_or_stopped")
            now=self.clock()
            if not 0 <= now-self._latest["target"]["observed_at"] <= self.max_age:
                raise ValueError("snapshot_stale")
            self._last_returned_seq = self._latest["target"]["sequence"]
            return tuple(copy.deepcopy(self._latest[k]) for k in ("scan", "depths", "rgb"))

    def target(self, now=None):
        with self._lock:
            if self._fatal or self._stopped or self._target is None:
                return {"detected": False, "reason": self._fatal or ("stopped" if self._stopped else "not_ready"), "track_id": self.track_id}
            if now is not None and (type(now) not in (int, float) or not math.isfinite(now) or now < self._target["observed_at"] or now - self._target["observed_at"] > self.max_age):
                return {"detected": False, "reason": "stale_target", "track_id": self.track_id}
            return copy.deepcopy(self._target)

    @property
    def fatal_reason(self):
        with self._lock: return self._fatal

    def stop(self, timeout_s=1.0):
        self._stopped = True
        self._stop.set()
        with self._condition: self._condition.notify_all()
        thread = self._thread
        if thread: thread.join(timeout_s)
        return not (thread and thread.is_alive())

    close = stop
