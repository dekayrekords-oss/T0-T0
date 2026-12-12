"""Opt-in, metadata-only presentation bridge; no device or action authority.

The existing authenticated dashboard owns this boundary. One-use server tickets
bound in-flight age without importing another host's monotonic timestamps.
Constructing it opens no sockets, credentials, files, or background workers.
"""
from dataclasses import dataclass
import hmac
import json
import re
import ssl
import threading
import time

from presentation_bridge import PresentationBridge

PREFIX = '/api/companion/presentation/'
ROUTES = frozenset(PREFIX + part for part in ('begin', 'commit'))
MAX_BODY = 1024
BODY_TIMEOUT_S = 1.0


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('non-finite value')


@dataclass(frozen=True)
class Response:
    status: int
    data: dict


class PresentationHTTP:
    def __init__(self, *, owner_authorization, bridge=None):
        if (type(owner_authorization) is not bytes or
                not owner_authorization.startswith(b'Basic ') or
                not 8 <= len(owner_authorization) <= 512):
            raise ValueError('server-owned authorization required')
        if bridge is not None and type(bridge) is not PresentationBridge:
            raise ValueError('trusted bridge required')
        self._owner = owner_authorization
        self.bridge = bridge if bridge is not None else PresentationBridge()
        self.readers = threading.BoundedSemaphore(2)

    @staticmethod
    def error(status):
        return Response(status, {'error': 'Presentation update not accepted.',
                                 'expression_only': True, 'motion_enabled': False})

    def snapshot(self):
        return self.bridge.snapshot()

    def dispatch(self, method, path, authorization, body, *, secure_transport):
        if path not in ROUTES:
            return self.error(404)
        if secure_transport is not True:
            return self.error(403)
        if type(authorization) is not str or len(authorization) > 512:
            return self.error(401)
        try:
            authorized = hmac.compare_digest(authorization.encode('utf-8'), self._owner)
        except UnicodeError:
            authorized = False
        if not authorized:
            return self.error(401)
        if method != 'POST':
            return self.error(405)
        if type(body) is not bytes or not 0 < len(body) <= MAX_BODY:
            return self.error(413)
        try:
            data = json.loads(body.decode('utf-8'), object_pairs_hook=_object,
                              parse_constant=_constant)
            result = (self.bridge.begin(data) if path == PREFIX + 'begin'
                      else self.bridge.commit(data))
        except (ValueError, UnicodeError, RecursionError, OverflowError):
            return self.error(400)
        return Response(200, result)

    def handle(self, handler):
        """Bound framing/body before dispatch; the host supplies actual TLS."""
        if not self.readers.acquire(blocking=False):
            return self._reply(handler, self.error(429))
        old_timeout = handler.connection.gettimeout()
        try:
            if handler.path not in ROUTES:
                response = self.error(404)
            elif not isinstance(handler.connection, ssl.SSLSocket):
                response = self.error(403)
            elif handler.command != 'POST':
                response = self.error(405)
            else:
                auth = handler.headers.get_all('Authorization', [])
                lengths = handler.headers.get_all('Content-Length', [])
                if (len(auth) != 1 or len(auth[0]) > 512 or
                        not hmac.compare_digest(auth[0].encode('utf-8'), self._owner)):
                    response = self.error(401)
                elif (len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,4}', lengths[0]) or
                      handler.headers.get_all('Transfer-Encoding', []) or
                      handler.headers.get_all('Origin', []) or
                      handler.headers.get_all('Content-Type', []) != ['application/json'] or
                      handler.headers.get_all('X-Toto-Request', []) != ['1']):
                    response = self.error(400)
                elif not 0 < int(lengths[0]) <= MAX_BODY:
                    response = self.error(413)
                else:
                    length = int(lengths[0])
                    budget = BODY_TIMEOUT_S if old_timeout is None else min(BODY_TIMEOUT_S, old_timeout)
                    deadline = time.monotonic() + budget
                    chunks, size = [], 0
                    while size < length:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError('presentation body deadline')
                        handler.connection.settimeout(remaining)
                        chunk = handler.rfile.read1(length - size)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        size += len(chunk)
                    if time.monotonic() >= deadline:
                        raise TimeoutError('presentation body deadline')
                    response = (self.dispatch(handler.command, handler.path, auth[0], b''.join(chunks),
                                              secure_transport=True) if size == length else self.error(400))
        except (OSError, ValueError, RecursionError, OverflowError):
            response = self.error(400)
        finally:
            try:
                handler.connection.settimeout(old_timeout)
            except OSError:
                pass
            finally:
                self.readers.release()
        return self._reply(handler, response)

    @staticmethod
    def _reply(handler, response):
        handler.close_connection = True
        handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(),
                      'application/json')


def configure(server, enabled=False):
    """Explicit startup opt-in; never install a bridge for truthy substitutes."""
    if type(enabled) is not bool:
        raise ValueError('explicit bridge selection required')
    if enabled:
        server.presentation_bridge_http = PresentationHTTP(owner_authorization=server.authorization)
