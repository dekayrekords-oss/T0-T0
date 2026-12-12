import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import urllib.error

import conversation_settings as settings
import conversation_settings_http as http
from toto_fast_chat import FastChat

KEY = 'test-key-not-a-real-credential'
SAVE = dict(action='save', model='openrouter/free', api_key=KEY, allow_paid=False)


def response(text='A short answer.'):
    return io.BytesIO(b'data: ' + json.dumps({'choices':[{'delta':{'content':text}}]}).encode() + b'\n\ndata: [DONE]\n')


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = settings.Settings(Path(self.temp.name)/'private/settings.json')

    def save(self, **overrides):
        return self.store.update(dict(SAVE, **overrides), tester=lambda data:.2)

    def test_private_write_status_never_returns_secret_and_blank_preserves(self):
        status = self.save()
        self.assertEqual(status['test_seconds'], .2)
        self.assertNotIn(KEY, json.dumps(status))
        self.assertNotIn('api_key', status)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.path.parent.stat().st_mode & 0o777, 0o700)
        self.store.update(dict(action='save', model='another/model:free', allow_paid=False), tester=lambda data:.1)
        self.assertEqual(self.store.load()['profiles']['openrouter']['api_key'], KEY)
        self.assertEqual(self.store.status()['model'], 'another/model:free')

    def test_bad_test_keeps_saved_key_but_deactivates_changed_profile(self):
        self.save()
        result = self.store.update(dict(SAVE, model='other/model:free'),
            tester=lambda data:(_ for _ in ()).throw(ValueError('test failed')))
        reloaded = settings.Settings(self.store.path)
        self.assertEqual(reloaded.load()['profiles']['openrouter']['api_key'], KEY)
        self.assertEqual(reloaded.load()['profiles']['openrouter']['model'], 'other/model:free')
        self.assertEqual(reloaded.active()['provider'], 'jetson')
        self.assertTrue(result['saved']); self.assertFalse(result['tested'])
        self.assertEqual(result['test_error'], 'test failed')
        self.assertNotIn(KEY, json.dumps(result))

    def test_paid_opt_in_and_strict_keys(self):
        for fields in [dict(allow_paid=1), dict(api_key=KEY+'\n'),
                       dict(model='https://evil.example/model'), dict(url='https://evil.example'),
                       dict(model='vendor/model:free?paid')]:
            with self.subTest(fields=list(fields)), self.assertRaises(ValueError):
                self.save(**fields)
        self.assertFalse(self.store.path.exists())
        denied = self.save(model='vendor/paid')
        self.assertTrue(denied['saved']); self.assertFalse(denied['enabled'])
        self.assertIn('permission', denied['test_error'])
        self.save(model='vendor/paid', allow_paid=True)
        self.assertTrue(self.store.status()['allow_paid'])

    def test_disable_keeps_key_remove_erases_it(self):
        self.save()
        self.assertFalse(self.store.update({'action':'local'})['enabled'])
        self.assertTrue(self.store.status()['key_saved'])
        self.store.update({'action':'remove'})
        self.assertNotIn(KEY, self.store.path.read_text())
        self.assertFalse(self.store.status()['key_saved'])

    def test_unsafe_permissions_and_symlink_refused(self):
        self.save()
        self.store.path.chmod(0o644)
        with self.assertRaises(ValueError): self.store.load()
        self.store.path.unlink()
        target = self.store.path.with_name('target')
        target.write_text('{}')
        self.store.path.symlink_to(target)
        with self.assertRaises(OSError): self.store.load()
        self.assertEqual(target.read_text(), '{}')

    def test_probe_only_sends_synthetic_text_to_fixed_url(self):
        calls=[]
        def opened(request, timeout):
            calls.append(request)
            return io.BytesIO(b'{"choices":[{"message":{"content":"READY"}}]}')
        settings.probe(settings.checked(dict(enabled=True, model=SAVE['model'], api_key=KEY, allow_paid=False)),
            opener=SimpleNamespace(open=opened))
        self.assertEqual(calls[0].full_url, settings.OPENROUTER_URL)
        self.assertEqual(json.loads(calls[0].data)['messages'], [{'role':'user','content':'Reply with READY.'}])
        self.assertEqual(calls[0].get_header('Authorization'), 'Bearer '+KEY)
        self.assertIsNone(settings.NoRedirect().redirect_request(None,None,307,None,None,None))

    def test_probe_errors_never_include_upstream_secret(self):
        for error in [ValueError(KEY), urllib.error.HTTPError(settings.OPENROUTER_URL,401,KEY,{},None)]:
            def opened(*args, **kwargs): raise error
            with self.assertRaises(ValueError) as caught:
                settings.probe(dict(enabled=True, model=SAVE['model'], api_key=KEY, allow_paid=False),
                    opener=SimpleNamespace(open=opened))
            self.assertNotIn(KEY, str(caught.exception))


class RouteTests(unittest.TestCase):
    def handler(self, method='GET', payload=None, **headers):
        raw=json.dumps(payload).encode() if payload is not None else b''
        h=SimpleNamespace(path=http.PATH, command=method, headers={'Authorization':'owner',
            'Content-Type':'application/json', 'X-Toto-Request':'1', 'Origin':'https://toto.local:8443',
            'Content-Length':str(len(raw)), **headers},
            server=SimpleNamespace(authorization=b'owner',allowed_origins=('https://toto.local:8443',)),
            rfile=io.BytesIO(raw), responses=[])
        h.reply=lambda code, data, mime:h.responses.append((code,json.loads(data)))
        return h

    def test_authentication_origin_and_request_framing(self):
        for headers,code in [({'Authorization':'wrong'},401),({'Origin':'https://evil.example'},403),
                            ({'X-Toto-Request':'0'},403),({'Content-Type':'text/plain'},403),
                            ({'Transfer-Encoding':'chunked'},400),({'Content-Length':'9999'},413)]:
            h=self.handler('POST',SAVE,**headers)
            with patch.object(http.STORE,'update') as update:
                self.assertTrue(http.handle(h));self.assertEqual(h.responses[0][0],code);update.assert_not_called()

    def test_route_reads_only_masked_status(self):
        h=self.handler()
        with patch.object(http.STORE,'status',return_value={'key_saved':True}):
            http.handle(h)
        self.assertEqual(h.responses,[(200,{'key_saved':True})])

    def test_invalid_json_not_reflected(self):
        h=self.handler('POST',SAVE)
        raw=('broken-'+KEY).encode();h.rfile=io.BytesIO(raw);h.headers['Content-Length']=str(len(raw))
        http.handle(h)
        self.assertEqual(h.responses[0][0],400)
        self.assertNotIn(KEY,json.dumps(h.responses))


class RoutingTests(unittest.TestCase):
    def chat(self, config):
        c=FastChat.__new__(FastChat)
        c.provider='jetson';c.model='toto-local';c.key=None
        c.settings=SimpleNamespace(load=lambda:dict(config))
        c.guard=lambda text,vision,request:dict(reply=text.replace('unsupported claim','guarded reply'))
        c.requests=[]
        def opened(request,timeout):
            c.requests.append(request)
            return response('A useful answer.')
        c.opener=SimpleNamespace(open=opened)
        return c

    def test_settings_reload_next_turn_and_never_send_key_to_local(self):
        config=dict(enabled=True,model='vendor/model:free',api_key=KEY,allow_paid=False)
        c=self.chat(config)
        result=c.chat({'text':'Why blue?', 'vision':False})
        self.assertEqual(result['provider'],'openrouter')
        self.assertEqual(c.requests[-1].get_header('Authorization'),'Bearer '+KEY)
        config['enabled']=False
        result=c.chat({'text':'Why red?', 'vision':False})
        self.assertEqual(result['provider'],'jetson')
        self.assertIsNone(c.requests[-1].get_header('Authorization'))
        self.assertNotIn(KEY,json.dumps(result))

    def test_failing_host_falls_back_then_cools_down_and_retries_new_key(self):
        config=dict(enabled=True,model='vendor/model:free',api_key=KEY,allow_paid=False)
        c=self.chat(config)
        def opened(request,timeout):
            c.requests.append(request)
            if request.full_url.startswith('https:'): raise ValueError(KEY)
            return response('unsupported claim.')
        c.opener=SimpleNamespace(open=opened)
        result=c.chat({'text':'hi', 'vision':False})
        self.assertEqual(result['reply'],'guarded reply.')
        self.assertEqual(result['provider'],'jetson');self.assertTrue(result['fallback'])
        self.assertEqual(len(c.requests),2)
        c.chat({'text':'hi again','vision':False})
        self.assertEqual(len(c.requests),3)
        config['api_key']='replacement-test-key-only'
        c.chat({'text':'hi','vision':False})
        self.assertEqual(len(c.requests),5)
        self.assertNotIn(KEY,json.dumps(result))

    def test_invalid_saved_settings_fall_back_local_without_key(self):
        c=self.chat({})
        c.settings.load=lambda:(_ for _ in ()).throw(ValueError('invalid config'))
        self.assertEqual(c.chat({'text':'hello','vision':False})['provider'],'jetson')
        self.assertIsNone(c.requests[-1].get_header('Authorization'))


if __name__=='__main__': unittest.main()
