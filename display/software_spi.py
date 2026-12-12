"""Slow, bounded mode-0 SPI for a display-only GPIO diagnostic."""
import time
from contextlib import contextmanager


class SoftwareSPI:
    def __init__(self, clock, mosi, cs, timeout=20, now=time.monotonic):
        self.clock, self.mosi, self.cs = clock, mosi, cs
        self.now = now
        self.deadline = now() + timeout
        self.depth = 0

    @contextmanager
    def transaction(self):
        if self.now() >= self.deadline:
            raise TimeoutError('Software SPI diagnostic transmission deadline reached')
        outer = self.depth == 0
        if outer:
            self.cs.set_value(0)
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1
            if outer:
                try:
                    self.clock.set_value(0)
                finally:
                    self.cs.set_value(1)

    def writebytes(self, data):
        if len(data) > 4096 or any(type(v) is not int or not 0 <= v <= 255 for v in data):
            raise ValueError('Invalid bounded SPI byte buffer')
        with self.transaction():
            for byte in data:
                if self.now() >= self.deadline:
                    raise TimeoutError('Software SPI diagnostic transmission deadline reached')
                for shift in range(7, -1, -1):
                    self.mosi.set_value((byte >> shift) & 1)
                    self.clock.set_value(1)
                    self.clock.set_value(0)
