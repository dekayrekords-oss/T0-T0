import threading
import os
import unittest
from unittest.mock import Mock, patch

import toto_audio_io as aio


class VoiceHostTests(unittest.TestCase):
    def test_default_binary_and_explicit_english(self):
        ctl = aio.TotoAudioController(voice_mode='binary')
        with patch('voice_output.VoiceOutput') as cls:
            voice = cls.return_value
            ctl.speak_text('beep', intro_motif=None)
            voice.respond.assert_called_once_with('beep', mode='binary', motif='curious', quiet=False,
                                                   cancel_event=None)
            voice.reset_mock()
            ctl.speak_text('hello', mode='english')
            voice.respond.assert_called_once_with('hello', mode='english', motif='hello', quiet=False,
                                                   cancel_event=None)

    def test_alsa_sink_is_exact_and_no_fallback(self):
        import voice_output
        v = voice_output.VoiceOutput(python_path='/x', renderer_path='/y', model_path='/z',
                                     sink='alsa:plughw:CARD=M1A,DEV=0', playback_runner=Mock())
        self.assertEqual(v.sink, 'alsa:plughw:CARD=M1A,DEV=0')

    def test_voice_mode_and_motif_validation(self):
        with self.assertRaises(ValueError): aio.TotoAudioController(voice_mode='pulse')
        ctl = aio.TotoAudioController()
        with self.assertRaises(ValueError): ctl.speak_text('x', mode='pulse')
        with self.assertRaises(ValueError): ctl.speak_text('x', intro_motif='invalid')

    def test_selected_british_paths_and_truthful_played_metadata(self):
        ctl = aio.TotoAudioController()
        with patch('voice_output.VoiceOutput') as cls:
            cls.return_value.respond.return_value = None
            result = ctl.speak_text('hello', mode='english')
            kwargs = cls.call_args.kwargs
            self.assertEqual(kwargs['english_provider'], 'lion')
            self.assertEqual(kwargs['lion_config_path'], '/home/robot/robot-data/dashboard-secrets/lion-voice.json')
            self.assertEqual(kwargs['renderer_path'], '/home/robot/robot-data/toto-voice/british-v1/audio/original_british_tts.py')
            self.assertEqual(kwargs['model_path'], '/home/robot/robot-data/toto-voice/british-v1/voice/en_GB-northern_english_male-medium.onnx')
            self.assertFalse(result['played'])

    def test_host_can_explicitly_select_stock_without_changing_binary_mode(self):
        ctl = aio.TotoAudioController()
        with patch.dict(os.environ, {'TOTO_ENGLISH_PROVIDER': 'stock'}), patch('voice_output.VoiceOutput') as cls:
            ctl.speak_text('hello', mode='english')
        self.assertEqual(cls.call_args.kwargs['english_provider'], 'stock')
        self.assertEqual(ctl.voice_mode, 'binary')

    def test_pre_cancel_does_not_call_renderer(self):
        ctl = aio.TotoAudioController()
        event = threading.Event(); event.set()
        with patch('voice_output.VoiceOutput') as cls:
            result = ctl.speak_text('hello', cancel_event=event)
            cls.assert_not_called()
        self.assertFalse(result['played'])

    def test_text_and_device_validation(self):
        with self.assertRaises(ValueError): aio.TotoAudioController(alsa_device='default')
        ctl = aio.TotoAudioController()
        for bad in (None, 'x\x00y', 'x' * 601):
            with self.subTest(bad=bad), self.assertRaises(ValueError): ctl.speak_text(bad)

    def test_voice_output_uses_exact_m1a_aplay_argv(self):
        import voice_output
        proc = Mock(); proc.poll.side_effect = [None, 0, 0]; proc.returncode = 0
        runner = Mock(return_value=proc)
        with patch.object(voice_output, 'render_wav', return_value=b'RIFF'):
            voice_output.VoiceOutput(python_path='/x', renderer_path='/y', model_path='/z',
                                    sink='alsa:plughw:CARD=M1A,DEV=0', playback_runner=runner).respond(
                                        'hello', mode='english', quiet=False)
        argv = runner.call_args.args[0]
        self.assertEqual(argv[:3], ['aplay', '-q', '-D'])
        self.assertEqual(argv[3], 'plughw:CARD=M1A,DEV=0')


if __name__ == '__main__':
    unittest.main()
