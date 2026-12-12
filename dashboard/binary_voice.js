/* Pure Binary motif schedules. No audio APIs, side effects, or persistence. */
(()=>{
'use strict';
const motifs={
  delighted:[[660,770],[770,990],[990,840],[840,1100]],
  curious:[[440,560],[560,440],[660,780]],
  content:[[520,520],[440,500],[520,440]],
  calm:[[440,440],[440,420],[390,390]],
  uncertain:[[390,330],[330,390],[300,260]],
  sleepy:[[330,270],[270,220],[220,200]],
};
function getPattern(mood){
  const pairs=Object.prototype.hasOwnProperty.call(motifs,mood)?motifs[mood]:motifs.calm;
  return pairs.map((pair,index)=>({start:+(index*.2).toFixed(3),duration:.18,startHz:pair[0],endHz:pair[1],gain:.035}));
}
if(typeof module!=='undefined'&&module.exports)module.exports={getPattern};
else window.BinaryVoice={getPattern};
})();
