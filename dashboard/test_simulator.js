const test = require('node:test');
const assert = require('node:assert/strict');
const {DriveSimulator, mountSimulator} = require('./simulator');

function fixture() {
  let now = 0;
  const sim = new DriveSimulator(()=>now);
  return {sim, step(dt=0.075) {now+=dt;return sim.tick();}, clock(value) {now=value;}};
}
function moving(f, v=0.12, w=0) {
  const token=f.sim.press(v,w);
  for(let seq=1;seq<=10;seq++) {f.step();assert(f.sim.renew(token,seq));}
  return token;
}
test('synthetic motion only, bounded speed and acceleration',()=>{
  const f=fixture(),token=f.sim.press(100,-100);
  const s=f.step(0.1);
  assert.equal(s.physical_output_enabled,false);
  assert(Math.abs(s.v-0.02)<1e-10);assert(Math.abs(s.w+0.08)<1e-10);
  for(let i=1;i<20;i++){assert(f.sim.renew(token,i));f.step();}
  assert.equal(f.sim.v,0.12);assert.equal(f.sim.w,-0.4);
});
test('forward, reverse and turns stay in the independent virtual coordinate frame',()=>{
  for(const [v,w,axis,sign] of [[.12,0,'x',1],[-.12,0,'x',-1],[0,.4,'yaw',1],[0,-.4,'yaw',-1]]){
    const f=fixture();moving(f,v,w);assert(f.sim.pose[axis]*sign>0);
    if(w)assert.equal(f.sim.pose.x,0);
  }
});
test('release stops immediately and queued input cannot resume',()=>{
  const f=fixture(),token=moving(f);f.sim.release(token);
  const p={...f.sim.pose};assert.equal(f.sim.v,0);
  assert.equal(f.sim.renew(token,11),false);f.step(1);
  assert.deepEqual(f.sim.pose,p);assert.equal(f.sim.phase,'idle');
});
test('new press invalidates old token, including delayed releases',()=>{
  const f=fixture(),old=moving(f);f.sim.release(old);
  const fresh=f.sim.press(0,.4);assert.notEqual(old,fresh);
  assert.equal(f.sim.renew(old,999),false);f.sim.release(old);
  assert.equal(f.sim.phase,'holding');assert(f.sim.renew(fresh,1));
});
test('heartbeat expires without integrating a long gap, and latches',()=>{
  const f=fixture(),token=moving(f),p={...f.sim.pose};
  f.step(.25);assert.equal(f.sim.phase,'fault');assert.equal(f.sim.v,0);
  assert.deepEqual(f.sim.pose,p);assert.equal(f.sim.renew(token,11),false);
  assert.equal(f.sim.press(.12,0),null);f.sim.clear();assert.equal(f.sim.v,0);
  assert.notEqual(f.sim.press(.12,0),null);
});
test('paused event loop cannot auto-resume through its heartbeat callback',()=>{
  const f=fixture(),token=moving(f);f.clock(10);
  assert.equal(f.sim.renew(token,11),false);assert.equal(f.sim.v,0);
});
test('five-second ceiling cannot be extended by fresh heartbeats',()=>{
  const f=fixture(),token=f.sim.press(.12,0);
  for(let seq=1;seq<=68;seq++){f.step();f.sim.renew(token,seq);}
  assert.equal(f.sim.phase,'fault');assert.match(f.sim.reason,/Five-second/);
});
test('invalid and out-of-order input is rejected',()=>{
  for(const speed of [NaN,Infinity,'0.1',null]){
    const f=fixture();assert.equal(f.sim.press(speed,0),null);assert.equal(f.sim.phase,'fault');
  }
  for(const seq of [1,0,-1,1.5,NaN,Infinity]){
    const f=fixture(),token=f.sim.press(.12,0);assert(f.sim.renew(token,1));
    assert.equal(f.sim.renew(token,seq),false);assert.equal(f.sim.phase,'fault');
  }
});
test('emergency stop and synthetic sensor faults need explicit clear',()=>{
  const f=fixture();moving(f);f.sim.emergencyStop();f.sim.release(1);
  f.sim.fault('sensor');assert.equal(f.sim.phase,'estopped');assert.equal(f.sim.v,0);
  assert.equal(f.sim.press(.12,0),null);f.sim.clear();assert.equal(f.sim.phase,'idle');
  assert.equal(f.sim.v,0);f.sim.fault('sensor');assert.equal(f.sim.press(.12,0),null);
});
test('reset is idle-only, and snapshot cannot mutate internal pose',()=>{
  const f=fixture(),token=moving(f),x=f.sim.pose.x;
  f.sim.resetPose();assert.equal(f.sim.pose.x,x);f.sim.snapshot().pose.x=100;
  assert.equal(f.sim.pose.x,x);f.sim.release(token);f.sim.resetPose();assert.equal(f.sim.pose.x,0);
});
test('backwards clock faults instead of integrating',()=>{
  const f=fixture();moving(f);f.clock(-1);f.sim.tick();assert.equal(f.sim.phase,'fault');
});

function uiFixture() {
  const f=fixture(),handlers=new Map(),intervals=[];
  const ctx=new Proxy({}, {get:(target,key)=>target[key]||(()=>{}),set:(target,key,value)=>(target[key]=value,true)});
  function element(id) {
    const e={id,textContent:'',style:{},dataset:{},width:600,height:360,
      getContext:()=>ctx,setPointerCapture(){},addEventListener(name,fn){handlers.set(id+':'+name,fn);}};
    return e;
  }
  const ids=['sim-status','sim-map','sim-pose','sim-clear','sim-reset','sim-stop','sim-fault','pause','drive-simulator'];
  const elements=Object.fromEntries(ids.map(id=>[id,element(id)]));
  const buttons=['forward','back','left','right'].map(name=>{
    const e=element(name);e.dataset.simDrive=name;return e;
  });
  const doc=element('document');doc.hidden=false;
  doc.getElementById=id=>elements[id];doc.querySelectorAll=()=>buttons;
  const win=element('window');win.setInterval=fn=>intervals.push(fn);
  mountSimulator(doc,win,f.sim);
  return {...f,doc,elements,intervals,fire(id,name,extra={}){
    const event={button:0,pointerId:1,preventDefault(){},...extra};
    handlers.get(id+':'+name)(event);
  }};
}
test('phone pointer hold, release and lost capture',()=>{
  const f=uiFixture();f.fire('forward','pointerdown');
  for(let i=0;i<5;i++){f.step();f.intervals[0]();}
  assert(f.sim.pose.x>0);f.fire('forward','pointerup');assert.equal(f.sim.v,0);
  f.fire('left','pointerdown');f.fire('left','lostpointercapture');assert.equal(f.sim.phase,'idle');
  assert.match(f.elements['sim-status'].textContent,/Physical output: DISABLED/);
});
test('keyboard hold and release; repeats do not start a second hold',()=>{
  const f=uiFixture();f.fire('forward','keydown',{key:' '});
  f.fire('forward','keydown',{key:' ',repeat:true});assert.equal(f.sim.phase,'holding');
  f.fire('forward','keyup',{key:' '});assert.equal(f.sim.phase,'idle');
});
test('focus loss, hidden tab, cancellation and offline all stop held input',()=>{
  for(const [id,event] of [['window','blur'],['window','pagehide'],['window','offline'],
    ['document','visibilitychange'],['forward','pointercancel'],['forward','blur']]){
    const f=uiFixture();f.fire('forward','pointerdown');f.doc.hidden=true;f.fire(id,event);
    assert.equal(f.sim.phase,'fault',event);assert.equal(f.sim.v,0);f.intervals[0]();
    assert.equal(f.sim.phase,'fault');
  }
});
test('two simultaneous controls latch a fault',()=>{
  const f=uiFixture();f.fire('forward','pointerdown');f.fire('left','pointerdown',{pointerId:2});
  assert.equal(f.sim.phase,'fault');assert.equal(f.sim.v,0);
});
test('pausing the dashboard or closing the panel stops the virtual robot',()=>{
  for(const [id,event] of [['pause','click'],['drive-simulator','toggle']]){
    const f=uiFixture();f.fire('forward','pointerdown');f.fire(id,event);
    assert.equal(f.sim.phase,'fault');assert.equal(f.sim.v,0);
  }
});
test('UI stop, clear and sensor injection never restart old input',()=>{
  const f=uiFixture();f.fire('forward','pointerdown');f.fire('sim-stop','click');
  assert.equal(f.sim.phase,'estopped');f.fire('sim-clear','click');f.intervals[0]();
  assert.equal(f.sim.phase,'idle');assert.equal(f.sim.v,0);
  f.fire('sim-fault','click');assert.equal(f.sim.phase,'fault');
});
