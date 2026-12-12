import math
from pathlib import Path
import time
import unittest
from unittest.mock import patch
import toto_command_center_http as reporting


class BatteryReportingTests(unittest.TestCase):
    def reading(self, **changes):
        data = dict(sampled_at=time.time(), battery_24v_v=23.144,
                    voltage_v=23.144, regulator_v=17.464, valid=True)
        data.update(changes)
        with patch.object(reporting, '_read_json', return_value=data):
            return reporting._battery_status()

    def test_main_battery_and_regulator_are_separate_measurements(self):
        value = self.reading()
        self.assertEqual(value['voltage_v'], 23.144)
        self.assertEqual(value['regulator_v'], 17.464)
        self.assertIsNone(value['percent'])
        self.assertTrue(value['valid'])
        self.assertEqual(value['shutdown_v'], 21.5)
        self.assertEqual(value['movement_inhibit_v'], 21.7)
        self.assertEqual(value['warning_v'], 22.4)
        self.assertIsNone(value['soft_autodock_v'])

    def test_stale_invalid_and_missing_data_never_look_like_live_voltage(self):
        for changes in ({'sampled_at':time.time()-20}, {'sampled_at':None},
                        {'sampled_at':time.time()+60}, {'valid':False}):
            with self.subTest(changes=changes):
                value=self.reading(**changes)
                self.assertFalse(value['valid'])
                self.assertIsNone(value['voltage_v'])
                self.assertIsNone(value['regulator_v'])

    def test_bad_numeric_values_are_rejected_and_regulator_is_never_pack_fallback(self):
        for invalid in (float('nan'), float('inf'), True, '23.1', 0, -1, 50):
            value=self.reading(battery_24v_v=invalid, voltage_v=invalid)
            self.assertFalse(value['valid'])
            self.assertIsNone(value['voltage_v'])

    def test_main_power_legacy_voltage_field_remains_supported(self):
        value=self.reading(battery_24v_v=None)
        self.assertEqual(value['voltage_v'],23.144)
        self.assertIsNone(value['percent'])

    def test_thought_stream_uses_current_pack_name_without_rewriting_artifact(self):
        old={'summary':'M 18 battery at 23.14 volts.', 'subsystems':{}}
        power=dict(sampled_at=time.time(),voltage_v=23.144,regulator_v=17.464,valid=True)
        def read(path, default=None):
            if Path(path)==reporting.POWER_JSON:return power
            if Path(path).name=='latest-self-check.json':return old
            return default
        with patch.object(reporting, '_read_json', side_effect=read):
            value=reporting.brain_snapshot()
        text=' '.join(value['thoughts'])
        self.assertIn('24 V battery at 23.14 V',text)
        self.assertIn('21.50 V',text)
        self.assertNotIn('17.30',text)
        self.assertNotIn('M 18',text)
        self.assertEqual(old['summary'],'M 18 battery at 23.14 volts.')


if __name__=='__main__':unittest.main()
