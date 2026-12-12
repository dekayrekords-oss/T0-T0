import io
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import listener_chat


SID1 = 'A' * 43
SID2 = 'B' * 43
START = {'session_id': SID1, 'storage': 'ram', 'speaker_identity': 'unknown',
         'durable_memories_changed': False, 'motion_enabled': False}
END = {'ended': True, 'durable_memories_changed': False,
       'model_cancellation_confirmed': False, 'motion_enabled': False}


class _Response:
    code = 200

    def __init__(self, value):
        self.value = json.dumps(value).encode()

    def read(self, limit):
        return self.value

    def close(self):
        pass


class _Opener:
    def __init__(self, value):
        self.value, self.requests = value, []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return _Response(self.value)


class ChildProtocolTests(unittest.TestCase):
    def child(self, payload, *, session=False, response=START):
        opener = _Opener(response)
        stdin = type('Input', (), {'buffer': io.BytesIO(json.dumps(payload).encode() + b'\n')})()
        stdout = io.StringIO()
        with patch.object(listener_chat, '_read_credential', side_effect=(b'cert', b'password')), \
                patch.object(listener_chat.ssl, 'create_default_context', return_value=type('Context', (), {})()), \
                patch.object(listener_chat.urllib.request, 'build_opener', return_value=opener), \
                patch.object(listener_chat.sys, 'stdin', stdin), \
                patch.object(listener_chat.sys, 'stdout', stdout):
            self.assertEqual(listener_chat._child(session=session), 0)
        return opener.requests, json.loads(stdout.getvalue())

    def test_session_start_posts_closed_empty_json_body(self):
        requests, result = self.child({}, session=True)
        self.assertEqual(result, START)
        request, _ = requests[0]
        self.assertEqual(request.full_url, listener_chat.SESSION_URL)
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(request.data, b'{}')

    def test_session_chat_preserves_confirmed_id_and_no_history(self):
        payload = {'text': 'Toto hello', 'vision': False, 'history': [], 'session_id': SID1}
        requests, result = self.child(payload, response={'reply': 'Hello.'})
        self.assertEqual(result, {'reply': 'Hello.'})
        request, _ = requests[0]
        self.assertEqual(request.full_url, listener_chat.URL)
        self.assertEqual(json.loads(request.data), payload)

    def test_parent_rejects_malformed_session_ipc_envelopes(self):
        api = listener_chat.DashboardChat()
        for malformed in ({}, {'session_id': SID1}, dict(START, motion_enabled=True),
                          dict(END, session_id=SID1)):
            with self.subTest(malformed=malformed):
                with patch.object(api, '_run', return_value=malformed):
                    with self.assertRaises(RuntimeError):
                        api.session_start()
        with patch.object(api, '_run', return_value={'ended': 'yes'}):
            with self.assertRaises(RuntimeError):
                api.session_end(SID1)


class _Clock:
    def __init__(self):
        self.now = 1.0

    def __call__(self):
        return self.now


class _Capture:
    def capture(self):
        return b'private pcm'


class _ASR:
    def __init__(self, phrases):
        self.phrases = iter(phrases)
        self.closed = False

    def transcribe(self, pcm):
        return next(self.phrases)

    def close(self):
        self.closed = True


class _Voice:
    def __init__(self):
        self.calls = []

    def respond(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return False


class _Chat:
    def __init__(self, *, ids=(SID1, SID2), start_error=None, chat_error=None,
                 start_gate=None, chat_gate=None):
        self.ids = iter(ids)
        self.start_error, self.chat_error = start_error, chat_error
        self.start_gate, self.chat_gate = start_gate, chat_gate
        self.started = threading.Event()
        self.chat_started = threading.Event()
        self.calls = []

    def session_start(self):
        self.calls.append(('start',))
        self.started.set()
        if self.start_gate is not None:
            self.start_gate.wait(2)
        if self.start_error:
            raise self.start_error
        return dict(START, session_id=next(self.ids))

    def session_end(self, sid):
        self.calls.append(('end', sid))
        return dict(END)

    def __call__(self, payload, **kwargs):
        self.calls.append(('chat', dict(payload)))
        self.chat_started.set()
        if self.chat_gate is not None:
            self.chat_gate.wait(2)
        if self.chat_error:
            raise self.chat_error
        return {'reply': 'Private response.'}


class ListenerLifecycleTests(unittest.TestCase):
    def host(self, phrases, chat):
        from companion_listener import NoMotionListener
        # The current robot owner routes stop through a hardware adapter. These
        # dialogue tests must not even import that adapter, let alone call it.
        boundary = patch.dict('sys.modules', {
            'toto_attention_listener': SimpleNamespace(execute_voice_command=lambda *a, **kw: {'test_only': True}),
            'toto_audio_io': SimpleNamespace(TotoAudioController=lambda: None)})
        boundary.start(); self.addCleanup(boundary.stop)
        self.clock = _Clock()
        self.voice = _Voice()
        return NoMotionListener(_Capture(), _ASR(phrases), chat, self.voice,
                                quiet=False, clock=self.clock)

    def step_in_thread(self, host):
        result = []
        thread = threading.Thread(target=lambda: result.append(host.step()))
        thread.start()
        return thread, result

    def test_normal_turns_reuse_one_explicit_session_without_history(self):
        chat = _Chat(ids=(SID1,))
        host = self.host(('Toto explain stars', 'and what next'), chat)
        self.assertEqual(host.step()['state'], 'replied')
        self.clock.now += 1
        self.assertEqual(host.step()['state'], 'replied')
        self.assertEqual([entry[0] for entry in chat.calls], ['start', 'chat', 'chat'])
        payloads = [entry[1] for entry in chat.calls if entry[0] == 'chat']
        self.assertEqual([payload['session_id'] for payload in payloads], [SID1, SID1])
        self.assertEqual([payload['history'] for payload in payloads], [[], []])
        host.close()
        self.assertEqual(chat.calls[-1], ('end', SID1))

    def test_close_during_allocation_revokes_late_id_and_never_dispatches(self):
        release = threading.Event()
        chat = _Chat(start_gate=release)
        host = self.host(('Toto explain stars',), chat)
        thread, result = self.step_in_thread(host)
        self.assertTrue(chat.started.wait(1))
        host.close()
        release.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0]['state'], 'stopped')
        self.assertEqual([entry[0] for entry in chat.calls], ['start', 'end'])
        self.assertEqual(chat.calls[-1], ('end', SID1))

    def test_close_during_reply_revokes_and_discards_late_reply(self):
        release = threading.Event()
        chat = _Chat(chat_gate=release)
        host = self.host(('Toto explain stars',), chat)
        thread, result = self.step_in_thread(host)
        self.assertTrue(chat.chat_started.wait(1))
        host.close()
        release.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0]['state'], 'stopped')
        self.assertEqual([entry[0] for entry in chat.calls], ['start', 'chat', 'end'])
        self.assertEqual(chat.calls[-1], ('end', SID1))
        self.assertEqual(self.voice.calls, [])

    def test_quiet_and_cancel_each_revoke_the_active_dialogue_session(self):
        for phrase in ('Toto quiet', 'Toto stop'):
            with self.subTest(phrase=phrase):
                chat = _Chat(ids=(SID1,))
                host = self.host(('Toto explain stars', phrase), chat)
                self.assertEqual(host.step()['state'], 'replied')
                self.clock.now += 1
                host.step()
                self.assertEqual([entry for entry in chat.calls if entry[0] == 'end'], [('end', SID1)])
                self.assertEqual(len([entry for entry in chat.calls if entry[0] == 'chat']), 1)

    def test_expiry_revokes_unheard_turn_and_next_awake_episode_starts_fresh(self):
        chat = _Chat(ids=(SID1, SID2))
        host = self.host(('Toto explain stars', 'not a wake', 'Toto new question'), chat)
        self.assertEqual(host.step()['state'], 'replied')
        self.clock.now += 21
        self.assertEqual(host.step()['state'], 'ignored')
        self.assertIn(('end', SID1), chat.calls)
        self.clock.now += 1
        self.assertEqual(host.step()['state'], 'replied')
        payloads = [entry[1] for entry in chat.calls if entry[0] == 'chat']
        self.assertEqual([payload['session_id'] for payload in payloads], [SID1, SID2])

    def test_allocation_or_chat_failure_never_replays_current_awake_episode(self):
        for failure in ('allocation', 'chat'):
            with self.subTest(failure=failure):
                chat = _Chat(start_error=RuntimeError('no lease') if failure == 'allocation' else None,
                             chat_error=RuntimeError('uncertain') if failure == 'chat' else None)
                host = self.host(('Toto explain stars', 'repeat this turn', 'Toto new episode'), chat)
                if failure == 'allocation':
                    self.assertEqual(host.step()['state'], 'session_unavailable')
                else:
                    self.assertEqual(host.step()['state'], 'session_unavailable')
                self.clock.now += 1
                host.step()
                self.assertEqual(sum(entry[0] == 'start' for entry in chat.calls), 1)
                self.assertEqual(sum(entry[0] == 'chat' for entry in chat.calls),
                                 0 if failure == 'allocation' else 1)
                self.clock.now += 21
                if failure == 'allocation':
                    chat.start_error = None
                else:
                    chat.chat_error = None
                self.assertEqual(host.step()['state'], 'replied')
                self.assertEqual(sum(entry[0] == 'start' for entry in chat.calls), 2)
                self.assertEqual(sum(entry[0] == 'chat' for entry in chat.calls),
                                 1 if failure == 'allocation' else 2)


if __name__ == '__main__':
    unittest.main()
