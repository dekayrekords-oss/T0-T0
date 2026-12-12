#!/usr/bin/env python3
"""LCD expression client. Authenticated GET only; no ROS/motor/action APIs."""
import argparse
import base64
import http.client
import json
import math
import os
from pathlib import Path
import signal
import ssl
import threading
import time
from PIL import ImageChops

from face import MOODS, render_face
from hardware import MOTION_GATE, open_display


def expression(payload):
    if (not isinstance(payload, dict) or payload.get('expression_only') is not True
            or not isinstance(payload.get('mood'), str) or payload['mood'] not in MOODS
            or type(payload.get('thinking')) is not bool):
        raise ValueError('Unrecognized companion expression')
    return payload['mood'], payload['thinking']


class CompanionExpression:
    def __init__(self, credentials, *, reaction_previews=False, reaction_presentation='face'):
        directory = Path(credentials)
        password = directory.joinpath('dashboard-password').read_text().strip()
        if not password:
            raise ValueError('Empty display credential')
        self.authorization = 'Basic ' + base64.b64encode(('robot:' + password).encode()).decode()
        self.tls = ssl.create_default_context(cafile=str(directory / 'dashboard-cert'))
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.lock = threading.Lock()
        self.current, self.received = ('uncertain', False), 0
        self.reaction_previews = reaction_previews is True
        self.reactions = None
        if self.reaction_previews:
            from reaction_adapter import ReactionOverlay
            self.reactions = ReactionOverlay(presentation=reaction_presentation)

    def _cancel_reaction(self):
        if getattr(self, 'reaction_previews', False) is True:
            try:
                self.reactions.receive(None)
            except ValueError:
                pass  # Faulted adapters remain suppressed.

    def render_reaction(self, base_image):
        if getattr(self, 'reaction_previews', False) is True:
            return self.reactions.render(base_image)
        return base_image

    def fetch(self):
        # Fixed local address and read-only route. Never use model-generated URLs.
        started = time.monotonic()
        connection = http.client.HTTPSConnection('127.0.0.1', 8443, timeout=1,
                                                  context=self.tls)
        try:
            connection.request('GET', '/api/companion/character',
                               headers={'Authorization': self.authorization, 'Cache-Control': 'no-store'})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('Companion unavailable')
            data = response.read(65537)
            if len(data) > 65536:
                raise ValueError('Companion response too large')
            payload = json.loads(data)
            result = expression(payload)
            finished = time.monotonic()
            if getattr(self, 'reaction_previews', False) is True:
                elapsed = finished - started
                if not math.isfinite(elapsed) or elapsed < 0:
                    raise ValueError('Invalid expression request clock')
                # Cross-host clocks are never compared. Subtract the full local
                # request roundtrip, conservatively shortening the remote lease.
                self.reactions.receive(payload.get('reaction'),
                                       transit_ms=math.ceil(elapsed * 1000))
            with self.lock:
                self.current, self.received = result, finished
        except (OSError, ValueError, http.client.HTTPException):
            self._cancel_reaction()
            raise
        finally:
            connection.close()

    def snapshot(self):
        with self.lock:
            if self.received and time.monotonic() - self.received < 12:
                return self.current
            return 'uncertain', False

    def poll(self, stop):
        while not stop.is_set():
            try:
                self.fetch()
            except (OSError, ValueError, http.client.HTTPException):
                pass  # No credentials, responses or private companion text in logs.
            stop.wait(.25 if getattr(self, 'reaction_previews', False) is True else 2)


def update(display, previous, image):
    box = (0, 0, 240, 240) if previous is None else ImageChops.difference(previous, image).getbbox()
    if box is None:
        return False
    display.show_region(image.crop(box), box[0], box[1])
    return True


def run(display, source, stop, seconds=None):
    started, previous, frames = time.monotonic(), None, 0
    while not stop.is_set():
        elapsed = time.monotonic() - started
        if seconds is not None and elapsed >= seconds:
            break
        if MOTION_GATE.exists():
            raise RuntimeError('Movement gate opened; LCD test session ended')
        mood, thinking = source.snapshot()
        image = render_face(mood, thinking, elapsed)
        if getattr(source, 'reaction_previews', False) is True:
            image = source.render_reaction(image)
        frames += update(display, previous, image)
        previous = image
        stop.wait(.05)
    return frames


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-confirmed-wiring', action='store_true')
    parser.add_argument('--reaction-previews', action='store_true',
                        help='Opt-in face-only overlay; no body or audio output')
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument('--seconds', type=int)
    duration.add_argument('--continuous', action='store_true')
    args = parser.parse_args()
    if not args.run_confirmed_wiring or (args.seconds is not None and not 1 <= args.seconds <= 300):
        parser.error('Confirmed wiring and a 1-300 second duration or continuous service are required')
    credentials = os.environ.get('CREDENTIALS_DIRECTORY')
    if not credentials:
        raise RuntimeError('Use the credential-isolated systemd display unit')
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    source = CompanionExpression(credentials, reaction_previews=args.reaction_previews)
    thread = threading.Thread(target=source.poll, args=(stop,), daemon=True)
    thread.start()
    try:
        with open_display() as display:
            print('LCD face active: hardware SPI/GPIO CS, expression-only, partial updates.', flush=True)
            frames = run(display, source, stop, args.seconds)
    finally:
        stop.set()
        thread.join(timeout=2)
    print('LCD stopped cleanly; volatile settings restored; updates=' + str(frames), flush=True)


if __name__ == '__main__':
    main()
