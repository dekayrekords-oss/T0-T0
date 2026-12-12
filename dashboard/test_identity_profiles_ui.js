const fs = require('node:fs'), vm = require('node:vm');
const test = require('node:test'), assert = require('node:assert/strict');
const source = fs.readFileSync(__dirname + '/identity-profiles.js', 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
const profile = (extra = {}) => ({id:'a'.repeat(32), name:'Mochi', kind:'cat', role:'household_pet',
  description:'White/grey cat', approval:'owner_explicit', recognition_enrolled:false, ...extra});
const snapshot = (profiles = [], revision = 0) => ({version:1, revision, profiles,
  recognition_available:false, current_speaker_identity:'unknown', profile_is_presence_evidence:false});
async function fixture(initial = snapshot()) {
  const elements = new Map(), calls = [], replies = [{status:200, data:initial}];
  function element() {
    return {value:'', checked:false, disabled:false, textContent:'', children:[],
      append(...children) {this.children.push(...children);}, replaceChildren(...children) {this.children = children;},
      querySelectorAll(tag) {return this.children.flatMap(child => [
        ...(child.tag === tag ? [child] : []), ...child.querySelectorAll(tag)]);}, focus() {}};
  }
  const byId = id => {if (!elements.has(id)) elements.set(id, element()); return elements.get(id);};
  byId('profile-kind').value = 'person'; byId('profile-role').value = 'visitor';
  const context = {document:{getElementById:byId, createElement(tag) {return {...element(), tag};}},
    window:{confirm:() => true}, AbortSignal:{timeout:() => undefined},
    async fetch(url, options) {
      calls.push({url, options});
      const next = replies.shift();
      if (!next) throw new Error('Unexpected duplicate request');
      if (next instanceof Error) throw next;
      return {ok:next.status === 200, status:next.status, json:async() => next.data};
    }};
  vm.runInNewContext(source, context); await tick();
  return {elements, byId, calls, replies, async submit() {
    await byId('profile-form').onsubmit({preventDefault(){}}); await tick();
  }, async reload() {await byId('profile-reload').onclick(); await tick();},
  async forget() {byId('profile-list').children[0].children[2].onclick(); await tick();}};
}
test('loading is read-only and explicitly not recognition', async() => {
  const f = await fixture(snapshot([profile()], 2));
  assert.equal(f.calls.length, 1); assert.equal(f.calls[0].options.method, undefined);
  assert.match(f.byId('profile-result').textContent, /do not identify/);
  assert.equal(f.byId('profile-save').disabled, false);
});
test('profile text is rendered as text, not HTML', async() => {
  const f = await fixture(snapshot([profile({name:'<img src=x>', description:'<script>bad()</script>'})]));
  const label = f.byId('profile-list').children[0].children[0];
  assert.match(label.textContent, /<script>/); assert.equal(label.children.length, 0);
});
test('new profile requires explicit permission', async() => {
  const f = await fixture(); f.byId('profile-name').value = 'Visitor'; await f.submit();
  assert.equal(f.calls.length, 1); assert.match(f.byId('profile-result').textContent, /Confirm permission/);
});
test('save sends exact revision, typed animal, and consent without camera data', async() => {
  const f = await fixture(snapshot([], 4));
  f.byId('profile-name').value = 'Rover'; f.byId('profile-kind').value = 'dog';
  f.byId('profile-kind').onchange(); f.byId('profile-role').value = 'visiting_pet';
  f.byId('profile-permission').checked = true;
  f.replies.push({status:200, data:snapshot([profile({name:'Rover',kind:'dog',role:'visiting_pet'})], 5)});
  await f.submit();
  assert.deepEqual(JSON.parse(f.calls[1].options.body), {action:'add', name:'Rover', description:'',
    kind:'dog', role:'visiting_pet', revision:4, consent:true});
  assert.equal(f.byId('profile-permission').checked, false);
  assert.equal(f.byId('profile-name').value, '');
});
test('editing keeps identity stable and cannot grant owner role', async() => {
  const f = await fixture(snapshot([profile()], 1));
  f.byId('profile-list').children[0].children[1].onclick();
  assert.equal(f.byId('profile-kind').disabled, true);
  f.byId('profile-name').value = 'Mochi corrected'; f.byId('profile-permission').checked = true;
  f.replies.push({status:200, data:snapshot([profile({name:'Mochi corrected'})], 2)}); await f.submit();
  const body = JSON.parse(f.calls[1].options.body);
  assert.equal(body.id, 'a'.repeat(32)); assert.equal(body.action, 'edit');
  assert.equal(Object.hasOwn(body, 'role'), false);
});
test('409 retains draft, requires explicit reload, never retries', async() => {
  const f = await fixture(); f.byId('profile-name').value = 'Sam'; f.byId('profile-permission').checked = true;
  f.replies.push({status:409}); await f.submit(); await f.submit();
  assert.equal(f.calls.length, 2); assert.equal(f.byId('profile-name').value, 'Sam');
  assert.equal(f.byId('profile-save').disabled, true);
  f.replies.push({status:200, data:snapshot([], 2)}); await f.reload();
  assert.equal(f.byId('profile-name').value, 'Sam'); assert.equal(f.byId('profile-save').disabled, false);
});
test('uncertain write is not replayed and records must be reloaded', async() => {
  const f = await fixture(); f.byId('profile-name').value = 'Sam'; f.byId('profile-permission').checked = true;
  f.replies.push(new Error('Connection lost')); await f.submit(); await f.submit();
  assert.equal(f.calls.length, 2); assert.equal(f.byId('profile-name').value, 'Sam');
  assert.equal(f.byId('profile-save').disabled, true); assert.equal(f.byId('profile-permission').checked, false);
});
test('forget needs permission and sends only selected identity', async() => {
  const f = await fixture(snapshot([profile()], 7)); await f.forget(); assert.equal(f.calls.length, 1);
  f.byId('profile-permission').checked = true;
  f.replies.push({status:200, data:snapshot([], 8)}); await f.forget();
  assert.deepEqual(JSON.parse(f.calls[1].options.body), {action:'forget', id:'a'.repeat(32), revision:7, consent:true});
});
test('externally forgotten edit is not silently recreated', async() => {
  const f = await fixture(snapshot([profile()], 1)); f.byId('profile-list').children[0].children[1].onclick();
  f.byId('profile-name').value = 'Unsaved correction'; f.replies.push({status:200, data:snapshot([], 2)});
  await f.reload(); assert.equal(f.byId('profile-name').value, 'Unsaved correction');
  assert.equal(f.byId('profile-save').disabled, true); assert.match(f.byId('profile-result').textContent, /removed elsewhere/);
});
test('malformed recognition-capable response remains unavailable', async() => {
  const f = await fixture({...snapshot(), recognition_available:true});
  assert.equal(f.byId('profile-save').disabled, true); assert.match(f.byId('profile-result').textContent, /unverified/);
});
