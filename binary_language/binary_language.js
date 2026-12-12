/* Browser/Node port of binary_language/render.py. Pure: returns samples only.
   Needs the exported data {shapes, levels, emotions, words}. */
(()=>{
'use strict';
const RATE=48000, CEILING=0.08, BASE_HZ=620, WORD_GAP_MS=150;
function create(data){
  const byId=new Map(data.words.map(w=>[w.id,w]));
  function params(emotion,intensity=1){
    const n=data.emotions.neutral, t=data.emotions[emotion];
    if(!t) throw new Error('unknown emotion '+emotion);
    const out={}; for(const k in n) out[k]=n[k]+(t[k]-n[k])*intensity; return out;
  }
  function contourAt(pts,t){
    if(pts.length===1) return pts[0];
    const pos=t*(pts.length-1), i=Math.min(Math.floor(pos),pts.length-2);
    let f=pos-i; f=f*f*(3-2*f); return pts[i]+(pts[i+1]-pts[i])*f;
  }
  function plan(ids,emotion='neutral',intensity=1,question=false){
    const p=params(emotion,intensity), syl=[];
    ids.forEach((id,w)=>{const word=byId.get(id); if(!word) throw new Error('unknown word '+id);
      word.syllables.forEach(s=>syl.push([w,s.shape,s.level]));});
    const out=[]; let at=0;
    syl.forEach(([w,shape,level],n)=>{
      const [durMs,contour,texture]=data.shapes[shape];
      const dur=durMs/p.tempo, progress=n/Math.max(1,syl.length-1);
      const base=data.levels[level]+p.pitch_st+p.slope_st*progress+(n%2?p.swing_st:-p.swing_st)*0.5;
      const pts=contour.map(c=>base+c*p.contour);
      if(n===syl.length-1) pts[pts.length-1]+=p.tail_st+(question?6:0);
      if(n&&syl[n-1][0]!==w) at+=WORD_GAP_MS/p.tempo; else if(n) at+=p.gap_ms;
      out.push({start_ms:at,duration_ms:dur,shape,texture,contour_st:pts}); at+=dur;
    });
    return out;
  }
  function render(ids,emotion='neutral',intensity=1,question=false){
    const p=params(emotion,intensity), sched=plan(ids,emotion,intensity,question);
    const last=sched[sched.length-1];
    const len=Math.ceil((last.start_ms+last.duration_ms)/1000*RATE)+1, out=new Float32Array(len);
    const gain=CEILING*Math.min(1,p.gain)*0.92;
    sched.forEach((s,k)=>{
      const start=Math.floor(s.start_ms/1000*RATE), n=Math.max(1,Math.floor(s.duration_ms/1000*RATE));
      const attack=Math.max(1,Math.min(Math.floor(n/4),Math.floor(0.006*RATE)));
      const release=Math.max(1,Math.min(Math.floor(n/3),Math.floor(0.025*RATE)));
      let phase=0, seed=(Math.imul(0x9E3779B1,k+1)>>>0);
      for(let i=0;i<n;i++){
        const t=i/n, secs=i/RATE; let st=contourAt(s.contour_st,t);
        if(p.vibrato_hz) st+=p.vibrato_st*Math.sin(2*Math.PI*p.vibrato_hz*secs);
        if(p.jitter) st+=p.jitter*0.6*Math.sin(2*Math.PI*23*secs+k)*Math.sin(2*Math.PI*7*secs);
        if(s.texture==='vibrato') st+=1.5*Math.sin(2*Math.PI*14*secs);
        else if(s.texture==='trill') st+=Math.floor(secs*44)%2?4:0;
        let freq=BASE_HZ*Math.pow(2,st/12);
        if(s.texture==='buzz') freq*=1+0.08*Math.sin(2*Math.PI*30*secs);
        phase+=2*Math.PI*freq/RATE;
        let v;
        if(s.texture==='noise'){seed=(Number((1103515245n*BigInt(seed)+12345n)&0x7FFFFFFFn)); v=(seed/0x3FFFFFFF-1)*0.7;}
        else{
          let b=p.bright+(s.texture==='buzz'?0.35:0)-(s.texture==='round'?0.2:0); b=Math.min(1,Math.max(0,b));
          v=Math.sin(phase)*(1-b*0.5)+Math.sin(2*phase)*b*0.3+Math.sin(3*phase)*b*0.2;
          if(s.texture==='bubble') v*=0.75+0.25*Math.sin(2*Math.PI*18*secs);
        }
        const env=Math.min(1,i/attack,(n-i)/release);
        if(start+i<len) out[start+i]+=v*env;
      }
    });
    for(let i=0;i<len;i++) out[i]=Math.max(-1,Math.min(1,out[i]))*gain;
    return out;
  }
  return {RATE,plan,render,params};
}
if(typeof module!=='undefined'&&module.exports) module.exports={create};
else window.TotoBinary={create};
})();
