const fs=require('node:fs'),vm=require('node:vm'),test=require('node:test'),assert=require('node:assert/strict');
const source=fs.readFileSync(__dirname+'/companion.js','utf8');
const binaryVoice=require('./binary_voice.js');
const html=fs.readFileSync(__dirname+'/index.html','utf8');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
test('main page uses Claude artwork, without replacement face geometry',()=>{
  assert.match(html,/<div id="lumen-face" class="face" role="img" aria-label="Claude’s original Toto eye animation"><\/div>/);
  assert.doesNotMatch(html,/class="(?:eyes|mouth)"|Lumen-inspired|Talk to Lumen/);
  assert.match(html,/Claude’s original body-eye artwork/);
  assert(html.indexOf('/character.css')>html.indexOf('/companion.css'));
});
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};}
function fixture({voiceReady=true,statusFails=false,restoredMode='binary',withCuriosity=false,streaming=false,finalGate=null,firstDelta='Hello, friend.'}={}){
  let now=1000,posts=[],intervals=[],spoken=0,canceled=0,audioCreated=0,audioClosed=0,tones=0,timerId=0,closeReject=false,resumeBlock=null;
  const audioContexts=[],oscillators=[],gains=[];
  const timers=new Map();
  function advance(ms){
    const target=now+ms;
    for(let i=0;i<1000;i++){
      const next=[...timers].filter(([,t])=>t.at<=target).sort((a,b)=>a[1].at-b[1].at)[0];
      if(!next){now=target;return;}
      now=next[1].at;timers.delete(next[0]);next[1].fn();
    }
    throw Error('Unbounded test timer loop');
  }
  class Element{
    constructor(){this.value='';this.textContent='';this.children=[];this.dataset={};this.events={};this.classes=new Set();
      this.classList={toggle:k=>this.classes.has(k)?this.classes.delete(k):this.classes.add(k),contains:k=>this.classes.has(k)};}
    append(...children){for(const child of children){child.parent=this;this.children.push(child);}}
    replaceChildren(...children){this.children=[];this.append(...children);}
    get firstChild(){return this.children[0];}
    remove(){this.parent.children=this.parent.children.filter(c=>c!==this);}
    setAttribute(k,v){this[k]=v;}
    addEventListener(k,v){this.events[k]=v;}
    focus(){}
  }
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  elements['voice-mode'].value=restoredMode;
  const doc=new Element();doc.hidden=false;doc.body=new Element();doc.getElementById=id=>elements[id];doc.createElement=()=>new Element();
  const played=[],revoked=[],voiceOptions=[];let audioPlayReject=false,pauseThrows=false,playBlock=null,voiceBlock=null,blobBlock=null,voiceType='audio/wav',voiceSize=100,voiceStatus=200;
  let nonce=0;
  const win=new Element();if(streaming)win.ReadableStream=ReadableStream;win.crypto={getRandomValues(a){a.fill(++nonce);return a;}};win.BinaryVoice=binaryVoice;win.Audio=class{constructor(){this.src='';this.paused=false;this.onended=null;played.push(this);}pause(){if(pauseThrows)throw Error('pause failed');this.paused=true;}load(){}play(){if(audioPlayReject)return Promise.reject(Error('blocked'));return playBlock||Promise.resolve();}};
  win.URL={createObjectURL(){return 'blob:test:'+played.length;},revokeObjectURL(url){revoked.push(url);}};
  win.AudioContext=class{
    constructor(){audioCreated++;this.state='suspended';this.currentTime=0;audioContexts.push(this);}
    async resume(){if(resumeBlock)await resumeBlock.promise;this.state='running';}
    close(){audioClosed++;this.state='closed';if(closeReject)return Promise.reject(Error('close failed'));return Promise.resolve();}
    createOscillator(){const node={frequency:{setValueAtTime(){},linearRampToValueAtTime(){}},connect(){},disconnect(){this.disconnects=(this.disconnects||0)+1;},start(){tones++;},stop(){this.stops=(this.stops||0)+1;}};oscillators.push(node);return node;}
    createGain(){const node={gain:{setValueAtTime(){},linearRampToValueAtTime(){},exponentialRampToValueAtTime(){}},connect(){},disconnect(){this.disconnects=(this.disconnects||0)+1;}};gains.push(node);return node;}
  };
  let character={mood:'calm',reason:'Calm test state',event_id:0,memory_count:0,last_shared:null,thinking:false,
    capabilities:{body:{controller:'power_down_requested',battery:{fresh:false,reported_percent:75,voltage_v:14.3}}}};
  let memories={revision:0,items:[]},failMemory=false,delayChat=null,chatResult={};
  let curiositySession=null,curiositySeq=0,curiosityProposal=null,dialogueSession=null,dialogueSeq=0;
  const sandbox={console,document:doc,window:win,URL:win.URL,performance:{now:()=>now},Date,TextEncoder,TextDecoder,AbortController,AbortSignal:{timeout:()=>null},
    setTimeout(fn,ms){const id=++timerId;timers.set(id,{fn,at:now+ms});return id;},clearTimeout(id){timers.delete(id);},
    setInterval(fn,ms){intervals.push({fn,ms});},speechSynthesis:win.speechSynthesis,
    SpeechSynthesisUtterance:class{constructor(text){this.text=text;}},
    fetch:async(url,options={})=>{
      const body=options.body?JSON.parse(options.body):null,path=url.split('/').pop();
      if(body&&path!=='session'&&path!=='session-end')posts.push({path:path==='chat-stream'?'chat':path,body});let data,status=200;
      if(url.startsWith('/api/companion/curiosity/')){
        if(path==='start'){curiositySession='owned-test-session';curiositySeq=0;}
        else if(path==='revoke'){curiositySession=null;curiosityProposal=null;}
        else{
          assert.equal(body.session,curiositySession);assert.equal(body.seq,curiositySeq+1);curiositySeq=body.seq;
          if(path==='poll')curiosityProposal={question:'What are you learning today?',token:'test-offer',lease_seconds:15};
          if(path==='cancel')curiosityProposal=null;
        }
        data={execute:false,motion_enabled:false,session:curiositySession,seq:curiositySeq,proposal:curiosityProposal,presence_fresh:true};
        if(path==='accept'){data.accepted_question=curiosityProposal.question;curiosityProposal=null;data.proposal=null;}
      }
      else if(path==='voice-status'){if(statusFails)throw Error('unavailable');data={ready:voiceReady,default_mode:'binary'};}
      else if(path==='settings')data={personality:'Warm',memory:'Existing notes',rooms:['Studio']};
      else if(path==='character')data={...character};
      else if(path==='event'){character={...character,event_id:character.event_id+1,mood:body.event==='appreciation'?'delighted':body.event==='settle'?'content':'curious'};data=character;}
      else if(path==='memories'){
        if(body&&failMemory){status=409;data={error:'Memories changed in another tab'};}
        else if(body){memories={revision:memories.revision+1,items:[{id:'a',text:body.text||'Test'}]};data=memories;}
        else data=memories;
      }else if(path==='session'){
        assert.deepEqual(body,{});dialogueSession='D'.repeat(42)+(++dialogueSeq);data={session_id:dialogueSession,storage:'ram',speaker_identity:'unknown',durable_memories_changed:false,motion_enabled:false};
      }else if(path==='session-end'){
        assert.equal(body.session_id,dialogueSession);dialogueSession=null;data={ended:true,durable_memories_changed:false};
      }else if(path==='chat-stream'){
        assert.equal(body.session_id,dialogueSession);assert.equal('history' in body,false);
        if(delayChat)await delayChat;
        data={reply:'Hello, friend.',model_seconds:1,vision_used:!!body.vision,character:{...character,event_id:character.event_id+1},...chatResult};
        const raw=[JSON.stringify({delta:firstDelta})+'\n',JSON.stringify({done:true,result:data})+'\n'];let index=0;
        return {ok:true,status:200,headers:{get:()=> 'application/x-ndjson'},body:{getReader(){return {async read(){if(index===1&&finalGate)await finalGate;if(index>=raw.length)return {done:true};return {done:false,value:new TextEncoder().encode(raw[index++])};},releaseLock(){}};}}};
      }else if(path==='chat'){
        assert.equal(body.session_id,dialogueSession);assert.equal('history' in body,false);
        if(delayChat)await delayChat;
        data={reply:'Hello, friend.',model_seconds:1,vision_used:!!body.vision,character:{...character,event_id:character.event_id+1},...chatResult};
      }else if(path==='cancel'){
        return {ok:true,status:200,json:async()=>({cancel_requested:true})};
      }else if(path==='voice'){
        voiceOptions.push(options);if(voiceBlock)await voiceBlock;
        return {ok:voiceStatus===200,status:voiceStatus,headers:{get:()=>voiceType},blob:async()=>{if(blobBlock)await blobBlock;return {size:voiceSize};}};
      }else throw Error('Unexpected endpoint '+url);
      return {ok:status===200,status,json:async()=>data,headers:{get:()=> 'application/json'}};
    }};
  vm.createContext(sandbox);
  if(withCuriosity)vm.runInContext(fs.readFileSync(__dirname+'/curiosity.js','utf8'),sandbox);
  vm.runInContext(source,sandbox);
  const setMode=mode=>{elements['voice-mode'].value=mode;elements['voice-mode'].onchange();};
  const click=id=>elements[id].onclick();
  const enableEnglish=async()=>{await settle();setMode('english');await click('quiet');};
  const holdResume=()=>{let release;resumeBlock={promise:new Promise(resolve=>{release=resolve;}),release};return release;};
  return {elements,doc,win,posts,intervals,sandbox,advance,setChatResult:value=>{chatResult=value;},setFailure:()=>{failMemory=true;},
    delay(promise){delayChat=promise;},counts:()=>({spoken,canceled,audioCreated,audioClosed,tones}),setMode,enableEnglish,holdResume,
    releaseResume(){if(resumeBlock){const block=resumeBlock;resumeBlock=null;block.release();}},setCloseReject:value=>{closeReject=value;},
    disableSpeech(){delete win.speechSynthesis;delete sandbox.speechSynthesis;},audioContexts,oscillators,gains,played,revoked,voiceOptions,setAudioPlayReject:v=>{audioPlayReject=v;},
    setVoiceBlock:v=>{voiceBlock=v;},setBlobBlock:v=>{blobBlock=v;},setPlayBlock:v=>{playBlock=v;},setPauseThrows:v=>{pauseThrows=v;},
    setVoiceResponse:({type='audio/wav',size=100,status=200})=>{voiceType=type;voiceSize=size;voiceStatus=status;},
    click,submit:id=>elements[id].onsubmit({preventDefault(){}})};
}
test('loading is read-only, quiet by default, and labels stale battery',async()=>{
  const f=fixture();await settle();assert.deepEqual(f.posts,[]);assert.equal(f.counts().audioCreated,0);
  assert.equal(f.elements['lumen-face'].dataset.mood,'calm');assert.match(f.elements['lumen-body'].textContent,/Last recorded battery/);
  assert.match(f.elements['lumen-face']['aria-label'],/Toto · Claude’s eye animation: Calm/);
  assert.match(f.elements['lumen-body'].textContent,/unconfirmed/);
});
test('real companion adapter keeps accepted curiosity as assistant context, not a fabricated command',async()=>{
  const f=fixture({withCuriosity:true});await settle();assert.deepEqual(f.posts,[]);
  await f.click('quiet');await f.click('curiosity-start');await settle();
  assert.equal(f.elements['curiosity-question'].textContent,'What are you learning today?');
  await f.click('curiosity-accept');await settle();
  assert.equal(f.posts.filter(p=>p.path==='chat'||p.path==='voice'||p.path==='event').length,0);
  assert.equal(f.elements['chat-log'].children.at(-1).textContent,'What are you learning today?');
  f.elements['chat-text'].value='I’m learning astronomy';f.submit('chat-form');await settle();await settle();
  const turn=f.posts.find(p=>p.path==='chat');
  assert.equal(turn.body.session_id,'D'.repeat(42)+'1');assert.equal('history' in turn.body,false);
  assert.equal(turn.body.text,'I’m learning astronomy');assert.equal(turn.body.vision,false);
  assert.equal(f.posts.filter(p=>p.path==='voice').length,0);
});
test('curiosity stays visually paused during English playback after the model finishes',async()=>{
  const f=fixture({withCuriosity:true});await f.enableEnglish();await f.click('curiosity-start');await settle();
  f.elements['chat-text'].value='Hello there';f.submit('chat-form');await settle();await settle();
  assert.equal(f.voiceOptions.length,1);assert.equal(f.elements['chat-send'].disabled,false);
  assert(f.played.length>0);assert.equal(f.played[0].paused,false);
  f.intervals.find(x=>x.ms===5000).fn();await settle();
  assert.equal(f.elements['curiosity-question'].textContent,'');
  assert.equal(f.elements['curiosity-accept'].disabled,true);
  await f.click('curiosity-accept');await settle();
  assert.equal(f.posts.filter(p=>p.path==='accept').length,0);
  await f.click('stop-speech');await settle();
  assert.equal(f.played[0].paused,true);
});
test('binary mode is default and does not speak text',async()=>{
  const f=fixture();await settle();await f.click('quiet');
  f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
  assert.equal(f.counts().spoken,0);assert(f.counts().tones>0);
  assert.equal(f.posts.filter(p=>p.path==='voice').length,0);
});
test('a restored English form value cannot change the Binary default',async()=>{
  const f=fixture({restoredMode:'english'});await settle();
  assert.equal(f.elements['voice-mode'].value,'binary');assert.equal(f.elements['english-voice'].disabled,false);
  await f.click('quiet');f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
  assert.equal(f.voiceOptions.length,0);assert(f.counts().tones>0);
});
for(const options of [{voiceReady:false},{statusFails:true}]){
  test(`unready or failed readiness keeps English unavailable ${JSON.stringify(options)}`,async()=>{
    const f=fixture(options);await settle();assert.equal(f.elements['english-voice'].disabled,true);
    f.setMode('english');assert.equal(f.elements['voice-mode'].value,'binary');
    assert.match(f.elements['voice-note'].textContent,/not ready/);
    await f.click('quiet');f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
    assert.equal(f.voiceOptions.length,0);assert(f.counts().tones>0);
  });
}
test('binary replies work without any speech-synthesis API',async()=>{
  const f=fixture();f.disableSpeech();await f.click('quiet');
  f.elements['chat-text'].value='beep';f.submit('chat-form');await settle();
  assert.equal(f.counts().spoken,0);assert(f.counts().tones>0);
});
test('a binary reply after Stop speaking gets a fresh local audio context',async()=>{
  const f=fixture();await f.click('quiet');f.elements['chat-text'].value='first';f.submit('chat-form');await settle();
  const before=f.counts();f.click('stop-speech');assert(f.counts().audioClosed>before.audioClosed);
  f.elements['chat-text'].value='second';f.submit('chat-form');await settle();
  assert(f.counts().audioCreated>before.audioCreated);assert(f.counts().tones>before.tones);
});
test('a stale resume after Stop speaking cannot close a newer binary context',async()=>{
  const f=fixture(),release=f.holdResume();const first=f.click('quiet');await settle();const old=f.audioContexts[0];
  f.click('stop-speech');f.click('quiet');const second=f.click('quiet');await settle();const current=f.audioContexts.at(-1);
  f.releaseResume();await Promise.all([first,second]);
  assert.equal(old.state,'closed');assert.equal(current.state,'running');assert.notEqual(old,current);
});
test('delayed audio resume cannot revive a muted or hidden page',async()=>{
  for(const action of ['quiet','hidden']){
    const f=fixture();f.holdResume();const enabling=f.click('quiet');await settle();
    if(action==='quiet')await f.click('quiet');
    else{f.doc.hidden=true;f.doc.events.visibilitychange();}
    f.releaseResume();await enabling;await settle();
    assert.equal(f.counts().tones,0);assert.equal(f.counts().spoken,0);
    assert(f.audioContexts.every(context=>context.state==='closed'));
  }
});
test('an AudioContext close rejection latches the truthful cancellation warning',async()=>{
  const f=fixture();await f.click('quiet');f.setCloseReject(true);f.click('stop-speech');await settle();
  assert.match(f.elements['voice-note'].textContent,/Could not confirm speech cancellation/);
  const tones=f.counts().tones;f.elements['chat-text'].value='next';f.submit('chat-form');await settle();
  assert.equal(f.counts().tones,tones);assert.equal(f.counts().spoken,0);
});
test('a new binary turn actively cancels scheduled prior oscillators',async()=>{
  const f=fixture();await f.click('quiet');f.elements['chat-text'].value='first';f.submit('chat-form');await settle();
  const prior=f.oscillators.filter(node=>!node.disconnects);assert(prior.length>0);
  f.elements['chat-text'].value='second';f.submit('chat-form');await settle();
  assert(prior.every(node=>node.stops>=2&&node.disconnects>0));
});
test('hidden then visible cannot revive Binary audio from a pending reply',async()=>{
  const f=fixture();await f.click('quiet');let resolve;f.delay(new Promise(r=>resolve=r));
  f.elements['chat-text'].value='pending';f.submit('chat-form');await settle();
  const tones=f.counts().tones;f.doc.hidden=true;f.doc.events.visibilitychange();
  f.doc.hidden=false;f.doc.events.visibilitychange();resolve();await settle();
  assert.equal(f.counts().tones,tones);assert.equal(f.counts().spoken,0);
  assert(f.elements['chat-log'].children.some(c=>c.textContent==='Hello, friend.'));
});
test('deferred audio resume never blocks chat or replays its finished reply',async()=>{
  const f=fixture();f.holdResume();const enabling=f.click('quiet');await settle();
  f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
  assert.equal(f.posts.filter(p=>p.path==='chat').length,1);
  assert.equal(f.elements['chat-send'].disabled,false);assert.equal(f.counts().tones,0);
  f.click('stop-speech');f.releaseResume();await enabling;await settle();
  assert.equal(f.counts().tones,0);assert.equal(f.counts().spoken,0);
});
test('expression buttons only send allowlisted character events, never motion',async()=>{
  const f=fixture();await settle();await f.click('appreciate');
  assert.equal(f.elements['lumen-face'].dataset.mood,'delighted');assert.equal(f.posts[0].path,'event');
  assert.deepEqual(f.posts[0].body,{event:'appreciation'});assert.equal(f.counts().audioCreated,0);
});
test('chat does not silently add a memory; drafting still requires explicit save',async()=>{
  const f=fixture();await settle();f.elements['chat-text'].value='I like quiet company';f.submit('chat-form');await settle();
  assert.deepEqual(f.posts.map(p=>p.path),['chat']);f.click('memory-use-last');
  assert.equal(f.elements['memory-draft'].value,'I like quiet company');assert.equal(f.posts.length,1);
  f.submit('memory-form');await settle();assert.equal(f.posts[1].path,'memories');assert.equal(f.posts[1].body.action,'add');
  assert.equal(f.elements['memory-draft'].value,'');assert.equal(f.counts().spoken,0);
});
test('memory conflicts preserve the editable draft',async()=>{
  const f=fixture();await settle();f.setFailure();f.elements['memory-draft'].value='Keep my draft';
  f.submit('memory-form');await settle();assert.equal(f.elements['memory-draft'].value,'Keep my draft');
  assert.match(f.elements['memory-result'].textContent,/another tab/);
});
test('quiet company discards a late reply and stops automatic observations',async()=>{
  const f=fixture();await settle();let resolve;f.delay(new Promise(r=>resolve=r));
  f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
  f.click('hangout');await f.click('settle');resolve();await settle();
  assert(!f.elements['chat-log'].children.some(c=>c.textContent==='Hello, friend.'));
  assert.equal(f.elements['hangout'].textContent,'Hang out · 10 min');
});
test('hidden tab does not issue automatic camera requests',async()=>{
  const f=fixture();await settle();f.doc.hidden=true;f.click('hangout');
  for(const timer of f.intervals)timer.fn();await settle();assert.equal(f.posts.length,0);
});
test('stale character data is visibly unavailable; face mode remains reversible',async()=>{
  const f=fixture();await settle();f.advance(13000);
  // The second one-second timer is the read-only renderer, not a fetch.
  f.intervals.filter(t=>t.ms===1000).at(-1).fn();assert.match(f.elements['lumen-state'].textContent,/unavailable/);
  f.click('face-mode');assert(f.doc.body.classList.contains('face-only'));f.click('face-mode');assert(!f.doc.body.classList.contains('face-only'));
  assert.equal(f.elements['face-mode'].textContent,'Animation mode');
});
test('settle stops tones and speech without a new chirp',async()=>{
  const f=fixture();await settle();await f.click('quiet');const tones=f.counts().tones;
  await f.click('settle');assert.equal(f.counts().tones,tones);assert(f.counts().audioClosed>0);
});
test('memory suggestion only drafts exact user text after explicit review and saves separately',async()=>{
  const f=fixture();await settle();const text='Please remember that I like tea.';
  f.setChatResult({memory_draft:{text,source:'explicit_user_request',requires_approval:true},
    conversation:{selected_memory_ids:[],durable_memories_changed:false}});
  f.elements['chat-text'].value=text;f.submit('chat-form');await settle();
  assert.equal(f.elements['memory-draft'].value,'');assert.equal(f.elements['memory-review'].disabled,false);
  f.click('memory-review');assert.equal(f.elements['memory-draft'].value,text);
  assert.deepEqual(f.posts.map(p=>p.path),['chat']);f.submit('memory-form');await settle();
  assert.deepEqual(f.posts.map(p=>p.path),['chat','memories']);
});
test('suggestion review preserves an existing draft and rejects inferred model text',async()=>{
  const f=fixture();await settle();const text='Remember that I like tea.';
  f.setChatResult({memory_draft:{text,source:'explicit_user_request',requires_approval:true}});
  f.elements['chat-text'].value=text;f.submit('chat-form');await settle();
  f.elements['memory-draft'].value='Unsaved edit';f.click('memory-review');
  assert.equal(f.elements['memory-draft'].value,'Unsaved edit');assert.match(f.elements['memory-result'].textContent,/existing draft/);
  f.setChatResult({memory_draft:{text:'Invented preference',source:'explicit_user_request',requires_approval:true}});
  f.elements['chat-text'].value='Hello';f.submit('chat-form');await settle();
  assert.equal(f.elements['memory-review'].disabled,true);
});
test('clear chat withdraws any pending memory suggestion',async()=>{
  const f=fixture();await settle();const text='Remember that I like tea.';
  f.setChatResult({memory_draft:{text,source:'explicit_user_request',requires_approval:true}});
  f.elements['chat-text'].value=text;f.submit('chat-form');await settle();f.click('clear-chat');f.click('memory-review');
  assert.equal(f.elements['memory-draft'].value,'');assert.equal(f.elements['memory-review'].disabled,true);
});
test('clear frees input immediately and an old finally cannot clear the next busy turn',async()=>{
  const f=fixture();await settle();let oldResolve,newResolve;
  f.delay(new Promise(r=>oldResolve=r));f.elements['chat-text'].value='old';f.submit('chat-form');await settle();
  f.click('clear-chat');assert.equal(f.elements['chat-send'].disabled,false);
  f.delay(new Promise(r=>newResolve=r));f.elements['chat-text'].value='new';f.submit('chat-form');await settle();
  assert.equal(f.posts.filter(p=>p.path==='chat').length,2);
  oldResolve();await settle();assert.equal(f.elements['chat-send'].disabled,true);
  assert(!f.elements['chat-log'].children.some(c=>c.textContent==='Hello, friend.'));
  newResolve();await settle();assert.equal(f.elements['chat-send'].disabled,false);
  assert.equal(f.elements['chat-log'].children.filter(c=>c.textContent==='Hello, friend.').length,1);
});
test('old rejected request after clearing cannot show an error or unlock new input',async()=>{
  const f=fixture();await settle();let oldReject,newResolve;
  f.delay(new Promise((_,r)=>oldReject=r));f.elements['chat-text'].value='old';f.submit('chat-form');await settle();
  f.click('clear-chat');f.delay(new Promise(r=>newResolve=r));f.elements['chat-text'].value='new';f.submit('chat-form');await settle();
  oldReject(Error('old error'));await settle();assert.equal(f.elements['chat-send'].disabled,true);
  assert(!f.elements['chat-log'].children.some(c=>c.textContent==='old error'));newResolve();await settle();
});
test('request watchdog bounds busy state even when fetch ignores browser abort',async()=>{
  const f=fixture();await settle();let resolve;
  f.delay(new Promise(r=>resolve=r));f.elements['chat-text'].value='slow';f.submit('chat-form');await settle();
  f.advance(95001);assert.equal(f.elements['chat-send'].disabled,false);
  assert(f.elements['chat-log'].children.some(c=>/timed out/.test(c.textContent)));
  resolve();await settle();assert(!f.elements['chat-log'].children.some(c=>c.textContent==='Hello, friend.'));
});
test('English requests bounded Toto WAV and plays in browser',async()=>{
  const f=fixture();await f.enableEnglish();f.elements['chat-text'].value='hello';f.submit('chat-form');for(let i=0;i<6;i++)await settle();
  assert.equal(f.posts.find(p=>p.path==='voice').body.text,'Hello, friend.');assert.equal(f.played.length,1);
});
test('English mode never requests voice while quiet or Binary',async()=>{
  const f=fixture();await settle();f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
  assert.equal(f.posts.filter(p=>p.path==='voice').length,0);
});
test('stop and hidden cancellation prevent late English playback',async()=>{
  const f=fixture(),pending=deferred();f.setVoiceBlock(pending.promise);await f.enableEnglish();
  f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();f.click('stop-speech');f.doc.hidden=true;
  pending.resolve();await settle();assert.equal(f.played.length,0);assert.equal(f.voiceOptions[0].signal.aborted,true);
});

for(const phase of ['chat','voice','blob'])for(const action of ['stop','quiet','hidden','mode']){
  test(`${action} cancels ${phase} and delayed results cannot revive English`,async()=>{
    const f=fixture(),pending=deferred();await f.enableEnglish();
    if(phase==='chat')f.delay(pending.promise);else if(phase==='voice')f.setVoiceBlock(pending.promise);else f.setBlobBlock(pending.promise);
    f.elements['chat-text'].value='pending';f.submit('chat-form');await settle();
    if(action==='stop')f.click('stop-speech');
    if(action==='quiet'){await f.click('quiet');await f.click('quiet');}
    if(action==='hidden'){f.doc.hidden=true;f.doc.events.visibilitychange();f.doc.hidden=false;f.doc.events.visibilitychange();}
    if(action==='mode'){f.setMode('binary');f.setMode('english');}
    pending.resolve();await settle();
    assert.equal(f.played.length,0);
    assert(f.elements['chat-log'].children.some(c=>c.textContent==='Hello, friend.'));
  });
}
for(const action of ['stop','quiet','hidden','mode','clear','new-turn']){
  test(`${action} stops active English, revokes URL and ignores stale callbacks`,async()=>{
    const f=fixture();await f.enableEnglish();f.elements['chat-text'].value='first';f.submit('chat-form');await settle();
    assert.equal(f.played.length,1);const old=f.played[0],ended=old.onended,error=old.onerror;
    if(action==='stop')f.click('stop-speech');
    if(action==='quiet')await f.click('quiet');
    if(action==='hidden'){f.doc.hidden=true;f.doc.events.visibilitychange();}
    if(action==='mode')f.setMode('binary');
    if(action==='clear')f.click('clear-chat');
    if(action==='new-turn'){f.elements['chat-text'].value='second';f.submit('chat-form');await settle();}
    assert(old.paused);assert.equal(old.src,'');assert(f.revoked.length>0);
    const before=f.elements['lumen-face'].className;ended();error();assert.equal(f.elements['lumen-face'].className,before);
  });
}
test('late play fulfillment cannot restart old audio or cancel newer English',async()=>{
  const f=fixture(),pending=deferred();f.setPlayBlock(pending.promise);await f.enableEnglish();
  f.elements['chat-text'].value='old';f.submit('chat-form');await settle();const old=f.played[0];
  f.click('stop-speech');f.setPlayBlock(null);f.elements['chat-text'].value='new';f.submit('chat-form');await settle();
  const current=f.played[1];pending.resolve();await settle();
  assert(old.paused);assert.equal(old.src,'');assert.equal(current.paused,false);assert(current.src.startsWith('blob:'));
});
test('play rejection cleans resources with no browser/cloud fallback',async()=>{
  const f=fixture();f.setAudioPlayReject(true);await f.enableEnglish();f.elements['chat-text'].value='hello';f.submit('chat-form');await settle();
  assert(f.played[0].paused);assert.equal(f.played[0].src,'');assert.equal(f.revoked.length,1);
  assert.match(f.elements['voice-note'].textContent,/unavailable/);assert.equal(f.counts().spoken,0);
});
test('failed pause latches truthful fault and prevents future playback',async()=>{
  const f=fixture();await f.enableEnglish();f.elements['chat-text'].value='one';f.submit('chat-form');await settle();
  f.setPauseThrows(true);f.click('stop-speech');assert.match(f.elements['voice-note'].textContent,/Could not confirm/);
  f.elements['chat-text'].value='two';f.submit('chat-form');await settle();assert.equal(f.played.length,1);
});
for(const response of [{type:'audio/wav-malicious'},{type:'application/json'},{size:0},{size:2097153},{status:503}]){
  test('invalid voice response stays text-only '+JSON.stringify(response),async()=>{
    const f=fixture();f.setVoiceResponse(response);await f.enableEnglish();f.elements['chat-text'].value='hi';f.submit('chat-form');await settle();
    assert.equal(f.played.length,0);assert.match(f.elements['voice-note'].textContent,/unavailable/);
  });
}
test('English synthesis watchdog discards fetch even if abort is ignored',async()=>{
  const f=fixture(),pending=deferred();f.setVoiceBlock(pending.promise);await f.enableEnglish();f.elements['chat-text'].value='slow';f.submit('chat-form');await settle();
  f.advance(35001);pending.resolve();await settle();assert.equal(f.played.length,0);assert(f.voiceOptions[0].signal.aborted);
});
test('English playback watchdog pauses and releases blob',async()=>{
  const f=fixture();await f.enableEnglish();f.elements['chat-text'].value='hi';f.submit('chat-form');await settle();
  f.advance(35001);assert(f.played[0].paused);assert.equal(f.revoked.length,1);
});
test('English uses bounded normalized text and same-origin protected request',async()=>{
  const f=fixture();await f.enableEnglish();f.setChatResult({reply:'Hello\n\t'+ 'x'.repeat(900)});f.elements['chat-text'].value='hi';f.submit('chat-form');await settle();
  const req=f.posts.find(p=>p.path==='voice'),options=f.voiceOptions[0];assert.equal(req.body.text.length,600);assert(!req.body.text.includes('\n'));
  assert.equal(options.credentials,'same-origin');assert.equal(options.headers['X-Toto-Request'],'1');assert.equal(options.headers['Content-Type'],'application/json');
  assert(!source.includes('speechSynthesis'));
});
test('slow valid synthesis does not consume English playback time',async()=>{
  const f=fixture(),pending=deferred();f.setVoiceBlock(pending.promise);await f.enableEnglish();f.elements['chat-text'].value='slow';f.submit('chat-form');await settle();
  f.advance(29000);pending.resolve();await settle();assert.equal(f.played.length,1);
  f.advance(10000);assert.equal(f.played[0].paused,false);
  f.advance(22000);assert(f.played[0].paused);
});
test('stop cancels only its own server-render request id',async()=>{
  const f=fixture(),pending=deferred();f.setVoiceBlock(pending.promise);await f.enableEnglish();f.elements['chat-text'].value='old';f.submit('chat-form');await settle();
  const old=f.posts.find(p=>p.path==='voice').body.request_id;f.click('stop-speech');await settle();
  assert.equal(f.posts.find(p=>p.path==='cancel').body.request_id,old);
  f.setVoiceBlock(null);f.elements['chat-text'].value='new';f.submit('chat-form');await settle();
  const next=f.posts.filter(p=>p.path==='voice')[1].body.request_id;assert.notEqual(old,next);
  pending.resolve();await settle();assert.equal(f.played.length,1);assert.equal(f.played[0].paused,false);
});


for(const openingEndsFirst of [true,false]){
  test('English starts before final, then plays only the remaining text once. Early end '+openingEndsFirst,async()=>{
    const gate=deferred();
    const f=fixture({streaming:true,finalGate:gate.promise,firstDelta:'Clouds collect tiny drops.'});
    f.setChatResult({reply:'Clouds collect tiny drops. Heavy drops fall as rain.'});
    await f.enableEnglish();f.elements['chat-text'].value='why does it rain?';f.submit('chat-form');
    await settle();await settle();
    const phrases=()=>f.posts.filter(p=>p.path==='voice').map(p=>p.body.text);
    assert.deepEqual(phrases(),['Clouds collect tiny drops.']);
    assert.equal(f.played.length,1);assert(f.elements['chat-send'].disabled);
    const player=f.played[0];
    if(openingEndsFirst)player.onended();
    gate.resolve();await settle();await settle();
    if(!openingEndsFirst){assert.equal(phrases().length,1);player.onended();await settle();}
    assert.deepEqual(phrases(),['Clouds collect tiny drops.','Heavy drops fall as rain.']);
    assert.equal(f.played.length,2);
    assert.equal(f.elements['chat-log'].children.filter(c=>c.textContent.includes('Heavy drops')).length,1);
    player.onended();await settle();assert.equal(f.played.length,2);
  });
}
test('Stop during the first streamed sentence invalidates the tail',async()=>{
  const gate=deferred(),f=fixture({streaming:true,finalGate:gate.promise});
  await f.enableEnglish();f.setChatResult({reply:'Hello, friend. How are you?'});
  f.elements['chat-text'].value='say hi';f.submit('chat-form');await settle();
  assert.equal(f.played.length,1);const player=f.played[0];f.click('stop-speech');
  gate.resolve();await settle();player.onended();await settle();
  assert.equal(f.voiceOptions.length,1);
});
