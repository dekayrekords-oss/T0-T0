#!/usr/bin/env python3
"""One bounded JPEG from the isolated, relay-OFF camera diagnostic."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'jetson'))
from heartbeat import open_serial


def read_line(connection, deadline):
    line = bytearray()
    while time.monotonic() < deadline:
        byte = connection.read(1)
        if byte == b'\n':
            return bytes(line).rstrip(b'\r')
        if byte:
            line.extend(byte)
            if len(line) > 512:
                raise RuntimeError('camera ASCII response exceeded bound')
    raise TimeoutError('camera response deadline exceeded')


def request(connection, payload):
    if connection.write(payload) != len(payload):
        raise OSError('short camera request write')


def capture(connection):
    request(connection, b'CAM1 INFO\n')
    deadline = time.monotonic() + 8
    info = None
    while time.monotonic() < deadline:
        line = read_line(connection, deadline)
        match = re.fullmatch(rb'CAM1 INFO (OK|ERROR) PID=0x([0-9A-Fa-f]{4}) PSRAM=(true|false) ERR=(-?[0-9]+)', line)
        if match:
            info = {'status': match[1].decode(), 'pid': match[2].decode().upper(),
                    'psram': match[3] == b'true', 'init_error': int(match[4])}
            break
    if info is None or info['status'] != 'OK':
        raise RuntimeError('camera initialization failed: ' + json.dumps(info))
    request(connection, b'CAM1 CAPTURE\n')
    deadline = time.monotonic() + 8
    while True:
        line = read_line(connection, deadline)
        if line.startswith(b'CAM1 ERROR'):
            raise RuntimeError(line.decode('ascii', 'replace'))
        match = re.fullmatch(rb'CAM1 JPEG ([0-9]+)', line)
        if match:
            length = int(match[1])
            break
    if not 4 <= length <= 200000:
        raise RuntimeError('camera JPEG length outside bound')
    data = bytearray()
    while len(data) < length and time.monotonic() < deadline:
        data.extend(connection.read(min(1024, length - len(data))))
    if len(data) != length or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise RuntimeError('incomplete or invalid JPEG framing')
    info.update(bytes=length, sha256=hashlib.sha256(data).hexdigest())
    return bytes(data), info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    connection = open_serial(args.port)
    try:
        data, info = capture(connection)
    finally:
        connection.close()
    Path(args.output).write_bytes(data)
    print(json.dumps(info))


if __name__ == '__main__':
    main()
