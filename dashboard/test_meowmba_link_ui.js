'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {validStatus, MeowmbaLink} = require('./meowmba-link.js');
const status = () => ({schema:1, active:true, motion_enabled:false, lease_ms:900000,
  capabilities:{camera:true,imu:true,vision:true}, received:{imu:{seq:1,age_ms:10}}});
class Element {
  constructor() { this.open = false; this.checked = false; this.disabled = false; this.textContent = ''; this.listeners = {}; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
}
function fixture(fetcher) {
  const nodes = Object.fromEntries(['link','invite','revoke','status','code','camera','imu','vision'].map(k => ['meowmba-'+k,new Element()]));
  nodes['meowmba-link'].open = true;
  const doc = {hidden:false, defaultView:new Element(), addEventListener(){}, getElementById:id=>nodes[id]};
  return {nodes, doc, ui:new MeowmbaLink(doc,fetcher)};
}
test('status rejects unsafe, stale and invalid records', () => {
  assert.equal(validStatus(status()), true);
  for (const v of [{...status(),motion_enabled:true}, {...status(),lease_ms:900001}, {...status(),received:{drive:{seq:1,age_ms:0}}},
    {...status(),received:{imu:{seq:0,age_ms:0}}}, {...status(),received:{imu:{seq:1,age_ms:2000}}}]) assert.equal(validStatus(v),false);
});
test('owner invitation sends exact opt-ins and displays bounded code', async () => {
  let request;
  const {ui,nodes} = fixture(async(path,options) => {
    request={path,options};
    return {ok:true,json:async()=>({schema:1,motion_enabled:false,invitation_ms:60000,lease_ms:900000,code:'C'.repeat(32)})};
  });
  try {
    nodes['meowmba-vision'].checked=true;
    await ui.call('invite',{capabilities:{camera:false,imu:false,vision:true}});
    assert.equal(request.path,'/api/meowmba/owner/invite');
    assert.equal(request.options.credentials,'same-origin');
    assert.equal(request.options.redirect,'error');
    assert.equal(nodes['meowmba-code'].textContent,'C'.repeat(32));
  } finally { ui.pause(); }
});
test('hidden panel cancels pending request and ignores a late code', async () => {
  let resolve, aborted=false;
  const {ui,doc,nodes}=fixture((_,options)=>new Promise(r=>{resolve=r;options.signal.addEventListener('abort',()=>{aborted=true;});}));
  const pending=ui.call('invite',{});
  doc.hidden=true;ui.visibility();
  resolve({ok:true,json:async()=>({schema:1,motion_enabled:false,invitation_ms:60000,lease_ms:900000,code:'C'.repeat(32)})});
  await pending;
  assert.equal(aborted,true);assert.equal(nodes['meowmba-code'].textContent,'');
});
test('disabled receiver is explicit and does not retain previous code', async () => {
  const {ui,nodes}=fixture(async()=>({ok:false,status:404}));
  try {
    nodes['meowmba-code'].textContent='old';await ui.call('status',{});
    assert.equal(nodes['meowmba-code'].textContent,'');assert.match(nodes['meowmba-status'].textContent,/unavailable/);
  } finally { ui.pause(); }
});
