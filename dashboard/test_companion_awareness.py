import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import companion
from character import Character
from companion_awareness import CompanionAwareness, turn_cue


class CompanionAwarenessTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = 100.
        self.actor = Character(self.root/'character.json', clock=lambda: self.now)
        for ctx in (patch.object(companion, 'CHARACTER', self.actor),
                    patch.object(companion, 'settings', return_value=dict(companion.DEFAULTS)),
                    patch.object(companion, 'REACTIONS', None),
                    patch.dict('os.environ', TOTO_IDENTITY_DATA=str(self.root/'identities.json'))):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_bounded_expiry_and_replacement(self):
        c = CompanionAwareness(clock=lambda:self.now, ttl_seconds=5, max_observations=2)
        c.observe('person_near', True, confidence=.9)
        self.assertEqual(c.suggestion()['action'], 'social')
        c.observe('person_near', False)
        self.assertEqual(c.suggestion()['action'], 'observe')
        c.observe('voice_detected', True, confidence=.8)
        self.assertEqual(c.snapshot()['count'], 2)
        self.now += 5
        self.assertEqual(c.snapshot()['count'], 0)
        self.assertFalse(c.suggestion()['motion_enabled'])
        self.assertFalse(c.suggestion()['audio_enabled'])
        with self.assertRaises(ValueError):
            c.observe('person_near', 'a transcript')

    def test_drive_priority_and_opt_in_summary(self):
        c = CompanionAwareness(clock=lambda:1.0)
        self.assertEqual(c.suggestion(state='working',battery_percent=5)['action'],'recharge')
        self.assertEqual(c.suggestion(state='working',battery_percent=80)['action'],'stay_present')
        self.assertFalse(c.save_summary())
        path = self.root/'summary.json'
        self.assertTrue(CompanionAwareness(summary_path=path).save_summary(quiet=True,now=4))
        self.assertIn('quiet_company',path.read_text())

    def test_chat_cue_is_request_scoped(self):
        prompts=[]
        def model(payload):
            prompts.append(payload['messages'][0]['content'])
            return {'reply':'local model reply','model_seconds':.01}
        for cue in ({'person_near':True}, {'quiet':True}, {}):
            companion.chat({'text':'hello'}, None, lambda:cue, model_fn=model)
            self.now += 10
        self.assertIn('"action":"social"',prompts[0])
        self.assertIn('"action":"quiet_company"',prompts[1])
        self.assertIn('"action":"observe"',prompts[2])
        self.assertNotIn('person_near',prompts[0].split('Passive companion cue')[1].split('\n')[0])

    def test_simulated_energy_forecast_matches_future_state(self):
        self.actor.event('appreciation')
        start=self.actor.status()
        future=turn_cue({},start)['simulated_energy_in_60s_if_idle']
        self.assertEqual(turn_cue({},start)['action'],'social')
        self.now += 60
        later=self.actor.status()
        self.assertAlmostEqual(future,later['dimensions']['energy'],places=3)
        self.assertEqual(turn_cue({},later)['action'],'observe')

    def test_idle_status_tracks_changes_without_dispatch_or_writes(self):
        self.actor.event('greeting')
        before=self.actor.path.read_bytes()
        first=companion.character_status({})['companion_cue']
        self.now += 10
        later=companion.character_status({})['companion_cue']
        self.assertEqual(first['action'],'social')
        self.assertEqual(later['action'],'observe')
        self.assertEqual(before,self.actor.path.read_bytes())
        self.assertFalse(first['motion_enabled'] or first['audio_enabled'])

    def test_offline_reflex_and_battery_freshness(self):
        def ask(ctx):
            return companion.chat({'text':'How are you feeling?'},None,lambda:ctx,
                model_fn=lambda _: self.fail('A local reflex must not call the model'))
        result=ask({'body':{'battery':{'reported_percent':12,'fresh':True}}})
        self.assertEqual(result['response_source'],'local_social_reflex')
        self.assertIn('low',result['reply'])
        result=ask({'body':{'battery':{'reported_percent':12,'fresh':False}}})
        self.assertNotIn('battery',result['reply'])
        self.actor.event('settle')
        self.assertIn('quiet',ask({})['reply'])


if __name__ == '__main__':
    unittest.main()
