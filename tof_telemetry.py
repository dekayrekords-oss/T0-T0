"""Passive SEN0628 streaming telemetry. Never sends serial application bytes."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import tempfile
import termios
import threading
import time
from usb_identity import validate_fd

SERIALS = {'1': 'E66554A14B174023', '2': 'E66554A14B623A23'}
ALL_SERIALS = {'1': 'E66554A14B174023', '2': 'E66554A14B623A23', '3': 'E66554A14B7D2323'}
MOUNT_CONFIG = Path('/etc/toto/tof-mounts.json')


def mount_metadata(path=MOUNT_CONFIG):
    """Read local, display-only mount evidence; any ambiguity fails closed."""
    unknown = {serial: {'observed_mount_label': None, 'location_identified': False,
                        'mount_evidence': None} for serial in ALL_SERIALS.values()}
    try:
        source = Path(path).open()
        try:
            text = source.read(8193)
        finally:
            source.close()
        if len(text) > 8192:
            return unknown
        def unique_object(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError('Duplicate JSON key')
                value[key] = item
            return value
        config = json.loads(text, object_pairs_hook=unique_object)
        mounts = config['mounts']
        expected_2 = set(SERIALS.values())
        expected_3 = set(ALL_SERIALS.values())
        if (type(config.get('schema')) is not int or config.get('schema') != 1 or
                not isinstance(mounts, dict) or set(mounts) not in (expected_2, expected_3)):
            return unknown
        seen = set()
        result = dict(unknown)
        for serial, entry in mounts.items():
            if serial not in result or not isinstance(entry, dict):
                return unknown
            label = entry.get('observed_mount_label')
            if label not in ('robot_left', 'robot_right', 'robot_rear') or entry.get('location_identified') is not True:
                return unknown
            if label in seen:
                return unknown
            seen.add(label)
            result[serial] = {'observed_mount_label': label, 'location_identified': True,
                              'mount_evidence': entry.get('evidence')}
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return unknown
STOP = threading.Event()
ROW = re.compile(rb'y([0-7]):\s*(\d{1,5}(?:\s*,\s*\d{1,5}){7})\s*,?\s*')


class GridParser:
    def __init__(self):
        self.buffer = b''
        self.rows = []
        self.discard = False

    def feed(self, chunk):
        grids = []
        # Bounded even with an indefinitely long malformed line.
        for byte in chunk:
            if byte == 10:
                match = None if self.discard else ROW.fullmatch(self.buffer)
                self.buffer = b''
                self.discard = False
                if not match:
                    self.rows = []
                    continue
                index = int(match[1])
                if index == 0:
                    self.rows = []
                if index != len(self.rows):
                    self.rows = []
                    continue
                self.rows.append([int(v) if 20 <= int(v) <= 3500 else None
                                  for v in match[2].split(b',')])
                if len(self.rows) == 8:
                    grids.append(self.rows)
                    self.rows = []
            elif not self.discard:
                self.buffer += bytes((byte,))
                if len(self.buffer) > 256:
                    self.buffer = b''
                    self.rows = []
                    self.discard = True
        return grids


def atomic_write(path, value):
    fd, temporary = tempfile.mkstemp(prefix='.tof-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(value, out, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def open_sensor(board):
    serial = ALL_SERIALS.get(board) or SERIALS[board]
    port = '/dev/serial/by-id/usb-Raspberry_Pi_Pico_'+serial+'-if00'
    owners = subprocess.run(['fuser', port], capture_output=True, timeout=3)
    if owners.returncode != 1 or owners.stdout or owners.stderr:
        raise ValueError('ToF port not verified idle')
    fd = os.open(port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, termios.TIOCEXCL)
        props = validate_fd(fd, {'ID_VENDOR_ID': '2e8a', 'ID_MODEL_ID': '000a',
                                 'ID_SERIAL_SHORT': serial})
        settings = termios.tcgetattr(fd)
        settings[0] = settings[1] = settings[3] = 0
        settings[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        settings[4] = settings[5] = termios.B115200
        settings[6][termios.VMIN] = settings[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        return fd, props.get('ID_PATH')
    except BaseException:
        os.close(fd)
        raise


def run(board, output):
    serial = ALL_SERIALS.get(board) or SERIALS[board]
    boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    grids = errors = connections = 0

    def emit(connected, reason, grid=None, usb_path=None):
        mount = mount_metadata().get(serial, {})
        atomic_write(output, dict(usb_serial=serial, board=board,
            boot_id=boot_id, sampled_monotonic=time.monotonic(),
            connected=connected, reason=reason, grid_mm=grid, grids=grids,
            errors=errors, connections=connections, usb_path=usb_path,
            orientation_verified=False, navigation_enabled=False,
            observed_mount_label=mount.get('observed_mount_label'),
            location_identified=mount.get('location_identified') is True,
            mount_evidence=mount.get('mount_evidence'),
            serial_bytes_sent=0))

    while not STOP.is_set():
        fd = None
        try:
            fd, usb_path = open_sensor(board)
            connections += 1
            emit(False, 'Waiting for a complete grid', usb_path=usb_path)
            parser = GridParser()
            last_grid = time.monotonic()
            while not STOP.is_set():
                if time.monotonic()-last_grid > 2:
                    raise TimeoutError('No complete ToF grid for two seconds')
                if not select.select([fd], [], [], .2)[0]:
                    continue
                try:
                    chunk = os.read(fd, 4096)
                except BlockingIOError:
                    continue
                if not chunk:
                    raise OSError('ToF disconnected')
                complete = parser.feed(chunk)
                if complete:
                    grids += len(complete)
                    last_grid = time.monotonic()
                    emit(True, 'Read-only grid; orientation unverified', complete[-1], usb_path)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            errors += 1
            emit(False, str(error)[:180])
        finally:
            if fd is not None:
                os.close(fd)
        STOP.wait(2)
    emit(False, 'ToF reader stopped')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--board', choices=tuple(ALL_SERIALS), required=True)
    args = parser.parse_args()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: STOP.set())
    run(args.board, Path('/home/robot/robot-setup/logs/tof-'+args.board+'.json'))
