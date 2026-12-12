import json
from pathlib import Path
import tempfile
import unittest
from PIL import Image
from battery_readout import BatteryReadout, render_battery, validate


def payload(**kw):
    return dict(version=1, checked_at=1000., until=1015.,
                main_supply_volts=19.1, roomba_charge_percent=73, **kw)


class ReadoutTests(unittest.TestCase):
    def test_expired_future_and_invalid_rejected(self):
        self.assertIsNotNone(validate(payload(), 1001))
        for now in (999, 1015, 2000):
            self.assertIsNone(validate(payload(), now))
        for key, value in (('until', float('nan')), ('until', 5000),
                           ('checked_at', True), ('version', 2)):
            data = payload(); data[key] = value
            self.assertIsNone(validate(data, 1001))
        data = payload(); data['main_supply_volts'] = float('inf')
        self.assertIsNone(validate(data, 1001)['main_supply_volts'])

    def test_returns_to_eye_and_preserves_alerts(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'battery.json'
            now = [1001.]
            source = BatteryReadout(path, wall=lambda: now[0])
            eye = Image.new('RGB', (240, 240))
            self.assertIs(source.render(eye), eye)
            path.write_text(json.dumps(payload()))
            shown = source.render(eye, 'talk')
            self.assertIsNot(shown, eye)
            self.assertEqual(shown.size, (240, 240))
            self.assertIs(source.render(eye, 'listen'), shown)
            for alert in ('bump', 'obstacle', 'stuck', 'sleep'):
                self.assertIs(source.render(eye, alert), eye)
            now[0] = 1015.
            self.assertIs(source.render(eye), eye)

    def test_malformed_file_and_unknown_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'battery.json'
            source = BatteryReadout(path, wall=lambda: 1001)
            eye = Image.new('RGB', (240, 240))
            for content in ('{', '[]', 'x'*2049):
                path.write_text(content)
                self.assertIs(source.render(eye), eye)
            for reading in ({}, {'main_supply_volts': 0, 'roomba_charge_percent': 0},
                            {'main_supply_volts': 29.9, 'roomba_charge_percent': 100}):
                self.assertEqual(render_battery(reading).size, (240, 240))


if __name__ == '__main__':
    unittest.main()
