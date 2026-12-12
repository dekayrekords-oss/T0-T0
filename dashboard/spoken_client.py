"""Opt-in, pinned-TLS adapter for the separate spoken text-only brain.

No default address/fallback, preparation or inference on import. Configuration
is server-owned private local JSON, never an incoming chat field. Production
Strata chat and vision remain separate. Timeout is not cancellation proof.
"""
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
import time
import urllib.error
import urllib.parse
import urllib.request


_SCHEMA = 'spoken-availability-v1'
_BACKEND_REASONS = frozenset({
    'backend_unavailable', 'backend_schema_invalid', 'backend_timeout_uncertain',
    'reply_completion_uncertain', 'warmup_completion_uncertain', 'clock_uncertain',
    'busy', 'preparation_required', 'installed_model_missing',
    'resident_profile_changed', 'existing_model_refused', 'invalid_reply', 'quarantine_active',
})
_LOCAL_REASONS = frozenset({'configuration_unavailable', 'transport_unavailable',
                          'transport_timeout_uncertain', 'response_invalid'})
_PHASES = frozenset({'status', 'warmup', 'reply', 'ingress', 'configuration', 'transport', 'response'})
_INFERENCE = frozenset({'not_started', 'unknown', 'completed'})
_DIAGNOSTIC_KEYS = frozenset({'schema', 'reason', 'phase', 'inference_state',
                              'http_status', 'quarantined'})


def checked_diagnostics(value, *, backend_only=False):
    """Copy closed-vocabulary evidence, never arbitrary error attributes/text.

    A server's statement is evidence from that authenticated server, not proof
    that a shared model process stopped. In particular, unknown is not cancelled.
    """
    reasons = _BACKEND_REASONS if backend_only else _BACKEND_REASONS | _LOCAL_REASONS
    if (type(value) is not dict or set(value) != _DIAGNOSTIC_KEYS or
            type(value['schema']) is not str or value['schema'] != _SCHEMA or
            type(value['reason']) is not str or value['reason'] not in reasons or
            type(value['phase']) is not str or value['phase'] not in _PHASES or
            (backend_only and value['phase'] not in {'status', 'warmup', 'reply', 'ingress'}) or
            type(value['inference_state']) is not str or value['inference_state'] not in _INFERENCE or
            (type(value['quarantined']) is not bool and
             not (not backend_only and value['reason'] in _LOCAL_REASONS and value['quarantined'] is None)) or
            (value['http_status'] is not None and
             (type(value['http_status']) is not int or value['http_status'] != 503))):
        return None
    if backend_only and value['http_status'] != 503:
        return None
    return dict(value)


class SpokenUnavailable(RuntimeError):
    def __init__(self, diagnostics):
        super().__init__('Spoken conversation unavailable; no chat action performed.')
        self.diagnostics = checked_diagnostics(diagnostics)


def failure_diagnostics(error):
    # No getattr on arbitrary exception instances, subclasses or proxies.
    if type(error) is SpokenUnavailable:
        return checked_diagnostics(error.diagnostics)
    return None


def _local_failure(reason, phase, dispatched, path):
    return SpokenUnavailable(dict(schema=_SCHEMA, reason=reason, phase=phase,
        inference_state='unknown' if dispatched and path != '/ready' else 'not_started',
        http_status=None, quarantined=None))


def _read_response(response, *, deadline, limit):
    chunks, size = [], 0
    while not response.isclosed():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        response.fp.raw._sock.settimeout(remaining)
        chunk = response.read1(min(4096, limit + 1 - size))
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise ValueError('response exceeds bound')
        chunks.append(chunk)
    if time.monotonic() >= deadline:
        raise TimeoutError()
    return b''.join(chunks)


def _strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate response field')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite response')))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _private_file(value, limit, *, private=True):
    if type(value) is not str or not Path(value).is_absolute():
        raise RuntimeError('spoken configuration unavailable')
    descriptor = None
    try:
        descriptor = os.open(value, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        before = os.fstat(descriptor)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                before.st_uid != os.geteuid() or not 0 < before.st_size <= limit or
                before.st_mode & (0o077 if private else 0o022)):
            raise ValueError('invalid credential')
        chunks, remaining = [], limit + 1
        while remaining:
            chunk = os.read(descriptor, min(4096, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
        signature = lambda item: (item.st_dev, item.st_ino, item.st_mode, item.st_nlink,
            item.st_uid, item.st_gid, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        raw = b''.join(chunks)
        if signature(before) != signature(after) or len(raw) != before.st_size or len(raw) > limit:
            raise ValueError('credential changed')
        return raw
    except Exception:
        raise RuntimeError('spoken configuration unavailable') from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def configuration(config_env='TOTO_SPOKEN_CONFIG'):
    raw = _private_file(os.environ.get(config_env), 4096)
    config = json.loads(raw)
    if type(config) is not dict or set(config) != {'base_url', 'certificate', 'token_file'}:
        raise RuntimeError('spoken configuration unavailable')
    url = urllib.parse.urlsplit(config['base_url'])
    address = ipaddress.ip_address(url.hostname)
    if (url.scheme != 'https' or address.version != 4 or not address.is_private or
            address.is_unspecified or address.is_multicast or url.port != 8446 or
            url.username is not None or url.password is not None or url.path not in ('', '/') or
            url.query or url.fragment):
        raise RuntimeError('spoken configuration unavailable')
    cert = _private_file(config['certificate'], 65536, private=False)
    token = _private_file(config['token_file'], 128).decode('ascii').strip()
    if re.fullmatch(r'[A-Za-z0-9_-]{32,128}', token) is None:
        raise RuntimeError('spoken configuration unavailable')
    context = ssl.create_default_context(cadata=cert.decode('ascii'))
    # Require both pinned local CA and SAN/IP match, unlike legacy dashboard loopback cert.
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return config['base_url'].rstrip('/'), token, context


def request(path, payload=None, on_delta=None, *, max_seconds=None, config_env='TOTO_SPOKEN_CONFIG'):
    if (path not in ('/ready', '/chat', '/chat-stream', '/prepare') or (path == '/ready') != (payload is None) or
            (path == '/prepare' and (type(payload) is not dict or payload))):
        raise ValueError('invalid spoken operation')
    budget = {'/prepare': 33, '/chat': 6.0, '/chat-stream': 89.0, '/ready': 2.5}[path]
    if max_seconds is not None:
        if path != '/chat-stream' or type(max_seconds) not in (int, float) or not 0 < max_seconds <= 89:
            raise ValueError('invalid stream budget')
        budget = min(budget, max_seconds)
    started = time.monotonic()
    dispatched, phase = False, 'configuration'
    try:
        base, token, context = configuration() if config_env == 'TOTO_SPOKEN_CONFIG' else configuration(config_env)
        body = None if payload is None else json.dumps(payload, allow_nan=False).encode()
        if body is not None and len(body) > 65536:
            raise ValueError('spoken request too large')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                      urllib.request.HTTPSHandler(context=context), NoRedirect())
        req = urllib.request.Request(base + path, body,
                  {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        phase, dispatched = 'transport', True
        try:
            response = opener.open(req, timeout={'/ready': 2.0, '/chat': 5.8, '/chat-stream': min(8.0, budget), '/prepare': 32.9}[path])
        except urllib.error.HTTPError as error:
            # Read only a bounded, versioned 503 from the pinned endpoint.
            # Never forward an HTTP error's URL, reason, headers or raw body.
            try:
                if error.code == 503:
                    phase = 'response'
                    value = _strict_json(_read_response(error.fp, deadline=started + budget, limit=2048))
                    diagnostic = checked_diagnostics(value.get('diagnostics'), backend_only=True) if type(value) is dict else None
                    if diagnostic is not None:
                        raise SpokenUnavailable(diagnostic) from None
            finally:
                error.close()
            raise _local_failure('transport_unavailable', 'transport', dispatched, path) from None
        with response:
            phase = 'response'
            if path == '/chat-stream':
                final = None
                total = 0
                accumulated = ''
                while not response.isclosed():
                    remaining = started + budget - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError()
                    response.fp.raw._sock.settimeout(min(remaining, 45 if total == 0 else 12))
                    line = response.readline(65537)
                    if not line:
                        break
                    if len(line) > 65536:
                        raise ValueError('stream event too large')
                    event = _strict_json(line)
                    if type(event) is not dict:
                        raise ValueError('invalid stream event')
                    if 'delta' in event:
                        if set(event) != {'delta'} or type(event['delta']) is not str or len(event['delta']) > 1500:
                            raise ValueError('invalid stream delta')
                        accumulated += event['delta']
                        total += len(event['delta'])
                        if total > 1500:
                            raise ValueError('stream reply too large')
                        if event['delta'] and on_delta is not None:
                            on_delta(event['delta'])
                    elif event.get('done') is True:
                        if set(event) != {'done', 'result'} or type(event['result']) is not dict:
                            raise ValueError('invalid stream completion')
                        final = event['result']
                        if (final.get('reply') != accumulated.strip() or
                                time.monotonic() >= started + budget):
                            raise ValueError('inconsistent completion')
                        break
                    elif set(event) == {'error'}:
                        raise RuntimeError('stream backend error')
                    else:
                        raise ValueError('invalid stream event')
                if final is None:
                    raise TimeoutError()
                result = final
            else:
                raw = _read_response(response, deadline=started + budget, limit=65536)
                result = _strict_json(raw)
        if type(result) is not dict or result.get('motion_enabled') is not False:
            raise RuntimeError('invalid spoken result')
        if path in ('/chat', '/chat-stream') and (type(result.get('reply')) is not str or not 1 <= len(result['reply']) <= 1500):
            raise RuntimeError('invalid spoken result')
        if path == '/prepare' and result.get('ready') is not True:
            raise RuntimeError('spoken preparation unavailable')
        return result
    except SpokenUnavailable:
        raise
    except TimeoutError:
        raise _local_failure('transport_timeout_uncertain', phase, dispatched, path) from None
    except Exception:
        reason = ('configuration_unavailable' if phase == 'configuration' else
                  'response_invalid' if phase == 'response' else 'transport_unavailable')
        raise _local_failure(reason, phase, dispatched, path) from None


def ask_model(payload, on_delta=None):
    return request('/chat-stream' if on_delta is not None else '/chat', payload, on_delta=on_delta)


def fast_available():
    """Check the separately prepared fast host without preparing or inferring."""
    if not os.environ.get('TOTO_FAST_SPOKEN_CONFIG'):
        return False
    try:
        value = request('/ready', config_env='TOTO_FAST_SPOKEN_CONFIG')
        return (value.get('ready') is True and value.get('motion_enabled') is False
                and value.get('model') == 'qwen3:8b')
    except Exception:
        return False


def ask_fast_model(payload, on_delta=None):
    """Use an independently pinned, operator-prepared fast spoken service."""
    if not os.environ.get('TOTO_FAST_SPOKEN_CONFIG'):
        raise RuntimeError('fast spoken service unavailable')
    return request('/chat-stream' if on_delta is not None else '/chat', payload,
                   on_delta=on_delta, config_env='TOTO_FAST_SPOKEN_CONFIG')


def prepare():
    """Explicit lifecycle operation; caller must not hold captured microphone PCM."""
    return request('/prepare', {})


def readiness():
    try:
        result = request('/ready')
        return {'ready': result.get('ready') is True, 'motion_enabled': False}
    except RuntimeError:
        return {'ready': False, 'motion_enabled': False}


def availability():
    """Diagnostic readiness, with unknown distinct from explicit preparation.

    This function never prepares or retries. Legacy readiness() deliberately
    remains a boolean fail-closed UI adapter, not an owner-release certificate.
    """
    try:
        result = request('/ready')
        if result.get('ready') is True and result.get('state') == 'prepared':
            return dict(ready=True, state='prepared', diagnostics=None, motion_enabled=False)
        raise _local_failure('response_invalid', 'response', False, '/ready')
    except SpokenUnavailable as error:
        diagnostic = failure_diagnostics(error)
        preparation = (diagnostic is not None and diagnostic['reason'] == 'preparation_required' and
            diagnostic['phase'] == 'status' and diagnostic['http_status'] == 503 and
            diagnostic['inference_state'] == 'not_started' and diagnostic['quarantined'] is False)
        return dict(ready=False, state='prepare_required' if preparation else 'unavailable',
                    diagnostics=diagnostic, motion_enabled=False)


class SpokenDetail:
    """One worker, no queue, and a single-use result for the next turn only."""
    def __init__(self):
        import threading
        self._lock = threading.Lock()
        self._generation = 0
        self._busy = False
        self._answer = self._expected = None
        self._expires = 0
        self._cleanup = None

    def begin(self, text='', session=None, history=()):
        with self._lock:
            match = None
            if (self._answer and self._expected and time.monotonic() < self._expires
                    and text.strip().casefold().rstrip(' .?!') in ('tell me more', 'go deeper', 'more detail')
                    and len(history) >= 2):
                key, question, reply = self._expected
                if (key == session and list(history[-2:]) ==
                        [dict(role='user', content=question), dict(role='assistant', content=reply)]
                        and self._answer['reply'].casefold().strip() != reply.casefold().strip()):
                    match = self._answer
            if self._cleanup:
                self._cleanup.cancel()
                self._cleanup = None
            self._generation += 1
            self._answer = self._expected = None
            self._expires = time.monotonic() + 60
            return self._generation, match

    def start(self, generation, work):
        import threading
        with self._lock:
            if self._busy or generation != self._generation:
                return False
            self._busy = True
        def run():
            try:
                result = work()
                with self._lock:
                    if generation == self._generation and time.monotonic() < self._expires:
                        self._answer = result
            except Exception:
                # A failed background request has no speech, retry or action authority.
                pass
            finally:
                with self._lock:
                    self._busy = False
        worker = threading.Thread(target=run, name='toto-background-detail', daemon=True)
        try:
            worker.start()
        except RuntimeError:
            with self._lock:
                self._busy = False
            return False
        return True

    def commit(self, generation, session, text, reply):
        import threading
        def expire():
            with self._lock:
                if generation == self._generation:
                    self._generation += 1
                    self._answer = self._expected = self._cleanup = None
        with self._lock:
            if generation == self._generation and time.monotonic() < self._expires:
                self._expected = (session, text.strip(), reply)
                self._cleanup = threading.Timer(max(0, self._expires - time.monotonic()), expire)
                self._cleanup.daemon = True
                try:
                    self._cleanup.start()
                except RuntimeError:
                    self._answer = self._expected = self._cleanup = None


def qwen_detail(payload):
    """Keep private output off the response stream, even when Qwen finishes first."""
    status = request('/ready')
    tag = status.get('model')
    if (status.get('ready') is not True or status.get('motion_enabled') is not False or
            not isinstance(tag, str) or not re.fullmatch(r'qwen4:[A-Za-z0-9_.-]+', tag)):
        return None
    answer = request('/chat-stream', payload, on_delta=lambda _: None, max_seconds=50)
    if (answer.get('model') != tag or answer.get('motion_enabled') is not False
            or not answer['reply'].strip() or '<think' in answer['reply'].lower()):
        return None
    return answer


dashboard_detail = SpokenDetail()
