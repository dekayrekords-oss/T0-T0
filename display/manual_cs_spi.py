"""Hardware SPI clock/data with GPIO chip-select held across transactions."""
import time
from contextlib import contextmanager


class ManualCSSPI:
    def __init__(self, spi, cs, timeout=20, now=time.monotonic):
        if timeout is not None and timeout <= 0:
            raise ValueError('SPI timeout must be positive or None')
        self.spi, self.cs = spi, cs
        self.now = now
        self.deadline = None if timeout is None else now() + timeout
        self.depth = 0

    @contextmanager
    def transaction(self):
        if self.deadline is not None and self.now() >= self.deadline:
            raise TimeoutError('Hardware SPI diagnostic transmission deadline reached')
        outer = self.depth == 0
        if outer:
            self.cs.set_value(0)
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1
            if outer:
                self.cs.set_value(1)

    def writebytes(self, data):
        if len(data) > 4096 or any(type(v) is not int or not 0 <= v <= 255 for v in data):
            raise ValueError('Invalid bounded SPI byte buffer')
        with self.transaction():
            self.spi.writebytes(data)
