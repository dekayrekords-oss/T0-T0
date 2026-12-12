"""Complete known OI frame suffixes; never guess after an ambiguous write."""
import time


class FramingUnknown(RuntimeError):
    pass


class FramePort:
    def __init__(self, port, clock=time.monotonic, budget=.05):
        object.__setattr__(self, '_port', port)
        object.__setattr__(self, '_clock', clock)
        object.__setattr__(self, '_budget', budget)
        object.__setattr__(self, 'framing_unknown', False)

    def __getattr__(self, name):
        return getattr(self._port, name)

    def __setattr__(self, name, value):
        if name.startswith('_') or name == 'framing_unknown':
            object.__setattr__(self, name, value)
        else:
            setattr(self._port, name, value)

    def write(self, frame):
        try:
            return self._write(frame)
        except BaseException as error:
            # Signals may arrive inside the OS write OR before its returned
            # count is accounted for. Never send another guessed opcode then.
            if not isinstance(error, Exception):
                self.framing_unknown = True
                raise FramingUnknown('Write interrupted; physical stop required') from error
            raise

    def _write(self, frame):
        if self.framing_unknown:
            raise FramingUnknown('OI framing unknown; physical stop required')
        frame = bytes(frame)
        sent = 0
        deadline = self._clock() + self._budget
        while sent < len(frame):
            try:
                count = self._port.write(frame[sent:])
            except Exception as error:
                self.framing_unknown = True
                raise FramingUnknown('Write position unknown; physical stop required') from error
            if type(count) is not int or not 0 <= count <= len(frame) - sent:
                self.framing_unknown = True
                raise FramingUnknown('Invalid write count; physical stop required')
            sent += count
            if sent == len(frame):
                return sent
            if count == 0 or self._clock() >= deadline:
                if sent:
                    self.framing_unknown = True
                    raise FramingUnknown('Incomplete OI frame; physical stop required')
                raise RuntimeError('Short serial write: no bytes sent')
        return sent
