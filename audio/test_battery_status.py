import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from battery_status import answer, is_battery_request, publish, reply, snapshot


def state(main=19.1, base=73, age=.1):
    return {'hardware': {
        'main_power': {'fresh': True, 'age_s': age, 'voltage_v': main},
        'roomba_battery': {'fresh': True, 'age_s': age, 'voltage_v': 15.2,
                           'reported_percent': base}}}


class BatteryTests(unittest.TestCase):
    def test_fresh_source_and_units(self):
        reader = Mock(return_value=state())
        reading = snapshot(reader)
        reader.assert_called_once_with('/api/companion/self')
        self.assertEqual(reading['main_supply_volts'], 19.1)
        self.assertEqual(reading['roomba_charge_percent'], 73)
        self.assertEqual(reply(reading),
            'My main battery reads 19.1 volts. My Roomba base reports 73 percent.')

    def test_stale_and_invalid_not_reported(self):
        for bad in (float('nan'), float('inf'), True, '19.1', -1, 40):
            self.assertIsNone(snapshot(lambda _: state(main=bad))['main_supply_volts'])
        old = snapshot(lambda _: state(age=100))
        self.assertTrue(all(v is None for v in old.values()))
        self.assertIn('cannot read', reply(old))
        for bad in (101, -1, True, float('nan')):
            self.assertIsNone(snapshot(lambda _: state(base=bad))['roomba_charge_percent'])
        self.assertIsNone(snapshot(Mock(side_effect=TimeoutError()))['main_supply_volts'])

    def test_screen_written_before_speech_and_expires(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'artifacts/battery-display.json'
            def speak(message, **kwargs):
                self.assertTrue(target.exists())
                self.assertIn('19.1 volts', message)
            result = answer(Mock(speak_text=speak), d, transport=lambda _: state())
            payload = json.loads(target.read_text())
            self.assertEqual(payload['until'] - payload['checked_at'], 15)
            self.assertTrue(result['display_requested'])
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_dry_run_has_no_audio_file_or_fetch(self):
        with tempfile.TemporaryDirectory() as d:
            transport, audio = Mock(), Mock()
            result = answer(audio, d, dry_run=True, transport=transport)
            self.assertFalse(result['display_requested'])
            transport.assert_not_called()
            audio.speak_text.assert_not_called()
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_followup_battery_questions(self):
        for text in ('What is your battery level?', 'Show your battery',
                     'How much charge do you have?', 'What is your voltage?',
                     'What is the power level?', 'Are you charged?'):
            self.assertTrue(is_battery_request(text), text)
        for text in ('Why is the sky blue?', 'How do batteries work?', 'Go charge'):
            self.assertFalse(is_battery_request(text), text)


if __name__ == '__main__':
    unittest.main()
