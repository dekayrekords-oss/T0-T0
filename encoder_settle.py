"""Bounded read-only encoder stability check; does not command a stop itself."""
import time

def wait_for_settle(read_counts, timeout=1.5, interval=.1, stable_samples=3,
                    clock=time.monotonic, sleep=time.sleep):
    if timeout <= 0 or interval <= 0 or stable_samples < 2:
        raise ValueError('Invalid settle limits')
    deadline = clock() + timeout
    previous = None
    unchanged = 0
    history = []
    while clock() < deadline:
        counts = tuple(read_counts())
        if clock() >= deadline:
            break
        if len(counts) != 2 or any(type(v) is not int or not 0 <= v < 65536 for v in counts):
            raise ValueError('Invalid encoder counts')
        unchanged = unchanged + 1 if counts == previous else 1
        history.append(counts)
        if unchanged >= stable_samples:
            return counts, history
        previous = counts
        sleep(interval)
    raise RuntimeError('Encoder counts did not settle within deadline')
