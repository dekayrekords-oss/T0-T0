const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(__dirname+'/live_view.js','utf8');
const code=source.slice(source.indexOf('function kinectTiltPreview(){'),source.indexOf('setInterval(kinectTiltPreview,750);'));
const loop=source.slice(source.indexOf('async function stateLoop(){'),source.indexOf('async function imageLoop(k)'));

function setup(overrides={}){
  const elements={'kinect-tilt-status':{},'kinect-tilt-readings':{},connection:{}};
  const base={fresh:true,valid:true,read_only:true,age_s:.2,source_age_s:.2,
    angle_deg:12.5,status_name:'stopped',angle_reference_unqualified:true,
    source_binding_verified:false,geometry_usable:false,navigation_valid:false,
    motion_authorized:false,body_pitch_deg:null,base_from_optical:null};
  const ctx={paused:false,document:{hidden:false},tiltStateObservedAt:100,
    performance:{now:()=>100},$:id=>elements[id],latest:{kinect_tilt:{...base,...overrides}}};
  vm.createContext(ctx);
  vm.runInContext(code,ctx);
  return{ctx,elements};
}

function unknown(x){
  assert.equal(x.elements['kinect-tilt-status'].className,'stale');
  assert.equal(x.elements['kinect-tilt-readings'].textContent,'Unknown');
}

test('card belongs inside body grid, not ahead of html',()=>{
  const html=fs.readFileSync(__dirname+'/index.html','utf8');
  const grid=html.indexOf('<section class="grid">');
  const card=html.indexOf('id="kinect-tilt-status"');
  assert.ok(html.indexOf('<html')<html.indexOf('<body'));
  assert.ok(grid>html.indexOf('<body'));
  assert.ok(card>grid&&card<html.indexOf('</section>',grid));
  assert.equal(html.match(/id="kinect-tilt-status"/g).length,1);
  assert.ok(html.includes('reference unqualified · not robot-relative pitch'));
});

test('fresh zero negative and endpoint native angles',()=>{
  for(const angle of [0,-12.5,-31,31]){
    const x=setup({angle_deg:angle});
    x.ctx.kinectTiltPreview();
    assert.equal(x.elements['kinect-tilt-status'].className,'live');
    assert.ok(x.elements['kinect-tilt-readings'].textContent.includes(angle.toFixed(1)));
  }
});

test('rejects invalid numbers without coercing to zero',()=>{
  for(const value of [null,undefined,'0',NaN,Infinity,true,-31.1,31.1]){
    const x=setup({angle_deg:value});
    x.ctx.kinectTiltPreview();unknown(x);
  }
});

test('rejects missing nonfinite negative and expired ages',()=>{
  for(const key of ['age_s','source_age_s']){
    for(const value of [null,undefined,'0',NaN,Infinity,true,-1,3]){
      const x=setup({[key]:value});
      x.ctx.kinectTiltPreview();unknown(x);
    }
  }
});

test('requires exact display-only contract and native stopped status',()=>{
  const bad=[{read_only:false},{geometry_usable:true},{navigation_valid:true},
    {motion_authorized:true},{source_binding_verified:true},{body_pitch_deg:6},
    {base_from_optical:{}},{angle_reference_unqualified:false},{valid:false},
    {fresh:false},{status_name:'moving'},{status_name:'limit'}];
  for(const changes of bad){const x=setup(changes);x.ctx.kinectTiltPreview();unknown(x);}
  for(const key of ['read_only','geometry_usable','navigation_valid','motion_authorized',
                    'source_binding_verified','angle_reference_unqualified','fresh','valid',
                    'body_pitch_deg','base_from_optical','status_name']){
    const x=setup();delete x.ctx.latest.kinect_tilt[key];
    x.ctx.kinectTiltPreview();unknown(x);
  }
});

test('advances source age during browser delay, not just on fetch',()=>{
  for(const key of ['age_s','source_age_s']){
    const x=setup({[key]:2.8});
    x.ctx.kinectTiltPreview();
    assert.equal(x.elements['kinect-tilt-status'].className,'live');
    x.ctx.performance.now=()=>400;
    x.ctx.kinectTiltPreview();unknown(x);
  }
});

test('clears paused hidden stale response backward clock and missing data',()=>{
  const changes=[x=>{x.ctx.paused=true},x=>{x.ctx.document.hidden=true},
    x=>{x.ctx.performance.now=()=>2100},x=>{x.ctx.performance.now=()=>-1},
    x=>{x.ctx.latest={}},x=>{x.ctx.latest=null},x=>{x.ctx.tiltStateObservedAt=null}];
  for(const change of changes){
    const x=setup();x.ctx.kinectTiltPreview();
    assert.equal(x.elements['kinect-tilt-status'].className,'live');
    change(x);x.ctx.kinectTiltPreview();unknown(x);
  }
});

test('HTTP failures clear old reading immediately; valid response recovers',async()=>{
  const x=setup();x.ctx.kinectTiltPreview();
  Object.assign(x.ctx,{fetch:async()=>{throw Error('offline')},
    AbortSignal:{timeout:()=>null},setTimeout:()=>{},absent:()=>{},plot:()=>{}});
  vm.runInContext(loop,x.ctx);
  await x.ctx.stateLoop();unknown(x);
  assert.equal(x.ctx.tiltStateObservedAt,null);
  const good=setup().ctx.latest;
  x.ctx.fetch=async()=>({ok:true,json:async()=>good});
  await x.ctx.stateLoop();
  assert.equal(x.elements['kinect-tilt-status'].className,'live');
  x.ctx.fetch=async()=>({ok:false});
  await x.ctx.stateLoop();unknown(x);
});

test('slow HTTP response cannot make stale angle fresh',async()=>{
  const x=setup({source_age_s:2.8});
  const response=x.ctx.latest;
  Object.assign(x.ctx,{fetch:async()=>({ok:true,json:async()=>{
    x.ctx.performance.now=()=>400;return response;
  }}),AbortSignal:{timeout:()=>null},setTimeout:()=>{},absent:()=>{},plot:()=>{}});
  vm.runInContext(loop,x.ctx);
  await x.ctx.stateLoop();unknown(x);
  assert.equal(x.ctx.tiltStateObservedAt,100);
});
