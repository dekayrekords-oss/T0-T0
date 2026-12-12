(function(root){
  'use strict';
  function mountManualPad(doc, win, request=win.fetch.bind(win)){
    const badge=doc.getElementById('manual-badge');
    if(!badge)return;
    const controls=[...doc.querySelectorAll('[data-manual-direction]')],stop=doc.getElementById('manual-stop');
    const status=doc.getElementById('manual-status'), blockers=doc.getElementById('manual-blockers');
    function lock(message, reasons=[]){
      // An unexpected ready=true response cannot unlock this uncommissioned UI.
      controls.forEach(button=>{if(button)button.disabled=true;});
      badge.textContent='LOCKED';status.textContent=message;
      blockers.replaceChildren();
      for(const reason of reasons){const item=doc.createElement('li');item.textContent=reason;blockers.appendChild(item);}
    }
    async function refresh(){
      try{
        const response=await request('/api/manual/status',{cache:'no-store',signal:win.AbortSignal.timeout(3000)});
        if(!response.ok)throw new Error('Manual control status unavailable');
        const data=await response.json();
        if(data.physical_output_enabled!==false || data.hardware_stop_available!==false ||
           data.phase!=='locked' || !Array.isArray(data.blockers) ||
           !data.blockers.every(reason=>typeof reason==='string'))throw new Error('Unexpected controller status');
        lock('Physical driving locked · '+data.reason,data.blockers);
        if(stop)stop.disabled=data.software_stop_supported!==true;
      }catch(error){lock('Driving locked · Controller status unavailable. Stop state unknown.');if(stop)stop.disabled=false;}
    }
    async function cancel(){
      if(!stop)return;
      status.textContent='Sending STOP cancellation request…';
      try{
        const response=await request('/api/manual/stop',{method:'POST',headers:{'Content-Type':'application/json','X-Toto-Request':'1'},body:'{}',signal:win.AbortSignal.timeout(1500)});
        const data=await response.json();
        status.textContent=response.status===202 && data.stop_request_accepted===true && data.physical_stop_confirmed===false
          ?'STOP requested. This acknowledgement does not confirm a physical stop.'
          :'No STOP acknowledgement. Stop state unknown; use a physical cutoff if needed.';
      }catch(error){status.textContent='STOP could not be acknowledged. Stop state unknown; use a physical cutoff if needed.';}
    }
    if(stop)stop.addEventListener('click',cancel);
    lock('Physical driving locked · Checking controller status.');
    win.addEventListener('blur',()=>lock('Physical driving locked · Window unfocused.'));
    doc.addEventListener('visibilitychange',()=>{if(doc.hidden)lock('Physical driving locked · Tab hidden.');else refresh();});
    refresh();win.setInterval(()=>{if(!doc.hidden)refresh();},3000);
    return {refresh,cancel};
  }
  if(typeof module!=='undefined' && module.exports)module.exports={mountManualPad};
  if(root.document)mountManualPad(root.document,root);
})(typeof window==='undefined'?globalThis:window);
