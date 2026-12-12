import time
import unittest
import spoken_backend as sb


class DelayedStream:
    def __init__(self):
        self.calls = []

    def __call__(self, path, payload, deadline):
        self.calls.append((path, payload))
        if path == '/api/ps':
            return {'models': [{'name': sb.MODEL, 'context_length': 8192}]}
        raise AssertionError(path)

    def stream_chat(self, payload, deadline):
        yield {'message': {'content': 'First sentence. '}, 'done': False}
        time.sleep(.02)
        yield {'message': {'content': 'Second sentence.'}, 'done': True,
               'done_reason': 'stop'}


class StreamingContractTests(unittest.TestCase):
    def test_first_delta_arrives_before_done(self):
        fake = DelayedStream()
        backend = sb.SpokenBackend(fake, clock=lambda: 1.)
        backend.ready_until = 10.
        events = list(backend.chat_stream({'messages': [
            {'role': 'system', 'content': 'x'}, {'role': 'user', 'content': 'hello'}]}))
        self.assertEqual(events[0], {'delta': 'First sentence. '})
        self.assertFalse(events[0].get('done', False))
        self.assertEqual(events[-1]['result']['reply'], 'First sentence. Second sentence.')
        self.assertEqual(fake.calls[0][0], '/api/ps')


if __name__ == '__main__':
    unittest.main()
