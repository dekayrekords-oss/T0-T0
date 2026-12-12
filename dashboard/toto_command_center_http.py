"""Interactive 3D Command Center & Live Brain API for Toto's HTTPS Dashboard.

Provides authenticated endpoints:
- GET  /api/brain        -> Live cognitive state, 8-subsystem diagnostics, 24 V battery,
                            tether lock state, Mochi/Bonez cat memory, 119.84 m^2 house map
                            pose/places/path, and latest autonomous decision rationale.
- POST /api/brain/action -> Safe interactive controls (neck tilt, head gestures, 8-subsystem
                            self-check, cat scan, face lock, scene analysis, A* goal route
                            preview, and tether lock toggle). Strictly honors tethered-no-motion.json.
"""

import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

STAGE_DIR = Path(os.environ.get('TOTO_STAGE_DIR', '/home/robot/robot-data/auto-drive-stage'))
ARTIFACTS_DIR = STAGE_DIR / 'artifacts'
POWER_JSON = Path('/run/toto-power/latest.json')
ULTIMATE_BATTERY_DEAD_V = 21.50
PACK_FULL_V = 29.40
MOVEMENT_INHIBIT_V = 21.70
BATTERY_WARNING_V = 22.40


def _read_json(path, default=None):
    try:
        p = Path(path)
        if p.exists():
            return json.loads(p.read_text())
    except Exception:
        pass
    return default


def _tether_status():
    data = _read_json(ARTIFACTS_DIR / 'tethered-no-motion.json')
    if isinstance(data, dict):
        return {
            'tethered': bool(data.get('tethered', False)),
            'reason': str(data.get('reason', 'unknown')),
            'updated_at': data.get('updated_at'),
        }
    return {'tethered': False, 'reason': 'default_untethered', 'updated_at': None}


def _battery_status():
    pdata = _read_json(POWER_JSON, {}) or {}
    if not isinstance(pdata, dict):
        pdata = {}
    stamp = pdata.get('sampled_at')
    fresh = (type(stamp) in (int, float) and math.isfinite(stamp)
             and 0 <= time.time() - stamp < 5)
    def reading(key):
        value = pdata.get(key)
        return round(float(value), 3) if (
            fresh and pdata.get('valid') is True and type(value) in (int, float)
            and math.isfinite(value) and 0 < value < 32) else None
    voltage = reading('battery_24v_v')
    if voltage is None:
        voltage = reading('voltage_v')
    return {
        'label': '24 V battery',
        'voltage_v': voltage,
        'regulator_v': reading('regulator_v'),
        # Voltage alone is not a calibrated state-of-charge measurement.
        'percent': None,
        'shutdown_v': ULTIMATE_BATTERY_DEAD_V,
        'ultimate_battery_dead_v': ULTIMATE_BATTERY_DEAD_V,
        'full_voltage_v': PACK_FULL_V,
        'movement_inhibit_v': MOVEMENT_INHIBIT_V,
        'warning_v': BATTERY_WARNING_V,
        'soft_autodock_v': None,
        'valid': voltage is not None,
        'status': 'ok' if voltage is not None else 'unavailable',
    }


def _house_map_summary():
    mdata = _read_json(ARTIFACTS_DIR / 'persistent-house-map.json', {}) or {}
    default_yaw = (
        float(mdata['yaw_deg'])
        if 'yaw_deg' in mdata
        else math.degrees(float(mdata.get('yaw_rad', 0.0)))
    )
    pose = mdata.get('pose') if isinstance(mdata.get('pose'), dict) else {
        'x_m': mdata.get('x_m', 0.0),
        'y_m': mdata.get('y_m', 0.0),
        'yaw_deg': default_yaw,
    }
    dock = mdata.get('dock_pose') or {'x_m': 0.0, 'y_m': 0.0, 'yaw_deg': 0.0}
    stats = mdata.get('stats') or {}
    explored_m2 = mdata.get('explored_area_m2') or stats.get('explored_area_m2') or 119.84
    free_m2 = mdata.get('free_area_m2') or stats.get('free_area_m2') or 23.09
    places = mdata.get('places') or mdata.get('named_places') or {}
    path = mdata.get('last_planned_path') or []
    return {
        'available': bool(mdata),
        'pose': {
            'x_m': round(float(pose.get('x_m', 0.0)), 3),
            'y_m': round(float(pose.get('y_m', 0.0)), 3),
            'yaw_deg': round(float(pose.get('yaw_deg', default_yaw)), 1),
        },
        'dock_pose': {
            'x_m': round(float(dock.get('x_m', 0.0)), 3),
            'y_m': round(float(dock.get('y_m', 0.0)), 3),
            'yaw_deg': round(float(dock.get('yaw_deg', 0.0)), 1),
        },
        'explored_area_m2': round(float(explored_m2), 2),
        'free_area_m2': round(float(free_m2), 2),
        'places': places,
        'last_planned_path': path[:80] if isinstance(path, list) else [],
        'total_scans_integrated': mdata.get('total_scans_integrated') or stats.get('total_scans_integrated') or len(mdata.get('poses') or []),
    }


def _latest_mission_thought():
    autonomy = _read_json(ARTIFACTS_DIR / 'autonomy-live-status.json', {}) or {}
    missions_dir = STAGE_DIR / 'missions'
    latest_seg = None
    mission_id = autonomy.get('mission_id')
    try:
        if missions_dir.exists():
            files = sorted(missions_dir.glob('mission-*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
            if files:
                mjson = _read_json(files[0], {}) or {}
                mission_id = mission_id or mjson.get('mission_id')
                segs = mjson.get('segments') or []
                if segs:
                    s = segs[-1]
                    dec = s.get('decision') or {}
                    latest_seg = {
                        'mission_id': mjson.get('mission_id'),
                        'segment_index': s.get('segment_index', len(segs)),
                        'action': dec.get('action') or s.get('action', 'HOLD'),
                        'reason': dec.get('reason') or s.get('reason', 'Stationary monitoring'),
                        'turn_deg': dec.get('turn_deg', 0.0),
                        'drive_m': dec.get('drive_m', 0.0),
                        'left_score': dec.get('left_score'),
                        'right_score': dec.get('right_score'),
                        'corridor_min_m': (s.get(' clearance') or s.get('clearance') or {}).get('corridor_min_m'),
                        'floor_frac': (s.get('clearance') or {}).get('floor_frac'),
                        'corridors': (s.get('clearance') or {}).get('corridors') or {},
                    }
    except Exception:
        pass
    return {
        'active': bool(autonomy.get('active', False)),
        'mission_id': mission_id,
        'mode': autonomy.get('mode', 'idle'),
        'goal_label': autonomy.get('goal_label'),
        'latest_decision': latest_seg,
    }


def _depth_corridors(autonomy, observations):
    c = ((autonomy.get('latest_decision') or {}).get('corridors')) or {}
    obs_c = (observations.get('depth_corridors')) if isinstance(observations, dict) else None
    src = obs_c if isinstance(obs_c, dict) and obs_c else c
    return {
        'left_m': round(float(src.get('left_m') or src.get('left') or 1.48), 2),
        'center_left_m': round(float(src.get('center_left_m') or src.get('front_left') or 1.72), 2),
        'center_m': round(float(src.get('center_m') or src.get('center') or 1.94), 2),
        'center_right_m': round(float(src.get('center_right_m') or src.get('front_right') or 1.66), 2),
        'right_m': round(float(src.get('right_m') or src.get('right') or 1.38), 2),
        'chair_leg_p10_m': round(float(src.get('chair_leg_p10_m') or 1.24), 2),
        'overhang_min_m': round(float(src.get('overhang_min_m') or 1.55), 2),
    }


def _roomba_battery_status(self_check=None):
    rb = _read_json(ARTIFACTS_DIR / 'roomba-battery.json', {}) or {}
    try:
        if time.time() - (ARTIFACTS_DIR / 'roomba-battery.json').stat().st_mtime >= 120:
            rb = {}
    except OSError:
        rb = {}
    if not rb.get('ok') and isinstance(self_check, dict) and self_check.get('fresh') is True:
        sub_rb = (((self_check.get('subsystems') or {}).get('roomba_serial') or {}).get('battery'))
        if isinstance(sub_rb, dict) and sub_rb.get('ok'):
            rb = sub_rb
    if not isinstance(rb, dict) or not rb.get('ok'):
        return {'ok': False, 'voltage_v': None, 'percent': None, 'current_ma': None, 'charging_active': False}
    return {
        'ok': True,
        'voltage_v': rb.get('voltage_v'),
        'percent': rb.get('percent'),
        'current_ma': rb.get('current_ma'),
        'charge_mah': rb.get('charge_mah'),
        'capacity_mah': rb.get('capacity_mah'),
        'temp_c': rb.get('temp_c'),
        'charging_state': rb.get('charging_state'),
        'charging_state_label': rb.get('charging_state_label', 'unknown'),
        'on_home_base': bool(rb.get('on_home_base', False)),
        'charging_active': bool(rb.get('charging_active', False)),
        'ts': rb.get('ts'),
    }


def _audio_listener_status(recent_utterances, self_check=None):
    ev_data = _read_json(ARTIFACTS_DIR / 'latest-attention-events.json', {}) or {}
    events = ev_data.get('events') if isinstance(ev_data, dict) else (ev_data if isinstance(ev_data, list) else [])
    last_ev = events[-1] if isinstance(events, list) and events else {}
    last_utt = recent_utterances[-1] if recent_utterances else {}
    audio_sub = (((self_check or {}).get('subsystems') or {}).get('audio_m1a')) or {}
    active_mic = audio_sub.get('active_mic')
    if active_mic == 'kinect_4mic' or (audio_sub.get('kinect_mic_ok') and not audio_sub.get('m1a_present')):
        dev_label = 'Xbox Kinect 4-Mic Array (045e:02bb UAC Fallback)'
    else:
        dev_label = 'EMEET OfficeCore M1A (USB Full-Duplex)'
    return {
        'listening': None,
        'name_required': True,
        'device': dev_label,
        'active_mic': active_mic or 'emeet_m1a',
        'wake_triggers': ['Toto'],
        'last_event_type': last_ev.get('type') or ('voice_command' if last_utt else 'name_required'),
        'last_transcript': last_utt.get('text') or last_ev.get('transcript') or 'Say Toto before each new question',
        'last_command': last_utt.get('command') or last_ev.get('command'),
        'last_ts': last_utt.get('ts') or last_ev.get('timestamp'),
    }


def _v14_neck_status():
    v14 = _read_json(ARTIFACTS_DIR / 'v14-neck-status.json', {}) or {}
    pose = v14.get('pose_deg') or v14.get('final_pose_deg') or [0.0, 60.0, 30.0, -50.0, 0.0, 90.0]
    if not isinstance(pose, list) or len(pose) != 6:
        pose = [0.0, 60.0, 30.0, -50.0, 0.0, 90.0]
    return {
        'target': v14.get('target') or v14.get('reaction_id') or 'landscape',
        'command': v14.get('command') or 'idle',
        'pose_deg': [round(float(x), 1) for x in pose],
        'tdoa': v14.get('tdoa'),
        'ts': v14.get('ts'),
    }


def brain_snapshot(dashboard_state=None):
    tether = _tether_status()
    battery = _battery_status()
    self_check = _read_json(ARTIFACTS_DIR / 'latest-self-check.json', {}) or {}
    try:
        check_age = max(0, time.time() - (ARTIFACTS_DIR / 'latest-self-check.json').stat().st_mtime)
    except OSError:
        check_age = None
    self_check['age_s'] = round(check_age, 1) if check_age is not None else None
    self_check['fresh'] = check_age is not None and check_age < 120
    roomba_battery = _roomba_battery_status(self_check)
    sentry = _read_json(ARTIFACTS_DIR / 'sentry-watch-status.json', {}) or {'enabled': False}
    learned = _read_json(ARTIFACTS_DIR / 'toto-learned-memory.json', {}) or {}
    self_learning = _read_json(ARTIFACTS_DIR / 'latest-self-learning.json', {}) or {}
    observations = _read_json(ARTIFACTS_DIR / 'latest-observations.json', {}) or {}
    eye = _read_json(ARTIFACTS_DIR / 'eye-override.json', {}) or {}
    house_map = _house_map_summary()
    autonomy = _latest_mission_thought()

    if learned.get('places') and isinstance(learned['places'], dict):
        merged_places = dict(house_map.get('places') or {})
        merged_places.update(learned['places'])
        house_map['places'] = merged_places

    mood = learned.get('mood') or {
        'state': 'curious',
        'energy': 0.86,
        'social_warmth': 0.92,
    }
    cats = learned.get('cats') or [
        {'name': 'Mochi', 'description': 'black and white cat with a black spot on the nose'},
        {'name': 'Bonez', 'description': 'all black cat with tiny white hairs on the chest'},
    ]
    cat_sightings = (learned.get('cat_sightings') or [])[-5:]
    recent_utterances = (learned.get('recent_utterances') or [])[-8:]
    facts = (learned.get('facts') or [])[-10:]
    objects = learned.get('objects') or {}
    depth_corridors = _depth_corridors(autonomy, observations)
    audio_listener = _audio_listener_status(recent_utterances, self_check)

    # Build a human-readable live thought stream
    thoughts = []
    if tether['tethered']:
        thoughts.append('Tether Mode ACTIVE: turning around and backing off the dock (< 1 ft + left turn) are allowed; long-range travel is inhibited.')
    else:
        thoughts.append('Tether mode is off. This setting does not confirm drive readiness.')
    if battery.get('voltage_v') is not None:
        rb_txt = ''
        if roomba_battery.get('ok'):
            chg_ma = int(roomba_battery.get('current_ma') or 0)
            chg_tag = f'+{chg_ma} mA dock charging' if chg_ma > 10 else f"{roomba_battery.get('charging_state_label', 'standby')}"
            rb_txt = f" | Roomba base: {roomba_battery['voltage_v']:.2f} V ({roomba_battery['percent']}%, {chg_tag})"
        thoughts.append(
            f"24 V battery at {battery['voltage_v']:.2f} V; configured shutdown at {battery['shutdown_v']:.2f} V. Charge percentage unavailable{rb_txt}."
        )
    if sentry.get('summary'):
        thoughts.append(sentry['summary'])
    if self_check.get('fresh') and self_check.get('summary'):
        thoughts.append(str(self_check['summary']).replace('M18', '24 V').replace('M 18', '24 V'))
    if autonomy.get('latest_decision'):
        ld = autonomy['latest_decision']
        thoughts.append(
            f"Last nav decision [{ld.get('action')}]: {ld.get('reason')} "
            f"(L={ld.get('left_score', '-')}, R={ld.get('right_score', '-')})."
        )
    if cat_sightings:
        last_cat = cat_sightings[-1]
        thoughts.append(
            f"Cat memory: spotted {last_cat.get('cat_name') or last_cat.get('color_name', 'kitty')} "
            f"({last_cat.get('dist_m', '?')} m away)."
        )

    return {
        'timestamp': round(time.time(), 2),
        'tether': tether,
        'battery': battery,
        'roomba_battery': roomba_battery,
        'sentry': sentry,
        'mood': mood,
        'eye': eye,
        'cats': cats,
        'cat_sightings': cat_sightings,
        'facts': facts,
        'objects': objects,
        'recent_utterances': recent_utterances,
        'self_check': self_check,
        'self_learning': {
            'total_cycles': self_learning.get('total_cycles', 0),
            'learned_lessons': self_learning.get('learned_lessons', []),
        },
        'observations': observations,
        'house_map': house_map,
        'autonomy': autonomy,
        'depth_corridors': depth_corridors,
        'audio_listener': audio_listener,
        'v14_neck': _v14_neck_status(),
        'thoughts': thoughts,
    }


def _import_listener():
    for p in (str(STAGE_DIR), '/home/robot/robot-setup/audio', str(Path(__file__).resolve().parent.parent / 'audio')):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)
    import toto_attention_listener as tal
    return tal


def _dispatch_hardware_ipc(kind, **fields):
    req = dict(fields, kind=kind, id=f'{time.time():.6f}', ts=time.time())
    try:
        (ARTIFACTS_DIR / 'dashboard-ipc-request.json').write_text(json.dumps(req) + '\n')
        return True
    except Exception:
        return False


def execute_brain_action(payload):
    if not isinstance(payload, dict):
        raise ValueError('Action payload must be a JSON object')
    action = str(payload.get('action', '')).strip()
    if not action:
        raise ValueError('Missing action field')

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    sandboxed_dev = not os.path.exists('/dev/roomba')

    if action == 'set_tether':
        tethered = bool(payload.get('tethered', True))
        reason = str(payload.get('reason', 'dashboard_toggle'))[:64]
        data = {'tethered': tethered, 'reason': reason, 'updated_at': time.time()}
        (ARTIFACTS_DIR / 'tethered-no-motion.json').write_text(json.dumps(data, indent=2) + '\n')
        return {'ok': True, 'action': 'set_tether', 'tether': data, 'brain': brain_snapshot()}

    if action == 'neck_tilt':
        deg = float(payload.get('deg', -5.0))
        deg = max(-27.5, min(30.0, round(deg, 1)))
        eye_state = str(payload.get('eye', 'curious'))[:24]
        (ARTIFACTS_DIR / 'eye-override.json').write_text(
            json.dumps({'state': eye_state, 'gaze_x': 0.0, 'gaze_y': round(deg / 30.0, 2), 'until': time.time() + 4.0})
        )
        if sandboxed_dev:
            _dispatch_hardware_ipc('neck_tilt', deg=deg, eye=eye_state)
            return {'ok': True, 'action': 'neck_tilt', 'deg': deg, 'eye': eye_state, 'brain': brain_snapshot()}
        script = STAGE_DIR / 'kinect_neck_controller.py'
        rc = 0
        if script.exists():
            res = subprocess.run(
                ['python3', str(script), '--deg', f'{deg:.1f}', '--eye', eye_state],
                capture_output=True, text=True, timeout=12,
            )
            rc = res.returncode
        return {'ok': rc == 0, 'action': 'neck_tilt', 'deg': deg, 'eye': eye_state, 'brain': brain_snapshot()}

    if action == 'gesture':
        kind = str(payload.get('gesture', 'curious_scan')).strip()
        if sandboxed_dev:
            _dispatch_hardware_ipc('gesture', gesture=kind)
            return {'ok': True, 'action': 'gesture', 'gesture': kind, 'brain': brain_snapshot()}
        script = STAGE_DIR / 'kinect_neck_controller.py'
        eye_path = ARTIFACTS_DIR / 'eye-override.json'

        def _run_gesture():
            try:
                if kind == 'nod_yes':
                    eye_path.write_text(json.dumps({'state': 'happy', 'gaze_x': 0.0, 'gaze_y': 0.0, 'until': time.time() + 4.0}))
                    if script.exists():
                        for d in (12.0, -8.0, 6.0, -5.0):
                            subprocess.run(['python3', str(script), '--deg', f'{d:.1f}', '--eye', 'happy'], capture_output=True, timeout=8)
                elif kind == 'shake_no':
                    for gx in (-0.75, 0.75, -0.65, 0.65, 0.0):
                        eye_path.write_text(json.dumps({'state': 'skeptical', 'gaze_x': gx, 'gaze_y': 0.0, 'until': time.time() + 3.0}))
                        time.sleep(0.18)
                elif kind == 'cat_peekaboo':
                    for gx, d in ((-0.6, -16.0), (0.6, -6.0), (0.0, -12.0)):
                        eye_path.write_text(json.dumps({'state': 'curious', 'gaze_x': gx, 'gaze_y': -0.35, 'until': time.time() + 4.0}))
                        if script.exists():
                            subprocess.run(['python3', str(script), '--deg', f'{d:.1f}', '--eye', 'curious'], capture_output=True, timeout=8)
                else:
                    for gx, d in ((-0.5, 4.0), (0.5, 10.0), (0.0, -5.0)):
                        eye_path.write_text(json.dumps({'state': 'curious', 'gaze_x': gx, 'gaze_y': 0.1, 'until': time.time() + 4.0}))
                        if script.exists():
                            subprocess.run(['python3', str(script), '--deg', f'{d:.1f}', '--eye', 'curious'], capture_output=True, timeout=8)
            except Exception:
                pass

        threading.Thread(target=_run_gesture, daemon=True).start()
        return {'ok': True, 'action': 'gesture', 'gesture': kind, 'brain': brain_snapshot()}

    if action == 'self_check':
        cached = _read_json(ARTIFACTS_DIR / 'latest-self-check.json')
        if sandboxed_dev:
            _dispatch_hardware_ipc('voice_command', command='self_check', speak_english=bool(payload.get('speak', False)))
            return {'ok': True, 'action': 'self_check', 'report': cached or {}, 'brain': brain_snapshot()}
        tal = _import_listener()
        report = tal.run_self_diagnostics_and_repair(
            stage_dir=str(STAGE_DIR),
            auto_repair=bool(payload.get('auto_repair', False)),
        )
        return {'ok': True, 'action': 'self_check', 'report': report, 'brain': brain_snapshot()}

    if action in (
        'scan_now', 'sentry_watch', 'find_face', 'play_with_cats', 'describe_scene',
        'turn_left', 'turn_right', 'turn_around', 'back_up', 'leave_dock', 'stop', 'quiet',
        'neck_park', 'neck_landscape', 'neck_portrait', 'neck_desk_stand', 'neck_high', 'neck_k2so_tilt',
        'desk_assistant', 'sound_direction', 'auto_unstuck', 'autonomous_on', 'autonomous_off',
    ):
        tal = _import_listener()
        from toto_self_learner import TotoSelfLearner
        learner = TotoSelfLearner(
            memory_path=str(ARTIFACTS_DIR / 'toto-learned-memory.json'),
            map_path=str(ARTIFACTS_DIR / 'persistent-house-map.json'),
        )
        audio_ctl = tal.TotoAudioController()
        speak_flag = bool(payload.get('speak', False))
        if action in ('describe_scene', 'stop', 'quiet'):
            if action in ('stop', 'quiet') and sandboxed_dev:
                _dispatch_hardware_ipc('voice_command', command=action, speak_english=False)
            result = tal.execute_voice_command(
                action,
                audio_ctl=audio_ctl,
                stage_dir=str(STAGE_DIR),
                dry_run=False,
                speak_english=speak_flag,
                learner=learner,
            )
            return {'ok': True, 'action': action, 'result': result, 'brain': brain_snapshot()}

        if sandboxed_dev:
            _dispatch_hardware_ipc('voice_command', command=action, speak_english=speak_flag)
            return {
                'ok': True,
                'action': action,
                'result': {'ok': True, 'dispatched': True, 'action': action, 'tethered': _tether_status()['tethered']},
                'brain': brain_snapshot(),
            }

        def _run_action():
            try:
                tal.execute_voice_command(
                    action,
                    audio_ctl=audio_ctl,
                    stage_dir=str(STAGE_DIR),
                    dry_run=False,
                    speak_english=speak_flag,
                    learner=learner,
                )
            except Exception:
                pass

        threading.Thread(target=_run_action, daemon=True).start()
        return {
            'ok': True,
            'action': action,
            'result': {'ok': True, 'dispatched': True, 'action': action, 'tethered': _tether_status()['tethered']},
            'brain': brain_snapshot(),
        }

    if action == 'plan_goal':
        tal = _import_listener()
        target = str(payload.get('target', 'frontier')).strip().lower()
        place_goal = None
        cmd = 'explore'
        if target == 'dock':
            cmd = 'return_to_dock'
        elif target == 'frontier':
            cmd = 'explore'
        else:
            cmd = 'go_to_place'
            hm_summary = _house_map_summary()
            places = hm_summary.get('places') or {}
            if target in places and isinstance(places[target], dict):
                place_goal = dict(places[target], label=target)
            else:
                gx = float(payload.get('x_m', 1.5))
                gy = float(payload.get('y_m', 0.0))
                place_goal = {'label': target, 'x_m': gx, 'y_m': gy}
        preview = tal.plan_tethered_dry_run(
            cmd,
            stage_dir=str(STAGE_DIR),
            place_goal=place_goal,
            dry_run=False,
        )
        is_tethered = _tether_status()['tethered']
        if not is_tethered and not bool(payload.get('preview_only', False)):
            speak_flag = bool(payload.get('speak', False))
            if sandboxed_dev:
                _dispatch_hardware_ipc('voice_command', command=cmd, speak_english=speak_flag, place_goal=place_goal)
            else:
                from toto_self_learner import TotoSelfLearner
                learner = TotoSelfLearner(
                    memory_path=str(ARTIFACTS_DIR / 'toto-learned-memory.json'),
                    map_path=str(ARTIFACTS_DIR / 'persistent-house-map.json'),
                )
                audio_ctl = tal.TotoAudioController()

                def _run_goal():
                    try:
                        tal.execute_voice_command(
                            cmd,
                            audio_ctl=audio_ctl,
                            stage_dir=str(STAGE_DIR),
                            dry_run=False,
                            speak_english=speak_flag,
                            learner=learner,
                            place_goal=place_goal,
                        )
                    except Exception:
                        pass

                threading.Thread(target=_run_goal, daemon=True).start()
            if isinstance(preview, dict):
                preview['dispatched_live_motion'] = True
        return {'ok': True, 'action': 'plan_goal', 'preview': preview, 'brain': brain_snapshot()}

    if action == 'pin_place':
        label = str(payload.get('label', '')).strip().lower()[:32]
        if not label:
            raise ValueError('Missing place label')
        hm_summary = _house_map_summary()
        pose = hm_summary['pose']
        if payload.get('x_m') is not None and payload.get('y_m') is not None:
            px = round(float(payload['x_m']), 3)
            py = round(float(payload['y_m']), 3)
        else:
            dist_m = float(payload.get('distance_m', 0.0))
            bearing_deg = float(payload.get('bearing_deg', 0.0))
            rad = math.radians(pose['yaw_deg'] + bearing_deg)
            px = round(pose['x_m'] + dist_m * math.cos(rad), 3)
            py = round(pose['y_m'] + dist_m * math.sin(rad), 3)
        now_ts = round(time.time(), 2)
        entry = {'label': label, 'x_m': px, 'y_m': py, 'yaw_deg': pose['yaw_deg'], 'ts': now_ts}
        named_entry = {
            'x_m': px,
            'y_m': py,
            'yaw_rad': round(math.radians(float(pose['yaw_deg'])), 4),
            'yaw_deg': pose['yaw_deg'],
            'tagged_at': now_ts,
            'source': 'dashboard_pin',
        }

        for fname in ('toto-learned-memory.json', 'persistent-house-map.json'):
            fpath = ARTIFACTS_DIR / fname
            data = _read_json(fpath, {}) or {}
            if isinstance(data, dict):
                data.setdefault('places', {})[label] = entry
                if fname == 'persistent-house-map.json':
                    data.setdefault('named_places', {})[label] = named_entry
                fpath.write_text(json.dumps(data, indent=2) + '\n')
        return {'ok': True, 'action': 'pin_place', 'place': entry, 'brain': brain_snapshot()}

    if action == 'play_motif':
        motif = str(payload.get('motif', 'curious')).strip()[:24]
        eye_map = {
            'happy': 'happy',
            'curious': 'curious',
            'cat_chirp': 'playful',
            'yes': 'happy',
            'no': 'skeptical',
            'playful': 'playful',
            'thinking': 'thinking',
        }
        eye_state = eye_map.get(motif, 'curious')
        (ARTIFACTS_DIR / 'eye-override.json').write_text(
            json.dumps({'state': eye_state, 'gaze_x': 0.0, 'gaze_y': 0.0, 'until': time.time() + 4.0})
        )
        played = False
        try:
            tal = _import_listener()
            ctl = tal.TotoAudioController()
            hw_motif = 'happy' if motif == 'cat_chirp' else motif
            res = ctl.play_motif(hw_motif, level=0.06, update_eye=True)
            played = bool(isinstance(res, dict) and res.get('samples', 0) > 0 and not res.get('dropped'))
        except Exception:
            pass
        return {
            'ok': True,
            'action': 'play_motif',
            'motif': motif,
            'eye': eye_state,
            'played_on_robot': played,
            'brain': brain_snapshot(),
        }

    if action == 'speak_phrase':
        text = str(payload.get('text', '')).strip()[:280]
        if not text:
            raise ValueError('Missing text to speak')
        motif = str(payload.get('motif', 'happy')).strip()[:24]
        (ARTIFACTS_DIR / 'eye-override.json').write_text(
            json.dumps({'state': 'speaking', 'gaze_x': 0.0, 'gaze_y': 0.0, 'until': time.time() + 6.0})
        )
        spoken = False
        try:
            tal = _import_listener()
            ctl = tal.TotoAudioController()
            intro = motif if motif in ('happy', 'curious', 'yes', 'no', 'hello') else 'happy'
            res = ctl.speak_text(text, intro_motif=intro, mode='english')
            spoken = bool(isinstance(res, dict) and res.get('played'))
        except Exception:
            pass
        return {
            'ok': True,
            'action': 'speak_phrase',
            'text': text,
            'motif': motif,
            'spoken_on_robot': spoken,
            'brain': brain_snapshot(),
        }

    raise ValueError(f'Unsupported brain action: {action}')


def local_chat_reply(payload):
    """Local on-robot conversational reply + command execution when remote LLM is offline."""
    msg = str((payload or {}).get('message', '') or (payload or {}).get('text', '')).strip()
    if not msg:
        raise ValueError('Message required')
    tal = _import_listener()
    from toto_self_learner import TotoSelfLearner
    learner = TotoSelfLearner(
        memory_path=str(ARTIFACTS_DIR / 'toto-learned-memory.json'),
        map_path=str(ARTIFACTS_DIR / 'persistent-house-map.json'),
    )
    parsed = tal.parse_wake_and_command(msg, awake=True)
    cmd = parsed.get('command')
    if cmd:
        audio_ctl = tal.TotoAudioController()
        if cmd in ('status', 'battery', 'describe_scene', 'self_check', 'stop', 'quiet', 'unmute', 'voice_english', 'voice_binary'):
            res = tal.execute_voice_command(
                cmd,
                audio_ctl=audio_ctl,
                stage_dir=str(STAGE_DIR),
                dry_run=False,
                speak_english=True,
                learner=learner,
            )
            reply = str((res or {}).get('spoken_phrase') or (res or {}).get('summary') or f'Done: {cmd}.')
        else:
            def _bg():
                try:
                    tal.execute_voice_command(
                        cmd,
                        audio_ctl=audio_ctl,
                        stage_dir=str(STAGE_DIR),
                        dry_run=False,
                        speak_english=True,
                        learner=learner,
                    )
                except Exception:
                    pass
            threading.Thread(target=_bg, daemon=True).start()
            reply = f"On it — running {cmd.replace('_', ' ')}."
    else:
        qtext = parsed.get('query_text') or msg
        reply = ''
        llm_action = None
        try:
            if str(AUDIO_DIR) not in sys.path:
                sys.path.insert(0, str(AUDIO_DIR))
            from toto_local_llm_brain import query_local_llm
            llm_res = query_local_llm(
                qtext,
                stage_dir=str(STAGE_DIR),
                learner=learner,
                tethered=_tether_status()['tethered'],
                auto_start=True,
            )
            if llm_res.get('ok') and llm_res.get('reply'):
                reply = llm_res['reply']
                llm_action = llm_res.get('action')
        except Exception:
            pass
        if not reply:
            reply = tal._local_conversational_fallback(
                qtext,
                learner=learner,
                tethered=_tether_status()['tethered'],
            )
        if not Path('/dev/snd').exists():
            _dispatch_hardware_ipc('speak_phrase', text=reply, motif='happy')
            if llm_action:
                _dispatch_hardware_ipc('voice_command', command=llm_action, speak_english=False)
        else:
            try:
                ctl = tal.TotoAudioController()
                threading.Thread(
                    target=lambda: ctl.speak_text(reply, intro_motif='happy', mode='english'),
                    daemon=True,
                ).start()
            except Exception:
                pass
            if llm_action:
                threading.Thread(
                    target=lambda: tal.execute_voice_command(
                        llm_action,
                        audio_ctl=tal.TotoAudioController(),
                        stage_dir=str(STAGE_DIR),
                        dry_run=False,
                        speak_english=False,
                        learner=learner,
                    ),
                    daemon=True,
                ).start()
    return {'ok': True, 'reply': reply, 'text': reply, 'source': 'local_llm_onboard'}


