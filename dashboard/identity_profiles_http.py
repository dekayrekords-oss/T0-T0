"""Operator-approved durable profiles, not recognition or a model-write tool."""
import hmac
import json
import os
import re
import ssl

from identity_memory import IdentityMemory, IdentityConflict, IdentityUnavailable

PATH = '/api/companion/profiles'
MAX_BODY = 4096


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('Duplicate field')
        obj[key] = value
    return obj


def _constant(_):
    raise ValueError('Non-finite JSON')


def store():
    import companion
    return IdentityMemory(os.environ.get('TOTO_IDENTITY_DATA',
                          str(companion.SETTINGS_PATH.parent / 'identities.json')))


def _decorate(data):
    return dict(data, source='operator_approved_profiles',
                recognition_available=False, current_speaker_identity='unknown',
                profile_is_presence_evidence=False)


def snapshot(memory):
    return _decorate(memory.snapshot())


def mutate(memory, data):
    if type(data) is not dict or data.get('consent') is not True:
        raise ValueError('Explicit permission to change this saved profile is required')
    action = data.get('action')
    fields = {'action', 'revision', 'consent'}
    if action == 'add':
        fields |= {'name', 'kind', 'role', 'description'}
    elif action == 'edit':
        fields |= {'id', 'name', 'description'}
    elif action == 'forget':
        fields |= {'id'}
    else:
        raise ValueError('Unknown profile action')
    if set(data) != fields:
        raise ValueError('Exact profile fields required')
    if type(data['revision']) is not int or data['revision'] < 0:
        raise ValueError('Invalid revision')
    if action != 'add' and (type(data['id']) is not str or
                            not re.fullmatch('[a-f0-9]{32}', data['id'])):
        raise ValueError('Invalid profile identifier')
    if action == 'add':
        # This editor cannot grant ownership or enroll biometric recognition.
        if data['role'] == 'owner':
            raise ValueError('Owner enrollment requires the separate administrative tool')
        changed = memory.enroll(name=data['name'], kind=data['kind'], role=data['role'],
                               description=data['description'], approval='owner_explicit',
                               revision=data['revision'])
    elif action == 'edit':
        changed = memory.edit(data['id'], name=data['name'], description=data['description'],
                              revision=data['revision'])
    else:
        changed = memory.forget(data['id'], revision=data['revision'])
    return _decorate(changed)


def handle(handler):
    if handler.path.split('?', 1)[0] != PATH:
        return False
    def reply(code, data):
        handler.reply(code, json.dumps(data, ensure_ascii=False, allow_nan=False).encode(),
                      'application/json; charset=utf-8')
        return True
    if handler.path != PATH:
        return reply(404, {'error': 'Unknown profile route'})
    if not isinstance(handler.connection, ssl.SSLSocket):
        return reply(403, {'error': 'HTTPS required'})
    supplied = handler.headers.get_all('Authorization', [])
    if len(supplied) != 1 or not hmac.compare_digest(
            supplied[0].encode('utf-8', 'replace'), handler.server.authorization):
        return reply(401, {'error': 'Unauthorized'})
    origins = handler.headers.get_all('Origin', [])
    allowed = handler.server.allowed_origins
    if (len(origins) > 1 or (origins and origins[0] not in allowed) or
            (handler.command == 'POST' and not origins)):
        return reply(403, {'error': 'Trusted operator origin required'})
    if handler.command not in ('GET', 'POST'):
        return reply(405, {'error': 'GET or POST required'})
    try:
        memory = store()
        if handler.command == 'GET':
            return reply(200, snapshot(memory))
        lengths = handler.headers.get_all('Content-Length', [])
        types = handler.headers.get_all('Content-Type', [])
        markers = handler.headers.get_all('X-Toto-Request', [])
        if (handler.headers.get_all('Transfer-Encoding', []) or len(lengths) != 1 or
                not lengths[0].isascii() or not lengths[0].isdecimal()):
            return reply(400, {'error': 'One bounded content length required'})
        length = int(lengths[0])
        if not 0 < length <= MAX_BODY:
            return reply(413, {'error': 'Profile request too large'})
        if types != ['application/json'] or markers != ['1']:
            return reply(403, {'error': 'JSON operator request required'})
        raw = handler.rfile.read(length)
        if len(raw) != length:
            return reply(400, {'error': 'Incomplete profile request'})
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_constant)
        return reply(200, mutate(memory, data))
    except IdentityConflict:
        return reply(409, {'error': 'Profiles changed. Reload before editing; your draft is not saved.'})
    except (IdentityUnavailable, OSError):
        return reply(503, {'error': 'Profile store unavailable; existing records preserved'})
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        return reply(400, {'error': 'Invalid profile request; nothing saved'})
