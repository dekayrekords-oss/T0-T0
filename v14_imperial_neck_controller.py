#!/usr/bin/env python3
"""Toto V14 Imperial Streamlined — 6-Axis ST3215 / STS3250 Neck Controller & K-2SO Gesture Engine.

Supports:
  - Exact V14 joint limits, signs, and 2:1 (40T/20T) helical base-yaw gear ratio
  - Feetech / Waveshare ST3215 & STS3250 1 Mbps serial bus SYNC_WRITE (0x83) packet builder
  - Minimum-jerk / smoothstep S-curve trajectory interpolation
  - V14 functional poses (Park [0,0,25,5,0,90], Landscape, Portrait, High Reach, Low Inspect)
  - Star Wars Imperial / K-2SO expressive droid gestures & 300-reaction catalog bridge
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Callable, Iterable, Sequence

TICKS_PER_REV = 4096
CENTER_TICK = 2048
TICKS_PER_DEG = TICKS_PER_REV / 360.0

INST_PING = 0x01
INST_READ = 0x02
INST_WRITE = 0x03
INST_SYNC_WRITE = 0x83
REG_TORQUE_ENABLE = 0x28
REG_GOAL_POSITION_L = 0x2A  # 6 bytes: PosL, PosH, TimeL, TimeH, SpeedL, SpeedH


@dataclass(frozen=True)
class JointSpec:
    index: int
    servo_id: int
    name: str
    servo_model: str
    min_deg: float
    max_deg: float
    sign: int
    gear_ratio: float = 1.0  # servo_shaft_deg / joint_deg
    default_speed_ticks_s: int = 1200


V14_JOINTS: tuple[JointSpec, ...] = (
    JointSpec(0, 1, "base_yaw",   "ST3215",  -15.0,   15.0, -1, gear_ratio=2.0, default_speed_ticks_s=900),
    JointSpec(1, 2, "shoulder",   "STS3250",   0.0,  140.0, -1, gear_ratio=1.0, default_speed_ticks_s=850),
    JointSpec(2, 3, "elbow",      "STS3250", -25.0,   55.0, -1, gear_ratio=1.0, default_speed_ticks_s=900),
    JointSpec(3, 4, "wrist_tilt", "ST3215", -125.0,    5.0, -1, gear_ratio=1.0, default_speed_ticks_s=1200),
    JointSpec(4, 5, "head_yaw",   "ST3215",  -45.0,   45.0, +1, gear_ratio=1.0, default_speed_ticks_s=1500),
    JointSpec(5, 6, "phone_roll", "ST3215",  -90.0,   90.0, +1, gear_ratio=1.0, default_speed_ticks_s=1600),
)

# Calibrated 6-axis preset poses: [base_yaw, shoulder, elbow, wrist_tilt, head_yaw, phone_roll] (deg)
V14_PRESET_POSES: dict[str, tuple[float, float, float, float, float, float]] = {
    "park":         (0.0,   0.0,  25.0,    5.0,   0.0,  90.0),  # 18.1 mm below top plate, clear of LiDAR
    "extended":     (0.0,   0.0,   0.0,    0.0,   0.0,   0.0),
    "landscape":    (0.0,  60.0,  30.0,  -50.0,   0.0,  90.0),  # Standard K-2SO conversational stance
    "portrait":     (0.0,  60.0,  30.0,  -50.0,   0.0,   0.0),
    "desk_stand":   (0.0, 110.0,  -5.0,  -90.0,   0.0,  90.0),  # Feature #9: Desk Assistant eye-level stand
    "high_reach":   (0.0, 140.0, -20.0, -120.0,   0.0,   0.0),  # Standing eye-level interaction
    "tucked_high":  (0.0, 140.0, -15.0, -125.0,   0.0,   0.0),
    "low_inspect":  (0.0,   0.0,  55.0,  -55.0,   0.0,   0.0),  # Floor / pet inspection
}

# Star Wars Imperial / K-2SO expressive droid motifs (relative or absolute keyframes around conversational pose)
# Each entry is a list of (at_ms, [base_yaw, shoulder, elbow, wrist_tilt, head_yaw, phone_roll])
K2SO_IMPERIAL_MOTIFS: dict[str, list[tuple[int, tuple[float, float, float, float, float, float]]]] = {
    "k2so_alert_snap": [
        (0,    (0.0, 60.0, 30.0, -50.0,   0.0,  90.0)),
        (280,  (0.0, 64.0, 26.0, -46.0,  10.0, 102.0)),  # Brisk K-2SO head cock (+12 deg roll)
        (950,  (0.0, 64.0, 26.0, -46.0,   0.0,  96.0)),
        (1400, (0.0, 60.0, 30.0, -50.0,   0.0,  90.0)),
    ],
    "k2so_skeptical_tilt": [
        (0,    (0.0, 60.0, 30.0, -50.0,   0.0,  90.0)),
        (400,  (4.0, 58.0, 32.0, -44.0, -14.0, 108.0)),  # Dry British snark / skeptical 18 deg roll tilt
        (1350, (4.0, 58.0, 32.0, -44.0, -10.0, 105.0)),
        (1900, (0.0, 60.0, 30.0, -50.0,   0.0,  90.0)),
    ],
    "k2so_sentry_scan": [
        (0,    ( 0.0, 65.0, 25.0, -50.0,   0.0, 90.0)),
        (900,  (-8.0, 65.0, 25.0, -48.0, -32.0, 86.0)),  # Imperial security sweep left
        (2100, ( 8.0, 65.0, 25.0, -48.0,  32.0, 94.0)),  # Imperial security sweep right
        (3000, ( 0.0, 60.0, 30.0, -50.0,   0.0, 90.0)),
    ],
    "k2so_affirm_nod": [
        (0,    (0.0, 60.0, 30.0, -50.0, 0.0, 90.0)),
        (260,  (0.0, 60.0, 30.0, -62.0, 0.0, 90.0)),
        (520,  (0.0, 60.0, 30.0, -47.0, 0.0, 90.0)),
        (780,  (0.0, 60.0, 30.0, -57.0, 0.0, 90.0)),
        (1100, (0.0, 60.0, 30.0, -50.0, 0.0, 90.0)),
    ],
    "k2so_dismissive_lookaway": [
        (0,    ( 0.0, 60.0, 30.0, -50.0,  0.0, 90.0)),
        (420,  (-5.0, 56.0, 34.0, -42.0, 28.0, 78.0)),  # Comedic look-away
        (1300, (-5.0, 56.0, 34.0, -42.0, 28.0, 78.0)),
        (1850, ( 0.0, 60.0, 30.0, -50.0,  0.0, 90.0)),
    ],
}


def clamp_pose(pose_deg: Sequence[float]) -> tuple[float, float, float, float, float, float]:
    """Clamp a 6-DOF joint pose to V14's collision-free mechanical limits."""
    if len(pose_deg) != 6:
        raise ValueError(f"Expected 6 joint angles, got {len(pose_deg)}")
    out = []
    for val, spec in zip(pose_deg, V14_JOINTS):
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError(f"Non-finite angle for {spec.name}: {val!r}")
        clamped = max(spec.min_deg, min(spec.max_deg, float(val)))
        out.append(round(clamped, 4))
    return (out[0], out[1], out[2], out[3], out[4], out[5])


def joint_deg_to_ticks(
    pose_deg: Sequence[float],
    trim_deg: Sequence[float] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
) -> tuple[int, int, int, int, int, int]:
    """Convert a 6-DOF V14 pose (deg) into 12-bit ST3215/STS3250 goal ticks (0..4095)."""
    clamped = clamp_pose(pose_deg)
    if len(trim_deg) != 6:
        raise ValueError("trim_deg must have 6 elements")
    ticks = []
    for angle, trim, spec in zip(clamped, trim_deg, V14_JOINTS):
        shaft_deg = (angle + float(trim)) * spec.sign * spec.gear_ratio
        raw = int(round(CENTER_TICK + shaft_deg * TICKS_PER_DEG))
        ticks.append(max(0, min(TICKS_PER_REV - 1, raw)))
    return (ticks[0], ticks[1], ticks[2], ticks[3], ticks[4], ticks[5])


def _st_checksum(body: bytes) -> int:
    return (~sum(body)) & 0xFF


def build_sync_write_goal_packet(
    pose_deg: Sequence[float],
    move_time_ms: int = 600,
    speeds_ticks_s: Sequence[int] | None = None,
    trim_deg: Sequence[float] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
) -> bytes:
    """Build a Feetech/Waveshare ST3215/STS3250 SYNC_WRITE (0x83) packet for all 6 servos."""
    ticks = joint_deg_to_ticks(pose_deg, trim_deg=trim_deg)
    time_val = max(0, min(30000, int(move_time_ms)))
    if speeds_ticks_s is None:
        speeds = [spec.default_speed_ticks_s for spec in V14_JOINTS]
    else:
        if len(speeds_ticks_s) != 6:
            raise ValueError("speeds_ticks_s must have 6 elements")
        speeds = [max(0, min(4095, int(s))) for s in speeds_ticks_s]

    data_len_per_servo = 6  # PosL, PosH, TimeL, TimeH, SpeedL, SpeedH
    payload = bytearray([REG_GOAL_POSITION_L, data_len_per_servo])
    for spec, pos_tick, spd in zip(V14_JOINTS, ticks, speeds):
        payload.extend([
            spec.servo_id,
            pos_tick & 0xFF,
            (pos_tick >> 8) & 0xFF,
            time_val & 0xFF,
            (time_val >> 8) & 0xFF,
            spd & 0xFF,
            (spd >> 8) & 0xFF,
        ])
    length = len(payload) + 2  # instruction + payload + checksum
    body = bytes([0xFE, length, INST_SYNC_WRITE]) + bytes(payload)
    return b"\xFF\xFF" + body + bytes([_st_checksum(body)])


def build_torque_enable_packet(servo_id: int, enable: bool) -> bytes:
    """Build a single-servo WRITE packet for REG_TORQUE_ENABLE (0x28)."""
    if not 1 <= int(servo_id) <= 253:
        raise ValueError("servo_id out of range")
    val = 1 if enable else 0
    body = bytes([int(servo_id), 0x04, INST_WRITE, REG_TORQUE_ENABLE, val])
    return b"\xFF\xFF" + body + bytes([_st_checksum(body)])


def interpolate_pose(
    start_deg: Sequence[float],
    target_deg: Sequence[float],
    u: float,
) -> tuple[float, float, float, float, float, float]:
    """Smoothstep S-curve interpolation between two 6-DOF poses (u in [0, 1])."""
    p0 = clamp_pose(start_deg)
    p1 = clamp_pose(target_deg)
    t = max(0.0, min(1.0, float(u)))
    s = t * t * (3.0 - 2.0 * t)
    return clamp_pose([a + (b - a) * s for a, b in zip(p0, p1)])


def reaction_to_v14_trajectory(
    reaction_id: str,
    base_pose_deg: Sequence[float] = V14_PRESET_POSES["landscape"],
) -> list[tuple[int, tuple[float, float, float, float, float, float]]]:
    """Map any reaction from reactions/catalog.py onto bounded V14 6-axis keyframes."""
    from reactions.catalog import get_reaction

    rx = get_reaction(reaction_id)
    base = clamp_pose(base_pose_deg)
    keyframes = rx["body_gesture"]["keyframes"]
    motif = rx["body_gesture"]["motif"]

    # Subtle K-2SO phone roll accent based on motif
    roll_accent_map = {
        "double_take": 8.0,
        "side_peek": -10.0,
        "ponder": 12.0,
        "knowing_turn": 9.0,
        "tiny_flourish": -8.0,
    }
    roll_accent = roll_accent_map.get(motif, 4.0)

    out: list[tuple[int, tuple[float, float, float, float, float, float]]] = []
    n_frames = len(keyframes)
    for idx, kf in enumerate(keyframes):
        at_ms = int(kf["at_ms"])
        dyaw = float(kf["head_yaw_deg"])
        dpitch = float(kf["head_pitch_deg"])
        is_endpoint = idx == 0 or idx == n_frames - 1
        droll = 0.0 if is_endpoint else (roll_accent if idx % 2 == 1 else -0.5 * roll_accent)
        pose = clamp_pose((
            base[0] + 0.25 * dyaw,   # 25% of yaw shared with base turret
            base[1],
            base[2],
            base[3] + dpitch,        # wrist tilt pitches the head
            base[4] + dyaw,          # head yaw turns the head
            base[5] + droll,         # subtle K-2SO droid head roll cock
        ))
        out.append((at_ms, pose))
    return out


class V14ImperialNeckController:
    """Bounded 6-axis controller for Toto V14 Imperial Streamlined neck."""

    def __init__(
        self,
        serial_write: Callable[[bytes], None] | None = None,
        trim_deg: Sequence[float] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    ):
        self._serial_write = serial_write
        self._trim_deg = tuple(float(x) for x in trim_deg)
        self._current_pose = V14_PRESET_POSES["park"]
        self._history: list[dict] = []

    @property
    def current_pose(self) -> tuple[float, float, float, float, float, float]:
        return self._current_pose

    @property
    def history(self) -> list[dict]:
        return list(self._history)

    def move_to_pose(self, pose_deg: Sequence[float], move_time_ms: int = 700) -> dict:
        clamped = clamp_pose(pose_deg)
        pkt = build_sync_write_goal_packet(clamped, move_time_ms=move_time_ms, trim_deg=self._trim_deg)
        ticks = joint_deg_to_ticks(clamped, trim_deg=self._trim_deg)
        if self._serial_write is not None:
            self._serial_write(pkt)
        self._current_pose = clamped
        record = {
            "pose_deg": clamped,
            "ticks": ticks,
            "move_time_ms": int(move_time_ms),
            "packet_hex": pkt.hex(),
        }
        self._history.append(record)
        return record

    def move_to_preset(self, preset_name: str, move_time_ms: int = 900) -> dict:
        key = preset_name.strip().lower()
        if key not in V14_PRESET_POSES:
            raise ValueError(f"Unknown V14 preset pose: {preset_name!r}")
        return self.move_to_pose(V14_PRESET_POSES[key], move_time_ms=move_time_ms)

    def play_keyframes(
        self,
        keyframes: Iterable[tuple[int, Sequence[float]]],
        sleep_fn: Callable[[float], None] | None = None,
    ) -> list[dict]:
        frames = list(keyframes)
        if not frames:
            return []
        results = []
        prev_ms = frames[0][0]
        for idx, (at_ms, pose) in enumerate(frames):
            dt_ms = max(80, int(at_ms - prev_ms)) if idx > 0 else 250
            if sleep_fn is not None and idx > 0 and at_ms > prev_ms:
                sleep_fn((at_ms - prev_ms) / 1000.0)
            results.append(self.move_to_pose(pose, move_time_ms=dt_ms))
            prev_ms = at_ms
        return results

    def play_k2so_motif(
        self,
        motif_name: str,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> list[dict]:
        if motif_name not in K2SO_IMPERIAL_MOTIFS:
            raise ValueError(f"Unknown K-2SO motif: {motif_name!r}")
        return self.play_keyframes(K2SO_IMPERIAL_MOTIFS[motif_name], sleep_fn=sleep_fn)

    def aim_head_at_azimuth(
        self,
        azimuth_deg: float,
        *,
        shoulder_deg: float = 65.0,
        elbow_deg: float = 25.0,
        wrist_tilt_deg: float = -48.0,
        k2so_roll_cock_deg: float = 8.0,
        move_time_ms: int = 420,
    ) -> dict:
        """Snap V14 base_yaw + head_yaw toward an acoustic TDOA or visual azimuth (-60..+60 deg)."""
        az = max(-60.0, min(60.0, float(azimuth_deg)))
        base_yaw = max(-15.0, min(15.0, round(az * 0.25, 2)))
        head_yaw = max(-45.0, min(45.0, round(az - base_yaw, 2)))
        roll_sign = 1.0 if az >= 0 else -1.0
        roll = 90.0 + (roll_sign * float(k2so_roll_cock_deg) if abs(az) >= 5.0 else 0.0)
        pose = (base_yaw, float(shoulder_deg), float(elbow_deg), float(wrist_tilt_deg), head_yaw, roll)
        rec = self.move_to_pose(pose, move_time_ms=move_time_ms)
        rec["target_azimuth_deg"] = round(az, 2)
        return rec


if __name__ == "__main__":
    ctrl = V14ImperialNeckController()
    for name in ("park", "landscape", "high_reach", "park"):
        rec = ctrl.move_to_preset(name, move_time_ms=800)
        print(f"[{name:10s}] deg={rec['pose_deg']} -> ticks={rec['ticks']} ({len(rec['packet_hex'])//2} bytes)")
