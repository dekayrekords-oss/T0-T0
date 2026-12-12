import json, unittest
from android_pairing_http import AndroidPairingHTTP
from android_expression_http import AndroidExpressionHTTP
from presentation_bridge import PresentationBridge
from reactions.catalog import all_reactions

class ExpressionTests(unittest.TestCase):
    def setUp(self):
        self.now=[1_000_000_000]; self.pair=AndroidPairingHTTP(owner_authorization=b'Basic owner',clock_ns=lambda:self.now[0])
        self.expr=AndroidExpressionHTTP(owner_authorization=b'Basic owner',pairing_api=self.pair.api,bridge=PresentationBridge(clock=lambda:self.now[0]/1e9))
    def paired(self):
        inv=self.pair.dispatch('POST','/api/android/invite','Basic owner',b'{}',secure_transport=True).data
        pre=self.pair.dispatch('POST','/api/android/present','',json.dumps({'challenge':inv['challenge']}).encode(),secure_transport=True).data
        self.now[0]+=20_000_000
        req={'exchange_id':pre['exchange_id'],'challenge':pre['challenge'],'client_times':[1_000_000_000,1_001_000_000],'camera':False,'imu':False}
        return self.pair.dispatch('POST','/api/android/complete','',json.dumps(req).encode(),secure_transport=True).data
    def call(self,path,auth,body):
        if path == '/api/android/expression-grant' and auth == 'Basic owner' and set(body) == {'epoch'}:
            snapshot=self.expr.dispatch('POST','/api/android/expression-status',auth,b'{}',secure_transport=True).data
            body=dict(body,approval_revision=snapshot['approval_revision'])
        return self.expr.dispatch('POST',path,auth,json.dumps(body).encode(),secure_transport=True)
    def raw(self, path, auth, body):
        return self.expr.dispatch('POST', path, auth, json.dumps(body).encode(), secure_transport=True)
    def publish(self, reaction_id=None):
        """Publish one real catalog envelope through the production bridge."""
        reaction_id = reaction_id or all_reactions()[0]['id']
        began = self.expr.bridge.begin({'schema':1,'source_id':'b'*32,'sequence':1})
        duration = all_reactions()[0]['duration_ms'] if reaction_id == all_reactions()[0]['id'] else next(r['duration_ms'] for r in all_reactions() if r['id'] == reaction_id)
        self.expr.bridge.commit({'schema':1,'ticket':began['ticket'],'reaction':{
            'schema':1,'catalog_revision':'toto-reactions-v1','event_token':'a'*32+':1',
            'reaction_id':reaction_id,'age_ms':0,'remaining_ms':duration,
            'expression_only':True,'motion_enabled':False}})
    def test_real_handshake_grant_begin_oneuse_and_sequence(self):
        result=self.paired(); token,epoch=result['token'],result['epoch']
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        self.assertEqual(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,200)
        self.assertIn(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,(401,409))
        self.assertEqual(self.call('/api/android/expression-latest','Bearer '+token,{'epoch':epoch,'sequence':1}).status,200)
        self.assertEqual(self.call('/api/android/expression-latest','Bearer '+token,{'epoch':epoch,'sequence':1}).status,409)

    def test_owner_status_exact_nonrenewing_and_secret_free(self):
        before = self.call('/api/android/expression-status', 'Basic owner', {})
        self.assertEqual(before.status, 200)
        self.assertEqual(set(before.data), {'schema','epoch','approval_revision','granted','begun',
                                             'lease_remaining_ms','expression_only','motion_enabled'})
        self.assertIsNone(before.data['epoch'])
        self.assertEqual(before.data['lease_remaining_ms'], 0)
        self.assertFalse(before.data['granted']); self.assertFalse(before.data['begun'])
        self.assertNotIn('token', json.dumps(before.data).lower())
        result = self.paired(); token, epoch = result['token'], result['epoch']
        self.assertEqual(self.pair.api.consent(token, epoch, owner_authenticated=True,
                                                camera=True, imu=True)['epoch'], epoch + 1)
        epoch += 1
        before_sensor = self.pair.api.status(token, epoch)
        first = self.call('/api/android/expression-status', 'Basic owner', {}).data
        self.assertEqual(first['epoch'], epoch); self.assertFalse(first['granted'])
        rev = first['approval_revision']
        self.now[0] += 250_000_000
        second = self.call('/api/android/expression-status', 'Basic owner', {}).data
        self.assertEqual(second['approval_revision'], rev)
        self.assertLess(second['lease_remaining_ms'], first['lease_remaining_ms'])
        after_sensor = self.pair.api.status(token, epoch)
        self.assertEqual((before_sensor['camera_consent'], before_sensor['imu_consent'], before_sensor['epoch']),
                         (after_sensor['camera_consent'], after_sensor['imu_consent'], after_sensor['epoch']))
        self.assertEqual(self.raw('/api/android/expression-grant', 'Basic owner',
                                  {'epoch': epoch, 'approval_revision': rev}).status, 200)
        granted = self.call('/api/android/expression-status', 'Basic owner', {}).data
        self.assertTrue(granted['granted']); self.assertFalse(granted['begun'])
        self.assertEqual(granted['approval_revision'], rev + 1)
        self.assertEqual(self.call('/api/android/expression-begin', 'Bearer '+token, {'epoch': epoch}).status, 200)
        begun = self.call('/api/android/expression-status', 'Basic owner', {}).data
        self.assertTrue(begun['granted']); self.assertTrue(begun['begun'])
        self.assertEqual(self.call('/api/android/expression-revoke', 'Basic owner', {}).status, 200)
        revoked = self.call('/api/android/expression-status', 'Basic owner', {}).data
        self.assertFalse(revoked['granted']); self.assertFalse(revoked['begun'])

    def test_owner_status_body_and_authority_rejected(self):
        for auth in ('', 'Bearer '+'A'*43):
            self.assertEqual(self.call('/api/android/expression-status', auth, {}).status, 401)
        for body in ({'epoch': 1}, {'epoch': True}, {'extra': 1}, []):
            encoded = body if isinstance(body, dict) else body
            self.assertEqual(self.raw('/api/android/expression-status', 'Basic owner', encoded).status, 400)

    def test_grant_revision_is_single_use_and_revoke_cancels_pending(self):
        result = self.paired(); token, epoch = result['token'], result['epoch']
        status = self.call('/api/android/expression-status', 'Basic owner', {}).data
        rev = status['approval_revision']
        self.assertEqual(self.raw('/api/android/expression-grant', 'Basic owner',
                                   {'epoch': epoch, 'approval_revision': rev}).status, 200)
        self.assertEqual(self.raw('/api/android/expression-grant', 'Basic owner',
                                   {'epoch': epoch, 'approval_revision': rev}).status, 409)
        self.assertEqual(self.call('/api/android/expression-revoke', 'Basic owner', {}).status, 200)
        self.assertIn(self.call('/api/android/expression-begin', 'Bearer '+token, {'epoch': epoch}).status, (401, 409))

    def test_stale_approval_rejected_after_same_epoch_lifecycle_change(self):
        result = self.paired(); epoch = result['epoch']
        rev = self.call('/api/android/expression-status', 'Basic owner', {}).data['approval_revision']
        self.assertEqual(self.call('/api/android/expression-revoke', 'Basic owner', {}).status, 200)
        self.assertEqual(self.raw('/api/android/expression-grant', 'Basic owner',
                                   {'epoch': epoch, 'approval_revision': rev}).status, 409)
    def test_revoke_does_not_change_observation_consent(self):
        result=self.paired(); token,epoch=result['token'],result['epoch']; before=self.pair.api.status(token,epoch)
        self.assertEqual(self.pair.api.consent(token, epoch, owner_authenticated=True, camera=True, imu=True)['epoch'], epoch + 1)
        epoch += 1
        before=self.pair.api.status(token,epoch)
        self.assertTrue(before['camera_consent'] and before['imu_consent'])
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        self.assertEqual(self.call('/api/android/expression-revoke','Basic owner',{}).status,200)
        after=self.pair.api.status(token,epoch)
        self.assertEqual((before['camera_consent'],before['imu_consent']),(after['camera_consent'],after['imu_consent']))

    def test_latest_returns_exact_envelope_and_source_ttl_does_not_renew(self):
        result=self.paired(); token,epoch=result['token'],result['epoch']
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        self.assertEqual(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,200)
        self.publish()
        first=self.call('/api/android/expression-latest','Bearer '+token,{'epoch':epoch,'sequence':1})
        self.assertEqual(first.status,200)
        self.assertEqual(set(first.data), {'schema','epoch','sequence','catalog_revision','reaction','source_remaining_ms','expression_only','motion_enabled'})
        self.assertEqual(set(first.data['reaction']), {'schema','catalog_revision','event_token','reaction_id','age_ms','remaining_ms','expression_only','motion_enabled'})
        self.assertNotIn(token, json.dumps(first.data)); self.assertNotIn('Basic owner', json.dumps(first.data))
        self.assertGreater(first.data['source_remaining_ms'],0)
        self.now[0] += 200_000_000
        second=self.call('/api/android/expression-latest','Bearer '+token,{'epoch':epoch,'sequence':2})
        self.assertEqual(second.status,200)
        self.assertIsNotNone(second.data['reaction'])
        self.assertLessEqual(second.data['source_remaining_ms'], first.data['source_remaining_ms']-199)
        self.now[0] += 310_000_000
        third=self.call('/api/android/expression-latest','Bearer '+token,{'epoch':epoch,'sequence':3})
        self.assertEqual(third.status,200)
        self.assertIsNone(third.data['reaction']); self.assertEqual(third.data['source_remaining_ms'],0)

    def test_consent_epoch_change_invalidates_expression_grant(self):
        result=self.paired(); token,epoch=result['token'],result['epoch']
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        changed=self.pair.api.consent(token, epoch, owner_authenticated=True, camera=True)
        self.assertEqual(changed['epoch'], epoch + 1)
        self.assertIn(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,(401,409))
    def test_authority_and_schema_rejection(self):
        for auth in ('','Bearer '+'A'*43): self.assertEqual(self.call('/api/android/expression-grant',auth,{'epoch':1}).status,401)
        self.assertEqual(self.expr.dispatch('GET','/api/android/expression-grant','Basic owner',b'{}',secure_transport=True).status,405)
        self.assertEqual(self.expr.dispatch('POST','/api/android/expression-grant','Basic owner',b'{"epoch":true}',secure_transport=True).status,400)
    def test_invite_replacement_and_disconnect_invalidate_grant(self):
        result=self.paired(); token,epoch=result['token'],result['epoch']
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        self.pair.dispatch('POST','/api/android/invite','Basic owner',b'{}',secure_transport=True)
        self.assertIn(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,(401,409))
        result=self.paired(); token,epoch=result['token'],result['epoch']
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        self.assertEqual(self.pair.dispatch('POST','/api/android/disconnect','Bearer '+token,json.dumps({'epoch':epoch}).encode(),secure_transport=True).status,200)
        self.assertIn(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,(401,409))
    def test_session_expiry_invalidates_grant(self):
        result=self.paired(); token,epoch=result['token'],result['epoch']
        self.assertEqual(self.call('/api/android/expression-grant','Basic owner',{'epoch':epoch}).status,200)
        self.now[0]+=31_000_000_000
        self.assertIn(self.call('/api/android/expression-begin','Bearer '+token,{'epoch':epoch}).status,(401,409))

if __name__=='__main__': unittest.main()
