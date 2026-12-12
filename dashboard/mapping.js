// Read-only occupancy preview: no motion controls or command requests.
(()=>{
  const status=document.getElementById('mapping-status'),canvas=document.getElementById('map');
  let grid=null,fetched=0;
  function draw(){
    const ctx=canvas.getContext('2d');ctx.fillStyle='#182833';ctx.fillRect(0,0,canvas.width,canvas.height);
    if(!grid)return;
    const {width:w,height:h,cells}=grid;
    if(!Number.isInteger(w)||!Number.isInteger(h)||w*h!==cells.length||w*h>1000000)return;
    const off=document.createElement('canvas');off.width=w;off.height=h;
    const oc=off.getContext('2d'),pixels=oc.createImageData(w,h);
    for(let y=0;y<h;y++)for(let x=0;x<w;x++){
      const value=cells[y*w+x],i=((h-1-y)*w+x)*4;
      const shade=value<0?65:Math.round(240-210*Math.min(100,Math.max(0,value))/100);
      pixels.data[i]=pixels.data[i+1]=pixels.data[i+2]=shade;pixels.data[i+3]=255;
    }
    oc.putImageData(pixels,0,0);const scale=Math.min(canvas.width/w,canvas.height/h);
    ctx.imageSmoothingEnabled=false;ctx.drawImage(off,(canvas.width-w*scale)/2,(canvas.height-h*scale)/2,w*scale,h*scale);
  }
  function label(){
    const serialNote=document.getElementById('serial-health');
    if(serialNote){const o=latest?.odometry_preview,h=o?.result?.continuous?.serial_health;
      serialNote.textContent=h&&o.age_s<2&&performance.now()-observedOdomAt<2000?
        `Serial observer: ${h.reads} successful reads · ${h.errors} unrecovered errors · ${h.reconnects} recovered empty replies (since watcher start)${h.last_error?' · Last error: '+h.last_error:''}`:'';}
    const sessionNote=document.getElementById('stationary-session');
    if(sessionNote){const o=latest?.odometry_preview,c=o?.result?.continuous,b=c?.battery;
      const fresh=o&&o.age_s<2&&performance.now()-observedOdomAt<2000;
      sessionNote.textContent=fresh&&c?.stationary_only?
        `${c.valid_for_test?'Stationary SAFE session':'Stationary session halted'} · movement tests blocked${c.valid_for_test?' · '+Math.ceil(c.remaining_s/60)+' min maximum remaining':''}${b?' · '+(c.valid_for_test?'Battery ':'Last verified battery ')+(b.voltage_mv/1000).toFixed(2)+' V · '+Math.round(100*b.charge_mah/b.capacity_mah)+'% reported · '+b.temperature_c+'°C':''}. Power-down requested at ≤20% reported charge or ≤13.0 V, and on any fault or session end. Software protection, not a battery disconnect.`:'';}
    const networkNote=document.getElementById('connection-events');
    if(networkNote){const counts=latest?.connection_events?.counts;
      networkNote.textContent=counts?.browser_rejected_certificate?
        `Browser certificate rejections since server start: ${counts.browser_rejected_certificate}. Some clients have not trusted this robot’s local certificate. Encryption remains enabled.`:'';}
    const s=latest?.mapping,d=s?.result;
    const fresh=s&&s.age_s<2&&performance.now()-observedOdomAt<2000;
    if(paused){status.textContent='Screen paused · map frozen';return;}
    if(!fresh){status.textContent='No fresh mapping status · map frozen';return;}
    if(grid&&grid.session!==d.session){grid=null;draw();}
    if(d.phase!=='mapping'){status.textContent=`${d.phase}: ${d.reason} · map frozen`;return;}
    const age=grid?grid.age_s+(performance.now()-fetched)/1000:Infinity;
    status.textContent=grid&&age<8?`Experimental live map · ${(grid.width*grid.resolution).toFixed(1)} × ${(grid.height*grid.resolution).toFixed(1)} m · ${(grid.resolution*100).toFixed(0)} cm/cell · ${d.scans_incorporated??'?'} incorporated scans`:'Mapping active · waiting for fresh map';
  }
  async function poll(){
    if(!paused&&!document.hidden){try{
      const r=await fetch('/api/map',{cache:'no-store',signal:AbortSignal.timeout(4000)});
      if(!r.ok)throw Error();const value=await r.json();
      if(value&&value.session===latest?.mapping?.result?.session){grid=value;fetched=performance.now();draw();}
    }catch{status.textContent='Map connection lost · frozen';}}
    label();setTimeout(poll,2000);
  }
  draw();setInterval(label,500);poll();
})();
