import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from apply_toto_style import STYLE, URL, apply, payload, request_client


class StyleTests(unittest.TestCase):
    def setUp(self):
        self.before = dict(personality='Previous style', memory='Preserve exact notes', rooms=['Study', 'Kitchen'])

    def test_payload_changes_only_style_and_preserves_original(self):
        before = copy.deepcopy(self.before)
        after = payload(self.before)
        self.assertEqual(after['memory'], before['memory'])
        self.assertEqual(after['rooms'], before['rooms'])
        self.assertEqual(after['personality'], STYLE)
        self.assertEqual(before, self.before)
        self.assertLessEqual(len(STYLE), 600)

    def test_unexpected_or_normalizing_schema_rejected(self):
        for bad in (dict(self.before, other='data'), dict(self.before, rooms=['Study', 'Study']),
                    dict(self.before, rooms=[' Study']), dict(self.before, memory=None)):
            with self.subTest(bad=bad), self.assertRaises(ValueError): payload(bad)

    def test_native_api_client_uses_required_request_marker_and_trusted_tls(self):
        with tempfile.TemporaryDirectory() as folder:
            secrets = Path(folder)
            (secrets / 'password').write_text('test-only-password')
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b'{}'
            with patch('apply_toto_style.ssl.create_default_context') as context, \
                    patch('apply_toto_style.urllib.request.urlopen', return_value=response) as opened:
                client = request_client(secrets)
                self.assertEqual(client('/api/companion/settings', {'personality': 'test'}), {})
                req = opened.call_args.args[0]
                self.assertEqual(req.full_url, URL + '/api/companion/settings')
                self.assertEqual(req.get_header('X-toto-request'), '1')
                self.assertIsNone(req.get_header('Origin'))
                self.assertEqual(req.get_header('Content-type'), 'application/json')
                context.assert_called_once_with(cafile=str(secrets / 'cert.pem'))
                self.assertIs(opened.call_args.kwargs['context'], context.return_value)

    def test_apply_backup_and_readback(self):
        current = copy.deepcopy(self.before)
        paths = []
        def request(path, data=None):
            paths.append(path)
            if data is not None:
                current.update(copy.deepcopy(data))
            return copy.deepcopy(current)
        with tempfile.TemporaryDirectory() as folder:
            result = apply(request, folder)
            self.assertTrue(result['style_saved'])
            self.assertTrue(result['non_style_fields_unchanged'])
            self.assertFalse(result['restart_requested'])
            self.assertEqual(Path(result['backup']).stat().st_mode & 0o777, 0o600)
            self.assertEqual(set(paths), {'/api/companion/settings'})

    def test_changed_before_write_aborts(self):
        calls = []
        def request(path, data=None):
            self.assertIsNone(data)
            calls.append(path)
            return self.before if len(calls) == 1 else dict(self.before, memory='New concurrent note')
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(RuntimeError):
            apply(request, folder)
        self.assertEqual(len(calls), 2)

    def test_readback_mismatch_is_not_silently_restored(self):
        writes = []
        def request(path, data=None):
            if data is not None:
                writes.append(data)
            return copy.deepcopy(self.before)
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(RuntimeError):
            apply(request, folder)
        self.assertEqual(len(writes), 1)


if __name__ == '__main__':
    unittest.main()
