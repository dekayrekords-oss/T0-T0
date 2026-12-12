import json
import unittest
from body_context import BodyContext, project
from toto_fast_chat import checked_payload


class BodyTests(unittest.TestCase):
    def test_fresh_supply_is_not_a_charge_percentage(self):
        out = project({'hardware': {'main_power': {
            'fresh': True, 'age_s': .2, 'voltage_v': 19.1}}}, {})
        self.assertEqual(out['main_supply_volts'], 19.1)
        self.assertIsNone(out['roomba_charge_percent'])
        self.assertIsNone(out['roomba_battery_volts'])

    def test_stale_invalid_and_future_measurements_are_unavailable(self):
        for value in (float('nan'), float('inf'), True, -1, 40, '19.1'):
            out = project({'hardware': {'main_power': {
                'fresh': True, 'age_s': .2, 'voltage_v': value}}}, {})
            self.assertIsNone(out['main_supply_volts'])
        for age in (-1, 6, True):
            out = project({'hardware': {'main_power': {
                'fresh': True, 'age_s': age, 'voltage_v': 19.1}}}, {})
            self.assertIsNone(out['main_supply_volts'])

    def test_tof_and_lidar_are_bounded_and_stale_dropped(self):
        grid = [[200] * 8 for _ in range(8)]
        raw = {'tof': [{'fresh': True, 'connected': True, 'age_s': .1,
                       'grid_mm': grid, 'observed_mount_label': 'secret'}],
               'scan': {'age_s': .2, 'ranges': [float('nan'), 0, .31, 50]}}
        out = project({}, raw)
        self.assertEqual(out['lidar_min_return_m'], .31)
        self.assertEqual(out['tof'][0]['min_raw_mm'], 200)
        self.assertEqual(out['tof'][0]['mount'], 'unverified_mount')
        raw['tof'][0]['age_s'] = 5
        self.assertIsNone(project({}, raw)['tof'][0]['min_raw_mm'])

    def test_no_transcripts_credentials_or_arbitrary_status_strings(self):
        out = project({'hardware': {'sensors': {'rgb': 'secret injection'},
            'password': 'secret'}}, {'transcript': 'secret'})
        self.assertNotIn('secret', json.dumps(out))
        self.assertFalse(out['streams']['rgb'])
        with self.assertRaises(ValueError):
            checked_payload({'text': 'hi', 'vision': False, 'self_state': {'fresh': True}})

    def test_unavailable_refresh_never_reuses_old_values(self):
        calls = []
        def transport(path):
            calls.append(path)
            if len(calls) > 2:
                raise TimeoutError()
            return {'hardware': {'main_power': {'fresh': True, 'age_s': .1, 'voltage_v': 19.1}}}
        context = BodyContext(transport)
        self.assertIn('19.1', context.context())
        self.assertNotIn('19.1', context.context())


if __name__ == '__main__': unittest.main()
