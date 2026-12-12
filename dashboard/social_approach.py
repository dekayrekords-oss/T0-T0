"""Pure, bounded person-approach proposal logic.

This module has no sensor, serial, ROS, audio, or motor I/O.  It accepts only
the navigator's RGB-face-plus-depth target record and returns a bounded intent
for the existing motion owner to validate and execute.
"""
import math


def _finite(v):
    return type(v) in (int, float) and math.isfinite(v)


class SocialApproach:
    """Two-frame lock and short approach proposal for one person track."""

    MAX_TOTAL_M = 1.524
    STANDOFF_M = 1.5
    MIN_STANDOFF_M = 1.0
    MAX_STEP_M = 0.15
    MAX_TURN_DEG = 12.0
    MAX_AGE_S = 0.35
    MAX_BBOX_JUMP = 0.22

    def __init__(self):
        self.track_id = None
        self.last_seq = -1
        self.last_seen = None
        self.last_box = None
        self.last_stamp = None
        self.last_now = None
        self.lock_count = 0
        self.spent_m = 0.0
        self.halted = False

    def _abort(self, reason):
        self.halted = True
        self.track_id = None
        self.last_box = None
        self.lock_count = 0
        return {'action': 'abort', 'reason': reason, 'motion_enabled': False,
                'max_total_m': self.MAX_TOTAL_M}

    @staticmethod
    def _box(obs):
        box = obs.get('box')
        if not isinstance(box, dict):
            return None
        vals = [box.get(k) for k in ('x', 'y', 'w', 'h')]
        if (not all(_finite(x) for x in vals) or vals[2] <= 0 or vals[3] <= 0 or
                vals[0] < 0 or vals[1] < 0 or vals[0] + vals[2] > 1 or vals[1] + vals[3] > 1):
            return None
        return tuple(float(x) for x in vals)

    def observe(self, obs, *, now):
        """Return a proposal; ``now`` is the monotonic receipt time in seconds."""
        if self.halted:
            return self._abort('stopped')
        if (not _finite(now) or not isinstance(obs, dict) or
                (self.last_now is not None and now <= self.last_now)):
            return self._abort('invalid_observation')
        self.last_now = now
        if (obs.get('source') != 'face_rgb' and obs.get('source') != 'rgb_face_depth'):
            return self._abort('source_not_rgb_face_depth')
        if obs.get('source') != 'rgb_face_depth':
            return self._abort('source_not_fused')
        if obs.get('detected') is not True or type(obs.get('faces_count')) is not int or obs.get('faces_count') != 1:
            return self._abort('ambiguous_face_count')
        track = obs.get('track_id')
        seq = obs.get('sequence')
        stamp = obs.get('observed_at')
        dist = obs.get('dist_m')
        bearing = obs.get('bearing_deg')
        box = self._box(obs)
        if (not isinstance(track, str) or not track or type(seq) is not int or seq <= self.last_seq or
                not _finite(stamp) or now - stamp < 0 or now - stamp > self.MAX_AGE_S or
                (self.last_stamp is not None and stamp <= self.last_stamp) or
                not _finite(dist) or not 0.0 < dist <= 5.0 or not _finite(bearing) or
                abs(bearing) > 90.0 or box is None):
            return self._abort('invalid_or_stale_target')
        if self.track_id is not None and track != self.track_id:
            return self._abort('target_switched')
        if self.last_box is not None:
            jump = max(abs(box[i] - self.last_box[i]) for i in range(4))
            if jump > self.MAX_BBOX_JUMP:
                return self._abort('target_jump')
        self.track_id, self.last_seq, self.last_seen, self.last_box, self.last_stamp = track, seq, now, box, stamp
        self.lock_count += 1
        if self.lock_count < 2:
            return {'action': 'hold', 'reason': 'acquiring_target', 'motion_enabled': False}
        if dist <= self.MIN_STANDOFF_M:
            return self._abort('person_too_close')
        if self.spent_m >= self.MAX_TOTAL_M:
            return self._abort('approach_budget_exhausted')
        if self.MIN_STANDOFF_M <= dist <= 1.65 and abs(bearing) <= 5.0:
            return {'action': 'arrived', 'track_id': track, 'standoff_m': dist,
                    'motion_enabled': False}
        if abs(bearing) > 5.0:
            return {'action': 'turn', 'track_id': track,
                    'turn_deg': max(-self.MAX_TURN_DEG, min(self.MAX_TURN_DEG, bearing)),
                    'motion_enabled': False, 'requires_motion_owner': True}
        step = min(self.MAX_STEP_M, max(0.0, dist - self.STANDOFF_M),
                   self.MAX_TOTAL_M - self.spent_m)
        if step <= 0.0:
            return {'action': 'arrived', 'track_id': track, 'standoff_m': dist,
                    'motion_enabled': False}
        self.spent_m += step
        return {'action': 'forward', 'track_id': track, 'step_m': step,
                'standoff_m': self.STANDOFF_M, 'motion_enabled': False,
                'requires_motion_owner': True, 'max_step_m': self.MAX_STEP_M}

    def tick(self, *, now):
        if (self.last_seen is None or not _finite(now) or
                (self.last_now is not None and now <= self.last_now) or
                now - self.last_seen > self.MAX_AGE_S):
            return self._abort('target_lost_or_stale')
        self.last_now = now
        return {'action': 'hold', 'reason': 'awaiting_fresh_target', 'motion_enabled': False}

    def stop(self):
        self.halted = True
        return self._abort('stopped')

