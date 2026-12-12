"""Explicit owner-granted, RAM-only read access to screen expressions.

No pairing schema, observation consent, publisher ticket or actuator is changed.
All grants are serialized with the existing pairing coordinator's lock.
"""
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import re
import ssl
import threading
import time
try:
    from .android_pairing_api import AndroidPairingAPI
    from .presentation_bridge import PresentationBridge, CATALOG_REVISION
except ImportError:
    from android_pairing_api import AndroidPairingAPI
    from presentation_bridge import PresentationBridge, CATALOG_REVISION

PREFIX = '/api/android/expression-'
ROUTES = frozenset(PREFIX + name for name in ('status', 'grant', 'revoke', 'begin', 'latest'))
MAX_BODY, MAX_SEQ = 8192, (1 << 63) - 1
_BEARER = re.compile(r'Bearer ([A-Za-z0-9_-]{43})\Z')


@dataclass(frozen=True)
class Response:
    status: int
    data: dict = field(repr=False)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('nonfinite number')


class AndroidExpressionHTTP:
    def __init__(self, *, owner_authorization, pairing_api, bridge):
        if (type(owner_authorization) is not bytes or not owner_authorization.startswith(b'Basic ')
                or not 8 <= len(owner_authorization) <= 512):
            raise ValueError('server-owned authorization required')
        if type(pairing_api) is not AndroidPairingAPI or type(bridge) is not PresentationBridge:
            raise ValueError('shared pairing API and trusted bridge required')
        self._owner, self.api, self.bridge = owner_authorization, pairing_api, bridge
        self._lock = pairing_api._lock
        self.readers = threading.BoundedSemaphore(2)
        # Exact session identity, credential DIGEST, epoch, begun, read sequence,
        # and pairing-capability lifecycle generation.
        # The coordinator deliberately retains no raw token; neither do we.
        self._grant = None
        self._observed_generation = pairing_api.capability_generation
        self._approval_revision = 0

    @staticmethod
    def error(status):
        return Response(status, {'error': 'Expression request not accepted.',
                                 'expression_only': True, 'motion_enabled': False})

    def _maintain(self):
        self.api.maintenance()
        if self.api.capability_generation != self._observed_generation:
            self._observed_generation = self.api.capability_generation
            self._approval_revision += 1
            self._grant = None
        grant, session = self._grant, self.api.coordinator.session
        if grant is not None:
            valid = (self.api.capability_generation == grant[5]
                     and session is grant[0] and session.epoch == grant[2]
                     and type(session._digest) is bytes
                     and hmac.compare_digest(session._digest, grant[1])
                     and session.status(now_ns=self.api._now())['active'] is True)
            if not valid:
                self._grant = None
                self._approval_revision += 1

    def _owner_status(self):
        """Non-secret metadata only; no lease renewal or sensor read/consent."""
        session = self.api.coordinator.session
        now = self.api._now()
        active = session is not None and session.status(now_ns=now)['active'] is True
        remaining = max(0, min(30000, (session._cal.expires_ns-now)//1_000_000)) if active else 0
        if remaining <= 0:
            active = False
        return Response(200, dict(schema=1, epoch=session.epoch if active else None,
            approval_revision=self._approval_revision, granted=active and self._grant is not None,
            begun=active and self._grant is not None and self._grant[3],
            lease_remaining_ms=remaining if active else 0,
            expression_only=True, motion_enabled=False))

    def dispatch(self, method, path, authorization, body, *, secure_transport):
        with self._lock:
            try:
                self._maintain()
            except ValueError:
                self._grant = None
                return self.error(503)
            if path not in ROUTES:
                return self.error(404)
            if secure_transport is not True:
                return self.error(403)
            if method != 'POST':
                return self.error(405)
            if type(body) is not bytes or not 0 < len(body) <= MAX_BODY:
                return self.error(413)
            if type(authorization) is not str or len(authorization) > 512:
                return self.error(401)
            try:
                data = json.loads(body.decode('utf-8'), object_pairs_hook=_object,
                                  parse_constant=_constant)
                owner = hmac.compare_digest(authorization.encode('utf-8'), self._owner)
            except (ValueError, UnicodeError, RecursionError):
                return self.error(400)
            if type(data) is not dict:
                return self.error(400)
            name = path[len(PREFIX):]
            if name in ('status', 'grant', 'revoke'):
                if not owner:
                    return self.error(401)
                if name == 'status':
                    return self.error(400) if data else self._owner_status()
                if name == 'revoke':
                    if data:
                        return self.error(400)
                    self._grant = None
                    self._approval_revision += 1
                    return Response(200, dict(schema=1, revoked=True,
                                              expression_only=True, motion_enabled=False))
                if (set(data) != {'epoch', 'approval_revision'} or type(data['epoch']) is not int
                        or not 1 <= data['epoch'] <= MAX_SEQ or type(data['approval_revision']) is not int
                        or not 0 <= data['approval_revision'] <= MAX_SEQ):
                    return self.error(400)
                session = self.api.coordinator.session
                if (data['approval_revision'] != self._approval_revision or session is None or session.epoch != data['epoch'] or
                        not session.status(now_ns=self.api._now())['active']):
                    return self.error(409)
                self._grant = (session, session._digest, session.epoch, False, 0, self.api.capability_generation)
                self._approval_revision += 1
                return Response(200, dict(schema=1, epoch=session.epoch, granted=True,
                                          expression_only=True, motion_enabled=False))
            match = _BEARER.fullmatch(authorization)
            if match is None:
                return self.error(401)
            expected = {'epoch'} if name == 'begin' else {'epoch', 'sequence'}
            if set(data) != expected or type(data['epoch']) is not int or not 1 <= data['epoch'] <= MAX_SEQ:
                return self.error(400)
            grant = self._grant
            digest = hashlib.sha256(match.group(1).encode('ascii')).digest()
            if (grant is None or grant[2] != data['epoch'] or
                    not hmac.compare_digest(grant[1], digest) or
                    self.api.status(match.group(1), data['epoch']) is None):
                return self.error(401)
            if name == 'begin':
                if grant[3]:
                    return self.error(409)
                self._grant = (*grant[:3], True, 0, grant[5])
                return Response(200, dict(schema=1, epoch=grant[2], active=True,
                                          expression_only=True, motion_enabled=False))
            sequence = data['sequence']
            if type(sequence) is not int or not 1 <= sequence <= MAX_SEQ:
                return self.error(400)
            if not grant[3] or sequence <= grant[4]:
                return self.error(409)
            self._grant = (*grant[:3], True, sequence, grant[5])
            owns, reaction, source_left = self.bridge.snapshot_for_phone()
            return Response(200, dict(schema=1, epoch=grant[2], sequence=sequence,
                catalog_revision=CATALOG_REVISION, reaction=reaction if owns else None,
                source_remaining_ms=source_left if owns else 0,
                expression_only=True, motion_enabled=False))


def _reply(handler, response):
    handler.close_connection = True
    handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(), 'application/json')


def handle(handler):
    if not handler.path.startswith(PREFIX):
        return False
    transport = getattr(handler.server, 'android_expression_http', None)
    if transport is None:
        _reply(handler, AndroidExpressionHTTP.error(404))
        return True
    acquired = False
    try:
        with transport._lock:
            transport._maintain()
        if handler.path not in ROUTES:
            response = transport.error(404)
        elif not isinstance(handler.connection, ssl.SSLSocket):
            response = transport.error(403)
        elif handler.command != 'POST':
            response = transport.error(405)
        elif not transport.readers.acquire(blocking=False):
            response = transport.error(429)
        else:
            acquired = True
            h = handler.headers
            lengths, auth = h.get_all('Content-Length', []), h.get_all('Authorization', [])
            valid = (len(lengths) == 1 and re.fullmatch(r'[0-9]{1,5}', lengths[0])
                     and len(auth) == 1 and len(auth[0]) <= 512
                     and not h.get_all('Transfer-Encoding', []) and not h.get_all('Origin', [])
                     and h.get_all('Content-Type', []) == ['application/json']
                     and h.get_all('X-Toto-Request', []) == ['1'])
            if not valid:
                response = transport.error(400)
            elif not 0 < int(lengths[0]) <= MAX_BODY:
                response = transport.error(413)
            else:
                previous = handler.connection.gettimeout()
                deadline = time.monotonic() + (2.0 if previous is None else min(2.0, previous))
                size, chunks, length = 0, [], int(lengths[0])
                try:
                    while size < length:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError('body deadline')
                        handler.connection.settimeout(remaining)
                        chunk = handler.rfile.read1(length - size)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        size += len(chunk)
                    if time.monotonic() >= deadline:
                        raise TimeoutError('body deadline')
                    response = (transport.dispatch(handler.command, handler.path, auth[0], b''.join(chunks),
                                secure_transport=True) if size == length else transport.error(400))
                finally:
                    handler.connection.settimeout(previous)
        _reply(handler, response)
    except (OSError, ValueError, UnicodeError, RecursionError, OverflowError):
        try:
            _reply(handler, transport.error(400))
        except OSError:
            pass
    finally:
        if acquired:
            transport.readers.release()
    return True
