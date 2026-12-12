import io
import threading
import unittest
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw

import neck_follow
from eye_runtime import Gaze, Mood, neck_dry_run
from motion import KinectFeed, MotionTracker
from neck_follow import HOME, LIMITS, Follower, bearing, target_pose


def frame(blob=None, brightness=90, size=(640, 480)):
    image = Image.new('RGB', size, (brightness, brightness + 10, brightness + 20))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 300, 140, 460), fill=(30, 60, 40))   # static furniture
    if blob:
        x, y = blob
        draw.ellipse((x - 40, y - 60, x + 40, y + 60), fill=(230, 200, 170))
    out = io.BytesIO()
    image.save(out, 'JPEG', quality=80)
    return out.getvalue()


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class TrackerTests(unittest.TestCase):
    def test_finds_the_side_that_moved(self):
        for x, side in ((480, 1), (160, -1)):
            tracker = MotionTracker()
            tracker.feed(frame())
            point = tracker.feed(frame((x, 200)))
            self.assertEqual(side, 1 if point[0] > 0 else -1)
            self.assertLess(point[1], 0)  # upper half of the picture
            self.assertEqual(tracker.snapshot(), point)

    def test_still_scene_and_whole_picture_changes_are_ignored(self):
        tracker = MotionTracker()
        tracker.feed(frame())
        self.assertIsNone(tracker.feed(frame()))
        self.assertIsNone(tracker.feed(frame(brightness=200)))  # exposure jump
        self.assertIsNone(tracker.snapshot())

    def test_holds_briefly_then_forgets(self):
        clock = Clock()
        tracker = MotionTracker(hold=2.5, now=clock)
        tracker.feed(frame())
        tracker.feed(frame((480, 240)))
        clock.t += 2.0
        self.assertIsNotNone(tracker.snapshot())
        clock.t += 1.0
        self.assertIsNone(tracker.snapshot())

    def test_smooths_successive_positions(self):
        tracker = MotionTracker(smoothing=0.5)
        tracker.feed(frame())
        first = tracker.feed(frame((200, 240)))
        tracker.feed(frame((200, 240)))
        raw = tracker.feed(frame((520, 240)))
        smoothed = tracker.snapshot()
        self.assertTrue(min(first[0], raw[0]) < smoothed[0] < max(first[0], raw[0]))

    def test_lost_feed_does_not_diff_against_a_stale_picture(self):
        tracker = MotionTracker()
        tracker.feed(frame())
        tracker.lost()
        self.assertIsNone(tracker.feed(frame((480, 240))))


class FeedTests(unittest.TestCase):
    def feed(self, status, body):
        response = Mock(status=status, read=Mock(return_value=body))
        connection = Mock(getresponse=Mock(return_value=response))
        tracker = Mock()
        feed = KinectFeed('Basic placeholder', Mock(), tracker)
        with patch('motion.http.client.HTTPSConnection', return_value=connection) as factory:
            result = feed.fetch()
        return result, factory, connection

    def test_read_only_local_fetch(self):
        jpeg = frame()
        result, factory, connection = self.feed(200, jpeg)
        self.assertEqual(result, jpeg)
        self.assertEqual(factory.call_args.args[:2], ('127.0.0.1', 8443))
        self.assertEqual(connection.request.call_args.args, ('GET', '/rgb.jpg'))
        connection.close.assert_called_once()

    def test_rejects_missing_or_odd_frames(self):
        self.assertIsNone(self.feed(503, b'No fresh frame')[0])
        self.assertIsNone(self.feed(200, b'<html>')[0])
        self.assertIsNone(self.feed(200, b'\xff\xd8' + b'0' * 2_000_000)[0])

    def test_poll_survives_errors(self):
        tracker, stop = Mock(), threading.Event()
        feed = KinectFeed('x', Mock(), tracker, period=0)
        calls = iter([OSError('down'), None, frame()])
        def fetch():
            value = next(calls)
            if isinstance(value, Exception):
                raise value
            if value is not None and tracker.feed.call_count == 0:
                stop.set()
            return value
        feed.fetch = fetch
        feed.poll(stop)
        self.assertEqual(tracker.lost.call_count, 2)
        tracker.feed.assert_called_once()


class NeckTests(unittest.TestCase):
    def test_bearing_matches_kinect_field_of_view(self):
        self.assertEqual(bearing((0, 0)), (0, 0))
        across, up = bearing((1, -1))
        self.assertAlmostEqual(across, 28.5, places=3)
        self.assertAlmostEqual(up, 21.5, places=3)

    def test_target_pose_stays_inside_v10_limits(self):
        names = ('yaw', 'shoulder', 'elbow', 'tilt', 'head')
        for point in ((1, 1), (-1, -1), (0.3, -0.7)):
            for share in (0, 0.5, 1):
                pose = target_pose(point, yaw_share=share, tilt_sign=-1)
                for name, value in zip(names, pose):
                    low, high = LIMITS[name]
                    self.assertTrue(low <= value <= high, (name, value))
        self.assertEqual(target_pose((0, 0)), HOME)
        self.assertEqual(target_pose((1, 0))[4], -target_pose((1, 0), head_sign=1)[4])

    def test_follower_is_rate_limited_and_returns_home(self):
        follower = Follower(max_speed=45)
        pose = follower.step((1, 0), 0.2)
        self.assertAlmostEqual(abs(pose[4] - HOME[4]), 9)
        for _ in range(20):
            pose = follower.step((1, 0), 0.2)
        self.assertLessEqual(abs(pose[4] - target_pose((1, 0))[4]), follower.deadband)
        for _ in range(20):
            pose = follower.step(None, 0.2)
        self.assertEqual(pose, tuple(float(v) for v in HOME))

    def test_module_has_no_servo_output(self):
        with open(neck_follow.__file__) as handle:
            source = handle.read()
        for word in ('serial', 'socket', 'write(', 'open('):
            self.assertNotIn(word, source)


class RuntimeTrackingTests(unittest.TestCase):
    def test_movement_shows_someone_is_here_but_thinking_wins(self):
        tracker = Mock(snapshot=Mock(return_value=(0.4, 0.1)))
        source = Mock(snapshot=Mock(return_value=('calm', False)))
        self.assertEqual(Mood(source, tracker=tracker)(0), 'seen')
        source.snapshot.return_value = ('calm', True)
        self.assertEqual(Mood(source, tracker=tracker)(0), 'think')
        tracker.snapshot.return_value = None
        source.snapshot.return_value = ('sleepy', False)
        self.assertEqual(Mood(source, tracker=tracker)(0), 'sleepy')
        self.assertEqual(Mood(source)(0), 'sleepy')

    def test_gaze_mirrors_camera_unless_flipped_and_remembers(self):
        tracker = Mock(snapshot=Mock(return_value=(0.5, -0.2)))
        self.assertEqual(Gaze(tracker)(), (-0.5, -0.2))
        self.assertEqual(Gaze(tracker, flip=True)(), (0.5, -0.2))
        gaze = Gaze(tracker)
        gaze()
        tracker.snapshot.return_value = None
        self.assertEqual(gaze(), (-0.5, -0.2))

    def test_neck_dry_run_only_logs(self):
        tracker = Mock(snapshot=Mock(return_value=(0.8, 0)))
        stop, lines, clock = threading.Event(), [], Clock()
        def out(line):
            lines.append(line)
            stop.set()
        neck_dry_run(tracker, stop, period=0, out=out, now=clock)
        self.assertEqual(len(lines), 1)
        self.assertIn('not sent', lines[0])


if __name__ == '__main__':
    unittest.main()
