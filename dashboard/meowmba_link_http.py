"""Foreground Meowmba sensing/face-compute sessions. No actuator or pose authority.

Phone timestamps are descriptive only: freshness uses this server's receipt clock.
The moving neck makes phone axes different from base axes. Records are RAM-only,
latest-only and disappear after two seconds, loss of heartbeat, revoke or expiry.
"""
import base64
import hashlib
import hmac
import json
import math
import re
import secrets
import ssl
import threading
import time
from dataclasses import dataclass, field

from android_observation_http import _jpeg, _object, _constant
from phone_link_http import origins

PREFIX = '/api/meowmba/'
OWNER = {'owner/invite', 'owner/status', 'owner/revoke', 'owner/latest'}
PHONE = {'connect', 'status', 'disconnect', 'camera', 'imu', 'vision'}
ROUTES = frozenset(PREFIX + name for name in OWNER | PHONE)
CAPS = {'camera', 'imu', 'vision'}
LEASE = 15 * 60
HEARTBEAT = 12
FRESH = 2


@dataclass(frozen=True)
class Response:
    status: int
    data: dict = field(repr=False)


def capabilities(value):
    return (type(value) is dict and set(value) == CAPS and
            all(type(v) is bool for v in value.values()) and any(value.values()))


def integer(value, low=0, high=2**63-1):
    return type(value) is int and low <= value <= high


def finite(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


class MeowmbaLinkHTTP:
    def __init__(self, *, owner_authorization, allowed_origins, clock=time.monotonic):
        if not isinstance(owner_authorization, bytes) or not owner_authorization.startswith(b'Basic '):
            raise ValueError('owner authentication required')
        self._owner = owner_authorization
        self.origins = origins(allowed_origins)
        self.clock = clock
        self.lock = threading.RLock()
        self.readers = threading.BoundedSemaphore(4)
        self.invitation = None
        self.session = None
        self.last_now = -1
        self.clock_fault = False

    @staticmethod
    def error(code):
        return Response(code, {'error': 'Phone link request not accepted.', 'motion_enabled': False})

    def maintain(self):
        now = self.clock()
        if not math.isfinite(now) or now < 0 or now < self.last_now:
            self.clock_fault = True
        self.last_now = now
        if self.clock_fault:
            self.invitation = self.session = None
            return now
        if self.invitation and now >= self.invitation['until']:
            self.invitation = None
        if self.session:
            s = self.session
            if now >= s['until'] or now - s['heartbeat'] >= HEARTBEAT:
                self.session = None
            else:
                s['latest'] = {k: v for k, v in s['latest'].items() if now-v['received'] < FRESH}
        return now

    def status(self, now):
        s = self.session
        return {'schema': 1, 'active': s is not None, 'motion_enabled': False,
                'lease_ms': max(0, int((s['until']-now)*1000)) if s else 0,
                'capabilities': s['caps'] if s else dict.fromkeys(sorted(CAPS), False),
                'received': {k: {'seq': v['seq'], 'age_ms': int((now-v['received'])*1000)}
                             for k, v in s['latest'].items()} if s else {}}

    def dispatch(self, method, path, authorization, body, *, secure_transport, origin=None):
        with self.lock:
            now = self.maintain()
            if self.clock_fault: return self.error(503)
            if path not in ROUTES: return self.error(404)
            name = path[len(PREFIX):]
            if secure_transport is not True: return self.error(403)
            if method != 'POST': return self.error(405)
            if type(authorization) is not str or len(authorization) > 512: return self.error(401)
            if name in OWNER:
                if not hmac.compare_digest(authorization.encode('utf-8'), self._owner): return self.error(401)
                if origin not in self.origins: return self.error(403)
            elif origin is not None: return self.error(403)
            limit = 360000 if name == 'camera' else 8192
            if type(body) is not bytes or not 0 < len(body) <= limit: return self.error(413)
            try:
                data = json.loads(body.decode(), object_pairs_hook=_object, parse_constant=_constant)
            except (ValueError, UnicodeError, RecursionError): return self.error(400)
            if type(data) is not dict: return self.error(400)
            if name == 'owner/invite':
                if set(data) != {'capabilities'} or not capabilities(data['capabilities']): return self.error(400)
                # A fresh invitation explicitly revokes the previous phone and all its data.
                code = secrets.token_urlsafe(24)
                self.session = None
                self.invitation = {'digest': hashlib.sha256(code.encode()).digest(),
                                   'until': now+60, 'caps': data['capabilities']}
                return Response(200, {'schema': 1, 'code': code, 'invitation_ms': 60000,
                                      'lease_ms': LEASE*1000, 'motion_enabled': False})
            if name == 'owner/revoke':
                if data: return self.error(400)
                self.invitation = self.session = None
                return Response(200, {'revoked': True, 'motion_enabled': False})
            if name == 'owner/status':
                if data: return self.error(400)
                return Response(200, self.status(now))
            if name == 'owner/latest':
                if set(data) != {'kind'} or type(data['kind']) is not str or data['kind'] not in CAPS:
                    return self.error(400)
                record = self.session['latest'].get(data['kind']) if self.session else None
                return Response(200, {'available': record is not None, 'record': record,
                                      'localization_authority': False, 'motion_enabled': False})
            if name == 'connect':
                if (authorization or set(data) != {'code', 'capabilities'} or
                        not capabilities(data['capabilities']) or type(data['code']) is not str or
                        not re.fullmatch(r'[A-Za-z0-9_-]{32}', data['code'])): return self.error(400)
                invite = self.invitation
                if not invite or not hmac.compare_digest(hashlib.sha256(data['code'].encode()).digest(), invite['digest']):
                    return self.error(401)
                if any(on and not invite['caps'][k] for k, on in data['capabilities'].items()): return self.error(403)
                self.invitation = None
                token = secrets.token_urlsafe(32)
                self.session = {'token': token, 'until': now+LEASE, 'heartbeat': now,
                                'caps': data['capabilities'], 'latest': {}, 'seq': {}, 'capture': {}, 'rate': {}}
                return Response(200, dict(self.status(now), token=token))
            s = self.session
            if (s is None or re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}', authorization) is None or
                    not hmac.compare_digest(authorization, 'Bearer '+s['token'])): return self.error(401)
            if name in {'status', 'disconnect'}:
                if data: return self.error(400)
                if name == 'disconnect':
                    self.session = None
                else:
                    s['heartbeat'] = now
                return Response(200, self.status(now))
            if not s['caps'][name]: return self.error(403)
            if set(data) != {'seq', 'capture_ns', 'payload'} or not integer(data['seq'], 1) or not integer(data['capture_ns'], 1):
                return self.error(400)
            if data['seq'] <= s['seq'].get(name, 0) or data['capture_ns'] <= s['capture'].get(name, 0): return self.error(409)
            if now-s['rate'].get(name, -1e9) < (0.8 if name != 'imu' else 0.08): return self.error(429)
            payload = data['payload']
            try:
                if name == 'camera':
                    if type(payload) is not dict or set(payload) != {'jpeg', 'width', 'height', 'rotation'}: raise ValueError()
                    if not integer(payload['rotation'], 0, 270) or payload['rotation'] % 90: raise ValueError()
                    try:
                        raw = _jpeg(payload['jpeg'], payload)
                    except Exception:
                        return self.error(400)  # Decode warnings and missing decoders also fail closed.
                    payload = dict(payload, jpeg=base64.b64encode(raw).decode())
                elif name == 'imu':
                    if type(payload) is not dict or set(payload) != {'acceleration', 'gyro'}: raise ValueError()
                    for key, bound in [('acceleration', 200), ('gyro', 100)]:
                        if type(payload[key]) is not list or len(payload[key]) != 3 or not all(finite(v, -bound, bound) for v in payload[key]): raise ValueError()
                else:
                    if (type(payload) is not dict or set(payload) != {'model', 'width', 'height', 'rotation', 'faces', 'elapsed_ms'} or
                            payload['model'] != 'mlkit-face-v1' or not integer(payload['width'], 1, 1920) or
                            not integer(payload['height'], 1, 1920) or not integer(payload['rotation'], 0, 0) or
                            not integer(payload['elapsed_ms'], 0, 1500) or type(payload['faces']) is not list or len(payload['faces']) > 10): raise ValueError()
                    for face in payload['faces']:
                        if (type(face) is not list or len(face) != 4 or not all(finite(v, 0, 1) for v in face)
                                or face[0] >= face[2] or face[1] >= face[3]): raise ValueError()
            except (ValueError, TypeError, KeyError, OverflowError, OSError, ImportError): return self.error(400)
            s['latest'][name] = dict(data, payload=payload, received=now, frame_id='phone', qualified=False)
            s['seq'][name], s['capture'][name], s['rate'][name] = data['seq'], data['capture_ns'], now
            return Response(200, {'accepted': True, 'kind': name, 'seq': data['seq'], 'motion_enabled': False})


def handle(handler):
    if not handler.path.startswith(PREFIX): return False
    transport = getattr(handler.server, 'meowmba_link_http', None)
    handler.close_connection = True
    response = MeowmbaLinkHTTP.error(404)
    acquired = False
    try:
        if transport is None: pass
        elif handler.path not in ROUTES: pass
        elif not isinstance(handler.connection, ssl.SSLSocket): response = transport.error(403)
        elif handler.command != 'POST': response = transport.error(405)
        elif not transport.readers.acquire(blocking=False): response = transport.error(429)
        else:
            acquired = True
            values = handler.headers
            lengths, auth, source = (values.get_all(n, []) for n in ('Content-Length', 'Authorization', 'Origin'))
            if (len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,6}', lengths[0]) or
                    len(auth) > 1 or len(source) > 1 or values.get_all('Transfer-Encoding', []) or
                    values.get_all('Content-Type', []) != ['application/json'] or
                    values.get_all('X-Toto-Request', []) != ['1']): response = transport.error(400)
            else:
                limit = 360000 if handler.path == PREFIX+'camera' else 8192
                length = int(lengths[0])
                if not 0 < length <= limit: response = transport.error(413)
                else:
                    previous = handler.connection.gettimeout()
                    deadline, size, chunks = time.monotonic()+2, 0, []
                    try:
                        while size < length:
                            left = deadline-time.monotonic()
                            if left <= 0: raise TimeoutError()
                            handler.connection.settimeout(left)
                            chunk = handler.rfile.read1(length-size)
                            if not chunk: break
                            chunks.append(chunk); size += len(chunk)
                        response = (transport.error(400) if size != length or time.monotonic() >= deadline else
                                    transport.dispatch(handler.command, handler.path, auth[0] if auth else '',
                                        b''.join(chunks), secure_transport=True, origin=source[0] if source else None))
                    finally: handler.connection.settimeout(previous)
        handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(), 'application/json')
    except (OSError, ValueError, UnicodeError, OverflowError):
        try: handler.reply(400, b'{"error":"Phone link unavailable."}', 'application/json')
        except OSError: pass
    finally:
        if acquired: transport.readers.release()
    return True
