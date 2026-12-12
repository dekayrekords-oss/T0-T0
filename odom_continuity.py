"""Stitch test-local poses only across verified, unchanged idle encoder counts.

This remains wheel odometry: sliding/lifting without wheel counts is invisible.
Any uncertainty latches invalid until an explicit bridge restart/new origin.
"""
import math
import uuid
from odom_preview_core import Preview

class Continuity:
    def __init__(self):
        self.origin=uuid.uuid4().hex
        self.valid=False;self.broken=False;self.phase='waiting'
        self.reason='Waiting for stationary encoder baseline'
        self.anchor=(0.,0.,0.);self.pose=self.anchor
        self.counts=None;self.last_time=0.;self.reserved=None;self.prepare_time=0.
        self.watcher=None;self.watcher_seq=None;self.active=None
        self.distance=0.;self.completed=0
        self.baseline_counts=None;self.baseline_hits=0
        self.serial_health=None
        self.stationary_only=False;self.remaining_s=None;self.battery=None

    def fail(self, reason):
        self.valid=False;self.broken=True;self.phase='invalid';self.reason=reason

    def fresh(self,e,now):
        stamp=e['time_s']
        if (type(stamp) not in (int,float) or type(now) not in (int,float) or
                not math.isfinite(stamp) or not math.isfinite(now) or
                now < stamp or now-stamp > .75):
            raise ValueError('Stale continuity telemetry')
        if not isinstance(e['session'],str) or len(e['session'])!=32 or type(e['seq']) is not int:
            raise ValueError('Invalid continuity identity')
        return stamp

    def observe(self,e,now):
        # Diagnostic counters can update even when pose has latched invalid.
        if isinstance(e.get('serial_health'),dict):
            self.serial_health={k:e['serial_health'].get(k) for k in (
                'reads','reconnects','errors','last_error','max_read_s')}
        if self.broken:return
        try:
            stamp=self.fresh(e,now)
            if e['kind']=='idle_fault':
                if self.counts is None:
                    # No origin exists yet, so wait for a new verified baseline.
                    self.watcher=e['session'];self.watcher_seq=e['seq']
                    self.baseline_hits=0
                    self.reason='Waiting for clear idle baseline: '+str(e.get('reason','read fault'))[:160]
                    return
                raise ValueError('Idle watcher fault: '+str(e.get('reason','read fault'))[:160])
            counts=Preview.pair(e['counts'],True)
            stationary=e.get('stationary_only') is True
            expected_mode=2 if stationary else 1
            if e.get('mode')!=expected_mode or e.get('safety_clear') is not True or Preview.pair(e['requested'])!=(0,0):
                raise ValueError('Idle safety/mode/readback mismatch')
            if self.stationary_only and not stationary:
                raise ValueError('Stationary SAFE observer ended or changed mode')
            if stationary:
                remaining=e.get('remaining_s')
                if type(remaining) not in (int,float) or not math.isfinite(remaining) or not 0<remaining<=3600:
                    raise ValueError('Invalid stationary session lifetime')
                self.stationary_only=True;self.remaining_s=remaining
                self.battery=e.get('battery') if isinstance(e.get('battery'),dict) else None
            if e['kind']=='prepare':
                if self.stationary_only:raise ValueError('Stationary SAFE session does not permit motion tests')
                if not self.valid or self.phase!='idle' or self.reserved or stamp-self.last_time>.75:
                    raise ValueError('Test began without fresh idle baseline')
                if counts!=self.counts:raise ValueError('Movement before test reservation')
                self.reserved=e['session'];self.prepare_time=stamp;self.phase='reserved'
                return
            if e['kind']!='idle':raise ValueError('Unknown idle telemetry')
            if self.watcher is not None and (self.watcher!=e['session'] or e['seq']!=self.watcher_seq+1):
                if self.counts is not None:
                    raise ValueError('Idle watcher restarted or lost a sample')
                self.baseline_hits=0;self.baseline_counts=None
            self.watcher=e['session'];self.watcher_seq=e['seq']
            if self.phase in ('moving','coasting','reserved'):
                raise ValueError('Idle watcher overlapped serial test owner')
            if self.valid and (stamp<self.last_time or stamp-self.last_time>.75):
                raise ValueError('Gap between stationary observations')
            if self.counts is not None and counts!=self.counts:
                raise ValueError('Uncommanded wheel motion while idle')
            if self.counts is None:
                self.baseline_hits=self.baseline_hits+1 if counts==self.baseline_counts else 1
                self.baseline_counts=counts;self.last_time=stamp
                self.reason='Waiting for three stable idle snapshots'
                if self.baseline_hits<3:return
            self.counts=counts;self.last_time=stamp;self.valid=True;self.phase='idle'
            self.reason=('Stationary SAFE session; motion tests blocked' if self.stationary_only
                         else 'Provisional wheel pose; idle counts monitored')
        except (KeyError,TypeError,ValueError,OverflowError) as error:self.fail(str(error))

    def test_event(self,e,core,now):
        if self.broken:return
        try:
            stamp=self.fresh(e,now)
            if not core.valid:raise ValueError('Test pose invalid: '+core.reason)
            if e['kind']=='start':
                if (not self.valid or self.phase!='reserved' or self.reserved!=e['session'] or
                    stamp-self.prepare_time>6 or tuple(e['counts'])!=self.counts):
                    raise ValueError('Unverified transition into motion')
                self.active=e['session']
            elif self.active!=e['session']:
                raise ValueError('Unexpected active test session')
            ax,ay,heading=self.anchor
            self.pose=(ax+math.cos(heading)*core.x-math.sin(heading)*core.y,
                       ay+math.sin(heading)*core.x+math.cos(heading)*core.y,
                       heading+core.yaw)
            self.last_time=stamp;self.phase=core.phase
            self.reason='Provisional wheel pose; direction command-inferred'
            if e['kind']=='finish':
                self.anchor=self.pose;self.counts=tuple(e['counts'])
                self.distance+=core.distance;self.completed+=1
                self.reserved=None;self.active=None;self.phase='idle'
        except (KeyError,TypeError,ValueError,OverflowError) as error:self.fail(str(error))

    def expire(self,now,core):
        if not self.valid:return
        if (type(now) not in (int,float) or not math.isfinite(now) or
                now < self.last_time):
            self.fail('Continuity clock invalid or moved backwards');return
        if self.phase=='reserved':
            if now-self.prepare_time>6:self.fail('Test preparation timed out')
        elif self.phase in ('moving','coasting'):
            if not core.valid or now-self.last_time>.75:self.fail('Active odometry gap/fault')
        elif now-self.last_time>.75:self.fail('Stationary encoder watcher missing')

    def status(self):
        return dict(origin=self.origin,valid_for_test=self.valid,navigation_valid=False,
                    serial_health=self.serial_health,
                    stationary_only=self.stationary_only,remaining_s=self.remaining_s,battery=self.battery,
                    observation_time_s=self.last_time,
                    phase=self.phase,reason=self.reason,x_m=self.pose[0],y_m=self.pose[1],
                    yaw_rad=self.pose[2],completed_tests=self.completed,
                    reset_required=self.broken,direction_source='command_inferred',
                    limitation='Wheel slip or lifting/sliding without wheel rotation is unobserved')
