"""Bounded zero-motion SAFE observer; not an autonomous motor controller.

One exclusive descriptor and shared lease span START through ZERO/POWER cleanup.
Every native query is a safety check. No safety flag is ignored or reset.
"""
import json
import math
from pathlib import Path
import signal
import socket
import struct
import sys
import time

from odom_events import Events
from oi_frame_transport import FramePort, FramingUnknown
from oi_snapshot import PACKETS, decode, require_safe
from serial_ownership import Ownership
from usb_identity import validate_fd

PORT = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
IDENTITY = {'ID_VENDOR_ID': '0403', 'ID_MODEL_ID': '6015', 'ID_SERIAL_SHORT': 'DN026B22'}
START, SAFE, POWER = bytes((128,)), bytes((131,)), bytes((133,))
ZERO = bytes((145, 0, 0, 0, 0))
QUERY = bytes((149, len(PACKETS) + 6) + PACKETS + (22, 23, 24, 25, 26, 34))
LATCHES = (
    Path('/home/robot/robot-data/movement-fault.json'),
    Path('/var/lib/toto-power/movement-inhibited.json'),
    Path('/var/lib/toto-power/power-shutdown-requested.json'),
)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


class Probe:
    def __init__(self, expected_boot, duration_s=30, *, clock=time.monotonic,
                 wall=time.time, sleep=time.sleep, hostname=socket.gethostname,
                 lease_factory=Ownership, port_factory=None, validator=validate_fd,
                 events_factory=Events, power_path=Path('/run/toto-power/latest.json'),
                 boot_path=Path('/proc/sys/kernel/random/boot_id'),
                 config_path=Path('/etc/toto/sensors.json'), root=Path('/etc/toto'),
                 latch_paths=LATCHES):
        if type(duration_s) is not int or not 10 <= duration_s <= 60:
            raise ValueError('duration must be an integer from 10 through 60 seconds')
        self.boot, self.duration = expected_boot, duration_s
        self.clock, self.wall, self.sleep, self.hostname = clock, wall, sleep, hostname
        self.lease_factory, self.port_factory = lease_factory, port_factory
        self.validator, self.events_factory = validator, events_factory
        self.power_path, self.boot_path = Path(power_path), Path(boot_path)
        self.config_path, self.root = Path(config_path), Path(root)
        self.latch_paths = tuple(Path(p) for p in latch_paths)
        self.port = self.lease = self.events = None
        self.started, self.last_clock = False, None
        self.report = dict(expected_boot=expected_boot, duration_s=duration_s,
                           ok=False, passed=False, samples=[], motion_commands_sent=0,
                           zero_written=False, power_written=False, unknown_framing=False,
                           physical_stop_confirmed=False, electrical_isolation_unknown=True,
                           cleanup_errors=[])

    def now(self):
        value = self.clock()
        if not finite(value) or value < 0 or (self.last_clock is not None and value < self.last_clock):
            raise RuntimeError('invalid or backward monotonic clock')
        self.last_clock = value
        return value

    def preflight(self):
        if self.hostname() != 'toto-orin':
            raise RuntimeError('unexpected hostname')
        if self.boot_path.read_text().strip() != self.boot:
            raise RuntimeError('Jetson boot changed')
        if json.loads(self.config_path.read_text()).get('motion_enabled') is not False:
            raise RuntimeError('motion_enabled is not exactly False')
        if not (self.root / 'no-firmware-writes').is_file():
            raise RuntimeError('firmware block absent')
        if (self.root / 'allow-stationary-session').exists():
            raise RuntimeError('legacy stationary permission present')
        if any(p.exists() for p in self.latch_paths):
            raise RuntimeError('safety latch present; never cleared by this observer')
        power = json.loads(self.power_path.read_text())
        v, stamp, wall = power.get('voltage_v'), power.get('sampled_at'), self.wall()
        if (power.get('valid') is not True or type(power.get('failures')) is not int or
                power['failures'] != 0 or power.get('movement_inhibited') is not False or
                power.get('shutdown_requested') is not False):
            raise RuntimeError('M18 power invalid or inhibited')
        if not finite(v) or not 17.3 < v <= 23.5:
            raise RuntimeError('M18 voltage outside bounds')
        if not finite(stamp) or not finite(wall) or not 0 <= wall - stamp <= 1:
            raise RuntimeError('M18 power stale or invalid clock')
        self.report['m18_latest'] = power
        return power

    def open(self):
        if self.port_factory is None:
            import serial
            raw = serial.Serial(port=None, baudrate=115200, timeout=.4, write_timeout=.05,
                                exclusive=True, rtscts=False, dsrdtr=False, xonxoff=False)
        else:
            raw = self.port_factory()
        # Retain the descriptor for cleanup even if open/identity validation fails.
        self.port = FramePort(raw, clock=self.clock)
        raw.dtr = raw.rts = False
        raw.port = PORT
        raw.open()
        self.validator(self.port.fileno(), IDENTITY)
        self.port.reset_input_buffer()

    def write(self, frame):
        if frame not in (START, SAFE, ZERO, QUERY, POWER):
            raise RuntimeError('command not allowlisted')
        if self.port.write(frame) != len(frame):
            raise FramingUnknown('incomplete command frame')

    def snapshot(self, mode, counts=None):
        begin = self.now()
        self.preflight()
        self.write(QUERY)
        raw = self.port.read(24)
        if self.now() - begin > .55 or len(raw) != 24:
            raise RuntimeError('late or incomplete native response')
        state = decode(raw[:14])
        v, current, temp, charge, capacity, source = struct.unpack('>HhbHHB', raw[14:])
        state.update(sampled_at=self.wall(), voltage_mv=v, voltage_v=v / 1000,
                     current_ma=current, temperature_c=temp, charge_mah=charge,
                     capacity_mah=capacity, charging_source=source)
        self.report['samples'].append(state)
        require_safe(state, mode)
        if state['requested'] != (0, 0):
            raise RuntimeError('nonzero requested wheel speed')
        if counts is not None and tuple(state['counts']) != tuple(counts):
            raise RuntimeError('encoder changed during stationary observation')
        if v > 18000 or source or not 0 <= temp <= 45 or capacity <= 0 or charge > capacity:
            raise RuntimeError('native battery invalid or charging')
        state['reported_charge_percent'] = 100 * charge / capacity
        if v <= 13000 or charge * 100 <= capacity * 20:
            self.report['low_battery'] = dict(state)
            raise RuntimeError('Roomba low battery cutoff')
        return state

    def cleanup(self):
        # Invalidate the test continuity before changing out of SAFE, including
        # normal bounded expiry. Never publish a valid idle event after POWER.
        if self.events is not None:
            try:
                self.events.send('idle_fault', stationary_only=True,
                                 reason=self.report.get('error', 'bounded observer ended'))
            except BaseException as error:
                self.report['cleanup_errors'].append('event: ' + str(error))
        if self.port is not None and self.started and self.port.is_open:
            for frame, key in ((ZERO, 'zero_written'), (POWER, 'power_written')):
                if self.port.framing_unknown:
                    break  # Never guess command boundaries after ambiguous I/O.
                try:
                    self.write(frame)
                    self.report[key] = True
                except BaseException as error:
                    self.report['cleanup_errors'].append(key + ': ' + str(error))
            self.report['unknown_framing'] = bool(self.port.framing_unknown)
            if self.port.framing_unknown:
                self.report['cleanup_errors'].append('unknown OI framing; physical stop required')
        for obj, method, label in ((self.port, 'close', 'port'),
                                   (self.lease, 'release', 'lease'),
                                   (self.events, 'close', 'events')):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except BaseException as error:
                    self.report['cleanup_errors'].append(label + ': ' + str(error))

    def run(self):
        try:
            self.now()
            self.preflight()
            self.lease = self.lease_factory()
            self.lease.acquire(timeout=.5)
            self.preflight()
            self.open()
            self.preflight()
            self.started = True
            self.write(START)
            # Wake settling is BEFORE the first safety query. Queried faults
            # remain faults; this is not a reset or a grace period for flags.
            self.sleep(1)
            counts = None
            for _ in range(3):
                state = self.snapshot(1, counts)
                counts = tuple(state['counts'])
                self.sleep(.1)
            self.preflight()
            self.write(SAFE)
            self.sleep(.1)
            self.snapshot(2, counts)
            deadline = self.now() + self.duration
            self.events = self.events_factory()
            while self.now() < deadline:
                tick = self.now()
                state = self.snapshot(2, counts)
                remaining = deadline - self.now()
                if remaining <= 0:
                    break
                self.events.send('idle', counts=counts, mode=2, requested=(0, 0),
                                 safety_clear=True, stationary_only=True,
                                 remaining_s=remaining, battery=state)
                self.sleep(max(.01, .2 - (self.now() - tick)))
            self.report['ok'] = True
        except BaseException as error:
            self.report.update(ok=False, error=type(error).__name__ + ': ' + str(error))
        finally:
            self.cleanup()
        self.report['passed'] = bool(self.report['ok'] and self.report['zero_written'] and
                                     self.report['power_written'] and not self.report['cleanup_errors'])
        return self.report


def main(argv=None):
    args = (sys.argv if argv is None else argv)[1:]
    if len(args) not in (1, 2):
        raise SystemExit('usage: stationary_mapping_probe.py EXPECTED_BOOT [10..60]')
    probe = Probe(args[0], int(args[1]) if len(args) == 2 else 30)

    def interrupted(signum, _frame):
        raise KeyboardInterrupt('signal ' + str(signum))

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    report = probe.run()
    print(json.dumps(report, sort_keys=True, allow_nan=False), flush=True)
    return 0 if report['passed'] is True else 1


if __name__ == '__main__':
    raise SystemExit(main())
