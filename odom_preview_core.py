"""Test-stroke odometry only. No hardware access; never feeds navigation.

Uses measured count magnitudes and INFERRED command sign, including bounded
coast after a zero command. External pushes/slip are not observable here.
Every stroke has a separate local origin, never silently bridged across tests.
"""
import math

class Preview:
    def __init__(self, metres_per_tick, separation):
        # Permissive bounds for supported Roomba commissioning geometry;
        # this is not a calibration substitute.
        if (type(metres_per_tick) not in (int, float) or type(separation) not in (int, float) or
                not math.isfinite(metres_per_tick) or not math.isfinite(separation) or
                not 1e-6 <= metres_per_tick <= .01 or not .05 <= separation <= 1.):
            raise ValueError('Invalid geometry')
        self.scale, self.separation = metres_per_tick, separation
        self.session = None
        self.phase = 'waiting'
        self.reason = 'No supervised test received'
        self.valid = False
        self.x = self.y = self.yaw = self.distance = 0.
        self.last_time = 0.
        self.stop_time = None
        self.seq = -1
        self.seen = set()
        self.stable = 0

    def fail(self, reason):
        self.valid = False
        self.phase = 'invalid'
        self.reason = reason

    def expire(self, now):
        if self.phase in ('moving', 'coasting'):
            if type(now) not in (int, float) or not math.isfinite(now) or now < self.last_time:
                self.fail('Telemetry clock invalid or moved backwards')
            elif now-self.last_time > .75:
                self.fail('Telemetry gap; pose incomplete')

    @staticmethod
    def pair(value, counts=False):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError('Expected wheel pair')
        if any(type(v) is not int or not (0 <= v < 65536 if counts else abs(v) <= 50) for v in value):
            raise ValueError('Wheel pair out of range')
        return tuple(value)

    def accept(self, event, now):
        try:
            self._accept(event, now)
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            self.fail('Rejected telemetry: ' + str(error))
        return self.valid

    def _accept(self, e, now):
        stamp = e['time_s']
        if (type(stamp) not in (float, int) or type(now) not in (float, int) or
                not math.isfinite(stamp) or not math.isfinite(now) or
                now < stamp or now-stamp > .75):
            raise ValueError('Stale timestamp')
        kind, session, seq = e['kind'], e['session'], e['seq']
        if not isinstance(session, str) or len(session) != 32 or type(seq) is not int:
            raise ValueError('Invalid session/sequence')
        if kind == 'start':
            if self.phase in ('moving', 'coasting') or session in self.seen or seq != 0:
                raise ValueError('Overlapping or replayed start')
            command = self.pair(e['command'])
            counts = self.pair(e['counts'], True)
            if command == (0, 0) or e.get('mode') != 2 or e.get('safety_clear') is not True:
                raise ValueError('Unverified start')
            self.session, self.seq = session, seq
            self.seen.add(session)
            self.command, self.counts = command, counts
            self.last_time = stamp
            self.count_time = stamp
            self.x = self.y = self.yaw = self.distance = 0.
            self.stop_time = None
            self.stable = 0
            self.valid = True
            self.phase = 'moving'
            self.reason = 'Provisional geometry; direction inferred from command'
            return
        if session != self.session or seq != self.seq + 1:
            raise ValueError('Lost/reordered sample or wrong session')
        self.seq = seq
        if not self.valid:
            return  # Invalid remains latched until a new explicitly started test.
        if stamp < self.last_time or stamp-self.last_time > .75:
            raise ValueError('Unordered or missing interval')
        if kind == 'error':
            raise ValueError('Test owner reported a fault')
        if kind == 'stop':
            if self.phase not in ('moving','coasting'):
                raise ValueError('Unexpected stop')
            self.phase = 'coasting'
            if self.stop_time is None:self.stop_time = stamp
            self.last_time = stamp
            return
        if kind not in ('sample', 'finish') or self.phase not in ('moving','coasting'):
            raise ValueError('Unexpected event')
        counts = self.pair(e['counts'], True)
        requested = self.pair(e['requested'])
        if e.get('safety_clear') is not True:
            raise ValueError('Safety input unknown or asserted')
        if kind == 'finish':
            if self.phase != 'coasting' or e.get('mode') != 1 or requested != (0,0) or self.stable < 3:
                raise ValueError('Finish without settled passive state')
            if counts != self.counts:
                raise ValueError('Movement after settle')
            self.phase = 'finished'
            self.last_time = stamp
            return
        if e.get('mode') != 2:
            raise ValueError('Not in SAFE mode')
        expected = self.command if self.phase == 'moving' else (0,0)
        if requested != expected:
            raise ValueError('Command/readback mismatch')
        if self.stop_time is not None and stamp-self.stop_time > 1.5:
            raise ValueError('Stop coast too long')
        dt = stamp-self.count_time
        ticks = tuple((b-a)%65536 for a,b in zip(self.counts,counts))
        if any(t > math.ceil(max(dt,0)*1500)+2 for t in ticks):
            raise ValueError('Counter reset or implausible tick jump')
        if any(t and c == 0 for t,c in zip(ticks,self.command)):
            raise ValueError('Uncommanded wheel movement')
        dl,dr = (t*self.scale*(1 if c > 0 else -1 if c < 0 else 0)
                 for t,c in zip(ticks,self.command))
        ds,da = (dl+dr)/2,(dr-dl)/self.separation
        if abs(da) < 1e-9:
            local_x,local_y=ds,0.
        else:
            local_x,local_y=ds*math.sin(da)/da,ds*(1-math.cos(da))/da
        self.x += math.cos(self.yaw)*local_x-math.sin(self.yaw)*local_y
        self.y += math.sin(self.yaw)*local_x+math.cos(self.yaw)*local_y
        self.yaw += da
        self.distance += (abs(dl)+abs(dr))/2
        if not all(math.isfinite(v) for v in (self.x, self.y, self.yaw, self.distance)):
            raise ValueError('Non-finite derived pose')
        self.stable = (self.stable+1 if counts == self.counts else 1) if self.phase == 'coasting' else 0
        self.counts,self.last_time=counts,stamp
        self.count_time=stamp

    def status(self):
        return {'session':self.session,'phase':self.phase,'valid_for_test':self.valid,
                'navigation_valid':False,'reason':self.reason,'x_m':self.x,'y_m':self.y,
                'yaw_rad':self.yaw,'direction_source':'command_inferred',
                'geometry':'provisional','origin':'reset per supervised test'}
