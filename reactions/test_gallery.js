'use strict';
const assert = require('assert');
const gallery = require('./gallery.js');
class Emitter {
  constructor() { this.listeners = {}; this.value = ''; this.children = []; this.checked = false; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  removeEventListener(n, f) { this.listeners[n] = (this.listeners[n] || []).filter(x => x !== f); }
  emit(n) { (this.listeners[n] || []).slice().forEach(f => f({ type: n })); }
  replaceChildren() { this.children = []; this.value = ''; }
  appendChild(e) { this.children.push(e); }
  getContext() { return new Proxy({}, { get: (_, prop) => prop === 'drawImage' ? (...x) => { this.draw = x; } : () => {} }); }
}
function fixture() {
  const els = Object.fromEntries(['family', 'reaction', 'face', 'body', 'details', 'quiet', 'play', 'status'].map(id => [id, new Emitter()]));
  const win = new Emitter(), doc = new Emitter(), audio = [], images = [], scheduled = new Map(), timers = new Map();
  doc.hidden = false; doc.defaultView = win; doc.getElementById = id => els[id]; doc.createElement = () => new Emitter();
  win.performance = { now: () => 100 }; let counter = 0;
  win.requestAnimationFrame = f => { scheduled.set(++counter, f); return counter; };
  win.cancelAnimationFrame = id => scheduled.delete(id);
  win.setTimeout = f => { timers.set(++counter, f); return counter; };
  win.clearTimeout = id => timers.delete(id);
  win.Image = class { constructor() { images.push(this); } set src(value) { this.url = value; } };
  win.Audio = class {
    constructor(src) { this.src = src; this.paused = false; this.currentTime = 0; audio.push(this); }
    pause() { this.paused = true; }
    removeAttribute() { this.src = ''; }
    load() {}
    play() { return new Promise((resolve, reject) => { this.resolve = resolve; this.reject = reject; }); }
  };
  const body = { motif: 'nod', keyframes: [
    { at_ms: 0, head_yaw_deg: 0, head_pitch_deg: 0 },
    { at_ms: 600, head_yaw_deg: 4, head_pitch_deg: -2 },
    { at_ms: 1200, head_yaw_deg: 0, head_pitch_deg: 0 }] };
  const rows = ['a-01', 'a-02', 'b-01'].map(id => ({ id, family: id[0], label: id + ' label', duration_ms: 1200,
    body_gesture: body, display: { color: '#65f4ef' } }));
  const app = gallery.createGallery({ reactions: rows }, doc);
  const load = () => images[images.length - 1].onload();
  return { els, win, doc, audio, images, scheduled, timers, rows, app, load };
}
let passed = 0;
async function test(name, run) { await run(); passed++; console.log('PASS ' + name); }
(async function () {
  await test('asset path / missing document', () => {
    assert.equal(gallery.assetPath('a reaction', 'wav'), 'assets/a%20reaction.wav');
    assert.equal(gallery.createGallery({}, null).list.length, 0);
  });
  await test('default quiet / selection preserved / family filter', () => {
    const f = fixture(); f.load(); assert(f.els.quiet.checked); assert.equal(f.audio.length, 0);
    f.els.reaction.value = 'a-02'; f.els.reaction.emit('change'); f.load();
    assert.equal(f.els.reaction.value, 'a-02'); assert(f.els.details.textContent.includes('a-02 label'));
    f.els.family.value = 'b'; f.els.family.emit('change');
    assert.equal(f.els.reaction.value, 'b-01'); assert.equal(f.els.reaction.children.length, 1); f.app.dispose();
  });
  await test('explicit sound / quiet replay silent / single audio', () => {
    const f = fixture(); f.els.play.emit('click'); f.load(); assert.equal(f.audio.length, 0);
    f.els.quiet.checked = false; f.els.play.emit('click'); f.load(); assert.equal(f.audio.length, 1);
    f.els.play.emit('click'); f.load(); assert(f.audio[0].paused); assert.equal(f.audio.length, 2); f.app.dispose();
  });
  await test('selection quiet hidden pagehide dispose cancel', () => {
    for (const action of ['selection', 'quiet', 'hidden', 'pagehide', 'dispose']) {
      const f = fixture(); f.els.quiet.checked = false; f.els.play.emit('click'); f.load();
      if (action === 'selection') f.els.reaction.emit('change');
      if (action === 'quiet') { f.els.quiet.checked = true; f.els.quiet.emit('change'); }
      if (action === 'hidden') { f.doc.hidden = true; f.doc.emit('visibilitychange'); }
      if (action === 'pagehide') f.win.emit('pagehide');
      if (action === 'dispose') f.app.dispose();
      assert(f.audio[0].paused, action);
      if (action !== 'selection') assert.equal(f.scheduled.size, 0, action);
      f.app.dispose(); f.els.play.emit('click'); assert.equal(f.audio.length, 1);
    }
  });
  await test('stale image load cannot start audio or frames', () => {
    const f = fixture(); f.els.quiet.checked = false; f.els.play.emit('click'); const old = f.images.at(-1);
    f.els.reaction.value = 'a-02'; f.els.reaction.emit('change'); old.onload();
    assert.equal(f.audio.length, 0); assert.equal(f.scheduled.size, 0); f.app.dispose();
  });
  await test('hidden blocks / showing never restarts', () => {
    const f = fixture(); f.doc.hidden = true; f.doc.emit('visibilitychange');
    f.els.quiet.checked = false; f.els.play.emit('click'); assert.equal(f.audio.length, 0);
    f.doc.hidden = false; f.doc.emit('visibilitychange'); assert.equal(f.audio.length, 0); f.app.dispose();
  });
  await test('old rejection cannot cancel new sound', async () => {
    const f = fixture(); f.els.quiet.checked = false; f.els.play.emit('click'); f.load(); const old = f.audio[0];
    f.els.play.emit('click'); f.load(); old.reject(new Error('late old error')); await Promise.resolve();
    assert(!f.audio[1].paused); f.audio[1].reject(new Error('blocked')); await Promise.resolve();
    assert(f.audio[1].paused); f.app.dispose();
  });
  await test('constructor / play exceptions are contained', () => {
    for (const kind of ['constructor', 'play']) {
      const f = fixture(); f.els.quiet.checked = false;
      f.win.Audio = class { constructor() { if (kind === 'constructor') throw Error('no media'); } play() { throw Error('no play'); } pause() {} removeAttribute() {} load() {} };
      f.els.play.emit('click'); f.load(); assert.equal(f.els.status.textContent, 'Sound could not start. Showing silent preview.'); f.app.dispose();
    }
  });
  await test('one-shot frame/model at final neutral', () => {
    const f = fixture(); f.load(); const callback = [...f.scheduled.values()][0]; f.scheduled.clear(); callback(1300);
    assert.equal(f.els.face.draw[1], 12 * 240); assert.equal(f.scheduled.size, 0);
    assert.deepEqual(gallery.modelPose(f.rows[0], 1200), { yaw: 0, pitch: 0 }); f.app.dispose();
  });
  await test('delayed playback waits for actual playing onset', () => {
    const f = fixture(); f.els.quiet.checked = false; f.els.play.emit('click'); f.load();
    assert.equal(f.scheduled.size, 0); assert.equal(f.timers.size, 1);
    f.win.performance.now = () => 800;
    f.audio[0].currentTime = .02; f.audio[0].onplaying();
    assert.equal(f.scheduled.size, 1); assert.equal(f.timers.size, 0);
    assert.equal(f.els.face.draw[1], 0); f.app.dispose();
  });
  await test('play-start deadline cancels late audio before silent fallback', () => {
    const f = fixture(); f.els.quiet.checked = false; f.els.play.emit('click'); f.load();
    const late = f.audio[0].onplaying; [...f.timers.values()][0]();
    assert(f.audio[0].paused); assert.equal(f.scheduled.size, 1);
    late(); assert.equal(f.scheduled.size, 1); f.app.dispose();
  });
  await test('cancellation removes playback-start deadline', () => {
    const f = fixture(); f.els.quiet.checked = false; f.els.play.emit('click'); f.load();
    f.doc.hidden = true; f.doc.emit('visibilitychange');
    assert.equal(f.timers.size, 0); f.app.dispose();
  });
  console.log('gallery tests: ' + passed + ' passed');
}()).catch(error => { console.error(error); process.exitCode = 1; });
