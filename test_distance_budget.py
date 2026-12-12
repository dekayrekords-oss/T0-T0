import unittest
from distance_budget import ForwardBudget

class Clock:
    def __init__(self, value=0.0): self.value = value
    def __call__(self): return self.value

def frame(counts, requested, mode=2, bump_drop=0, cliffs=None):
    return {'mode': mode, 'bump_drop': bump_drop, 'cliffs': [0,0,0,0] if cliffs is None else cliffs,
            'requested': requested, 'counts': list(counts)}

def good(t=1.0, before=(100,200), after=(150,250), delta=(50,50), elapsed=450.3):
    return {'direction':'forward', 'autonomy_enabled':False, 'passed':True, 'stop_verified':True,
            'command_sent':True, 'cancelled':False, 'error':None, 'motion_started_at_s':t,
            'before':frame(before,[0,0]), 'after':frame(after,[0,0]),
            'active_samples':[frame(after,[50,50])], 'encoder_delta_unsigned':list(delta),
            'settled_count_samples':[list(after),list(after),list(after)], 'duration_ms':500,
            'elapsed_to_stop_ms':elapsed, 'cleanup':{'zero_written':True,'power_written':True,
            'physical_power_off_confirmed':False}}

class DistanceBudgetTests(unittest.TestCase):
    def test_valid_and_duration_policy(self):
        b=ForwardBudget(monotonic=Clock()); b.consume(good()); self.assertEqual(b.pulses,1); self.assertGreater(b.estimated_m,0); self.assertEqual(b.next_duration_ms(),500)
    def test_wrap_and_derived_crosscheck(self):
        r=good(before=(65520,65520),after=(34,34)); b=ForwardBudget(monotonic=Clock()); b.consume(r); self.assertAlmostEqual(b.estimated_m,50*b.METRES_PER_TICK)
    def test_requires_schema_and_cleanup(self):
        for key in ('direction','autonomy_enabled','before','after','active_samples','settled_count_samples','cleanup'):
            r=good(); r.pop(key)
            with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock()).consume(r)
        r=good(); r['cleanup']={'zero_written':True,'power_written':False}
        with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock()).consume(r)
    def test_faults_and_mismatch_no_mutation(self):
        b=ForwardBudget(monotonic=Clock()); original=(b.estimated_m,b.pulses)
        for mutate in (lambda r:r.update(direction='backward'),lambda r:r.update(autonomy_enabled=True),lambda r:r['after'].update(mode=1),lambda r:r['active_samples'][0].update(requested=[0,0]),lambda r:r.update(encoder_delta_unsigned=[49,50]),lambda r:r.update(elapsed_to_stop_ms=float('nan')),lambda r:r.update(motion_started_at_s=-1)):
            r=good(); mutate(r)
            with self.assertRaises(ValueError): b.consume(r)
            self.assertEqual((b.estimated_m,b.pulses),original)
    def test_duplicate_nonfinite_timestamp(self):
        b=ForwardBudget(monotonic=Clock()); b.consume(good(t=2))
        for t in (2,float('inf'),float('nan')):
            with self.assertRaises(ValueError): b.consume(good(t=t))
    def test_elapsed_and_safety_rejected(self):
        for elapsed in (0,-1,float('inf'),float('nan'),501):
            with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock()).consume(good(elapsed=elapsed))
        for key in ('before','after'):
            r=good(); r[key]['cliffs'][0]=1
            with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock()).consume(r)
    def test_target_reached_returns_none(self):
        b=ForwardBudget(monotonic=Clock())
        for i in range(3): b.consume(good(t=i+1,after=(300,400),delta=(200,200)))
        b.consume(good(t=4,after=(162,262),delta=(62,62)))
        self.assertIsNone(b.next_duration_ms())
    def test_deadline_and_cap_raise_on_consume(self):
        c=Clock(); b=ForwardBudget(monotonic=c); c.value=90
        with self.assertRaises(ValueError): b.consume(good())
        c=Clock(); b=ForwardBudget(monotonic=c)
        for i in range(18): b.consume(good(t=i+1,after=(101,201),delta=(1,1)))
        with self.assertRaises(ValueError): b.consume(good(t=20,after=(101,201),delta=(1,1)))
        with self.assertRaises(ValueError): b.next_duration_ms()

    def test_clock_backward_and_nonfinite(self):
        c=Clock(5); b=ForwardBudget(monotonic=c); c.value=4
        with self.assertRaises(ValueError): b.next_duration_ms()
        for value in (True,float('nan'),float('inf'),-1):
            with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock(value))

    def test_actual_recorded_pulse_schema(self):
        import json
        from pathlib import Path
        records=Path('output/movement-2026-10-14/poweron-forward-pulse-20261015.log').read_text().splitlines()
        b=ForwardBudget(monotonic=Clock()); b.consume(json.loads(records[-1]))
        self.assertEqual(b.pulses,1)
        self.assertAlmostEqual(b.estimated_m,24*b.METRES_PER_TICK)

    def test_missing_false_cleanup_and_bad_active_flags(self):
        for field in ('zero_written','power_written'):
            for value in (None,False,1):
                r=good(); r['cleanup'][field]=value
                with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock()).consume(r)
        for field,value in (('bump_drop',1),('cliffs',[0,0,1,0]),('mode',True)):
            r=good(); r['active_samples'][0][field]=value
            with self.assertRaises(ValueError): ForwardBudget(monotonic=Clock()).consume(r)

if __name__=='__main__': unittest.main()
