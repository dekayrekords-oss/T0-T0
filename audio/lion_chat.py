"""Optional LAN chat acceleration using Toto's existing pinned Lion identity."""
import json
from pathlib import Path
import re
import ssl
import time
import urllib.request

try:
    from .lion_voice_client import _load_config, _private_file, _NoRedirect
except ImportError:
    from lion_voice_client import _load_config, _private_file, _NoRedirect


class LionChat:
    def __init__(self, config_path):
        self.config_path = Path(config_path)

    def chat(self, messages, style='normal'):
        started = time.monotonic()
        try:
            config = json.loads(_private_file(self.config_path, 4096))
            if (type(config) is not dict or set(config) != {'enabled', 'voice_config'}
                    or config['enabled'] is not True):
                raise ValueError('disabled')
            endpoint, certificate, token = _load_config(config['voice_config'])
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                urllib.request.HTTPSHandler(context=ssl.create_default_context(cadata=certificate)))
            request = urllib.request.Request(endpoint.removesuffix('/speak') + '/chat',
                json.dumps({'messages': messages}).encode(),
                {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token})
            budget = 4.0 if style == 'more_detail' else 2.0
            with opener.open(request, timeout=budget) as response:
                if response.status != 200 or response.headers.get_content_type() != 'application/json':
                    raise ValueError('invalid response')
                raw = response.read(65537)
                if len(raw) > 65536 or time.monotonic() - started > budget:
                    raise ValueError('reply deadline')
            result = json.loads(raw)
            text, model = result.get('reply'), result.get('model')
            if (result.get('motion_enabled') is not False or type(text) is not str
                    or not text.strip() or len(text) > 1500 or '<think' in text.lower()
                    or type(model) is not str or not 0 < len(model) <= 160):
                raise ValueError('invalid reply')
            text = ' '.join(text.split())
            limit = 3 if style == 'more_detail' else 1
            sentences = re.findall(r'.+?[.!?](?=\s|$)', text, flags=re.S)
            if len(sentences) >= limit:
                text = ''.join(sentences[:limit]).strip()
            if len(text) > (650 if style == 'more_detail' else 400):
                raise ValueError('reply too long')
            elapsed = round(time.monotonic() - started, 3)
            return dict(reply=text, provider='lion', model=model,
                        first_text_seconds=elapsed, reply_seconds=elapsed)
        except Exception:
            # Keep credential paths, saved context, tokens and backend errors private.
            raise RuntimeError('conversation unavailable') from None
