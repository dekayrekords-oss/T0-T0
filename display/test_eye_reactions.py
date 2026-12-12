"""Additive eye integration. All SPI/GPIO/model activity is mocked or absent."""
import threading
import unittest
from unittest.mock import Mock, patch
from PIL import Image

import eye_runtime
from eye_runtime import Fixed, Mood, run
from reaction_adapter import ReactionOverlay


class EyeReactionTests(unittest.TestCase):
    def base(self):
        return Image.new('RGB', (240, 240), '#36589a')

    def test_default_run_keeps_existing_artwork(self):
        stop = threading.Event()
        stop.wait = Mock(side_effect=lambda _: stop.set())
        image, display = self.base(), Mock()
        with patch.object(eye_runtime, 'MOTION_GATE', Mock(exists=Mock(return_value=False))), \
                patch.object(eye_runtime, 'render_eye', return_value=image), \
                patch.object(eye_runtime, 'update', return_value=10) as update:
            self.assertEqual(run(display, Fixed('idle'), stop), (1, 10))
        self.assertIs(update.call_args.args[2], image)

    def test_opt_in_composes_after_original_render(self):
        stop = threading.Event()
        stop.wait = Mock(side_effect=lambda _: stop.set())
        base, result = self.base(), self.base().copy()
        source = Mock(render_reaction=Mock(return_value=result))
        with patch.object(eye_runtime, 'MOTION_GATE', Mock(exists=Mock(return_value=False))), \
                patch.object(eye_runtime, 'render_eye', return_value=base), \
                patch.object(eye_runtime, 'update', return_value=10) as update:
            run(Mock(), Fixed('idle'), stop, reaction_source=source)
        source.render_reaction.assert_called_once_with(base)
        self.assertIs(update.call_args.args[2], result)

    def test_priority_overrides_cancel_and_keep_original_frame(self):
        for override in ('battery', 'bump', 'drive', 'offline', 'obstacle'):
            with self.subTest(override=override):
                source = Mock(snapshot=Mock(return_value=('calm', False)))
                mood = Mood(source, Mock(current=Mock(return_value=override)))
                self.assertEqual(mood(0), override)
                base = self.base()
                self.assertIs(mood.render_reaction(base), base)
                source._cancel_reaction.assert_called_once()
                source.render_reaction.assert_not_called()

    def test_normal_mood_passes_to_existing_expression_owner(self):
        source = Mock(snapshot=Mock(return_value=('curious', False)))
        mood = Mood(source, Mock(current=Mock(return_value=None)))
        self.assertEqual(mood(0), 'curious')
        base = self.base()
        self.assertIs(mood.render_reaction(base), source.render_reaction.return_value)
        source.render_reaction.assert_called_once_with(base)

    def test_override_can_clear_but_does_not_recreate_cancelled_cue(self):
        source = Mock(snapshot=Mock(return_value=('calm', False)))
        mood = Mood(source, Mock(current=Mock(side_effect=['battery', None])))
        mood(0); mood.render_reaction(self.base())
        mood(1); mood.render_reaction(self.base())
        self.assertEqual(source._cancel_reaction.call_count, 1)
        self.assertEqual(source.render_reaction.call_count, 1)

    def test_motion_gate_prevents_composition_and_screen_write(self):
        source, display = Mock(), Mock()
        with patch.object(eye_runtime, 'MOTION_GATE', Mock(exists=Mock(return_value=True))):
            with self.assertRaises(RuntimeError):
                run(display, Fixed('idle'), threading.Event(), reaction_source=source)
        source.render_reaction.assert_not_called()
        display.show_region.assert_not_called()

    def test_stopped_loop_does_not_compose(self):
        stop, source = threading.Event(), Mock()
        stop.set()
        self.assertEqual(run(Mock(), Fixed('idle'), stop, reaction_source=source), (0, 0))
        source.render_reaction.assert_not_called()

    def test_demo_and_fixed_cli_cannot_activate_live_reactions(self):
        for mode in (['--demo'], ['--state', 'idle']):
            with patch('sys.argv', ['eye_runtime.py', '--run-confirmed-wiring', '--seconds', '1',
                                   '--reaction-accents'] + mode), self.assertRaises(SystemExit):
                eye_runtime.main()

    def test_presentation_is_a_fixed_allowlist_not_a_callback(self):
        for value in ('motor', 'custom', None, lambda *_: None):
            with self.assertRaises(ValueError):
                ReactionOverlay(presentation=value)

    def test_composition_evidence_logs_only_edges_not_frames_or_private_data(self):
        stop = threading.Event()
        base, composed = self.base(), self.base().copy()
        source = Mock(render_reaction=Mock(side_effect=[composed, composed, base]))
        count = [0]
        def wait(_):
            count[0] += 1
            if count[0] == 3:
                stop.set()
        stop.wait = wait
        with patch.object(eye_runtime, 'MOTION_GATE', Mock(exists=Mock(return_value=False))), \
                patch.object(eye_runtime, 'render_eye', return_value=base), \
                patch.object(eye_runtime, 'update', return_value=10), patch('builtins.print') as output:
            run(Mock(), Fixed('idle'), stop, log=Mock(), reaction_source=source)
        self.assertEqual([call.args for call in output.call_args_list],
                         [('Reaction accent composed',), ('Reaction accent inactive',)])


if __name__ == '__main__':
    unittest.main()
