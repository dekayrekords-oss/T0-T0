import copy
import json
import unittest
from obstacle_evidence import assess_sensor_payloads

RIGHT, LEFT = 'E66554A14B174023', 'E66554A14B623A23'
IDENTITIES = {'robot_right': RIGHT, 'robot_left': LEFT}
MISSING = object()

def snapshot():
    return dict(scan=dict(ranges=[1.]*60, angle_min=-3., angle_increment=.1, age_s=.1),
                tof=[dict(board=b, usb_serial=s, observed_mount_label=l,
                          fresh=True, connected=True, location_identified=True,
                          age_s=.1, grid_mm=[[d]*8 for _ in range(8)],
                          navigation_enabled=False, orientation_verified=False)
                     for b,s,l,d in [('1',RIGHT,'robot_right',500),('2',LEFT,'robot_left',600)]])

class EvidenceTests(unittest.TestCase):
    def assess(self, state=MISSING, **kw):
        options = dict(expected_boot='boot', expected_tof_identities=IDENTITIES)
        options.update(kw)
        r = assess_sensor_payloads(snapshot() if state is MISSING else state, **options)
        for k in ('motion_authorized','navigation_valid','geometry_usable'):
            self.assertIs(r[k], False)
        json.dumps(r, allow_nan=False)
        return r

    def test_real_nested_shape_and_counts(self):
        r=self.assess()
        self.assertTrue(r['sensor_payloads_valid'])
        self.assertEqual(r['tof']['known_cells'],128)
        self.assertEqual(r['tof']['unknown_cells'],0)
        self.assertEqual(r['tof']['minimum_distance_mm_by_board'],{'1':500,'2':600})
        self.assertFalse(r['source_boot_binding_verified'])
        self.assertNotIn('robot_left',r['scan'])

    def test_no_input_mutation(self):
        s=snapshot(); before=copy.deepcopy(s)
        self.assess(s)
        self.assertEqual(s,before)

    def test_missing_malformed_state(self):
        for v in (None,{},[],1,'state'):
            with self.subTest(value=v):
                self.assertFalse(self.assess(v)['sensor_payloads_valid'])

    def test_unknown_not_free_and_near_distinct(self):
        s=snapshot(); s['scan']['ranges']=[None]*59+[.3]
        s['tof'][0]['grid_mm']=[[None]*8 for _ in range(8)]
        r=self.assess(s)
        self.assertEqual(r['scan']['threshold_near_count'],1)
        self.assertEqual(r['scan']['unknown_rays'],59)
        self.assertEqual(r['tof']['unknown_cells'],64)
        self.assertEqual(r['tof']['usable_fraction'],.5)
        self.assertFalse(r['scan']['complete_observed_coverage'])

    def test_invalid_scan_metadata_ranges(self):
        for k,v in [('age_s',-.1),('age_s',.5),('age_s',True),
                    ('age_s',float('nan')),('angle_min',float('inf')),
                    ('angle_increment',0),('angle_increment',True),
                    ('angle_increment',1),('angle_min',10**1000),
                    ('ranges',[1.]*49),('ranges',[1.]*10001)]:
            with self.subTest(field=k):
                s=snapshot(); s['scan'][k]=v
                self.assertFalse(self.assess(s)['scan']['valid'])
        for v in (False,0,-1,float('nan'),float('inf'),{},10**1000):
            s=snapshot(); s['scan']['ranges'][0]=v
            r=self.assess(s); self.assertFalse(r['scan']['valid'])
            self.assertIsNone(r['scan']['minimum_distance_m'])

    def test_invalid_tof_fields_and_cells(self):
        for k,v in [('board',[]),('usb_serial',{}),('board','2'),
                    ('observed_mount_label','robot_left'),('fresh',1),
                    ('connected',False),('location_identified',False),
                    ('age_s',-1),('age_s',1.),('age_s',True),
                    ('orientation_verified',1),('navigation_enabled','false'),
                    ('grid_mm',[500]*64),('grid_mm',[[500]*7]*8)]:
            with self.subTest(field=k):
                s=snapshot(); s['tof'][0][k]=v
                self.assertFalse(self.assess(s)['tof']['valid'])
        for v in (False,19,3501,float('nan'),{},[]):
            s=snapshot(); s['tof'][0]['grid_mm'][0][0]=v
            self.assertFalse(self.assess(s)['tof']['valid'])

    def test_duplicate_missing_unexpected_boards(self):
        for entries in ([],[None,None],[snapshot()['tof'][0]]*2,
                        snapshot()['tof']+[None],[snapshot()['tof'][0]]):
            s=snapshot(); s['tof']=entries
            self.assertFalse(self.assess(s)['tof']['valid'])

    def test_limits_and_identity_contract(self):
        for kw in (dict(scan_max_age=True),dict(scan_max_age=1),
                   dict(tof_max_age=float('nan')),dict(tof_max_age=[]),
                   dict(expected_tof_identities={}),
                   dict(expected_tof_identities={'robot_right':RIGHT,'robot_left':RIGHT}),
                   dict(expected_tof_identities={'robot_right':[],'robot_left':LEFT})):
            with self.subTest(keys=list(kw)):
                self.assertFalse(self.assess(**kw)['sensor_payloads_valid'])
        self.assertIn('Expected boot evidence unavailable',self.assess(expected_boot=None)['reasons'])

if __name__ == '__main__': unittest.main()
