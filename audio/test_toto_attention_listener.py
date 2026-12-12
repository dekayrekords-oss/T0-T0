#!/usr/bin/env python3
import json
import math
import os
import tempfile
import unittest

from toto_attention_listener import (
    CatPlayDetector,
    analyze_live_scene,
    classify_rgb_color,
    parse_wake_and_command,
    plan_tethered_dry_run,
    servo_cat_play_in_place,
    servo_face_gaze_in_place,
    set_tether_state,
)
from toto_self_learner import TotoSelfLearner


class _FakeGazeDetector:
    def detect_looking_face(self, rgb_bytes, allow_profile=True, allow_skin_fallback=True):
        return dict(
            looking=True,
            faces_count=1,
            method='frontal_haar',
            best_face=dict(x=160, y=100, w=80, h=80, center_x=0.312, center_y=0.292),
            eyes_detected=2,
        )


class TotoAttentionListenerTests(unittest.TestCase):
    def test_wake_word_detection_variants(self):
        for phrase in ('Hey Toto!', 'toto', 'Hi Todo', 'To to', 'Total', 'hi toto', "what's up toto", 'whats up toto', 'yo toto'):
            res = parse_wake_and_command(phrase)
            self.assertTrue(res['wake_detected'], phrase)

    def test_greeting_wake_prefix_preserves_inline_question(self):
        parsed = parse_wake_and_command('Hey Toto, what is your name?')
        self.assertTrue(parsed['wake_word_matched'])
        self.assertIsNone(parsed['command'])
        self.assertEqual(parsed['query_text'], 'what is your name')

        follow_up = parse_wake_and_command('Who trapped you?', awake=True)
        self.assertIsNone(follow_up['command'])
        self.assertEqual(follow_up['query_text'], 'Who trapped you?')

    def test_command_extraction(self):
        self.assertEqual(parse_wake_and_command('Toto come over here')['command'], 'come_over')
        self.assertEqual(parse_wake_and_command('Come to me')['command'], 'come_over')
        self.assertEqual(parse_wake_and_command('Say hi to the kitty')['command'], 'hello')
        self.assertEqual(parse_wake_and_command('hi toto')['command'], 'hello')
        self.assertEqual(parse_wake_and_command('whats up toto')['command'], 'hello')
        self.assertEqual(parse_wake_and_command("what's up toto")['command'], 'hello')
        self.assertEqual(parse_wake_and_command('yo toto')['command'], 'hello')
        self.assertEqual(parse_wake_and_command('Toto look down')['command'], 'look_down')
        self.assertEqual(parse_wake_and_command('Toto stop moving now')['command'], 'stop')
        self.assertEqual(parse_wake_and_command('Toto what do you see')['command'], 'describe_scene')
        self.assertEqual(parse_wake_and_command('How far away am I')['command'], 'describe_scene')
        self.assertEqual(parse_wake_and_command('Toto play with the cats')['command'], 'play_with_cats')
        self.assertEqual(parse_wake_and_command('Look for the cats')['command'], 'play_with_cats')
        self.assertEqual(parse_wake_and_command('Look for me and talk to me')['command'], 'talk_to_me')
        self.assertEqual(parse_wake_and_command('Toto be curious')['command'], 'be_curious')

    def test_bare_attention_controls_do_not_match_conversational_phrases(self):
        for phrase in (
            "It's not enough. You said the agency.",
            "That's big enough.",
        ):
            parsed = parse_wake_and_command(phrase, awake=True)
            self.assertIsNone(parsed['command'], phrase)

        for phrase, command in (
            ('enough', 'quiet'),
            ("that's enough", 'quiet'),
            ('please enough', 'quiet'),
            ('Toto enough', 'quiet'),
            ('Hey Toto please wait', 'stop'),
            ('Toto stay please', 'stop'),
            ('Toto, wait there', 'stop'),
            ('Wait there', 'stop'),
            ('Stay here', 'stop'),
            ('Hey Todo, wait', 'stop'),
            ('Hey Todo, enough', 'quiet'),
            ('Wait, yes, you can do that.', 'stop'),
            ('wait', 'stop'),
            ('stay', 'stop'),
        ):
            parsed = parse_wake_and_command(phrase, awake=True)
            self.assertEqual(parsed['command'], command, phrase)

    def test_unrelated_noise_not_woken(self):
        res = parse_wake_and_command('thank you')
        self.assertFalse(res['wake_detected'])
        self.assertIsNone(res['command'])

    def test_classify_rgb_color_and_live_scene(self):
        self.assertEqual(classify_rgb_color(220, 40, 40), 'red')
        self.assertEqual(classify_rgb_color(40, 90, 220), 'blue')
        self.assertEqual(classify_rgb_color(240, 240, 240), 'bright white')
        with tempfile.TemporaryDirectory() as tmp:
            mem_p = os.path.join(tmp, 'mem.json')
            map_p = os.path.join(tmp, 'map.json')
            learner = TotoSelfLearner(memory_path=mem_p, map_path=map_p)
            learner.learn_visual_object('coffee mug', dict(color_name='red', rgb_mean=[215, 42, 42], dist_m=0.75))

            rgb = bytes([210, 45, 45]) * (640 * 480)
            # 800 mm = 0.80 m everywhere
            depth = (800).to_bytes(2, 'little') * (640 * 480)
            scan = dict(angle_min=-math.pi, angle_increment=(2 * math.pi) / 100.0, ranges=[1.8] * 100)
            scene = analyze_live_scene(
                rgb_bytes=rgb,
                depth_bytes=depth,
                scan_dict=scan,
                gaze_detector=_FakeGazeDetector(),
                learner=learner,
            )
            self.assertTrue(scene['face']['detected'])
            self.assertEqual(scene['face']['position'], 'on my left')
            self.assertAlmostEqual(scene['face']['dist_m'], 0.80, places=2)
            self.assertIsNotNone(scene['matched_object'])
            self.assertEqual(scene['matched_object']['label'], 'coffee mug')
            self.assertIn('coffee mug', scene['summary'])

    def test_servo_face_gaze_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'artifacts'), exist_ok=True)
            rgb = bytes([120, 120, 120]) * (640 * 480)
            depth = (950).to_bytes(2, 'little') * (640 * 480)
            res = servo_face_gaze_in_place(
                stage_dir=tmp,
                rgb_bytes=rgb,
                depth_bytes=depth,
                gaze_detector=_FakeGazeDetector(),
                current_neck_deg=18.0,
                dry_run=False,
            )
            self.assertTrue(res['tracked'])
            self.assertGreater(res['gaze_x'], 0.25)
            self.assertGreater(res['target_neck_deg'], 20.0)
            eye_file = os.path.join(tmp, 'artifacts', 'eye-override.json')
            self.assertTrue(os.path.isfile(eye_file))
            with open(eye_file) as f:
                eye_data = json.load(f)
            self.assertIn('gaze_x', eye_data)
            self.assertAlmostEqual(eye_data['dist_m'], 0.95, places=2)

    def test_directional_room_bearing_and_mood_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            art = os.path.join(tmp, 'artifacts')
            os.makedirs(art, exist_ok=True)
            mem_p = os.path.join(art, 'toto-learned-memory.json')
            map_p = os.path.join(art, 'persistent-house-map.json')
            grid = [[-0.6 for _ in range(340)] for _ in range(340)]
            with open(map_p, 'w') as mf:
                json.dump(dict(size=340, res=0.05, x_m=0.72, y_m=0.34, yaw_rad=0.0, grid=grid, named_places={}), mf)

            learner = TotoSelfLearner(memory_path=mem_p, map_path=map_p)
            ev1 = learner.observe_utterance('Toto the kitchen is 2.5 meters to your left', tethered=True)
            self.assertIsNotNone(ev1)
            self.assertEqual(ev1['kind'], 'learned_place_bearing')
            self.assertEqual(ev1['place']['place'], 'kitchen')
            self.assertGreater(ev1['place']['y_m'], 1.5)

            ev_mood = learner.observe_utterance('Toto how are you feeling', tethered=True)
            self.assertIsNotNone(ev_mood)
            self.assertEqual(ev_mood['kind'], 'query_mood')
            self.assertIn('tethered', ev_mood['reply'])

            set_tether_state(tmp, True, reason='unit_test')
            goal = learner.resolve_place_goal('Toto go to the kitchen')
            self.assertTrue(goal['found'])
            preview = plan_tethered_dry_run('go_to_place', stage_dir=tmp, place_goal=goal, learner=learner)
            self.assertTrue(preview['inhibited'])
            self.assertTrue(preview['tethered_dry_run'])
            self.assertIn('kitchen', preview['spoken_preview'])

    def test_cat_play_and_curiosity_and_social_greeting(self):
        with tempfile.TemporaryDirectory() as tmp:
            art = os.path.join(tmp, 'artifacts')
            os.makedirs(art, exist_ok=True)
            mem_p = os.path.join(art, 'toto-learned-memory.json')
            map_p = os.path.join(art, 'persistent-house-map.json')
            learner = TotoSelfLearner(memory_path=mem_p, map_path=map_p)
            self.assertEqual(learner.data['cats'], ['Mochi', 'Bonez'])
            self.assertEqual(parse_wake_and_command('Toto play with Mochi')['command'], 'play_with_cats')
            self.assertEqual(parse_wake_and_command('Where is Bonez')['command'], 'play_with_cats')

            # 1. Simulate moving white cat (Mochi) in lower half of frame (x=180..250, y=280..340)
            prev_rgb = bytearray([90, 90, 90] * (640 * 480))
            mochi_rgb = bytearray(prev_rgb)
            for yy in range(280, 340):
                for xx in range(180, 250):
                    idx = (yy * 640 + xx) * 3
                    mochi_rgb[idx] = 240
                    mochi_rgb[idx + 1] = 240
                    mochi_rgb[idx + 2] = 242
            depth = (920).to_bytes(2, 'little') * (640 * 480)

            cat_det = CatPlayDetector(cat_xml='', cat_ext_xml='')
            mochi_res = cat_det.detect_cat(bytes(mochi_rgb), depth_bytes=depth, prev_rgb_bytes=bytes(prev_rgb))
            self.assertTrue(mochi_res['cat_detected'])
            self.assertEqual(mochi_res['best_cat']['color_name'], 'bright white')
            id_mochi = learner.identify_cat(mochi_res['best_cat'])
            self.assertIsNotNone(id_mochi)
            self.assertEqual(id_mochi['name'], 'Mochi')

            # 2. Simulate moving black-and-white cat (Bonez)
            bonez_rgb = bytearray(prev_rgb)
            for yy in range(270, 355):
                for xx in range(170, 270):
                    idx = (yy * 640 + xx) * 3
                    if xx < 220:
                        bonez_rgb[idx] = bonez_rgb[idx + 1] = bonez_rgb[idx + 2] = 22
                    else:
                        bonez_rgb[idx] = bonez_rgb[idx + 1] = bonez_rgb[idx + 2] = 238
            bonez_res = cat_det.detect_cat(bytes(bonez_rgb), depth_bytes=depth, prev_rgb_bytes=bytes(prev_rgb))
            self.assertTrue(bonez_res['cat_detected'])
            self.assertEqual(bonez_res['best_cat']['color_name'], 'black and white')
            id_bonez = learner.identify_cat(bonez_res['best_cat'])
            self.assertIsNotNone(id_bonez)
            self.assertEqual(id_bonez['name'], 'Bonez')

            servo_res = servo_cat_play_in_place(
                stage_dir=tmp,
                cat_info=bonez_res,
                learner=learner,
                current_neck_deg=-10.0,
                dry_run=False,
            )
            self.assertTrue(servo_res['tracked'])
            self.assertEqual(learner.data['mood']['state'], 'playful')

            ev_seen = learner.observe_utterance('Toto have you seen the cats', tethered=True)
            self.assertIsNotNone(ev_seen)
            self.assertEqual(ev_seen['kind'], 'query_cats')
            self.assertIn('Bonez', ev_seen['reply'])

            greeting = learner.proactive_social_greeting(dist_m=1.2, tethered=True)
            self.assertIn('Mochi and Bonez', greeting)

    def test_self_check_diagnostics_and_repair(self):
        from toto_attention_listener import run_self_diagnostics_and_repair
        self.assertEqual(parse_wake_and_command('Toto check yourself')['command'], 'self_check')
        self.assertEqual(parse_wake_and_command('Hey Toto check your usb cables')['command'], 'self_check')
        self.assertEqual(parse_wake_and_command('Toto are you running ok')['command'], 'self_check')
        self.assertEqual(parse_wake_and_command('Toto run diagnostics')['command'], 'self_check')
        with tempfile.TemporaryDirectory() as tmp:
            art = os.path.join(tmp, 'artifacts')
            os.makedirs(art, exist_ok=True)
            mem_p = os.path.join(art, 'toto-learned-memory.json')
            map_p = os.path.join(art, 'persistent-house-map.json')
            learner = TotoSelfLearner(memory_path=mem_p, map_path=map_p)
            self.assertIn('lidar_ld19', learner.data['diagnostic_playbook'])
            self.assertIn('f3_imu', learner.data['diagnostic_playbook'])
            rep = run_self_diagnostics_and_repair(stage_dir=tmp, learner=learner, dry_run=True)
            self.assertTrue(rep['all_ok'])
            self.assertEqual(len(learner.data['self_checks']), 1)
            self.assertTrue(learner.data['self_checks'][0]['all_ok'])

    def test_tethered_dock_zone_turn_and_leave_dock(self):
        from toto_attention_listener import (
            _is_tether_allowed_nav_args,
            _run_nav_command,
            get_distance_from_dock_m,
            is_within_tether_dock_zone,
        )
        with tempfile.TemporaryDirectory() as tmp:
            art = os.path.join(tmp, 'artifacts')
            os.makedirs(art, exist_ok=True)
            set_tether_state(tmp, True, reason='unit_test_tether')
            map_p = os.path.join(art, 'persistent-house-map.json')

            # 1. At dock (0.10 m < 0.3048 m = 1 ft): in-place turn & leave_dock reverse+left-turn are allowed while tethered
            with open(map_p, 'w') as mf:
                json.dump(dict(x_m=0.10, y_m=0.0, dock_pose=dict(x_m=0.0, y_m=0.0)), mf)
            self.assertLessEqual(get_distance_from_dock_m(tmp), 0.3048)
            self.assertTrue(is_within_tether_dock_zone(tmp))
            self.assertTrue(_is_tether_allowed_nav_args(tmp, [
                '--max-segments', '1', '--max-total-m', '0.28', '--initial-turn-deg', '180.0', '--allow-tethered-dock-turn'
            ]))
            self.assertTrue(_is_tether_allowed_nav_args(tmp, [
                '--max-segments', '2', '--max-total-m', '0.28', '--initial-reverse-m', '0.25',
                '--initial-turn-deg', '90.0', '--mark-start-as-dock', '--allow-tethered-dock-turn'
            ]))
            # Forward/long-range exploration is still blocked while tethered even at dock
            self.assertFalse(_is_tether_allowed_nav_args(tmp, ['--max-segments', '12', '--max-total-m', '4.80']))
            blocked_at_dock = _run_nav_command(tmp, ['--max-segments', '1'])
            self.assertTrue(blocked_at_dock['inhibited'])

            # 2. Outside 1 ft from dock (0.60 m > 0.3048 m): all tethered motion is inhibited
            with open(map_p, 'w') as mf:
                json.dump(dict(x_m=0.60, y_m=0.0, dock_pose=dict(x_m=0.0, y_m=0.0)), mf)
            self.assertFalse(is_within_tether_dock_zone(tmp))
            self.assertFalse(_is_tether_allowed_nav_args(tmp, [
                '--max-segments', '1', '--max-total-m', '0.28', '--initial-turn-deg', '180.0', '--allow-tethered-dock-turn'
            ]))

    def test_laszlo_identity_and_backstory_when_model_is_unavailable(self):
        from toto_attention_listener import _local_conversational_fallback
        for question in ('Who are you?', 'Are you Toto?', 'What is your identity?',
                         'What is your voice name?', "What is your voice's name?"):
            reply = _local_conversational_fallback(question)
            self.assertIn('Laszlo', reply)
            self.assertIn('robot called Toto', reply)
        reply = _local_conversational_fallback('Tell me your backstory.')
        for phrase in ('3,000-year-old vampire', 'Enchantress', '100 years ago', 'sex', 'riot in London'):
            self.assertIn(phrase, reply)
        for question in ('What is the origin of Linux?', 'Write a backstory for my novel.'):
            self.assertNotIn('Enchantress', _local_conversational_fallback(question))

    def test_human_conversational_responses_and_no_command_menu(self):
        from toto_attention_listener import _local_conversational_fallback
        with tempfile.TemporaryDirectory() as tmp:
            art = os.path.join(tmp, 'artifacts')
            os.makedirs(art, exist_ok=True)
            learner = TotoSelfLearner(
                memory_path=os.path.join(art, 'toto-learned-memory.json'),
                map_path=os.path.join(art, 'persistent-house-map.json'),
            )
            for phrase in [
                "I'm ready",
                "what's up",
                "how are you doing",
                "what are you up to",
                "that's awesome",
                "have you seen Mochi",
            ]:
                reply = _local_conversational_fallback(phrase, learner=learner, tethered=True)
                self.assertTrue(len(reply) > 0)
                self.assertNotIn('You can ask me to', reply)
                self.assertNotIn('self check', reply.lower())
            greeting = learner.proactive_social_greeting(dist_m=1.2, tethered=True)
            self.assertNotIn('You can ask me to', greeting)
            self.assertNotIn('meters away', greeting)

            # Verify stop / stop talking / quiet / shut up commands
            for stop_phrase in ('stop', 'Toto stop', 'stop talking', 'be quiet', 'quiet', 'shut up', 'enough', 'shh'):
                p = parse_wake_and_command(stop_phrase, awake=False)
                self.assertIn(p['command'], ('stop', 'quiet'), f'Failed for {stop_phrase}: {p}')
                self.assertTrue(p['wake_detected'])

            # Verify non-repeating variants
            seen = {
                _local_conversational_fallback('hello there', learner=learner, tethered=True, variant_offset=i)
                for i in range(4)
            }
            self.assertGreaterEqual(len(seen), 4)

    def test_scan_now_sentry_watch_and_roomba_battery(self):
        from toto_attention_listener import (
            _compute_depth_corridors_and_clearances,
            _probe_roomba_passive_battery,
            execute_voice_command,
        )
        self.assertEqual(parse_wake_and_command('Toto scan the room')['command'], 'scan_now')
        self.assertEqual(parse_wake_and_command('Toto localize yourself')['command'], 'scan_now')
        self.assertEqual(parse_wake_and_command('Toto sentry mode')['command'], 'sentry_watch')
        self.assertEqual(parse_wake_and_command('Toto pet watch')['command'], 'sentry_watch')

        with tempfile.TemporaryDirectory() as tmp:
            art = os.path.join(tmp, 'artifacts')
            os.makedirs(art, exist_ok=True)
            rb = _probe_roomba_passive_battery(stage_dir=tmp, dry_run=True)
            self.assertTrue(rb['ok'])
            self.assertAlmostEqual(rb['voltage_v'], 15.64, places=2)
            self.assertEqual(rb['current_ma'], 375)

            s_res = execute_voice_command('scan_now', audio_ctl=None, stage_dir=tmp, dry_run=True)
            self.assertEqual(s_res['executed'], 'scan_now')
            self.assertTrue(s_res['ok'])

            w_res = execute_voice_command('sentry_watch', audio_ctl=None, stage_dir=tmp, dry_run=True)
            self.assertEqual(w_res['executed'], 'sentry_watch')
            self.assertTrue(w_res['ok'])

            depth = (1250).to_bytes(2, 'little') * (640 * 480)
            scan = dict(angle_min=-math.pi, angle_increment=(2 * math.pi) / 360.0, ranges=[1.45] * 360)
            corridors, l_clear = _compute_depth_corridors_and_clearances(depth, scan)
            self.assertAlmostEqual(corridors['center'], 1.25, places=2)
            self.assertAlmostEqual(l_clear['front_min_m'], 1.45, places=2)

            # Verify dashboard toto_command_center_http integration (#1, #2, #3, #4, #5)
            import sys
            from pathlib import Path
            dash_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'dashboard'))
            if dash_dir not in sys.path:
                sys.path.insert(0, dash_dir)
            import toto_command_center_http as cc
            orig_stage = cc.STAGE_DIR
            orig_art = cc.ARTIFACTS_DIR
            try:
                cc.STAGE_DIR = Path(tmp)
                cc.ARTIFACTS_DIR = Path(art)
                with open(os.path.join(art, 'roomba-battery.json'), 'w') as rbf:
                    json.dump(rb, rbf)
                with open(os.path.join(art, 'latest-self-check.json'), 'w') as scf:
                    json.dump({
                        'all_ok': True,
                        'subsystems': {
                            'audio_m1a': {'ok': True, 'm1a_present': False, 'kinect_mic_ok': True, 'active_mic': 'kinect_4mic'},
                            'roomba_serial': {'ok': True, 'battery': rb},
                        },
                    }, scf)

                # #2: Pin place by direct map click (x_m, y_m) and verify both 'places' and 'named_places' persist
                pin_res = cc.execute_brain_action({'action': 'pin_place', 'label': 'cat tree', 'x_m': 3.25, 'y_m': -0.85})
                self.assertTrue(pin_res['ok'])
                self.assertAlmostEqual(pin_res['place']['x_m'], 3.25, places=2)
                self.assertAlmostEqual(pin_res['place']['y_m'], -0.85, places=2)
                with open(os.path.join(art, 'persistent-house-map.json')) as mf:
                    mdata = json.load(mf)
                self.assertIn('cat tree', mdata['places'])
                self.assertIn('cat tree', mdata['named_places'])
                self.assertAlmostEqual(mdata['named_places']['cat tree']['x_m'], 3.25, places=2)

                snap = cc.brain_snapshot()
                self.assertTrue(snap['roomba_battery']['ok'])
                self.assertAlmostEqual(snap['roomba_battery']['voltage_v'], 15.64, places=2)
                self.assertEqual(snap['audio_listener']['active_mic'], 'kinect_4mic')
                self.assertIn('Kinect 4-Mic', snap['audio_listener']['device'])
            finally:
                cc.STAGE_DIR = orig_stage
                cc.ARTIFACTS_DIR = orig_art

    def test_local_llm_brain_and_autonomous_agency_commands(self):
        from toto_attention_listener import execute_voice_command
        from toto_local_llm_brain import build_embodied_system_prompt, parse_llm_reply_and_action
        p1 = parse_llm_reply_and_action('On my way to your desk right now! [ACTION:desk_assistant]')
        self.assertEqual(p1['spoken_text'], 'On my way to your desk right now!')
        self.assertEqual(p1['action'], 'desk_assistant')

        p2 = parse_llm_reply_and_action('<think>thinking</think>Just hanging out with Mochi and Bonez!')
        self.assertEqual(p2['spoken_text'], 'Just hanging out with Mochi and Bonez!')
        self.assertIsNone(p2['action'])

        with tempfile.TemporaryDirectory() as tmp:
            prompt = build_embodied_system_prompt(stage_dir=tmp, tethered=False)
            self.assertIn('V14', prompt)
            self.assertIn('Mochi', prompt)
            self.assertIn('[ACTION:desk_assistant]', prompt)

            u_cmd = parse_wake_and_command('Toto get unstuck')
            self.assertEqual(u_cmd['command'], 'auto_unstuck')
            a_cmd = parse_wake_and_command('Toto live on your own')
            self.assertEqual(a_cmd['command'], 'autonomous_on')

            u_res = execute_voice_command('auto_unstuck', audio_ctl=None, stage_dir=tmp, dry_run=True)
            self.assertEqual(u_res['executed'], 'auto_unstuck')
            self.assertTrue(u_res['ok'])

            on_res = execute_voice_command('autonomous_on', audio_ctl=None, stage_dir=tmp, dry_run=True)
            self.assertEqual(on_res['executed'], 'autonomous_on')
            self.assertTrue(on_res['autonomous_agency_enabled'])


if __name__ == '__main__':
    unittest.main()


