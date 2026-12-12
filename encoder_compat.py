"""Offline compatibility calculation for this TX2-connected Roomba 531.

Observed packets 43/44 count UP in both commanded wheel directions.
Direction below is inferred from a verified, unchanged command interval. It is
NOT sensed direction. No serial access, ROS publication, or motor control here.
Requires one authoritative serial owner to supply command epochs and snapshots.
"""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Sample:
    time_s: float
    counts: tuple             # packet 43 left, packet 44 right; unsigned 16-bit
    command: tuple            # left, right mm/s, known successful local command
    requested: tuple          # packet 42 left, packet 41 right, read from robot
    epoch: int                # increment at EVERY command/stop/reconnect event
    mode: int = 2
    safety_clear: bool = True


@dataclass(frozen=True)
class Delta:
    valid: bool
    ticks: tuple = (0, 0)
    reason: str = ''
    direction_source: str = 'command-inferred, not encoder-measured'


def signed_delta(before, after, max_gap_s=0.5, max_ticks_per_s=1500):
    """Reject ambiguous intervals instead of inventing travel or bridging gaps.

    Caller MUST invalidate/rebaseline accumulated pose after invalid results;
    these are missing travel, NOT proof of zero motion. max_ticks_per_s is an
    explicit plausibility ceiling, not a calibration or a speed guarantee.
    Sampling across a command boundary is deliberately dropped, including
    post-stop coasting. It must not be silently omitted in production odometry.
    """
    if not (math.isfinite(max_gap_s) and max_gap_s > 0 and
            math.isfinite(max_ticks_per_s) and max_ticks_per_s > 0):
        raise ValueError('Positive finite limits required')
    for sample in (before, after):
        if not math.isfinite(sample.time_s):
            return Delta(False, reason='invalid timestamp')
        if len(sample.counts) != 2 or any(type(v) is not int or not 0 <= v < 65536 for v in sample.counts):
            return Delta(False, reason='invalid counts')
        if len(sample.command) != 2 or len(sample.requested) != 2:
            return Delta(False, reason='invalid wheel command')
        if any(type(v) is not int or abs(v) > 500 for v in sample.command + sample.requested):
            return Delta(False, reason='invalid wheel command')
        if sample.mode != 2 or not sample.safety_clear:
            return Delta(False, reason='not a verified SAFE interval')
        if sample.command != sample.requested:
            return Delta(False, reason='command/readback mismatch')
    dt = after.time_s - before.time_s
    if not 0 < dt <= max_gap_s:
        return Delta(False, reason='stale or unordered samples')
    if before.epoch != after.epoch or before.command != after.command:
        return Delta(False, reason='command transition or reconnect')
    counts = tuple((b-a) % 65536 for a, b in zip(before.counts, after.counts))
    if any(v > math.ceil(max_ticks_per_s * dt) + 2 for v in counts):
        return Delta(False, reason='counter reset, wrong counter mode, or implausible jump')
    if any(ticks and command == 0 for ticks, command in zip(counts, after.command)):
        return Delta(False, reason='movement with zero command; direction unknown')
    signed = tuple(ticks * (1 if command > 0 else -1 if command < 0 else 0)
                   for ticks, command in zip(counts, after.command))
    return Delta(True, signed)


def body_delta(delta, metres_per_tick, wheel_separation_m):
    """Requires separately measured geometry; returns distance and yaw increment."""
    if not delta.valid:
        raise ValueError('Cannot integrate invalid interval: ' + delta.reason)
    if not all(math.isfinite(v) and v > 0 for v in (metres_per_tick, wheel_separation_m)):
        raise ValueError('Positive finite calibrated geometry required')
    left, right = (ticks * metres_per_tick for ticks in delta.ticks)
    return (left+right)/2, (right-left)/wheel_separation_m
