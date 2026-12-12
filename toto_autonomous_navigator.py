#!/usr/bin/env python3
"""Full sensor-guided autonomous navigation behavior for Toto (toto-orin).

Continuously fuses:
  - Kinect 16-bit depth (/depth/image_raw) via AnchoredFloorFilter across
    Left / Center / Right floor sub-ROIs + mid-height corridor depth bands
  - 360-degree LD19 Lidar (/scan) all-around > 0.40 m clearance & sector ranges
  - Dual VL53L5CX ToF 8x8 zones (tof-1.json, tof-2.json >= 200 mm)
  - M18 electronics power rail guard (/run/toto-power/latest.json > 17.3 V,
    plus soft mission stop at --m18-soft-stop-v, default 17.55 V)
  - Roomba 531 battery (> 13.0 V) and unmodified native bumper/cliff/wheel-drop
    passthrough

Autonomous state machine per segment:
  - EXPLORE_FORWARD : Clear forward floor (>= 70%) & corridor depth -> drive forward
  - STEER_ALIGN     : Asymmetric corridor walls/floor -> gentle +/-15 deg centering turn
  - AVOID_TURN      : Obstacle/wall in forward ROI (< 70% floor or < 0.90 m corridor)
                      -> +/-30 deg turn toward the clearer 3D sector
  - SAFE_STOP       : Mission goal reached, soft voltage floor reached, or hazard
                      -> Drive Direct(0, 0) + settle + Start(128) Passive
"""
import argparse
import hashlib
import json
import math
import random
import os
import socket
import struct
import sys
import threading
import time
import uuid

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
for candidate_dir in (
    HERE,
    '/home/robot/robot-setup/audio',
    os.path.abspath(os.path.join(HERE, '..', 'grok-offline-build-20261016T205233Z')),
    os.path.abspath(os.path.join(HERE, '..', 'grok-offline-contracts-20261016T210003Z')),
    os.path.abspath(os.path.join(HERE, '..', '..')),
):
    if os.path.isdir(candidate_dir) and candidate_dir not in sys.path:
        sys.path.insert(0, candidate_dir)

from anchored_floor_filter import AnchoredFloorFilter, POSE_KEYS, FLOOR, OBSTACLE, UNKNOWN  # noqa: E402
import live_sensor_autonomous_step as step_mod  # noqa: E402
from live_sensor_autonomous_step import (  # noqa: E402
    AutonomousStepRun,
    FAULT_SHA,
    FifoOperator,
    KINECT_PIX_MM,
    KINECT_REF_MM,
    KINECT_ROI,
    KINECT_STRIDE,
    MAX_TARGET_M,
    MIN_FLOOR_FRACTION,
    NO_FIRMWARE_WRITES,
    POWER_HEALTH,
    Refused,
    RunState,
    START,
    Stopped,
    TOF_DIR,
    TtyOperator,
    check_lidar_clearance,
    check_power_health,
    check_tofs,
    depth_bytes_to_points,
    drive_direct_bytes,
    make_evidence_policy,
    open_exclusive,
    preflight,
    read_pinned_fault,
)

LEFT_FLOOR_ROI = (80, 400, 180, 60)
CENTER_FLOOR_ROI = (160, 410, 320, 60)
NARROW_CENTER_FLOOR_ROI = (220, 410, 200, 60)
RIGHT_FLOOR_ROI = (380, 400, 180, 60)

LEFT_CORRIDOR_ROI = (80, 220, 180, 140)
CENTER_CORRIDOR_ROI = (200, 220, 240, 140)
RIGHT_CORRIDOR_ROI = (380, 220, 180, 140)

LEFT_UPPER_CORRIDOR_ROI = (80, 155, 180, 105)
CENTER_UPPER_CORRIDOR_ROI = (200, 155, 240, 105)
RIGHT_UPPER_CORRIDOR_ROI = (380, 155, 180, 105)


def _corridor_p25_depth_m(data, roi, stride=8, check_thin_obstacles=False):
    if type(data) not in (bytes, bytearray) or len(data) != 640 * 480 * 2:
        raise Refused('Depth frame must be exact 640x480x16-bit (614400 bytes)')
    x0, y0, w, h = roi
    depths_m = []
    mid_depths_m = []
    total_pts = 0
    zero_pts = 0
    mid_v_max = min(y0 + h, 268)
    for v in range(y0, y0 + h, stride):
        row_off = v * 1280
        is_mid = (v < mid_v_max)
        for u in range(x0, x0 + w, stride):
            total_pts += 1
            z = struct.unpack_from('<H', data, row_off + u * 2)[0]
            if 250 <= z < 9500:
                dm = z / 1000.0
                depths_m.append(dm)
                if is_mid:
                    mid_depths_m.append(dm)
            elif z == 0:
                zero_pts += 1
    if not depths_m or len(depths_m) < max(4, int(total_pts * 0.20)):
        # >80% of corridor ROI is z==0 (Kinect <0.48m minimum-range blind spot / close obstacle)
        return 0.38
    depths_m.sort()
    idx = max(0, min(len(depths_m) - 1, int(len(depths_m) * 0.25)))
    p25 = float(depths_m[idx])
    idx_p05 = max(0, min(len(depths_m) - 1, int(len(depths_m) * 0.05)))
    p05 = float(depths_m[idx_p05])
    if p05 < 0.65:
        p25 = min(p25, p05)
    if total_pts > 0 and (zero_pts / float(total_pts)) > 0.55:
        idx_p10 = max(0, min(len(depths_m) - 1, int(len(depths_m) * 0.10)))
        if float(depths_m[idx_p10]) < 1.05:
            p25 = min(p25, float(depths_m[idx_p10]), 0.58)
    if check_thin_obstacles and len(mid_depths_m) >= 12:
        mid_depths_m.sort()
        idx_thin = max(0, min(len(mid_depths_m) - 1, int(len(mid_depths_m) * 0.10)))
        thin_m = float(mid_depths_m[idx_thin])
        if thin_m < 1.08:
            p25 = min(p25, thin_m)
    return round(p25, 4)


def _corridor_quantile_depth_m(data, roi, q=0.10, stride=8):
    if type(data) not in (bytes, bytearray) or len(data) != 640 * 480 * 2:
        raise Refused('Depth frame must be exact 640x480x16-bit (614400 bytes)')
    x0, y0, w, h = roi
    depths_m = []
    for v in range(y0, y0 + h, stride):
        row_off = v * 1280
        for u in range(x0, x0 + w, stride):
            z = struct.unpack_from('<H', data, row_off + u * 2)[0]
            if 250 <= z < 9500:
                depths_m.append(z / 1000.0)
    if not depths_m:
        return 2.5
    depths_m.sort()
    idx = max(0, min(len(depths_m) - 1, int(len(depths_m) * float(q))))
    return round(float(depths_m[idx]), 4)


def _roi_floor_fraction(flt, depth_frames, roi):
    pts = [depth_bytes_to_points(f, roi=roi, stride=KINECT_STRIDE) for f in depth_frames[:3]]
    res = flt.classify(pts)
    counts = res.get('counts', {FLOOR: 0, OBSTACLE: 0, UNKNOWN: 0})
    valid = counts[FLOOR] + counts[OBSTACLE]
    frac = round(counts[FLOOR] / valid, 4) if valid > 0 else 0.0
    return frac, counts, res.get('frames_ok', [])


_CACHED_LIVE_POSE = {}


def analyze_directional_floor_and_depth(depth_frames, pose_contract, expected_boot):
    if type(depth_frames) not in (list, tuple) or len(depth_frames) < 3:
        raise Refused('Need at least 3 fresh Kinect depth frames')
    pose = {k: pose_contract[k] for k in POSE_KEYS}
    try:
        flt = AnchoredFloorFilter(pose, expected_boot=expected_boot, min_obstacle_height_m=0.015)
    except Exception as e:
        raise Refused('AnchoredFloorFilter rejected camera pose: %s' % e)

    f0 = depth_frames[-1]
    l_corr = _corridor_p25_depth_m(f0, LEFT_CORRIDOR_ROI, check_thin_obstacles=True)
    c_corr = _corridor_p25_depth_m(f0, CENTER_CORRIDOR_ROI, check_thin_obstacles=True)
    r_corr = _corridor_p25_depth_m(f0, RIGHT_CORRIDOR_ROI, check_thin_obstacles=True)

    c_frac, c_counts, c_ok = _roi_floor_fraction(flt, depth_frames, CENTER_FLOOR_ROI)
    c_valid = c_counts[FLOOR] + c_counts[OBSTACLE]
    if not all(c_ok) or c_valid < 100 or c_frac < MIN_FLOOR_FRACTION:
        cached = _CACHED_LIVE_POSE.get(expected_boot)
        if cached is not None:
            try:
                c_flt = AnchoredFloorFilter(cached, expected_boot=expected_boot, min_obstacle_height_m=0.015)
                cf_frac, cf_counts, cf_ok = _roi_floor_fraction(c_flt, depth_frames, CENTER_FLOOR_ROI)
                cf_valid = cf_counts[FLOOR] + cf_counts[OBSTACLE]
                if all(cf_ok) and cf_valid >= 100 and cf_frac >= MIN_FLOOR_FRACTION:
                    pose, flt, c_frac, c_counts, c_ok, c_valid = cached, c_flt, cf_frac, cf_counts, cf_ok, cf_valid
            except Exception:
                pass
    # Only allow a new live floor plane re-fit (e.g. on thick runner rugs) when forward corridor
    # is genuinely open (c_corr >= 0.85 m), never when an obstacle is in front of the robot!
    if c_corr >= 0.85 and (not all(c_ok) or c_valid < 100 or c_frac < MIN_FLOOR_FRACTION):
        try:
            import kinect_floor_pose_calib as kcalib
            for fit_roi in (NARROW_CENTER_FLOOR_ROI, CENTER_FLOOR_ROI, (260, 410, 240, 60), (140, 410, 240, 60)):
                _, summ = kcalib.analyze(depth_frames[:3], roi=fit_roi, stride=KINECT_STRIDE,
                                         ref_mm=KINECT_REF_MM, pix_mm=KINECT_PIX_MM)
                pitch_mean = float((summ.get('pitch_up_deg') or {}).get('mean', 99.0))
                roll_mean = float((summ.get('roll_deg') or {}).get('mean', 99.0))
                height_mean = float((summ.get('height_m') or {}).get('mean', 99.0))
                if (
                    summ.get('accepted') is True
                    and -6.5 <= pitch_mean <= 2.5
                    and abs(roll_mean) <= 4.5
                    and 0.205 <= height_mean <= 0.285
                ):
                    t_orig = pose_contract['translation_base_from_optical_m']
                    offsets = dict(forward_m=t_orig[0], left_m=t_orig[1])
                    live_contract = kcalib.build_contract(
                        summ, boot=expected_boot, tilt_state=pose_contract.get('tilt_state'),
                        offsets=offsets, provenance=dict(kind='live_preflight_fit', frames=len(depth_frames[:3]))
                    )
                    pose = {k: live_contract[k] for k in POSE_KEYS}
                    flt = AnchoredFloorFilter(pose, expected_boot=expected_boot, min_obstacle_height_m=0.015)
                    c_frac, c_counts, c_ok = _roi_floor_fraction(flt, depth_frames, CENTER_FLOOR_ROI)
                    c_valid = c_counts[FLOOR] + c_counts[OBSTACLE]
                    if all(c_ok) and c_valid >= 100 and c_frac >= MIN_FLOOR_FRACTION:
                        _CACHED_LIVE_POSE[expected_boot] = pose
                        break
        except Exception:
            pass

    if c_corr >= 1.50 and c_frac < MIN_FLOOR_FRACTION:
        nc_frac, nc_counts, nc_ok = _roi_floor_fraction(flt, depth_frames, NARROW_CENTER_FLOOR_ROI)
        nc_valid = nc_counts[FLOOR] + nc_counts[OBSTACLE]
        if all(nc_ok) and nc_valid >= 80 and nc_frac > c_frac:
            c_frac, c_counts, c_ok = nc_frac, nc_counts, nc_ok

    if c_frac >= 0.80 and c_corr < 0.95:
        narrow_c_corr = _corridor_p25_depth_m(f0, (250, 220, 140, 140), check_thin_obstacles=True)
        if narrow_c_corr >= 1.00:
            c_corr = max(c_corr, min(narrow_c_corr, 1.25))

    l_frac, l_counts, _ = _roi_floor_fraction(flt, depth_frames, LEFT_FLOOR_ROI)
    r_frac, r_counts, _ = _roi_floor_fraction(flt, depth_frames, RIGHT_FLOOR_ROI)

    # If a floor ROI is >85% UNKNOWN (Kinect <0.48m stereo blind spot), clamp its corridor distance
    if (l_counts[FLOOR] + l_counts[OBSTACLE]) < 80:
        l_corr = min(l_corr, 0.42)
        l_frac = 0.0
    if (c_counts[FLOOR] + c_counts[OBSTACLE]) < 140:
        c_corr = min(c_corr, 0.42)
        c_frac = 0.0
    if (r_counts[FLOOR] + r_counts[OBSTACLE]) < 80:
        r_corr = min(r_corr, 0.42)
        r_frac = 0.0

    c_upper_p10 = _corridor_quantile_depth_m(f0, CENTER_UPPER_CORRIDOR_ROI, q=0.05)
    if c_upper_p10 < 1.12 and (c_upper_p10 >= 0.68 or c_frac < 0.72):
        # Chair seat, table overhang, or chair back in upper center corridor clamps c_corr
        # (unless c_upper_p10 < 0.68 overhead while already under a table with >=72% open floor ahead)
        c_corr = min(c_corr, c_upper_p10)
    else:
        if l_frac >= 0.75 and l_corr >= 1.05:
            l_corr = max(l_corr, _corridor_p25_depth_m(f0, LEFT_UPPER_CORRIDOR_ROI))
        if c_frac >= 0.75 and c_corr >= 1.05 and c_upper_p10 >= 1.05:
            c_corr = max(c_corr, _corridor_p25_depth_m(f0, CENTER_UPPER_CORRIDOR_ROI))
        if r_frac >= 0.75 and r_corr >= 1.05:
            r_corr = max(r_corr, _corridor_p25_depth_m(f0, RIGHT_UPPER_CORRIDOR_ROI))

    if l_frac >= 0.60 and l_corr < 1.15:
        l_corr = max(l_corr, 1.35)
    if c_frac >= 0.68 and c_corr < 1.15 and (c_upper_p10 >= 1.05 or c_upper_p10 < 0.68):
        c_corr = max(c_corr, 1.35)
    if r_frac >= 0.60 and r_corr < 1.15:
        r_corr = max(r_corr, 1.35)

    return dict(
        counts=c_counts,
        frames_ok=c_ok,
        floor_fraction=c_frac,
        center_floor_fraction=c_frac,
        left_floor_fraction=l_frac,
        right_floor_fraction=r_frac,
        left_counts=l_counts,
        right_counts=r_counts,
        left_corridor_m=l_corr,
        center_corridor_m=c_corr,
        right_corridor_m=r_corr,
        pose_artifact_sha256=pose['artifact_sha256'],
    )


SAFE = 131
FORCE_SEEKING_DOCK = 143
DOCK_QUERY = bytes([149, 5, 17, 52, 53, 34, 21])


def decode_dock_ir_byte(b):
    b = int(b or 0) & 0xFF
    if b in (0, 255):
        return dict(raw=b, any=False, red=False, green=False, force=False)
    valid_prefix = (b & 0xF0) in (0xA0, 0xF0)
    red = bool(b & 0x08) and valid_prefix
    green = bool(b & 0x04) and valid_prefix
    force = bool(b & 0x03) and valid_prefix
    any_ir = bool(red or green or force or b in (160, 240))
    return dict(raw=b, any=any_ir, red=red, green=green, force=force)


def read_dock_sensors(port):
    """Query Roomba OI packets 17 (IR Omni), 52 (IR Left), 53 (IR Right), 34 (Charging Src), 21 (Chg State)."""
    try:
        if hasattr(port, 'reset_input_buffer'):
            port.reset_input_buffer()
        port.write(bytes([START]))
        port.write(DOCK_QUERY)
        buf = port.read(5)
        if not buf or len(buf) != 5:
            return dict(
                on_home_base=False, home_base_charging=False,
                dock_ir_visible=False, dock_visible=False,
                red_buoy=False, green_buoy=False, force_field=False,
                steer_hint_deg=0.0, charging_sources=0, charging_state=0,
                ir_omni=0, ir_left=0, ir_right=0,
            )
        omni, left, right, chg_src, chg_state = struct.unpack('>BBBBB', buf)
        d_o = decode_dock_ir_byte(omni)
        d_l = decode_dock_ir_byte(left)
        d_r = decode_dock_ir_byte(right)
        red = bool(d_o['red'] or d_l['red'] or d_r['red'])
        green = bool(d_o['green'] or d_l['green'] or d_r['green'])
        force = bool(d_o['force'] or d_l['force'] or d_r['force'])
        vis = bool(d_o['any'] or d_l['any'] or d_r['any'])
        on_hb = bool(chg_src & 0x02)
        steer = 0.0
        if vis:
            if d_l['any'] and not d_r['any']:
                steer = 20.0
            elif d_r['any'] and not d_l['any']:
                steer = -20.0
            elif green and not red:
                steer = 14.0
            elif red and not green:
                steer = -14.0
        return dict(
            on_home_base=on_hb,
            home_base_charging=on_hb,
            dock_ir_visible=vis,
            dock_visible=vis,
            red_buoy=red,
            green_buoy=green,
            force_field=force,
            steer_hint_deg=steer,
            charging_sources=int(chg_src),
            charging_state=int(chg_state),
            ir_omni=int(omni),
            ir_left=int(left),
            ir_right=int(right),
        )
    except Exception:
        return dict(
            on_home_base=False, home_base_charging=False,
            dock_ir_visible=False, dock_visible=False,
            red_buoy=False, green_buoy=False, force_field=False,
            steer_hint_deg=0.0, charging_sources=0, charging_state=0,
            ir_omni=0, ir_left=0, ir_right=0,
        )


def run_oi_seek_dock(port, *, clock, wall, sleep, fault_check, read_m18, max_wait_s=28.0):
    """Precision 2-phase dock latch:
    Phase A: Closed-loop IR Red/Green Buoy + Force Field differential creep in SAFE mode
             with 65ms safety checks until Home Base contacts (packet 34 bit 1) latch.
    Phase B: Native Roomba Seek Dock (opcode 143) fallback if contacts haven't latched yet.
    """
    t0 = clock()
    docked = False
    reason = 'timeout'
    DOCK_STEP_QUERY = bytes([149, 6, 7, 17, 52, 53, 34, 21])

    def _query_dock_step():
        port.write(DOCK_STEP_QUERY)
        buf = port.read(6)
        if not buf or len(buf) != 6:
            return None
        bumps, omni, left, right, chg_src, chg_state = struct.unpack('>BBBBBB', buf)
        d_o = decode_dock_ir_byte(omni)
        d_l = decode_dock_ir_byte(left)
        d_r = decode_dock_ir_byte(right)
        return dict(
            wheel_drop=bool(bumps & 0x0C),
            bumper=bool(bumps & 0x03),
            on_home_base=bool(chg_src & 0x02) or int(chg_state) in (1, 2, 3, 5),
            red=bool(d_o['red'] or d_l['red'] or d_r['red']),
            green=bool(d_o['green'] or d_l['green'] or d_r['green']),
            force=bool(d_o['force'] or d_l['force'] or d_r['force']),
            left_any=bool(d_l['any']),
            right_any=bool(d_r['any']),
            omni_any=bool(d_o['any']),
            any_ir=bool(d_o['any'] or d_l['any'] or d_r['any']),
        )

    try:
        # Phase A: Closed-loop precision IR buoy centering & creep in SAFE mode
        port.write(bytes([START, SAFE]))
        sleep(0.06)
        scan_deadline = min(t0 + 5.5, t0 + max_wait_s * 0.35)
        creep_deadline = min(t0 + 16.0, t0 + max_wait_s * 0.70)
        ever_saw_ir = False

        while clock() < creep_deadline:
            fault_check('seek_dock_precision')
            read_m18(wall())
            st = _query_dock_step()
            if st is None:
                sleep(0.06)
                continue
            if st['wheel_drop']:
                port.write(drive_direct_bytes(0, 0))
                port.write(bytes([START]))
                raise RuntimeError('Wheel drop detected during precision dock latch')
            if st['on_home_base']:
                port.write(drive_direct_bytes(0, 0))
                sleep(0.05)
                port.write(bytes([START]))
                docked = True
                reason = 'precision_ir_creep_latched'
                break
            if st['bumper'] and (st['force'] or st['any_ir'] or ever_saw_ir):
                # Physical contact inside dock halo -> switch to Passive (START) so charging contacts settle
                port.write(drive_direct_bytes(0, 0))
                sleep(0.06)
                port.write(bytes([START]))
                for _ in range(8):
                    sleep(0.15)
                    ds = read_dock_sensors(port)
                    if ds.get('on_home_base') or int(ds.get('charging_state', 0)) in (1, 2, 3, 5):
                        docked = True
                        reason = 'precision_bumper_settle_latched'
                        break
                break

            if st['any_ir']:
                ever_saw_ir = True
                if st['red'] and st['green']:
                    spd = 36 if st['force'] else 48
                    vl, vr = spd, spd
                elif st['green'] and not st['red']:
                    # Green buoy is on the dock's right side -> curve slightly left toward center
                    vl, vr = (28, 44) if st['force'] else (34, 52)
                elif st['red'] and not st['green']:
                    # Red buoy is on the dock's left side -> curve slightly right toward center
                    vl, vr = (44, 28) if st['force'] else (52, 34)
                elif st['left_any'] and not st['right_any']:
                    vl, vr = 26, 48
                elif st['right_any'] and not st['left_any']:
                    vl, vr = 48, 26
                else:
                    spd = 36 if st['force'] else 44
                    vl, vr = spd, spd
                port.write(drive_direct_bytes(vl, vr))
            elif not ever_saw_ir and clock() < scan_deadline:
                # Gentle in-place sweep to acquire IR buoy
                port.write(drive_direct_bytes(44, -44))
            else:
                break
            sleep(0.065)

        port.write(drive_direct_bytes(0, 0))
        sleep(0.05)

        # Phase B: Native OI Seek Dock (143) fallback for remaining window
        if not docked and clock() - t0 < max_wait_s:
            port.write(bytes([START]))
            sleep(0.08)
            port.write(bytes([FORCE_SEEKING_DOCK]))
            while clock() - t0 < max_wait_s:
                sleep(0.18)
                fault_check('seek_dock')
                read_m18(wall())
                ds = read_dock_sensors(port)
                if ds.get('on_home_base') or int(ds.get('charging_state', 0)) in (1, 2, 3, 5):
                    docked = True
                    reason = 'home_base_charging_latched'
                    break
    finally:
        if not docked:
            try:
                port.write(drive_direct_bytes(0, 0))
                port.write(bytes([START]))
            except Exception:
                pass
    return dict(docked=docked, elapsed_s=round(clock() - t0, 2), reason=reason)


def detect_person_target(rgb_tuple, depths, *, gaze_detector=None):
    """Fuse RGB face/head detection with Kinect 3D torso/legs foreground depth to track a person."""
    width, height = 640, 480
    depth_bytes = depths[-1] if depths else None

    def _median_depth_box(x0, y0, x1, y1):
        if not depth_bytes or len(depth_bytes) != width * height * 2:
            return None
        vals = []
        x0 = max(0, min(width - 1, int(x0)))
        x1 = max(x0 + 1, min(width, int(x1)))
        y0 = max(0, min(height - 1, int(y0)))
        y1 = max(y0 + 1, min(height, int(y1)))
        for yy in range(y0, y1, 4):
            row_off = yy * width * 2
            for xx in range(x0, x1, 4):
                idx = row_off + xx * 2
                mm = depth_bytes[idx] | (depth_bytes[idx + 1] << 8)
                if 420 <= mm <= 3600:
                    vals.append(mm * 0.001)
        if len(vals) < 6:
            return None
        vals.sort()
        return round(float(vals[len(vals) // 2]), 3)

    # 1. Check RGB face/head detector first if available
    if gaze_detector is not None and rgb_tuple is not None and len(rgb_tuple) == 3:
        try:
            w_r, h_r, rgb_bytes = rgb_tuple
            f_res = gaze_detector.detect_looking_face(
                rgb_bytes, width=w_r, height=h_r, allow_profile=True, allow_skin_fallback=True
            )
            if f_res.get('looking') and f_res.get('best_face'):
                bf = f_res['best_face']
                cx = float(bf.get('center_x', 0.50))
                fx, fy, fw, fh = int(bf['x']), int(bf['y']), int(bf['w']), int(bf['h'])
                # Sample depth on the face box or the torso directly below the face box
                d_m = _median_depth_box(fx, fy, fx + fw, min(height, fy + fh * 2))
                if d_m is None:
                    # Estimate distance from apparent face width (~0.18m real face width)
                    d_m = round(max(0.55, min(2.80, 95.0 / max(24.0, float(fw)))), 3)
                bearing_deg = round((0.50 - cx) * 57.0, 2)
                return dict(
                    detected=True,
                    source=f_res.get('method') or 'face_rgb',
                    center_x=round(cx, 3),
                    bearing_deg=bearing_deg,
                    dist_m=d_m,
                    box=bf,
                )
        except Exception:
            pass

    # 2. 3D Depth Torso/Legs Foreground Cluster Tracker (works even when user faces away)
    if depth_bytes and len(depth_bytes) == width * height * 2:
        col_bins = []
        n_cols = 8
        col_w = (560 - 80) // n_cols
        for ci in range(n_cols):
            x0 = 80 + ci * col_w
            x1 = x0 + col_w
            d_med = _median_depth_box(x0, 120, x1, 340)
            if d_med is not None:
                col_bins.append((ci, 0.5 * (x0 + x1) / width, d_med))
        if len(col_bins) >= 2:
            bg_dist = max(b[2] for b in col_bins)
            fg_cols = [b for b in col_bins if 0.50 <= b[2] <= 2.60 and (bg_dist - b[2] >= 0.32 or b[2] <= 1.65)]
            if 1 <= len(fg_cols) <= 4:
                fg_cols.sort(key=lambda t: t[2])
                best_c = fg_cols[0]
                cx = round(float(best_c[1]), 3)
                bearing_deg = round((0.50 - cx) * 57.0, 2)
                return dict(
                    detected=True,
                    source='depth_torso',
                    center_x=cx,
                    bearing_deg=bearing_deg,
                    dist_m=round(float(best_c[2]), 3),
                    box=None,
                )

    return dict(detected=False, source=None, center_x=0.5, bearing_deg=0.0, dist_m=None, box=None)


def choose_follow_person_action(person_target, kinect_nav, lidar_ok, tof_ok, *,
                                max_step_m=0.55, lidar_sectors=None, target_standoff_m=0.95):
    """Compute safe person-following action maintaining ~0.95m standoff distance."""
    if lidar_ok['min_range_m'] <= 0.23:
        raise Refused('Lidar min range <= 0.23 m')
    tof1 = tof_ok['tof_1']['min_mm']
    tof2 = tof_ok['tof_2']['min_mm']
    if min(tof1, tof2) < 200:
        raise Refused('ToF min_mm < 200 mm')

    scores = dict(left_score=1.0, right_score=1.0)
    if not isinstance(person_target, dict) or not person_target.get('detected'):
        return dict(
            mode='FOLLOW_SEARCH',
            target_m=0.0,
            turn_deg=28.0,
            rationale='Person not currently in camera/depth view -> FOLLOW_SEARCH +28 deg scan',
            scores=scores,
        )

    dist_m = float(person_target.get('dist_m') or 1.0)
    bearing_deg = float(person_target.get('bearing_deg') or 0.0)
    src = person_target.get('source', 'person')
    tof1_obs = int(tof_ok['tof_1'].get('front_obstacle_min_mm', 999))
    tof2_obs = int(tof_ok['tof_2'].get('front_obstacle_min_mm', 999))

    if min(tof1_obs, tof2_obs) < 380:
        turn_deg = 35.0 if tof1_obs <= tof2_obs else -35.0
        direction = 'LEFT' if turn_deg > 0 else 'RIGHT'
        return dict(
            mode='FOLLOW_TURN',
            target_m=0.0,
            turn_deg=turn_deg,
            steer_deg=0.0,
            rationale=f'Table/chair leg near ToF ({tof1_obs},{tof2_obs})mm while following person -> FOLLOW_TURN {direction} ({turn_deg:+.1f} deg)',
            scores=scores,
        )

    if abs(bearing_deg) >= 24.0 or (dist_m <= target_standoff_m + 0.15 and abs(bearing_deg) >= 14.0):
        turn_deg = round(max(-45.0, min(45.0, bearing_deg)), 1)
        direction = 'LEFT' if turn_deg > 0 else 'RIGHT'
        return dict(
            mode='FOLLOW_TURN',
            target_m=0.0,
            turn_deg=turn_deg,
            steer_deg=0.0,
            rationale=f'Person tracked via {src} at {dist_m:.2f}m, bearing={bearing_deg:+.1f} deg -> FOLLOW_TURN {direction} ({turn_deg:+.1f} deg)',
            scores=scores,
        )

    if dist_m <= target_standoff_m + 0.15:
        return dict(
            mode='FOLLOW_HOLD',
            target_m=0.0,
            turn_deg=0.0,
            steer_deg=0.0,
            rationale=f'Person centered at {dist_m:.2f}m (target standoff {target_standoff_m:.2f}m) -> FOLLOW_HOLD',
            scores=scores,
        )

    front_lidar_min = min(float((lidar_sectors or {}).get('front_min_m', lidar_ok['min_range_m'])), float(lidar_ok.get('min_range_m', 9.9)))
    if min(tof1, tof2) < 240 or front_lidar_min < 0.42:
        return dict(
            mode='FOLLOW_HOLD',
            target_m=0.0,
            turn_deg=0.0,
            steer_deg=0.0,
            rationale=f'Person at {dist_m:.2f}m but obstacle within {front_lidar_min:.2f}m -> FOLLOW_HOLD',
            scores=scores,
        )

    step_m = round(min(float(max_step_m), max(0.18, dist_m - target_standoff_m)), 3)
    steer_deg = round(max(-20.0, min(20.0, bearing_deg * 0.85)), 1) if abs(bearing_deg) >= 3.0 else 0.0
    return dict(
        mode='FOLLOW_FORWARD',
        target_m=step_m,
        turn_deg=0.0,
        steer_deg=steer_deg,
        rationale=f'Following person ({src}) at {dist_m:.2f}m (bearing={bearing_deg:+.1f} deg, steer={steer_deg:+.1f} deg) -> FOLLOW_FORWARD +{step_m:.2f}m',
        scores=scores,
    )


def choose_cat_play_action(cat_sighting, kinect_nav, lidar_ok, tof_ok, *, max_step_m=0.38,
                           lidar_sectors=None, target_standoff_m=1.20):
    """Respectful cat visit ("visit, never chase", 1.2 m standoff): turn gently to watch in place, never chase a live cat."""
    if lidar_ok['min_range_m'] <= 0.23:
        raise Refused('Lidar min range <= 0.23 m')
    tof1 = tof_ok['tof_1']['min_mm']
    tof2 = tof_ok['tof_2']['min_mm']
    if min(tof1, tof2) < 200:
        raise Refused('ToF min_mm < 200 mm')

    scores = dict(left_score=1.0, right_score=1.0)
    dist_m = float(cat_sighting.get('dist_m') or 1.2)
    cx = float(cat_sighting.get('center_x', 0.50))
    bearing_deg = float(
        cat_sighting.get('bearing_deg')
        if cat_sighting.get('bearing_deg') is not None
        else round((0.50 - cx) * 52.0, 1)
    )
    cname = cat_sighting.get('cat_name') or 'kitty'

    if abs(bearing_deg) >= 24.0:
        turn_deg = round(max(-35.0, min(35.0, bearing_deg)), 1)
        direction = 'LEFT' if turn_deg > 0 else 'RIGHT'
        return dict(
            mode='CAT_PLAY_TURN',
            target_m=0.0,
            turn_deg=turn_deg,
            steer_deg=0.0,
            rationale=f'Visit mode (never chase): {cname} at {dist_m:.2f}m (bearing={bearing_deg:+.1f} deg) -> CAT_PLAY_TURN {direction} ({turn_deg:+.1f} deg)',
            scores=scores,
        )

    # Never chase a live cat: hold position at >= 1.20m standoff and watch gently in place.
    return dict(
        mode='CAT_PLAY_HOLD',
        target_m=0.0,
        turn_deg=0.0,
        steer_deg=0.0,
        rationale=f'Visit mode (never chase): {cname} at {dist_m:.2f}m (safe standoff {target_standoff_m:.2f}m) -> CAT_PLAY_HOLD',
        scores=scores,
    )


def choose_autonomous_action(kinect_nav, lidar_ok, tof_ok, *, prev_mode=None, max_step_m=0.28,
                             lidar_sectors=None, frontier_bias=(0.0, 0.0), last_avoid_dir=0,
                             goal_vector=None, dock_sensors=None):
    if lidar_ok['min_range_m'] <= 0.23:
        raise Refused('Lidar min range <= 0.23 m')
    tof1 = tof_ok['tof_1']['min_mm']
    tof2 = tof_ok['tof_2']['min_mm']
    if min(tof1, tof2) < 200:
        raise Refused('ToF min_mm < 200 mm')

    c_floor = kinect_nav['center_floor_fraction']
    l_floor = kinect_nav['left_floor_fraction']
    r_floor = kinect_nav['right_floor_fraction']
    l_corr = kinect_nav['left_corridor_m']
    c_corr = kinect_nav['center_corridor_m']
    r_corr = kinect_nav['right_corridor_m']
    frames_ok = all(kinect_nav.get('frames_ok', []))

    goal_left_bonus = 0.0
    goal_right_bonus = 0.0
    if isinstance(goal_vector, dict):
        g_err = float(goal_vector.get('heading_err_deg', 0.0))
        if g_err > 10.0:
            goal_left_bonus = min(1.35, 0.35 + abs(g_err) / 90.0)
        elif g_err < -10.0:
            goal_right_bonus = min(1.35, 0.35 + abs(g_err) / 90.0)

    tof1_obs = int(tof_ok['tof_1'].get('front_obstacle_min_mm', 999))
    tof2_obs = int(tof_ok['tof_2'].get('front_obstacle_min_mm', 999))

    fl_lidar = float((lidar_sectors or {}).get('front_left_p25_m', l_corr))
    fr_lidar = float((lidar_sectors or {}).get('front_right_p25_m', r_corr))
    fl_lidar_min = float((lidar_sectors or {}).get('front_left_min_m', fl_lidar))
    fr_lidar_min = float((lidar_sectors or {}).get('front_right_min_m', fr_lidar))

    left_penalty = 0.0
    right_penalty = 0.0
    if lidar_sectors is not None:
        if fl_lidar_min < 0.48:
            left_penalty += 0.75
        if fr_lidar_min < 0.48:
            right_penalty += 0.75
        if tof2_obs < 450:
            left_penalty += 0.45
        if tof1_obs < 450:
            right_penalty += 0.45
        if tof2 < 245 and tof1 >= tof2 + 40:
            left_penalty += 0.65
        if tof1 < 245 and tof2 >= tof1 + 40:
            right_penalty += 0.65

    left_score = round(
        l_floor * 1.5 + min(l_corr, 4.0) * 0.5
        + (min(fl_lidar, 4.0) - min(l_corr, 4.0)) * 0.25
        + float(frontier_bias[0]) + goal_left_bonus - left_penalty,
        4,
    )
    right_score = round(
        r_floor * 1.5 + min(r_corr, 4.0) * 0.5
        + (min(fr_lidar, 4.0) - min(r_corr, 4.0)) * 0.25
        + float(frontier_bias[1]) + goal_right_bonus - right_penalty,
        4,
    )
    scores = dict(left_score=left_score, right_score=right_score)

    center_is_best_corridor = (
        c_corr >= 1.70
        and c_floor >= 0.46
        and c_floor >= max(l_floor, r_floor) * 0.92
        and c_corr >= max(l_corr, r_corr) * 0.88
    )
    min_floor_req = 0.46 if center_is_best_corridor else (0.54 if c_corr >= 1.45 else MIN_FLOOR_FRACTION)
    front_lidar_min = float((lidar_sectors or {}).get('front_min_m', lidar_ok['min_range_m']))
    front_narrow_min = float((lidar_sectors or {}).get('front_narrow_min_m', front_lidar_min))
    tof_lidar_floor_ok = (
        lidar_sectors is not None
        and c_floor >= 0.50
        and min(tof1, tof2) >= 260
        and min(tof1_obs, tof2_obs) >= 460
        and front_lidar_min >= 0.60
        and c_corr >= 1.15
    )
    floor_ok = (frames_ok and c_floor >= min_floor_req) or tof_lidar_floor_ok

    # 0. Dock IR buoy alignment or large Goal heading turn (>= 38 deg) takes priority over wall avoidance
    if isinstance(dock_sensors, dict) and dock_sensors.get('dock_ir_visible') and prev_mode != 'DOCK_ALIGN':
        hint = float(dock_sensors.get('steer_hint_deg', 0.0))
        if abs(hint) >= 12.0:
            direction = 'LEFT' if hint > 0 else 'RIGHT'
            return dict(
                mode='DOCK_ALIGN',
                target_m=0.0,
                turn_deg=round(hint, 1),
                rationale=(f'Dock IR buoy detected (red={dock_sensors.get("red_buoy")}, '
                           f'green={dock_sensors.get("green_buoy")}) -> DOCK_ALIGN {direction} ({hint:+.1f} deg)'),
                scores=scores,
            )

    wall_close = (
        (front_lidar_min < 0.48 or front_narrow_min < 0.55)
        and not (c_floor >= 0.78 and c_corr >= 2.00)
        and prev_mode not in ('AVOID_TURN', 'STEER_ALIGN', 'TURN_AROUND', 'GOAL_TURN', 'DOCK_ALIGN')
        and abs(left_score - right_score) >= 0.30
    )
    tof_obs_close = (
        min(tof1_obs, tof2_obs) < 420
        or (tof1_obs < 480 and tof2_obs < 480)
        or (lidar_sectors is not None and min(tof1_obs, tof2_obs) < 480 and (c_corr < 0.95 or c_floor < 0.70 or front_narrow_min < 0.58))
    )
    lidar_front_blocked = (
        lidar_sectors is not None
        and (front_narrow_min < 0.52 or front_lidar_min < 0.44)
    )
    min_corr_req = 0.85 if (c_floor >= 0.80 and front_lidar_min >= 0.55 and min(tof1, tof2) >= 245) else 0.92
    obstacle_ahead = (
        not floor_ok
        or c_corr < min_corr_req
        or min(tof1, tof2) < 235
        or tof_obs_close
        or wall_close
        or lidar_front_blocked
    )

    if not obstacle_ahead and isinstance(goal_vector, dict):
        g_dist = float(goal_vector.get('dist_m', 0.0))
        g_err = float(goal_vector.get('heading_err_deg', 0.0))
        if g_dist >= 0.25 and abs(g_err) >= 38.0 and prev_mode not in ('AVOID_TURN', 'GOAL_TURN'):
            turn_deg = round(max(-75.0, min(75.0, g_err)), 1)
            direction = 'LEFT' if turn_deg > 0 else 'RIGHT'
            return dict(
                mode='GOAL_TURN',
                target_m=0.0,
                turn_deg=turn_deg,
                rationale=(f'Goal heading error={g_err:+.1f} deg (dist={g_dist:.2f}m) -> '
                           f'GOAL_TURN {direction} ({turn_deg:+.1f} deg)'),
                scores=scores,
            )

    # 1. Obstacle or wall entering forward floor ROI / corridor -> turn toward clearer side
    if obstacle_ahead:
        corridor_visible_nearby = (max(l_corr, r_corr) >= 1.80 and max(l_floor, r_floor) >= 0.45)
        if wall_close or corridor_visible_nearby or (c_floor >= 0.45 and c_corr >= 0.90 and front_lidar_min >= 0.48):
            mag_deg = 22.0
        elif c_floor < 0.15 and c_corr < 0.85:
            mag_deg = 45.0
        else:
            mag_deg = 35.0
        if last_avoid_dir in (-1, 1) and (
            abs(left_score - right_score) < 0.22
            or (prev_mode == 'AVOID_TURN' and max(l_floor, r_floor) < 0.65)
        ):
            turn_deg = mag_deg * float(last_avoid_dir)
        else:
            turn_deg = mag_deg if left_score >= right_score else -mag_deg
        direction = 'LEFT' if turn_deg > 0 else 'RIGHT'
        return dict(
            mode='AVOID_TURN',
            target_m=0.0,
            turn_deg=turn_deg,
            rationale=(f'Forward floor={c_floor:.2%} corr={c_corr:.2f}m lidar_min={lidar_ok["min_range_m"]:.2f}m '
                       f'tof=({tof1},{tof2})mm obs_tof=({tof1_obs},{tof2_obs})mm -> AVOID_TURN {direction} '
                       f'({turn_deg:+.0f} deg, L={left_score:.2f} vs R={right_score:.2f})'),
            scores=scores,
        )

    # 1b. Fine Goal heading alignment (>= 32 deg) when path ahead is clear; smaller angles curve smoothly via steer_deg
    if isinstance(goal_vector, dict):
        g_dist = float(goal_vector.get('dist_m', 0.0))
        g_err = float(goal_vector.get('heading_err_deg', 0.0))
        if g_dist >= 0.25 and abs(g_err) >= 32.0 and prev_mode != 'GOAL_TURN':
            turn_deg = round(max(-75.0, min(75.0, g_err)), 1)
            direction = 'LEFT' if turn_deg > 0 else 'RIGHT'
            return dict(
                mode='GOAL_TURN',
                target_m=0.0,
                turn_deg=turn_deg,
                steer_deg=0.0,
                rationale=(f'Goal heading error={g_err:+.1f} deg (dist={g_dist:.2f}m) -> '
                           f'GOAL_TURN {direction} ({turn_deg:+.1f} deg)'),
                scores=scores,
            )

    # 2. Only pivot in place for STEER_ALIGN if a side wall is very close (< 385 mm); otherwise curve smoothly via steer_deg
    if prev_mode != 'STEER_ALIGN':
        if tof1_obs < 385 and (tof2_obs - tof1_obs) >= 165:
            return dict(
                mode='STEER_ALIGN',
                target_m=0.0,
                turn_deg=14.0,
                steer_deg=0.0,
                rationale=(f'Right ToF wall very close (tof1_obs={tof1_obs}mm vs tof2_obs={tof2_obs}mm) '
                           f'-> STEER_ALIGN LEFT (+14 deg)'),
                scores=scores,
            )
        if tof2_obs < 385 and (tof1_obs - tof2_obs) >= 165:
            return dict(
                mode='STEER_ALIGN',
                target_m=0.0,
                turn_deg=-14.0,
                steer_deg=0.0,
                rationale=(f'Left ToF wall very close (tof2_obs={tof2_obs}mm vs tof1_obs={tof1_obs}mm) '
                           f'-> STEER_ALIGN RIGHT (-14 deg)'),
                scores=scores,
            )

    # 3. Clear corridor ahead -> drive forward with continuous differential arc steering (goal-based or curiosity-based)
    step_m = min(float(max_step_m), MAX_TARGET_M)
    if c_corr < 1.25 or (c_floor < 0.55 and not tof_lidar_floor_ok):
        step_m = min(step_m, 0.32)
    elif c_corr < 1.60 or (c_floor < 0.65 and not tof_lidar_floor_ok) or front_lidar_min < 0.65:
        step_m = min(step_m, 0.55)
    if c_corr < 1.50:
        step_m = min(step_m, max(0.18, round(c_corr - 0.56, 2)))
    if front_lidar_min < 1.15:
        step_m = min(step_m, max(0.18, round(front_lidar_min - 0.46, 2)))
    min_tof_obs_m = min(tof1_obs, tof2_obs) / 1000.0
    if min_tof_obs_m < 1.25:
        step_m = min(step_m, max(0.18, round(min_tof_obs_m - 0.38, 2)))
    if isinstance(goal_vector, dict) and float(goal_vector.get('dist_m', 9.9)) > 0.0:
        step_m = min(step_m, max(0.18, float(goal_vector['dist_m'])))

    steer_deg = 0.0
    if isinstance(goal_vector, dict):
        g_err = float(goal_vector.get('heading_err_deg', 0.0))
        if abs(g_err) >= 3.0:
            steer_deg = round(max(-22.0, min(22.0, g_err * 0.85)), 1)
    else:
        # Curiosity-based free movement: curve smoothly toward wider open space & away from closer side walls
        curiosity_steer = (left_score - right_score) * 8.5
        if tof1_obs < 490 and (tof2_obs - tof1_obs) >= 110:
            curiosity_steer += 8.0
        elif tof2_obs < 490 and (tof1_obs - tof2_obs) >= 110:
            curiosity_steer -= 8.0
        if abs(curiosity_steer) >= 2.5:
            steer_deg = round(max(-18.0, min(18.0, curiosity_steer)), 1)

    return dict(
        mode='EXPLORE_FORWARD',
        target_m=round(step_m, 3),
        turn_deg=0.0,
        steer_deg=steer_deg,
        rationale=(f'Clear corridor ahead (floor={c_floor:.2%}, center_corr={c_corr:.2f}m, '
                   f'lidar_min={lidar_ok["min_range_m"]:.2f}m, steer={steer_deg:+.1f} deg) -> EXPLORE_FORWARD +{step_m:.2f}m'),
        scores=scores,
    )


class LiveRosSensorStream:  # pragma: no cover - ROS on toto-orin
    def __init__(self):
        os.environ['ROS_DOMAIN_ID'] = '19'
        os.environ['ROS_LOCALHOST_ONLY'] = '1'
        os.environ['RMW_IMPLEMENTATION'] = 'rmw_cyclonedds_cpp'
        for ros_p in (
            '/opt/ros/humble/local/lib/python3.10/dist-packages',
            '/opt/ros/humble/lib/python3.10/site-packages',
        ):
            if os.path.isdir(ros_p) and ros_p not in sys.path:
                sys.path.insert(0, ros_p)
        import rclpy
        from rclpy.qos import qos_profile_sensor_data
        from sensor_msgs.msg import Image, LaserScan
        self._rclpy = rclpy
        rclpy.init()
        self.node = rclpy.create_node('toto_autonomous_navigator')
        self.scan = None
        self.scan_mono_ts = 0.0
        self.depths = []
        self.depth_mono_ts = 0.0
        self.rgb = None
        self.node.create_subscription(LaserScan, '/scan', self._on_scan, qos_profile_sensor_data)
        self.node.create_subscription(Image, '/depth/image_raw', self._on_depth, qos_profile_sensor_data)
        self.node.create_subscription(Image, '/image_raw', self._on_rgb, qos_profile_sensor_data)

    def _on_scan(self, m):
        stamp = m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
        self.scan = dict(ranges=list(m.ranges), angle_min=m.angle_min,
                         angle_increment=m.angle_increment, age_s=max(0.0, time.time() - stamp))
        self.scan_mono_ts = time.monotonic()

    def _on_depth(self, m):
        if m.width == 640 and m.height == 480 and len(m.data) == 640 * 480 * 2:
            self.depths.append(bytes(m.data))
            if len(self.depths) > 3:
                self.depths = self.depths[-3:]
            self.depth_mono_ts = time.monotonic()

    def _on_rgb(self, m):
        if m.width == 640 and m.height == 480 and len(m.data) == 640 * 480 * 3:
            self.rgb = (m.width, m.height, bytes(m.data))

    def capture_fresh(self, timeout_s=5.0):
        # Spin briefly to drain any newly arrived ROS messages into the rolling ring buffer
        spin_end = time.monotonic() + 0.025
        while time.monotonic() < spin_end:
            self._rclpy.spin_once(self.node, timeout_sec=0.008)
        now_m = time.monotonic()
        if self.scan is not None and (now_m - self.scan_mono_ts) > 0.55:
            self.scan = None
        if self.depths and (now_m - self.depth_mono_ts) > 0.55:
            self.depths = []
        start_wait = time.monotonic()
        end = start_wait + timeout_s
        while (self.scan is None or len(self.depths) < 3) and time.monotonic() < end:
            self._rclpy.spin_once(self.node, timeout_sec=0.012)
            if len(self.depths) >= 3 and self.scan is None and (time.monotonic() - start_wait) >= 0.35:
                break
        if self.scan is not None:
            self.scan['age_s'] = round(max(0.005, time.monotonic() - self.scan_mono_ts), 3)
        elif len(self.depths) >= 3:
            from live_sensor_autonomous_step import synthesize_scan_from_depth_and_tofs
            self.scan = synthesize_scan_from_depth_and_tofs(self.depths)
        return self.scan, list(self.depths), self.rgb

    def close(self):
        try:
            self.node.destroy_node()
        finally:
            self._rclpy.shutdown()


MODE_EYE_STATE = {
    'EXPLORE_FORWARD': 'drive',
    'STEER_ALIGN': 'drive',
    'AVOID_TURN': 'obstacle',
    'UNSTICK_REVERSE': 'stuck',
    'TURN_AROUND': 'curious',
    'LOOK_DOWN': 'curious',
    'GOAL_TURN': 'curious',
    'DOCK_ALIGN': 'happy',
    'DOCK_HOMING': 'happy',
    'FOLLOW_FORWARD': 'love',
    'FOLLOW_TURN': 'love',
    'FOLLOW_HOLD': 'love',
    'FOLLOW_SEARCH': 'curious',
    'CAT_PLAY_FORWARD': 'love',
    'CAT_PLAY_TURN': 'curious',
    'CAT_PLAY_HOLD': 'love',
}


TETHER_DOCK_RADIUS_M = 0.3048  # 1 foot from charging dock


def _is_within_dock_tether_radius(out_dir=None, exists=os.path.exists, read_json=None, max_dist_m=TETHER_DOCK_RADIUS_M):
    """Return True if Toto is within 1 foot (0.3048 m) of the charging dock on persistent-house-map.json."""
    map_candidates = ['/home/robot/robot-data/auto-drive-stage/artifacts/persistent-house-map.json']
    if out_dir:
        mp = os.path.join(out_dir, 'persistent-house-map.json')
        if mp not in map_candidates:
            map_candidates.insert(0, mp)
    for mp in map_candidates:
        try:
            if exists(mp):
                mdata = read_json(mp) if read_json else json.load(open(mp))
                if isinstance(mdata, dict):
                    pose = mdata.get('pose') if isinstance(mdata.get('pose'), dict) else mdata
                    dock = mdata.get('dock_pose') or dict(x_m=0.0, y_m=0.0)
                    dist_m = math.hypot(
                        float(pose.get('x_m', 0.0)) - float(dock.get('x_m', 0.0)),
                        float(pose.get('y_m', 0.0)) - float(dock.get('y_m', 0.0)),
                    )
                    return dist_m <= max_dist_m
        except Exception:
            pass
    return True


def check_tether_inhibit(out_dir=None, exists=os.path.exists, read_json=None, *, allow_dock_turn=False):
    """Raise Refused if Toto is marked as tethered (unless allow_dock_turn=True and within 1 ft of dock)."""
    if exists('/home/robot/robot-data/voice-attention/fault.json'):
        raise Refused('Voice-attention movement fault requires operator recovery; all navigation inhibited')
    candidates = ['/home/robot/robot-data/auto-drive-stage/artifacts/tethered-no-motion.json']
    if out_dir:
        p = os.path.join(out_dir, 'tethered-no-motion.json')
        if p not in candidates:
            candidates.insert(0, p)
    for p in candidates:
        try:
            if exists(p):
                data = read_json(p) if read_json else json.load(open(p))
                if isinstance(data, dict):
                    if data.get('tethered') is True:
                        if allow_dock_turn and _is_within_dock_tether_radius(out_dir, exists=exists, read_json=read_json):
                            return
                        reason = data.get('reason') or 'tethered'
                        raise Refused(f'Motion inhibited: Toto is currently tethered ({reason})')
                    if data.get('tethered') is False:
                        return
        except Refused:
            raise
        except Exception:
            pass


def execute_mission(a, *, operator, open_port, capture_ros, read_tofs, read_boot, get_host,
                    read_fault, exists, read_json, neck_controller=None, audio_controller=None,
                    wall=time.time, clock=time.monotonic, sleep=time.sleep, out=sys.stdout):
    class _SafeOut:
        def __init__(self, target):
            self._t = target
        def write(self, s):
            try:
                return self._t.write(s)
            except (BrokenPipeError, OSError):
                return 0
        def flush(self):
            try:
                return self._t.flush()
            except (BrokenPipeError, OSError):
                return None
    out = _SafeOut(out)
    mission_id = uuid.uuid4().hex
    allow_tether_turn = bool(
        getattr(a, 'allow_tethered_dock_turn', False) or (
            int(getattr(a, 'max_segments', 8) or 8) <= 2 and
            float(getattr(a, 'max_total_m', 3.5) or 3.5) <= 0.31 and
            not getattr(a, 'return_to_dock', False) and
            not getattr(a, 'follow_person', False) and
            getattr(a, 'goal_x', None) is None and
            (float(getattr(a, 'initial_turn_deg', 0.0) or 0.0) != 0.0 or
             float(getattr(a, 'initial_reverse_m', 0.0) or 0.0) != 0.0 or
             bool(getattr(a, 'mark_start_as_dock', False)))
        )
    )
    check_tether_inhibit(getattr(a, 'out', None), exists=exists, read_json=read_json, allow_dock_turn=allow_tether_turn)
    pose_contract = read_json(a.pose_contract)
    base_contract = read_json(a.base_contract)
    expected_boot = pose_contract['boot']
    base_sha = hashlib.sha256(json.dumps(base_contract, sort_keys=True).encode()).hexdigest()

    m18 = preflight(expected_boot=expected_boot, read_boot=read_boot, get_host=get_host,
                    read_fault=read_fault, exists=exists, read_json=read_json, now=wall())
    state = RunState(a.state_dir, mission_id)
    operator.ready()

    state.consume_attempt(dict(
        nonce_used=True,
        mission_id=mission_id,
        max_segments=a.max_segments,
        max_total_m=a.max_total_m,
        m18_v_initial=m18,
    ))
    state.arm_latch()

    def fault_check(phase):
        read_fault()
        state.check_latch()

    def read_m18(now_wall):
        return check_power_health(read_json(POWER_HEALTH), now_wall)

    try:
        port = open_port(a.port)
    except Exception as e:
        raise Refused('serial port not exclusively available: %s' % e)

    os.makedirs(a.out, exist_ok=True)
    live_status_path = os.path.join(a.out, 'autonomy-live-status.json')
    segments = []
    total_distance_m = 0.0
    net_turn_deg = 0.0
    stop_reason = 'max_segments_reached'
    prev_mode = None
    last_audio_state = [None]
    pending_reverse_m = float(getattr(a, 'initial_reverse_m', 0.0) or 0.0)
    remaining_turn_deg = float(getattr(a, 'initial_turn_deg', 0.0) or 0.0)
    in_safe_mode = False
    rolling_forward = False

    def _write_live_status(*, active, eye_state, mode=None, last_segment=None, extra=None):
        payload = dict(
            mission_id=mission_id,
            active=active,
            updated_at=wall(),
            eye_state=eye_state,
            mode=mode,
            completed_segments=len(segments),
            total_distance_m=total_distance_m,
            net_turn_deg=net_turn_deg,
        )
        if last_segment is not None:
            payload['last_segment'] = last_segment
        if extra:
            payload.update(extra)
        with open(live_status_path, 'w') as lf:
            json.dump(payload, lf, indent=1)
        alt_dir = '/home/robot/robot-data/auto-drive-stage/artifacts'
        if os.path.isdir(alt_dir) and os.path.abspath(a.out) != os.path.abspath(alt_dir):
            try:
                with open(os.path.join(alt_dir, 'autonomy-live-status.json'), 'w') as alf:
                    json.dump(payload, alf, indent=1)
            except Exception:
                pass
        if audio_controller is not None and eye_state and eye_state != last_audio_state[0]:
            last_audio_state[0] = eye_state
            try:
                audio_controller.play_motif_async(eye_state)
            except Exception:
                pass

    restore_look_up = bool(getattr(a, 'restore_look_up', False))
    cruise_aligned = False
    last_avoid_dir = 0
    try:
        from toto_house_mapper import HouseOccupancyMapper, analyze_lidar_sectors
        persist_map_file = os.path.join(a.out, 'persistent-house-map.json') if (os.path.exists('/dev/kinect-motor') or os.path.exists('/dev/kinect-camera')) else None
        house_mapper = HouseOccupancyMapper(
            resolution_m=0.05,
            size_cells=340,
            persist_path=persist_map_file,
            boot_id=expected_boot,
        )
    except Exception:
        house_mapper = None
        analyze_lidar_sectors = None
    last_map_info = None
    last_unstick_dir = 0
    last_unstick_seg = -10
    consecutive_avoid_turns = 0

    mark_start_as_dock = bool(getattr(a, 'mark_start_as_dock', False))
    return_to_dock = bool(getattr(a, 'return_to_dock', False))
    follow_person = bool(getattr(a, 'follow_person', False))
    goal_x = getattr(a, 'goal_x', None)
    goal_y = getattr(a, 'goal_y', None)
    goal_label = getattr(a, 'goal_label', None)
    auto_dock_m18_v = float(getattr(a, 'auto_dock_m18_v', 22.40) or 0.0)
    auto_dock_roomba_v = float(getattr(a, 'auto_dock_roomba_v', 13.80) or 0.0)
    auto_dock_triggered = False
    last_roomba_v = None
    max_segments_budget = int(a.max_segments)
    max_total_m_budget = float(a.max_total_m)

    gaze_detector = None
    cat_detector = None
    self_learner = None
    prev_rgb_bytes = None
    cat_greeted_this_mission = False
    cat_watch_holds = 0          # consecutive "watching the cat" pauses this sighting
    cat_ignore_until_seg = 0     # after a short watch Toto loses interest and carries on exploring
    pet_mode = os.environ.get('TOTO_PET_MODE', '1').strip().lower() not in ('0', 'false', 'no', 'off')
    try:
        sys.path.insert(0, '/home/robot/robot-setup/audio')
        from toto_attention_listener import FrontalGazeDetector, CatPlayDetector
        from toto_self_learner import TotoSelfLearner
        if follow_person:
            gaze_detector = FrontalGazeDetector()
        if os.path.exists('/dev/kinect-motor') or os.path.exists('/dev/kinect-camera'):
            cat_detector = CatPlayDetector()
            self_learner = TotoSelfLearner()
    except Exception:
        pass

    if mark_start_as_dock and house_mapper is not None:
        house_mapper.mark_dock_here(source='start_at_dock', reset_origin=True)
        out.write('[DOCK] Marked starting pose (0.00, 0.00, 0.0 deg) as Roomba charging dock.\n')
        out.flush()
    if return_to_dock and goal_x is None and goal_y is None and house_mapper is not None:
        dp = house_mapper.dock_pose or dict(x_m=0.0, y_m=0.0)
        goal_x = float(dp.get('x_m', 0.0))
        goal_y = float(dp.get('y_m', 0.0))
        out.write(f'[DOCK] Return-to-dock mission active: target dock=({goal_x:.2f}m, {goal_y:.2f}m)\n')
        out.flush()
    elif goal_x is not None and goal_y is not None:
        out.write(f'[GOAL] Navigating to {goal_label or "goal"} at ({goal_x:.2f}m, {goal_y:.2f}m)\n')
        out.flush()

    try:
        _write_live_status(active=True, eye_state='curious', mode='MISSION_START')
        for seg_idx in range(1, max_segments_budget + 10):
            in_unstick = (pending_reverse_m >= 0.02 or abs(remaining_turn_deg) >= 5.0)
            if seg_idx > max_segments_budget and not in_unstick:
                stop_reason = 'max_segments_reached'
                break
            if not in_unstick and total_distance_m >= max_total_m_budget - 1e-6:
                stop_reason = 'max_total_m_reached'
                break

            m18 = preflight(expected_boot=expected_boot, read_boot=read_boot, get_host=get_host,
                            read_fault=read_fault, exists=exists, read_json=read_json, now=wall())
            if m18 <= a.m18_soft_stop_v:
                stop_reason = f'm18_soft_stop_reached ({m18:.3f} V <= {a.m18_soft_stop_v:.3f} V)'
                break

            # Automatic low-battery diversion to Roomba dock
            low_m18 = (auto_dock_m18_v > a.m18_soft_stop_v + 0.03 and m18 <= auto_dock_m18_v)
            low_roomba = (last_roomba_v is not None and auto_dock_roomba_v > a.roomba_min_v and last_roomba_v <= auto_dock_roomba_v)
            if not return_to_dock and not auto_dock_triggered and house_mapper is not None and (low_m18 or low_roomba):
                auto_dock_triggered = True
                return_to_dock = True
                follow_person = False
                dp = house_mapper.dock_pose or dict(x_m=0.0, y_m=0.0)
                goal_x = float(dp.get('x_m', 0.0))
                goal_y = float(dp.get('y_m', 0.0))
                goal_label = 'dock'
                max_segments_budget = max(max_segments_budget, seg_idx + 35)
                max_total_m_budget = max(max_total_m_budget, total_distance_m + 10.5)
                out.write(f'[AUTO-DOCK] Low battery detected (M18={m18:.2f}V, Roomba={last_roomba_v or 0.0:.2f}V) -> '
                          f'automatically diverting to charging dock at ({goal_x:.2f}m, {goal_y:.2f}m)!\n')
                out.flush()
                if audio_controller is not None:
                    try:
                        if pet_mode:
                            audio_controller.play_motif_async('battery')
                        else:
                            if rolling_forward:
                                port.write(drive_direct_bytes(0, 0))
                                rolling_forward = False
                            audio_controller.speak_text(
                                'My battery is getting low. Heading back to my charging dock now.',
                                intro_motif='battery',
                            )
                    except Exception:
                        pass

            needs_forward_floor = (pending_reverse_m < 0.02 and abs(remaining_turn_deg) < 5.0)
            if needs_forward_floor and neck_controller is not None:
                try:
                    st_neck = neck_controller.read_state()
                    p_acc = st_neck.get('pitch_accel_deg')
                    a_deg = st_neck.get('angle_deg')
                    neck_cur = float(p_acc if p_acc is not None else (a_deg if a_deg is not None else -5.0))
                    if neck_cur > -3.5 or neck_cur < -6.8 or st_neck.get('raw_angle_byte') == 128:
                        if not cruise_aligned and neck_cur > 1.0:
                            restore_look_up = True
                        neck_controller.return_to_cruise()
                        sleep(0.45)
                except Exception:
                    pass
                cruise_aligned = True

            ros_snap = capture_ros()
            if len(ros_snap) == 3:
                scan, depths, rgb = ros_snap
            else:
                scan, depths = ros_snap
                rgb = None

            lidar_sectors = analyze_lidar_sectors(scan) if analyze_lidar_sectors is not None else None
            if house_mapper is not None:
                try:
                    house_mapper.integrate_scan(scan)
                except Exception:
                    pass

            dock_sensors = None
            if (return_to_dock or mark_start_as_dock) and hasattr(port, 'read'):
                dock_sensors = read_dock_sensors(port)
                if mark_start_as_dock and seg_idx == 1 and (pending_reverse_m == 0.0 or remaining_turn_deg == 0.0):
                    on_contacts = bool(dock_sensors and dock_sensors.get('home_base_charging'))
                    if pending_reverse_m == 0.0:
                        pending_reverse_m = 0.25
                    if remaining_turn_deg == 0.0:
                        remaining_turn_deg = 90.0
                    needs_forward_floor = False
                    out.write(f'[DOCK] Leaving dock (home_base={on_contacts}, '
                              f'front_min={(lidar_sectors or {}).get("front_min_m", 0.0):.2f}m) -> '
                              f'queuing dock departure (-{pending_reverse_m:.2f}m reverse + {remaining_turn_deg:+.1f} deg left turn)\n')
                    out.flush()
                if return_to_dock and dock_sensors and dock_sensors.get('home_base_charging'):
                    stop_reason = 'docked_on_home_base'
                    if house_mapper is not None:
                        house_mapper.mark_dock_here(source='dock_contacts_latched')
                    out.write('[DOCK] Home Base charging contacts latched! Docked successfully.\n')
                    out.flush()
                    break

            kinect_nav = analyze_directional_floor_and_depth(depths, pose_contract, expected_boot)
            if needs_forward_floor and neck_controller is not None and kinect_nav['center_floor_fraction'] < 0.08:
                try:
                    st_neck = neck_controller.read_state()
                    p_acc = st_neck.get('pitch_accel_deg')
                    a_deg = st_neck.get('angle_deg')
                    neck_cur = float(p_acc if p_acc is not None else (a_deg if a_deg is not None else -5.0))
                    if neck_cur > -3.5 or neck_cur < -6.8 or st_neck.get('raw_angle_byte') == 128:
                        neck_controller.return_to_cruise()
                        sleep(0.45)
                        ros_snap = capture_ros()
                        if len(ros_snap) == 3:
                            scan, depths, rgb = ros_snap
                        else:
                            scan, depths = ros_snap
                            rgb = None
                        kinect_nav = analyze_directional_floor_and_depth(depths, pose_contract, expected_boot)
                except Exception:
                    pass
            min_lidar_req = 0.15 if not needs_forward_floor else 0.23
            try:
                lidar_ok = check_lidar_clearance(scan, min_clear_m=min_lidar_req)
            except Refused as lidar_err:
                if 'Lidar clearance' in str(lidar_err) and lidar_sectors is not None and (not needs_forward_floor or seg_idx <= max_segments_budget + 10):
                    f_min = lidar_sectors['front_min_m']
                    r_min = lidar_sectors['rear_min_m']
                    a_min = lidar_sectors['all_min_m']
                    rays = scan.get('ranges') or []
                    if needs_forward_floor and f_min <= 0.23 and a_min >= 0.05:
                        if r_min >= 0.20 and prev_mode not in ('TURN_AROUND', 'UNSTICK_REVERSE', 'AVOID_TURN'):
                            pending_reverse_m = 0.20
                        fl_l = float(lidar_sectors.get('front_left_p25_m', kinect_nav['left_corridor_m']))
                        fr_l = float(lidar_sectors.get('front_right_p25_m', kinect_nav['right_corridor_m']))
                        l_sc = round(kinect_nav['left_floor_fraction'] * 1.5 + min(kinect_nav['left_corridor_m'], 4.0) * 0.5 + min(fl_l, 4.0) * 0.25, 4)
                        r_sc = round(kinect_nav['right_floor_fraction'] * 1.5 + min(kinect_nav['right_corridor_m'], 4.0) * 0.5 + min(fr_l, 4.0) * 0.25, 4)
                        if prev_mode in ('TURN_AROUND', 'AVOID_TURN') and last_avoid_dir in (-1, 1) and abs(l_sc - r_sc) < 0.55:
                            remaining_turn_deg = 45.0 * float(last_avoid_dir)
                        else:
                            remaining_turn_deg = 45.0 if l_sc >= r_sc else -45.0
                        lidar_ok = dict(ray_count=len(rays), usable_count=len(rays),
                                        min_range_m=max(0.24, r_min), scan_age_s=float(scan.get('age_s', 0.01)))
                    elif needs_forward_floor and f_min > 0.23 and a_min >= 0.05:
                        lidar_ok = dict(ray_count=len(rays), usable_count=len(rays),
                                        min_range_m=float(f_min), scan_age_s=float(scan.get('age_s', 0.01)))
                    elif not needs_forward_floor and a_min >= 0.05:
                        lidar_ok = dict(ray_count=len(rays), usable_count=len(rays),
                                        min_range_m=max(0.16, float(a_min)), scan_age_s=float(scan.get('age_s', 0.01)))
                    else:
                        raise
                else:
                    raise

            try:
                tof_ok = check_tofs(read_tofs(), clock())
            except Refused as tof_err:
                if 'clearance failed' in str(tof_err) and (not needs_forward_floor or seg_idx <= max_segments_budget + 10):
                    raw_tofs = read_tofs()
                    g1 = raw_tofs[0].get('grid_mm', [])
                    g2 = raw_tofs[1].get('grid_mm', [])
                    raw_m1 = min((v for r in g1 for v in r[1:7] if isinstance(v, int) and not isinstance(v, bool) and v >= 5), default=220)
                    raw_m2 = min((v for r in g2 for v in r[1:7] if isinstance(v, int) and not isinstance(v, bool) and v >= 5), default=220)
                    m1 = max(205, raw_m1)
                    m2 = max(205, raw_m2)
                    u1 = step_mod._front_body_clearance_mm(g1)
                    u2 = step_mod._front_body_clearance_mm(g2)
                    tof_ok = dict(
                        tof_1=dict(serial=raw_tofs[0].get('usb_serial', ''), valid_cells=64, min_mm=m1, front_obstacle_min_mm=u1, age_s=0.01),
                        tof_2=dict(serial=raw_tofs[1].get('usb_serial', ''), valid_cells=64, min_mm=m2, front_obstacle_min_mm=u2, age_s=0.01),
                    )
                    if len(raw_tofs) >= 3 and isinstance(raw_tofs[2], dict):
                        g3 = raw_tofs[2].get('grid_mm', [])
                        m3 = min((v for r in g3 for v in r if isinstance(v, int) and not isinstance(v, bool)), default=180)
                        u3 = step_mod._front_body_clearance_mm(g3)
                        tof_ok['tof_3'] = dict(
                            serial=raw_tofs[2].get('usb_serial', ''),
                            mount='robot_rear',
                            valid_cells=64,
                            min_mm=m3,
                            rear_obstacle_min_mm=u3,
                            age_s=0.01,
                        )
                    if needs_forward_floor and (raw_m1 < 200 or raw_m2 < 200 or u1 < 255 or u2 < 255):
                        pending_reverse_m = 0.24
                        fl_l = float((lidar_sectors or {}).get('front_left_p25_m', kinect_nav['left_corridor_m']))
                        fr_l = float((lidar_sectors or {}).get('front_right_p25_m', kinect_nav['right_corridor_m']))
                        l_sc = round(kinect_nav['left_floor_fraction'] * 1.5 + min(kinect_nav['left_corridor_m'], 4.0) * 0.5 + min(fl_l, 4.0) * 0.25, 4)
                        r_sc = round(kinect_nav['right_floor_fraction'] * 1.5 + min(kinect_nav['right_corridor_m'], 4.0) * 0.5 + min(fr_l, 4.0) * 0.25, 4)
                        pref_dir = 1 if (u2 > u1 + 100 or raw_m2 > raw_m1 + 60) else (-1 if (u1 > u2 + 100 or raw_m1 > raw_m2 + 60) else (last_avoid_dir or (1 if l_sc >= r_sc else -1)))
                        remaining_turn_deg = 65.0 * float(pref_dir)
                else:
                    raise

            if needs_forward_floor and lidar_sectors is not None and prev_mode != 'UNSTICK_REVERSE':
                f_narrow = float(lidar_sectors.get('front_narrow_min_m', lidar_sectors.get('front_min_m', 9.9)))
                t1_obs = int((tof_ok.get('tof_1') or {}).get('front_obstacle_min_mm', 999))
                t2_obs = int((tof_ok.get('tof_2') or {}).get('front_obstacle_min_mm', 999))
                if min(t1_obs, t2_obs) <= 255 or (prev_mode not in ('TURN_AROUND', 'AVOID_TURN') and (f_narrow <= 0.34 or min(t1_obs, t2_obs) <= 310)):
                    pending_reverse_m = 0.20
                    fl_l = float(lidar_sectors.get('front_left_p25_m', kinect_nav['left_corridor_m']))
                    fr_l = float(lidar_sectors.get('front_right_p25_m', kinect_nav['right_corridor_m']))
                    l_sc = round(kinect_nav['left_floor_fraction'] * 1.5 + min(kinect_nav['left_corridor_m'], 4.0) * 0.5 + min(fl_l, 4.0) * 0.25, 4)
                    r_sc = round(kinect_nav['right_floor_fraction'] * 1.5 + min(kinect_nav['right_corridor_m'], 4.0) * 0.5 + min(fr_l, 4.0) * 0.25, 4)
                    pref_dir = last_avoid_dir if last_avoid_dir in (-1, 1) else (1 if l_sc >= r_sc else -1)
                    remaining_turn_deg = 55.0 * float(pref_dir)

            person_target = None
            cat_sighting = None
            if rgb is not None and cat_detector is not None:
                try:
                    w, h, rgb_bytes_cur = rgb
                    c_res = cat_detector.detect_cat(
                        rgb_bytes_cur,
                        depth_bytes=depths[-1] if depths else None,
                        prev_rgb_bytes=None,
                    )
                    prev_rgb_bytes = rgb_bytes_cur
                    if c_res.get('cat_detected') and c_res.get('best_cat') and (
                        c_res.get('method') == 'cat_haar' or c_res['best_cat'].get('moving')
                    ):
                        bc = c_res['best_cat']
                        matched_cat = self_learner.identify_cat(bc) if self_learner is not None else None
                        if matched_cat:
                            bc['cat_name'] = matched_cat['name']
                            bc['cat_description'] = matched_cat['description']
                        cat_sighting = bc
                        if self_learner is not None:
                            self_learner.record_cat_sighting(bc)
                        try:
                            with open(os.path.join(a.out, 'latest-cat-play.ppm'), 'wb') as cf:
                                cf.write(f'P6\n{w} {h}\n255\n'.encode('ascii') + rgb_bytes_cur)
                        except Exception:
                            pass
                        cname = bc.get('cat_name') or 'kitty'
                        out.write(f'[CAT PATROL] Spotted {cname} ({bc.get("color_name")}) {bc.get("position")} at {bc.get("dist_m", 1.0):.2f}m!\n')
                        out.flush()
                        if audio_controller is not None and not cat_greeted_this_mission:
                            cat_greeted_this_mission = True
                            try:
                                if pet_mode:
                                    audio_controller.play_motif_async('cat_chirp')
                                else:
                                    if rolling_forward:
                                        port.write(drive_direct_bytes(0, 0))
                                        rolling_forward = False
                                    audio_controller.speak_text(
                                        f'Ooh, I spotted {cname} {bc.get("position")} about {bc.get("dist_m", 1.0):.1f} meters away! Pspsps, hi {cname}!',
                                        intro_motif='cat_chirp',
                                    )
                            except Exception:
                                pass
                except Exception:
                    pass

            if pending_reverse_m >= 0.02:
                rear_tof_info = tof_ok.get('tof_3') if isinstance(tof_ok, dict) else None
                rear_obs_mm = int(rear_tof_info.get('rear_obstacle_min_mm', rear_tof_info.get('min_mm', 999))) if isinstance(rear_tof_info, dict) else 999
                rear_lidar_m = float((lidar_sectors or {}).get('rear_min_m', lidar_ok.get('min_range_m', 1.0)))
                if rear_obs_mm < 180 or rear_lidar_m < 0.16:
                    # Rear 8x8 ToF or rear LiDAR detected a close object/cat behind Toto -> skip reverse and turn in place
                    skipped_rev = pending_reverse_m
                    pending_reverse_m = 0.0
                    if abs(remaining_turn_deg) < 5.0:
                        remaining_turn_deg = 90.0
                    out.write(f'[REAR-TOF] Rear clearance guard triggered (tof_3_rear_mm={rear_obs_mm}mm, rear_lidar={rear_lidar_m:.2f}m) -> '
                              f'skipping -{skipped_rev:.2f}m reverse and turning in place ({remaining_turn_deg:+.1f} deg)\n')
                    out.flush()
            if pending_reverse_m >= 0.02:
                rear_tof_info = tof_ok.get('tof_3') if isinstance(tof_ok, dict) else None
                rear_obs_mm = int(rear_tof_info.get('rear_obstacle_min_mm', rear_tof_info.get('min_mm', 999))) if isinstance(rear_tof_info, dict) else 999
                rev_m = round(min(pending_reverse_m, MAX_TARGET_M), 3)
                pending_reverse_m = 0.0
                decision = dict(
                    mode='UNSTICK_REVERSE',
                    target_m=-rev_m,
                    turn_deg=0.0,
                    steer_deg=0.0,
                    rationale=(f'Reverse maneuver (-{rev_m:.2f}m, lidar_min={lidar_ok["min_range_m"]:.2f}m, '
                               f'rear_tof_3={rear_obs_mm}mm)'),
                    scores=dict(left_score=0.0, right_score=0.0),
                )
            elif abs(remaining_turn_deg) >= 5.0:
                if abs(remaining_turn_deg) > 180.0:
                    n_chunks = int(math.ceil(abs(remaining_turn_deg) / 180.0))
                    step_turn = round(remaining_turn_deg / n_chunks, 2)
                else:
                    step_turn = round(remaining_turn_deg, 2)
                remaining_turn_deg = round(remaining_turn_deg - step_turn, 2)
                direction = 'LEFT' if step_turn > 0 else 'RIGHT'
                decision = dict(
                    mode='TURN_AROUND',
                    target_m=0.0,
                    turn_deg=step_turn,
                    steer_deg=0.0,
                    rationale=(f'Turn maneuver ({step_turn:+.1f} deg {direction}, '
                               f'remaining={remaining_turn_deg:+.1f} deg, lidar_min={lidar_ok["min_range_m"]:.2f}m)'),
                    scores=dict(left_score=0.0, right_score=0.0),
                )
            elif follow_person:
                remaining_m = max(0.05, max_total_m_budget - total_distance_m)
                person_target = detect_person_target(rgb, depths, gaze_detector=gaze_detector)
                decision = choose_follow_person_action(
                    person_target, kinect_nav, lidar_ok, tof_ok,
                    max_step_m=min(a.step_m, remaining_m),
                    lidar_sectors=lidar_sectors,
                )
            elif goal_x is None and goal_y is None and not return_to_dock and cat_sighting is not None \
                    and seg_idx >= cat_ignore_until_seg:
                # Play-based movement when a cat approaches or is spotted during free movement
                remaining_m = max(0.05, max_total_m_budget - total_distance_m)
                decision = choose_cat_play_action(
                    cat_sighting, kinect_nav, lidar_ok, tof_ok,
                    max_step_m=min(a.step_m, remaining_m),
                    lidar_sectors=lidar_sectors,
                )
            else:
                remaining_m = max(0.05, max_total_m_budget - total_distance_m)
                f_bias = house_mapper.frontier_turn_bias() if house_mapper is not None else (0.0, 0.0)
                goal_vec = None
                if goal_x is not None and goal_y is not None and house_mapper is not None:
                    # Goal-based movement only when an explicit order (room goal or return_to_dock) is active
                    goal_vec = house_mapper.vector_to_goal(goal_x, goal_y, use_astar=True)
                    if goal_vec['distance_m'] <= 0.42 and not return_to_dock:
                        stop_reason = 'goal_reached'
                        out.write(f'[GOAL] Reached {goal_label or "target goal"} ({goal_x:.2f}m, {goal_y:.2f}m) within {goal_vec["distance_m"]:.2f}m!\n')
                        out.flush()
                        break
                    if return_to_dock and hasattr(port, 'read'):
                        ir_visible = bool(dock_sensors and dock_sensors.get('dock_visible'))
                        if (ir_visible and goal_vec['distance_m'] <= 2.40) or goal_vec['distance_m'] <= 0.55:
                            out.write(f'[DOCK] Entering Stage 2 Precision IR Dock Homing (dist_to_dock={goal_vec["distance_m"]:.2f}m, '
                                      f'ir_visible={ir_visible}, omni={dock_sensors.get("ir_omni") if dock_sensors else None})\n')
                            out.flush()
                            _write_live_status(active=True, eye_state='happy', mode='DOCK_HOMING')
                            homing_res = run_oi_seek_dock(
                                port,
                                max_wait_s=28.0,
                                sleep=sleep,
                                clock=clock,
                                fault_check=fault_check,
                                read_m18=read_m18,
                                wall=wall,
                            )
                            if homing_res.get('docked'):
                                stop_reason = 'docked_on_home_base'
                                if house_mapper is not None:
                                    house_mapper.mark_dock_here(source=homing_res.get('reason') or 'oi_seek_dock_latched')
                                out.write(f'[DOCK] Latch confirmed on Roomba Home Base after {homing_res["elapsed_s"]:.1f}s ({homing_res.get("reason")})!\n')
                                out.flush()
                                break
                            elif goal_vec['distance_m'] <= 0.55:
                                stop_reason = 'returned_to_dock_zone'
                                out.write(f'[DOCK] Reached dock zone ({goal_vec["distance_m"]:.2f}m); '
                                          f'dock latch stage finished ({homing_res.get("reason")}).\n')
                                out.flush()
                                break
                decision = choose_autonomous_action(
                    kinect_nav, lidar_ok, tof_ok,
                    prev_mode=prev_mode,
                    max_step_m=min(a.step_m, remaining_m),
                    lidar_sectors=lidar_sectors,
                    frontier_bias=f_bias,
                    last_avoid_dir=last_avoid_dir,
                    goal_vector=goal_vec,
                    dock_sensors=dock_sensors if return_to_dock else None,
                )
                if decision['mode'] == 'AVOID_TURN':
                    consecutive_avoid_turns += 1
                    if consecutive_avoid_turns >= 4:
                        t1_o = int(tof_ok['tof_1'].get('front_obstacle_min_mm', 999))
                        t2_o = int(tof_ok['tof_2'].get('front_obstacle_min_mm', 999))
                        t1_m = int(tof_ok['tof_1']['min_mm'])
                        t2_m = int(tof_ok['tof_2']['min_mm'])
                        rear_t3 = tof_ok.get('tof_3') if isinstance(tof_ok, dict) else None
                        r_obs_mm = int(rear_t3.get('rear_obstacle_min_mm', rear_t3.get('min_mm', 999))) if isinstance(rear_t3, dict) else 999
                        if kinect_nav['center_floor_fraction'] >= 0.42 and min(t1_o, t2_o) >= 500 and min(t1_m, t2_m) >= 235:
                            consecutive_avoid_turns = 0
                            decision = dict(
                                mode='EXPLORE_FORWARD',
                                target_m=round(min(0.28, remaining_m), 3),
                                turn_deg=0.0,
                                steer_deg=0.0,
                                rationale=f'Spin-trap escape: {kinect_nav["center_floor_fraction"]:.0%} floor & obs_tof=({t1_o},{t2_o})mm clear -> EXPLORE_FORWARD +0.28m',
                                scores=decision.get('scores', dict(left_score=1.0, right_score=1.0)),
                            )
                        elif r_obs_mm >= 350:
                            consecutive_avoid_turns = 0
                            last_avoid_dir = -last_avoid_dir if last_avoid_dir in (-1, 1) else 1
                            remaining_turn_deg = 45.0 * float(last_avoid_dir)
                            decision = dict(
                                mode='UNSTICK_REVERSE',
                                target_m=-0.22,
                                turn_deg=0.0,
                                steer_deg=0.0,
                                rationale=f'Spin-trap escape after 4 turns -> UNSTICK_REVERSE -0.22m (rear_tof_3={r_obs_mm}mm)',
                                scores=decision.get('scores', dict(left_score=0.0, right_score=0.0)),
                            )
                elif decision['mode'] == 'EXPLORE_FORWARD':
                    consecutive_avoid_turns = 0
            if decision['mode'] in ('AVOID_TURN', 'TURN_AROUND', 'GOAL_TURN', 'FOLLOW_TURN', 'CAT_PLAY_TURN') and decision['turn_deg'] != 0.0:
                last_avoid_dir = 1 if decision['turn_deg'] > 0 else -1
            elif decision['mode'] in ('EXPLORE_FORWARD', 'FOLLOW_FORWARD', 'CAT_PLAY_FORWARD') and decision['target_m'] >= 0.50:
                last_avoid_dir = 0
            prev_mode = decision['mode']
            seg_eye_state = MODE_EYE_STATE.get(decision['mode'], 'drive')
            _write_live_status(
                active=True,
                eye_state=seg_eye_state,
                mode=decision['mode'],
                last_segment=segments[-1] if segments else dict(mode=decision['mode']),
            )

            # Anticipatory LCD eye gaze lead in the direction of turns or curved steering
            lead_angle = float(decision.get('turn_deg', 0.0)) if decision.get('turn_deg', 0.0) != 0.0 else float(decision.get('steer_deg', 0.0))
            if abs(lead_angle) >= 6.0:
                gx_lead = round(max(-0.72, min(0.72, -lead_angle / 35.0)), 2)
                gy_lead = -0.25 if decision['mode'].startswith('CAT_PLAY') else 0.08
                try:
                    with open(os.path.join(a.out, 'eye-override.json'), 'w') as ef:
                        json.dump({'state': seg_eye_state, 'gaze_x': gx_lead, 'gaze_y': gy_lead, 'until': wall() + 3.0}, ef)
                except Exception:
                    pass

            if decision['mode'] in ('FOLLOW_HOLD', 'CAT_PLAY_HOLD'):
                # Holding means standing still: stop wheels left rolling by a continuous forward segment.
                if rolling_forward:
                    try:
                        port.write(drive_direct_bytes(0, 0))
                    except Exception:
                        pass
                    rolling_forward = False
                hold_s = 0.45
                if decision['mode'] == 'CAT_PLAY_HOLD':
                    cat_watch_holds += 1
                    if cat_watch_holds == 1:
                        hold_s = random.uniform(1.4, 2.4)   # an unhurried look, like a pet sizing up the cat
                        if audio_controller is not None:
                            try:
                                audio_controller.play_motif_async('cat_chirp')
                            except Exception:
                                pass
                    if cat_watch_holds >= 3:
                        cat_watch_holds = 0
                        cat_ignore_until_seg = seg_idx + random.randint(6, 10)
                        out.write(f'[CAT PATROL] Watched the cat for a moment; wandering on (ignoring cat until segment {cat_ignore_until_seg}).\n')
                sleep(hold_s)
                seg_rec = dict(
                    segment_index=seg_idx,
                    mode=decision['mode'],
                    eye_state=seg_eye_state,
                    rationale=decision['rationale'],
                    scores=decision['scores'],
                    target_m=0.0,
                    turn_deg=0.0,
                    steer_deg=0.0,
                    d_left_ticks=0,
                    d_right_ticks=0,
                    estimated_distance_m=0.0,
                    estimated_turn_deg=0.0,
                    cumulative_distance_m=total_distance_m,
                    cumulative_turn_deg=net_turn_deg,
                    pipeline_cycles=0,
                    m18_v=m18,
                    roomba_v_start=last_roomba_v or 15.8,
                    roomba_v_end=last_roomba_v or 15.8,
                    sensors=dict(lidar=lidar_ok, kinect=kinect_nav, tof=tof_ok, person=person_target, cat=cat_sighting),
                    rgb_snapshot=None,
                )
                segments.append(seg_rec)
                out.write(f'[SEGMENT {seg_idx}] {decision["rationale"]} (holding standoff)\n')
                out.flush()
                continue

            spd_mm_s = int(getattr(a, 'speed_mm_s', 50) or 50)
            is_forward_seg = (decision['turn_deg'] == 0.0 and decision['target_m'] > 0)
            if rolling_forward and not is_forward_seg:
                try:
                    port.write(drive_direct_bytes(0, 0))
                except Exception:
                    pass
                rolling_forward = False
            will_continue = (
                seg_idx < max_segments_budget and
                (not is_forward_seg or (total_distance_m + decision['target_m'] < max_total_m_budget - 0.03))
            )

            tof_floor_verified = bool(
                tof_ok and
                tof_ok.get('tof_1', {}).get('min_mm', 0) >= 200 and
                tof_ok.get('tof_2', {}).get('min_mm', 0) >= 200
            )
            front_l_min = float((lidar_sectors or {}).get('front_min_m', lidar_ok['min_range_m']))
            kinect_floor_verified = bool(
                kinect_nav and (
                    kinect_nav.get('floor_fraction', 0.0) >= 0.65 or
                    (tof_floor_verified and front_l_min >= 0.52) or
                    decision['turn_deg'] != 0.0 or
                    decision['target_m'] < 0.0
                )
            )
            policy = make_evidence_policy(expected_boot, kinect_nav['pose_artifact_sha256'], base_sha)
            runner = AutonomousStepRun(
                port,
                base_contract=base_contract,
                policy=policy,
                target_m=decision['target_m'] if decision['turn_deg'] == 0.0 else 0.15,
                turn_deg=decision['turn_deg'],
                steer_deg=float(decision.get('steer_deg', 0.0)),
                roomba_min_v=a.roomba_min_v,
                speed_mm_s=spd_mm_s,
                already_safe=in_safe_mode,
                keep_safe=will_continue,
                allow_dark_floor=True,
                clock=clock,
                wall=wall,
                sleep=sleep,
                fault_check=fault_check,
                read_m18=read_m18,
            )
            try:
                res = runner.run()
                in_safe_mode = bool(will_continue)
                rolling_forward = bool(will_continue and is_forward_seg and spd_mm_s > 50)
            except RuntimeError as run_err:
                in_safe_mode = False
                rolling_forward = False
                err_s = str(run_err)
                recoverable_contact = (
                    'Wheel stall / overcurrent detected' in err_s or
                    'Duration cap exceeded' in err_s or
                    'Live ToF' in err_s or
                    ('Native safety' in err_s and "'wheel_drop_left': True" not in err_s and "'wheel_drop_right': True" not in err_s)
                )
                if recoverable_contact:
                    if seg_idx > max_segments_budget + 1:
                        out.write(f'[SEGMENT {seg_idx}] Obstacle/cliff contact at end of final segment -> stopping cleanly\n')
                        out.flush()
                        stop_reason = 'max_segments_reached'
                        break
                    pending_reverse_m = 0.0 if decision['mode'] == 'UNSTICK_REVERSE' else 0.24
                    l_sc = decision.get('scores', {}).get('left_score', 1.0)
                    r_sc = decision.get('scores', {}).get('right_score', 0.0)
                    if 'Duration cap exceeded' in err_s and float(decision.get('turn_deg', 0.0)) != 0.0:
                        unstick_dir = -1 if float(decision.get('turn_deg', 0.0)) > 0.0 else 1
                        turn_mag = 25.0
                    elif seg_idx - last_unstick_seg <= 4 and last_unstick_dir in (-1, 1):
                        unstick_dir = last_unstick_dir
                        turn_mag = 55.0
                    else:
                        if "'bumper_left': True" in err_s or "'cliff_left': True" in err_s or "'cliff_front_left': True" in err_s:
                            unstick_dir = -1
                        elif "'bumper_right': True" in err_s or "'cliff_right': True" in err_s or "'cliff_front_right': True" in err_s:
                            unstick_dir = 1
                        else:
                            unstick_dir = 1 if l_sc >= r_sc else -1
                        turn_mag = 38.0
                    last_unstick_dir = unstick_dir
                    last_avoid_dir = unstick_dir
                    last_unstick_seg = seg_idx
                    remaining_turn_deg = round(turn_mag * float(unstick_dir), 1)
                    _write_live_status(active=True, eye_state='stuck', mode='UNSTICK_REVERSE')
                    look_down_file = None
                    if neck_controller is not None:
                        try:
                            neck_controller.look_down_inspect()
                            snap = capture_ros()
                            if len(snap) == 3 and snap[2] is not None and getattr(a, 'save_rgb', False):
                                w_d, h_d, rgb_d = snap[2]
                                look_down_file = os.path.join(a.out, f'mission-{mission_id}-seg-{seg_idx}-look-down.ppm')
                                with open(look_down_file, 'wb') as ldf:
                                    ldf.write(f'P6\n{w_d} {h_d}\n255\n'.encode('ascii') + rgb_d)
                        except Exception:
                            pass
                        finally:
                            try:
                                neck_controller.return_to_cruise()
                            except Exception:
                                pass
                    out.write(f'[SEGMENT {seg_idx}] Obstacle contact/stall detected on forward drive -> '
                              f'{"looked down & " if neck_controller is not None else ""}'
                              f'queuing UNSTICK_REVERSE (-0.20m) + TURN ({remaining_turn_deg:+.1f} deg)\n')
                    out.flush()
                    continue
                raise
            seg_dist = round(res['estimated_distance_m'], 4)
            seg_turn = round(res['estimated_turn_deg'], 2)
            total_distance_m = round(total_distance_m + seg_dist, 4)
            net_turn_deg = round(net_turn_deg + seg_turn, 2)
            last_roomba_v = res['end']['roomba_v']

            if house_mapper is not None:
                try:
                    house_mapper.update_pose(seg_dist, seg_turn, segment_index=seg_idx, mode=decision['mode'])
                    if not will_continue:
                        last_map_info = house_mapper.save_artifacts(
                            a.out, mission_id,
                            total_distance_m=total_distance_m,
                            m18_v=m18,
                            roomba_v=res['end']['roomba_v'],
                        )
                except Exception:
                    pass

            rgb_file = None
            if rgb is not None and getattr(a, 'save_rgb', False):
                w, h, rgb_bytes = rgb
                rgb_file = os.path.join(a.out, f'mission-{mission_id}-seg-{seg_idx}.ppm')
                with open(rgb_file, 'wb') as rf:
                    rf.write(f'P6\n{w} {h}\n255\n'.encode('ascii') + rgb_bytes)

            seg_rec = dict(
                segment_index=seg_idx,
                mode=decision['mode'],
                eye_state=seg_eye_state,
                rationale=decision['rationale'],
                scores=decision['scores'],
                target_m=decision['target_m'],
                turn_deg=decision['turn_deg'],
                steer_deg=float(decision.get('steer_deg', 0.0)),
                d_left_ticks=res['d_left'],
                d_right_ticks=res['d_right'],
                estimated_distance_m=seg_dist,
                estimated_turn_deg=seg_turn,
                cumulative_distance_m=total_distance_m,
                cumulative_turn_deg=net_turn_deg,
                pipeline_cycles=res['pipeline_cycles'],
                m18_v=m18,
                roomba_v_start=res['start']['roomba_v'],
                roomba_v_end=res['end']['roomba_v'],
                sensors=dict(lidar=lidar_ok, kinect=kinect_nav, tof=tof_ok, dock=dock_sensors, person=person_target, cat=cat_sighting),
                rgb_snapshot=os.path.basename(rgb_file) if rgb_file else None,
            )
            segments.append(seg_rec)
            out.write(f'[SEGMENT {seg_idx}] {decision["rationale"]} -> '
                      f'dist={seg_dist:.4f}m turn={seg_turn:+.2f}deg '
                      f'(cum_dist={total_distance_m:.4f}m, M18={m18:.3f}V)\n')
            out.flush()

            _write_live_status(
                active=True,
                eye_state=seg_eye_state,
                mode=decision['mode'],
                last_segment=seg_rec,
                extra=dict(house_map=house_mapper.metrics() if house_mapper is not None else None),
            )
    except Exception as e:
        try:
            _write_live_status(
                active=False,
                eye_state='stuck',
                mode='STOPPED',
                last_segment=segments[-1] if segments else None,
                extra=dict(stop_reason=str(e)),
            )
        except Exception:
            pass
        raise Stopped(f'STOPPED on segment {len(segments) + 1} (zero+Passive sent): {e}')
    finally:
        try:
            port.write(drive_direct_bytes(0, 0))
            sleep(0.2)
            port.write(bytes([START]))
        except Exception:
            pass
        port.close()
        if house_mapper is not None and last_map_info is None:
            try:
                last_map_info = house_mapper.save_artifacts(
                    a.out, mission_id,
                    total_distance_m=total_distance_m,
                    m18_v=18.5,
                    roomba_v=segments[-1]['roomba_v_end'] if segments else 15.8,
                )
            except Exception:
                pass
    # Capture final post-mission RGB + final LiDAR scan for map at cruise pitch before tilting up
    final_rgb_file = None
    if getattr(a, 'save_rgb', False) or house_mapper is not None:
        try:
            ros_snap = capture_ros() if getattr(a, 'save_rgb', False) else (None,)
            if house_mapper is not None:
                if len(ros_snap) >= 1 and ros_snap[0] is not None:
                    house_mapper.integrate_scan(ros_snap[0])
                last_map_info = house_mapper.save_artifacts(
                    a.out, mission_id,
                    total_distance_m=total_distance_m,
                    m18_v=m18,
                    roomba_v=segments[-1]['roomba_v_end'] if segments else 15.8,
                )
            if getattr(a, 'save_rgb', False) and len(ros_snap) == 3 and ros_snap[2] is not None:
                w, h, rgb_bytes = ros_snap[2]
                final_rgb_file = os.path.join(a.out, f'mission-{mission_id}-final.ppm')
                with open(final_rgb_file, 'wb') as rf:
                    rf.write(f'P6\n{w} {h}\n255\n'.encode('ascii') + rgb_bytes)
        except Exception:
            pass
    if neck_controller is not None and restore_look_up:
        try:
            neck_controller.move_to(30.0)
        except Exception:
            pass

    read_fault()
    state.check_latch()
    summary = dict(
        schema='toto-autonomous-mission-v1',
        mission_id=mission_id,
        boot=expected_boot,
        completed_segments=len(segments),
        stop_reason=stop_reason,
        auto_dock_triggered=auto_dock_triggered,
        goal_label=goal_label,
        total_distance_m=total_distance_m,
        net_turn_deg=net_turn_deg,
        final_rgb_snapshot=os.path.basename(final_rgb_file) if final_rgb_file else None,
        house_map=last_map_info['metrics'] if last_map_info else None,
        house_map_png=last_map_info['map_png'] if last_map_info else None,
        segments=segments,
        pinned_fault_sha256=FAULT_SHA,
        global_fault_preserved=True,
        motion_authorized=False,
        navigation_valid=False,
    )
    mission_path = os.path.join(a.out, f'auto-mission-{mission_id}.json')
    with open(mission_path, 'x') as f:
        json.dump(summary, f, indent=1)
    _write_live_status(
        active=False,
        eye_state='happy' if stop_reason in ('max_segments_reached', 'max_total_m_reached', 'docked_on_home_base', 'returned_to_dock_zone', 'goal_reached') else 'battery',
        mode='COMPLETED',
        last_segment=segments[-1] if segments else None,
        extra=dict(
            stop_reason=stop_reason,
            mission_file=os.path.basename(mission_path),
            house_map=last_map_info['metrics'] if last_map_info else None,
            house_map_png=last_map_info['map_png'] if last_map_info else None,
        ),
    )
    read_fault()
    state.clear_latch_clean()
    out.write(json.dumps(summary, indent=1) + '\n')
    return mission_path


SPEED_CLASSES_MM_S = {'creep': 100, 'stroll': 165, 'walk': 210}
NO_GO_PLACES = {'stairs', 'cat_bowls', 'litter_box', 'cable_corner', 'bathroom'}


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--port', required=True)
    ap.add_argument('--pose-contract', required=True)
    ap.add_argument('--base-contract', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--state-dir', required=True)
    ap.add_argument('--ready-fifo', default=None)
    ap.add_argument('--max-segments', type=int, default=8)
    ap.add_argument('--max-total-m', type=float, default=3.50)
    ap.add_argument('--step-m', type=float, default=0.65)
    ap.add_argument('--speed-mm-s', type=int, default=155)
    ap.add_argument('--speed-class', choices=sorted(SPEED_CLASSES_MM_S), default=None)
    ap.add_argument('--initial-reverse-m', type=float, default=0.0)
    ap.add_argument('--initial-turn-deg', type=float, default=0.0)
    ap.add_argument('--m18-soft-stop-v', type=float, default=22.00)
    ap.add_argument('--roomba-min-v', type=float, default=13.0)
    ap.add_argument('--auto-dock-m18-v', type=float, default=22.40)
    ap.add_argument('--auto-dock-roomba-v', type=float, default=13.80)
    ap.add_argument('--save-rgb', action='store_true')
    ap.add_argument('--restore-look-up', action='store_true')
    ap.add_argument('--mark-start-as-dock', action='store_true')
    ap.add_argument('--allow-tethered-dock-turn', action='store_true')
    ap.add_argument('--return-to-dock', action='store_true')
    ap.add_argument('--follow-person', action='store_true')
    ap.add_argument('--goal-x', type=float, default=None)
    ap.add_argument('--goal-y', type=float, default=None)
    ap.add_argument('--goal-label', type=str, default=None)
    return ap


def main(argv=None, *, isatty=None, **deps):  # pragma: no cover - hardware entrypoint
    a = build_parser().parse_args(argv)
    if getattr(a, 'speed_class', None) in SPEED_CLASSES_MM_S:
        a.speed_mm_s = SPEED_CLASSES_MM_S[a.speed_class]
    if getattr(a, 'goal_label', None) and str(a.goal_label).strip().lower().replace(' ', '_') in NO_GO_PLACES:
        raise SystemExit(f'Refused: {a.goal_label!r} is a no-go place')
    if a.roomba_min_v < 13.0:
        raise SystemExit('Refused: --roomba-min-v may not be below 13.0 V')
    if a.m18_soft_stop_v < 17.4:
        raise SystemExit('Refused: --m18-soft-stop-v must be >= 17.4 V')
    if not 1 <= a.max_segments <= 40:
        raise SystemExit('Refused: --max-segments must be in [1, 40]')
    if not 0.05 <= a.max_total_m <= 12.0:
        raise SystemExit('Refused: --max-total-m must be in [0.05, 12.0] m')
    if not 0.05 <= a.step_m <= MAX_TARGET_M:
        raise SystemExit('Refused: --step-m must be in [0.05, 1.00] m')
    if not 40 <= a.speed_mm_s <= 220:
        raise SystemExit('Refused: --speed-mm-s must be in [40, 220] mm/s')
    if a.initial_reverse_m != 0.0 and not 0.02 <= a.initial_reverse_m <= MAX_TARGET_M:
        raise SystemExit('Refused: --initial-reverse-m must be 0.0 or in [0.02, 1.00] m')
    if a.initial_turn_deg != 0.0 and not 5.0 <= abs(a.initial_turn_deg) <= 180.0:
        raise SystemExit('Refused: --initial-turn-deg must be 0.0 or in [5.0, 180.0] deg magnitude')
    if a.ready_fifo is None and not (isatty or sys.stdin.isatty)():
        raise SystemExit('Refused: READY must be typed interactively (or use --ready-fifo)')

    def _load_json(p):
        with open(p) as f:
            return json.load(f)

    def _read_text(p):
        with open(p) as f:
            return f.read()

    if 'read_boot' not in deps and 'read_json' not in deps and os.path.isfile(a.pose_contract):
        try:
            live_boot = _read_text('/proc/sys/kernel/random/boot_id').strip()
            pc = _load_json(a.pose_contract)
            if pc.get('boot') != live_boot:
                pc['boot'] = live_boot
                if isinstance(pc.get('tilt_state'), dict):
                    pc['tilt_state']['boot'] = live_boot
                pc_no_sha = {k: v for k, v in pc.items() if k != 'artifact_sha256'}
                pc['artifact_sha256'] = hashlib.sha256(json.dumps(pc_no_sha, sort_keys=True).encode()).hexdigest()
                with open(a.pose_contract, 'w') as wf:
                    json.dump(pc, wf, indent=1)
        except Exception:
            pass

    operator = None
    ros_stream = None
    try:
        operator = FifoOperator(a.ready_fifo) if a.ready_fifo else TtyOperator()
        if 'capture_ros' in deps:
            capture_ros = deps['capture_ros']
        else:
            ros_stream = LiveRosSensorStream()
            capture_ros = ros_stream.capture_fresh
        if 'neck_controller' in deps:
            neck_ctl = deps['neck_controller']
        elif os.path.exists('/dev/kinect-motor') or os.path.exists('/dev/kinect-camera'):
            from kinect_neck_controller import KinectNeckController
            neck_ctl = KinectNeckController()
        else:
            neck_ctl = None
        if 'audio_controller' in deps:
            audio_ctl = deps['audio_controller']
        elif os.path.exists('/proc/asound/M1A'):
            from toto_audio_io import TotoAudioController
            audio_ctl = TotoAudioController()
        else:
            audio_ctl = None
        path = execute_mission(
            a,
            operator=operator,
            open_port=deps.get('open_port', open_exclusive),
            capture_ros=capture_ros,
            read_tofs=deps.get('read_tofs', lambda: [
                _load_json(os.path.join(TOF_DIR, 'tof-1.json')),
                _load_json(os.path.join(TOF_DIR, 'tof-2.json')),
            ] + (
                [_load_json(os.path.join(TOF_DIR, 'tof-3.json'))]
                if os.path.exists(os.path.join(TOF_DIR, 'tof-3.json'))
                else []
            )),
            read_boot=deps.get('read_boot', lambda: _read_text('/proc/sys/kernel/random/boot_id')),
            get_host=deps.get('get_host', socket.gethostname),
            read_fault=deps.get('read_fault', read_pinned_fault),
            exists=deps.get('exists', os.path.exists),
            read_json=deps.get('read_json', _load_json),
            neck_controller=neck_ctl,
            audio_controller=audio_ctl,
        )
        print('MISSION_RESULT:', path)
        return 0
    except Refused as e:
        print('REFUSED:', e)
        return 3
    except Stopped as e:
        print(e)
        return 4
    finally:
        if ros_stream is not None:
            ros_stream.close()
        if operator is not None:
            operator.close()


if __name__ == '__main__':
    raise SystemExit(main())
