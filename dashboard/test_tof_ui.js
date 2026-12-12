const test=require('node:test'), assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const source=fs.readFileSync(__dirname+'/live_view.js','utf8');
const code=source.slice(source.indexOf('function tofPreview(){'),source.indexOf('setInterval(tofPreview,750);'));
test('ToF shows millimeters and hides all cells when stale, paused, malformed or disconnected',()=>{
  const texts=[],draw={clearRect(){texts.length=0},fillRect(){},fillText(t){texts.push(t)}};
  const elements={};for(const n of ['1','2']){
    elements['tof'+n]={width:480,height:480,getContext:()=>draw};
    elements['tof'+n+'-status']={};elements['tof'+n+'-readings']={};
  }
  const sensor={board:'2',fresh:true,usb_serial:'serial',grid_mm:Array.from({length:8},()=>[20,null,500,1000,2000,3500,null,null]),usable_cells:40,unknown_cells:24,observed_mount_label:'robot_left',location_identified:true};
  const ctx={paused:false,observedOdomAt:0,performance:{now:()=>0},$:id=>elements[id],latest:{tof:[sensor]}};
  vm.createContext(ctx);vm.runInContext(code,ctx);ctx.tofPreview();
  assert.equal(elements['tof2-status'].className,'live');assert.ok(texts.includes('20'));assert.ok(texts.includes('?'));
  assert.match(elements['tof2-status'].textContent,/Front left/);
  sensor.location_identified=false;ctx.tofPreview();assert.doesNotMatch(elements['tof2-status'].textContent,/Front left/);
  sensor.location_identified=true;
  for(const invalidate of [()=>{sensor.fresh=false},()=>{ctx.paused=true},()=>{ctx.performance.now=()=>3000},()=>{sensor.grid_mm=[[4000]]},()=>{ctx.latest=null}]){
    invalidate();ctx.tofPreview();assert.equal(elements['tof2-status'].className,'stale');assert.ok(texts.every(t=>t==='?'));
    sensor.fresh=true;ctx.paused=false;ctx.performance.now=()=>0;
  }
});
