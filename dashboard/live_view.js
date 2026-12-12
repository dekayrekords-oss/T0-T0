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
      tiltStateObservedAt=requestedAt;
      kinectTiltPreview();
      $('connection').textContent='Connected · Read-only';
      for(const k of ['rgb','depth','scan']){
        const s=latest[k];
        if(!s||s.age_s>=3)absent(k,s?'Stale · '+s.age_s.toFixed(1)+' s':'No data');
        else{$(k+'-status').textContent='Live';$(k+'-status').className='live'}
      }
      plot(latest.scan);
    }catch{
      tiltStateObservedAt=null;
      kinectTiltPreview();
      $('connection').textContent='Disconnected';
      for(const k of ['rgb','depth','scan'])absent(k,'Connection lost');
      plot(null);
    }
  }
  setTimeout(stateLoop,750);
}
async function imageLoop(k){if(!paused&&!document.hidden&&latest?.[k]?.age_s<3){let url;try{const r=await fetch('/'+k+'.jpg',{cache:'no-store',signal:AbortSignal.timeout(4000)});if(!r.ok)throw Error();url=URL.createObjectURL(await r.blob());const img=$(k);await new Promise((resolve,reject)=>{img.onload=resolve;img.onerror=reject;img.src=url});if(!paused){img.style.display='block';$(k+'-empty').style.display='none'}}catch{absent(k,'No fresh frame')}finally{if(url)URL.revokeObjectURL(url)}}setTimeout(()=>imageLoop(k),200)}
$('radius').onchange=()=>plot(latest?.scan);$('pause').onclick=()=>{paused=!paused;$('pause').textContent=paused?'Resume this screen':'Pause this screen';if(paused){tiltStateObservedAt=null;$('connection').textContent='Screen paused';for(const k of ['rgb','depth','scan'])absent(k,'Paused');plot(null)}kinectTiltPreview()};plot(null);stateLoop();imageLoop('rgb');imageLoop('depth');
