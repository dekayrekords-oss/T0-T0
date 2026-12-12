#!/usr/bin/env python3
"""Body-eye LCD client: the 45 eye animations. Expression only; no ROS/motor/action APIs.

--continuous follows the companion mood exactly as face_runtime.py does (same
authenticated read-only GET), and while anything moves in front of the Kinect it
switches to #2 Someone's here with the pupil following the movement. --neck-dry-run
also logs the neck pose that would follow it (no servo output exists). --demo cycles
all 45 animations and --state holds one; neither needs credentials. Only the screen
tiles that changed are sent, because a full frame takes about a second at 1MHz.
"""
import argparse
import os
import signal
import threading
import time
from PIL import ImageChops

from eye import STATE_IDS, STATES, advance, render_eye, state_for
from hardware import MOTION_GATE, open_display

TILE = 16
FRAME_GAP = 0.02   # seconds between frames; SPI time dominates anyway
# Compare frames as the panel sees them (RGB565), so invisible changes cost nothing.
_RGB565 = [v & 0xF8 for v in range(256)] + [v & 0xFC for v in range(256)] + [v & 0xF8 for v in range(256)]


def changed_boxes(previous, image, tile=TILE):
    """Boxes covering every pixel that differs on the panel.

    Changed tiles in a row of tiles merge into runs, and each run is trimmed to the pixels
    that actually changed, so a thin moving edge doesn't send whole 16px tiles.
    """
    width, height = image.size
    if previous is None:
        return [(0, 0, width, height)]
    diff = ImageChops.difference(previous.point(_RGB565), image.point(_RGB565))
    if diff.getbbox() is None:
        return []
    boxes = []
    for top in range(0, height, tile):
        bottom = min(height, top + tile)
        band = diff.crop((0, top, width, bottom))
        if band.getbbox() is None:
            continue
        runs, run = [], None
        for left in range(0, width, tile):
            right = min(width, left + tile)
            if band.crop((left, 0, right, bottom - top)).getbbox() is not None:
                run = (run[0] if run else left, right)
            elif run:
                runs.append(run)
                run = None
        if run:
            runs.append(run)
        for left, right in runs:
            l, t, r, b = band.crop((left, 0, right, bottom - top)).getbbox()
            boxes.append((left + l, top + t, left + r, top + b))
    return boxes


def update(display, previous, image):
    boxes = changed_boxes(previous, image)
    for box in boxes:
        display.show_region(image.crop(box), box[0], box[1])
    return sum((r - l) * (b - t) for l, t, r, b in boxes)


def set_clock(display, mhz):
    # hardware.open_display() initialises the panel at the verified 1MHz; only the
    # pixel stream afterwards uses a faster clock, and only when asked.
    if mhz != 1:
        display.spi.spi.max_speed_hz = mhz * 1000000


class Fixed:
    """A state source that never changes (for --state)."""
    def __init__(self, state):
        self.state = state

    def __call__(self, elapsed):
        return self.state


class Demo:
    """Cycles through all 45 states in page order."""
    def __init__(self, hold):
        self.hold = hold

    def __call__(self, elapsed):
        return STATE_IDS[int(elapsed // self.hold) % len(STATE_IDS)]


AUTONOMY_MODE_STATES = {
    'EXPLORE_FORWARD': 'drive',
    'STEER_ALIGN': 'drive',
    'AVOID_TURN': 'obstacle',
    'UNSTICK_REVERSE': 'stuck',
    'TURN_AROUND': 'curious',
    'LOOK_DOWN': 'curious',
}


class RobotStatus:
    """Reads live read-only robot status files (override, M18 battery, autonomous nav)."""
    def __init__(
        self,
        override_path='/home/robot/robot-data/auto-drive-stage/artifacts/eye-override.json',
        power_path='/run/toto-power/latest.json',
        autonomy_path='/home/robot/robot-data/auto-drive-stage/artifacts/autonomy-live-status.json',
        wall=time.time,
    ):
        self.override_path = override_path
        self.power_path = power_path
        self.autonomy_path = autonomy_path
        self.wall = wall

    @staticmethod
    def _load(path):
        import json
        with open(path) as f:
            return json.load(f)

    def current(self):
        now = self.wall()
        if self.override_path:
            try:
                ov = self._load(self.override_path)
                if ov.get('state') in STATE_IDS and now <= float(ov.get('until', 0)):
                    return ov['state']
            except Exception:
                pass
        if self.autonomy_path:
            try:
                au = self._load(self.autonomy_path)
                stamp = float(au.get('updated_at') or os.path.getmtime(self.autonomy_path))
                age = now - stamp
                if au.get('active') is True and -2.0 <= age <= 12.0:
                    if au.get('eye_state') in STATE_IDS:
                        return au['eye_state']
                    mode = au.get('mode') or (au.get('last_segment') or {}).get('mode')
                    if mode in AUTONOMY_MODE_STATES:
                        return AUTONOMY_MODE_STATES[mode]
                    return 'drive'
                if au.get('active') is False and -2.0 <= age <= 6.0:
                    if au.get('eye_state') in STATE_IDS:
                        return au['eye_state']
                    if au.get('stop_reason') in ('max_segments_reached', 'max_total_m_reached'):
                        return 'happy'
            except Exception:
                pass
        if self.power_path:
            try:
                pw = self._load(self.power_path)
                if pw.get('valid') is True and abs(now - float(pw.get('sampled_at', 0))) <= 10.0:
                    if (float(pw.get('voltage_v', 99.0)) <= 17.50
                            or pw.get('movement_inhibited') is True
                            or pw.get('shutdown_requested') is True):
                        return 'battery'
            except Exception:
                pass
        return None


class Mood:
    """Live robot status first, then thinking, then anything moving in view, then mood."""
    def __init__(self, source, status=None, tracker=None):
        self.source = source
        self.status = status
        self.tracker = tracker
        self.override_active = False

    def __call__(self, elapsed):
        self.override_active = False
        if self.status is not None:
            override = self.status.current()
            if override in STATE_IDS:
                self.override_active = True
                return override
        mood, thinking = self.source.snapshot()
        if not thinking and self.tracker is not None and self.tracker.snapshot() is not None:
            return 'seen'
        return state_for(mood, thinking)

    def render_reaction(self, image):
        # Existing robot/error/power/autonomy display overrides always win.
        # Cancel, rather than hide, so an old cue cannot revive afterwards.
        if self.override_active:
            self.source._cancel_reaction()
            return image
        return self.source.render_reaction(image)


class Gaze:
    """Where the pupil points: the movement's position, turned into screen terms.

    The Kinect looks out of the robot, the screen faces the person, so camera-right is
    screen-left unless the camera image is already mirrored (--flip).
    """
    def __init__(self, tracker, flip=False, default=(0.0, 0.0)):
        self.tracker, self.sign, self.default = tracker, (1 if flip else -1), default
        self.last = default

    def __call__(self):
        point = self.tracker.snapshot()
        if point is not None:
            self.last = (self.sign * point[0], point[1])
        return self.last


def neck_dry_run(tracker, stop, period=0.2, every=2.0, out=print, now=time.monotonic):
    """Log the neck pose that would follow the movement. Nothing is sent to any servo."""
    from neck_follow import Follower
    follower, last, said = Follower(), now(), 0.0
    while not stop.is_set():
        moment = now()
        point = tracker.snapshot()
        pose = follower.step(point, moment - last)
        last = moment
        if point is not None and moment - said >= every:
            said = moment
            out('neck dry-run (not sent): yaw {:.0f} shoulder {:.0f} elbow {:.0f} tilt {:.0f} head {:.0f} deg'
                .format(*pose))
        stop.wait(period)


def run(display, choose, stop, seconds=None, look=0.0, now=time.monotonic, log=None,
        *, reaction_source=None):
    started = now()
    previous, current, clock, last, frames, pixels = None, None, 0.0, started, 0, 0
    accent_active = False
    while not stop.is_set():
        moment = now()
        elapsed = moment - started
        if seconds is not None and elapsed >= seconds:
            break
        state = choose(elapsed)
        if state != current:
            current, clock = state, 0.0
            if log:
                log(state)
        else:
            clock = advance(state, clock, moment - last)
        last = moment
        image = render_eye(state, clock, look() if callable(look) else look)
        if reaction_source is not None:
            composed = reaction_source.render_reaction(image)
            active = composed is not image
            if log and active != accent_active:
                # Bounded consumption evidence, without tokens or conversation data.
                print('Reaction accent composed' if active else 'Reaction accent inactive', flush=True)
            accent_active = active
            image = composed
        sent = update(display, previous, image)
        pixels += sent
        frames += sent > 0
        previous = image
        stop.wait(FRAME_GAP)
    return frames, pixels


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--run-confirmed-wiring', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--demo', action='store_true', help='cycle all 45 animations')
    mode.add_argument('--state', choices=STATE_IDS, help='hold one animation')
    parser.add_argument('--hold', type=float, default=8, help='seconds per animation in --demo')
    parser.add_argument('--look', type=float, default=0.0, help="-1..1, where #2 Someone's here looks")
    parser.add_argument('--spi-mhz', type=int, default=1,
                        help='SPI clock; 1 is the verified rate, higher is smoother if the picture stays clean')
    parser.add_argument('--list', action='store_true', help='print the numbered animations and exit')
    parser.add_argument('--no-track', action='store_true', help='mood only; ignore movement')
    parser.add_argument('--flip', action='store_true', help='the pupil follows the wrong way: mirror it')
    parser.add_argument('--neck-dry-run', action='store_true',
                        help='log the neck pose that would follow the movement (no servo output)')
    parser.add_argument('--reaction-accents', action='store_true',
                        help='expression-only ring accents; preserves original eye artwork')
    duration = parser.add_mutually_exclusive_group()
    duration.add_argument('--seconds', type=int)
    duration.add_argument('--continuous', action='store_true')
    args = parser.parse_args()
    if args.list:
        for number, (state, name) in enumerate(STATES, 1):
            print(f'{number:2d}  {state:10s} {name}')
        return
    if args.reaction_accents and (args.demo or args.state):
        parser.error('Reaction accents require live mood mode, not demo/state')
    if (not args.run_confirmed_wiring or (args.seconds is None and not args.continuous)
            or (args.seconds is not None and not 1 <= args.seconds <= 3600)
            or not 1 <= args.hold <= 120 or not -1 <= args.look <= 1 or not 1 <= args.spi_mhz <= 16):
        parser.error('Confirmed wiring and a 1-3600 second duration or continuous service are required')
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    threads = []
    look = args.look
    reaction_source = None
    if args.demo:
        choose = Demo(args.hold)
    elif args.state:
        choose = Fixed(args.state)
    else:
        credentials = os.environ.get('CREDENTIALS_DIRECTORY')
        if not credentials:
            raise RuntimeError('Mood mode needs the credential-isolated systemd display unit; use --demo or --state')
        from face_runtime import CompanionExpression
        source = CompanionExpression(credentials, reaction_previews=args.reaction_accents,
                                     reaction_presentation='eye_accent')
        threads.append(threading.Thread(target=source.poll, args=(stop,), daemon=True))
        tracker = None
        if not args.no_track:
            from motion import KinectFeed, MotionTracker
            tracker = MotionTracker()
            feed = KinectFeed(source.authorization, source.tls, tracker)
            threads.append(threading.Thread(target=feed.poll, args=(stop,), daemon=True))
            look = Gaze(tracker, args.flip)
            if args.neck_dry_run:
                threads.append(threading.Thread(target=neck_dry_run, args=(tracker, stop),
                                                kwargs={'out': lambda line: print(line, flush=True)},
                                                daemon=True))
        for thread in threads:
            thread.start()
        choose = Mood(source, RobotStatus(), tracker)
        if args.reaction_accents:
            reaction_source = choose
    numbers = {state: number for number, state in enumerate(STATE_IDS, 1)}
    names = dict(STATES)
    def log(state):
        print(f'#{numbers[state]} {names[state]}', flush=True)
    try:
        with open_display() as display:
            set_clock(display, args.spi_mhz)
            print(f'LCD eye active: hardware SPI {args.spi_mhz}MHz/GPIO CS, expression-only, tile updates.',
                  flush=True)
            frames, pixels = run(display, choose, stop, args.seconds, look, log=log,
                                reaction_source=reaction_source)
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=2)
    print(f'LCD stopped cleanly; volatile settings restored; updates={frames} pixels={pixels}', flush=True)


if __name__ == '__main__':
    main()
