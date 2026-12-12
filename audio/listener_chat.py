"""Private, bounded client for the existing chat endpoint. Inert on import."""
import base64
import json
import os
import re
from pathlib import Path
import select
import ssl
import stat
import subprocess
import sys
import time
import urllib.request
import urllib.error

try:
    from . import listener_inputs
    from .wake_conversation import _validate_text
except ImportError:
    import listener_inputs
    from wake_conversation import _validate_text

URL = 'https://127.0.0.1:8443/api/companion/chat'
SESSION_URL = 'https://127.0.0.1:8443/api/companion/session'
SESSION_END_URL = 'https://127.0.0.1:8443/api/companion/session-end'
SPOKEN_URL = 'https://127.0.0.1:8443/api/companion/spoken-chat'
SPOKEN_AVAILABILITY_URL = 'https://127.0.0.1:8443/api/companion/spoken-availability'
CERT = '/home/robot/robot-data/dashboard-secrets/cert.pem'
PASSWORD = '/home/robot/robot-data/dashboard-secrets/password'
SPOKEN_READY_URL = 'https://127.0.0.1:8443/api/companion/spoken-ready'
SPOKEN_PREPARE_URL = 'https://127.0.0.1:8443/api/companion/spoken-prepare'
_BACKEND_REASONS = frozenset({
    'backend_unavailable', 'backend_schema_invalid', 'backend_timeout_uncertain',
    'reply_completion_uncertain', 'warmup_completion_uncertain', 'clock_uncertain',
    'busy', 'preparation_required', 'installed_model_missing',
    'resident_profile_changed', 'existing_model_refused', 'invalid_reply', 'quarantine_active',
})
_LOCAL_REASONS = frozenset({'configuration_unavailable', 'transport_unavailable',
                          'transport_timeout_uncertain', 'response_invalid'})


def _read_credential(path, limit, *, password=False):
    """Read one fixed credential file without following links or blocking."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, 'O_CLOEXEC', 0)
    fd = None
    try:
        fd = os.open(path, flags)
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                before.st_uid != os.geteuid() or before.st_mode & 0o022):
            raise ValueError('invalid private credential')
        if password and before.st_mode & 0o077:
            raise ValueError('invalid private credential')
        if before.st_size > limit:
            raise ValueError('invalid private credential')
        chunks = []
        remaining = limit + 1
        while remaining:
            chunk = os.read(fd, min(4096, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(fd)
        signature = lambda st: (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_uid,
                                st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        if signature(before) != signature(after):
            raise ValueError('invalid private credential')
        value = b''.join(chunks)
        if not value or len(value) > limit:
            raise ValueError('invalid private credential')
        return value
    except Exception:
        raise ValueError('invalid private credential') from None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _valid(payload):
    if (not isinstance(payload, dict) or set(payload) - {'text', 'vision', 'history'} or
            payload.get('vision') is not False):
        raise ValueError('invalid chat payload')
    text, history = payload.get('text'), payload.get('history', [])
    _validate_text(text)
    if not text.strip() or not isinstance(history, list) or len(history) > 6:
        raise ValueError('invalid chat payload')
    clean = []
    for item in history:
        if not isinstance(item, dict) or set(item) != {'role', 'content'} or item['role'] not in ('user', 'assistant'):
            raise ValueError('invalid chat history')
        _validate_text(item['content'])
        clean.append(dict(item))
    return dict(text=text, vision=False, history=clean)

def _session_chat(payload):
    if not isinstance(payload, dict) or set(payload) != {'text', 'vision', 'history', 'session_id'}:
        raise ValueError('invalid session chat payload')
    sid = payload['session_id']
    if not _session_id(sid):
        raise ValueError('invalid session id')
    if payload['history']:
        raise ValueError('client history is not allowed for a server session')
    base = _valid({k: payload[k] for k in ('text', 'vision', 'history')})
    return dict(base, session_id=sid)


def _session_id(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9_-]{43}', value) is not None


def _session_response(value, *, ended=False):
    keys = ({'ended', 'durable_memories_changed', 'model_cancellation_confirmed', 'motion_enabled'}
            if ended else {'session_id', 'storage', 'speaker_identity', 'durable_memories_changed', 'motion_enabled'})
    if (type(value) is not dict or set(value) != keys or
            value['durable_memories_changed'] is not False or value['motion_enabled'] is not False):
        raise ValueError('Invalid dialogue session response')
    if ended:
        if type(value['ended']) is not bool or value['model_cancellation_confirmed'] is not False:
            raise ValueError('Invalid dialogue revocation response')
    elif (not _session_id(value['session_id']) or value['storage'] != 'ram' or
          value['speaker_identity'] != 'unknown'):
        raise ValueError('Invalid dialogue allocation response')
    return dict(value)


def _reply(obj):
    value = obj.get('reply') if isinstance(obj, dict) else None
    _validate_text(value)
    if not value.strip():
        raise ValueError('invalid reply')
    return {'reply': value}

def _availability(obj):
    """Accept only the closed availability envelope; never expose diagnostics text."""
    if type(obj) is not dict or set(obj) != {'ready', 'state', 'diagnostics', 'motion_enabled'}:
        raise ValueError('invalid availability')
    if type(obj['ready']) is not bool or type(obj['motion_enabled']) is not bool or obj['motion_enabled'] is not False or type(obj['state']) is not str:
        raise ValueError('invalid availability')
    if obj['state'] not in ('prepared', 'prepare_required', 'unavailable'):
        raise ValueError('invalid availability')
    d = obj['diagnostics']
    if obj['ready']:
        if obj['state'] != 'prepared' or d is not None: raise ValueError('invalid availability')
    elif d is None:
        if obj['state'] != 'unavailable':
            raise ValueError('invalid availability')
    else:
        if type(d) is not dict or set(d) != {'schema','reason','phase','inference_state','http_status','quarantined'}:
            raise ValueError('invalid availability')
        if (type(d['schema']) is not str or d['schema'] != 'spoken-availability-v1' or
                type(d['phase']) is not str or d['phase'] not in ('status','warmup','reply','ingress','configuration','transport','response')):
            raise ValueError('invalid availability')
        if (type(d['inference_state']) is not str or d['inference_state'] not in ('not_started','unknown','completed') or
                type(d['reason']) is not str or d['reason'] not in _BACKEND_REASONS | _LOCAL_REASONS):
            raise ValueError('invalid availability')
        if ((d['http_status'] is not None and
             (type(d['http_status']) is not int or d['http_status'] != 503)) or
                (type(d['quarantined']) is not bool and
                 not (d['reason'] in _LOCAL_REASONS and d['quarantined'] is None))):
            raise ValueError('invalid availability')
        if d['reason'] in _BACKEND_REASONS and (d['http_status'] != 503 or
                d['phase'] not in ('status', 'warmup', 'reply', 'ingress')):
            raise ValueError('invalid availability')
        explicit = (d['reason'] == 'preparation_required' and d['phase'] == 'status' and
                    d['http_status'] == 503 and d['inference_state'] == 'not_started' and
                    d['quarantined'] is False)
        if (obj['state'] == 'prepare_required') != explicit or obj['state'] == 'prepared':
            raise ValueError('invalid availability')
    return dict(ready=obj['ready'], state=obj['state'],
                diagnostics=None if d is None else dict(d), motion_enabled=False)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward Basic credentials to another URL.


def _child(spoken=False, ready=False, prepare=False, availability=False, session=False, session_end=False):
    try:
        line = sys.stdin.buffer.readline(48001)
        if not line or len(line) > 48000 or not line.endswith(b'\n'):
            raise ValueError('invalid private request')
        payload = listener_inputs.strict_json(line)
        if session:
            if payload != {}: raise ValueError('invalid session request')
        elif session_end:
            if not isinstance(payload, dict) or set(payload) != {'session_id'} or not _session_id(payload['session_id']):
                raise ValueError('invalid session end request')
        elif ready or prepare or availability:
            if payload != {}:
                if not (session_end and isinstance(payload, dict) and set(payload) == {'session_id'}):
                    raise ValueError('invalid readiness request')
        else:
            payload = _session_chat(payload) if isinstance(payload, dict) and 'session_id' in payload else _valid(payload)
        cert = _read_credential(CERT, 65536)
        password = _read_credential(PASSWORD, 512, password=True).strip()
        if not password:
            raise ValueError('invalid private credential')
        auth = base64.b64encode(b'robot:' + password).decode()
        context = ssl.create_default_context(cadata=cert.decode('ascii'))
        context.check_hostname = False  # Pinned device certificate, loopback only.
        context.verify_mode = ssl.CERT_REQUIRED
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                    urllib.request.HTTPSHandler(context=context), _NoRedirect())
        url = (SESSION_END_URL if session_end else SESSION_URL if session else
               SPOKEN_AVAILABILITY_URL if availability else
               SPOKEN_PREPARE_URL if prepare else
               SPOKEN_READY_URL if ready else SPOKEN_URL if spoken else URL)
        req = urllib.request.Request(url, None if (ready or availability) else json.dumps(payload).encode(),
                  {'Authorization': 'Basic ' + auth, 'X-Toto-Request': '1',
                   'Content-Type': 'application/json'}, method='GET' if (ready or availability) else 'POST')
        response = None
        try:
            response = opener.open(req, timeout=34 if prepare else 18)
        except urllib.error.HTTPError as error:
            if not availability or error.code != 503:
                error.close()
                raise
            response = error
        try:
            status = response.code
            raw = response.read(65537)
        finally:
            response.close()
        if len(raw) > 65536:
            raise ValueError('reply too large')
        result = listener_inputs.strict_json(raw)
        if availability:
            evidence = _availability(result)
            if type(status) is not int or status != (200 if evidence['ready'] else 503):
                raise ValueError('invalid availability HTTP status')
            print(json.dumps(evidence, separators=(',', ':')), flush=True)
            return 0
        if ready or prepare:
            if type(result) is not dict or result.get('ready') is not True:
                raise ValueError('not prepared')
            result = {'reply': 'ready'}  # Private IPC only, never playback.
        if session or session_end:
            print(json.dumps(_session_response(result, ended=session_end)), flush=True)
        else:
            print(json.dumps(_reply(result)), flush=True)
    except Exception:
        print('{"error":"unavailable"}', flush=True)
    return 0


class DashboardChat:
    def __init__(self, *, python=None, worker=None, timeout=18, spoken=False):
        if type(spoken) is not bool:
            raise ValueError('explicit spoken selection required')
        self.python = python or sys.executable
        self.worker = worker or str(Path(__file__).resolve())
        self.timeout = listener_inputs._timeout(timeout, 25)
        self.spoken = spoken

    def __call__(self, payload, *, timeout=None):
        return self.chat(payload, timeout=timeout)

    def chat(self, payload, *, timeout=None):
        try:
            validator = _session_chat if isinstance(payload, dict) and 'session_id' in payload else _valid
            data = json.dumps(validator(payload), ensure_ascii=False, separators=(',', ':')).encode() + b'\n'
            if len(data) > 48000:
                raise ValueError('chat payload too large')
        except (TypeError, ValueError):
            raise RuntimeError('invalid chat payload') from None
        if self.spoken:
            return self._run(data, '--spoken-child', timeout=timeout)
        return self._run(data, '--child', timeout=timeout)

    def session_start(self):
        try:
            return _session_response(self._run(b'{}\n', '--session-child'))
        except ValueError:
            raise RuntimeError('invalid session response') from None

    def session_end(self, session_id):
        if not _session_id(session_id):
            raise ValueError('invalid session id')
        try:
            return _session_response(self._run((json.dumps({'session_id': session_id}) + '\n').encode(),
                '--session-end-child'), ended=True)
        except ValueError:
            raise RuntimeError('invalid session end response') from None

    def ready(self):
        if not self.spoken:
            return True
        try:
            return self._run(b'{}\n', '--spoken-ready-child') == {'reply': 'ready'}
        except RuntimeError:
            return False

    def availability(self):
        if not self.spoken:
            return {'ready': True, 'state': 'prepared', 'diagnostics': None, 'motion_enabled': False}
        try:
            return _availability(self._run(b'{}\n', '--spoken-availability-child'))
        except Exception:
            return {'ready': False, 'state': 'unavailable', 'diagnostics': None, 'motion_enabled': False}

    def ensure_ready(self):
        """Prepare only from an explicit, proven no-dispatch readiness state."""
        if not self.spoken:
            return True
        try:
            evidence = _availability(self.availability())
            if evidence['ready']:
                return True
            if evidence['state'] == 'prepare_required':
                return self.prepare()
            return False
        except Exception:
            return False

    def prepare(self):
        if not self.spoken:
            return True
        try:
            return self._run(b'{}\n', '--spoken-prepare-child', timeout=35) == {'reply': 'ready'}
        except RuntimeError:
            return False

    def _run(self, data, operation, *, timeout=None):
        limit = 35 if operation == '--spoken-prepare-child' else 25
        budget = self.timeout if timeout is None else min(
            limit if operation == '--spoken-prepare-child' else self.timeout,
            listener_inputs._timeout(timeout, limit))
        try:
            proc = subprocess.Popen([self.python, self.worker, operation], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, bufsize=0)
        except OSError:
            raise RuntimeError('chat unavailable') from None
        try:
            deadline = time.monotonic() + budget
            write_deadline = min(deadline, time.monotonic() + 2)
            fd = proc.stdin.fileno()
            os.set_blocking(fd, False)
            os.set_blocking(proc.stdout.fileno(), False)
            sent = 0
            while sent < len(data):
                remaining = write_deadline - time.monotonic()
                if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                    raise RuntimeError('chat unavailable')
                try:
                    count = os.write(fd, data[sent:sent + 4096])
                except BlockingIOError:
                    continue
                if count <= 0:
                    raise RuntimeError('chat unavailable')
                sent += count
            proc.stdin.close()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError('chat unavailable')
            value = listener_inputs._read_line(proc, remaining)
            if operation == '--spoken-availability-child':
                return _availability(value)
            if operation in ('--session-child', '--session-end-child'):
                return _session_response(value, ended=operation == '--session-end-child')
            return _reply(value)
        except Exception:
            raise RuntimeError('chat unavailable') from None
        finally:
            try:
                listener_inputs._terminate(proc)
            finally:
                proc.stdin.close()
                proc.stdout.close()


if __name__ == '__main__' and sys.argv[1:] in (['--child'], ['--spoken-child'], ['--spoken-ready-child'], ['--spoken-prepare-child'], ['--spoken-availability-child'], ['--session-child'], ['--session-end-child']):
        raise SystemExit(_child(spoken=sys.argv[1:] != ['--child'], ready=sys.argv[1:] == ['--spoken-ready-child'],
                          prepare=sys.argv[1:] == ['--spoken-prepare-child'], availability=sys.argv[1:] == ['--spoken-availability-child'],
                          session=sys.argv[1:] == ['--session-child'], session_end=sys.argv[1:] == ['--session-end-child']))
