const fs=require('node:fs'),vm=require('node:vm'),test=require('node:test'),assert=require('node:assert/strict');
const source=fs.readFileSync(__dirname+'/curiosity.js','utf8');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){let resolve;return{promise:new Promise(r=>{resolve=r;}),resolve:value=>resolve(value)};}
function fixture(){
  const elements=Object.fromEntries(['topics','sleeping','question','accept','dismiss','status','start','here','revoke'].map(n=>['curiosity-'+n,{value:'',checked:false,disabled:false,textContent:''}]));
  let now=1000,quiet=true,busy=false,session=null,seq=0,proposal=null,block=null,error=false;
  const calls=[],accepted=[],docEvents={},winEvents={},intervals=[];
  const document={hidden:false,getElementById:id=>elements[id],addEventListener:(name,fn)=>docEvents[name]=fn};
  const window={addEventListener:(name,fn)=>winEvents[name]=fn};
  const state=extra=>({execute:false,motion_enabled:false,session,seq,proposal,presence_fresh:true,...extra});
  async function request(path,body){
    calls.push({path,body});if(block){const wait=block;block=null;await wait.promise;}if(error)throw Error('offline');
    const action=path.split('/').pop();
    if(action==='start'){session='owned-session';seq=0;proposal=null;return state();}
    if(action==='revoke'){session=null;proposal=null;return state();}
    assert.equal(body.session,session);assert.equal(body.seq,seq+1);seq=body.seq;
    if(action==='poll'&&!proposal&&!body.quiet&&!body.sleeping){proposal={question:'What are you curious about?',token:'offer',lease_seconds:15};}
    if(action==='cancel'||body.quiet||body.sleeping)proposal=null;
    if(action==='accept'){const q=proposal?.question;proposal=null;return state({accepted_question:q});}
    if(action==='dismiss')proposal=null;
    return state();
  }
  const context={window,document,performance:{now:()=>now},setInterval:fn=>intervals.push(fn)};
  vm.createContext(context);vm.runInContext(source,context);
  const control=window.TotoCuriosity.attach({request,isQuiet:()=>quiet,isBusy:()=>busy,onAccepted:q=>accepted.push(q)});
  return{elements,calls,accepted,control,document,docEvents,winEvents,setQuiet:q=>{quiet=q;control.changed();},
    setBusy:b=>{busy=b;control.changed();},setError:v=>error=v,setBlock:b=>block=b,
    click:name=>elements['curiosity-'+name].onclick(),advance:ms=>{now+=ms;},tick:()=>intervals.forEach(fn=>fn()),
    async start(){quiet=false;await elements['curiosity-start'].onclick();await settle();}};
}
test('load and quiet default do no network, audio, camera or model work',async()=>{
  const f=fixture();f.tick();await f.click('start');assert.equal(f.calls.length,0);assert.match(f.elements['curiosity-status'].textContent,/Quiet/);
  assert.doesNotMatch(source,/AudioContext|\.play\(|getUserMedia|voice\/|\/chat|\/event|localStorage|sessionStorage/);
});
test('explicit opt-in uses topics entered now; polling never pulses presence',async()=>{
  const f=fixture();f.elements['curiosity-topics'].value='Astronomy\nCat toys';await f.start();
  assert.deepEqual(JSON.parse(JSON.stringify(f.calls[0].body)),{consent:true,quiet:false,sleeping:false,topics:['Astronomy','Cat toys']});
  assert.equal(f.elements['curiosity-topics'].value,'');assert.equal(f.calls[1].path,'curiosity/poll');
  f.tick();await settle();assert.equal(f.calls.filter(c=>c.path==='curiosity/pulse').length,0);
});
test('accept is one explicit text question, no synthetic model call or duplicate',async()=>{
  const f=fixture();await f.start();f.click('accept');f.click('accept');await settle();
  assert.deepEqual(f.accepted,['What are you curious about?']);assert.equal(f.calls.filter(c=>c.path==='curiosity/accept').length,1);
});
test('dismiss calls bounded snooze operation; acceptance expired at exactly 15 seconds',async()=>{
  const f=fixture();await f.start();f.advance(15000);f.click('accept');await settle();assert.equal(f.accepted.length,0);
  assert.equal(f.calls.filter(c=>c.path==='curiosity/accept').length,0);
  const g=fixture();await g.start();g.click('dismiss');await settle();assert.equal(g.calls.at(-1).path,'curiosity/dismiss');
});
test('quiet and sleep revoke the local offer and send cancellation',async()=>{
  const f=fixture();await f.start();f.setQuiet(true);assert.equal(f.elements['curiosity-question'].textContent,'');await settle();
  assert.equal(f.calls.at(-1).path,'curiosity/cancel');assert.equal(f.calls.at(-1).body.quiet,true);
  f.setQuiet(false);await settle();f.elements['curiosity-sleeping'].checked=true;f.elements['curiosity-sleeping'].onchange();await settle();
  assert.equal(f.calls.at(-1).body.sleeping,true);assert.equal(f.elements['curiosity-question'].textContent,'');
});
test('a late accept cannot append after Quiet toggles twice',async()=>{
  const f=fixture();await f.start();const wait=deferred();f.setBlock(wait);f.click('accept');f.setQuiet(true);f.setQuiet(false);
  wait.resolve();await settle();await settle();assert.equal(f.accepted.length,0);assert.equal(f.calls.at(-1).path,'curiosity/cancel');
  assert.equal(f.elements['curiosity-question'].textContent,'');
});
test('late start after hidden tab or pagehide cannot restore a session',async()=>{
  for(const event of ['visibilitychange','pagehide']){
    const f=fixture();f.setQuiet(false);const wait=deferred();f.setBlock(wait);const pending=f.click('start');
    f.document.hidden=true;(event==='pagehide'?f.winEvents:f.docEvents)[event]();wait.resolve();await pending;f.tick();await settle();
    assert.equal(f.calls.length,1);assert.equal(f.elements['curiosity-question'].textContent,'');
  }
});
test('quiet changed while start in flight cancels instead of asking',async()=>{
  const f=fixture();f.setQuiet(false);const wait=deferred();f.setBlock(wait);const pending=f.click('start');f.setQuiet(true);
  wait.resolve();await pending;await settle();assert.equal(f.calls.at(-1).path,'curiosity/cancel');assert.equal(f.elements['curiosity-question'].textContent,'');
});
test('network ambiguity disables local loop without automatic retries',async()=>{
  const f=fixture();await f.start();f.setError(true);f.tick();await settle();const count=f.calls.length;f.tick();await settle();
  assert.equal(f.calls.length,count);assert.match(f.elements['curiosity-status'].textContent,/uncertain/);assert.equal(f.elements['curiosity-question'].textContent,'');
});
test('owner can explicitly revoke after losing session acknowledgement',async()=>{
  const f=fixture();await f.start();f.setError(true);f.tick();await settle();f.setError(false);await f.click('revoke');
  assert.equal(f.calls.at(-1).path,'curiosity/revoke');assert.equal(f.calls.at(-1).body.consent,false);assert.match(f.elements['curiosity-status'].textContent,/All curiosity stopped/);
});
test('manual presence pulse is rate-limited for chat but polling does not count',async()=>{
  const f=fixture();await f.start();f.control.activity();assert.equal(f.calls.filter(c=>c.path==='curiosity/pulse').length,0);
  f.advance(15000);f.control.activity();await settle();assert.equal(f.calls.at(-1).path,'curiosity/pulse');
  f.control.activity();await settle();assert.equal(f.calls.filter(c=>c.path==='curiosity/pulse').length,1);
});
test('delayed offer subtracts round trip instead of getting a new local lease',async()=>{
  const f=fixture();await f.start();const wait=deferred();f.setBlock(wait);f.tick();f.advance(16000);wait.resolve();await settle();
  assert.equal(f.elements['curiosity-question'].textContent,'');f.click('accept');await settle();assert.equal(f.accepted.length,0);
});
test('invalid topics reject locally; active session cannot start a second loop',async()=>{
  const f=fixture();f.setQuiet(false);f.elements['curiosity-topics'].value='x'.repeat(81);await f.click('start');assert.equal(f.calls.length,0);
  f.elements['curiosity-topics'].value='';await f.start();const n=f.calls.length;await f.click('start');assert.equal(f.calls.length,n);
});
