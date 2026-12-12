"""Pure fixtures only: no serial open, real lease, event socket or ROS graph."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

from stationary_mapping_probe import Probe, START, SAFE, ZERO, POWER, QUERY


class Clock:
    def __init__(self):
        self.value = 100.

    def __call__(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class Port:
    def __init__(self):
        self.is_open = False
        self.writes = []
        self.reads = 0
        self.closed = False
        self.change = {}
        self.read_hook = self.write_hook = None
        self.open_error = False

    def open(self):
        assert self.dtr is False and self.rts is False
        if self.open_error:
            raise OSError('open failed')
        self.is_open = True

    def fileno(self):
        return 42

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.writes.append(data)
        if self.write_hook is not None:
            result = self.write_hook(data)
            if result is not None:
                return result
        return len(data)

    def read(self, count):
        self.reads += 1
        if self.read_hook is not None:
            result = self.read_hook()
            if result is not None:
                return result
        values = dict(mode=1 if self.reads <= 3 else 2, bump=0,
                      cliffs=(0, 0, 0, 0), counts=(10, 20), requested=(0, 0),
                      voltage=15000, current=0, temp=20, charge=80, capacity=100, source=0)
        values.update(self.change)
        return (struct.pack('>6BHHhh', values['mode'], values['bump'], *values['cliffs'],
                            *values['counts'], *values['requested']) +
                struct.pack('>HhbHHB', values['voltage'], values['current'], values['temp'],
                            values['charge'], values['capacity'], values['source']))

    def close(self):
        self.closed = True
        self.is_open = False


class Lease:
    def __init__(self):
        self.acquired = self.released = False
        self.busy = False

    def acquire(self, timeout):
        if self.busy:
            raise RuntimeError('busy lease')
        self.acquired = True

    def release(self):
        self.released = True


class EventSink:
    def __init__(self, port):
        self.port = port
        self.events = []
        self.closed = False

    def send(self, kind, **values):
        assert POWER not in self.port.writes, 'no events after POWER'
        self.events.append((kind, values))

    def close(self):
        self.closed = True


class ProbeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.clock, self.port, self.lease = Clock(), Port(), Lease()
        self.events = EventSink(self.port)
        self.validations = []
        self.boot = self.root / 'boot'
        self.boot.write_text('expected')
        self.config = self.root / 'sensors.json'
        self.config.write_text(json.dumps(dict(motion_enabled=False)))
        (self.root / 'no-firmware-writes').touch()
        self.power = self.root / 'power.json'
        self.healthy = dict(valid=True, failures=0, movement_inhibited=False,
                            shutdown_requested=False, voltage_v=19., sampled_at=100.)
        self.write_power()
        self.kw = dict(clock=self.clock, wall=lambda: 100., sleep=self.clock.sleep,
                       hostname=lambda: 'toto-orin', lease_factory=lambda: self.lease,
                       port_factory=lambda: self.port, events_factory=lambda: self.events,
                       validator=lambda *args: self.validations.append(args),
                       power_path=self.power, boot_path=self.boot, config_path=self.config,
                       root=self.root, latch_paths=(self.root / 'fault',))

    def write_power(self, **changes):
        self.power.write_text(json.dumps(dict(self.healthy, **changes)))

    def probe(self, **changes):
        return Probe('expected', 10, **dict(self.kw, **changes))

    def reset_io(self):
        self.port, self.lease = Port(), Lease()
        self.events = EventSink(self.port)
        self.clock.value = 100.

    def test_success_is_bounded_exclusive_and_zero_only(self):
        result = self.probe().run()
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['motion_commands_sent'], 0)
        self.assertTrue(self.lease.acquired and self.lease.released and self.port.closed)
        self.assertEqual(len(self.validations), 1)
        self.assertEqual(self.port.writes.count(START), 1)
        self.assertTrue(all(x in (START, SAFE, QUERY, ZERO, POWER) for x in self.port.writes))
        self.assertEqual(self.port.writes[-2:], [ZERO, POWER])
        self.assertEqual(self.events.events[-1][0], 'idle_fault')
        idle = [v for k, v in self.events.events if k == 'idle']
        self.assertGreater(len(idle), 40)
        self.assertTrue(all(0 < x['remaining_s'] <= 10 for x in idle))
        self.assertEqual(idle[0]['battery']['capacity_mah'], 100)
        self.assertFalse(result['physical_stop_confirmed'])

    def test_identity_boot_and_latches_abort_before_serial(self):
        self.assertFalse(self.probe(hostname=lambda: 'wrong').run()['passed'])
        self.boot.write_text('wrong')
        self.assertFalse(self.probe().run()['passed'])
        self.boot.write_text('expected')
        (self.root / 'fault').touch()
        self.assertFalse(self.probe().run()['passed'])
        self.assertEqual(self.port.writes, [])
        self.assertFalse(self.port.is_open)

    def test_configuration_and_legacy_permission(self):
        for value in (True, 0, None):
            self.config.write_text(json.dumps(dict(motion_enabled=value)))
            with self.assertRaises(RuntimeError):
                self.probe().preflight()
        self.config.write_text(json.dumps(dict(motion_enabled=False)))
        (self.root / 'allow-stationary-session').touch()
        with self.assertRaises(RuntimeError):
            self.probe().preflight()
        (self.root / 'allow-stationary-session').unlink()
        (self.root / 'no-firmware-writes').unlink()
        with self.assertRaises(RuntimeError):
            self.probe().preflight()

    def test_strict_power_types_flags_and_freshness(self):
        cases = [dict(failures=False), dict(failures=0.), dict(valid=1),
                 dict(movement_inhibited=0), dict(shutdown_requested=None),
                 dict(voltage_v=True), dict(voltage_v=float('nan')),
                 dict(sampled_at=True), dict(sampled_at=100.1), dict(sampled_at=98.9)]
        for changes in cases:
            with self.subTest(changes=changes):
                self.write_power(**changes)
                with self.assertRaises(RuntimeError):
                    self.probe().preflight()
        self.write_power()
        for value in (True, float('nan'), float('inf')):
            with self.assertRaises(RuntimeError):
                self.probe(wall=lambda: value).preflight()

    def test_power_exact_voltage_boundaries(self):
        for value, accepted in ((17.3, False), (17.3001, True), (23.5, True), (23.5001, False)):
            self.write_power(voltage_v=value)
            if accepted:
                self.probe().preflight()
            else:
                with self.assertRaises(RuntimeError):
                    self.probe().preflight()

    def test_latch_appearing_during_observation_aborts(self):
        def read_hook():
            if self.port.reads == 7:
                (self.root / 'fault').touch()
        self.port.read_hook = read_hook
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertIn('latch', result['error'])
        self.assertEqual(self.port.writes[-2:], [ZERO, POWER])

    def test_native_safety_faults_and_encoder_change(self):
        for change in (dict(bump=1), dict(cliffs=(1, 1, 1, 1)),
                       dict(mode=0), dict(requested=(10, 0))):
            with self.subTest(change=change):
                self.reset_io()
                self.port.change = change
                self.assertFalse(self.probe().run()['passed'])
        self.reset_io()
        def read_hook():
            if self.port.reads == 7:
                self.port.change['counts'] = (11, 20)
        self.port.read_hook = read_hook
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertIn('encoder changed', result['error'])

    def test_native_battery_boundaries_and_low_evidence(self):
        for change in (dict(voltage=13000), dict(charge=20)):
            self.reset_io()
            self.port.change = change
            result = self.probe().run()
            self.assertFalse(result['passed'])
            self.assertIn('low_battery', result)
        for change in (dict(voltage=18001), dict(temp=-1), dict(temp=46),
                       dict(source=1), dict(capacity=0), dict(charge=101)):
            self.reset_io()
            self.port.change = change
            self.assertFalse(self.probe().run()['passed'])

    def test_duration_is_exact_bounded_integer(self):
        for value in (True, 10., 9, 61):
            with self.assertRaises(ValueError):
                Probe('expected', value, **self.kw)

    def test_fd_identity_failure_never_sends_start(self):
        def reject(*_):
            raise RuntimeError('identity mismatch')
        result = self.probe(validator=reject).run()
        self.assertFalse(result['passed'])
        self.assertEqual(self.port.writes, [])
        self.assertTrue(self.port.closed and self.lease.released)

    def test_open_failure_closes_and_releases(self):
        self.port.open_error = True
        self.assertFalse(self.probe().run()['passed'])
        self.assertTrue(self.port.closed and self.lease.released)
        self.assertEqual(self.port.writes, [])

    def test_busy_lease_has_no_descriptor_or_event_side_effect(self):
        self.lease.busy = True
        self.assertFalse(self.probe().run()['passed'])
        self.assertFalse(self.port.closed)
        self.assertEqual(self.port.writes, [])
        self.assertEqual(self.events.events, [])

    def test_partial_response_and_signal_cleanup(self):
        for error in (None, KeyboardInterrupt('SIGTERM')):
            self.reset_io()
            def read_hook():
                if error is not None:
                    raise error
                return b'partial'
            self.port.read_hook = read_hook
            result = self.probe().run()
            self.assertFalse(result['passed'])
            self.assertTrue(result['zero_written'] and result['power_written'])

    def test_invalid_and_backward_monotonic_clock(self):
        for value in (True, float('nan'), float('inf'), -1):
            self.assertFalse(self.probe(clock=lambda: value).run()['passed'])
        def read_hook():
            if self.port.reads == 7:
                self.clock.value -= 1
        self.port.read_hook = read_hook
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertIn('clock', result['error'])

    def test_ambiguous_write_never_guesses_cleanup_opcodes(self):
        def write_hook(data):
            raise OSError('unknown delivered count')
        self.port.write_hook = write_hook
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertTrue(result['unknown_framing'])
        self.assertEqual(self.port.writes, [START])
        self.assertFalse(result['power_written'])

    def test_signal_during_write_latches_unknown_framing(self):
        def write_hook(data):
            raise KeyboardInterrupt('SIGTERM during OS write')
        self.port.write_hook = write_hook
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertTrue(result['unknown_framing'])
        self.assertEqual(self.port.writes, [START])
        self.assertFalse(result['zero_written'] or result['power_written'])

    def test_known_zero_write_failure_still_attempts_power(self):
        self.port.write_hook = lambda data: 0 if data == ZERO else None
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertFalse(result['zero_written'])
        self.assertTrue(result['power_written'])
        self.assertFalse(result['unknown_framing'])

    def test_power_failure_cannot_pass(self):
        self.port.write_hook = lambda data: 0 if data == POWER else None
        result = self.probe().run()
        self.assertFalse(result['passed'])
        self.assertTrue(result['zero_written'])
        self.assertFalse(result['power_written'])


if __name__ == '__main__':
    unittest.main()
