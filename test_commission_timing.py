import unittest
from unittest.mock import patch

import commission_movement as movement


class _Connection:
    def send(self, message):
        return None

    def poll(self, timeout=0):
        return True

    def recv(self):
        return {'action': 'go'}


class _Port:
    timeout = 0


class _Stop:
    commanded_phase = None


class CommissionTimingTests(unittest.TestCase):
    def run_pulse(self, final_counts=(104, 204), active_error=None):
        clock = [0.0]
        writes = []
        calls = []
        before = {'counts': (100, 200), 'mode': 2}

        def monotonic():
            return clock[0]

        def sleep(seconds):
            clock[0] += seconds

        def active(_port, requested):
            calls.append('active')
            clock[0] += .03
            if active_error is not None:
                raise active_error
            return {'counts': (101, 201), 'mode': 2, 'requested': requested}

        def query(_port, _mode):
            calls.append('settling')
            clock[0] += .02
            return {'counts': final_counts, 'mode': 2, 'requested': [0, 0]}

        def wait_for_settle(sample, timeout):
            history = [sample(), sample(), sample()]
            return history[-1], history

        def write(_port, command):
            writes.append(command)

        result = {'command_sent': False, 'active_samples': []}
        error = None
        with patch.object(movement.time, 'monotonic', side_effect=monotonic), \
             patch.object(movement.time, 'sleep', side_effect=sleep), \
             patch.object(movement, 'ensure_parent'), \
             patch.object(movement, 'notify_motion'), \
             patch.object(movement, 'query_motion', side_effect=active), \
             patch.object(movement, 'query', side_effect=query), \
             patch.object(movement, 'write', side_effect=write), \
             patch.object(movement, 'wait_for_settle', side_effect=wait_for_settle), \
             patch.object(movement, '_STOP_CHANNEL', _Stop()):
            try:
                movement.perform_pulse(_Connection(), _Port(), 'forward', 300,
                                       before, result)
            except Exception as raised:
                error = raised
        return result, writes, calls, error

    def test_trace_orders_active_settling_and_zero_without_extra_io(self):
        result, writes, calls, error = self.run_pulse()
        self.assertIsNone(error)

        self.assertEqual(writes, [movement.validate_profile('forward', 300), movement.ZERO])
        self.assertEqual(calls, ['active'] * 4 + ['settling'] * 3)
        self.assertEqual(result['elapsed_to_stop_ms'], 250.0)
        trace = result['timing_trace']
        phases = [entry['phase'] for entry in trace]
        self.assertLess(phases.index('active'), phases.index('settling'))
        self.assertLess(phases.index('settling'), phases.index('final'))
        starts = [entry for entry in trace if entry['event'] == 'snapshot_query_start']
        ends = [entry for entry in trace if entry['event'] == 'snapshot_query_end']
        self.assertEqual(len(starts), len(ends))
        self.assertGreater(len(starts), 0)
        for entry in ends:
            self.assertLess(entry['query_start_monotonic_s'],
                            entry['query_end_monotonic_s'])
            self.assertEqual(entry['mode'], 2)
            self.assertEqual(entry['requested'], (50, 50) if entry['phase'] == 'active' else [0, 0])
        zero_start = next(i for i, e in enumerate(trace)
                          if e['event'] == 'zero_write_start')
        zero_end = next(i for i, e in enumerate(trace)
                        if e['event'] == 'zero_write_end')
        self.assertLess(zero_start, zero_end)
        self.assertEqual(len(starts), len(calls))
        active_end = max(i for i, e in enumerate(trace) if e['phase'] == 'active')
        settling_start = min(i for i, e in enumerate(trace) if e['phase'] == 'settling')
        self.assertLess(active_end, zero_start)
        self.assertLess(zero_end, settling_start)

    def test_imbalance_keeps_trace_and_original_fault(self):
        result, writes, calls, error = self.run_pulse(final_counts=(136, 252))
        self.assertEqual(str(error), 'Wheel response imbalance exceeds commissioning limit')
        self.assertEqual(result['encoder_delta_unsigned'], [36, 52])
        self.assertNotIn('passed', result)
        self.assertNotIn('stop_verified', result)
        self.assertEqual(writes, [movement.validate_profile('forward', 300), movement.ZERO])
        last = result['timing_trace'][-1]
        self.assertEqual(last['phase'], 'settling')
        self.assertEqual(last['counts'], (136, 252))
        self.assertTrue(any(e['event'] == 'zero_write_end' for e in result['timing_trace']))

    def test_query_fault_is_preserved_and_zero_still_written(self):
        fault = RuntimeError('native safety query failed')
        result, writes, calls, error = self.run_pulse(active_error=fault)
        self.assertIs(error, fault)
        self.assertEqual(calls, ['active'])
        self.assertEqual(writes, [movement.validate_profile('forward', 300), movement.ZERO])
        ended = next(e for e in result['timing_trace'] if e['event'] == 'snapshot_query_end')
        self.assertIsNone(ended['counts'])
        self.assertTrue(any(e['event'] == 'zero_write_end' for e in result['timing_trace']))

    def test_trace_is_bounded(self):
        result = {}
        movement._trace(result, 'before', 'snapshot_readback')
        for i in range(1000):
            movement._trace(result, 'active', 'sample', index=i)
        movement._trace(result, 'stopping', 'zero_write_start')
        movement._trace(result, 'stopping', 'zero_write_end')
        for i in range(1000):
            movement._trace(result, 'settling', 'sample', index=i)
        movement._trace(result, 'final', 'stop_readback_verified')
        self.assertEqual(len(result['timing_trace']), movement._TRACE_LIMIT)
        self.assertEqual(result['timing_trace_dropped_by_phase'],
                         {'active': 968, 'settling': 972})
        for event in ('zero_write_start', 'zero_write_end', 'stop_readback_verified'):
            self.assertEqual(sum(e['event'] == event for e in result['timing_trace']), 1)
        for phase in ('active', 'settling'):
            self.assertEqual([e for e in result['timing_trace'] if e['phase'] == phase][-1]['index'], 999)

    def test_zero_failure_is_not_recorded_as_completed(self):
        result = {}
        fault = RuntimeError('zero write failed')
        with patch.object(movement, 'write', side_effect=fault):
            with self.assertRaises(RuntimeError) as raised:
                movement._traced_write(result, 'stopping', _Port(), movement.ZERO, 'zero')
        self.assertIs(raised.exception, fault)
        self.assertFalse(result['timing_trace'][-1]['write_completed'])

    def test_primary_exceptions_survive_broken_trace_storage_and_clock(self):
        for operation in ('query', 'write'):
            fault = RuntimeError(operation + ' failed')
            with self.subTest(operation=operation), \
                 patch.object(movement.time, 'monotonic', side_effect=ValueError('clock')), \
                 patch.object(movement, 'write', side_effect=fault) as writing:
                with self.assertRaises(RuntimeError) as raised:
                    if operation == 'write':
                        movement._traced_write({'timing_trace': object()}, 'stopping',
                                               _Port(), movement.ZERO, 'zero')
                    else:
                        def fail():
                            raise fault
                        movement._traced_query({'timing_trace': object()}, 'active', fail)
                self.assertIs(raised.exception, fault)
                self.assertEqual(writing.call_count, int(operation == 'write'))

    def test_diagnostic_failure_cannot_skip_zero_write(self):
        writes = []
        port = _Port()
        with patch.object(movement, 'write', side_effect=lambda _p, command: writes.append(command)), \
             patch.object(movement.time, 'monotonic', side_effect=RuntimeError('diagnostic clock')):
            movement._traced_write({'timing_trace': object()}, 'stopping',
                                   port, movement.ZERO, 'zero')
        self.assertEqual(writes, [movement.ZERO])


if __name__ == '__main__':
    unittest.main()
