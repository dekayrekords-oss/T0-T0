#!/usr/bin/env python3
"""Autonomous interaction, spatial, and feedback learner for Toto (toto-orin).

Allows Toto to learn continuously by himself from four live sources:
  1. Conversational facts & preferences ("Remember that...", "My name is...",
     "I like...", "Call me...")
  2. Spatial place & landmark tagging tied to Toto's live 2D occupancy map pose
     ("This is the living room", "We are in the kitchen", "This spot is my desk")
  3. Trigger-phrase aliases & corrections ("When I say patrol, explore",
     "No, I meant turn left", "Look a bit higher / lower")
  4. Visual & physical experience priors (remembers the neck pitch and turn
     direction where your face is most often found, plus positive/negative
     reinforcement from "Good job" / "Wrong way").
"""
import json
import math
import os
import re
import tempfile
import time
import uuid

DEFAULT_MEMORY_PATH = '/home/robot/robot-data/auto-drive-stage/artifacts/toto-learned-memory.json'
DEFAULT_MAP_PATH = '/home/robot/robot-data/auto-drive-stage/artifacts/persistent-house-map.json'

STOP_WORDS = frozenset(
    'a an and are as at be by can do for from how i in is it me my of on or that the this to was what when where who with you your toto hey'.split()
)


def _tokens(text):
    return {w for w in re.findall(r"[a-z0-9']+", (text or '').lower()) if w not in STOP_WORDS and len(w) > 1}


class TotoSelfLearner:
    MAX_FACTS = 64
    MAX_EPISODES = 50

    def __init__(self, memory_path=DEFAULT_MEMORY_PATH, map_path=DEFAULT_MAP_PATH):
        self.memory_path = memory_path
        self.map_path = map_path
        self.data = self._load()

    def _default_state(self):
        return dict(
            schema='toto-learned-memory-v1',
            updated_at=round(time.time(), 3),
            owner_name=None,
            facts=[],
            places={},
            objects={},
            cats=['Mochi', 'Bonez'],
            cat_profiles=dict(
                mochi=dict(name='Mochi', description='small white cat', coat='white', size='small'),
                bonez=dict(name='Bonez', description='fat black and white cat', coat='black and white', size='large'),
            ),
            cat_sightings=[],
            curiosity_enabled=True,
            aliases={},
            mood=dict(
                state='curious',
                energy=0.85,
                social_warmth=0.80,
                last_interaction_ts=round(time.time(), 2),
                last_face_ts=0.0,
                last_cat_ts=0.0,
                interactions_count=0,
            ),
            priors=dict(
                preferred_face_neck_deg=18.0,
                preferred_face_turn_dir=1,
                drive_speed_scale=1.0,
                positive_feedback_count=0,
                negative_feedback_count=0,
                face_sightings=[],
            ),
            diagnostic_playbook=dict(
                lidar_ld19='Passively scan CP2102 (10c4:ea60) ports at 230400 baud for 0x54 0x2C CRC-8 frames and launch ldlidar_stl_ros2_node on the discovered port to publish /scan.',
                f3_imu='Identify remaining CP2102 (10c4:ea60) port at 115200 baud for SPRACINGF3 (iNav 2.5.2) and run run-f3-orin.py to update logs/f3-telemetry.json.',
                kinect_rgbd_and_tilt='Verify 045e:02ae (/image_raw, /depth/image_raw) and 045e:02b0 (libusb 0xC0/0x32 10-byte tilt readback on /toto/kinect/tilt_state).',
                tof_sensors='Verify Pico ToF 1 (E66554A14B174023 -> /dev/toto-tof1, logs/tof-1.json) and ToF 2 (E66554A14B623A23 -> /dev/toto-tof2, logs/tof-2.json).',
                roomba_serial='Verify FTDI DN026B22 (0403:6015 -> /dev/roomba).',
                audio_m1a='Verify EMEET OfficeCore M1A (328f:004c) on ALSA card 0.',
                power_m18='Verify /run/toto-power/latest.json (status=="ok", failures==0, voltage_v>=17.3V; ultimate_battery_dead_v=17.30V).',
                lcd_eyes='Verify toto-lcd.service companion face on /dev/spidev0.0.',
            ),
            battery_calibration=dict(
                ultimate_battery_dead_v=17.30,
                soft_stop_v=17.55,
                auto_dock_v=17.68,
                full_charge_v=20.20,
                measured_shutoff_at='2026-10-18',
            ),
            self_checks=[],
            episodes=[],
        )

    def _load(self):
        if os.path.isfile(self.memory_path):
            try:
                with open(self.memory_path, 'r', encoding='utf-8') as f:
                    d = json.load(f)
                if isinstance(d, dict) and d.get('schema') == 'toto-learned-memory-v1':
                    base = self._default_state()
                    base.update(d)
                    base.setdefault('objects', {})
                    if not base.get('cats'):
                        base['cats'] = ['Mochi', 'Bonez']
                    base.setdefault('cat_profiles', self._default_state()['cat_profiles'])
                    base.setdefault('cat_sightings', [])
                    base.setdefault('curiosity_enabled', True)
                    base.setdefault('mood', self._default_state()['mood'])
                    base.setdefault('diagnostic_playbook', self._default_state()['diagnostic_playbook'])
                    base.setdefault('self_checks', [])
                    return base
            except Exception:
                pass
        return self._default_state()

    def save(self):
        self.data['updated_at'] = round(time.time(), 3)
        parent = os.path.dirname(os.path.abspath(self.memory_path))
        os.makedirs(parent, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=parent,
                                             prefix='.toto-mem-', suffix='.tmp', delete=False) as tf:
                tmp = tf.name
                os.chmod(tmp, 0o600)
                json.dump(self.data, tf, indent=2, ensure_ascii=False)
                tf.flush()
                os.fsync(tf.fileno())
            os.replace(tmp, self.memory_path)
            tmp = None
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def current_pose(self):
        """Read Toto's current (x_m, y_m, heading_deg) from persistent-house-map.json or latest-house-map.json."""
        candidates = [
            self.map_path,
            os.path.join(os.path.dirname(self.map_path), 'latest-house-map.json'),
        ]
        x_m = y_m = heading_deg = free_area_m2 = 0.0
        for p in candidates:
            try:
                if os.path.isfile(p):
                    with open(p, 'r', encoding='utf-8') as f:
                        m = json.load(f)
                    pose = m.get('pose') or {}
                    metrics = m.get('metrics') or {}
                    if 'x_m' in m or 'robot_x_m' in metrics or 'x_m' in pose:
                        x_m = float(pose.get('x_m', metrics.get('robot_x_m', m.get('x_m', x_m))))
                        y_m = float(pose.get('y_m', metrics.get('robot_y_m', m.get('y_m', y_m))))
                        if 'heading_deg' in pose:
                            heading_deg = float(pose['heading_deg'])
                        elif 'robot_yaw_deg' in metrics:
                            heading_deg = float(metrics['robot_yaw_deg'])
                        elif 'yaw_deg' in m:
                            heading_deg = float(m['yaw_deg'])
                        elif 'yaw_rad' in m:
                            heading_deg = math.degrees(float(m['yaw_rad']))
                    if 'free_area_m2' in metrics:
                        free_area_m2 = float(metrics.get('free_area_m2', free_area_m2))
                    elif isinstance(m.get('grid'), list):
                        res_m = float(m.get('res', 0.05))
                        free_cnt = sum(1 for row in m['grid'] for v in row if v <= -0.22)
                        free_area_m2 = round(free_cnt * (res_m ** 2), 2)
            except Exception:
                pass
        return dict(
            x_m=round(x_m, 3),
            y_m=round(y_m, 3),
            heading_deg=round(heading_deg, 1),
            free_area_m2=round(free_area_m2, 2),
        )

    def update_mood(self, event_type, *, now_ts=None):
        """Update Toto's persistent mood state based on social/learning/idle events."""
        now_ts = float(now_ts if now_ts is not None else time.time())
        mood = self.data.setdefault('mood', dict(
            state='curious', energy=0.85, social_warmth=0.80,
            last_interaction_ts=now_ts, last_face_ts=0.0, last_cat_ts=0.0, interactions_count=0,
        ))
        idle_s = max(0.0, now_ts - float(mood.get('last_interaction_ts', now_ts)))
        energy = float(mood.get('energy', 0.85))
        warmth = float(mood.get('social_warmth', 0.80))

        if event_type == 'idle_tick':
            if idle_s >= 240.0:
                mood['state'] = 'sleepy'
                energy = max(0.45, energy - 0.02)
            elif idle_s >= 90.0:
                mood['state'] = 'curious'
            mood['energy'] = round(energy, 2)
            return dict(mood)

        mood['last_interaction_ts'] = round(now_ts, 2)
        mood['interactions_count'] = int(mood.get('interactions_count', 0)) + 1

        if event_type == 'face_seen':
            mood['last_face_ts'] = round(now_ts, 2)
            warmth = min(1.0, warmth + 0.08)
            energy = min(1.0, max(0.75, energy + 0.05))
            mood['state'] = 'happy' if warmth >= 0.82 else 'attentive'
        elif event_type == 'cat_play':
            mood['last_cat_ts'] = round(now_ts, 2)
            warmth = min(1.0, warmth + 0.09)
            energy = min(1.0, max(0.82, energy + 0.08))
            mood['state'] = 'playful'
        elif event_type == 'curious_scan':
            energy = min(1.0, max(0.72, energy + 0.03))
            mood['state'] = 'curious'
        elif event_type == 'praise':
            warmth = min(1.0, warmth + 0.12)
            energy = min(1.0, energy + 0.08)
            mood['state'] = 'proud'
        elif event_type in ('learned_place', 'learned_object', 'learned_fact'):
            energy = min(1.0, energy + 0.06)
            mood['state'] = 'proud'
        elif event_type == 'scene_scan':
            mood['state'] = 'curious'
        elif event_type == 'chat':
            warmth = min(1.0, warmth + 0.04)
            mood['state'] = 'playful' if warmth >= 0.85 else 'attentive'

        mood['energy'] = round(energy, 2)
        mood['social_warmth'] = round(warmth, 2)
        self.save()
        return dict(mood)

    def learn_cats(self, raw_names):
        """Store one or more cat names in self.data['cats']."""
        if isinstance(raw_names, str):
            parts = re.split(r'\s*(?:,|and|&)\s*', raw_names.strip())
        else:
            parts = list(raw_names or [])
        cats = []
        added = []
        for p in parts:
            clean = re.sub(r'[^a-zA-Z\s_-]+', '', str(p or '')).strip()
            clean = re.sub(r'^(?:named|called|is|are|the|my|our|a|an)\s+', '', clean, flags=re.I).strip().title()
            if 2 <= len(clean) <= 24 and clean not in cats:
                cats.append(clean)
                added.append(clean)
        if cats:
            self.data['cats'] = cats[:10]
            self.add_fact(f'The household cats include {", ".join(self.data["cats"])}', category='cats')
            self.update_mood('cat_play')
            self.save()
        return self.data.get('cats', [])

    def identify_cat(self, cat_info):
        """Match a detected cat's visual coat/size features to Mochi (small white) or Bonez (fat black & white)."""
        if not isinstance(cat_info, dict):
            return None
        profiles = self.data.get('cat_profiles') or {}
        cname = str(cat_info.get('color_name', '')).lower()
        white_frac = float(cat_info.get('white_frac', 0.0))
        dark_frac = float(cat_info.get('dark_frac', 0.0))
        # Bonez: fat black and white cat (bimodal black+white pixels or dark black / charcoal coat)
        if 'bonez' in profiles and (
            (dark_frac >= 0.18 and white_frac >= 0.10)
            or cname in ('dark black', 'charcoal gray', 'black and white')
        ):
            return dict(name='Bonez', description=profiles['bonez'].get('description', 'fat black and white cat'))
        # Mochi: small white cat (bright white or light gray coat / high white pixel fraction)
        if 'mochi' in profiles and (
            white_frac >= 0.35 or cname in ('bright white', 'light gray')
        ):
            return dict(name='Mochi', description=profiles['mochi'].get('description', 'small white cat'))
        return None

    def record_cat_sighting(self, cat_info):
        """Record a cat sighting with pose, distance, color, identified cat name (Mochi/Bonez), and method."""
        pose = self.current_pose()
        near = self.nearest_place(max_dist_m=3.5)
        info = dict(cat_info or {})
        matched = self.identify_cat(info)
        cat_name = matched['name'] if matched else info.get('cat_name')
        rec = dict(
            ts=round(time.time(), 2),
            x_m=pose['x_m'],
            y_m=pose['y_m'],
            heading_deg=pose['heading_deg'],
            place=near['name'] if near else None,
            cat_name=cat_name,
            dist_m=round(float(info.get('dist_m', 1.1)), 2),
            color_name=str(info.get('color_name', 'furry')),
            position=str(info.get('position', 'ahead')),
            method=str(info.get('method', 'cat_detector')),
        )
        sightings = self.data.setdefault('cat_sightings', [])
        sightings.append(rec)
        if len(sightings) > 25:
            del sightings[:-25]
        self.update_mood('cat_play')
        self.save()
        self._write_observation_feed(
            observed_entity=cat_name or 'unknown_cat',
            entity_type='cat',
            identity_status='coat_heuristic_candidate' if cat_name else 'unknown',
            confidence=0.78 if rec['method'] in ('cat_haar_ext', 'cat_haar') else 0.65,
            location=dict(
                place=rec['place'],
                x_m=rec['x_m'],
                y_m=rec['y_m'],
                heading_deg=rec['heading_deg'],
                dist_m=rec['dist_m'],
                position=rec['position'],
            ),
            observed_at=rec['ts'],
        )
        return rec

    def _write_observation_feed(self, *, observed_entity, entity_type, identity_status,
                                confidence, location, observed_at, ttl_s=180.0):
        """Write read-only AG03 observation receipt to latest-observations.json."""
        if not self.memory_path:
            return
        obs_path = os.path.join(os.path.dirname(self.memory_path), 'latest-observations.json')
        entry = dict(
            observed_entity=observed_entity,
            entity_type=entity_type,
            identity_status=identity_status,
            confidence=round(float(confidence), 2),
            location=location,
            observed_at=round(float(observed_at), 2),
            expires_at=round(float(observed_at) + float(ttl_s), 2),
        )
        feed = dict(schema='toto-observations-v1', updated_at=entry['observed_at'], latest=entry, by_type={})
        try:
            if os.path.isfile(obs_path):
                with open(obs_path, 'r', encoding='utf-8') as f:
                    prev = json.load(f)
                if isinstance(prev.get('by_type'), dict):
                    feed['by_type'] = dict(prev['by_type'])
        except Exception:
            pass
        feed['by_type'][entity_type] = entry
        if observed_entity not in ('unknown_cat', 'person'):
            feed['by_type'][observed_entity.lower()] = entry
        try:
            with open(obs_path, 'w', encoding='utf-8') as f:
                json.dump(feed, f, indent=2)
        except Exception:
            pass

    def describe_cat_sightings(self):
        """Return a natural, human-sounding update on Mochi and Bonez."""
        cats = self.data.get('cats') or []
        sightings = self.data.get('cat_sightings') or []
        cat_label = ' and '.join(cats[:2]) if cats else 'the cats'
        if not sightings:
            return (
                f"I haven't seen {cat_label} wander by yet today—they're probably curled up napping somewhere cozy. "
                f"I'll let you know as soon as one of them comes out!"
            )
        last = sightings[-1]
        ago_s = max(0.0, time.time() - float(last.get('ts', time.time())))
        if ago_s < 60:
            ago_str = 'just a moment ago'
        elif ago_s < 180:
            ago_str = 'a couple of minutes ago'
        else:
            ago_str = f'about {int(round(ago_s / 60.0))} minutes ago'
        place_str = f' over by the {last["place"]}' if last.get('place') else ' right around here'
        who_cat = last.get('cat_name') or f'one of the cats ({last.get("color_name", "furry")})'
        return (
            f'Oh yeah, I spotted {who_cat} {ago_str}{place_str}! '
            f'What have {cat_label} been up to today?'
        )

    def proactive_social_greeting(self, *, dist_m=None, tethered=False):
        """Generate a warm, human-like conversation starter when Toto spots the user."""
        owner = self.data.get('owner_name')
        who = f' {owner}' if owner else ''
        cats = self.data.get('cats') or []
        cat_phrase = f'{" and ".join(cats[:2])}' if cats else 'the cats'
        sightings = self.data.get('cat_sightings') or []
        count = int((self.data.get('mood') or {}).get('interactions_count', 0))
        templates = [
            f"Hey{who}! There you are. I was just hanging out watching for you and {cat_phrase}—how's your day going?",
            f"Oh hey{who}! Good to see you. What are you up to right now?",
            f"Hey there{who}! It's been pretty quiet in here with {cat_phrase}. How are things going with you?",
            f"Hi{who}! Taking a quick break, or are you in the middle of working on something?",
        ]
        if sightings and (time.time() - float(sightings[-1].get('ts', 0))) < 600:
            last_c = sightings[-1]
            c_who = last_c.get('cat_name') or 'one of the kitties'
            return (
                f"Hey{who}! I was just hanging out watching for {cat_phrase}—{c_who} came by a little while ago! "
                f"How's everything going with you?"
            )
        return templates[count % len(templates)]

    def describe_mood(self, *, tethered=False):
        """Return a natural, human-sounding reply about how Toto is feeling."""
        mood = self.update_mood('idle_tick')
        state = mood.get('state', 'curious')
        cats = list(self.data.get('cats') or [])
        cat_str = f'{" and ".join(cats[:2])}' if cats else 'the cats'
        if tethered:
            return (
                f"I'm feeling really good—pretty {state}, honestly! Just chilling here tethered by my dock, "
                f"hanging out with you and keeping an eye out for {cat_str}. How are you feeling?"
            )
        return (
            f"I'm feeling great—pretty {state} today! Just hanging out with you and keeping an eye out for {cat_str}. "
            f"How are you doing?"
        )

    def nearest_place(self, max_dist_m=3.5):
        """Return the closest learned room/landmark to Toto's current pose."""
        places = self.data.get('places') or {}
        if not places:
            return None
        pose = self.current_pose()
        best = None
        for name, info in places.items():
            dx = pose['x_m'] - float(info.get('x_m', 0.0))
            dy = pose['y_m'] - float(info.get('y_m', 0.0))
            dist = math.hypot(dx, dy)
            if dist <= max_dist_m and (best is None or dist < best[0]):
                best = (round(dist, 2), name, info)
        if best is None:
            return None
        return dict(name=best[1], distance_m=best[0], x_m=best[2]['x_m'], y_m=best[2]['y_m'])

    def add_fact(self, text, category='general'):
        clean = re.sub(r'\s+', ' ', (text or '').strip()).strip('.!? ')
        if not clean or len(clean) < 3 or len(clean) > 280:
            return None
        facts = self.data.setdefault('facts', [])
        for existing in facts:
            if existing.get('text', '').lower() == clean.lower():
                existing['updated_at'] = round(time.time(), 3)
                existing['hits'] = int(existing.get('hits', 1)) + 1
                self.save()
                return existing
        rec = dict(
            id=uuid.uuid4().hex[:12],
            text=clean,
            category=category,
            created_at=round(time.time(), 3),
            updated_at=round(time.time(), 3),
            hits=1,
        )
        facts.append(rec)
        if len(facts) > self.MAX_FACTS:
            facts.pop(0)
        self.save()
        return rec

    def _sync_place_to_map(self, clean_name, x_m, y_m, heading_deg):
        if self.map_path and os.path.isfile(self.map_path):
            try:
                with open(self.map_path, 'r', encoding='utf-8') as mf:
                    mstate = json.load(mf)
                np_map = mstate.setdefault('named_places', {})
                np_map[clean_name] = dict(
                    label=clean_name,
                    x_m=round(float(x_m), 3),
                    y_m=round(float(y_m), 3),
                    yaw_deg=round(float(heading_deg), 1),
                )
                with open(self.map_path, 'w', encoding='utf-8') as wf:
                    json.dump(mstate, wf)
            except Exception:
                pass

    def tag_current_place(self, place_name):
        clean = re.sub(r'[^a-z0-9\s_-]+', '', (place_name or '').lower()).strip()
        clean = re.sub(r'^(?:the|my|our|a|an)\s+', '', clean).strip()
        if not clean or len(clean) < 2 or len(clean) > 40:
            return None
        pose = self.current_pose()
        places = self.data.setdefault('places', {})
        prev = places.get(clean) or {}
        places[clean] = dict(
            label=clean,
            x_m=pose['x_m'],
            y_m=pose['y_m'],
            heading_deg=pose['heading_deg'],
            updated_at=round(time.time(), 3),
            visits=int(prev.get('visits', 0)) + 1,
        )
        self.add_fact(f'Location "{clean}" is at map coordinates ({pose["x_m"]:+.2f}m, {pose["y_m"]:+.2f}m)', category='spatial')
        self.update_mood('learned_place')
        self.save()
        self._sync_place_to_map(clean, pose['x_m'], pose['y_m'], pose['heading_deg'])
        return dict(place=clean, **places[clean])

    def tag_place_by_bearing(self, place_name, relative_bearing, distance_m=None):
        """Pin a room/place relative to Toto's current pose while tethered (e.g. 'left', 'ahead', 'behind', '+90')."""
        clean = re.sub(r'[^a-z0-9\s_-]+', '', (place_name or '').lower()).strip()
        clean = re.sub(r'^(?:the|my|our|a|an)\s+', '', clean).strip()
        if not clean or len(clean) < 2 or len(clean) > 40:
            return None
        dir_map = {
            'ahead': 0.0,
            'straight ahead': 0.0,
            'in front': 0.0,
            'in front of you': 0.0,
            'forward': 0.0,
            'front left': 45.0,
            'ahead left': 45.0,
            'left': 90.0,
            'to your left': 90.0,
            'on your left': 90.0,
            'back left': 135.0,
            'behind left': 135.0,
            'front right': -45.0,
            'ahead right': -45.0,
            'right': -90.0,
            'to your right': -90.0,
            'on your right': -90.0,
            'back right': -135.0,
            'behind right': -135.0,
            'behind': 180.0,
            'behind you': 180.0,
            'in back': 180.0,
            'back': 180.0,
        }
        if isinstance(relative_bearing, (int, float)):
            rel_deg = float(relative_bearing)
            dir_label = f'{rel_deg:+.0f} degrees'
        else:
            b_norm = re.sub(r'\s+', ' ', str(relative_bearing or '').lower()).strip()
            rel_deg = dir_map.get(b_norm, 0.0)
            dir_label = b_norm or 'ahead'

        pose = self.current_pose()
        world_yaw_deg = pose['heading_deg'] + rel_deg
        world_yaw_rad = math.radians(world_yaw_deg)
        req_dist = float(distance_m) if distance_m is not None else 2.60
        req_dist = max(0.60, min(6.50, req_dist))

        best_x = round(pose['x_m'] + req_dist * math.cos(world_yaw_rad), 3)
        best_y = round(pose['y_m'] + req_dist * math.sin(world_yaw_rad), 3)

        # If persistent house map grid is available, snap along the ray to the furthest verified free cell before a wall
        if self.map_path and os.path.isfile(self.map_path):
            try:
                with open(self.map_path, 'r', encoding='utf-8') as mf:
                    mstate = json.load(mf)
                grid = mstate.get('grid')
                size = int(mstate.get('size', 340))
                res = float(mstate.get('res', 0.05))
                half = size // 2
                if isinstance(grid, list) and len(grid) == size:
                    last_free = None
                    steps = int(req_dist / res)
                    for s_i in range(4, steps + 1):
                        d_m = s_i * res
                        wx = pose['x_m'] + d_m * math.cos(world_yaw_rad)
                        wy = pose['y_m'] + d_m * math.sin(world_yaw_rad)
                        cx = int(round(wx / res)) + half
                        cy = int(round(wy / res)) + half
                        if not (1 <= cx < size - 1 and 1 <= cy < size - 1):
                            break
                        val = float(grid[cy][cx])
                        if val >= 0.45:
                            # Hit an obstacle wall along this bearing; stop 0.30 m before it
                            break
                        if val <= 0.10:
                            last_free = (round(wx, 3), round(wy, 3))
                    if last_free is not None:
                        best_x, best_y = last_free
            except Exception:
                pass

        places = self.data.setdefault('places', {})
        prev = places.get(clean) or {}
        places[clean] = dict(
            label=clean,
            x_m=best_x,
            y_m=best_y,
            heading_deg=round(((world_yaw_deg + 180.0) % 360.0) - 180.0, 1),
            source='bearing_tag',
            bearing_label=dir_label,
            updated_at=round(time.time(), 3),
            visits=int(prev.get('visits', 0)),
        )
        self.add_fact(
            f'Location "{clean}" is pinned {dir_label} at map coordinates ({best_x:+.2f}m, {best_y:+.2f}m)',
            category='spatial',
        )
        self.update_mood('learned_place')
        self.save()
        self._sync_place_to_map(clean, best_x, best_y, places[clean]['heading_deg'])
        return dict(place=clean, **places[clean])

    def learn_visual_object(self, object_name, scene_features):
        """Remember a visual object from RGB-D scene features (color_name, rgb_mean, dist_m, neck_deg)."""
        clean = re.sub(r'[^a-z0-9\s_-]+', '', (object_name or '').lower()).strip()
        clean = re.sub(r'^(?:the|my|our|a|an|this)\s+', '', clean).strip()
        if not clean or len(clean) < 2 or len(clean) > 40:
            return None
        feat = dict(scene_features or {})
        color_name = str(feat.get('color_name') or 'colored')
        rgb_mean = list(feat.get('rgb_mean') or [128, 128, 128])[:3]
        dist_m = round(float(feat.get('dist_m') or 0.85), 2)
        pose = self.current_pose()
        objs = self.data.setdefault('objects', {})
        objs[clean] = dict(
            label=clean,
            color_name=color_name,
            rgb_mean=rgb_mean,
            dist_m=dist_m,
            x_m=pose['x_m'],
            y_m=pose['y_m'],
            updated_at=round(time.time(), 3),
        )
        self.add_fact(f'Visual object "{clean}" is {color_name} (seen at {dist_m:.2f}m)', category='visual_object')
        self.update_mood('learned_object')
        self.save()
        return dict(object=clean, **objs[clean])

    def match_visual_object(self, scene_features, max_rgb_dist=58.0):
        """Match live foreground RGB-D features against learned visual objects."""
        objs = self.data.get('objects') or {}
        if not objs or not isinstance(scene_features, dict):
            return None
        rgb = scene_features.get('rgb_mean')
        if not isinstance(rgb, (list, tuple)) or len(rgb) < 3:
            return None
        best = None
        for name, info in objs.items():
            ref = info.get('rgb_mean') or [128, 128, 128]
            d_rgb = math.sqrt(sum((float(rgb[i]) - float(ref[i])) ** 2 for i in range(3)))
            if info.get('color_name') == scene_features.get('color_name'):
                d_rgb *= 0.75
            if d_rgb <= max_rgb_dist and (best is None or d_rgb < best[0]):
                best = (round(d_rgb, 1), name, info)
        if best is None:
            return None
        return dict(rgb_distance=best[0], **best[2])

    def resolve_place_goal(self, transcript):
        """Parse 'go to the <place>' / 'head to <place>' and resolve coordinates from learned places."""
        raw = (transcript or '').strip().lower()
        norm = re.sub(r'[^a-z0-9\s]+', ' ', raw).strip()
        norm = re.sub(r'\s+', ' ', norm)
        norm = re.sub(r'^(?:hey\s+|hi\s+|okay\s+|ok\s+)?(?:toto|todo|to\s+to)\s*', '', norm).strip()
        m = re.search(
            r'\b(?:go|head|drive|navigate|walk|return|come|take\s+me)\s+(?:back\s+|over\s+)?(?:to|into|toward|towards)\s+(?:the\s+|my\s+|our\s+|your\s+)?([a-z][a-z0-9\s]{1,28})$',
            norm,
        )
        if not m:
            return None
        target = m.group(1).strip()
        target = re.sub(r'\s+(?:now|please|right\s+now|toto)$', '', target).strip()
        if target in ('me', 'here', 'left', 'right', 'forward', 'back', 'sleep', 'bed'):
            return None
        if target in ('dock', 'charging dock', 'charger', 'home base', 'home'):
            dp = dict(x_m=0.0, y_m=0.0, yaw_deg=0.0)
            if self.map_path and os.path.isfile(self.map_path):
                try:
                    with open(self.map_path, 'r', encoding='utf-8') as mf:
                        mstate = json.load(mf)
                    if isinstance(mstate.get('dock_pose'), dict):
                        dp = mstate['dock_pose']
                except Exception:
                    pass
            return dict(
                found=True,
                is_dock=True,
                place='dock',
                label='dock',
                x_m=float(dp.get('x_m', 0.0)),
                y_m=float(dp.get('y_m', 0.0)),
                heading_deg=float(dp.get('yaw_deg', 0.0)),
            )

        places = dict(self.data.get('places') or {})
        if self.map_path and os.path.isfile(self.map_path):
            try:
                with open(self.map_path, 'r', encoding='utf-8') as mf:
                    mstate = json.load(mf)
                for k, v in (mstate.get('named_places') or {}).items():
                    if k not in places and isinstance(v, dict):
                        places[k] = v
            except Exception:
                pass

        for k, info in places.items():
            k_low = k.lower().strip()
            if k_low == target or k_low in target or target in k_low:
                return dict(
                    found=True,
                    is_dock=(k_low == 'dock'),
                    place=k_low,
                    label=str(info.get('label', k_low)),
                    x_m=float(info.get('x_m', 0.0)),
                    y_m=float(info.get('y_m', 0.0)),
                    heading_deg=float(info.get('heading_deg', info.get('yaw_deg', 0.0))),
                )
        return dict(
            found=False,
            is_dock=False,
            requested_place=target,
            known_places=sorted(places.keys()),
        )

    def learn_alias(self, phrase, target_command):
        clean_p = re.sub(r'[^a-z0-9\s]+', ' ', (phrase or '').lower()).strip()
        clean_p = re.sub(r'\s+', ' ', clean_p)
        if not clean_p or len(clean_p) < 2 or len(clean_p) > 60:
            return None
        self.data.setdefault('aliases', {})[clean_p] = target_command
        self.add_fact(f'Voice alias "{clean_p}" triggers command "{target_command}"', category='alias')
        self.save()
        return dict(phrase=clean_p, command=target_command)

    def match_alias(self, normalized_text):
        norm = (normalized_text or '').strip().lower()
        if not norm:
            return None
        for phrase, cmd in (self.data.get('aliases') or {}).items():
            if re.search(r'\b' + re.escape(phrase) + r'\b', norm):
                return cmd
        return None

    def record_face_lock(self, *, neck_deg, centered_yaw_deg=0.0, scan_steps=0, face_box=None):
        """Update learned visual gaze priors whenever Toto locks onto a face."""
        priors = self.data.setdefault('priors', {})
        old_neck = float(priors.get('preferred_face_neck_deg', 18.0))
        # Exponential moving average toward the successful neck angle
        new_neck = round(max(0.0, min(30.0, 0.65 * old_neck + 0.35 * float(neck_deg))), 1)
        priors['preferred_face_neck_deg'] = new_neck
        if abs(centered_yaw_deg) >= 3.5:
            priors['preferred_face_turn_dir'] = 1 if centered_yaw_deg > 0 else -1
        pose = self.current_pose()
        sightings = priors.setdefault('face_sightings', [])
        sightings.append(dict(
            ts=round(time.time(), 2),
            x_m=pose['x_m'],
            y_m=pose['y_m'],
            heading_deg=pose['heading_deg'],
            neck_deg=round(float(neck_deg), 1),
            scan_steps=int(scan_steps),
            face_box=face_box,
        ))
        if len(sightings) > 25:
            del sightings[:-25]
        self.save()
        near = self.nearest_place(max_dist_m=3.5)
        self._write_observation_feed(
            observed_entity=self.data.get('owner_name') or 'person',
            entity_type='person',
            identity_status='unconfirmed_face_detection',
            confidence=0.82,
            location=dict(
                place=near['name'] if near else None,
                x_m=pose['x_m'],
                y_m=pose['y_m'],
                heading_deg=pose['heading_deg'],
                neck_deg=round(float(neck_deg), 1),
            ),
            observed_at=round(time.time(), 2),
        )
        return dict(preferred_face_neck_deg=new_neck, sightings_count=len(sightings))

    def adjust_neck_prior(self, delta_deg):
        priors = self.data.setdefault('priors', {})
        cur = float(priors.get('preferred_face_neck_deg', 18.0))
        updated = round(max(-10.0, min(30.0, cur + float(delta_deg))), 1)
        priors['preferred_face_neck_deg'] = updated
        self.save()
        return updated

    def record_episode(self, *, transcript, command, action_result=None, chat_reply=None):
        pose = self.current_pose()
        near = self.nearest_place()
        ep = dict(
            ts=round(time.time(), 2),
            transcript=(transcript or '')[:200],
            command=command,
            pose=pose,
            place=near['name'] if near else None,
            action_executed=(action_result or {}).get('executed') if isinstance(action_result, dict) else None,
            chat_reply=(chat_reply or '')[:200] if chat_reply else None,
        )
        eps = self.data.setdefault('episodes', [])
        eps.append(ep)
        if len(eps) > self.MAX_EPISODES:
            del eps[:-self.MAX_EPISODES]
        self.save()
        return ep

    def recent_chat_history(self, max_turns=6):
        """Reconstruct recent user/assistant conversation turns across restarts."""
        history = []
        for ep in (self.data.get('episodes') or [])[-20:]:
            t = (ep.get('transcript') or '').strip()
            r = (ep.get('chat_reply') or '').strip()
            if t and r:
                history.append({'role': 'user', 'content': t})
                history.append({'role': 'assistant', 'content': r})
        return history[-max_turns:]

    def observe_utterance(self, transcript, *, last_command=None, last_transcript=None,
                          scene_features=None, tethered=False):
        """Inspect a user utterance for self-learning triggers (facts, places, bearings, objects, mood, aliases, feedback).

        Returns None if no special learning action should preempt normal handling,
        or a dict(kind, reply, ...) when Toto learned something directly.
        """
        raw = (transcript or '').strip()
        norm = re.sub(r'[^a-z0-9\s\'.]+', ' ', raw.lower()).strip()
        norm = re.sub(r'\s+', ' ', norm)
        norm_no_wake = re.sub(
            r'^(?:hey\s+|hi\s+|yo\s+|hello\s+|sup\s+|what\'?s\s+up\s+|whats\s+up\s+|wassup\s+|okay\s+|ok\s+)?(?:toto|todo|to\s+to)\s*',
            '',
            norm,
        ).strip()
        if not norm_no_wake:
            return None

        # 1. Explicit name introduction: "my name is X" / "call me X"
        m_name = re.search(r'\b(?:my\s+name\s+is|call\s+me)\s+([a-z][a-z\s]{1,28})$', norm_no_wake)
        if m_name:
            name_val = m_name.group(1).strip().title()
            self.data['owner_name'] = name_val
            self.add_fact(f'The user\'s name is {name_val}', category='identity')
            self.update_mood('face_seen')
            self.save()
            return dict(
                kind='learned_name',
                owner_name=name_val,
                reply=f'Got it, {name_val}! I will remember your name.',
            )

        # 1b. Cat name teaching: "my cat's name is Mochi" / "our cats are Luna and Simba" / "the cats are named X and Y"
        m_cats = re.search(
            r'\b(?:my|our|the)\s+cats?(?:\'\s*s)?\s+(?:names?\s+(?:is|are)|(?:is|are)\s+(?:named|called)|(?:is|are))\s+([a-z][a-z\s,&]{1,42})$',
            norm_no_wake,
        )
        if m_cats:
            raw_cat_str = m_cats.group(1).strip()
            # Avoid matching generic adjectives like "my cat is cute" or "the cats are sleeping"
            non_names = {'cute', 'sleeping', 'hungry', 'playing', 'outside', 'inside', 'here', 'there', 'gone', 'nice', 'good', 'funny', 'curious'}
            tokens_c = {w.lower() for w in re.findall(r'[a-z]+', raw_cat_str) if w.lower() not in ('and', 'named', 'called')}
            if tokens_c and not (tokens_c <= non_names):
                learned_cats = self.learn_cats(raw_cat_str)
                if learned_cats:
                    return dict(
                        kind='learned_cats',
                        cats=learned_cats,
                        reply=f'I love cats! I will remember {" and ".join(learned_cats)} and watch out to play with them.',
                    )

        # 1c. Cat sighting status query: "have you seen the cats" / "when did you last see a cat"
        if re.search(r'\b(?:have\s+you\s+seen\s+(?:the\s+|my\s+|our\s+|any\s+)?cats?|when\s+did\s+you\s+(?:last\s+)?see\s+(?:a\s+|the\s+)?cat|what\s+are\s+the\s+cats\s+doing)\b', norm_no_wake):
            return dict(
                kind='query_cats',
                cats=self.data.get('cats'),
                cat_sightings=self.data.get('cat_sightings'),
                reply=self.describe_cat_sightings(),
            )

        # 2a. Directional room/place bearing tagging (ideal while tethered!):
        #     "the kitchen is to your left" / "the bedroom is 3 meters behind you" / "the bathroom is straight ahead"
        m_bearing = re.search(
            r'^(?:(?:pin|mark|tag|remember)\s+)?(?:the\s+|my\s+|our\s+)?'
            r'(kitchen|bedroom|bathroom|living\s+room|hallway|office|dining\s+room|entryway|foyer|pantry|laundry\s+room|closet|patio|garage|guest\s+room|desk|couch)'
            r'\s+(?:is\s+|lies\s+)?(?:about\s+|around\s+)?'
            r'(?:(\d+(?:\.\d+)?)\s*(?:meters?|m)\s+)?'
            r'(?:over\s+)?(straight\s+ahead|ahead\s+left|ahead\s+right|front\s+left|front\s+right|back\s+left|back\s+right|'
            r'in\s+front\s+of\s+you|in\s+front|ahead|forward|to\s+your\s+left|on\s+your\s+left|left|'
            r'to\s+your\s+right|on\s+your\s+right|right|behind\s+you|behind\s+left|behind\s+right|behind|in\s+back|back)$',
            norm_no_wake,
        )
        if m_bearing:
            p_name = m_bearing.group(1).strip()
            dist_str = m_bearing.group(2)
            b_dir = m_bearing.group(3).strip()
            dist_val = float(dist_str) if dist_str else None
            p_info = self.tag_place_by_bearing(p_name, b_dir, distance_m=dist_val)
            if p_info:
                return dict(
                    kind='learned_place_bearing',
                    place=p_info,
                    reply=(
                        f'I have pinned the {p_info["place"]} {p_info["bearing_label"]} '
                        f'at map coordinates ({p_info["x_m"]:+.1f}, {p_info["y_m"]:+.1f}) meters!'
                    ),
                )

        # 2b. Visual object teaching:
        #     "this object is my coffee mug" / "remember this object as my water bottle" / "this thing in front of you is a remote"
        m_obj = (
            re.search(
                r'^(?:this\s+(?:object|item|thing)(?:\s+in\s+front\s+of\s+you)?\s+is|'
                r'(?:remember|save|learn)\s+this\s+(?:object|item|thing)?\s*as)\s+'
                r'(?:the\s+|my\s+|our\s+|a\s+|an\s+)?([a-z][a-z0-9\s_-]{1,30})$',
                norm_no_wake,
            )
            or re.search(
                r'^in\s+front\s+of\s+you\s+is\s+(?:the\s+|my\s+|a\s+|an\s+)?([a-z][a-z0-9\s_-]{1,30})$',
                norm_no_wake,
            )
        )
        if m_obj:
            obj_name = m_obj.group(1).strip()
            if scene_features is not None:
                obj_info = self.learn_visual_object(obj_name, scene_features)
                if obj_info:
                    return dict(
                        kind='learned_object',
                        object=obj_info,
                        reply=(
                            f'I see it! I have learned your {obj_info["object"]} '
                            f'({obj_info["color_name"]}, {obj_info["dist_m"]:.2f} meters in front of me).'
                        ),
                    )
            return dict(
                kind='teach_visual_object',
                object_name=obj_name,
                reply=f'Let me look at your {obj_name} and memorize its color and distance.',
            )

        # 2c. Spatial room/landmark tagging at current pose: "this is the kitchen" / "we are in the living room"
        m_place = (
            re.search(r'\b(?:this\s+(?:room|place|spot|area)\s+is|we\s+are\s+in|you\s+are\s+in|(?:remember|mark|save|tag)\s+this\s+(?:spot\s+|place\s+|room\s+)?as)\s+(?:the\s+|my\s+|our\s+)?([a-z][a-z0-9\s]{1,25})$', norm_no_wake)
            or re.search(r'^this\s+is\s+(?:the\s+|my\s+|our\s+)([a-z][a-z0-9\s]{1,22}\s+(?:room|kitchen|office|desk|hallway|bedroom|couch|sofa|table|corner|den|studio|garage|patio|closet|pantry))$', norm_no_wake)
            or re.search(r'^this\s+is\s+(?:the\s+|my\s+|our\s+)(kitchen|living\s+room|bedroom|office|hallway|dining\s+room|bathroom|entryway|foyer|couch|desk|workbench|pantry|laundry\s+room|guest\s+room)$', norm_no_wake)
        )
        if m_place and m_place.group(1).strip() not in ('dock', 'charging dock', 'charger', 'home base'):
            place_info = self.tag_current_place(m_place.group(1))
            if place_info:
                return dict(
                    kind='learned_place',
                    place=place_info,
                    reply=f'I have mapped this spot as the {place_info["place"]} at ({place_info["x_m"]:+.1f}, {place_info["y_m"]:+.1f}) meters.',
                )

        # 3a. Mood & personality status query: "how are you feeling" / "what is your mood"
        if re.search(r'\b(?:how\s+are\s+you\s+feeling|what\s+is\s+your\s+mood|how\s+do\s+you\s+feel)\b', norm_no_wake):
            return dict(
                kind='query_mood',
                mood=self.data.get('mood'),
                reply=self.describe_mood(tethered=tethered),
            )

        # 3b. Query current room/location: "where are you" / "what room are you in"
        if re.search(r'\b(?:what\s+room\s+are\s+you\s+in|where\s+are\s+you(?:\s+right\s+now)?|which\s+room\s+is\s+this)\b', norm_no_wake):
            pose = self.current_pose()
            near = self.nearest_place(max_dist_m=4.0)
            if near:
                return dict(
                    kind='query_place',
                    place=near,
                    pose=pose,
                    reply=(f'I am near the {near["name"]} ({near["distance_m"]:.1f} meters away), '
                           f'at map coordinates ({pose["x_m"]:+.1f}, {pose["y_m"]:+.1f}) meters with {pose["free_area_m2"]:.0f} square meters mapped.'),
                )
            return dict(
                kind='query_place',
                place=None,
                pose=pose,
                reply=(f'I am at map coordinates ({pose["x_m"]:+.1f}, {pose["y_m"]:+.1f}) meters '
                       f'across {pose["free_area_m2"]:.0f} square meters mapped. Tell me "this is the living room" or "the kitchen is to your left" to teach me a room!'),
            )

        # 4. Explicit fact learning: "remember that ..." / "remember ..." / "keep in mind ..."
        m_rem = re.search(r'^(?:please\s+)?(?:remember\s+that|remember|keep\s+in\s+mind\s+that|learn\s+that)\s+(.{4,220})$', norm_no_wake)
        if m_rem:
            fact_text = m_rem.group(1).strip()
            rec = self.add_fact(fact_text, category='user_taught')
            self.update_mood('learned_fact')
            if rec:
                return dict(
                    kind='learned_fact',
                    fact=rec,
                    reply=f'I will remember that: {rec["text"]}.',
                )

        # 5. Implicit preference / personal fact extraction (stored silently so LLM can use it, or acknowledged)
        m_pref = re.search(r'\b(i\s+(?:really\s+)?(?:like|love|prefer|hate|work\s+on|live\s+in)\s+.{3,120}|my\s+favorite\s+.{3,120})$', norm_no_wake)
        if m_pref:
            self.add_fact(m_pref.group(1).strip(), category='preference')

        # 6. Query learned memory: "what have you learned" / "what do you remember" / "what do you know about me"
        if re.search(r'\b(?:what\s+have\s+you\s+learned|what\s+do\s+you\s+(?:remember|know\s+about\s+me)|show\s+your\s+memories)\b', norm_no_wake):
            facts = [f['text'] for f in (self.data.get('facts') or [])[-4:]]
            places = list((self.data.get('places') or {}).keys())
            objects = list((self.data.get('objects') or {}).keys())
            cats = list(self.data.get('cats') or [])
            pose = self.current_pose()
            parts = []
            if self.data.get('owner_name'):
                parts.append(f'Your name is {self.data["owner_name"]}')
            if cats:
                parts.append(f'your cats are {", ".join(cats)}')
            if places:
                parts.append(f'I know {len(places)} places ({", ".join(sorted(places)[:6])})')
            if objects:
                parts.append(f'I recognize {len(objects)} visual objects ({", ".join(sorted(objects)[:4])})')
            if facts:
                parts.append('I remember: ' + '; '.join(facts[-3:]))
            parts.append(f'my preferred gaze angle for your face is {self.data["priors"]["preferred_face_neck_deg"]:.0f} degrees, and I have mapped {pose["free_area_m2"]:.0f} square meters of the house')
            return dict(
                kind='query_memory',
                reply='. '.join(parts) + '.',
            )

        # 7. Gaze / neck pitch reinforcement: "look higher" / "look a bit higher" / "look lower"
        if re.search(r'\blook\s+(?:a\s+little\s+|a\s+bit\s+|slightly\s+)?higher\b', norm_no_wake):
            new_deg = self.adjust_neck_prior(5.0)
            return dict(
                kind='adjust_gaze_pitch',
                target_deg=new_deg,
                reply=f'Got it, adjusting my learned face-gaze height up to {new_deg:.0f} degrees.',
            )
        if re.search(r'\blook\s+(?:a\s+little\s+|a\s+bit\s+|slightly\s+)?lower\b', norm_no_wake):
            new_deg = self.adjust_neck_prior(-5.0)
            return dict(
                kind='adjust_gaze_pitch',
                target_deg=new_deg,
                reply=f'Got it, adjusting my learned face-gaze height down to {new_deg:.0f} degrees.',
            )

        # 8. Voice alias learning: "when I say <phrase> do/go/run <command>"
        m_alias = re.search(
            r'^when\s+i\s+say\s+([a-z0-9\s]{2,35}?)\s+(?:please\s+|you\s+should\s+|do\s+|go\s+|run\s+)?'
            r'(look\s+at\s+me|find\s+me|talk\s+to\s+me|play\s+with\s+the\s+cats|explore|come\s+here|come\s+over|back\s+up|turn\s+left|turn\s+right|turn\s+around|look\s+up|look\s+down|stop|be\s+quiet|battery|what\s+do\s+you\s+see)$',
            norm_no_wake,
        )
        if m_alias:
            phrase_raw = m_alias.group(1).strip()
            target_raw = m_alias.group(2).strip()
            cmd_map = {
                'look at me': 'find_face',
                'find me': 'find_face',
                'talk to me': 'talk_to_me',
                'play with the cats': 'play_with_cats',
                'explore': 'explore',
                'come here': 'come_over',
                'come over': 'come_over',
                'back up': 'back_up',
                'turn left': 'turn_left',
                'turn right': 'turn_right',
                'turn around': 'turn_around',
                'look up': 'look_up',
                'look down': 'look_down',
                'stop': 'stop',
                'be quiet': 'quiet',
                'battery': 'battery',
                'what do you see': 'describe_scene',
            }
            mapped_cmd = cmd_map.get(target_raw)
            if mapped_cmd:
                al = self.learn_alias(phrase_raw, mapped_cmd)
                if al:
                    return dict(
                        kind='learned_alias',
                        alias=al,
                        reply=f'Got it! Whenever you say {al["phrase"]}, I will run {target_raw}.',
                    )

        # 9. Positive reinforcement on recent behavior
        if re.fullmatch(r'(?:good\s+(?:job|boy|robot|work)|well\s+done|perfect|awesome|thank\s+you\s+toto|thanks\s+toto|that\s+was\s+(?:great|perfect|good))', norm_no_wake):
            priors = self.data.setdefault('priors', {})
            priors['positive_feedback_count'] = int(priors.get('positive_feedback_count', 0)) + 1
            self.update_mood('praise')
            self.save()
            return dict(
                kind='positive_reinforcement',
                positive_count=priors['positive_feedback_count'],
                reply='Thank you! I am feeling proud and have noted that worked well.',
            )

        return None

    def record_self_check(self, report):
        """Record a hardware/software self-diagnostic & auto-repair report into persistent memory."""
        if not isinstance(report, dict):
            return None
        entry = dict(
            ts=round(time.time(), 2),
            all_ok=bool(report.get('all_ok', False)),
            repaired=bool(report.get('repaired', False)),
            issues=list(report.get('issues') or []),
            repaired_actions=list(report.get('repaired_actions') or []),
            summary=str(report.get('summary') or '')[:300],
        )
        checks = list(self.data.get('self_checks') or [])
        checks.append(entry)
        self.data['self_checks'] = checks[-20:]
        self.save()
        return entry

    def build_history_with_learned_context(self, question, chat_history, *, tethered=False):
        """Return up to 6 history turns, prepending learned facts, mood, & spatial context for the LLM."""
        base_hist = list(chat_history or [])[-4:]
        q_tokens = _tokens(question or '')
        facts = self.data.get('facts') or []
        scored = []
        for idx, f in enumerate(facts):
            ftext = f.get('text', '')
            overlap = len(q_tokens & _tokens(ftext))
            scored.append((overlap, idx, ftext))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        top_facts = [t[2] for t in scored[:3] if t[0] > 0]
        if not top_facts and facts:
            top_facts = [f['text'] for f in facts[-2:]]

        ctx_bits = []
        if self.data.get('owner_name'):
            ctx_bits.append(f'My name is {self.data["owner_name"]}.')
        cats = list(self.data.get('cats') or [])
        if cats:
            ctx_bits.append(f'Household cats: {", ".join(cats)}.')
        mood_st = (self.data.get('mood') or {}).get('state', 'curious')
        ctx_bits.append(f'Your current mood is {mood_st}{" (tethered mode, wheels locked)" if tethered else ""}.')
        near = self.nearest_place(max_dist_m=4.0)
        if near:
            ctx_bits.append(f'We are near the {near["name"]}.')
        places = list((self.data.get('places') or {}).keys())
        if places:
            ctx_bits.append(f'Known rooms: {", ".join(sorted(places)[:6])}.')
        checks = list(self.data.get('self_checks') or [])
        if checks:
            last_c = checks[-1]
            ctx_bits.append(f'Latest self-check: {"all 8 subsystems healthy" if last_c.get("all_ok") else last_c.get("summary", "issues detected")}.')
        if top_facts:
            ctx_bits.append('Notes: ' + '; '.join(top_facts) + '.')
        if not ctx_bits:
            return list(chat_history or [])[-6:]
        ctx_line = ' '.join(ctx_bits)[:550]
        return [
            {'role': 'user', 'content': ctx_line},
            {'role': 'assistant', 'content': 'Noted.'},
        ] + base_hist


