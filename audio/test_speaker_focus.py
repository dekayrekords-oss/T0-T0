from pathlib import Path
import tempfile
import unittest
import wave
from speaker_focus import SpeakerFocus, VoiceFrames, directly_addressed, unit


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.now = [10.]
        self.focus = SpeakerFocus(embed=lambda pcm, rate: (1., 0.), clock=lambda: self.now[0])
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.wav = Path(self.temp.name) / 'voice.wav'
        with wave.open(str(self.wav), 'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b'\x01\x00' * 16000)
        self.mic = {'speech_detected': True}

    def parsed(self, text, wake=False, command=None):
        return {'wake_word_matched': wake, 'wake_detected': True, 'command': command,
                'query_text': text, 'normalized_text': text.lower()}

    def enroll(self):
        return self.focus.admit('Toto tell me something', self.parsed('tell me something', True),
            self.mic, self.wav, conversation_active=False)

    def test_address_must_be_direct_not_radio_mention(self):
        for text in ('Toto, hello', 'Hey Toto', 'Hi Todo', 'To to what is the time?'):
            self.assertTrue(directly_addressed(text))
        for text in ('Hello everyone', 'Hey there', 'The band Toto is next', 'total is twenty', 'photo'):
            self.assertFalse(directly_addressed(text))
        out = self.focus.admit('The band Toto is next', self.parsed('next', True),
            self.mic, self.wav, conversation_active=False)
        self.assertFalse(out['wake_detected'])
        self.assertFalse(self.focus.active)

    def test_same_voice_followup_is_kept_without_repeating_name(self):
        self.assertEqual(self.enroll()['speaker_focus'], 'enrolled')
        out = self.focus.admit('Why is that?', self.parsed('Why is that?'),
            self.mic, self.wav, conversation_active=True)
        self.assertEqual(out['speaker_focus'], 'matched')
        self.assertEqual(out['query_text'], 'Why is that?')

    def test_camera_can_start_without_name_and_then_reject_radio(self):
        out = self.focus.admit('What sensors do you have?', self.parsed('What sensors do you have?'),
            self.mic, self.wav, conversation_active=True, camera_visible=True)
        self.assertEqual(out['speaker_focus'], 'camera_enrolled')
        self.assertFalse(out['wake_word_matched'])
        reference = self.focus.reference
        self.focus.embed = lambda *args: (0., 1.)
        out = self.focus.admit('Breaking news', self.parsed('Breaking news'),
            self.mic, self.wav, conversation_active=True, camera_visible=True)
        self.assertFalse(out['wake_detected'])
        self.assertEqual(self.focus.reference, reference)

    def test_camera_cannot_enroll_from_silence_or_outside_open_chat(self):
        for text, mic, active in (('', self.mic, True),
                                  ('hello', {'speech_detected': False}, True),
                                  ('hello', self.mic, False)):
            self.focus.admit(text, self.parsed(text), mic, self.wav,
                             conversation_active=active, camera_visible=True)
            self.assertFalse(self.focus.active)

    def test_other_voice_cannot_chat_teach_or_issue_motion_commands(self):
        self.enroll()
        self.focus.embed = lambda *args: (0., 1.)
        for command in (None, 'forward', 'quiet'):
            out = self.focus.admit('remember my name is radio', self.parsed('room speech', command=command),
                self.mic, self.wav, conversation_active=True)
            self.assertFalse(out['wake_detected'])
            self.assertIsNone(out['command'])
            self.assertEqual(out['query_text'], '')
            self.assertEqual(out['normalized_text'], '')

    def test_voice_reference_expires_and_is_never_implicitly_replaced(self):
        self.enroll(); reference = self.focus.reference
        self.focus.embed = lambda *args: (.8, .6)
        self.focus.admit('and then?', self.parsed('and then?'), self.mic, self.wav, conversation_active=True)
        self.assertEqual(self.focus.reference, reference)
        self.now[0] += 61
        self.assertFalse(self.focus.active)
        self.assertIsNone(self.focus.reference)
        self.assertIsNone(self.focus.stream())

    def test_explicit_new_address_can_replace_reference(self):
        self.enroll(); self.focus.embed = lambda *args: (0., 1.)
        self.enroll()
        self.assertEqual(self.focus.reference, (0., 1.))

    def test_backend_error_or_missing_reference_does_not_admit_arbitrary_followups(self):
        self.focus.embed = None
        out = self.enroll()
        self.assertEqual(out['speaker_focus'], 'unavailable')
        out = self.focus.admit('radio', self.parsed('radio'), self.mic, self.wav, conversation_active=True)
        self.assertFalse(out['wake_detected'])
        stream = self.focus.stream(required=True)
        self.assertFalse(any(stream.feed(b'voice', True) for _ in range(100)))

    def test_preverified_audio_avoids_extra_inference(self):
        self.enroll()
        self.focus.embed = lambda *args: self.fail('stream already verified the voice')
        out = self.focus.admit('why?', self.parsed('why?'),
            dict(self.mic, speaker_verified=True), self.wav, conversation_active=True)
        self.assertEqual(out['speaker_focus'], 'matched')

    def test_silence_noise_and_different_voice_do_not_trigger_barge_in(self):
        stream = VoiceFrames(lambda *args: (0., 1.), (1., 0.))
        self.assertFalse(any(stream.feed(b'xx', True) for _ in range(90)))
        self.assertGreater(stream.rejected, 0)
        stream = VoiceFrames(lambda *args: self.fail('silence must skip inference'), (1., 0.))
        self.assertFalse(any(stream.feed(b'xx', False) for _ in range(90)))

    def test_rolling_speaker_check_accepts_same_voice_and_then_rejects_radio(self):
        stream = VoiceFrames(lambda pcm, rate: (1., 0.) if pcm.endswith(b'human') else (0., 1.), (1., 0.))
        self.assertFalse(any(stream.feed(b'human', True) for _ in range(29)))
        self.assertTrue(stream.feed(b'human', True))
        for _ in range(30): result = stream.feed(b'radio', True)
        self.assertFalse(result)
        self.assertTrue(stream.metadata()['speaker_verified'])

    def test_malformed_vectors_fail_closed(self):
        for vector in ([], [float('nan')], [float('inf')], [0., 0.]):
            with self.assertRaises(ValueError): unit(vector)
        stream = VoiceFrames(lambda *args: [float('nan')], (1., 0.))
        self.assertFalse(any(stream.feed(b'xx', True) for _ in range(30)))
        self.assertIsNotNone(stream.error)


if __name__ == '__main__': unittest.main()
