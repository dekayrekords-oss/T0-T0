"""Fresh, anonymous camera presence may open chat, never command authority."""
import math


class CameraListening:
    def __init__(self, *, freshness=8.0):
        self.freshness = freshness
        self.last_seen = float('-inf')
        self.hits = 0

    def observe(self, now, face):
        if face is None:  # Missing frames cannot renew presence.
            return
        box = face.get('best_face') or {}
        try:
            x, y, w, h = (float(box[k]) for k in ('x', 'y', 'w', 'h'))
            valid_box = (all(math.isfinite(v) for v in (x, y, w, h))
                         and x >= 0 and y >= 0 and w >= 30 and h >= 30
                         and x + w <= 640 and y + h <= 480)
        except (KeyError, TypeError, ValueError):
            valid_box = False
        detected = (face.get('looking') is True and valid_box
                    and face.get('method') in ('frontal_haar', 'frontal_haar_gamma',
                                               'profile_haar', 'profile_haar_flipped'))
        if detected:
            age = now - self.last_seen
            self.hits = self.hits + 1 if 0 < age <= self.freshness else 1
            self.last_seen = now
        elif now - self.last_seen > self.freshness:
            self.hits = 0

    def visible(self, now, *, quiet=False):
        return (not quiet and self.hits >= 1
                and 0 <= now - self.last_seen <= self.freshness)
