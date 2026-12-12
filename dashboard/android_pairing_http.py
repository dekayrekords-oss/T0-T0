"""Opt-in pairing-only HTTP boundary. Importing this module opens nothing.

The hosting handler supplies actual TLS-socket evidence and the authenticated
owner header. QR possession permits only a short, sensor-disabled handshake.
No sensor, permission, neck, navigation, or identity authority is exposed here.
"""
from dataclasses import dataclass, field
import hmac
import json
import re
import threading
import time

try:
    from .android_pairing_api import AndroidPairingAPI
except ImportError:
    from android_pairing_api import AndroidPairingAPI

PREFIX = '/api/android/'
MAX_BODY = 8192
BODY_TIMEOUT_S = 2.0
ROUTES = frozenset(PREFIX + name for name in
                   ('invite', 'present', 'complete', 'status', 'disconnect', 'revoke'))
_BEARER = re.compile(r'Bearer ([A-Za-z0-9_-]{43})\Z')


@dataclass(frozen=True)
class Response:
    status: int
    data: dict = field(repr=False)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON field')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('non-finite JSON number')


class AndroidPairingHTTP:
    """One server-owned coordinator, bounded concurrent readers, no sockets.

    Status confirms only the short RAM pairing session. A successful handshake
    is neither continuous liveness nor Android permission/calibration evidence.
    The default session calibration expires after 30 seconds; renewal/capture
    are deliberately not available in this first transport.
    """
    def __init__(self, *, owner_authorization, clock_ns=time.monotonic_ns,
                 observation_bind=None, observation_clear=None):
        if (type(owner_authorization) is not bytes
                or not owner_authorization.startswith(b'Basic ')
                or not 8 <= len(owner_authorization) <= 512):
            raise ValueError('server-owned owner authorization required')
        self._owner = owner_authorization
        self.api = AndroidPairingAPI(clock_ns=clock_ns)
        self.readers = threading.BoundedSemaphore(8)
        self._observation_bind = observation_bind
        self._observation_clear = observation_clear

    @staticmethod
    def error(status):
        # Deliberately no challenge, token, supplied body, or exception details.
        return Response(status, {'error': 'Pairing request not accepted.',
                                 'capture_enabled': False,
                                 'localization_authority': False})

    def dispatch(self, method, path, authorization, body, *, secure_transport):
        with self.api._lock:
            return self._dispatch(method, path, authorization, body, secure_transport=secure_transport)

    def _dispatch(self, method, path, authorization, body, *, secure_transport):
        self.api.maintenance()
        if path not in ROUTES:
            return self.error(404)
        if secure_transport is not True:
            return self.error(403)
        if method != 'POST':
            return self.error(405)
        if type(body) is not bytes or not 0 < len(body) <= MAX_BODY:
            return self.error(413)
        try:
            data = json.loads(body.decode('utf-8'), object_pairs_hook=_object,
                              parse_constant=_constant)
        except (ValueError, UnicodeError, RecursionError):
            return self.error(400)
        if type(data) is not dict:
            return self.error(400)
        if type(authorization) is not str or len(authorization) > 512:
            return self.error(401)
        name = path[len(PREFIX):]
        if name in ('invite', 'revoke'):
            if not hmac.compare_digest(authorization.encode('utf-8'), self._owner):
                return self.error(401)
            if data:
                return self.error(400)
            if name == 'invite':
                if self._observation_clear is not None: self._observation_clear()
                try:
                    result = self.api.invite(owner_authenticated=True)
                except ValueError:
                    return self.error(409)
                # Server monotonic timestamps stay on server. A phone starts
                # its own local QR bound; this TTL is descriptive, not a clock.
                return Response(200, {'challenge': result['challenge'],
                                      'invitation_ttl_ms': 30000,
                                      'capture_enabled': False})
            self.api.revoke(owner_authenticated=True)
            if self._observation_clear is not None: self._observation_clear()
            return Response(200, {'revoked': True, 'capture_enabled': False})
        if name in ('present', 'complete'):
            # The phone never needs the owner's dashboard password. Reject
            # ambient owner/Bearer credentials instead of broadening authority.
            if authorization:
                return self.error(401)
            if name == 'present':
                if set(data) != {'challenge'}:
                    return self.error(400)
                result = self.api.present(data)
                if result is None:
                    return self.error(409)
                return Response(200, {'exchange_id': result['exchange_id'],
                                      'challenge': result['challenge']})
            if (set(data) != {'exchange_id', 'challenge', 'client_times', 'camera', 'imu'}
                    or data['camera'] is not False or data['imu'] is not False):
                return self.error(400)
            result = self.api.complete(data)  # No owner evidence, sensors OFF.
            if result is None: return self.error(409)
            if self._observation_bind is not None:
                self._observation_bind(result['token'], result['epoch'], data['challenge'])
            return Response(200, result)
        match = _BEARER.fullmatch(authorization)
        if match is None:
            return self.error(401)
        if set(data) != {'epoch'} or type(data['epoch']) is not int or data['epoch'] < 1:
            return self.error(400)
        token, epoch = match.group(1), data['epoch']
        if name == 'status':
            status = self.api.status(token, epoch)
            if status is None or not status['active']:
                return self.error(401)
            enabled = status['camera_consent'] or status['imu_consent']
            return Response(200, dict(status, capture_enabled=enabled,
                                      handshake_only=not enabled))
        accepted = self.api.disconnect(token, epoch)
        if accepted and self._observation_clear is not None: self._observation_clear()
        return (Response(200, {'disconnected': True, 'capture_enabled': False})
                if accepted else self.error(401))


def handle(handler):
    """Serve a reserved route through an explicitly installed transport.

    Body admission is bounded BEFORE reading. Duplicate/framing headers are
    rejected; HTTP/1.0 hosting closes the connection, so trailing bytes cannot
    be reinterpreted as a second privileged request. There is no CORS support.
    """
    if not handler.path.startswith('/api/android'):
        return False
    transport = getattr(handler.server, 'android_pairing_http', None)
    if transport is None:
        _reply(handler, AndroidPairingHTTP.error(404))
        return True
    try:
        # Invalid requests still advance the trusted-clock rollback latch.
        transport.api.maintenance()
    except ValueError:
        _reply(handler, transport.error(503))
        return True
    if not transport.readers.acquire(blocking=False):
        _reply(handler, transport.error(429))
        return True
    try:
        import ssl
        if handler.path not in ROUTES:
            response = transport.error(404)
        elif not isinstance(handler.connection, ssl.SSLSocket):
            response = transport.error(403)
        elif handler.command != 'POST':
            response = transport.error(405)
        else:
            previous_timeout = handler.connection.gettimeout()
            try:
                authorization = handler.headers.get_all('Authorization', [])
                lengths = handler.headers.get_all('Content-Length', [])
                content_types = handler.headers.get_all('Content-Type', [])
                markers = handler.headers.get_all('X-Toto-Request', [])
                framing_ok = (len(authorization) <= 1 and len(lengths) == 1
                    and re.fullmatch(r'[0-9]{1,5}', lengths[0]) is not None
                    and not handler.headers.get_all('Transfer-Encoding', [])
                    and not handler.headers.get_all('Origin', [])
                    and content_types == ['application/json'] and markers == ['1'])
                if not framing_ok:
                    response = transport.error(400)
                elif not 0 < int(lengths[0]) <= MAX_BODY:
                    response = transport.error(413)
                else:
                    length = int(lengths[0])
                    # A per-read timeout alone lets a trickling peer retain a
                    # slot. read1 does at most one underlying buffered read;
                    # recompute the remaining ABSOLUTE budget on each chunk.
                    budget = BODY_TIMEOUT_S if previous_timeout is None else min(BODY_TIMEOUT_S, previous_timeout)
                    deadline = time.monotonic() + budget
                    chunks, size = [], 0
                    while size < length:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError('pairing body deadline')
                        handler.connection.settimeout(remaining)
                        chunk = handler.rfile.read1(length - size)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        size += len(chunk)
                    body = b''.join(chunks)
                    if time.monotonic() >= deadline:
                        raise TimeoutError('pairing body deadline')
                    if len(body) != length:
                        response = transport.error(400)
                    else:
                        response = transport.dispatch(handler.command, handler.path,
                            authorization[0] if authorization else '', body,
                            secure_transport=isinstance(handler.connection, ssl.SSLSocket))
            except (OSError, ValueError, RecursionError):
                response = transport.error(400)
            finally:
                handler.connection.settimeout(previous_timeout)
        _reply(handler, response)
    finally:
        transport.readers.release()
    return True


def _reply(handler, response):
    handler.close_connection = True
    handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(),
                  'application/json')
