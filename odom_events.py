"""Nonblocking, local-only telemetry from the sole bounded-test serial owner."""
import json
import socket
import threading
import time
import uuid

class Events:
    def __init__(self):
        self.session = uuid.uuid4().hex
        self.seq = 0
        self.lock = threading.Lock()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setblocking(False)

    def send(self, kind, **values):
        with self.lock:
            event = dict(session=self.session, seq=self.seq, time_s=time.time(), kind=kind, **values)
            self.seq += 1
            try:
                self.socket.sendto(json.dumps(event, allow_nan=False).encode(), ('127.0.0.1', 17819))
            except (OSError, ValueError):
                pass  # Never impede stopping for telemetry. Sequence gap invalidates receiver.

    def close(self):
        self.socket.close()

    def prepare(self, counts):
        # Control message does not consume the stroke's sequence (start remains 0).
        event=dict(session=self.session,seq=-1,time_s=time.time(),kind='prepare',
                   counts=counts,mode=1,requested=(0,0),safety_clear=True)
        try:self.socket.sendto(json.dumps(event).encode(),('127.0.0.1',17819))
        except OSError:pass
