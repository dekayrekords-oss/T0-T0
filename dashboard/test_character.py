import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from character import Character, MemoryConflict, CharacterUnavailable
import hardware_context as hardware
import companion

class CharacterFixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.path=Path(self.temp.name)/'character.json'
        self.now=1000.; self.actor=Character(self.path,lambda:self.now)
    def tearDown(self): self.temp.cleanup()

class CharacterTests(CharacterFixture):
    def test_reads_do_not_persist_or_create_memories(self):
        for _ in range(5): self.actor.status(); self.actor.memories()
        self.assertFalse(self.path.exists());self.assertEqual(self.actor.status()['mood'],'calm')
    def test_reaction_persists_across_restart_and_settles_gradually(self):
        self.actor.event('appreciation');self.assertEqual(self.actor.status()['mood'],'delighted')
        other=Character(self.path,lambda:self.now)
        self.assertEqual(other.status()['mood'],'delighted')
        self.now+=60;self.assertGreater(other.status()['dimensions']['warmth'],.6)
        self.now+=3600;self.assertEqual(other.status()['mood'],'calm')
        self.assertEqual(other.status()['last_shared']['kind'],'appreciation')
    def test_values_bounded_and_repeated_click_deduplicated(self):
        first=self.actor.event('appreciation');self.assertEqual(self.actor.event('appreciation'),first)
        for _ in range(30): self.now+=1;self.actor.event('appreciation')
        self.assertTrue(all(0<=v<=1 for v in self.actor.status()['dimensions'].values()))
    def test_quiet_wins_over_late_response(self):
        token=self.actor.event('engage');self.actor.event('settle')
        state=self.actor.status();self.actor.event('replied',expected_event_id=token)
        self.assertEqual(self.actor.status(),state);self.assertEqual(state['last_shared']['kind'],'settle')
    def test_new_conversation_after_quiet_can_reengage(self):
        self.actor.event('settle');token=self.actor.event('engage')
        self.actor.event('replied',expected_event_id=token)
        self.assertEqual(self.actor.status()['last_shared']['kind'],'replied')
    def test_failure_uncertainty_is_not_a_fictional_safety_action(self):
        self.actor.event('model_error');state=self.actor.status()
        self.assertEqual(state['mood'],'uncertain');self.assertFalse(state['motion_enabled'])
    def test_sleepy_requires_fresh_battery_and_never_drives_shutdown(self):
        context={'body':{'battery':{'fresh':True,'reported_percent':25,'voltage_v':14.4}}}
        self.assertEqual(self.actor.status(context)['mood'],'sleepy')
        context['body']['battery']['fresh']=False
        self.assertEqual(self.actor.status(context)['mood'],'calm');self.assertFalse(self.path.exists())
    def test_memory_add_edit_delete_revision_and_restart(self):
        result=self.actor.update_memory(dict(action='add',text='I like quiet company.',revision=0))
        item=result['items'][0];self.assertEqual(result['revision'],1)
        self.actor.event('greeting')  # Mood updates do not invalidate memory edits.
        result=self.actor.update_memory(dict(action='update',id=item['id'],text='Quiet in the studio.',revision=1))
        other=Character(self.path,lambda:self.now);self.assertEqual(other.memories(),result)
        with self.assertRaises(MemoryConflict): self.actor.update_memory(dict(action='delete',id=item['id'],revision=1))
        self.actor.update_memory(dict(action='delete',id=item['id'],revision=2));self.assertEqual(self.actor.memories()['items'],[])
    def test_memory_validation_limits_and_no_model_side_effects(self):
        for payload in ({'action':'add','text':'','revision':0},{'action':'add','text':'x'*301,'revision':0},
                        {'action':'drive','revision':0},{'action':'add','text':'hi','revision':0,'execute':True}):
            with self.assertRaises(ValueError): self.actor.update_memory(payload)
        for i in range(24): self.actor.update_memory(dict(action='add',text=str(i),revision=i))
        with self.assertRaises(ValueError): self.actor.update_memory(dict(action='add',text='full',revision=24))
    def test_reset_preserves_approved_memories(self):
        self.actor.update_memory(dict(action='add',text='Remember this.',revision=0));self.actor.event('appreciation')
        self.actor.event('reset');self.assertEqual(self.actor.status()['mood'],'calm')
        self.assertEqual(len(self.actor.memories()['items']),1)
    def test_corruption_is_preserved_not_silently_overwritten(self):
        self.path.write_text('{broken');actor=Character(self.path)
        self.assertIsNotNone(actor.status()['storage_error'])
        with self.assertRaises(CharacterUnavailable): actor.event('greeting')
        self.assertEqual(self.path.read_text(),'{broken')
    def test_failed_atomic_replace_preserves_disk_and_memory(self):
        self.actor.event('greeting');before=self.path.read_bytes();state=self.actor.status()
        with patch('character.os.replace',side_effect=OSError('disk error')):
            with self.assertRaises(OSError): self.actor.event('appreciation')
        self.assertEqual(self.path.read_bytes(),before);self.assertEqual(self.actor.status(),state)
        self.assertEqual(list(self.path.parent.glob('*.tmp')),[])
    def test_well_formed_json_with_invalid_dimensions_does_not_crash_startup(self):
        data=self.actor._default();data['values']=list(data['values'])
        original=json.dumps(data);self.path.write_text(original)
        actor=Character(self.path);self.assertIsNotNone(actor.storage_error)
        self.assertEqual(self.path.read_text(),original)
    def test_private_file_and_no_transcript(self):
        self.actor.event('replied');data=json.loads(self.path.read_text())
        self.assertEqual(os.stat(self.path).st_mode & 0o777,0o600)
        self.assertNotIn('history',data);self.assertEqual(data['last_shared'],{'kind':'replied','at':1000.})
    def test_clock_rollback_does_not_explode_state(self):
        self.actor.event('appreciation');self.now=-10000
        self.assertTrue(all(0<=v<=1 for v in self.actor.status()['dimensions'].values()))

class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'health.log'
    def tearDown(self):self.temp.cleanup()
    def rows(self,*values):self.path.write_text('\n'.join(json.dumps(v) for v in values)+'\n')
    def reading(self,**values):
        return dict(time_s=1000,event='status',state=dict(charge_mah=600,capacity_mah=3000,voltage_mv=14000,**values))
    def test_missing_status_is_unknown_not_dead_battery(self):
        c=hardware.build({},self.path,1000)
        self.assertEqual(c['body']['controller'],'unknown');self.assertIsNone(c['body']['battery'])
        self.assertFalse(c['motion_enabled']);self.assertEqual(c['mapping'],'unknown')
    def test_current_and_stale_battery_are_distinguished(self):
        self.rows(self.reading());fresh=hardware.body_status(self.path,1060)
        self.assertTrue(fresh['battery']['fresh']);self.assertEqual(fresh['battery']['reported_percent'],20)
        self.assertFalse(hardware.body_status(self.path,1076)['battery']['fresh'])
        self.assertFalse(hardware.body_status(self.path,999)['battery']['fresh'])
    def test_shutdown_is_not_reported_as_confirmed_physical_off(self):
        self.rows(self.reading(),dict(event='power_down_command_sent',time_s=1001))
        value=hardware.body_status(self.path,1002)
        self.assertEqual(value['controller'],'power_down_requested')
        self.assertFalse(value['battery']['fresh']);self.assertFalse(value['power_off_confirmed'])
    def test_partial_log_write_does_not_crash_status(self):
        self.rows(self.reading())
        with self.path.open('a') as stream:stream.write('{partial')
        self.assertTrue(hardware.body_status(self.path,1001)['battery']['fresh'])
    def test_sensor_freshness_and_mapping_do_not_enable_navigation(self):
        c=hardware.build({'rgb':{'age_s':0},'depth':{'age_s':4},'scan':{'age_s':float('nan')},
                          'mapping':{'age_s':0,'result':{'phase':'mapping'}}},self.path,1000)
        self.assertEqual(c['sensors'],{'rgb':'fresh_stream','depth':'no_fresh_status_power_unknown',
            'scan':'no_fresh_status_power_unknown','imu':'no_fresh_status_power_unknown'})
        self.assertEqual(c['mapping'],'mapping');self.assertFalse(c['navigation_enabled'])

    def test_f3_compass_and_barometer_facts_are_fresh_and_conservative(self):
        state={'imu':{'fresh':True,'sample':{
            'sensors':{'accelerometer':True,'gyroscope':True,'magnetometer':True,'barometer':True},
            'magnetometer_raw':[-199,-782,-579], 'accelerometer_raw':[1,-2,490],
            'gyro_raw':[-1,5,0], 'attitude_deg':{'roll':-.3,'pitch':0.,'yaw':255.},
            'barometric_altitude_m':-6.73}}}
        facts=hardware.build(state,self.path,1000)['sensor_facts']
        self.assertTrue(facts['magnetometer_available']);self.assertTrue(facts['barometer_available'])
        self.assertEqual(facts['heading'],'unavailable_as_calibrated_robot_heading')
        self.assertEqual(facts['barometer'],'unavailable_as_floor_clearance_or_pickup_proof')
        self.assertEqual(facts['attitude_deg']['yaw'],255.)
        self.assertFalse(facts['navigation_enabled'])

    def test_stale_f3_facts_do_not_leak_values(self):
        facts=hardware.build({'imu':{'fresh':False,'sample':{
            'sensors':{'magnetometer':True,'barometer':True},
            'magnetometer_raw':[1,2,3], 'barometric_altitude_m':4.}}},self.path,1000)['sensor_facts']
        self.assertFalse(facts['magnetometer_available']);self.assertFalse(facts['barometer_available'])
        self.assertNotIn('magnetometer_raw',facts);self.assertNotIn('barometric_altitude_m',facts)

    def test_f3_values_require_matching_presence_bits_and_valid_sample(self):
        base={'fresh':True,'sample':{'sensors':{'magnetometer':False,'barometer':False,
            'accelerometer':False,'gyroscope':False},'magnetometer_raw':[1,2,3],
            'gyro_raw':[1,2,3],'accelerometer_raw':[1,2,3],
            'attitude_deg':{'roll':1.,'pitch':2.,'yaw':3.},'barometric_altitude_m':4.}}
        facts=hardware.build({'imu':base},self.path,1000)['sensor_facts']
        for key in ('magnetometer_raw','gyro_raw','accelerometer_raw','attitude_deg','barometric_altitude_m'):
            self.assertNotIn(key,facts)
        self.assertTrue(facts['fresh'])
        for age_key, value in (('age_s',float('nan')),('sample_age_s',3.),('sample_age_s',-1.)):
            state={'imu':dict(base,**{age_key:value})}
            facts=hardware.build(state,self.path,1000)['sensor_facts']
            self.assertFalse(facts['fresh']);self.assertNotIn('magnetometer_raw',facts)

    def test_f3_invalid_numeric_values_do_not_leak(self):
        sample={'sensors':{'magnetometer':True,'barometer':True,'accelerometer':True,'gyroscope':True},
            'magnetometer_raw':[1,True,3], 'gyro_raw':[1,2,3], 'accelerometer_raw':[1,2,3],
            'attitude_deg':{'roll':1.,'pitch':2.,'yaw':float('nan')},'barometric_altitude_m':4.}
        facts=hardware.build({'imu':{'fresh':True,'sample':sample}},self.path,1000)['sensor_facts']
        self.assertNotIn('magnetometer_raw',facts);self.assertIn('gyro_raw',facts)
        self.assertNotIn('attitude_deg',facts);self.assertIn('barometric_altitude_m',facts)

    def test_malformed_f3_sample_does_not_claim_live_telemetry(self):
        for imu in (None, [], 'invalid', {'fresh':True}, {'fresh':True,'sample':[]},
                    {'fresh':True,'sample':{}}, {'fresh':True,'sample':{'sampled_at':1000},'age_s':-1}):
            with self.subTest(imu=imu):
                context=hardware.build({'imu':imu},self.path,1000)
                self.assertFalse(context['sensor_facts']['fresh'])
                self.assertEqual(context['sensors']['imu'],'no_fresh_status_power_unknown')

class CompanionTests(CharacterFixture):
    # Separate fixtures, no live Meow calls or writes to production preferences.
    def setUp(self):
        super().setUp();self.engine=patch.object(companion,'CHARACTER',self.actor);self.engine.start()
        self.settings_patch=patch.object(companion,'settings',return_value=dict(companion.DEFAULTS));self.settings_patch.start()
    def tearDown(self):self.settings_patch.stop();self.engine.stop();super().tearDown()
    def test_chat_uses_current_context_and_ignores_model_actions(self):
        self.actor.update_memory(dict(action='add',text='I like quiet company.',revision=0))
        with patch.object(companion,'ask_model',return_value=dict(reply='Nice to be here.',model_seconds=1,actions=['drive'],memories=['invented'])) as ask:
            result=companion.chat({'text':'I would like quiet company'},None,lambda:{'motion_enabled':False,'mapping':'halted'})
        prompt=ask.call_args[0][0]['messages'][0]['content']
        self.assertNotIn('battery is dead awaiting replacement',prompt);self.assertIn('"mapping": "halted"',prompt)
        self.assertIn('I like quiet company.',prompt);self.assertNotIn('actions',result)
        self.assertEqual(len(self.actor.memories()['items']),1);self.assertFalse(result['motion_enabled'])

    def test_chat_prompt_receives_f3_sensor_facts(self):
        context={'sensor_facts':{'fresh':True,'magnetometer_available':True,
            'barometer_available':True,'heading':'unavailable_as_calibrated_robot_heading'},
            'motion_enabled':False,'navigation_enabled':False}
        with patch.object(companion,'ask_model',return_value=dict(reply='The board telemetry is present.')) as ask:
            companion.chat({'text':'What do your sensors say?'},None,lambda:context)
        prompt=ask.call_args[0][0]['messages'][0]['content']
        self.assertIn('sensor_facts',prompt);self.assertIn('unavailable_as_calibrated_robot_heading',prompt)
    def test_no_unrequested_images_or_unknown_client_context(self):
        with patch.object(companion,'ask_model',return_value=dict(reply='Hello.')) as ask:
            companion.chat({'text':'Hello'},b'jpeg')
            self.assertNotIn('images',ask.call_args[0][0]['messages'][-1])
            with self.assertRaises(ValueError):companion.chat({'text':'Hello','context':{'motion_enabled':True}},None)
            with self.assertRaises(ValueError):companion.chat({'text':'Look','vision':True},None)
    def test_model_failure_releases_gate_and_records_uncertainty(self):
        with patch.object(companion,'ask_model',side_effect=OSError('offline')):
            with self.assertRaises(OSError):companion.chat({'text':'Hello'},None)
        self.assertFalse(companion.GATE.locked());self.assertEqual(self.actor.status()['mood'],'uncertain')
    def test_factual_reply_does_not_claim_to_have_processed_image(self):
        with patch.object(companion,'ask_model') as ask:
            result=companion.chat({'text':'Can you drive over to me?','vision':True},b'jpeg')
        ask.assert_not_called();self.assertFalse(result['vision_used'])
        self.assertEqual(self.actor.status()['last_shared']['kind'],'replied')
    def test_guarded_reply_still_discloses_image_processing(self):
        with patch.object(companion,'ask_model',return_value=dict(reply="I've saved that.")) as ask:
            result=companion.chat({'text':'What do you notice?','vision':True},b'jpeg')
        self.assertIn('images',ask.call_args[0][0]['messages'][-1]);self.assertTrue(result['vision_used'])
        self.assertEqual(result['response_source'],'memory_confirmation_guard')
        self.assertEqual(self.actor.status()['last_shared']['kind'],'look')
    def test_quiet_during_inference_wins(self):
        def respond(payload): self.actor.event('settle');return {'reply':'Of course.'}
        with patch.object(companion,'ask_model',side_effect=respond):companion.chat({'text':'Hello'},None)
        self.assertEqual(self.actor.status()['last_shared']['kind'],'settle')
    def test_public_events_do_not_accept_hardware_commands(self):
        for value in ('drive','look',[],None):
            with self.assertRaises(ValueError):companion.character_event({'event':value})

if __name__=='__main__': unittest.main()
