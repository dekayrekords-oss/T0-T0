"""Fail-closed mapping session policy; never controls the robot."""
import math

class Guard:
    def __init__(self):
        self.origin=None;self.phase='waiting';self.reason='Waiting for fresh stationary odometry'
        self.received=None;self.observed=None;self.pose=None;self.started=None

    def fail(self, reason):
        if self.phase=='halted':return
        self.phase='halted';self.reason=reason

    def accept(self, c, now):
        if self.phase=='halted':return False
        try:
            if c.get('valid_for_test') is not True:
                if self.origin:self.fail('Odometry invalid: '+str(c.get('reason','unknown')))
                return False
            origin=c['origin'];phase=c['phase'];stamp=c['observation_time_s']
            pose=tuple(c[k] for k in ('x_m','y_m','yaw_rad'))
            if not isinstance(origin,str) or len(origin)!=32:raise ValueError('Invalid origin')
            if (not all(type(v) in (int,float) and math.isfinite(v) for v in (*pose,stamp,now)) or
                    now < stamp):
                raise ValueError('Invalid pose/time')
            if abs(pose[0]) > 10000 or abs(pose[1]) > 10000 or abs(pose[2]) > 10000:
                raise ValueError('Odometry pose out of bounds')
            if self.origin and origin!=self.origin:raise ValueError('Odometry origin changed')
            if phase not in ('idle','reserved','moving','coasting'):raise ValueError('Unexpected odometry phase')
            if phase=='reserved' and self.origin:
                if self.observed is not None and stamp<self.observed:raise ValueError('Odometry time moved backwards')
                self.received=now;self.phase='paused';self.reason='Scans paused during test preparation'
                return False
            if now-stamp>.75:raise ValueError('Stale odometry observation')
            if self.observed is not None and stamp<self.observed:raise ValueError('Odometry time moved backwards')
            if not self.origin:
                if phase!='idle':return False
                self.origin=origin;self.started=now
            self.received=now;self.observed=stamp;self.pose=pose
            self.phase='mapping';self.reason='Experimental map; autonomous driving disabled'
            return True
        except (KeyError,TypeError,ValueError) as error:
            self.fail(str(error));return False

    def expire(self,now):
        if self.origin and self.phase!='halted':
            if (type(now) not in (int,float) or not math.isfinite(now) or
                    now<self.received):self.fail('Odometry status lost or clock changed')
            elif now-self.received>.75:self.fail('Odometry status lost or clock changed')
            elif self.phase=='mapping' and now-self.observed>.75:self.fail('Odometry observation expired')
            elif self.phase=='paused' and now-self.observed>7:self.fail('Preparation timeout')
