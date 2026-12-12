/* Node built-in regression tests for manual_drive.js (no browser/dependencies). */
const assert = require('assert');
const { mountManualPad } = require('./manual_drive.js');

class Element {
  constructor(tag='div', attrs={}) { this.tagName=tag; this.attrs=attrs; this.disabled=false; this.textContent=''; this.children=[]; this.listeners={}; }
  appendChild(x){this.children.push(x);}
  replaceChildren(...x){this.children=x;}
  addEventListener(n, f){this.listeners[n]=f;}
  click(){return this.listeners.click?.();}
}
function fixture(fetch) {
  const badge=new Element(), status=new Element(), blockers=new Element(), stop=new Element('button');
  const dirs=[new Element('button',{'data-manual-direction':'forward'}),new Element('button',{'data-manual-direction':'left'})];
  const doc={hidden:false,getElementById:id=>({ 'manual-badge':badge,'manual-status':status,'manual-blockers':blockers,'manual-stop':stop}[id]),querySelectorAll:()=>dirs,createElement:()=>new Element(),addEventListener(){}};
  const win={fetch,AbortSignal:{timeout:()=>undefined},addEventListener(){},setInterval(){}};
  return {doc,win,badge,status,blockers,stop,dirs};
}
const ok = data => ({ok:true,status:200,json:async()=>data});
const statusData = {physical_output_enabled:false,hardware_stop_available:false,phase:'locked',blockers:['commissioning required'],software_stop_supported:true,reason:'not commissioned'};

async function main(){
  const flush=()=>new Promise(r=>setImmediate(r));
  let calls=[]; let ui=fixture(async(...args)=>{calls.push(args);return ok(statusData);});
  mountManualPad(ui.doc,ui.win); await flush();
  assert(ui.dirs.every(x=>x.disabled), 'directions stay disabled'); assert.strictEqual(ui.stop.disabled,false);
  calls=[]; ui.stop.click(); await flush();
  assert.strictEqual(calls[0][0],'/api/manual/stop'); assert.deepStrictEqual(calls[0][1].method,'POST'); assert.strictEqual(calls[0][1].body,'{}'); assert.strictEqual(calls[0][1].headers['X-Toto-Request'],'1');
  const accepted=fixture(async()=>({ok:true,status:202,json:async()=>({stop_request_accepted:true,physical_stop_confirmed:false})})); mountManualPad(accepted.doc,accepted.win); await flush(); accepted.stop.click(); await flush(); assert(accepted.status.textContent.includes('does not confirm'));
  const fail=fixture(async()=>({ok:false,status:503,json:async()=>({})})); mountManualPad(fail.doc,fail.win); await flush(); assert(fail.status.textContent.includes('unknown')); assert(fail.dirs.every(x=>x.disabled));
  const bad=fixture(async()=>ok({...statusData,physical_output_enabled:true})); mountManualPad(bad.doc,bad.win); await flush(); assert(bad.dirs.every(x=>x.disabled));
  console.log('manual UI tests passed');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
