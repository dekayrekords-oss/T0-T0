"""Opt-in foreground phone observations; RAM-only, no physical authority.

Owner approval is bound to the exact one-use pairing challenge. The phone never
holds owner credentials; its separate begin request may only reduce that grant.
Calibration/session leases are not renewed. Importing this module opens nothing.
"""
from dataclasses import dataclass, field
import base64
import hashlib
import hmac
import io
import json
import re
import ssl
import threading
import time
import warnings

try:
    from .android_pairing_api import AndroidPairingAPI
except ImportError:
    from android_pairing_api import AndroidPairingAPI

PREFIX = '/api/android/'
ROUTES = frozenset(PREFIX + name for name in (
    'observation-invite', 'observation-begin', 'observation-camera',
    'observation-imu', 'observation-latest'))
MAX_BODY, MAX_SMALL_BODY, MAX_JPEG = 360000, 8192, 262144
_BEARER = re.compile(r'Bearer ([A-Za-z0-9_-]{43})\Z')


@dataclass(frozen=True)
class Response:
    status: int
    data: dict = field(repr=False)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate field')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('nonfinite number')


def _jpeg(payload, metadata):
    """Decode within pixel/byte bounds, then discard ancillary JPEG metadata."""
    if (type(payload) is not str or len(payload) > 4 * ((MAX_JPEG + 2) // 3)
            or type(metadata) is not dict): raise ValueError('bounded JPEG required')
    raw = base64.b64decode(payload, validate=True)
    if (not 4 <= len(raw) <= MAX_JPEG or not raw.startswith(b'\xff\xd8')
            or not raw.endswith(b'\xff\xd9')
            or base64.b64encode(raw).decode('ascii') != payload): raise ValueError('canonical JPEG required')
    from PIL import Image
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        with Image.open(io.BytesIO(raw)) as image:
            if (image.format != 'JPEG' or not 1 <= image.width <= 1920
                    or not 1 <= image.height <= 1080
                    or type(metadata.get('width')) is not int or type(metadata.get('height')) is not int
                    or (metadata['width'], metadata['height']) != image.size): raise ValueError('JPEG dimensions')
            image.load()
            clean = Image.new('RGB', image.size)  # no EXIF, ICC, comments, GPS or extra frames
            clean.paste(image.convert('RGB'))
            out = io.BytesIO(); clean.save(out, format='JPEG', quality=70); clean.close()
    encoded = out.getvalue()
    if len(encoded) > MAX_JPEG: raise ValueError('sanitized JPEG too large')
    return encoded


class AndroidObservationHTTP:
    def __init__(self, *, owner_authorization, clock_ns=time.monotonic_ns, pairing_api=None):
        if (type(owner_authorization) is not bytes or not owner_authorization.startswith(b'Basic ')
                or not 8 <= len(owner_authorization) <= 512): raise ValueError('server-owned owner authorization required')
        self._owner = owner_authorization
        self.api = pairing_api or AndroidPairingAPI(clock_ns=clock_ns)
        self._lock = self.api._lock  # shared pairing/complete/consent serialization
        self.readers = threading.BoundedSemaphore(8)
        self._grant = None  # challenge digest, invitation expiry, maximum capabilities
        self._bound = None  # RAM session credential, epoch, maxima, begun

    @staticmethod
    def error(status):
        return Response(status, {'error': 'Observation request not accepted.',
                                 'capture_enabled': False, 'localization_authority': False})

    def _maintain(self):
        self.api.maintenance()  # clock rollback is observed even on rejected input
        now, invitation = self.api._now(), self.api.coordinator.invitation
        if (self._grant is not None and (now >= self._grant[1] or invitation is None
                or not hmac.compare_digest(self._digest(invitation.challenge), self._grant[0]))): self._grant = None
        if self._bound is not None and self.api.status(self._bound[0], self._bound[1]) is None: self._bound = None

    @staticmethod
    def _digest(value): return hashlib.sha256(value.encode('ascii')).digest()

    def bind_pairing(self, token, epoch, challenge):
        # Called immediately after complete while holding the shared API lock.
        with self._lock:
            grant, self._grant, self._bound = self._grant, None, None
            if (grant is None or type(challenge) is not str
                    or not hmac.compare_digest(self._digest(challenge), grant[0])
                    or self.api._now() >= grant[1] or self.api.status(token, epoch) is None): return False
            self._bound = (token, epoch, grant[2], grant[3], False)
            return True

    def clear(self):
        with self._lock: self._grant = self._bound = None

    def _auth(self, authorization, data):
        match = _BEARER.fullmatch(authorization)
        if (match is None or self._bound is None or type(data.get('epoch')) is not int
                or data['epoch'] != self._bound[1]
                or not hmac.compare_digest(match.group(1), self._bound[0])): return None
        return self._bound

    def dispatch(self, method, path, authorization, body, *, secure_transport):
        with self._lock:
            self._maintain()
            if path not in ROUTES: return self.error(404)
            if secure_transport is not True: return self.error(403)
            if method != 'POST': return self.error(405)
            limit = MAX_BODY if path == PREFIX + 'observation-camera' else MAX_SMALL_BODY
            if type(body) is not bytes or not 0 < len(body) <= limit: return self.error(413)
            try: data = json.loads(body.decode('utf-8'), object_pairs_hook=_object, parse_constant=_constant)
            except (ValueError, UnicodeError, RecursionError): return self.error(400)
            if type(data) is not dict: return self.error(400)
            if type(authorization) is not str or len(authorization) > 512: return self.error(401)
            name = path[len(PREFIX):]
            if name in ('observation-invite', 'observation-latest'):
                if not hmac.compare_digest(authorization.encode('utf-8'), self._owner): return self.error(401)
            if name == 'observation-invite':
                if (set(data) != {'camera', 'imu'} or type(data['camera']) is not bool
                        or type(data['imu']) is not bool or not (data['camera'] or data['imu'])): return self.error(400)
                self.clear()
                try: invitation = self.api.invite(owner_authenticated=True)
                except ValueError: return self.error(409)
                self._grant = (self._digest(invitation['challenge']), invitation['expires_ns'], data['camera'], data['imu'])
                return Response(200, {'challenge': invitation['challenge'], 'invitation_ttl_ms': 30000, 'capture_enabled': False})
            if name == 'observation-latest':
                if set(data) != {'kind'} or data['kind'] not in ('camera', 'imu'): return self.error(400)
                kind = data['kind']
                base = {'available': False, 'kind': kind, 'qualified': False, 'localization_authority': False}
                session = self.api.coordinator.session
                if self._bound is None or not self._bound[4] or session is None: return Response(200, base)
                token, epoch, _, _, _ = self._bound
                record = session.read(kind, token=token, epoch=epoch, now_ns=self.api._now())
                if record is None: return Response(200, base)
                payload = (base64.b64encode(record.payload).decode('ascii') if kind == 'camera'
                           else {key: list(value) for key, value in record.payload.items()})
                return Response(200, dict(base, available=True, seq=record.seq, capture_ns=record.capture_ns,
                    age_ns=record.age_ns, metadata=dict(record.metadata), payload=payload))
            bound = self._auth(authorization, data)
            if bound is None: return self.error(401)
            token, epoch, camera, imu, begun = bound
            if name == 'observation-begin':
                if (set(data) != {'epoch', 'camera', 'imu'} or type(data['camera']) is not bool
                        or type(data['imu']) is not bool or not (data['camera'] or data['imu'])): return self.error(400)
                if begun: return self.error(409)
                if (data['camera'] and not camera) or (data['imu'] and not imu): return self.error(403)
                result = self.api.consent(token, epoch, owner_authenticated=True, camera=data['camera'], imu=data['imu'])
                if result is None: return self.error(409)
                self._bound = (token, result['epoch'], data['camera'], data['imu'], True)
                return Response(200, {'epoch': result['epoch'], 'camera_consent': data['camera'],
                    'imu_consent': data['imu'], 'capture_enabled': True, 'localization_authority': False})
            if set(data) != {'epoch', 'seq', 'capture_ns', 'payload', 'metadata'}: return self.error(400)
            kind = 'camera' if name == 'observation-camera' else 'imu'
            if not begun or not (camera if kind == 'camera' else imu): return self.error(403)
            packet = {key: value for key, value in data.items() if key != 'epoch'}
            if kind == 'camera':
                try: packet['payload'] = _jpeg(packet['payload'], packet['metadata'])
                except Exception: return self.error(400)  # missing decoder also fails closed
            if not self.api.observe(kind, token=token, epoch=epoch, payload=packet): return self.error(409)
            return Response(200, {'accepted': True, 'kind': kind, 'qualified': False, 'localization_authority': False})


def handle(handler):
    if not handler.path.startswith('/api/android/observation-'): return False
    transport = getattr(handler.server, 'android_observation_http', None)
    if transport is None:
        handler.reply(404, json.dumps(AndroidObservationHTTP.error(404).data).encode(), 'application/json'); return True
    acquired = False
    try:
        with transport._lock: transport._maintain()
        if handler.path not in ROUTES: response = transport.error(404)
        elif not isinstance(handler.connection, ssl.SSLSocket): response = transport.error(403)
        elif handler.command != 'POST': response = transport.error(405)
        elif not transport.readers.acquire(blocking=False): response = transport.error(429)
        else:
            acquired = True
            values = handler.headers
            lengths, auth = values.get_all('Content-Length', []), values.get_all('Authorization', [])
            framing = (len(lengths) == 1 and re.fullmatch(r'[0-9]{1,6}', lengths[0]) is not None
                and len(auth) <= 1 and not values.get_all('Transfer-Encoding', [])
                and not values.get_all('Origin', []) and values.get_all('Content-Type', []) == ['application/json']
                and values.get_all('X-Toto-Request', []) == ['1'])
            if not framing: response = transport.error(400)
            else:
                length = int(lengths[0])
                limit = MAX_BODY if handler.path == PREFIX + 'observation-camera' else MAX_SMALL_BODY
                if not 0 < length <= limit: response = transport.error(413)
                else:
                    previous = handler.connection.gettimeout()
                    deadline, size, chunks = time.monotonic() + (2.0 if previous is None else min(2.0, previous)), 0, []
                    try:
                        while size < length:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0: raise TimeoutError()
                            handler.connection.settimeout(remaining)
                            chunk = handler.rfile.read1(length - size)
                            if not chunk: break
                            chunks.append(chunk); size += len(chunk)
                        if time.monotonic() >= deadline: raise TimeoutError()
                        response = (transport.error(400) if size != length else transport.dispatch(
                            handler.command, handler.path, auth[0] if auth else '', b''.join(chunks), secure_transport=True))
                    finally: handler.connection.settimeout(previous)
        handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(), 'application/json')
    except (OSError, ValueError, OverflowError):
        try: handler.reply(400, json.dumps(transport.error(400).data).encode(), 'application/json')
        except OSError: pass
    finally:
        if acquired: transport.readers.release()
    return True
