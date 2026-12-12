// Read-only live sensors. Bundled with the isolated browser simulator into app.js.
let paused=false, latest=null;
let tiltStateObservedAt=null;
const $=id=>document.getElementById(id);
let observedOdomState=null,observedOdomAt=0;
function odometryPreview(){
  const el=$('odom-preview');if(!el)return;
  if(latest!==observedOdomState){observedOdomState=latest;observedOdomAt=performance.now();}
  const s=latest?.odometry_preview;
  const continuous=$('odom-continuous');
  if(paused){el.textContent='Screen paused';if(continuous)continuous.textContent='Continuous pose: screen paused';return;}
  if(!s||s.age_s>2||performance.now()-observedOdomAt>2000){el.textContent='No fresh odometry status';if(continuous)continuous.textContent='Continuous pose: no fresh status';return;}
  const d=s.result;
  if(continuous){
    const c=d.continuous;
    if(!c||!c.valid_for_test)continuous.textContent='Continuous pose: '+(c?.reason||'waiting');
    else if([c.x_m,c.y_m,c.yaw_rad].every(Number.isFinite))continuous.textContent=`Continuous (${c.phase}) · X ${(c.x_m*1000).toFixed(1)} mm · Y ${(c.y_m*1000).toFixed(1)} mm · turn ${(c.yaw_rad*180/Math.PI).toFixed(1)}° · ${c.completed_tests} tests · provisional`;
    else continuous.textContent='Continuous pose: invalid values';
  }
  if(!d.valid_for_test){el.textContent=`${d.phase}: ${d.reason}`;return;}
  const x=Number(d.x_m),y=Number(d.y_m),yaw=Number(d.yaw_rad)*180/Math.PI;
  if(![x,y,yaw].every(Number.isFinite)){el.textContent='Invalid pose data';return;}
  el.textContent=`${d.phase==='finished'?'Completed test (not live pose)':d.phase} · X ${(x*1000).toFixed(1)} mm · Y ${(y*1000).toFixed(1)} mm · turn ${yaw.toFixed(1)}° · provisional`;
}
setInterval(odometryPreview,750);
function imuPreview(){
  const el=$('imu-status'), detail=$('imu-readings');if(!el||!detail)return;
  const imu=latest?.imu;
  const fresh=!paused&&performance.now()-observedOdomAt<2000&&imu?.fresh===true&&imu?.sample;
  el.className=fresh?'live':'stale';
  if(!fresh){el.textContent=paused?'Screen paused':'No fresh F3 data';detail.textContent=imu?.reason||'Waiting for telemetry';return;}
  const s=imu.sample,a=s?.attitude_deg,present=s?.sensors||{};
  el.textContent='Live · SPRacing F3';
  const vec=v=>Array.isArray(v)&&v.length===3&&v.every(Number.isFinite)?v.join(', '):'unavailable';
  const angle=v=>Number.isFinite(v)?v.toFixed(1)+'°':'unavailable';
  const attitudeReady=present.accelerometer===true&&present.gyroscope===true;
  detail.textContent=`Board attitude: roll ${angle(attitudeReady?a?.roll:null)}, pitch ${angle(attitudeReady?a?.pitch:null)}, yaw ${angle(attitudeReady?a?.yaw:null)} (not calibrated robot heading). Gyro raw XYZ: ${vec(present.gyroscope===true?s?.gyro_raw:null)}. Accel raw XYZ: ${vec(present.accelerometer===true?s?.accelerometer_raw:null)}. Compass raw XYZ: ${vec(present.magnetometer===true?s?.magnetometer_raw:null)}. FC altitude: ${present.barometer===true&&Number.isFinite(s?.barometric_altitude_m)?s.barometric_altitude_m.toFixed(2)+' m':'unavailable'} (not floor clearance). I²C counter: ${s?.i2c_errors}; communication errors: ${imu.communication_errors}; samples: ${imu.samples}.`;
}
setInterval(imuPreview,750);
function kinectTiltPreview(){
  const status=$('kinect-tilt-status'),detail=$('kinect-tilt-readings');
  if(!status||!detail)return;
  const k=latest?.kinect_tilt;
  // Age from request START bounds transport time; rendering cannot renew data.
  const elapsed=performance.now()-tiltStateObservedAt;
  const current=typeof tiltStateObservedAt==='number'&&Number.isFinite(elapsed)&&elapsed>=0&&elapsed<2000;
  const ageOk=v=>typeof v==='number'&&Number.isFinite(v)&&v>=0&&v+elapsed/1000<3;
  const angleOk=typeof k?.angle_deg==='number'&&Number.isFinite(k.angle_deg)&&k.angle_deg>=-31&&k.angle_deg<=31;
  const readable=!paused&&!document.hidden&&current&&angleOk&&
    k?.fresh===true&&k?.valid===true&&k?.read_only===true&&
    k?.angle_reference_unqualified===true&&k?.source_binding_verified===false&&
    k?.motion_authorized===false&&k?.geometry_usable===false&&k?.navigation_valid===false&&
    k?.body_pitch_deg===null&&k?.base_from_optical===null&&k?.status_name==='stopped'&&
    ageOk(k.age_s)&&ageOk(k.source_age_s);
  status.className=readable?'live':'stale';
  status.textContent=readable?'Live · read-only':'Unknown';
  detail.textContent=readable?`Native angle: ${k.angle_deg.toFixed(1)}°`:'Unknown';
}
setInterval(kinectTiltPreview,750);
document.addEventListener('visibilitychange',()=>{
  if(document.hidden)tiltStateObservedAt=null;
  kinectTiltPreview();
});
function tofPreview(){
  const current=!paused&&performance.now()-observedOdomAt<2000;
  for(const board of ['1','2','3']){
    const status=$('tof'+board+'-status'), detail=$('tof'+board+'-readings'), canvas=$('tof'+board);
    if(!status||!detail||!canvas)continue;
    const data=latest?.tof?.find(s=>s.board===board);
    const label=data?.location_identified===true&&['robot_left','robot_right','robot_rear'].includes(data.observed_mount_label)?data.observed_mount_label.replace('robot_rear','Rear').replace('robot_','Front '):`Board ${board}`;
    const grid=data?.grid_mm;
    const valid=Array.isArray(grid)&&grid.length===8&&grid.every(row=>Array.isArray(row)&&row.length===8&&row.every(v=>v===null||(Number.isInteger(v)&&v>=20&&v<=3500)));
    const fresh=current&&data?.fresh===true&&valid;
    status.className=fresh?'live':'stale';
    status.textContent=fresh?`${label} · Live · 8×8`:paused?'Screen paused':`${label} · Unknown · No fresh grid`;
    detail.textContent=`${label} · orientation unverified; read-only not driving · `+(fresh?`Serial ${data.usb_serial} · ${data.usable_cells}/64 usable zones · ${data.unknown_cells} unknown · ${data.grids} grids · ${data.errors} read errors`:(data?.reason||'Waiting for telemetry'));
    const x=canvas.getContext('2d'), cell=canvas.width/8;
    x.clearRect(0,0,canvas.width,canvas.height);
    x.textAlign='center';x.textBaseline='middle';x.font='14px system-ui';
    for(let row=0;row<8;row++)for(let col=0;col<8;col++){
      const v=fresh?grid[row][col]:null;
      x.fillStyle=v===null?'#29333e':v<300?'#7b3b32':v<1000?'#465650':'#244b64';
      x.fillRect(col*cell+1,row*cell+1,cell-2,cell-2);
      x.fillStyle='#e9f1f5';x.fillText(v===null?'?':String(v), (col+.5)*cell,(row+.5)*cell);
    }
  }
}
setInterval(tofPreview,750);
function plot(scan){const c=$('scan'),x=c.getContext('2d'),w=c.width,h=c.height,r=Number($('radius').value),scale=(h/2-28)/r;x.clearRect(0,0,w,h);x.strokeStyle='#243743';x.fillStyle='#8ca4b2';x.font='12px system-ui';for(let i=1;i<=4;i++){const d=r*i/4;x.beginPath();x.arc(w/2,h/2,d*scale,0,Math.PI*2);x.stroke();x.fillText(`${d.toFixed(1)} m`,w/2+5,h/2-d*scale+14)}x.beginPath();x.moveTo(w/2,20);x.lineTo(w/2,h-20);x.moveTo(20,h/2);x.lineTo(w-20,h/2);x.stroke();x.fillStyle='#e9f1f5';x.fillText('+X',w/2+8,17);x.fillText('+Y',20,h/2-8);if(scan&&scan.age_s<3){x.fillStyle='#6ee7be';scan.ranges.forEach((d,i)=>{if(d===null||d>r)return;const a=scan.angle_min+i*scan.angle_increment;x.fillRect(w/2-Math.sin(a)*d*scale-1,h/2-Math.cos(a)*d*scale-1,3,3)})}x.fillStyle='#e9f1f5';x.beginPath();x.arc(w/2,h/2,4,0,Math.PI*2);x.fill()}
function absent(k,text){$(k+'-status').textContent=text;$(k+'-status').className='stale';if(k!=='scan'){$(k).style.display='none';$(k+'-empty').style.display='block';$(k+'-empty').textContent=text}}
async function stateLoop(){
  if(!paused&&!document.hidden){
    const requestedAt=performance.now();
    try{
      const r=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(4000)});
      if(!r.ok)throw Error();
      latest=await r.json();
      window.dispatchEvent(new CustomEvent('toto:telemetry', {detail:latest}));
      tiltStateObservedAt=requestedAt;
      kinectTiltPreview();
      $('connection').textContent='Dashboard online';
      for(const k of ['rgb','depth','scan']){
        const s=latest[k];
        if(!s||s.age_s>=3)absent(k,s?'Stale · '+s.age_s.toFixed(1)+' s':'No data');
        else{$(k+'-status').textContent='Live';$(k+'-status').className='live'}
      }
      plot(latest.scan);
    }catch{
      tiltStateObservedAt=null;
      kinectTiltPreview();
      $('connection').textContent='Offline · reconnecting';
      window.dispatchEvent(new CustomEvent('toto:telemetry', {detail:null}));
      for(const k of ['rgb','depth','scan'])absent(k,'Connection lost');
      plot(null);
    }
  }
  setTimeout(stateLoop,750);
}
async function imageLoop(k){if(!paused&&!document.hidden&&latest?.[k]?.age_s<3){let url;try{const r=await fetch('/'+k+'.jpg',{cache:'no-store',signal:AbortSignal.timeout(4000)});if(!r.ok)throw Error();url=URL.createObjectURL(await r.blob());const img=$(k);await new Promise((resolve,reject)=>{img.onload=resolve;img.onerror=reject;img.src=url});if(!paused){img.style.display='block';$(k+'-empty').style.display='none'}}catch{absent(k,'No fresh frame')}finally{if(url)URL.revokeObjectURL(url)}}setTimeout(()=>imageLoop(k),200)}
$('radius').onchange=()=>plot(latest?.scan);$('pause').onclick=()=>{paused=!paused;$('pause').textContent=paused?'Resume this screen':'Pause this screen';if(paused){tiltStateObservedAt=null;$('connection').textContent='Screen paused';for(const k of ['rgb','depth','scan'])absent(k,'Paused');plot(null)}kinectTiltPreview()};plot(null);stateLoop();imageLoop('rgb');imageLoop('depth');

/* Browser-only controller exercise. No network, ROS, serial, or hardware output.
 * All positions, velocities, and faults below are synthetic and tab-local.
 */
(function () {
  'use strict';
  class DriveSimulator {
    constructor(clock = () => performance.now() / 1000) {
      this.clock = clock;
      this.last = clock();
      this.generation = 0;
      this.phase = 'idle';
      this.reason = 'Hold a direction to move the virtual robot';
      this.pose = {x: 0, y: 0, yaw: 0};
      this.v = this.w = 0;
      this.targetV = this.targetW = 0;
      this.token = null;
    }
    halt(phase, reason) {
      this.phase = phase;
      this.reason = reason;
      this.token = null;
      this.v = this.w = this.targetV = this.targetW = 0;
    }
    tick() {
      const now = this.clock(), dt = now - this.last;
      this.last = now;
      if (!Number.isFinite(now) || dt < 0) {
        this.halt('fault', 'Invalid simulation clock');
        return this.snapshot();
      }
      if (this.phase !== 'holding') return this.snapshot();
      if (now >= this.until || now >= this.deadline || dt > 0.3) {
        this.halt('fault', now >= this.deadline ? 'Five-second hold limit' : 'Hold heartbeat expired / browser stalled');
        return this.snapshot();
      }
      const approach = (a, b, step) => a + Math.max(-step, Math.min(step, b-a));
      this.v = approach(this.v, this.targetV, 0.2 * dt);
      this.w = approach(this.w, this.targetW, 0.8 * dt);
      const yaw = this.pose.yaw + this.w * dt;
      if (Math.abs(this.w) < 1e-9) {
        this.pose.x += this.v * dt * Math.cos(yaw);
        this.pose.y += this.v * dt * Math.sin(yaw);
      } else {
        this.pose.x += this.v / this.w * (Math.sin(yaw)-Math.sin(this.pose.yaw));
        this.pose.y -= this.v / this.w * (Math.cos(yaw)-Math.cos(this.pose.yaw));
      }
      this.pose.yaw = Math.atan2(Math.sin(yaw), Math.cos(yaw));
      return this.snapshot();
    }
    press(v, w) {
      this.tick();
      if (this.phase !== 'idle') return null;
      if (![v, w].every(Number.isFinite)) {
        this.halt('fault', 'Invalid simulated command');
        return null;
      }
      this.targetV = Math.max(-0.12, Math.min(0.12, v));
      this.targetW = Math.max(-0.4, Math.min(0.4, w));
      this.token = ++this.generation;
      this.sequence = 0;
      this.until = this.last + 0.25;
      this.deadline = this.last + 5;
      this.phase = 'holding';
      this.reason = 'SIMULATED motion only';
      return this.token;
    }
    renew(token, sequence) {
      this.tick();
      // A released hold can never be resumed by queued input.
      if (this.phase !== 'holding' || token !== this.token) return false;
      if (!Number.isSafeInteger(sequence) || sequence <= this.sequence) {
        this.halt('fault', 'Out-of-order simulated input');
        return false;
      }
      this.sequence = sequence;
      this.until = this.last + 0.25;
      return true;
    }
    release(token) {
      this.tick();
      if (this.phase === 'holding' && token === this.token) {
        this.halt('idle', 'Released — virtual robot stopped');
      }
    }
    interrupt(reason) {
      if (this.phase === 'holding') this.halt('fault', reason);
    }
    fault(reason) {
      if (this.phase !== 'estopped') this.halt('fault', reason);
    }
    emergencyStop() { this.halt('estopped', 'Simulated emergency stop latched'); }
    clear() {
      this.tick();
      // Clearing never initiates or resumes a hold.
      if (this.phase !== 'holding') this.halt('idle', 'Cleared — a new press is required');
    }
    resetPose() {
      if (this.phase === 'idle') this.pose = {x: 0, y: 0, yaw: 0};
    }
    snapshot() {
      return {phase: this.phase, reason: this.reason, pose: {...this.pose},
        v: this.v, w: this.w, physical_output_enabled: false};
    }
  }

  function mountSimulator(doc, win, sim = new DriveSimulator()) {
    const byId = id => doc.getElementById(id);
    if (!byId('sim-status')) return;
    let hold = null, sequence = 0, trail = [];
    const canvas = byId('sim-map'), ctx = canvas.getContext('2d');
    canvas.style.aspectRatio = `${canvas.width} / ${canvas.height}`;
    canvas.style.maxWidth = '720px';
    const status = byId('sim-status'), pose = byId('sim-pose');
    const buttons = [...doc.querySelectorAll('[data-sim-drive]')];
    function render() {
      const state = sim.tick(), p = state.pose;
      if (state.phase !== 'holding') hold = null;
      status.textContent = `${state.phase.toUpperCase()} · ${state.reason} · Physical output: DISABLED`;
      pose.textContent = `Virtual position: ${p.x.toFixed(2)} m forward, ${p.y.toFixed(2)} m left · ${(p.yaw*180/Math.PI).toFixed(1)}° · ${state.v.toFixed(2)} m/s`;
      buttons.forEach(button => { button.disabled = ['fault', 'estopped'].includes(state.phase); });
      byId('sim-clear').disabled = state.phase === 'holding';
      byId('sim-reset').disabled = state.phase !== 'idle';
      const last = trail[trail.length-1];
      if (!last || Math.hypot(p.x-last.x, p.y-last.y) > 0.005) {
        trail.push({...p}); if (trail.length > 1000) trail.shift();
      }
      const w = canvas.width, h = canvas.height, scale = 90;
      const point = q => [w/2-(q.y-p.y)*scale, h/2-(q.x-p.x)*scale];
      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = '#264052'; ctx.lineWidth = 1;
      // Follow the virtual robot; grid spacing is one metre.
      ctx.beginPath();
      for (let x = Math.floor(p.x)-4; x <= p.x+4; x++) {
        const y = point({x, y:p.y})[1];ctx.moveTo(0,y);ctx.lineTo(w,y);
      }
      for (let y = Math.floor(p.y)-4; y <= p.y+4; y++) {
        const x = point({x:p.x, y})[0];ctx.moveTo(x,0);ctx.lineTo(x,h);
      }
      ctx.stroke();ctx.strokeStyle = '#6ee7be';ctx.lineWidth = 3;ctx.beginPath();
      trail.forEach((q,i) => { const [x,y] = point(q); if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y); });
      ctx.stroke();ctx.fillStyle = '#e9f1f5';ctx.beginPath();ctx.arc(w/2,h/2,13,0,Math.PI*2);ctx.fill();
      ctx.beginPath();ctx.moveTo(w/2,h/2);ctx.lineTo(w/2-Math.sin(p.yaw)*29,h/2-Math.cos(p.yaw)*29);ctx.stroke();
      ctx.font = '14px system-ui';ctx.fillText('SIMULATION · Not the house map · 1 m grid',12,24);
    }
    function begin(button, kind, id) {
      if (hold) { sim.interrupt('Multiple controls pressed');hold=null;render();return; }
      const directions = {forward:[0.12,0], back:[-0.12,0], left:[0,0.4], right:[0,-0.4]};
      const token = sim.press(...directions[button.dataset.simDrive]);
      if (token !== null) {hold={token,kind,id,button};sequence=0;}
      render();
    }
    function release(kind, id) {
      if (hold && hold.kind === kind && hold.id === id) {sim.release(hold.token);hold=null;render();}
    }
    function interrupt(reason) {sim.interrupt(reason);hold=null;render();}
    buttons.forEach(button => {
      button.style.touchAction='none';
      button.addEventListener('contextmenu',event=>event.preventDefault());
      button.addEventListener('pointerdown',event=>{
        if(event.button !== 0)return;event.preventDefault();
        begin(button,'pointer',event.pointerId);
        if(hold)button.setPointerCapture(event.pointerId);
      });
      button.addEventListener('pointerup',event=>release('pointer',event.pointerId));
      button.addEventListener('pointercancel',()=>interrupt('Pointer canceled'));
      button.addEventListener('lostpointercapture',event=>release('pointer',event.pointerId));
      button.addEventListener('keydown',event=>{
        if(![' ','Enter'].includes(event.key))return;event.preventDefault();
        if(!event.repeat)begin(button,'keyboard',event.key);
      });
      button.addEventListener('keyup',event=>release('keyboard',event.key));
      button.addEventListener('blur',()=>interrupt('Drive button lost focus'));
    });
    win.addEventListener('blur',()=>interrupt('Window lost focus'));
    win.addEventListener('pagehide',()=>interrupt('Page closed or hidden'));
    win.addEventListener('offline',()=>interrupt('Browser went offline'));
    doc.addEventListener('visibilitychange',()=>{if(doc.hidden)interrupt('Tab hidden');});
    byId('pause')?.addEventListener('click',()=>interrupt('Dashboard paused'));
    byId('drive-simulator')?.addEventListener('toggle',()=>{
      if(!byId('drive-simulator').open)interrupt('Simulator panel closed');
    });
    byId('sim-stop').addEventListener('click',()=>{sim.emergencyStop();hold=null;render();});
    byId('sim-clear').addEventListener('click',()=>{sim.clear();hold=null;render();});
    byId('sim-reset').addEventListener('click',()=>{sim.resetPose();trail=[];render();});
    byId('sim-fault').addEventListener('click',()=>{sim.fault('Injected synthetic sensor fault');hold=null;render();});
    win.setInterval(()=>{
      sim.tick();
      if(hold && !sim.renew(hold.token,++sequence))hold=null;
      render();
    },75);
    render();
    return sim;
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {DriveSimulator, mountSimulator};
  else mountSimulator(document, window);
})();
