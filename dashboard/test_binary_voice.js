const test=require('node:test'),assert=require('node:assert/strict');
const {getPattern}=require('./binary_voice.js');
const moods=['calm','curious','content','delighted','uncertain','sleepy'];

test('original mood motifs have bounded duration, digital gain, and frequency',()=>{
  for(const mood of moods){
    const notes=getPattern(mood);
    assert(notes.length>=3&&notes.length<=6);
    let end=0;
    for(const note of notes){
      for(const value of Object.values(note))assert(Number.isFinite(value));
      assert(note.start>=end-1e-9);
      assert(note.duration>0&&note.duration<=.3);
      assert(note.startHz>=100&&note.startHz<=2000&&note.endHz>=100&&note.endHz<=2000);
      assert(note.gain>0&&note.gain<=.035);
      end=note.start+note.duration;
    }
    assert(end<=1.2);
  }
});
test('moods have distinct repeatable patterns including original pitch sweeps',()=>{
  assert.equal(new Set(moods.map(m=>JSON.stringify(getPattern(m)))).size,moods.length);
  for(const mood of moods){
    assert.deepEqual(getPattern(mood),getPattern(mood));
    assert(getPattern(mood).some(n=>n.startHz!==n.endHz));
  }
});
test('caller edits cannot mutate future patterns',()=>{
  const before=getPattern('curious');
  const changed=getPattern('curious');changed[0].gain=1;changed.push({});
  assert.deepEqual(getPattern('curious'),before);
});
test('unrecognized or prototype-like mood names use the calm fallback',()=>{
  for(const value of ['constructor','__proto__','toString','unknown','',undefined,null]){
    assert.deepEqual(getPattern(value),getPattern('calm'));
  }
});
