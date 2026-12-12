"""Explicit owner browser access to RAM-only curiosity; no actuator/audio path."""
import hmac
import json
import re
import ssl
import threading
import time
from dataclasses import dataclass, field

from curiosity_runtime import CuriosityRuntime, CuriosityConflict
from phone_link_http import origins

PREFIX = '/api/companion/curiosity/'
ROUTES = frozenset(PREFIX + name for name in
                   ('start', 'pulse', 'poll', 'accept', 'dismiss', 'stop', 'cancel', 'revoke'))
MAX_BODY = 4096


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
    raise ValueError('non-finite JSON')


class CuriosityHTTP:
    def __init__(self, *, owner_authorization, allowed_origins, runtime):
        if (type(owner_authorization) is not bytes or not owner_authorization.startswith(b'Basic ')
                or not 8 <= len(owner_authorization) <= 512 or type(runtime) is not CuriosityRuntime):
            raise ValueError('trusted owner and runtime required')
        self._owner, self.runtime = owner_authorization, runtime
        self.origins = origins(allowed_origins)
        self.readers = threading.BoundedSemaphore(2)

    @staticmethod
    def error(code):
        return Response(code, {'error': {400: 'Invalid curiosity request', 401: 'Unauthorized',
            403: 'Trusted owner HTTPS origin required', 404: 'Curiosity is not enabled',
            405: 'POST required', 409: 'Curiosity state changed; stop all before starting again',
            413: 'Request too large', 429: 'Curiosity request busy',
            503: 'Curiosity unavailable'}.get(code, 'Request rejected'),
            'execute': False, 'motion_enabled': False})

    def dispatch(self, method, path, authorization, body, *, secure_transport, origin):
        if path not in ROUTES:
            return self.error(404)
        if secure_transport is not True:
            return self.error(403)
        if method != 'POST':
            return self.error(405)
        if (type(authorization) is not str or len(authorization) > 512
                or not hmac.compare_digest(authorization.encode('utf-8', 'replace'), self._owner)):
            return self.error(401)
        if type(origin) is not str or origin not in self.origins:
            return self.error(403)
        if type(body) is not bytes or not 0 < len(body) <= MAX_BODY:
            return self.error(413)
        try:
            data = json.loads(body.decode('utf-8'), object_pairs_hook=_object, parse_constant=_constant)
            if type(data) is not dict:
                raise ValueError('object required')
            action = path[len(PREFIX):]
            if action == 'start':
                if set(data) != {'consent', 'quiet', 'sleeping', 'topics'} or data['consent'] is not True:
                    raise ValueError('explicit consent required')
                result = self.runtime.start(quiet=data['quiet'], sleeping=data['sleeping'], topics=data['topics'])
            elif action == 'revoke':
                if set(data) != {'consent'} or data['consent'] is not False:
                    raise ValueError('explicit revocation required')
                result = self.runtime.revoke()
            else:
                fields = {'session', 'seq', 'quiet', 'sleeping'}
                if action in ('accept', 'dismiss'):
                    fields.add('token')
                if set(data) != fields:
                    raise ValueError('exact transaction fields required')
                result = self.runtime.transact(action, **data)
            return Response(200, result)
        except CuriosityConflict:
            return self.error(409)
        except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
            return self.error(400)
        except Exception:
            # No exception text, topics, handles or credentials enter the reply/log.
            return self.error(503)


def _reply(handler, response):
    handler.close_connection = True
    handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(), 'application/json')


def handle(handler):
    if not handler.path.startswith(PREFIX):
        return False
    transport = getattr(handler.server, 'curiosity_http', None)
    if transport is None:
        _reply(handler, CuriosityHTTP.error(404))
        return True
    acquired = False
    try:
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
            values = handler.headers
            lengths, auth, source = (values.get_all(name, []) for name in ('Content-Length', 'Authorization', 'Origin'))
            if (len(lengths) != 1 or not re.fullmatch('[0-9]{1,4}', lengths[0])
                    or len(auth) != 1 or len(auth[0]) > 512 or len(source) != 1 or len(source[0]) > 256
                    or values.get_all('Transfer-Encoding', []) or values.get_all('Content-Type', []) != ['application/json']
                    or values.get_all('X-Toto-Request', []) != ['1']):
                response = transport.error(400)
            elif not hmac.compare_digest(auth[0].encode('utf-8', 'replace'), transport._owner):
                response = transport.error(401)
            elif source[0] not in transport.origins:
                response = transport.error(403)
            elif not 0 < int(lengths[0]) <= MAX_BODY:
                response = transport.error(413)
            else:
                previous = handler.connection.gettimeout()
                deadline = time.monotonic() + (2.0 if previous is None else min(2.0, previous))
                length, size, chunks = int(lengths[0]), 0, []
                try:
                    while size < length:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            raise TimeoutError('curiosity body deadline')
                        handler.connection.settimeout(left)
                        chunk = handler.rfile.read1(length-size)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        size += len(chunk)
                    if time.monotonic() >= deadline:
                        raise TimeoutError('curiosity body deadline')
                    response = (transport.dispatch(handler.command, handler.path, auth[0], b''.join(chunks),
                        secure_transport=True, origin=source[0]) if size == length else transport.error(400))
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
