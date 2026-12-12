"""Owner browser gateway for explicit phone pairing and screen approval.

Native Android routes keep rejecting Origin headers. This separate gateway
accepts only configured exact HTTPS origins, authenticated owner requests and
five fixed operations; it never accepts a phone token or an arbitrary route.
"""
import hmac
import json
import re
import ssl
import threading
import time
from urllib.parse import urlsplit

from android_pairing_http import AndroidPairingHTTP, _object, _constant
from android_expression_http import AndroidExpressionHTTP
from android_observation_http import AndroidObservationHTTP

PREFIX = '/api/companion/phone-link/'
ROUTES = frozenset(PREFIX + name for name in ('status', 'invite', 'grant', 'revoke', 'revoke-pairing'))
MAX_BODY = 4096


def origins(values):
    """Configuration only; never derive browser trust from a request Host."""
    if type(values) not in (tuple, list) or not 0 < len(values) <= 16:
        raise ValueError('explicit HTTPS origins required')
    checked = []
    for value in values:
        if (type(value) is not str or len(value) > 256 or not value.isascii()
                or any(ord(char) <= 32 or ord(char) == 127 for char in value)
                or '\\' in value or '%' in value):
            raise ValueError('invalid owner origin')
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.path or parsed.query or parsed.fragment
                or value != 'https://' + parsed.netloc or parsed.port == 0):
            raise ValueError('exact HTTPS origin required')
        checked.append(value)
    return frozenset(checked)


class PhoneLinkHTTP:
    def __init__(self, *, owner_authorization, pairing, allowed_origins, expression=None, observation=None):
        if (type(owner_authorization) is not bytes or not owner_authorization.startswith(b'Basic ')
                or not 8 <= len(owner_authorization) <= 512 or type(pairing) is not AndroidPairingHTTP):
            raise ValueError('trusted owner pairing required')
        if expression is not None and (type(expression) is not AndroidExpressionHTTP or expression.api is not pairing.api):
            raise ValueError('shared expression pairing required')
        if observation is not None and (type(observation) is not AndroidObservationHTTP or observation.api is not pairing.api):
            raise ValueError('shared observation pairing required')
        self._owner, self.pairing, self.expression, self.observation = owner_authorization, pairing, expression, observation
        self.origins = origins(allowed_origins)
        self.readers = threading.BoundedSemaphore(2)

    @staticmethod
    def error(status):
        return AndroidExpressionHTTP.error(status)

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
        except (ValueError, UnicodeError, RecursionError):
            return self.error(400)
        if type(data) is not dict:
            return self.error(400)
        name = path[len(PREFIX):]
        if name == 'invite':
            if set(data) != {'camera', 'imu'} or any(type(data[key]) is not bool for key in data):
                return self.error(400)
            if data['camera'] or data['imu']:
                if self.observation is None:
                    return self.error(404)
                return self.observation.dispatch('POST', '/api/android/observation-invite', authorization,
                    body, secure_transport=True)
            return self.pairing.dispatch('POST', '/api/android/invite', authorization, b'{}', secure_transport=True)
        if name == 'revoke-pairing':
            if data:
                return self.error(400)
            return self.pairing.dispatch('POST', '/api/android/revoke', authorization, b'{}', secure_transport=True)
        if self.expression is None:
            return self.error(404)
        return self.expression.dispatch('POST', '/api/android/expression-' + name, authorization,
            body, secure_transport=True)


def _reply(handler, response):
    handler.close_connection = True
    handler.reply(response.status, json.dumps(response.data, allow_nan=False).encode(), 'application/json')


def handle(handler):
    if not handler.path.startswith(PREFIX):
        return False
    transport = getattr(handler.server, 'phone_link_http', None)
    if transport is None:
        _reply(handler, PhoneLinkHTTP.error(404))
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
                            raise TimeoutError('owner body deadline')
                        handler.connection.settimeout(left)
                        chunk = handler.rfile.read1(length-size)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        size += len(chunk)
                    if time.monotonic() >= deadline:
                        raise TimeoutError('owner body deadline')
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
