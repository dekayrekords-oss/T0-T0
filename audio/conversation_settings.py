"""Owner-configured spoken chat; keys never appear in public status or errors."""
import contextlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.request

DEFAULT_PATH = Path.home() / 'robot-data/conversation-secrets/settings.json'
OPENROUTER_URL = 'https://openrouter.ai/api/v1/chat/completions'
OPENAI_URL = 'https://api.openai.com/v1/chat/completions'
DEFAULT_MODEL = 'openrouter/free'
OPENAI_MODEL = 'gpt-5.4-mini'
PROVIDERS = ('openrouter', 'openai')
LOCK = threading.Lock()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def defaults():
    return dict(enabled=False, model=DEFAULT_MODEL, api_key='', allow_paid=False)


def checked(data):
    provider = data.get('provider', 'openrouter') if type(data) is dict else None
    if (type(data) is not dict or set(data) not in (set(defaults()), set(defaults()) | {'provider'}) or
            provider not in PROVIDERS or
            type(data['enabled']) is not bool or type(data['allow_paid']) is not bool or
            type(data['model']) is not str or len(data['model']) > 160 or
            not re.fullmatch(r'[a-zA-Z0-9_-]+/[a-zA-Z0-9_.:/-]+' if provider == 'openrouter'
                             else r'[a-zA-Z0-9][a-zA-Z0-9_.:-]*', data['model']) or
            type(data['api_key']) is not str or len(data['api_key']) > 512 or
            (data['api_key'] and not re.fullmatch(r'[!-~]{16,512}', data['api_key']))):
        raise ValueError('Invalid conversation settings')
    free = provider == 'openrouter' and (data['model'] == DEFAULT_MODEL or data['model'].endswith(':free'))
    if not free and not data['allow_paid'] and data['enabled']:
        raise ValueError('This model requires permission to use API credits')
    if data['enabled'] and not data['api_key']:
        raise ValueError('Enter an API key for the selected provider')
    return dict(data)


def new_store():
    return dict(version=2, active='jetson', profiles={
        'openrouter': dict(model=DEFAULT_MODEL, api_key='', allow_paid=False),
        'openai': dict(model=OPENAI_MODEL, api_key='', allow_paid=False)})


def normalize(data):
    # Read old OpenRouter-only files without changing them. Upgrade atomically
    # only on an owner save; never copy one provider's key into another profile.
    if type(data) is dict and set(data) == set(defaults()):
        old = checked(data)
        data = new_store()
        data['profiles']['openrouter'] = {k: old[k] for k in ('model', 'api_key', 'allow_paid')}
        if old['enabled']:
            data['active'] = 'openrouter'
    if (type(data) is not dict or set(data) != {'version', 'active', 'profiles'} or
            type(data['version']) is not int or data['version'] != 2 or
            data['active'] not in ('jetson',) + PROVIDERS or
            type(data['profiles']) is not dict or set(data['profiles']) != set(PROVIDERS)):
        raise ValueError('Invalid conversation settings')
    result = new_store()
    result['active'] = data['active']
    for provider in PROVIDERS:
        profile = data['profiles'][provider]
        if type(profile) is not dict or set(profile) != {'model', 'api_key', 'allow_paid'}:
            raise ValueError('Invalid conversation profile')
        checked(dict(profile, provider=provider, enabled=data['active'] == provider))
        result['profiles'][provider] = dict(profile)
    return result


def request_spec(provider, model, key, messages, *, stream, max_tokens):
    if provider not in PROVIDERS:
        raise ValueError('Unknown chat provider')
    body = dict(model=model, messages=messages, stream=stream)
    if provider == 'openai':
        body.update(max_completion_tokens=max_tokens, store=False)
        if model == OPENAI_MODEL or model.startswith(OPENAI_MODEL + '-'):
            body['reasoning_effort'] = 'none'
        url = OPENAI_URL
    else:
        body.update(max_tokens=max_tokens, temperature=.2,
                    reasoning={'enabled': False}, provider={'sort': 'latency'})
        url = OPENROUTER_URL
    return url, body, {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key}


def probe(data, *, opener=None):
    """A short test with synthetic text only; never return upstream bodies."""
    checked(data)
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    provider = data.get('provider', 'openrouter')
    label = 'OpenAI' if provider == 'openai' else 'OpenRouter'
    url, body, headers = request_spec(provider, data['model'], data['api_key'],
        [dict(role='user', content='Reply with READY.')], stream=False, max_tokens=32)
    request = urllib.request.Request(url, json.dumps(body).encode(), headers)
    started = time.monotonic()
    try:
        with opener.open(request, timeout=6) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError()
            value = json.loads(raw)
            reply = value['choices'][0]['message']['content']
            if type(reply) is not str or not reply.strip() or len(reply) > 2048:
                raise ValueError()
        return round(time.monotonic() - started, 3)
    except urllib.error.HTTPError as error:
        code = error.code
        with contextlib.suppress(Exception):
            error.close()
        if code in (401, 403):
            raise ValueError(label + ' rejected the key or its permissions; settings were not changed') from None
        if code == 402:
            raise ValueError(label + ' requires credits for this model; settings were not changed') from None
        if code == 429:
            raise ValueError(label + ' is rate limited or out of quota; check API billing or try again') from None
        raise ValueError(label + ' could not run this model; check the model ID and try again') from None
    except Exception:
        raise ValueError('The conversation test failed or timed out; settings were not changed') from None


class Settings:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)

    def load(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return new_store()
        with os.fdopen(fd, 'r') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or
                    info.st_uid != os.getuid() or info.st_size > 4096):
                raise ValueError('Conversation settings must be private')
            data = source.read(4097)
            if len(data) > 4096:
                raise ValueError('Invalid conversation settings')
        try:
            return normalize(json.loads(data))
        except Exception:
            raise ValueError('Invalid saved conversation settings') from None

    def active(self):
        data = self.load()
        provider = data['active']
        revision = self.path.stat().st_mtime_ns if self.path.exists() else 0
        if provider == 'jetson':
            return dict(enabled=False, provider='jetson', model='toto-local', api_key='', revision=revision)
        return dict(data['profiles'][provider], enabled=True, provider=provider, revision=revision)

    def status(self):
        data = self.load()
        provider = data['active']
        profiles = {name: dict(model=profile['model'], key_saved=bool(profile['api_key']),
                              allow_paid=profile['allow_paid'])
                    for name, profile in data['profiles'].items()}
        # Keep the original masked fields for already-open dashboard tabs.
        selected = profiles[provider if provider in PROVIDERS else 'openrouter']
        return dict(provider=provider, enabled=provider != 'jetson', profiles=profiles, **selected)

    def _write(self, data):
        data = normalize(data)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.path.parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid()):
            raise ValueError('Conversation settings directory must be private')
        fd, temporary = tempfile.mkstemp(prefix='.settings-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w') as target:
                json.dump(data, target)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def update(self, payload, *, tester=probe):
        if type(payload) is not dict:
            raise ValueError('Invalid settings request')
        action = payload.get('action')
        with LOCK:
            current = self.load()
            test_seconds = None
            test_error = None
            saved = False
            provider = payload.get('provider', 'openrouter')
            if provider not in PROVIDERS:
                raise ValueError('Unknown chat provider')
            if action == 'local' and set(payload) == {'action'}:
                current['active'] = 'jetson'
            elif action == 'remove' and set(payload) <= {'action', 'provider'}:
                current['profiles'][provider] = new_store()['profiles'][provider]
                if current['active'] == provider:
                    current['active'] = 'jetson'
            elif action in ('store', 'save') and set(payload) <= {'action', 'provider', 'model', 'api_key', 'allow_paid'}:
                profile = current['profiles'][provider]
                candidate = checked(dict(enabled=False, provider=provider, model=payload.get('model'),
                    allow_paid=payload.get('allow_paid'), api_key=payload.get('api_key', profile['api_key'])))
                if not candidate['api_key']:
                    raise ValueError('Enter an API key for this provider')
                new_profile = {k: candidate[k] for k in ('model', 'api_key', 'allow_paid')}
                if current['active'] == provider and profile != new_profile:
                    current['active'] = 'jetson'
                current['profiles'][provider] = new_profile
                # Commit the key before networking; failed/slow tests cannot
                # lose the owner's entry or activate an untested replacement.
                self._write(current)
                saved = True
                if action == 'save':
                    try:
                        test_seconds = tester(checked(dict(candidate, enabled=True)))
                    except ValueError as error:
                        test_error = str(error)
                        if current['active'] == provider:
                            current['active'] = 'jetson'
                    else:
                        current['active'] = provider
            else:
                raise ValueError('Invalid settings request')
            self._write(current)
            result = self.status()
            if saved:
                result.update(saved=True, tested=test_seconds is not None, saved_provider=provider)
            if test_error is not None:
                result['test_error'] = test_error.replace('; settings were not changed', '')
            if test_seconds is not None:
                result['test_seconds'] = test_seconds
            return result
