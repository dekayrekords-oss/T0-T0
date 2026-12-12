// node app/src/test/js/house3d_core_test.js
'use strict';
const assert = require('assert');
const C = require('../../main/assets/house3d_core.js');
let n = 0; const ok = (name, fn) => { fn(); n++; console.log('ok', name); };
const near = (a, b, e) => Math.abs(a - b) <= (e || 1e-4);

ok('a file round-trips: count, header, positions, colours', () => {
  const buf = C.encode([{ p: [1, 2, 0.5], s: [0.1, 0.2, 0.3], c: [10, 20, 30, 255] }, { p: [-1, 0, 2], s: [0.05, 0.05, 0.05], c: [200, 100, 50, 128], q: [0.7071, 0, 0, 0.7071] }], { name: 'Home', eye_height_m: 0.8 });
  const m = C.parse(buf);
  assert.strictEqual(m.count, 2); assert.strictEqual(m.meta.name, 'Home'); assert.strictEqual(m.meta.eye_height_m, 0.8);
  assert.ok(near(m.pos[3], -1) && near(m.pos[5], 2));
  assert.deepStrictEqual([...m.col.slice(4, 8)], [200, 100, 50, 128]);
  assert.ok(near(m.geo[0], 1) && near(m.geo[1], 2) && near(m.geo[2], 0.5));
});
ok('covariance: an unrotated blob is its sizes squared', () => {
  const m = C.parse(C.encode([{ p: [0, 0, 0], s: [0.1, 0.2, 0.3], c: [1, 1, 1, 255] }], {}));
  assert.ok(near(m.geo[4], 0.01) && near(m.geo[8], 0.04) && near(m.geo[10], 0.09) && near(m.geo[5], 0) && near(m.geo[6], 0) && near(m.geo[9], 0));
});
ok('covariance: a quarter turn about z swaps x and y', () => {
  const m = C.parse(C.encode([{ p: [0, 0, 0], s: [0.5, 0.1, 0.1], c: [1, 1, 1, 255], q: [Math.SQRT1_2, 0, 0, Math.SQRT1_2] }], {}));
  assert.ok(near(m.geo[4], 0.01, 2e-3) && near(m.geo[8], 0.25, 6e-3), [m.geo[4], m.geo[8]].join());
});
ok('bare records with no header are read too', () => {
  const full = C.encode([{ p: [3, 4, 5], s: [1, 1, 1], c: [9, 9, 9, 9] }], {});
  const m = C.parse(full.slice(full.byteLength - 32));
  assert.strictEqual(m.count, 1); assert.ok(near(m.pos[0], 3));
});
ok('damaged and foreign files are refused with a plain sentence', () => {
  const full = C.encode([{ p: [0, 0, 0], s: [1, 1, 1], c: [1, 1, 1, 1] }, { p: [0, 0, 0], s: [1, 1, 1], c: [1, 1, 1, 1] }], { name: 'x' });
  assert.throws(() => C.parse(full.slice(0, full.byteLength - 10)), /cut short/);
  assert.throws(() => C.parse(new Uint8Array([1, 2, 3]).buffer), /not a 3D house file/);
  assert.throws(() => C.parse('nope'), /did not arrive as data/);
  const v2 = full.slice(0); new DataView(v2).setUint32(4, 2, true);
  assert.throws(() => C.parse(v2), /newer kind/);
});
ok('a phone with a small limit keeps the first (most important) blobs', () => {
  const s = []; for (let i = 0; i < 10; i++) s.push({ p: [i, 0, 0], s: [1, 1, 1], c: [1, 1, 1, 255] });
  const m = C.parse(C.encode(s, {}), 4);
  assert.strictEqual(m.count, 4); assert.strictEqual(m.total, 10); assert.ok(near(m.pos[9], 3));
});
ok('not-a-number blobs keep their slot but draw nothing', () => {
  const m = C.parse(C.encode([{ p: [NaN, 0, 0], s: [1, 1, 1], c: [5, 5, 5, 255] }, { p: [1, 1, 1], s: [1, 1, 1], c: [5, 5, 5, 255] }], {}));
  assert.strictEqual(m.count, 2); assert.strictEqual(m.bad, 1); assert.strictEqual(m.col[3], 0); assert.strictEqual(m.col[7], 255);
});
ok('bounds ignore a few far-away strays', () => {
  const s = []; for (let i = 0; i < 400; i++) s.push({ p: [(i % 20) * 0.5, Math.floor(i / 20) * 0.5, 1], s: [0.1, 0.1, 0.1], c: [1, 1, 1, 255] });
  s.push({ p: [900, 900, 900], s: [0.1, 0.1, 0.1], c: [1, 1, 1, 255] });
  const b = C.parse(C.encode(s, {})).bounds;
  assert.ok(b.max[0] < 20 && b.max[2] < 20, JSON.stringify(b));
});
ok('depth order: farthest first, behind the camera left out, every kept blob once', () => {
  const sort = C.sorterFactory();
  const cam = { tx: 0, ty: 0, tz: 0, az: 0, el: 0.3, dist: 10, fp: false }, v = C.viewOf(cam);
  const N = 5000, pos = new Float32Array(N * 3);
  let seed = 7; const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
  for (let i = 0; i < N * 3; i++) pos[i] = (rnd() - 0.5) * 40;
  const out = sort(pos, N, v[2], v[6], v[10], v[14], 0.05);
  const depth = i => -(v[2] * pos[i * 3] + v[6] * pos[i * 3 + 1] + v[10] * pos[i * 3 + 2] + v[14]);
  const kept = [...Array(N).keys()].filter(i => depth(i) > 0.05);
  assert.strictEqual(out.length, kept.length); assert.ok(out.length < N && out.length > 0);
  assert.strictEqual(new Set(out).size, out.length);
  const span = Math.max(...kept.map(depth)) - Math.min(...kept.map(depth));
  for (let k = 1; k < out.length; k++) assert.ok(depth(out[k]) <= depth(out[k - 1]) + span / 60000, 'out of order at ' + k);
  assert.strictEqual(sort(pos, 0, v[2], v[6], v[10], v[14], 0.05).length, 0);
});
ok('the sorter is self-contained (its text runs on its own, as in the worker)', () => {
  const sort = new Function('return (' + C.sorterFactory.toString() + ')()')();
  const out = sort(new Float32Array([0, 5, 0, 0, 1, 0]), 2, 0, -1, 0, 0, 0.05);
  assert.deepStrictEqual([...out], [0, 1]);
});
ok('camera: orbit looks at its target, and the target lands mid-screen', () => {
  const cam = { tx: 2, ty: -1, tz: 0.5, az: 0.7, el: 0.9, dist: 6, fp: false };
  const p = C.projectPoint(cam, 1, 800, 600, 2, -1, 0.5);
  assert.ok(near(p[0], 400, 1e-3) && near(p[1], 300, 1e-3) && near(p[2], 6, 1e-4));
});
ok('camera: az 0 looks along +y in both modes, and up is up on screen', () => {
  const orbit = { tx: 0, ty: 0, tz: 0, az: 0, el: 0.4, dist: 5, fp: false };
  assert.ok(C.eyeTarget(orbit).eye[1] < 0);
  const right = C.projectPoint(orbit, 1, 800, 600, 1, 0, 0), up = C.projectPoint(orbit, 1, 800, 600, 0, 0, 1);
  assert.ok(right[0] > 400 && up[1] < 300);
  const fp = { tx: 0, ty: 0, tz: 1, az: 0, el: 0, dist: 1, fp: true };
  const ahead = C.projectPoint(fp, 1, 800, 600, 0, 4, 1), behind = C.projectPoint(fp, 1, 800, 600, 0, -4, 1);
  assert.ok(near(ahead[0], 400, 1e-3) && near(ahead[1], 300, 1e-3) && behind === null);
});
ok("Toto's eyes: yaw 0 looks along +x, a quarter turn looks along +y", () => {
  const a = C.totoCamera({ x: 1, y: 2, yaw: 0 }, 0.8), ta = C.eyeTarget(a);
  assert.ok(near(ta.target[0] - ta.eye[0], 1) && near(ta.target[1] - ta.eye[1], 0) && near(ta.eye[2], 0.8));
  const b = C.eyeTarget(C.totoCamera({ x: 0, y: 0, yaw: Math.PI / 2 }, 0));
  assert.ok(near(b.target[1] - b.eye[1], 1) && near(b.eye[2], 0.75));
});
ok('a blob looks bigger near than far, and a long blob looks long the right way', () => {
  const cam = { tx: 0, ty: 0, tz: 0, az: 0, el: Math.PI / 2 - 0.001, dist: 5, fp: false }, v = C.viewOf(cam);   // straight down, +y up the screen
  const round = [0.01, 0, 0, 0.01, 0, 0.01];
  const nearB = C.projectBlob(v, 1, 800, 600, [0, 0, 2], round), farB = C.projectBlob(v, 1, 800, 600, [0, 0, 0], round);
  assert.ok(Math.hypot(...nearB.major) > Math.hypot(...farB.major) * 1.5);
  const alongX = C.projectBlob(v, 1, 800, 600, [0, 0, 0], [0.25, 0, 0, 0.0001, 0, 0.0001]);
  assert.ok(Math.abs(alongX.major[0]) > Math.abs(alongX.major[1]) * 20 && Math.hypot(...alongX.major) > Math.hypot(...alongX.minor) * 5);
  const f = 300 / Math.tan(0.5);
  assert.ok(near(Math.hypot(...alongX.major), Math.sqrt(0.25 * (f / 5) ** 2 + 0.3), 0.5));
  const alongY = C.projectBlob(v, 1, 800, 600, [0, 0, 0], [0.0001, 0, 0, 0.25, 0, 0.0001]);
  assert.ok(Math.abs(alongY.major[1]) > Math.abs(alongY.major[0]) * 20);
});
ok('the whole-house view contains the whole house', () => {
  const b = { min: [-3, -2.5, 0], max: [6, 4, 2.4] };
  for (const aspect of [0.6, 1.5]) {
    const cam = C.fitCamera(b, 55 * Math.PI / 180, aspect), W = 600 * aspect, H = 600;
    for (const x of [b.min[0], b.max[0]]) for (const y of [b.min[1], b.max[1]]) {
      const p = C.projectPoint(cam, 55 * Math.PI / 180, W, H, x, y, 0);
      assert.ok(p && p[0] > -1 && p[0] < W + 1 && p[1] > -1 && p[1] < H + 1, 'corner off screen ' + [aspect, x, y, p]);
    }
  }
});
console.log(n + ' passed');
