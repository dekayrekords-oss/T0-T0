"""Explicit-name speech admission, isolated per thread and per reply."""
from contextlib import contextmanager
import functools
import threading


def route_name_only(parsed, *, name_prompt=False, conversation_active=False):
    out = dict(parsed)
    permitted = (out.get('wake_word_matched') is True or
                 (name_prompt and out.get('wake_detected') is True) or
                 (conversation_active is True and out.get('wake_detected') is True and
                  out.get('speaker_focus') == 'matched' and out.get('command') is None))
    out['speech_addressed'] = permitted
    out['ambient'] = False
    if permitted:
        return out
    if out.get('command') in ('stop', 'halt', 'quiet') and out.get('wake_detected'):
        # Preserve emergency stop/mute, with no spoken reply or correction.
        out.update(command='halt' if out['command']=='stop' else out['command'],
                   query_text='', barge_in=False)
    else:
        out.update(wake_detected=False, wake_word_matched=False, command=None,
                   query_text='', normalized_text='')
    return out


class NameOnlySpeech:
    def __init__(self):
        self.local = threading.local()

    @contextmanager
    def reply(self, allowed=True):
        before = getattr(self.local, 'allowed', False)
        self.local.allowed = allowed is True
        try:
            yield
        finally:
            self.local.allowed = before

    def utterance(self, function):
        @functools.wraps(function)
        def wrapped(parsed, *args, **kwargs):
            with self.reply(parsed.get('speech_addressed') is True):
                return function(parsed, *args, **kwargs)
        return wrapped

    def attach(self, controller):
        original = controller.speak_text
        @functools.wraps(original)
        def speak(text, **kwargs):
            if not getattr(self.local, 'allowed', False):
                return dict(spoken_text='', mode=kwargs.get('mode', 'english'),
                            played=False, speech_blocked='name_required')
            return original(text, **kwargs)
        controller.speak_text = speak
