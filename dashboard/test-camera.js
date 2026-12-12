'use strict';
const video=document.querySelector('#preview'), status=document.querySelector('#status');
const start=document.querySelector('#start'), stop=document.querySelector('#stop'), facing=document.querySelector('#facing');
const canvas=document.createElement('canvas');
let stream=null, session=null, epoch=0, timer=null, starting=false;
async function api(action,data){
  const response=await fetch('/api/phone/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Toto-Request':'1'},body:JSON.stringify(data),signal:AbortSignal.timeout(5000),cache:'no-store'});
  if(!response.ok) throw new Error('Sharing request failed ('+response.status+')');
  return response.json();
}
function end(message='Not sharing. Camera is off.'){
  epoch++; clearTimeout(timer);
  if(stream) stream.getTracks().forEach(track=>track.stop());
  stream=null; video.srcObject=null;
  const old=session; session=null;
  if(old) api('stop',{session:old}).catch(()=>{});
  starting=false; start.disabled=false; stop.disabled=true; facing.disabled=false;
  status.textContent=message;
}
async function capture(generation){
  if(generation!==epoch || !session) return;
  try{
    if(!video.videoWidth) throw new Error('Camera has no image yet; try Start again.');
    const scale=Math.min(1,640/video.videoWidth,480/video.videoHeight);
    canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
    canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);
    await api('frame',{session,jpeg:canvas.toDataURL('image/jpeg',.65).split(',')[1]});
    if(generation!==epoch) return;
    status.textContent='Sharing · last upload '+new Date().toLocaleTimeString();
    timer=setTimeout(()=>capture(generation),500);
  }catch(error){if(generation===epoch)end('Sharing stopped: '+error.message);}
}
start.onclick=async()=>{
  if(starting || stream) return;
  starting=true;start.disabled=true;stop.disabled=false;facing.disabled=true;
  const generation=++epoch;
  status.textContent='Requesting camera access…';
  try{
    if(!navigator.mediaDevices?.getUserMedia)throw new Error('Camera access requires trusted HTTPS and browser camera permission.');
    const acquired=await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:{ideal:facing.value},width:{ideal:640},height:{ideal:480}}});
    if(generation!==epoch){acquired.getTracks().forEach(t=>t.stop());return;}
    stream=acquired;video.srcObject=stream;await video.play();
    const result=await api('start',{});
    if(generation!==epoch){api('stop',{session:result.session}).catch(()=>{});return;}
    session=result.session;starting=false;
    stream.getVideoTracks()[0].addEventListener('ended',()=>{if(generation===epoch)end('Camera disconnected. Sharing stopped.');});
    capture(generation);
  }catch(error){if(generation===epoch)end(error.message);}
};
stop.onclick=()=>end();
document.addEventListener('visibilitychange',()=>{if(document.hidden)end();});
window.addEventListener('pagehide',()=>end());
