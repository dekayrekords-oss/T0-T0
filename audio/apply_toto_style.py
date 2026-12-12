"""Explicit update of ONLY the existing dashboard style preference, no restart.

Uses the existing HTTPS settings API over loopback and its on-device certificate
and credential. Never prints a credential, general memories or room contents.
Existing API has no revision/CAS field: rechecks before write and verifies every
other field afterwards, but cannot guarantee exclusion of simultaneous UI edits.
"""
import argparse
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import ssl
import tempfile
import urllib.request

URL = 'https://127.0.0.1:8443'
STYLE = (
    'Toto: original snarky British home droid. Dry theatrical wit; useful answers first. '
    'Alex explicitly wants adult swearing (bloody, bollocks, shit, occasional fuck), '
    'not every sentence. Never impersonate an actor/character or borrow catchphrases. '
    'Affectionate, not abusive. Keep greetings to new/unknown people clean. Honor '
    'clean/quiet requests. Kind and plain for distress, corrections and safety. '
    'Profiles are not visual recognition. Never invent memories, perception, '
    'capabilities or actions. Style never authorizes hardware.')


def payload(before):
    if (not isinstance(before, dict) or set(before) != {'personality', 'memory', 'rooms'} or
            not isinstance(before['personality'], str) or not isinstance(before['memory'], str) or
            not isinstance(before['rooms'], list) or
            any(not isinstance(room, str) or room != room.strip() for room in before['rooms']) or
            len(set(before['rooms'])) != len(before['rooms']) or len(STYLE) > 600):
        raise ValueError('Unexpected settings schema; refusing replacement')
    result = copy.deepcopy(before)
    result['personality'] = STYLE
    return result


def request_client(secrets):
    cert = secrets / 'cert.pem'
    context = ssl.create_default_context(cafile=str(cert))
    # Loopback IP may not be a SAN. CERT_REQUIRED remains enabled and only the
    # dashboard's on-device certificate is trusted; no plaintext or TLS bypass.
    context.check_hostname = False
    password = (secrets / 'password').read_text().strip()
    auth = base64.b64encode(('robot:' + password).encode()).decode()
    def request(path, data=None):
        if path not in ('/api/companion/settings', '/api/companion/chat'):
            raise ValueError('Unsupported endpoint')
        body = None if data is None else json.dumps(data, allow_nan=False).encode()
        # This is a native loopback client, not browser-origin JavaScript. The
        # existing API explicitly permits absent Origin, but requires its
        # non-simple request marker on every POST.
        req = urllib.request.Request(URL + path, body,
            {'Authorization': 'Basic ' + auth, 'Content-Type': 'application/json',
             'X-Toto-Request': '1'})
        with urllib.request.urlopen(req, context=context, timeout=90) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError('Oversized response')
            return json.loads(raw)
    return request


def apply(request, backup_dir):
    before = request('/api/companion/settings')
    after = payload(before)
    if before == after:
        return {'style_saved': True, 'already_present': True, 'restart_requested': False}
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf8', prefix='settings-before-style-',
            suffix='.json', dir=backup_dir, delete=False) as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(before, stream, allow_nan=False)
        stream.flush(); os.fsync(stream.fileno())
        backup = Path(stream.name)
    if request('/api/companion/settings') != before:
        raise RuntimeError('Settings changed concurrently before update; no write sent')
    result = request('/api/companion/settings', after)
    readback = request('/api/companion/settings')
    if result != after or readback != after:
        raise RuntimeError('Settings verification mismatch; preserved backup, do not blindly restore')
    return dict(style_saved=True, non_style_fields_unchanged=True,
                restart_requested=False, backup=str(backup),
                style_sha256=hashlib.sha256(STYLE.encode()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', required=True)
    parser.add_argument('--secrets-dir', type=Path, required=True)
    parser.add_argument('--backup-dir', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(apply(request_client(args.secrets_dir), args.backup_dir)))
