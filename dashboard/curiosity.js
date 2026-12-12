// On-screen questions only. No identity recognition, microphone or actuator path.
(()=>{
'use strict';
window.TotoCuriosity={attach({request,isQuiet,isBusy,onAccepted}){
  const el=id=>document.getElementById(id);
  let session=null,seq=0,flight=false,epoch=0,gateEpoch=0,dirty=false,offer=null,expires=0,lastPulse=-Infinity;
  const enabled=()=>!!session&&!document.hidden&&!isQuiet()&&!isBusy()&&!el('curiosity-sleeping').checked;
  function clearOffer(){offer=null;expires=0;el('curiosity-question').textContent='';el('curiosity-accept').disabled=el('curiosity-dismiss').disabled=true;}
  function localStop(note){epoch++;session=null;seq=0;dirty=false;clearOffer();el('curiosity-topics').value='';el('curiosity-status').textContent=note;}
  function show(value){
    if(value.execute!==false||value.motion_enabled!==false||value.session!==session||value.seq!==seq)throw Error('Invalid curiosity state');
    clearOffer();
    const p=value.proposal;
    if(p&&enabled()){
      if(typeof p.question!=='string'||p.question.length>180||typeof p.token!=='string'||p.token.length>128||
        !Number.isFinite(p.lease_seconds)||p.lease_seconds<=0||p.lease_seconds>15)throw Error('Invalid curiosity proposal');
      offer=p;expires=performance.now()+p.lease_seconds*1000;
      el('curiosity-question').textContent=p.question;el('curiosity-accept').disabled=el('curiosity-dismiss').disabled=false;
    }
    el('curiosity-status').textContent=offer?'Toto has a question · text only':
      !enabled()?'Questions paused by Quiet, sleeping or conversation.':
      value.presence_fresh===true?'Questions enabled · at most one every 30 minutes.':
      'Presence confirmation expired. Use “I’m here” or send a message to renew it.';
  }
  async function transact(action,token){
    if(!session||flight)return false;
    flight=true;const current=epoch,context=gateEpoch,handle=session,next=seq+1;
    if(action==='cancel')dirty=false;
    const started=performance.now();
    try{
      const body={session:handle,seq:next,quiet:isQuiet(),sleeping:el('curiosity-sleeping').checked===true};
      if(token!==undefined)body.token=token;
      const value=await request('curiosity/'+action,body);
      if(current!==epoch||session!==handle)return false;
      seq=next;
      if(value.session===null){localStop('Questions stopped.');return false;}
      // A delayed response cannot gain a new 15-second local lease.
      if(value.proposal)value.proposal.lease_seconds-=Math.max(0,performance.now()-started)/1000;
      if(value.proposal?.lease_seconds<=0)value.proposal=null;
      if(dirty||context!==gateEpoch)clearOffer();else show(value);
      if(action==='pulse')lastPulse=performance.now();
      if(action==='accept'&&!dirty&&context===gateEpoch&&typeof value.accepted_question==='string'&&value.accepted_question.length<=180&&enabled()){
        onAccepted(value.accepted_question);return true;
      }
      return true;
    }catch{
      if(current===epoch)localStop('Question connection uncertain; no retry. Use “Stop all curiosity”, then start again.');
      return false;
    }finally{flight=false;if(dirty&&session)void transact('cancel');}
  }
  el('curiosity-start').onclick=async()=>{
    if(flight||session||document.hidden||isQuiet()||isBusy()||el('curiosity-sleeping').checked){el('curiosity-status').textContent='Turn Quiet off, stay awake and finish the current conversation first.';return;}
    const topics=el('curiosity-topics').value.split('\n').map(x=>x.trim()).filter(Boolean);
    if(topics.length>16||topics.some(x=>x.length>80||/[\u0000-\u001f\u007f]/.test(x))){el('curiosity-status').textContent='Use up to 16 topics, 80 characters per line.';return;}
    flight=true;const current=epoch;
    try{
      const value=await request('curiosity/start',{consent:true,quiet:false,sleeping:false,topics});
      if(current!==epoch)return;
      if(typeof value.session!=='string'||!value.session||value.session.length>128||value.seq!==0)throw Error('Invalid session');
      session=value.session;seq=0;lastPulse=performance.now();show(value);
      el('curiosity-topics').value='';
    }catch{if(current===epoch)localStop('Questions unavailable or already active. Stop all curiosity before retrying.');}
    finally{flight=false;}
    if(dirty&&session)void transact('cancel');else if(enabled())void transact('poll');
  };
  el('curiosity-here').onclick=()=>{if(enabled())void transact('pulse');};
  el('curiosity-revoke').onclick=async()=>{
    if(flight){localStop('Local questions stopped. Wait for the request to finish, then press Stop all again.');return;}
    localStop('Stopping all curiosity…');flight=true;const current=epoch;
    try{const value=await request('curiosity/revoke',{consent:false});if(current===epoch)el('curiosity-status').textContent=value.session===null?'All curiosity stopped.':'Stop unconfirmed; the server lease will expire.';}
    catch{if(current===epoch)el('curiosity-status').textContent='Stop unconfirmed. This tab will show no further questions.';}
    finally{flight=false;}
  };
  el('curiosity-accept').onclick=()=>{if(offer&&enabled()&&performance.now()<expires){const token=offer.token;clearOffer();void transact('accept',token);}else clearOffer();};
  el('curiosity-dismiss').onclick=()=>{if(offer&&enabled()&&performance.now()<expires){const token=offer.token;clearOffer();void transact('dismiss',token);}else clearOffer();};
  function changed(){gateEpoch++;clearOffer();if(session||flight){dirty=true;if(session&&!flight)void transact('cancel');}}
  el('curiosity-sleeping').onchange=changed;
  document.addEventListener('visibilitychange',()=>{if(document.hidden)localStop('Questions stopped in this tab. Server presence expires after 60 seconds; Stop all revokes immediately.');});
  window.addEventListener('pagehide',()=>localStop('Questions stopped in this tab.'));
  setInterval(()=>{
    if(offer&&(!enabled()||performance.now()>=expires))clearOffer();
    if(session&&!flight&&!document.hidden)void transact('poll');
  },5000);
  return {changed,activity(){if(enabled()&&!flight&&performance.now()-lastPulse>=15000)void transact('pulse');},
    stopLocal(){localStop('Questions stopped in this tab. Use Stop all to revoke the server session.');}};
}};
})();
