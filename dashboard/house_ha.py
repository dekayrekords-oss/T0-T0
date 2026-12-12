"""Explicit, read-only Home Assistant API probe; no discovery or background work.

Only GET /api/ is implemented. Success establishes API response, not entity,
integration or whole-home health. Timeouts never establish host-offline state.
Configuration is operator-owned, not a chat field. No token/body/URL is logged.
"""
from dataclasses import dataclass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import threading
import time
from urllib.parse import urlsplit

LIMIT_NS = 2_000_000_000
MAX_NS = 2**63 - 1
BODY_LIMIT = 4096
HEADER_LIMIT = 8192
_LOCAL = tuple(ipaddress.ip_network(v) for v in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16',
    '100.64.0.0/10', '127.0.0.0/8'))
# Fixed internal locations only. An environment/chat value cannot nominate a
# drive or arbitrary credential store. Tests replace this tuple with temp roots.
_CONFIG_ROOTS = (
    '/home/robot/robot-data/house-health-private',
    '/home/server/.config/toto/house-health-private',
    '/opt/development/Documents/ChatGPT/toto/companion-data/house-health-private',
)


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def _object(raw):
    return json.loads(raw.decode('utf-8', errors='strict'), object_pairs_hook=_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid number')))


def _origin(value):
    if type(value) is not str or len(value) > 256:
        raise ValueError('invalid endpoint')
    parts = urlsplit(value)
    address = ipaddress.ip_address(parts.hostname or '')
    if (parts.scheme != 'https' or address.version != 4 or
            not any(address in network for network in _LOCAL) or
            parts.username is not None or parts.password is not None or
            parts.path not in ('', '/') or parts.query or parts.fragment or
            parts.netloc != str(address) + (':' + str(parts.port) if parts.port is not None else '') or
            (parts.port is not None and not 1 <= parts.port <= 65535)):
        raise ValueError('invalid endpoint')
    return str(address), parts.port or 443


def _private_file(path, limit, *, directory_fd=None):
    """Open a bounded regular owned file without following its final symlink."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    fd = os.open(path, flags, dir_fd=directory_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid()) or
                info.st_mode & 0o077 or info.st_size > limit or info.st_nlink != 1):
            raise ValueError('private configuration required')
        raw = os.read(fd, limit + 1)
        after = os.fstat(fd)
        if (len(raw) > limit or len(raw) != after.st_size or
                (info.st_mtime_ns, info.st_size) != (after.st_mtime_ns, after.st_size)):
            raise ValueError('configuration changed')
        return raw
    finally:
        os.close(fd)


def _config_directory(name):
    """Lexical admission BEFORE metadata, then pin a no-symlink directory chain."""
    if type(name) is not str:
        raise ValueError('invalid private configuration')
    path = Path(name)
    if (name != str(path) or path.name != 'config.json' or
            str(path.parent) not in _CONFIG_ROOTS):
        raise ValueError('unapproved configuration location')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open('/', flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        info = os.fstat(directory)
        if (info.st_mode & 0o077 or info.st_uid not in (0, os.geteuid())):
            raise ValueError('private configuration required')
        result, directory = directory, None
        return result
    finally:
        if directory is not None:
            os.close(directory)


@dataclass(frozen=True, repr=False)
class Configuration:
    origin: str
    leaf_sha256: str
    token: str
    context: ssl.SSLContext

    def __post_init__(self):
        _origin(self.origin)
        if (type(self.leaf_sha256) is not str or
                re.fullmatch(r'[0-9a-f]{64}', self.leaf_sha256) is None or
                type(self.token) is not str or
                re.fullmatch(r'[A-Za-z0-9_.-]{32,4096}', self.token) is None or
                not isinstance(self.context, ssl.SSLContext) or
                not self.context.check_hostname or self.context.verify_mode != ssl.CERT_REQUIRED):
            raise ValueError('invalid private configuration')


def configuration(environ=None):
    """Exact opt-in; credentials/cert must be siblings in one private directory.

    Missing/invalid settings return None without reading other credential stores.
    Files must live on approved internal storage, never the protected Meow HDD.
    """
    environ = os.environ if environ is None else environ
    if environ.get('TOTO_HOUSE_HEALTH') != '1':
        return None
    directory = None
    try:
        name = environ.get('TOTO_HOUSE_HEALTH_CONFIG')
        directory = _config_directory(name)
        data = _object(_private_file('config.json', 4096, directory_fd=directory))
        if type(data) is not dict or set(data) != {'origin', 'leaf_sha256', 'certificate', 'token_file'}:
            return None
        for key in ('certificate', 'token_file'):
            if (type(data[key]) is not str or
                    re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', data[key]) is None or
                    '..' in data[key]):
                return None
        cert = _private_file(data['certificate'], 65536, directory_fd=directory).decode('ascii')
        token = _private_file(data['token_file'], 4096, directory_fd=directory).decode('ascii')
        # Accept a single terminating newline, not arbitrary stripping/headers.
        if token.endswith('\n'):
            token = token[:-1]
        context = ssl.create_default_context(cadata=cert)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return Configuration(data['origin'], data['leaf_sha256'], token, context)
    except Exception:
        return None
    finally:
        if directory is not None:
            os.close(directory)


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: bytes


def _https_get(config):
    """Literal-IP TLS with per-stage remaining budget, no proxies/DNS/redirect.

    Deliberately requires bounded Content-Length JSON; unsupported transfer or
    content encoding fails closed. No connection pooling or retry.
    """
    host, port = _origin(config.origin)
    deadline = time.monotonic_ns() + LIMIT_NS
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    def remaining():
        left = deadline - time.monotonic_ns()
        if left <= 0:
            raise TimeoutError('probe deadline')
        connection.settimeout(left / 1e9)

    try:
        remaining()
        connection.connect((host, port))
        connection = config.context.wrap_socket(connection, server_hostname=host,
                                                do_handshake_on_connect=False)
        remaining()
        connection.do_handshake()
        if hashlib.sha256(connection.getpeercert(binary_form=True)).hexdigest() != config.leaf_sha256:
            raise ValueError('pin mismatch')
        remaining()
        request = ('GET /api/ HTTP/1.1\r\nHost: ' + host + ':' + str(port) +
                   '\r\nAuthorization: Bearer ' + config.token +
                   '\r\nAccept: application/json\r\nAccept-Encoding: identity' +
                   '\r\nConnection: close\r\n\r\n').encode('ascii')
        connection.sendall(request)
        raw = bytearray()
        while b'\r\n\r\n' not in raw:
            remaining()
            chunk = connection.recv(min(1024, HEADER_LIMIT + 1 - len(raw)))
            if not chunk:
                raise ValueError('incomplete headers')
            raw.extend(chunk)
            if len(raw) > HEADER_LIMIT and b'\r\n\r\n' not in raw:
                raise ValueError('headers too large')
        header, body = bytes(raw).split(b'\r\n\r\n', 1)
        if len(header) + 4 > HEADER_LIMIT:
            raise ValueError('headers too large')
        lines = header.decode('ascii', errors='strict').split('\r\n')
        if len(lines) > 40 or re.fullmatch(r'HTTP/1\.[01] [1-5][0-9]{2} [\x20-\x7e]{0,80}', lines[0]) is None:
            raise ValueError('invalid status')
        status = int(lines[0].split(' ')[1])
        fields = {}
        for line in lines[1:]:
            key, value = line.split(':', 1)
            key = key.lower()
            if (re.fullmatch(r'[a-z0-9-]{1,64}', key) is None or key in fields or
                    re.search(r'[^\x20-\x7e\t]', value)):
                raise ValueError('invalid header')
            fields[key] = value.strip()
        if status != 200:
            return HttpResult(status, b'')
        if ('transfer-encoding' in fields or fields.get('content-encoding', 'identity') != 'identity' or
                re.fullmatch(r'application/json(?:;\s*charset=utf-8)?', fields.get('content-type', '').lower()) is None or
                re.fullmatch(r'(?:0|[1-9][0-9]{0,4})', fields.get('content-length', '')) is None):
            raise ValueError('unsupported framing')
        length = int(fields['content-length'])
        if not 1 <= length <= BODY_LIMIT or len(body) > length:
            raise ValueError('invalid length')
        while len(body) < length:
            remaining()
            chunk = connection.recv(length - len(body))
            if not chunk:
                raise ValueError('incomplete body')
            body += chunk
        # We request Connection: close. Qualify the entire bounded response,
        # not whichever bytes happened to coalesce in the header's TCP packet.
        remaining()
        if connection.recv(1):
            raise ValueError('trailing response bytes')
        remaining()
        return HttpResult(status, body)
    finally:
        connection.close()


class HomeAssistantProbe:
    """One explicit probe in this process's monotonic epoch. No remote times."""
    def __init__(self, config=None, *, clock=time.monotonic_ns, exchange=_https_get):
        if config is not None and type(config) is not Configuration:
            raise ValueError('invalid private configuration')
        self.config, self.clock, self.exchange = config, clock, exchange
        self._last = None
        self._revoked = False
        self._lock = threading.Lock()

    def _now(self):
        try:
            now = self.clock()
            if (self._revoked or type(now) is not int or not 0 <= now <= MAX_NS or
                    self._last is not None and now < self._last):
                raise ValueError('clock fault')
        except Exception:
            self._revoked = True
            raise RuntimeError('probe epoch revoked') from None
        self._last = now
        return now

    def probe(self):
        with self._lock:
            started = self._now()
            status, reason = 'unknown', 'unavailable'
            try:
                if self.config is not None:
                    result = self.exchange(self.config)
                    if (type(result) is HttpResult and type(result.status) is int and
                            type(result.body) is bytes and len(result.body) <= BODY_LIMIT):
                        if result.status == 200 and _object(result.body) == {'message': 'API running.'}:
                            # REASONS.up means endpoint responding, not integrations healthy.
                            status, reason = 'up', 'reachable_no_healthcheck'
                        elif result.status in (500, 502, 503, 504):
                            status, reason = 'unhealthy', 'http_unhealthy'
            except TimeoutError:
                status, reason = 'unknown', 'probe_timeout'
            except Exception:
                pass
            done = self._now()
            if done - started >= LIMIT_NS:
                status, reason = 'unknown', 'probe_timeout'
            return {'name': 'HA', 'status': status, 'observed_ns': done, 'reason': reason}
