import unittest
from contextlib import nullcontext, contextmanager
from unittest.mock import Mock
from PIL import Image
from gc9a01 import GC9A01, rgb565
from lcd_bench import (PINS, SPI_GPIO, GPIO_PINS, MANUAL_CS_PINS, MANUAL_CS_GPIO,
                       PadSession, test_image, release_input, register, software_bars)
from software_spi import SoftwareSPI
from manual_cs_spi import ManualCSSPI


class LCDTests(unittest.TestCase):
    def test_manual_cs_command_arguments_share_selection(self):
        spi, cs = Mock(), Mock()
        transport = ManualCSSPI(spi, cs)
        display = GC9A01(transport, Mock(), Mock(), transaction=transport.transaction)
        display.command(0x3A, b'\x05')
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        self.assertEqual([c.args[0] for c in spi.writebytes.call_args_list], [[0x3A], [5]])

    def test_manual_cs_frame_keeps_selection_across_chunks(self):
        spi, cs = Mock(), Mock()
        transport = ManualCSSPI(spi, cs)
        GC9A01(transport, Mock(), Mock(), transaction=transport.transaction).show(test_image())
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        self.assertEqual(sum(len(c.args[0]) for c in spi.writebytes.call_args_list[5:]), 115200)

    def test_manual_cs_spi_error_releases_selection(self):
        spi, cs = Mock(), Mock()
        spi.writebytes.side_effect = OSError('SPI failure')
        transport = ManualCSSPI(spi, cs)
        with self.assertRaises(OSError):
            with transport.transaction():
                transport.writebytes([0x81])
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        self.assertEqual(transport.depth, 0)

    def test_manual_cs_refuses_expired_or_invalid_buffers(self):
        spi, cs = Mock(), Mock()
        transport = ManualCSSPI(spi, cs, now=Mock(side_effect=[0, 21]))
        with self.assertRaises(ValueError):
            transport.writebytes([256])
        with self.assertRaises(TimeoutError):
            transport.writebytes([0x81])
        spi.writebytes.assert_not_called()
        cs.set_value.assert_not_called()

    def test_manual_cs_pad_routing_preserves_gpio_chip_select(self):
        self.assertEqual(MANUAL_CS_PINS[24], GPIO_PINS[24])
        self.assertEqual(MANUAL_CS_PINS[19], PINS[19])
        self.assertEqual(MANUAL_CS_PINS[23], PINS[23])
        self.assertEqual(set(MANUAL_CS_GPIO), {19, 23})

    def test_continuous_manual_cs_has_no_lifetime_deadline(self):
        spi, cs, now = Mock(), Mock(), Mock()
        transport = ManualCSSPI(spi, cs, timeout=None, now=now)
        transport.writebytes([0x81])
        now.assert_not_called()
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        with self.assertRaises(ValueError):
            ManualCSSPI(spi, cs, timeout=0)

    def test_partial_region_bounds_and_bytes(self):
        spi, cs = Mock(), Mock()
        transport = ManualCSSPI(spi, cs)
        display = GC9A01(transport, Mock(), Mock(), transaction=transport.transaction)
        display.show_region(Image.new('RGB', (2, 3), 'red'), 238, 237)
        writes = [c.args[0] for c in spi.writebytes.call_args_list]
        self.assertEqual(writes[:5], [[0x2a], [0, 238, 0, 239], [0x2b], [0, 237, 0, 239], [0x2c]])
        self.assertEqual(writes[5], [0xf8, 0] * 6)
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])

    def test_bad_regions_never_touch_hardware(self):
        spi = Mock()
        display = GC9A01(spi, Mock(), Mock())
        for x, y, size in ((-1, 0, (1, 1)), (0, -1, (1, 1)), (240, 0, (1, 1)),
                           (239, 239, (2, 1)), (0, 0, (0, 1)), (True, 0, (1, 1))):
            with self.assertRaises(ValueError):
                display.show_region(Image.new('RGB', size), x, y)
        spi.writebytes.assert_not_called()

    def test_command_holds_cs_across_arguments(self):
        clock, mosi, cs = Mock(), Mock(), Mock()
        spi = SoftwareSPI(clock, mosi, cs)
        display = GC9A01(spi, Mock(), Mock(), transaction=spi.transaction)
        display.command(0x3A, b'\x05')
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        self.assertEqual(mosi.set_value.call_count, 16)
        self.assertEqual(spi.depth, 0)

    def test_nested_transaction_error_releases_cs(self):
        clock, mosi, cs = Mock(), Mock(), Mock()
        spi = SoftwareSPI(clock, mosi, cs)
        mosi.set_value.side_effect = OSError('GPIO failure')
        with self.assertRaises(OSError):
            with spi.transaction():
                with spi.transaction():
                    spi.writebytes([0x81])
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        self.assertEqual(spi.depth, 0)

    def test_frame_writes_stay_in_outer_transaction(self):
        depth = 0
        @contextmanager
        def transaction():
            nonlocal depth
            depth += 1
            try:
                yield
            finally:
                depth -= 1
        spi = Mock(writebytes=Mock(side_effect=lambda _: self.assertGreater(depth, 0)))
        GC9A01(spi, Mock(), Mock(), transaction=transaction).show(test_image())
        self.assertEqual(depth, 0)
        self.assertEqual(sum(len(c.args[0]) for c in spi.writebytes.call_args_list[-29:]), 115200)

    def test_software_spi_mode0_msb_first(self):
        events = []
        def line(name):
            return Mock(set_value=lambda value: events.append((name, value)))
        SoftwareSPI(line('clock'), line('mosi'), line('cs')).writebytes([0x81])
        expected = [('cs', 0)]
        for bit in (1, 0, 0, 0, 0, 0, 0, 1):
            expected += [('mosi', bit), ('clock', 1), ('clock', 0)]
        expected += [('clock', 0), ('cs', 1)]
        self.assertEqual(events, expected)

    def test_software_spi_deadline_releases_cs(self):
        clock, mosi, cs = Mock(), Mock(), Mock()
        now = Mock(side_effect=[0, 0, 21])
        with self.assertRaises(TimeoutError):
            SoftwareSPI(clock, mosi, cs, now=now).writebytes([0x81])
        self.assertEqual([c.args[0] for c in cs.set_value.call_args_list], [0, 1])
        clock.set_value.assert_called_once_with(0)
        mosi.set_value.assert_not_called()

    def test_software_spi_bad_buffer_never_touches_gpio(self):
        lines = [Mock(), Mock(), Mock()]
        spi = SoftwareSPI(*lines)
        for data in ([256], [-1], [1.0], [0] * 4097):
            with self.assertRaises(ValueError):
                spi.writebytes(data)
        self.assertTrue(all(not line.mock_calls for line in lines))

    def test_software_spi_gpio_error_releases_cs(self):
        clock, mosi, cs = Mock(), Mock(), Mock()
        mosi.set_value.side_effect = OSError('GPIO failure')
        with self.assertRaises(OSError):
            SoftwareSPI(clock, mosi, cs).writebytes([0x81])
        self.assertEqual(cs.set_value.call_args_list[-1].args, (1,))
        clock.set_value.assert_called_once_with(0)

    def test_software_bars_small_bounded_regions(self):
        display = Mock()
        display.transaction = nullcontext
        software_bars(display)
        self.assertEqual(display.command.call_count, 9)
        self.assertEqual([len(c.args[0]) for c in display.spi.writebytes.call_args_list], [3200] * 3)
        self.assertEqual(display.spi.writebytes.call_args_list[0].args[0][:2], [0xf8, 0])
        self.assertTrue(all(pin[4:] == (0x450, 0) for pin in GPIO_PINS.values()))

    def test_register_rejects_unrelated_memory(self):
        with self.assertRaises(ValueError):
            register(0x2211464)

    def test_sfio_handoff_restores_after_exception(self):
        initial = {p[2]: p[3] for p in SPI_GPIO.values()}
        values = dict(initial)
        def access(address, value=None):
            if value is not None:
                values[address] = value
            return values[address]
        with self.assertRaisesRegex(RuntimeError, 'test failure'):
            with PadSession(access, SPI_GPIO):
                self.assertEqual(values, {address: 0 for address in initial})
                raise RuntimeError('test failure')
        self.assertEqual(values, initial)

    def test_sfio_handoff_refuses_unexpected_state(self):
        values = {p[2]: p[3] for p in SPI_GPIO.values()}
        values[0x22114a0] = 0x41
        access = Mock(side_effect=lambda address: values[address])
        with self.assertRaisesRegex(RuntimeError, 'Unexpected pad'):
            with PadSession(access, SPI_GPIO):
                self.fail('Should refuse')
        self.assertTrue(all(len(c.args) == 1 for c in access.call_args_list))

    def test_release_restores_input(self):
        line = Mock()
        release_input(line)
        self.assertEqual([c[0] for c in line.mock_calls], ['set_direction_input', 'release'])

    def test_release_still_frees_on_direction_error(self):
        line = Mock()
        line.set_direction_input.side_effect = OSError('error')
        with self.assertRaises(OSError):
            release_input(line)
        line.release.assert_called_once_with()

    def test_rgb565(self):
        for color, expected in [('red', b'\xf8\x00'), ('lime', b'\x07\xe0'),
                                ('blue', b'\x00\x1f'), ('white', b'\xff\xff')]:
            self.assertEqual(rgb565(Image.new('RGB', (240, 240), color)), expected * 57600)

    def test_bad_size_never_writes(self):
        spi = Mock()
        with self.assertRaises(ValueError):
            GC9A01(spi, Mock(), Mock()).show(Image.new('RGB', (1, 1)))
        spi.writebytes.assert_not_called()

    def test_show_bounds(self):
        spi = Mock()
        GC9A01(spi, Mock(), Mock()).show(test_image())
        writes = [c.args[0] for c in spi.writebytes.call_args_list]
        self.assertEqual(writes[:5], [[0x2a], [0, 0, 0, 239], [0x2b], [0, 0, 0, 239], [0x2c]])
        self.assertEqual(sum(map(len, writes[5:])), 115200)
        self.assertLessEqual(max(map(len, writes)), 4096)

    def test_pad_restores_after_exception(self):
        initial = {p[2]: p[3] for p in PINS.values()}
        values = dict(initial)
        def access(address, value=None):
            if value is not None:
                values[address] = value
            return values[address]
        with self.assertRaisesRegex(RuntimeError, 'test failure'):
            with PadSession(access):
                for _, _, address, idle, mask, bits in PINS.values():
                    self.assertEqual(values[address], (idle & ~mask) | bits)
                raise RuntimeError('test failure')
        self.assertEqual(values, initial)

    def test_changed_pad_refuses_all_writes(self):
        values = {p[2]: p[3] for p in PINS.values()}
        values[0x2430068] = 0
        access = Mock(side_effect=lambda address: values[address])
        with self.assertRaisesRegex(RuntimeError, 'Unexpected pad'):
            with PadSession(access):
                self.fail('Should refuse')
        self.assertTrue(all(len(c.args) == 1 for c in access.call_args_list))

    def test_partial_pad_failure_restores(self):
        initial = {p[2]: p[3] for p in PINS.values()}
        values = dict(initial)
        def access(address, value=None):
            if value is not None:
                values[address] = value
                if address == 0x243d028 and value != initial[address]:
                    raise OSError('write error')
            return values[address]
        with self.assertRaises(OSError):
            with PadSession(access):
                self.fail('Should refuse')
        self.assertEqual(values, initial)


if __name__ == '__main__':
    unittest.main()
