import unittest
from unittest.mock import patch
import spoken_client


class SpokenClientStreamTests(unittest.TestCase):
    def test_default_call_keeps_legacy_chat_path(self):
        with patch.object(spoken_client, 'request', return_value={'reply': 'ok'}) as request:
            self.assertEqual(spoken_client.ask_model({'messages': []}), {'reply': 'ok'})
        request.assert_called_once_with('/chat', {'messages': []}, on_delta=None)

    def test_callback_selects_stream_path_and_receives_final_result(self):
        with patch.object(spoken_client, 'request', return_value={'reply': 'finished'}) as request:
            callback = lambda _: None
            self.assertEqual(spoken_client.ask_model({'messages': []}, on_delta=callback), {'reply': 'finished'})
        request.assert_called_once_with('/chat-stream', {'messages': []}, on_delta=callback)


if __name__ == '__main__':
    unittest.main()
