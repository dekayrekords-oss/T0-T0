const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const source=fs.readFileSync(process.argv[2],'utf8');
const elements=new Map();
function el(id) {
  if(!elements.has(id)) elements.set(id,{value:'',checked:false,disabled:false,textContent:'',handlers:{},scrollIntoView(options){this.scrolled=options;},addEventListener(t,c){this.handlers[t]=c;}});
  return elements.get(id);
}
const calls=[],events={},replies=[];
let state={provider:'jetson',profiles:{openrouter:{model:'openrouter/free',key_saved:false,allow_paid:false},openai:{model:'gpt-5.4-mini',key_saved:false,allow_paid:false}}};
const context={document:{getElementById:el},window:{location:{hash:'#conversation-api-settings'},addEventListener:(t,c)=>events[t]=c},
  fetch:async(url,options)=>{
    calls.push({url,options,routerAtSend:el('conversation-api-key').value,openaiAtSend:el('conversation-openai-api-key').value});
    const next=replies.shift();if(next instanceof Error) throw next;return{ok:!next?.error,json:async()=>next||structuredClone(state)};
  },AbortController,setTimeout,clearTimeout};
vm.runInNewContext(source,context);
const tick=()=>new Promise(r=>setImmediate(r));
const submit=id=>el(id).handlers.submit({preventDefault(){}});
(async()=>{
  await tick();
  assert.equal(el('conversation-api-settings').open,true);
  el('conversation-api-settings').open=false;
  el('conversation-settings-link').handlers.click();
  assert.equal(el('conversation-api-settings').open,true);
  assert.equal(el('conversation-api-settings').scrolled.block,'start');
  assert.equal(el('conversation-openai-save').disabled,false);
  assert.match(el('conversation-api-status').textContent,/local Jetson/);
  el('conversation-api-key').value='router-ui-synthetic-key';
  el('conversation-openai-api-key').value='openai-ui-synthetic-key';
  el('conversation-openai-allow-paid').checked=true;
  state.provider='openai';state.profiles.openai.key_saved=true;state.profiles.openai.allow_paid=true;state.test_seconds=.123;
  submit('conversation-openai-form');await tick();
  let body=JSON.parse(calls.at(-1).options.body);
  assert.equal(body.provider,'openai');assert.equal(body.api_key,'openai-ui-synthetic-key');assert.equal(body.allow_paid,true);
  assert.equal(calls.at(-1).openaiAtSend,'openai-ui-synthetic-key');assert.equal(el('conversation-openai-api-key').value,'');
  assert.equal(el('conversation-api-key').value,'router-ui-synthetic-key');
  assert(!calls.at(-1).options.body.includes('router-ui-synthetic-key'));
  assert.match(el('conversation-api-status').textContent,/OpenAI enabled/);
  assert.match(el('conversation-api-status').textContent,/0.12 seconds/);
  submit('conversation-openai-form');await tick();
  assert(!('api_key' in JSON.parse(calls.at(-1).options.body)));
  state.provider='openrouter';state.profiles.openrouter.key_saved=true;
  submit('conversation-api-form');await tick();
  body=JSON.parse(calls.at(-1).options.body);
  assert.equal(body.provider,'openrouter');assert.equal(body.api_key,'router-ui-synthetic-key');assert.equal(body.allow_paid,false);
  assert.equal(el('conversation-api-key').value,'');
  assert.match(el('conversation-openai-key-note').textContent,/key is saved/);
  replies.push({...structuredClone(state),saved:true,tested:false,saved_provider:'openai',test_error:'OpenAI rejected the key'});
  el('conversation-openai-api-key').value='failed-synthetic-key';
  submit('conversation-openai-form');await tick();
  assert.equal(el('conversation-openai-api-key').value,'');
  assert.match(el('conversation-api-status').textContent,/OpenAI rejected/);
  assert.match(el('conversation-api-status').textContent,/key is still saved/);
  el('conversation-openai-api-key').value='saved-without-testing';
  replies.push({...structuredClone(state),saved:true,tested:false,saved_provider:'openai'});
  el('conversation-openai-store').handlers.click();await tick();
  assert.equal(JSON.parse(calls.at(-1).options.body).action,'store');
  assert.equal(JSON.parse(calls.at(-1).options.body).provider,'openai');
  assert.match(el('conversation-api-status').textContent,/OpenAI key saved/);
  el('conversation-store').handlers.click();await tick();
  assert.equal(JSON.parse(calls.at(-1).options.body).action,'store');
  assert.equal(JSON.parse(calls.at(-1).options.body).provider,'openrouter');
  for (const provider of ['openai','openrouter']) {
    const keyId=provider==='openai'?'conversation-openai-api-key':'conversation-api-key';
    const storeId=provider==='openai'?'conversation-openai-store':'conversation-store';
    el(keyId).value='unsaved-retry-key';
    for (const error of [new TypeError('Failed to fetch'),Object.assign(new Error('timeout'),{name:'AbortError'}),{error:'Invalid conversation settings'}]) {
      replies.push(error);el(storeId).handlers.click();await tick();
      assert.equal(el(keyId).value,'unsaved-retry-key');
      assert.equal(el(storeId).disabled,false);
    }
    el(storeId).handlers.click();await tick();
    assert.equal(JSON.parse(calls.at(-1).options.body).api_key,'unsaved-retry-key');
    assert.equal(el(keyId).value,'');
  }
  el('conversation-openai-remove').handlers.click();await tick();
  assert.deepEqual(JSON.parse(calls.at(-1).options.body),{action:'remove',provider:'openai'});
  el('conversation-remove').handlers.click();await tick();
  assert.deepEqual(JSON.parse(calls.at(-1).options.body),{action:'remove',provider:'openrouter'});
  el('conversation-local').handlers.click();await tick();
  assert.deepEqual(JSON.parse(calls.at(-1).options.body),{action:'local'});
  el('conversation-api-key').value='unsaved1';el('conversation-openai-api-key').value='unsaved2';events.pagehide();
  assert.equal(el('conversation-api-key').value,'');assert.equal(el('conversation-openai-api-key').value,'');
  assert.equal(calls.at(-1).options.headers['X-Toto-Request'],'1');
  console.log('PASS: independent provider keys/forms, no cross-key sending, blank reuse, errors, local mode and removal.');
})().catch(error=>{console.error(error);process.exitCode=1;});
