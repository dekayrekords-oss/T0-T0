"""Small SPI GC9A01 driver; display only, no robot-control dependencies.

Initialization adapted from Adafruit_GC9A01A.cpp (Adafruit Industries).
Library to provide GC9A01A display driver support in Adafruit_GFX.
Adafruit invests time and resources providing this open source code,
please support Adafruit and open-source hardware by purchasing
products from Adafruit!
Written by Limor Fried/Ladyada for Adafruit Industries.
GC9A01A adaptation by Phil "PaintYourDragon" Burgess.
BSD license, all text above must be included in any redistribution.
Source: https://github.com/adafruit/Adafruit_GC9A01A
"""
import time
from contextlib import nullcontext


INIT = [
    (0xEF, ''), (0xEB, '14'), (0xFE, ''), (0xEF, ''), (0xEB, '14'),
    (0x84, '40'), (0x85, 'ff'), (0x86, 'ff'), (0x87, 'ff'),
    (0x88, '0a'), (0x89, '21'), (0x8A, '00'), (0x8B, '80'),
    (0x8C, '01'), (0x8D, '01'), (0x8E, 'ff'), (0x8F, 'ff'),
    (0xB6, '00 00'), (0x36, '48'), (0x3A, '05'),
    (0x90, '08 08 08 08'), (0xBD, '06'), (0xBC, '00'),
    (0xFF, '60 01 04'), (0xC3, '13'), (0xC4, '13'), (0xC9, '22'),
    (0xBE, '11'), (0xE1, '10 0e'), (0xDF, '21 0c 02'),
    (0xF0, '45 09 08 08 26 2a'), (0xF1, '43 70 72 36 37 6f'),
    (0xF2, '45 09 08 08 26 2a'), (0xF3, '43 70 72 36 37 6f'),
    (0xED, '1b 0b'), (0xAE, '77'), (0xCD, '63'), (0xE8, '34'),
    (0x62, '18 0d 71 ed 70 70 18 0f 71 ef 70 70'),
    (0x63, '18 11 71 f1 70 70 18 13 71 f3 70 70'),
    (0x64, '28 29 f1 01 f1 00 07'),
    (0x66, '3c 00 cd 67 45 45 10 00 00 00'),
    (0x67, '00 3c 00 00 00 01 54 10 32 98'),
    (0x74, '10 85 80 00 00 4e 00'), (0x98, '3e 07'),
    (0x35, ''), (0x21, ''),
]


def _pack_rgb565(image):
    output = bytearray(image.width * image.height * 2)
    for index, (red, green, blue) in enumerate(image.convert('RGB').getdata()):
        value = ((red & 0xf8) << 8) | ((green & 0xfc) << 3) | (blue >> 3)
        output[2 * index] = value >> 8
        output[2 * index + 1] = value & 255
    return output


def rgb565(image):
    if image.size != (240, 240):
        raise ValueError('LCD requires a 240x240 image')
    return _pack_rgb565(image)


class GC9A01:
    def __init__(self, spi, dc, reset, transaction=None):
        self.spi, self.dc, self.reset = spi, dc, reset
        self.transaction = transaction or nullcontext

    def command(self, command, data=b''):
        # Keep CS active across the command byte and its arguments when the
        # transport supports transactions, matching Adafruit_SPITFT.sendCommand.
        with self.transaction():
            self.dc.set_value(0)
            self.spi.writebytes([command])
            if data:
                self.dc.set_value(1)
                self.spi.writebytes(list(data))

    def initialize(self):
        self.reset.set_value(1)
        time.sleep(0.02)
        self.reset.set_value(0)
        time.sleep(0.02)
        self.reset.set_value(1)
        time.sleep(0.15)
        for command, hexdata in INIT:
            self.command(command, bytes.fromhex(hexdata))
        self.command(0x11)
        time.sleep(0.15)
        self.command(0x29)
        time.sleep(0.15)

    def show(self, image):
        if image.size != (240, 240):
            raise ValueError('LCD requires a 240x240 image')
        self.show_region(image, 0, 0)

    def show_region(self, image, x, y):
        # Partial updates make eyelid animation economical at the verified 1MHz.
        if (type(x) is not int or type(y) is not int or x < 0 or y < 0
                or image.width < 1 or image.height < 1
                or x + image.width > 240 or y + image.height > 240):
            raise ValueError('LCD region must fit inside 240x240')
        pixels = _pack_rgb565(image)  # Validate before any hardware write.
        def bounds(start, end):
            return bytes((start >> 8, start & 255, end >> 8, end & 255))
        with self.transaction():
            self.command(0x2A, bounds(x, x + image.width - 1))
            self.command(0x2B, bounds(y, y + image.height - 1))
            self.command(0x2C)
            self.dc.set_value(1)
            for offset in range(0, len(pixels), 4096):
                self.spi.writebytes(list(pixels[offset:offset + 4096]))
