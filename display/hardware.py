"""Verified LCD-only hardware session; every volatile pad change is reversible."""
from contextlib import ExitStack, contextmanager
import fcntl
from pathlib import Path
import socket
import struct

from gc9a01 import GC9A01
from lcd_bench import (PINS, MANUAL_CS_PINS, MANUAL_CS_GPIO,
                       PadSession, release_input)
from manual_cs_spi import ManualCSSPI

MOTION_GATE = Path('/etc/toto/allow-stationary-session')


def validate_host():
    if socket.gethostname() != 'toto-orin':
        raise RuntimeError('Wrong LCD host')
    if not Path('/etc/toto/no-firmware-writes').is_file():
        raise RuntimeError('Missing firmware protection marker')
    if '3210000.spi' not in str(Path('/sys/bus/spi/devices/spi0.0').resolve()):
        raise RuntimeError('Unexpected SPI controller mapping')
    node = Path('/sys/bus/platform/devices/2200000.gpio/of_node')
    if (node.joinpath('reg-names').read_bytes() != b'security\0gpio\0'
            or struct.unpack('>8I', node.joinpath('reg').read_bytes())
            != (0, 0x2200000, 0, 0x10000, 0, 0x2210000, 0, 0x10000)):
        raise RuntimeError('Unexpected GPIO register mapping')


@contextmanager
def open_display():
    validate_host()
    import gpiod
    import spidev
    with ExitStack() as stack:
        lock = stack.enter_context(open('/run/lock/toto-lcd.lock', 'a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        chip = gpiod.Chip('gpiochip0')
        stack.callback(chip.close)
        if chip.label() != 'tegra234-gpio':
            raise RuntimeError('Unexpected GPIO controller')
        for line, name, *_ in PINS.values():
            item = chip.get_line(line)
            if item.name() != name or item.is_used():
                raise RuntimeError('LCD pin identity/ownership mismatch: ' + name)
        lines = {}
        for number, name, level in ((123, 'dc', 0), (105, 'reset', 1), (136, 'cs', 1)):
            line = chip.get_line(number)
            line.request(consumer='toto-lcd-' + name, type=gpiod.LINE_REQ_DIR_OUT,
                         default_vals=[level])
            stack.callback(release_input, line)
            lines[name] = line
        spi = spidev.SpiDev()
        stack.callback(spi.close)
        spi.open(0, 0)
        spi.mode, spi.bits_per_word, spi.max_speed_hz = 0, 8, 1000000
        spi.cshigh, spi.no_cs = False, False
        stack.enter_context(PadSession(pins=MANUAL_CS_PINS))
        stack.enter_context(PadSession(pins=MANUAL_CS_GPIO))
        transport = ManualCSSPI(spi, lines['cs'], timeout=None)
        display = GC9A01(transport, lines['dc'], lines['reset'],
                         transaction=transport.transaction)
        display.initialize()
        yield display
