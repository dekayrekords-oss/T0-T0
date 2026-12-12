import json
import threading
import unittest
from unittest.mock import Mock, patch
from PIL import Image

from face import MOODS, eyelid, render_face
from face_runtime import CompanionExpression, expression, run, update


class FaceTests(unittest.TestCase):
    def test_each_mood_and_blink_draws_valid_frame(self):
        images = []
        for mood in MOODS:
            for elapsed in (0, 3.15, 3.5, 3.9):
                image = render_face(mood, True, elapsed)
                self.assertEqual((image.mode, image.size), ('RGB', (240, 240)))
            images.append(render_face(mood).tobytes())
        self.assertEqual(len(set(images)), len(MOODS) - 1)  # Calm/content share relaxed geometry.
        self.assertNotEqual(render_face().tobytes(), render_face(elapsed=3.5).tobytes())
        self.assertEqual(render_face('invalid').tobytes(), render_face('uncertain').tobytes())

    def test_eyelid_bounded_periodic(self):
        self.assertEqual(eyelid(0), 1)
        self.assertEqual(eyelid(3.5), .08)
        self.assertEqual(eyelid(10.5), .08)
        for step in range(700):
            self.assertGreaterEqual(eyelid(step / 100), 0)
            self.assertLessEqual(eyelid(step / 100), 1)

    def test_expression_uses_only_allowed_fields(self):
        self.assertEqual(expression({'expression_only': True, 'mood': 'curious', 'thinking': True,
                                     'reply': 'drive forward', 'url': 'https://invalid'}), ('curious', True))
        for payload in (None, [], {}, {'expression_only': True, 'mood': [], 'thinking': False},
                        {'expression_only': True, 'mood': 'drive', 'thinking': False},
                        {'expression_only': True, 'mood': 'calm', 'thinking': 1},
                        {'expression_only': False, 'mood': 'calm', 'thinking': False}):
            with self.assertRaises(ValueError):
                expression(payload)

    def source(self):
        source = CompanionExpression.__new__(CompanionExpression)
        source.tls, source.authorization = Mock(), 'test-only-placeholder'
        source.current, source.received = ('uncertain', False), 0
        source.lock = threading.Lock()
        return source

    def test_read_only_local_https_fetch_closes_connection(self):
        source = self.source()
        payload = {'expression_only': True, 'mood': 'content', 'thinking': False}
        response = Mock(status=200, read=Mock(return_value=json.dumps(payload).encode()))
        connection = Mock(getresponse=Mock(return_value=response))
        with patch('face_runtime.http.client.HTTPSConnection', return_value=connection) as factory:
            source.fetch()
        factory.assert_called_once_with('127.0.0.1', 8443, timeout=1, context=source.tls)
        self.assertEqual(connection.request.call_args.args, ('GET', '/api/companion/character'))
        response.read.assert_called_once_with(65537)
        connection.close.assert_called_once()
        self.assertEqual(source.snapshot(), ('content', False))

    def test_error_and_oversized_responses_close_connection(self):
        for status, data in ((401, b''), (200, b'x' * 65537), (200, b'not-json')):
            source = self.source()
            connection = Mock(getresponse=Mock(return_value=Mock(status=status, read=Mock(return_value=data))))
            with patch('face_runtime.http.client.HTTPSConnection', return_value=connection):
                with self.assertRaises(ValueError):
                    source.fetch()
            connection.close.assert_called_once()
            self.assertEqual(source.snapshot(), ('uncertain', False))

    def test_stale_character_falls_back_to_uncertain(self):
        source = self.source()
        source.current, source.received = ('delighted', True), 10
        with patch('face_runtime.time.monotonic', return_value=21.9):
            self.assertEqual(source.snapshot(), ('delighted', True))
        with patch('face_runtime.time.monotonic', return_value=22):
            self.assertEqual(source.snapshot(), ('uncertain', False))

    def test_updates_only_changed_region(self):
        display = Mock()
        previous = Image.new('RGB', (240, 240))
        self.assertTrue(update(display, None, previous))
        self.assertFalse(update(display, previous, previous.copy()))
        next_image = previous.copy()
        next_image.putpixel((42, 90), (0, 255, 0))
        self.assertTrue(update(display, previous, next_image))
        self.assertEqual(display.show_region.call_count, 2)
        self.assertEqual(display.show_region.call_args.args[0].size, (1, 1))
        self.assertEqual(display.show_region.call_args.args[1:], (42, 90))

    def test_blink_update_smaller_than_full_frame(self):
        display = Mock()
        update(display, render_face(), render_face(elapsed=3.5))
        image, x, y = display.show_region.call_args.args
        self.assertLess(image.width * image.height, 240 * 240 / 4)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)

    def test_stop_before_start_never_writes(self):
        display, source, stop = Mock(), Mock(), threading.Event()
        stop.set()
        self.assertEqual(run(display, source, stop), 0)
        display.show_region.assert_not_called()

    def test_motion_gate_ends_display_session_without_write(self):
        display, source, stop = Mock(), Mock(), threading.Event()
        with patch('face_runtime.MOTION_GATE', Mock(exists=Mock(return_value=True))):
            with self.assertRaisesRegex(RuntimeError, 'Movement gate'):
                run(display, source, stop)
        display.show_region.assert_not_called()

    def test_hardware_resources_release_after_runtime_error(self):
        import hardware
        from contextlib import nullcontext
        lines = {line: Mock(**{'name.return_value': name, 'is_used.return_value': False})
                 for line, name, *_ in hardware.PINS.values()}
        chip = Mock(label=Mock(return_value='tegra234-gpio'),
                    get_line=Mock(side_effect=lambda number: lines[number]))
        gpio_module = Mock(Chip=Mock(return_value=chip), LINE_REQ_DIR_OUT=3)
        spi = Mock()
        spi_module = Mock(SpiDev=Mock(return_value=spi))
        with patch('hardware.validate_host'), patch('hardware.fcntl.flock'), \
                patch('hardware.open', Mock(return_value=nullcontext())), \
                patch('hardware.PadSession', side_effect=lambda **_: nullcontext()), \
                patch('hardware.GC9A01', return_value=Mock()), \
                patch.dict('sys.modules', {'gpiod': gpio_module, 'spidev': spi_module}):
            with self.assertRaisesRegex(RuntimeError, 'runtime failure'):
                with hardware.open_display():
                    raise RuntimeError('runtime failure')
        chip.close.assert_called_once()
        spi.close.assert_called_once()
        for number in (123, 105, 136):
            lines[number].set_direction_input.assert_called_once()
            lines[number].release.assert_called_once()
        for number in (133, 135):
            lines[number].request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
