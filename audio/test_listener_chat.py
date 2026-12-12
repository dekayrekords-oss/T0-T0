import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import listener_chat as client

PAYLOAD = dict(text='synthetic greeting', vision=False, history=[])


class ClientValidationTests(unittest.TestCase):
    def evidence(self, **changes):
        diagnostic = dict(schema='spoken-availability-v1', reason='preparation_required',
            phase='status', inference_state='not_started', http_status=503, quarantined=False)
        diagnostic.update(changes)
        return dict(ready=False, state='prepare_required', diagnostics=diagnostic, motion_enabled=False)

    def test_availability_is_closed_typed_and_copied(self):
        evidence = self.evidence()
        checked = client._availability(evidence)
        self.assertEqual(checked, evidence)
        self.assertIsNot(checked, evidence); self.assertIsNot(checked['diagnostics'], evidence['diagnostics'])
        for field, value in [('quarantined', 0), ('quarantined', 1), ('quarantined', None),
                             ('http_status', 503.0), ('http_status', True), ('http_status', None),
                             ('reason', 'SECRET'), ('phase', 'SECRET'), ('inference_state', 'cancelled')]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                client._availability(self.evidence(**{field:value}))
        for field, value in [('ready', 0), ('motion_enabled', 0), ('motion_enabled', True),
                             ('state', 'prepared'), ('extra', 'SECRET')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                client._availability(dict(evidence, **{field:value}))

    def test_ambiguous_and_malformed_evidence_never_prepare(self):
        api = client.DashboardChat(spoken=True)
        cases = [dict(ready=False, state='unavailable', diagnostics=None, motion_enabled=False),
                 self.evidence(quarantined=True), self.evidence(inference_state='unknown'),
                 self.evidence(reason='busy'), self.evidence(quarantined=0), self.evidence(http_status=503.0)]
        for evidence in cases:
            with self.subTest(evidence=evidence), patch.object(api, 'availability', return_value=evidence), \
                 patch.object(api, 'prepare') as prepare:
                self.assertFalse(api.ensure_ready()); prepare.assert_not_called()
        for error in (RuntimeError('SECRET'), ValueError('SECRET')):
            with patch.object(api, 'availability', side_effect=error), patch.object(api, 'prepare') as prepare:
                self.assertFalse(api.ensure_ready()); prepare.assert_not_called()

    def test_strict_json_rejects_nested_duplicates_and_nonfinite(self):
        for raw in (b'{"ready":false,"ready":true}', b'{"d":{"x":1,"x":2}}',
                    b'{"d":NaN}', b'{"d":Infinity}', b'{"d":-Infinity}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                client.listener_inputs.strict_json(raw)

    def test_child_availability_closes_response_and_error(self):
        import urllib.error
        raw = json.dumps(self.evidence()).encode()
        stream = io.BytesIO(raw)
        error = urllib.error.HTTPError('https://127.0.0.1:8443/',503,'SECRET',{},stream)
        response = Mock(code=200)
        response.read.return_value = json.dumps(dict(ready=True,state='prepared',diagnostics=None,motion_enabled=False)).encode()
        for outcome in (response, error):
            opener = Mock()
            if outcome is error: opener.open.side_effect = error
            else: opener.open.return_value = response
            output = io.StringIO()
            with self.subTest(outcome=type(outcome).__name__), \
                 patch.object(client.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(b'{}\n'))), \
                 patch.object(client, '_read_credential', side_effect=[b'cert',b'synthetic-password']), \
                 patch.object(client.ssl, 'create_default_context', return_value=Mock()), \
                 patch.object(client.urllib.request, 'build_opener', return_value=opener), \
                 contextlib.redirect_stdout(output):
                client._child(spoken=True, availability=True)
                self.assertIn('ready', json.loads(output.getvalue()))
            self.assertEqual(opener.open.call_args.args[0].method, 'GET')
        response.close.assert_called_once_with(); self.assertTrue(stream.closed)

    def test_availability_gate_prepares_only_explicit_transition(self):
        evidence = {'ready': False, 'state': 'prepare_required', 'motion_enabled': False,
                    'diagnostics': {'schema':'spoken-availability-v1','reason':'preparation_required',
                    'phase':'status','inference_state':'not_started','http_status':503,'quarantined':False}}
        api = client.DashboardChat(spoken=True)
        with patch.object(api, 'availability', return_value=evidence), patch.object(api, 'prepare', return_value=True) as prepare:
            self.assertTrue(api.ensure_ready()); prepare.assert_called_once()

    def test_availability_gate_never_prepares_on_ambiguous_false(self):
        evidence = {'ready': False, 'state': 'unavailable', 'motion_enabled': False,
                    'diagnostics': {'schema':'spoken-availability-v1','reason':'busy',
                    'phase':'status','inference_state':'unknown','http_status':503,'quarantined':False}}
        api = client.DashboardChat(spoken=True)
        with patch.object(api, 'availability', return_value=evidence), patch.object(api, 'prepare') as prepare:
            self.assertFalse(api.ensure_ready()); prepare.assert_not_called()
    def test_spoken_selection_explicit_and_default_unchanged(self):
        self.assertFalse(client.DashboardChat().spoken)
        self.assertTrue(client.DashboardChat(spoken=True).spoken)
        with self.assertRaises(ValueError):client.DashboardChat(spoken=1)

    def test_legacy_readiness_is_inert_spoken_is_fail_closed(self):
        with patch.object(client.DashboardChat,'_run') as run:
            self.assertTrue(client.DashboardChat().ready());run.assert_not_called()
            run.return_value={'reply':'ready'}
            self.assertTrue(client.DashboardChat(spoken=True).ready())
            self.assertEqual(run.call_args.args,(b'{}\n','--spoken-ready-child'))
            run.return_value={'reply':'other'}
            self.assertFalse(client.DashboardChat(spoken=True).ready())
            run.side_effect=RuntimeError('unavailable')
            self.assertFalse(client.DashboardChat(spoken=True).ready())

    def test_spoken_chat_never_uses_legacy_operation(self):
        with patch.object(client.DashboardChat,'_run',return_value={'reply':'test'}) as run:
            client.DashboardChat(spoken=True)(PAYLOAD)
            self.assertEqual(run.call_args.args[1],'--spoken-child')

    def test_preparation_is_explicit_private_and_no_legacy_io(self):
        with patch.object(client.DashboardChat,'_run',return_value={'reply':'ready'}) as run:
            self.assertTrue(client.DashboardChat().prepare());run.assert_not_called()
            self.assertTrue(client.DashboardChat(spoken=True).prepare())
            run.assert_called_once_with(b'{}\n','--spoken-prepare-child',timeout=35)
            run.side_effect=RuntimeError('unavailable')
            self.assertFalse(client.DashboardChat(spoken=True).prepare())

    def test_strict_payload(self):
        for payload in (None, {}, dict(PAYLOAD, vision=0), dict(PAYLOAD, command='drive'),
                        dict(PAYLOAD, text=''), dict(PAYLOAD, text='x\x7f'),
                        dict(PAYLOAD, history=[dict(role='system', content='x')]),
                        dict(PAYLOAD, history=[dict(role='user', content='x')] * 7)):
            with self.assertRaises(RuntimeError):
                client.DashboardChat()(payload)

    def test_constructor_and_validation_have_no_io(self):
        with patch.object(client.subprocess, 'Popen') as launch:
            client.DashboardChat()
            with self.assertRaises(RuntimeError):
                client.DashboardChat()({})
        launch.assert_not_called()

    def test_reply_ignores_actions(self):
        self.assertEqual(client._reply(dict(reply='hi', actions=['drive'], motion_enabled=True)), {'reply': 'hi'})

    def test_reply_rejects_bad_data(self):
        for reply in (None, {}, {'reply': ''}, {'reply': 'x'*1501}, {'reply': '\x00'}):
            with self.assertRaises((ValueError, TypeError)):
                client._reply(reply)

    def test_timeout_bounds(self):
        for timeout in (0, 26, True, float('nan')):
            with self.assertRaises(ValueError):
                client.DashboardChat(timeout=timeout)
        for timeout in (9, 18, 25):
            self.assertEqual(client.DashboardChat(timeout=timeout).timeout, timeout)

    def test_redirect_never_forwards_credentials(self):
        self.assertIsNone(client._NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_child_private_headers_tls_and_filtered_reply(self):
        context = SimpleNamespace(check_hostname=True, verify_mode=None)
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{"reply":"hello","actions":["drive"]}'
        opener = Mock()
        opener.open.return_value = response
        output = io.StringIO()
        with patch.object(client.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(json.dumps(PAYLOAD).encode()+b'\n'))), \
                patch.object(client, '_read_credential', side_effect=[b'cert', b'not-a-real-credential']), \
                patch.object(client.ssl, 'create_default_context', return_value=context), \
                patch.object(client.urllib.request, 'build_opener', return_value=opener) as build, \
                contextlib.redirect_stdout(output):
            self.assertEqual(client._child(), 0)
        self.assertEqual(json.loads(output.getvalue()), {'reply': 'hello'})
        self.assertNotIn('credential', output.getvalue())
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, client.URL)
        self.assertEqual(req.get_header('X-toto-request'), '1')
        self.assertEqual(context.verify_mode, client.ssl.CERT_REQUIRED)
        self.assertFalse(context.check_hostname)
        self.assertTrue(any(isinstance(handler, client._NoRedirect) for handler in build.call_args.args))
        self.assertTrue(any(isinstance(handler, client.urllib.request.ProxyHandler) and not handler.proxies
                            for handler in build.call_args.args))

    def test_child_errors_only_sanitized(self):
        output = io.StringIO()
        with patch.object(client.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(b'bad\n'))), \
                contextlib.redirect_stdout(output):
            client._child()
        self.assertEqual(output.getvalue().strip(), '{"error":"unavailable"}')


class CredentialReadTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.directory.cleanup()

    def path(self, name, data=b'x', mode=0o600):
        path = Path(self.directory.name) / name
        path.write_bytes(data)
        os.chmod(path, mode)
        return str(path)

    def test_regular_owned_single_link_and_bounds(self):
        path = self.path('credential', b'cert')
        self.assertEqual(client._read_credential(path, 4), b'cert')
        with self.assertRaises(ValueError):
            client._read_credential(self.path('empty', b''), 4)
        with self.assertRaises(ValueError):
            client._read_credential(self.path('large', b'12345'), 4)
        link = Path(self.directory.name) / 'link'
        link.symlink_to(path)
        with self.assertRaises(ValueError):
            client._read_credential(str(link), 4)

    def test_fifo_rejected_without_blocking(self):
        fifo = Path(self.directory.name) / 'fifo'
        os.mkfifo(fifo, 0o600)
        with self.assertRaises(ValueError):
            client._read_credential(str(fifo), 4)

    def test_hard_link_and_foreign_owner_are_rejected(self):
        path = self.path('hard-linked', b'cert')
        os.link(path, str(Path(self.directory.name) / 'second'))
        with self.assertRaises(ValueError):
            client._read_credential(path, 4)
        regular = self.path('foreign-owner', b'cert')
        uid = os.geteuid()
        with patch.object(client.os, 'geteuid', return_value=uid + 1):
            with self.assertRaises(ValueError):
                client._read_credential(regular, 4)

    def test_rejected_file_descriptor_is_closed_and_error_sanitized(self):
        path = self.path('invalid-private-file', b'12345')
        original_open = client.os.open
        opened = []
        def track(*args, **kwargs):
            fd = original_open(*args, **kwargs)
            opened.append(fd)
            return fd
        with patch.object(client.os, 'open', side_effect=track):
            with self.assertRaisesRegex(ValueError, '^invalid private credential$'):
                client._read_credential(path, 4)
        self.assertEqual(len(opened), 1)
        with self.assertRaises(OSError):
            os.fstat(opened[0])

    def test_password_requires_private_mode(self):
        path = self.path('password', b'secret', 0o640)
        with self.assertRaises(ValueError):
            client._read_credential(path, 512, password=True)
        os.chmod(path, 0o600)
        self.assertEqual(client._read_credential(path, 512, password=True), b'secret')

    def test_public_certificate_is_readable_but_never_group_or_world_writable(self):
        path = self.path('public-cert', b'cert', 0o644)
        self.assertEqual(client._read_credential(path, 65536), b'cert')
        for mode in (0o664, 0o646, 0o666):
            os.chmod(path, mode)
            with self.subTest(mode=oct(mode)), self.assertRaises(ValueError):
                client._read_credential(path, 65536)

    def test_post_open_growth_is_rejected(self):
        path = self.path('growth', b'cert')
        original_read = client.os.read
        grown = [False]

        def read_and_grow(fd, count):
            result = original_read(fd, count)
            if result and not grown[0]:
                with open(path, 'ab') as stream:
                    stream.write(b'growth')
                grown[0] = True
            return result

        with patch.object(client.os, 'read', side_effect=read_and_grow):
            with self.assertRaises(ValueError):
                client._read_credential(path, 64)


class ChildProtocolTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.children = []
        self.real_popen = subprocess.Popen

    def tearDown(self):
        self.directory.cleanup()

    def launch(self, *args, **kwargs):
        proc = self.real_popen(*args, **kwargs)
        self.children.append(proc)
        return proc

    def run_fake(self, body, *, valid=True):
        worker = Path(self.directory.name) / 'fake.py'
        worker.write_text('import json,sys,time\nr=json.loads(sys.stdin.readline())\n'+body+'\n')
        api = client.DashboardChat(python=sys.executable, worker=str(worker), timeout=.2)
        output = io.StringIO()
        with patch.object(client.subprocess, 'Popen', side_effect=self.launch) as launch, \
                contextlib.redirect_stdout(output):
            if valid:
                result = api(PAYLOAD)
            else:
                with self.assertRaisesRegex(RuntimeError, '^chat unavailable$'):
                    api(PAYLOAD)
                result = None
        proc = self.children[-1]
        self.assertIsNotNone(proc.poll())
        self.assertTrue(proc.stdin.closed)
        self.assertTrue(proc.stdout.closed)
        self.assertNotIn(PAYLOAD['text'], str(launch.call_args.args[0]))
        self.assertEqual(launch.call_args.kwargs['stderr'], subprocess.DEVNULL)
        self.assertEqual(output.getvalue(), '')
        return result

    def test_valid_reply(self):
        self.assertEqual(self.run_fake("print(json.dumps({'reply':r['text']}),flush=True)"), {'reply': PAYLOAD['text']})

    def test_partial_timeout_reaps(self):
        start = time.monotonic()
        self.run_fake("sys.stdout.write('{');sys.stdout.flush();time.sleep(5)", valid=False)
        self.assertLess(time.monotonic()-start, 1)

    def test_malformed_json(self):
        self.run_fake("print('no',flush=True)", valid=False)

    def test_oversize_ipc(self):
        self.run_fake("print('x'*20000,flush=True)", valid=False)

    def test_sanitized_child_error(self):
        self.run_fake("print(json.dumps({'error':'unavailable'}),flush=True)", valid=False)

    def test_reply_type(self):
        self.run_fake("print(json.dumps({'reply':123}),flush=True)", valid=False)

    def test_eof(self):
        self.run_fake('sys.exit(0)', valid=False)


if __name__ == '__main__':
    unittest.main()
