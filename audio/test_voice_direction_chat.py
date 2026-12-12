import importlib
import sys
import types
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
# Keep this unit test importable on a checkout without the Jetson's optional
# conversation runtime. The live package supplies these real modules.
if 'conversation_settings' not in sys.modules:
    settings_stub = types.ModuleType('conversation_settings')
    settings_stub.Settings = type('Settings', (), {})
    settings_stub.request_spec = lambda *args, **kwargs: (None, {}, {})
    sys.modules['conversation_settings'] = settings_stub
if 'body_context' not in sys.modules:
    body_stub = types.ModuleType('body_context')
    body_stub.BODY = ''
    body_stub.BodyContext = type('BodyContext', (), {})
    sys.modules['body_context'] = body_stub
mod = importlib.import_module('toto_fast_chat')
direction = importlib.import_module('voice_direction')


def _chat_object():
    obj = mod.FastChat.__new__(mod.FastChat)
    obj._voice_direction = None
    return obj


def test_direction_is_internal_and_consumed_once(monkeypatch):
    obj = _chat_object()
    receipt = {'source': 'kinect_4mic_tdoa', 'bearing': 'left', 'ok': True}
    obj.set_voice_direction(receipt)
    seen = []
    def reply(text, got):
        seen.append(got)
        return 'You are on my left.' if got else 'I cannot determine your direction right now.'
    monkeypatch.setattr(mod, 'direction_reply', reply)
    monkeypatch.setattr(mod, 'direction_context', lambda got: None)
    first = obj.chat({'text': 'Which side am I speaking from?', 'vision': False, 'history': []})
    assert first['reply'] == 'You are on my left.'
    assert seen == [receipt]
    # A second turn must not reuse the old bearing.
    second = obj.chat({'text': 'Which side am I speaking from?', 'vision': False, 'history': []})
    assert seen == [receipt, None]
    assert second['reply'] == 'I cannot determine your direction right now.'


def test_public_payload_cannot_supply_direction():
    try:
        mod.checked_payload({'text': 'hi', 'vision': False, 'history': [],
                             'voice_direction': {'bearing': 'left'}})
    except ValueError:
        pass
    else:
        raise AssertionError('client direction metadata must be rejected')


def test_invalid_public_payload_still_consumes_staged_direction(monkeypatch):
    obj = _chat_object()
    obj.set_voice_direction({'source': 'kinect_4mic_tdoa'})
    try:
        obj.chat({'text': '', 'vision': False, 'history': []})
    except ValueError:
        pass
    else:
        raise AssertionError('invalid request must fail')
    assert obj._voice_direction is None


def _receipt(**changes):
    value = {
        'source': 'kinect_4mic_tdoa', 'speech_source': 'emeet_m1a',
        'ok': True, 'bearing': 'left', 'confidence': .8,
        'calibrated': True, 'front_back_ambiguous': True,
        'reason': 'ok', 'observed_monotonic': 100.0,
    }
    value.update(changes)
    return value


def test_direction_helper_requires_fresh_calibrated_receipt():
    assert direction.checked_direction(_receipt(), now=104)['bearing'] == 'left'
    for bad in (
        _receipt(observed_monotonic=90.0),
        _receipt(observed_monotonic=105.0),
        _receipt(confidence=float('nan')),
        _receipt(source='client'),
        _receipt(calibrated=False),
        _receipt(bearing='back'),
    ):
        assert direction.checked_direction(bad, now=104)['bearing'] == 'unknown'


def test_direction_helper_keeps_front_back_ambiguity_explicit():
    text = direction.direction_context(_receipt(bearing='right'), now=104)
    assert 'Current coarse voice bearing: right.' in text
    assert 'cannot distinguish front from behind' in text
    assert direction.direction_reply('Which side am I speaking from?', _receipt(bearing='center'), now=104).startswith('Your voice sounds centered')


def test_model_gets_transient_context_but_history_does_not(monkeypatch):
    obj = _chat_object()
    obj.provider, obj.model, obj.key = 'jetson', 'toto-local', None
    obj.lion = None
    obj.body_context = None
    obj.learning_context = None
    captured = []
    def fake_generate(payload, messages, style, provider, model, key):
        captured.append(messages)
        return {'reply': 'Okay.', 'provider': provider, 'model': model,
                'first_text_seconds': .01, 'reply_seconds': .02}
    obj._generate = fake_generate
    obj.set_voice_direction(_receipt(bearing='right', observed_monotonic=time.monotonic()))
    payload = {'text': 'What did you hear?', 'vision': False, 'history': []}
    obj.chat(payload)
    assert any('Current coarse voice bearing: right.' in m['content'] for m in captured[0] if m['role'] == 'system')
    assert all('right' not in item.get('content', '') for item in payload['history'])
    # The receipt is one-shot; the next model request must contain UNKNOWN.
    obj.chat(payload)
    assert any('Current voice bearing: UNKNOWN.' in m['content'] for m in captured[1] if m['role'] == 'system')
    assert 'right' not in captured[1][-1]['content']
