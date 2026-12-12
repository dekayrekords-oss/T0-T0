import copy
import unittest
from mapping_preflight import validate

class Tests(unittest.TestCase):
    def setUp(self):
        self.s=dict(mapping=dict(age_s=.1,result=dict(session='s',origin='o',phase='mapping')),
            odometry_preview=dict(age_s=.1,result=dict(continuous=dict(origin='o',valid_for_test=True,
                phase='idle',observation_time_s=10.))),scan=dict(age_s=.1))
    def test_valid(self):self.assertEqual(validate(self.s,10.1),('s','o'))
    def test_halted(self):
        self.s['mapping']['result']['phase']='halted'
        with self.assertRaises(RuntimeError):validate(self.s,10.1)
    def test_stationary_only_blocks_motion(self):
        self.s['odometry_preview']['result']['continuous']['stationary_only']=True
        with self.assertRaisesRegex(RuntimeError,'movement tests are blocked'):validate(self.s,10.1)
    def test_stale(self):
        with self.assertRaises(RuntimeError):validate(self.s,11.)
    def test_origin_change(self):
        with self.assertRaises(RuntimeError):validate(self.s,10.1,('s','new'))
    def test_preparing(self):
        self.s['odometry_preview']['result']['continuous']['phase']='reserved'
        self.s['mapping']['result']['phase']='paused'
        self.assertEqual(validate(self.s,10.1,('s','o'),True),('s','o'))
    def test_missing_reservation(self):
        with self.assertRaises(RuntimeError):validate(self.s,10.1,('s','o'),True)
    def test_invalid(self):
        self.s['odometry_preview']['result']['continuous']['valid_for_test']=False
        with self.assertRaises(RuntimeError):validate(self.s,10.1)
    def test_invalid_freshness_never_looks_current(self):
        for value in (None,float('nan'),float('inf'),-.01,True,'0.1'):
            for field in ('mapping','odometry_preview','scan'):
                with self.subTest(value=value,field=field):
                    state=copy.deepcopy(self.s);state[field]['age_s']=value
                    with self.assertRaises(RuntimeError):validate(state,10.1)
    def test_invalid_observation_clock_identity_and_truthy_flag(self):
        for value in (None,float('nan'),float('inf'),True,'10'):
            state=copy.deepcopy(self.s)
            state['odometry_preview']['result']['continuous']['observation_time_s']=value
            with self.subTest(value=value),self.assertRaises(RuntimeError):validate(state,10.1)
        for now in (float('nan'),float('inf'),True,None):
            with self.assertRaises(RuntimeError):validate(self.s,now)
        for change in (dict(valid_for_test='yes'),dict(origin=True)):
            state=copy.deepcopy(self.s);state['odometry_preview']['result']['continuous'].update(change)
            with self.assertRaises(RuntimeError):validate(state,10.1)
        state=copy.deepcopy(self.s);state['mapping']['result']['session']=None
        with self.assertRaises(RuntimeError):validate(state,10.1)
    def test_future_missing_or_stale_observations_fail_in_both_phases(self):
        for preparing in (False,True):
            for value in (10.101,10.59,9.599,None,float('nan'),float('inf')):
                state=copy.deepcopy(self.s)
                state['odometry_preview']['result']['continuous'].update(
                    phase='reserved' if preparing else 'idle',observation_time_s=value)
                state['mapping']['result']['phase']='paused' if preparing else 'mapping'
                with self.subTest(preparing=preparing,value=value),self.assertRaises(RuntimeError):
                    validate(state,10.1,preparing=preparing)
if __name__=='__main__':unittest.main()
