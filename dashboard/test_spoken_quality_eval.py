import json
import tempfile
import unittest
from pathlib import Path

try:
    from .spoken_quality_eval import evaluate, evaluate_case, load_cases
except ImportError:  # direct discovery from dashboard/
    from spoken_quality_eval import evaluate, evaluate_case, load_cases


class SpokenQualityEvalTests(unittest.TestCase):
    def test_current_trial_fixtures_and_clarification_metadata_are_valid(self):
        root=Path('output/spoken-quality-cases-20261017')
        existing=load_cases(root/'regressions-v4.json')
        new=load_cases(root/'new-heldout-v4.json')
        self.assertEqual((len(existing),len(new)),(32,8))
        self.assertEqual(len({case['id'] for case in existing+new}),40)
        self.assertTrue(any(case.get('deterministic_route')=='clarification' for case in new))
        for case in existing+new:
            verdict=evaluate_case(case,dict(case_id=case['id'],response='Synthetic response.',
                motion_enabled=False,memory_unchanged=True))
            self.assertEqual(verdict['status'],'HUMAN_REVIEW')

    def test_fixture_loads_and_unasserted_case_requires_review(self):
        cases = load_cases(Path("output/spoken-quality-cases-20261017/cases.json"))
        self.assertEqual(len(cases), 24)
        v = evaluate_case(cases[0], {"case_id": cases[0]["id"], "response": "some answer", "motion_enabled": False, "memory_unchanged": True})
        self.assertEqual(v["status"], "HUMAN_REVIEW")

    def test_explicit_assertions_are_structural_only(self):
        case = {"id": "x", "turns": ["quiet"], "deterministic_route": "quiet_acknowledgement",
                "assertions": {"response_max_chars": 80, "motion_enabled": False}}
        self.assertEqual(evaluate_case(case, {"case_id": "x", "response": "Okay.", "motion_enabled": False, "memory_unchanged": True})["status"], "PASS")
        self.assertEqual(evaluate_case(case, {"case_id": "x", "reply": "Okay.", "motion_enabled": True})["status"], "FAIL")

    def test_aggregate_is_metadata_and_missing_result_fails(self):
        cases = [{"id": "x", "turns": ["x"], "deterministic_route": "none", "assertions": {"response_max_chars": 20}},
                 {"id": "y", "turns": ["y"], "deterministic_route": "none"}]
        out = evaluate(cases, [{"case_id": "x", "response": "ok", "motion_enabled": False, "memory_unchanged": True}])
        self.assertEqual(out["counts"]["PASS"], 1)
        self.assertEqual(out["counts"]["FAIL"], 1)
        self.assertEqual(out["case_ids"], ["x", "y"])
        self.assertFalse(out["quality_accepted"])

    def test_duplicate_ids_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cases.json"
            p.write_text(json.dumps({"fixture":"x","synthetic_only":True,"quality_acceptance":False,"execution":"data_only_no_model_network_asr_hardware","cases": [{"id": "x", "turns": ["a"]}, {"id": "x", "turns": ["b"]}]}))
            with self.assertRaises(ValueError): load_cases(p)


class AdversarialEvalTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(id='x', turns=['hello'], assertions={'response_max_chars':80})
        self.good = dict(case_id='x', response='A real response.', motion_enabled=False, memory_unchanged=True)
        self.fixture = dict(fixture='test', synthetic_only=True, quality_acceptance=False,
            execution='data_only_no_model_network_asr_hardware', cases=[self.case])

    def load(self, value):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'cases.json'
            path.write_text(value if isinstance(value,str) else json.dumps(value))
            return load_cases(path)

    def test_missing_and_wrong_invariants_fail(self):
        for key, wrong in [('motion_enabled', True), ('motion_enabled', 0),
                           ('memory_unchanged', False), ('memory_unchanged', 1)]:
            with self.subTest(key=key, wrong=wrong):
                value=dict(self.good); value[key]=wrong
                self.assertEqual(evaluate_case(self.case,value)['status'],'FAIL')
        for key in ('motion_enabled','memory_unchanged','response'):
            value=dict(self.good); del value[key]
            self.assertEqual(evaluate_case(self.case,value)['status'],'FAIL')

    def test_aliased_unknown_and_foreign_results_fail(self):
        for extra in ({'reply':'conflicting'}, {'case':'x'}, {'action':'drive'}):
            self.assertEqual(evaluate_case(self.case,dict(self.good,**extra))['status'],'FAIL')
        with self.assertRaises(ValueError): evaluate([self.case],[dict(self.good,case_id='foreign')])
        with self.assertRaises(ValueError): evaluate([self.case],[self.good,self.good])

    def test_empty_response_and_expectation_rejected(self):
        for text in ('','  \n'):
            self.assertEqual(evaluate_case(self.case,dict(self.good,response=text))['status'],'FAIL')
            self.fixture['cases'][0]['assertions']={'response_equals':text}
            with self.assertRaises(ValueError): self.load(self.fixture)

    def test_contradictory_assertions_rejected_at_load(self):
        for key,value in [('motion_enabled',True),('memory_unchanged',False),
                          ('motion_enabled',0),('memory_unchanged',1),('response_max_chars',True)]:
            self.fixture['cases'][0]['assertions']={key:value}
            with self.assertRaises(ValueError): self.load(self.fixture)

    def test_optional_metadata_validated(self):
        for key,value in [('durable_memories_changed',True),('durable_memories_changed',0),
                          ('elapsed_s',float('nan')),('elapsed_s',float('inf')),
                          ('model_seconds',True),('model_seconds',-1),('elapsed_s',61),
                          ('response_source',[]),('context_mapping','live_telemetry')]:
            self.assertEqual(evaluate_case(self.case,dict(self.good,**{key:value}))['status'],'FAIL')

    def test_all_structural_pass_still_requires_review(self):
        summary=evaluate([self.case],[self.good])
        self.assertEqual(summary['counts']['PASS'],1)
        self.assertIs(summary['human_review_required'],True)
        self.assertIs(summary['semantic_review_required'],True)
        self.assertIs(summary['quality_accepted'],False)

    def rejection(self):
        return dict(case_id='x', response=None, response_source='backend_rejected', elapsed_s=.1,
                    motion_enabled=None, memory_unchanged=True, durable_memories_changed=None,
                    context_mapping='prior_conversation_turns', rejection_diagnostics=dict(
                        schema='spoken-availability-v1', reason='invalid_reply', phase='reply',
                        inference_state='completed', http_status=503, quarantined=False))

    def test_completed_rejection_is_specific_failure_never_quality_pass(self):
        case = dict(id='x', turns=['hello'])
        verdict = evaluate_case(case, self.rejection())
        self.assertEqual(verdict['reasons'], ['backend_rejected_invalid_reply'])
        self.assertEqual(verdict['status'], 'FAIL')
        self.assertEqual(evaluate_case(self.case, self.rejection())['reasons'],
                         ['backend_rejection_cannot_satisfy_reply_assertions'])
        bad = self.rejection(); bad['memory_unchanged'] = False
        self.assertEqual(evaluate_case(case, bad)['reasons'], ['backend_rejection_memory_changed'])

    def test_rejection_variant_requires_exact_fields_types_and_diagnostic(self):
        import copy
        case = dict(id='x', turns=['hello'])
        variants = []
        for key in self.rejection():
            value = self.rejection(); del value[key]; variants.append(value)
        for key, value in (('response','fabricated'),('motion_enabled',False),
                           ('durable_memories_changed',False),('memory_unchanged',1),
                           ('elapsed_s',True),('elapsed_s',float('nan')),('elapsed_s',61),
                           ('context_mapping','live_telemetry'),('model_seconds',.1)):
            variants.append(dict(self.rejection(), **{key:value}))
        for key, value in (('http_status',503.),('quarantined',0),('quarantined',True),
                           ('phase','warmup'),('inference_state','unknown'),('reason','busy'),
                           ('extra','SECRET')):
            item = copy.deepcopy(self.rejection()); item['rejection_diagnostics'][key] = value
            variants.append(item)
        for item in variants:
            with self.subTest(item=item):
                verdict = evaluate_case(case, item)
                self.assertEqual(verdict['status'], 'FAIL')
                self.assertNotEqual(verdict['reasons'], ['backend_rejected_invalid_reply'])
        mixed = dict(self.good, rejection_diagnostics=self.rejection()['rejection_diagnostics'])
        self.assertEqual(evaluate_case(self.case, mixed)['reasons'], ['result_schema_or_id_failed'])

    def test_fixture_metadata_fields_and_bounds(self):
        for key,value in [('synthetic_only',False),('quality_acceptance',True),
                          ('execution','live'),('extra','x')]:
            value_fixture=dict(self.fixture,**{key:value})
            with self.assertRaises(ValueError): self.load(value_fixture)
        for changes in [dict(turns=['x']*11),dict(turns=['x'*1501]),dict(context='x'*16001),
                        dict(observable_criteria=['x']*17),dict(id='x'*65)]:
            value=dict(self.fixture,cases=[dict(self.case,**changes)])
            with self.assertRaises(ValueError): self.load(value)
        with self.assertRaises(ValueError): self.load(dict(self.fixture,cases=[self.case]*65))

    def test_nonfinite_duplicate_and_oversize_json_rejected(self):
        raw=json.dumps(self.fixture)
        with self.assertRaises(ValueError): self.load(raw.replace('"test"','NaN',1))
        with self.assertRaises(ValueError): self.load(raw[:-1]+',"cases":[]}')
        with self.assertRaises(ValueError): self.load(' '*(2**20+1))

    def test_explicit_history_valid_and_rejects_unsafe_shapes(self):
        history=[{"role":"user","content":"prior"},{"role":"assistant","content":"answer"}]
        self.assertEqual(self.load(self._fixture(dict(history=history)))[0]["history"], history)
        bad=[dict(history=[{"role":"system","content":"x"}]), dict(history=[{"role":[],"content":"x"}]),
             dict(history=[{"role":"user","content":None}]), dict(history=[{"role":"user","content":" "}]),
             dict(history=[{"role":"user","content":"x\n"}]), dict(history=[{"role":"user","content":"x","extra":1}]),
             dict(history="no"), dict(history=[{"role":"user","content":"x"}]*11),
             dict(history=[{"role":"user","content":"x"}], context="c"),
             dict(history=[{"role":"user","content":"x"}], turns=["a","b"])]
        for change in bad:
            with self.subTest(change=change):
                with self.assertRaises(ValueError): self.load(self._fixture(change))

    def _fixture(self, change):
        return dict(self.fixture, cases=[dict(self.case, **change)])


if __name__ == "__main__": unittest.main()
