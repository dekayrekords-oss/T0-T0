#!/usr/bin/env python3
"""Bounded display-only test on the confirmed Orin header wiring.

No boot/EEPROM/flash edits. Volatile display pin settings are restored on exit.
Pin addresses: NVIDIA jetson-gpio gpio_pin_data.py, Orin NX/Nano table.
Bit definitions: NVIDIA R36.5 Changing the Pinmux and Linux pinctrl-tegra234.c.
"""
import argparse
from contextlib import ExitStack
import fcntl
from pathlib import Path
import signal
import socket
import struct
import subprocess
import time
from PIL import Image, ImageDraw
from gc9a01 import GC9A01

# physical pin: (Linux line, name, PADCTL address, observed idle, mask, value)
PINS = {
    19: (135, 'PZ.05', 0x243d040, 0x55, 0x453, 0x400),
    23: (133, 'PZ.03', 0x243d028, 0x1055, 0x453, 0x400),
    24: (136, 'PZ.06', 0x243d008, 0x59, 0x453, 0x400),
    22: (123, 'PY.01', 0x243d000, 0x55, 0x450, 0),
    29: (105, 'PQ.05', 0x2430068, 0x58, 0x450, 0),
}

# Optional diagnostic: disable GPIO mode for the SPI outputs while SFIO is used.
# GPIO register layout: gpio-tegra186.c, Tegra234 Z=bank1/port2, stride0x20.
# The live device-tree GPIO resource is checked before these addresses are used.
SPI_GPIO = {
    19: (135, 'PZ.05', 0x22114a0, 0x1, 0x1, 0),
    23: (133, 'PZ.03', 0x2211460, 0x1, 0x1, 0),
    24: (136, 'PZ.06', 0x22114c0, 0x1, 0x1, 0),
}

GPIO_PINS = {physical: (*pin[:4], 0x450, 0) for physical, pin in PINS.items()}
# SPI clock/data remain SFIO, but physical pin 24 is GPIO-driven chip-select.
# The SPI controller's internal CS may toggle; it is not routed to the LCD.
MANUAL_CS_PINS = {**PINS, 24: GPIO_PINS[24]}
MANUAL_CS_GPIO = {physical: pin for physical, pin in SPI_GPIO.items() if physical != 24}


def register(address, value=None):
    if address not in {pin[2] for pin in (*PINS.values(), *SPI_GPIO.values())}:
        raise ValueError('Not an approved display register')
    command = ['/usr/bin/busybox', 'devmem', hex(address), '32']
    if value is not None:
        command.append(hex(value))
    result = subprocess.check_output(command, text=True, timeout=3)
    if value is None:
        return int(result.strip(), 16)


class PadSession:
    def __init__(self, access=register, pins=PINS):
        self.access, self.originals, self.changed = access, {}, []
        self.pins = pins

    def __enter__(self):
        # Validate all registers before changing any.
        for _, _, address, idle, _, _ in self.pins.values():
            value = self.access(address)
            if value != idle:
                raise RuntimeError('Unexpected pad state at ' + hex(address) + ': ' + hex(value))
            self.originals[address] = value
        try:
            for _, _, address, _, mask, bits in self.pins.values():
                value = (self.originals[address] & ~mask) | bits
                self.changed.append(address)
                self.access(address, value)
                if self.access(address) != value:
                    raise RuntimeError('PADCTL readback failed')
        except BaseException:
            self.restore()
            raise
        return self

    def restore(self):
        errors = []
        for address in reversed(self.changed):
            try:
                self.access(address, self.originals[address])
                if self.access(address) != self.originals[address]:
                    raise RuntimeError('PADCTL restoration readback failed')
            except Exception as error:
                errors.append(str(error))
        self.changed.clear()
        if errors:
            raise RuntimeError('Pad restoration failed: ' + '; '.join(errors))

    def __exit__(self, *_):
        self.restore()


def test_image():
    image = Image.new('RGB', (240, 240), '#050b16')
    draw = ImageDraw.Draw(image)
    draw.ellipse((8, 8, 231, 231), outline='#37e9ed', width=3)
    for x, color in ((48, '#ff3030'), (96, '#30ff30'), (144, '#3030ff')):
        draw.rectangle((x, 48, x + 47, 78), fill=color)
    draw.rounded_rectangle((52, 100, 96, 144), radius=12, fill='#65f4ef')
    draw.rounded_rectangle((144, 100, 188, 144), radius=12, fill='#65f4ef')
    draw.arc((90, 136, 150, 168), 5, 175, fill='#65f4ef', width=3)
    draw.text((81, 187), 'TOTO LCD TEST', fill='white')
    return image


def release_input(line):
    # libgpiod release alone leaves the controller's output direction behind.
    try:
        line.set_direction_input()
    finally:
        line.release()


def software_bars(display):
    # Three 40x40 squares avoid a very slow full-frame bit-banged transfer.
    for x, color in ((40, b'\xf8\x00'), (100, b'\x07\xe0'), (160, b'\x00\x1f')):
        with display.transaction():
            display.command(0x2A, bytes((0, x, 0, x + 39)))
            display.command(0x2B, b'\x00\x64\x00\x8b')
            display.command(0x2C)
            display.dc.set_value(1)
            display.spi.writebytes(list(color * 1600))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-confirmed-wiring', action='store_true')
    parser.add_argument('--seconds', type=int, default=20)
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--sfio-handoff', action='store_true',
                        help='Temporarily disable GPIO mode on the three SPI outputs')
    transport.add_argument('--software-spi', action='store_true',
                           help='Slow GPIO-only SPI with a 20-second transmission deadline')
    transport.add_argument('--manual-cs', action='store_true',
                           help='Hardware SPI with GPIO chip-select held across command/data')
    args = parser.parse_args()
    if not args.run_confirmed_wiring or not 1 <= args.seconds <= 60:
        parser.error('Explicit confirmed-wiring flag and 1-60 seconds required')
    if args.software_spi and args.seconds > 30:
        parser.error('Software SPI display hold must be at most 30 seconds')
    if socket.gethostname() != 'toto-orin':
        raise RuntimeError('Wrong host')
    if not Path('/etc/toto/no-firmware-writes').is_file():
        raise RuntimeError('Missing firmware protection marker')
    if Path('/etc/toto/allow-stationary-session').exists():
        raise RuntimeError('Movement session must be disabled')
    if '3210000.spi' not in str(Path('/sys/bus/spi/devices/spi0.0').resolve()):
        raise RuntimeError('Unexpected SPI controller mapping')
    if args.sfio_handoff or args.manual_cs:
        node = Path('/sys/bus/platform/devices/2200000.gpio/of_node')
        if (node.joinpath('reg-names').read_bytes() != b'security\0gpio\0'
                or struct.unpack('>8I', node.joinpath('reg').read_bytes())
                != (0, 0x2200000, 0, 0x10000, 0, 0x2210000, 0, 0x10000)):
            raise RuntimeError('Unexpected GPIO register mapping')
    import gpiod
    import spidev

    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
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
                raise RuntimeError('Header pin identity/ownership check failed: ' + name)
        dc, reset = chip.get_line(123), chip.get_line(105)
        dc.request(consumer='toto-lcd-dc', type=gpiod.LINE_REQ_DIR_OUT, default_vals=[0])
        stack.callback(release_input, dc)
        reset.request(consumer='toto-lcd-reset', type=gpiod.LINE_REQ_DIR_OUT, default_vals=[1])
        stack.callback(release_input, reset)
        if args.software_spi:
            from software_spi import SoftwareSPI
            clock, mosi, cs = (chip.get_line(n) for n in (133, 135, 136))
            for line, level in ((clock, 0), (mosi, 0), (cs, 1)):
                line.request(consumer='toto-lcd-software-spi',
                             type=gpiod.LINE_REQ_DIR_OUT, default_vals=[level])
                stack.callback(release_input, line)
            stack.enter_context(PadSession(pins=GPIO_PINS))
            spi = SoftwareSPI(clock, mosi, cs)
        else:
            spi = spidev.SpiDev()
            stack.callback(spi.close)
            spi.open(0, 0)
            spi.mode = 0
            spi.bits_per_word = 8
            spi.max_speed_hz = 1000000
            spi.cshigh = False
            spi.no_cs = False
            if args.manual_cs:
                from manual_cs_spi import ManualCSSPI
                cs = chip.get_line(136)
                cs.request(consumer='toto-lcd-manual-cs',
                           type=gpiod.LINE_REQ_DIR_OUT, default_vals=[1])
                stack.callback(release_input, cs)
                stack.enter_context(PadSession(pins=MANUAL_CS_PINS))
                stack.enter_context(PadSession(pins=MANUAL_CS_GPIO))
                spi = ManualCSSPI(spi, cs)
            else:
                stack.enter_context(PadSession())
            if args.sfio_handoff:
                stack.enter_context(PadSession(pins=SPI_GPIO))
        display = GC9A01(spi, dc, reset,
                         transaction=spi.transaction if args.software_spi or args.manual_cs else None)
        display.initialize()
        if args.software_spi:
            software_bars(display)
            print('Software SPI: red/green/blue squares sent; visual confirmation required.', flush=True)
        else:
            display.show(test_image())
            print('Test image sent; panel is write-only, visual confirmation required.', flush=True)
        time.sleep(args.seconds)
    print('Display resources released; all five pad settings restored.', flush=True)
    if args.sfio_handoff or args.manual_cs:
        print('SPI GPIO-mode settings restored.', flush=True)


if __name__ == '__main__':
    main()
