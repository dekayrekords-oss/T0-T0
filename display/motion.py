"""Find where something is moving in the Kinect picture, for the body eye to look at.

Reads the dashboard's latest Kinect RGB JPEG over the same pinned, authenticated
local HTTPS the face already uses (GET only). Frames stay in memory, are shrunk to
80x60 grey at once, and are never stored or sent anywhere. Pillow only.
"""
import http.client
import io
import threading
import time
from PIL import Image, ImageChops, ImageFilter

SMALL = (80, 60)


class MotionTracker:
    """Frame differencing on a tiny grey image; reports the centre of the movement.

    x and y are -1..1 in camera-image terms (x right, y down). Whole-picture changes
    (exposure jumps, the Kinect tilting, the robot turning) are ignored.
    """

    def __init__(self, threshold=28, min_fraction=0.004, max_fraction=0.45, hold=2.5, smoothing=0.45,
                 now=time.monotonic):
        self.threshold, self.min_fraction, self.max_fraction = threshold, min_fraction, max_fraction
        self.hold, self.smoothing, self.now = hold, smoothing, now
        self.previous = None
        self.target = None      # smoothed (x, y)
        self.seen_at = None
        self.lock = threading.Lock()

    def feed(self, jpeg):
        """Process one JPEG; returns the raw (x, y) of this frame's movement, or None."""
        image = Image.open(io.BytesIO(jpeg))
        image.draft('L', (SMALL[0] * 2, SMALL[1] * 2))  # cheap JPEG downscale while decoding
        grey = image.convert('L').resize(SMALL, Image.BILINEAR).filter(ImageFilter.GaussianBlur(1))
        previous, self.previous = self.previous, grey
        if previous is None:
            return None
        moving = ImageChops.difference(grey, previous).point(lambda v: 255 if v >= self.threshold else 0)
        count = moving.histogram()[255]
        fraction = count / (SMALL[0] * SMALL[1])
        if not self.min_fraction <= fraction <= self.max_fraction:
            return None
        columns = list(moving.resize((SMALL[0], 1), Image.BOX).tobytes())
        rows = list(moving.resize((1, SMALL[1]), Image.BOX).tobytes())
        x = sum(i * v for i, v in enumerate(columns)) / max(1, sum(columns))
        y = sum(i * v for i, v in enumerate(rows)) / max(1, sum(rows))
        point = (2 * x / (SMALL[0] - 1) - 1, 2 * y / (SMALL[1] - 1) - 1)
        with self.lock:
            if self.target is None or self.seen_at is None or self.now() - self.seen_at > self.hold:
                self.target = point
            else:
                k = self.smoothing
                self.target = (self.target[0] + k * (point[0] - self.target[0]),
                               self.target[1] + k * (point[1] - self.target[1]))
            self.seen_at = self.now()
        return point

    def lost(self):
        """The camera feed stopped; forget the last picture so a stale one isn't diffed."""
        self.previous = None

    def snapshot(self):
        """Smoothed (x, y) while something moved within the last `hold` seconds, else None."""
        with self.lock:
            if self.seen_at is None or self.now() - self.seen_at > self.hold:
                return None
            return self.target


class KinectFeed:
    """Polls GET /rgb.jpg on the local dashboard with the face's existing credentials."""

    def __init__(self, authorization, tls, tracker, period=0.2):
        self.authorization, self.tls, self.tracker, self.period = authorization, tls, tracker, period

    def fetch(self):
        # Fixed local address and read-only route, like the mood fetch.
        connection = http.client.HTTPSConnection('127.0.0.1', 8443, timeout=1, context=self.tls)
        try:
            connection.request('GET', '/rgb.jpg', headers={'Authorization': self.authorization,
                                                           'Cache-Control': 'no-store'})
            response = connection.getresponse()
            data = response.read(2_000_001)
            if response.status != 200 or len(data) > 2_000_000 or not data.startswith(b'\xff\xd8'):
                return None
            return data
        finally:
            connection.close()

    def poll(self, stop):
        while not stop.is_set():
            try:
                frame = self.fetch()
                if frame is None:
                    self.tracker.lost()
                else:
                    self.tracker.feed(frame)
            except (OSError, ValueError, http.client.HTTPException):
                self.tracker.lost()  # No frames or errors in logs.
            stop.wait(self.period)
