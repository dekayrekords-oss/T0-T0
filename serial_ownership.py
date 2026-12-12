"""Cooperative host-side lock shared by the idle watcher and bounded tests."""
import fcntl
import time

class Ownership:
    def __init__(self, path='/home/robot/robot-data/roomba-serial.lock'):
        self.path=path
        self.file=None

    def acquire(self, timeout=1):
        self.file=open(self.path,'a')
        deadline=time.monotonic()+timeout
        while True:
            try:
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self.release()
                    raise TimeoutError('Roomba serial port is reserved')
                time.sleep(.01)

    def release(self):
        if self.file:
            self.file.close()
            self.file=None
