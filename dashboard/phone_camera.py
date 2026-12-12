"""One explicit phone-sharing session; latest JPEG only, in memory."""
import base64
import secrets
import threading
import time

LOCK = threading.Lock()
SESSION = None
FRAME = None
RECEIVED = 0
TIMER = None
TTL = 3

def clear_frame():
    global FRAME
    with LOCK:
        FRAME = None

def update(action, data):
    global SESSION, FRAME, RECEIVED, TIMER
    with LOCK:
        if action == 'start':
            SESSION = secrets.token_urlsafe(24)
            FRAME = None
            if TIMER:
                TIMER.cancel()
            return {'session': SESSION}
        if not SESSION or data.get('session') != SESSION:
            raise ValueError('Sharing session expired; press Start again')
        if action == 'stop':
            SESSION = FRAME = None
            if TIMER:
                TIMER.cancel()
            return {'sharing': False}
        if action != 'frame':
            raise ValueError('Unknown camera action')
        encoded = data.get('jpeg', '')
        if not isinstance(encoded, str) or len(encoded) > 280000:
            raise ValueError('Frame too large')
        raw = base64.b64decode(encoded, validate=True)
        if not raw.startswith(b'\xff\xd8') or not raw.endswith(b'\xff\xd9'):
            raise ValueError('Expected JPEG')
        FRAME = raw
        RECEIVED = time.monotonic()
        if TIMER:
            TIMER.cancel()
        # Remove stale pixels from memory, not merely hide them from the API.
        stamp = RECEIVED
        def expire():
            global FRAME
            with LOCK:
                if RECEIVED == stamp:
                    FRAME = None
        TIMER = threading.Timer(TTL, expire)
        TIMER.daemon = True
        TIMER.start()
        return {'sharing': True}

def latest():
    with LOCK:
        age = time.monotonic() - RECEIVED
        return (FRAME if age < TTL else None), age
