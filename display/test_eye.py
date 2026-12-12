import json
import os
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from PIL import Image

import eye
import eye_runtime
from eye import BLINK, MOOD_STATES, PACE_STEP, STATE_IDS, STATES, advance, blink_lid, render_eye, state_for
from eye_runtime import Demo, Fixed, Mood, RobotStatus, changed_boxes, run, set_clock, update
from face import MOODS


class EyeTests(unittest.TestCase):
    def test_all_45_states_draw_valid_moving_frames(self):
        self.assertEqual(len(STATES), 45)
        self.assertEqual(len(set(STATE_IDS)), 45)
        self.assertEqual(set(eye.DRAW), set(STATE_IDS))
        for state in STATE_IDS:
            frames = [render_eye(state, t) for t in (0, 0.37, 1.35, 2.4, 3.3, 9.9)]
            for image in frames:
                self.assertEqual((image.mode, image.size), ('RGB', (240, 240)))
                self.assertIsNotNone(image.getbbox(), state)  # something is lit (bye is dark at times)
            self.assertGreater(len({f.tobytes() for f in frames}), 1, state + ' never animates')

    def test_frames_are_deterministic_and_bounded_inputs(self):
        self.assertEqual(render_eye('think', 1.5).tobytes(), render_eye('think', 1.5).tobytes())
        self.assertEqual(render_eye('nonsense', 1).tobytes(), render_eye('confused', 1).tobytes())
        self.assertEqual(render_eye('seen', 2, 5).tobytes(), render_eye('seen', 2, 1).tobytes())
        self.assertEqual(render_eye('idle', -3).tobytes(), render_eye('idle', 0).tobytes())

    def test_corners_outside_round_panel_stay_dark(self):
        for state in STATE_IDS:
            if state == 'photo':
                continue  # the camera flash deliberately fills the panel
            image = render_eye(state, 1.0)
            for corner in ((0, 0), (239, 0), (0, 239), (239, 239)):
                self.assertLess(max(image.getpixel(corner)), 40, state)

    def test_every_companion_mood_has_an_eye(self):
        self.assertEqual(set(MOOD_STATES), set(MOODS))
        self.assertTrue(set(MOOD_STATES.values()) <= set(STATE_IDS))
        self.assertEqual(state_for('calm', True), 'think')
        self.assertEqual(state_for('delighted', False), 'happy')
        self.assertEqual(state_for('drive forward', False), 'confused')


class Display:
    def __init__(self):
        self.regions = []
        self.canvas = Image.new('RGB', (240, 240))

    def show_region(self, image, x, y):
        self.regions.append((x, y) + image.size)
        self.canvas.paste(image, (x, y))


class RuntimeTests(unittest.TestCase):
    def test_tile_updates_rebuild_the_exact_frame(self):
        display, previous = Display(), None
        for t in (0, 0.4, 0.8, 1.2, 1.6):
            image = render_eye('think', t)
            update(display, previous, image)
            previous = image
            self.assertEqual(display.canvas.point(eye_runtime._RGB565).tobytes(),
                             image.point(eye_runtime._RGB565).tobytes())
        self.assertEqual(display.regions[0], (0, 0, 240, 240))
        self.assertLess(sum(w * h for *_, w, h in display.regions[1:]), 4 * 240 * 240)

    def test_unchanged_frame_sends_nothing_and_regions_fit_panel(self):
        image = render_eye('blink', 1)
        self.assertEqual(changed_boxes(image, image.copy()), [])
        boxes = changed_boxes(render_eye('blink', 1), render_eye('blink', 3.7))
        self.assertTrue(boxes)
        for left, top, right, bottom in boxes:
            self.assertTrue(0 <= left < right <= 240 and 0 <= top < bottom <= 240)
            self.assertEqual(top // 16, (bottom - 1) // 16)  # each box sits in one 16px band

    def test_sources(self):
        self.assertEqual(Fixed('love')(99), 'love')
        demo = Demo(8)
        self.assertEqual([demo(0), demo(8.1), demo(44 * 8 + 1), demo(45 * 8 + 1)],
                         ['idle', 'seen', 'lockon', 'idle'])
        source = Mock(snapshot=Mock(return_value=('sleepy', False)))
        self.assertEqual(Mood(source)(0), 'sleepy')

    def test_robot_status_feeds_override_battery_and_autonomy(self):
        source = Mock(snapshot=Mock(return_value=('calm', False)))
        with tempfile.TemporaryDirectory() as tmp:
            ov_path = os.path.join(tmp, 'override.json')
            pw_path = os.path.join(tmp, 'power.json')
            au_path = os.path.join(tmp, 'autonomy.json')
            status = RobotStatus(ov_path, pw_path, au_path, wall=lambda: 1000.0)
            mood = Mood(source, status)
            self.assertEqual(mood(0), 'blink')

            with open(au_path, 'w') as f:
                json.dump({'active': True, 'updated_at': 998.0, 'last_segment': {'mode': 'EXPLORE_FORWARD'}}, f)
            self.assertEqual(mood(0), 'drive')

            with open(au_path, 'w') as f:
                json.dump({'active': True, 'updated_at': 998.0, 'last_segment': {'mode': 'AVOID_TURN'}}, f)
            self.assertEqual(mood(0), 'obstacle')

            with open(au_path, 'w') as f:
                json.dump({'active': True, 'updated_at': 998.0, 'last_segment': {'mode': 'UNSTICK_REVERSE'}}, f)
            self.assertEqual(mood(0), 'stuck')

            with open(au_path, 'w') as f:
                json.dump({'active': False, 'updated_at': 997.0, 'stop_reason': 'max_segments_reached'}, f)
            self.assertEqual(mood(0), 'happy')

            with open(au_path, 'w') as f:
                json.dump({'active': False, 'updated_at': 980.0, 'stop_reason': 'max_segments_reached'}, f)
            with open(pw_path, 'w') as f:
                json.dump({'valid': True, 'sampled_at': 999.0, 'voltage_v': 17.40}, f)
            self.assertEqual(mood(0), 'battery')

            with open(ov_path, 'w') as f:
                json.dump({'state': 'curious', 'until': 1005.0}, f)
            self.assertEqual(mood(0), 'curious')

    def test_blink_is_paced_so_a_slow_screen_still_shows_it_shut(self):
        for dt in (0.05, 0.2, 0.6):
            t, seen, steps = 3.0, [], []
            while t < 6.0:
                seen.append(blink_lid(t, 3.6))
                after = advance('blink', t, dt)
                if 3.6 - PACE_STEP <= t <= 3.6 + sum(BLINK):
                    steps.append(after - t)
                t = after
            self.assertIn(0.0, seen, dt)                         # the shut eye is drawn
            self.assertLessEqual(max(steps), PACE_STEP + 1e-9, dt)
        self.assertEqual(advance('idle', 3.0, 0.6), 3.6)          # other states keep real time
        self.assertEqual(advance('blink', 1.0, 0.6), 1.6)         # and so does blink between blinks

    def test_boxes_are_trimmed_to_the_changed_pixels(self):
        image = render_eye('blink', 1)
        moved = image.copy()
        moved.putpixel((100, 37), (255, 255, 255))
        self.assertEqual(changed_boxes(image, moved), [(100, 37, 101, 38)])

    def test_run_stops_on_duration_and_restarts_state_clock(self):
        clock = iter(i * 0.5 for i in range(1000))
        stop, seen = threading.Event(), []
        with patch.object(eye_runtime, 'render_eye', side_effect=lambda s, t, look: render_eye(s, t, look)) as draw, \
                patch.object(eye_runtime, 'MOTION_GATE', Mock(exists=Mock(return_value=False))), \
                patch.object(eye_runtime, 'FRAME_GAP', 0):
            frames, pixels = run(Display(), Demo(2), stop, seconds=5, now=lambda: next(clock), log=seen.append)
        self.assertEqual(seen, ['idle', 'seen', 'listen'])
        times = [call.args[1] for call in draw.call_args_list]
        self.assertEqual(times[:5], [0, 0.5, 1.0, 0, 0.5])
        self.assertGreater(frames, 0)
        self.assertGreater(pixels, 0)

    def test_motion_gate_ends_session(self):
        with patch.object(eye_runtime, 'MOTION_GATE', Mock(exists=Mock(return_value=True))):
            with self.assertRaises(RuntimeError):
                run(Display(), Fixed('idle'), threading.Event(), seconds=5)

    def test_clock_only_changes_when_asked(self):
        display = Mock()
        display.spi.spi.max_speed_hz = 1000000
        set_clock(display, 1)
        self.assertEqual(display.spi.spi.max_speed_hz, 1000000)
        set_clock(display, 8)
        self.assertEqual(display.spi.spi.max_speed_hz, 8000000)

    def test_cli_requires_wiring_confirmation_and_bounds(self):
        for argv in ([], ['--demo', '--seconds', '10'], ['--run-confirmed-wiring', '--demo'],
                     ['--run-confirmed-wiring', '--demo', '--seconds', '0'],
                     ['--run-confirmed-wiring', '--demo', '--seconds', '10', '--spi-mhz', '40']):
            with patch('sys.argv', ['eye_runtime.py'] + argv), self.assertRaises(SystemExit):
                eye_runtime.main()

    def test_mood_mode_needs_systemd_credentials(self):
        with patch('sys.argv', ['eye_runtime.py', '--run-confirmed-wiring', '--continuous']), \
                patch.dict('os.environ', {}, clear=True), self.assertRaises(RuntimeError):
            eye_runtime.main()


if __name__ == '__main__':
    unittest.main()
