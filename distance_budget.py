"""Pure estimate for separately supervised fixed forward pulses; never drives.

The scale is provisional, not continuous navigation odometry or measured body
displacement. Motion/slip between separate serial sessions is not established.
"""
import math
import time


class ForwardBudget:
    TARGET_M = .3048
    METRES_PER_TICK = .00045357142857142856
    MAX_PULSES = 18
    MAX_ESTIMATE_M = .325

    def __init__(self, monotonic=None):
        self._clock = monotonic or time.monotonic
        self._started = self._now = self._finite(self._clock(), 'clock')
        self.estimated_m = 0.0
        self.pulses = 0
        self._last_started = None

    @staticmethod
    def _finite(value, name):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('Invalid ' + name)
        return value

    @staticmethod
    def _require(condition, message):
        if not condition:
            raise ValueError(message)

    def _limit(self):
        now = self._finite(self._clock(), 'clock')
        self._require(now >= self._now, 'Clock moved backward')
        self._require(now - self._started < 90, 'Forward request deadline exceeded')
        self._now = now

    def next_duration_ms(self):
        self._limit()
        if self.estimated_m >= self.TARGET_M - .005:
            return None
        self._require(self.pulses < self.MAX_PULSES, 'Forward pulse budget exhausted')
        return 500 if self.TARGET_M - self.estimated_m > .04 else 300

    def _native(self, state, requested):
        self._require(isinstance(state, dict), 'Native sample missing')
        self._require(type(state.get('mode')) is int and state['mode'] == 2
                      and type(state.get('bump_drop')) is int and state['bump_drop'] == 0,
                      'Native mode/bumper/drop fault')
        cliffs = state.get('cliffs')
        self._require(isinstance(cliffs, list) and len(cliffs) == 4
                      and all(type(x) is int and x == 0 for x in cliffs), 'Cliff fault')
        speeds = state.get('requested')
        self._require(isinstance(speeds, (list, tuple)) and len(speeds) == 2
                      and all(type(x) is int for x in speeds)
                      and tuple(speeds) == requested, 'Unexpected speed readback')
        counts = state.get('counts')
        self._require(isinstance(counts, (list, tuple)) and len(counts) == 2
                      and all(type(x) is int and 0 <= x <= 65535 for x in counts),
                      'Invalid native encoder counts')
        return counts

    def consume(self, result):
        self._require(self.next_duration_ms() is not None, 'Target already reached')
        self._require(isinstance(result, dict), 'Result missing')
        self._require(result.get('direction') == 'forward', 'Wrong direction')
        for name, expected in (('passed', True), ('stop_verified', True),
                               ('command_sent', True), ('autonomy_enabled', False),
                               ('cancelled', False)):
            self._require(result.get(name) is expected, 'Unexpected result flag: ' + name)
        self._require(result.get('error') is None, 'Movement error')
        cleanup = result.get('cleanup')
        self._require(isinstance(cleanup, dict) and cleanup.get('zero_written') is True
                      and cleanup.get('power_written') is True, 'Incomplete cleanup')
        duration = result.get('duration_ms')
        self._require(type(duration) is int and duration in (300, 500), 'Invalid profile')
        elapsed = self._finite(result.get('elapsed_to_stop_ms'), 'stop timing')
        self._require(0 < elapsed <= duration, 'Late or absent stop')
        started = self._finite(result.get('motion_started_at_s'), 'start time')
        self._require(started > 0 and (self._last_started is None
                      or started > self._last_started), 'Duplicate/backward result')
        before = self._native(result.get('before'), (0, 0))
        after = self._native(result.get('after'), (0, 0))
        active = result.get('active_samples')
        self._require(isinstance(active, list) and bool(active), 'No active native samples')
        for sample in active:
            self._native(sample, (50, 50))
        deltas = [(b - a) % 65536 for a, b in zip(before, after)]
        self._require(all(1 <= x <= 200 for x in deltas)
                      and max(deltas) / min(deltas) <= 1.35, 'Encoder response invalid')
        claimed = result.get('encoder_delta_unsigned')
        self._require(isinstance(claimed, list) and len(claimed) == 2
                      and all(type(x) is int for x in claimed) and claimed == deltas,
                      'Encoder delta mismatch')
        settled = result.get('settled_count_samples')
        self._require(isinstance(settled, list) and len(settled) >= 3
                      and all(isinstance(pair, (list, tuple)) and len(pair) == 2
                              and all(type(x) is int for x in pair)
                              and list(pair) == list(after) for pair in settled[-3:]),
                      'Encoders not settled')
        estimate = self.estimated_m + sum(deltas) / 2 * self.METRES_PER_TICK
        self._require(estimate <= self.MAX_ESTIMATE_M, 'Distance estimate budget exceeded')
        self.estimated_m = estimate
        self.pulses += 1
        self._last_started = started
