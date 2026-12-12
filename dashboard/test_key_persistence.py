import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from conversation_settings import Settings, OPENAI_MODEL
from conversation_settings_http import handle
import test_conversation_api as api_tests


class KeyPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Settings(Path(self.temp.name) / 'private/settings.json')

    def test_save_only_survives_reload_for_both_providers_without_network_or_credits(self):
        test = Mock(side_effect=AssertionError('save-only contacted provider'))
        for provider, model in [('openai', OPENAI_MODEL), ('openrouter', 'vendor/paid')]:
            with self.subTest(provider=provider):
                key = provider + '-synthetic-key-for-tests'
                result = self.store.update(dict(action='store', provider=provider,
                    model=model, api_key=key, allow_paid=False), tester=test)
                fresh = Settings(self.store.path)
                self.assertEqual(fresh.load()['profiles'][provider]['api_key'], key)
                self.assertTrue(fresh.status()['profiles'][provider]['key_saved'])
                self.assertEqual(fresh.active()['provider'], 'jetson')
                self.assertTrue(result['saved']); self.assertFalse(result['tested'])
                self.assertNotIn(key, json.dumps(result))
        test.assert_not_called()

    def test_test_reads_key_already_persisted_then_failure_preserves_it(self):
        def failed(data):
            fresh = Settings(self.store.path)
            self.assertEqual(fresh.load()['profiles']['openai']['api_key'], data['api_key'])
            raise ValueError('The conversation test failed or timed out; settings were not changed')
        result = self.store.update(dict(action='save', provider='openai', model=OPENAI_MODEL,
            api_key='synthetic-persistent-key', allow_paid=True), tester=failed)
        self.assertTrue(result['saved']); self.assertFalse(result['tested'])
        self.assertNotIn('settings were not changed', result['test_error'])
        self.assertTrue(Settings(self.store.path).status()['profiles']['openai']['key_saved'])

    def test_replacing_active_key_requires_test_but_saving_unchanged_key_keeps_active(self):
        payload = dict(action='save', provider='openai', model=OPENAI_MODEL,
            api_key='synthetic-original-key', allow_paid=True)
        self.store.update(payload, tester=lambda data: .1)
        self.store.update(dict(payload, action='store'))
        self.assertEqual(self.store.active()['provider'], 'openai')
        self.store.update(dict(payload, action='store', api_key='synthetic-replacement-key'))
        self.assertEqual(self.store.active()['provider'], 'jetson')
        del payload['api_key']
        seen = []
        self.store.update(payload, tester=lambda data: seen.append(data['api_key']) or .1)
        self.assertEqual(seen, ['synthetic-replacement-key'])
        self.assertEqual(self.store.active()['provider'], 'openai')

    def test_authenticated_http_accepts_store_and_masks_saved_key(self):
        from unittest.mock import patch
        payload = dict(action='store', provider='openai', model=OPENAI_MODEL,
            api_key='synthetic-http-store-key', allow_paid=False)
        handler = api_tests.RouteTests().handler('POST', payload)
        with patch('conversation_settings_http.STORE', self.store):
            handle(handler)
        code, response = handler.responses[0]
        self.assertEqual(code, 200)
        self.assertTrue(response['profiles']['openai']['key_saved'])
        self.assertTrue(response['saved'])
        self.assertNotIn(payload['api_key'], json.dumps(response))


if __name__ == '__main__':
    unittest.main()
