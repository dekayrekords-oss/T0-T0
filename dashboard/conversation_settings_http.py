"""Authenticated owner-only conversation settings; no secret readback."""
import hmac
import json
from pathlib import Path
import sys

AUDIO = Path(__file__).resolve().parent.parent / 'audio'
if str(AUDIO) not in sys.path:
    sys.path.insert(0, str(AUDIO))
from conversation_settings import Settings

PATH = '/api/conversation/settings'
STORE = Settings()


def handle(handler):
    if handler.path.split('?', 1)[0] != PATH:
        return False
    def reply(code, value):
        handler.reply(code, json.dumps(value).encode(), 'application/json')
        return True
    supplied = handler.headers.get('Authorization', '').encode()
    if not hmac.compare_digest(supplied, handler.server.authorization):
        return reply(401, {'error': 'Dashboard login required'})
    try:
        if handler.command == 'GET':
            return reply(200, STORE.status())
        if handler.command != 'POST' or handler.path != PATH:
            return reply(405, {'error': 'Unsupported request'})
        allowed = tuple(getattr(handler.server, 'allowed_origins', ()))
        if (handler.headers.get('X-Toto-Request') != '1' or
                handler.headers.get('Content-Type', '').split(';')[0] != 'application/json' or
                handler.headers.get('Origin') not in (None,) + allowed):
            return reply(403, {'error': 'Invalid origin or request headers'})
        if handler.headers.get('Transfer-Encoding') is not None:
            return reply(400, {'error': 'Invalid request framing'})
        try:
            length = int(handler.headers.get('Content-Length', '0'))
            if not 0 < length <= 2048:
                return reply(413, {'error': 'Settings request too large'})
            payload = json.loads(handler.rfile.read(length))
        except (ValueError, UnicodeError):
            return reply(400, {'error': 'Invalid settings request'})
        return reply(200, STORE.update(payload))
    except ValueError as error:
        # Store validation/probe errors are fixed strings, never upstream text.
        return reply(400, {'error': str(error)})
    except Exception:
        return reply(503, {'error': 'Conversation settings unavailable'})
