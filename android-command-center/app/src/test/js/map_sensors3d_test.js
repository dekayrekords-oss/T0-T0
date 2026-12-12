// Node tests for map_sensors3d.js:  node app/src/test/js/map_sensors3d_test.js
'use strict';
const assert = require('assert');
const path = require('path');
const S = require(path.join(__dirname, '../../main/assets/map_sensors3d.js'));

let passed = 0;
const test = (name, fn) => { fn(); passed++; console.log('ok  -', name); };
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg || ''} expected ${b} ± ${eps}, got ${a}`);
const seeded = seed => () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);

// Synthetic Kinect frame: camera at height H, pitched by tiltDeg (+ up), looking at a floor and a wall
// D metres ahead that is wallH tall.  Encoded exactly like server.py (TURBO of 255*(1-mm/5000)).
function synthFrame({ W = 160, Hpx = 120, H = 0.42, tiltDeg = -12, D = 2.2, wallH = 1.2, noise = 3, rng = seeded(7) }) {
  const t = tiltDeg * Math.PI / 180, n = [0, -Math.cos(t), Math.sin(t)], f = [0, Math.sin(t), Math.cos(t)];
  const fx = 580 * W / 640, fy = 580 * Hpx / 480, cx = 319.5 * W / 640, cy = 239.5 * Hpx / 480;
  const data = new Uint8ClampedArray(W * Hpx * 4);
  for (let v = 0; v < Hpx; v++) for (let u = 0; u < W; u++) {
    const us = (u + 0.5) * 640 / W - 0.5, vs = (v + 0.5) * 480 / Hpx - 0.5;
    const r = [(us - 319.5) / 580, (vs - 239.5) / 580, 1];
    const nr = n[0] * r[0] + n[1] * r[1] + n[2] * r[2], fr = f[0] * r[0] + f[1] * r[1] + f[2] * r[2];
    let s = Infinity;
    if (nr < -1e-6) s = Math.min(s, -H / nr);
    if (fr > 1e-6) { const sw = D / fr, hw = H + sw * nr; if (hw >= 0 && hw <= wallH) s = Math.min(s, sw); }
    const p = (v * W + u) * 4;
    if (!Number.isFinite(s)) { data[p + 3] = 255; continue; }
    const mm = s * r[2] * 1000;                       // Kinect depth = z, not range
    if (mm >= 5000) { data[p + 3] = 255; continue; }
    const [R, G, B] = S.mmToRgb(mm);
    const j = () => Math.round((rng() * 2 - 1) * noise);
    data[p] = R + j(); data[p + 1] = G + j(); data[p + 2] = B + j(); data[p + 3] = 255;
  }
  return { width: W, height: Hpx, data };
}

test('TURBO colour -> millimetres round trip stays within one colour step', () => {
  for (const mm of [500, 900, 1500, 2200, 3100, 4200]) near(S.rgbToMm(...S.mmToRgb(mm)), mm, 5000 / 255 / 2 + 1, `${mm}mm`);
  assert.strictEqual(S.rgbToMm(0, 0, 0), 0);
});

test('decoding survives JPEG-like colour noise', () => {
  const rng = seeded(3);
  for (const mm of [700, 1800, 3300]) {
    const [r, g, b] = S.mmToRgb(mm), j = () => Math.round((rng() * 2 - 1) * 6);
    near(S.rgbToMm(r + j(), g + j(), b + j()), mm, 80, `${mm}mm noisy`);
  }
});

test('floor fit recovers camera height and tilt from a real-looking frame', () => {
  for (const [H, tilt] of [[0.42, -12], [0.39, -5], [0.5, -20]]) {
    const pts = S.depthToPoints(synthFrame({ H, tiltDeg: tilt }), 640, 480);
    const fl = S.fitFloor(pts, { rng: seeded(11) });
    assert.ok(fl, 'floor found');
    near(fl.d, H, 0.03, 'height');
    near(Math.atan2(fl.n[2], -fl.n[1]) * 180 / Math.PI, tilt, 1.5, 'tilt');
  }
});

test('no floor in view -> null, and the nominal tilt-motor floor is used instead', () => {
  const pts = S.depthToPoints(synthFrame({ tiltDeg: 25, D: 1.0, wallH: 3 }), 640, 480);
  const fl = S.fitFloor(pts, { rng: seeded(5) });
  assert.ok(fl === null || fl.d > 0.12);
  const nom = S.nominalFloor(-9.5);
  near(nom.d, S.KINECT.nominalHeightM, 1e-9); near(Math.hypot(...nom.n), 1, 1e-9);
});

test('world projection puts the wall at the right distance and height, floor at 0', () => {
  // tilt +5 deg so the 1.2 m wall top is inside the Kinect's ~45 deg vertical view at 2.2 m
  const H = 0.42, D = 2.2, wallH = 1.2;
  const pts = S.depthToPoints(synthFrame({ H, D, wallH, tiltDeg: 5, noise: 0 }), 640, 480);
  const fl = S.fitFloor(pts, { rng: seeded(2) });
  const pose = { x: 1, y: 2, yaw: Math.PI / 2 };          // facing +Y
  const w = S.opticalToWorld(pts, fl, pose);
  let wallTop = 0, floorErr = 0, nFloor = 0, wallY = [];
  for (let i = 0; i < w.length; i += 3) {
    const fwd = w[i + 1] - pose.y;
    if (Math.abs(fwd - (S.KINECT.forwardM + D)) < 0.06) { wallTop = Math.max(wallTop, w[i + 2]); wallY.push(fwd); }
    else if (fwd < S.KINECT.forwardM + D - 0.2) { floorErr = Math.max(floorErr, Math.abs(w[i + 2])); nFloor++; }
  }
  assert.ok(nFloor > 100 && wallY.length > 100);
  near(floorErr, 0, 0.05, 'floor height');
  near(wallTop, wallH, 0.08, 'wall top');
});

test('voxels confirm repeated geometry and give column heights', () => {
  const vm = new S.VoxelMap(0.05);
  const wall = [];
  for (let z = 0.06; z <= 1.2; z += 0.05) for (let x = 0; x < 1; x += 0.05) wall.push(x + 0.01, 3.01, z);
  vm.add(wall); assert.strictEqual(vm.solid(2).length, 0, 'one frame is not confirmed');
  vm.add(wall); assert.ok(vm.solid(2).length > 0);
  const cols = vm.columnHeights(2); let top = 0; for (const h of cols.values()) top = Math.max(top, h);
  near(top, 1.2, 0.06);
  vm.add([0, 0, 0.01, 0, 0, 9]);                       // floor and ceiling noise ignored
  assert.ok(![...vm.cells.keys()].some(k => k.endsWith(',0') || Number(k.split(',')[2]) > 60));
});

test('voxel map respects its size cap', () => {
  const vm = new S.VoxelMap(0.05, 100), pts = [];
  for (let i = 0; i < 500; i++) pts.push(i * 0.05 + 0.01, 0.01, 0.5);
  vm.add(pts); assert.strictEqual(vm.count, 100);
});

test('rgbToMm rejects off-palette JPEG black-blended halo colours', () => {
  const [r, g, b] = S.mmToRgb(1600);
  // 40% blended with black gives a dark off-palette pixel (bestD > 500)
  assert.strictEqual(S.rgbToMm(Math.round(r * 0.4), Math.round(g * 0.4), Math.round(b * 0.4)), 0);
  assert.strictEqual(S.rgbToMm(20, 15, 10), 0);
});

test('depthToPoints rejects isolated 1-pixel spikes and black-border halos', () => {
  const W = 20, Hpx = 16;
  const data = new Uint8ClampedArray(W * Hpx * 4);
  const put = (u, v, mm) => {
    const p = (v * W + u) * 4;
    const [r, g, b] = S.mmToRgb(mm);
    data[p] = r; data[p + 1] = g; data[p + 2] = b; data[p + 3] = 255;
  };
  // Solid wall block (rows 4..11, cols 4..15) at 2000 mm
  for (let v = 4; v <= 11; v++) for (let u = 4; u <= 15; u++) put(u, v, 2000);
  // Isolated 1-pixel floating spike in black void
  put(1, 1, 900);
  // Edge pixel next to black void with mismatched range (black-border jump)
  put(3, 7, 700);
  const pts = S.depthToPoints({ width: W, height: Hpx, data }, 640, 480);
  // Every emitted point must have z close to 2.0 m, never 0.7 or 0.9 m
  assert.ok(pts.length > 0);
  for (let i = 0; i < pts.length; i += 4) near(pts[i + 2], 2.0, 0.05, 'z');
});

test('ToF: centre zones land along mount direction; floor hits and isolated spikes dropped', () => {
  // Rows 0..4 at 1000 mm have rawZ >= 0.17m; r=5 at 1000mm grazes floor (0.073m < 0.08m); r=6..7 at 320mm are short-range floor returns
  const grid = Array.from({ length: 8 }, (_, r) => Array(8).fill(r < 6 ? 1000 : 320));
  const pose = { x: 0, y: 0, yaw: 0 };
  const left = S.tofToWorld(grid, 'robot_left', pose), rear = S.tofToWorld(grid, 'robot_rear', pose);
  assert.strictEqual(left.length, 40 * 3);
  let my = 0; for (let i = 1; i < left.length; i += 3) my += left[i]; my /= 40;
  assert.ok(my > 1.0, 'left board points toward +Y');
  let mx = 0; for (let i = 0; i < rear.length; i += 3) mx += rear[i]; mx /= 40;
  assert.ok(mx < -1.0, 'rear board points toward -X');
  // Isolated single-cell spike surrounded by null is dropped
  const solo = Array.from({ length: 8 }, () => Array(8).fill(null));
  solo[2][3] = 1200;
  assert.strictEqual(S.tofToWorld(solo, 'robot_left', pose).length, 0, 'isolated spike dropped');
  assert.strictEqual(S.tofToWorld(grid, 'unknown_mount', pose).length, 0);
  assert.strictEqual(S.tofToWorld(Array(64).fill(10), 'robot_left', pose).length, 0, 'too-close readings dropped');
});

test('filterLidarScan drops self-hits <0.24m and 1-2 ray veiling spikes while keeping walls', () => {
  const n = 360, inc = (2 * Math.PI) / n;
  const raw = new Array(n).fill(3.0);
  // Self-body hits at 0.05 m
  for (let i = 10; i <= 15; i++) raw[i] = 0.05;
  // Doorway step: jump from 1.2 m (40..60) to 3.0 m with 1-ray veiling spike at 61 = 2.1 m
  for (let i = 40; i <= 60; i++) raw[i] = 1.2;
  raw[61] = 2.1;
  // Isolated 2-ray spike in open space
  raw[120] = 0.95; raw[121] = 0.96;
  const clean = S.filterLidarScan(raw, inc, { minRange: 0.24, maxRange: 6.0 });
  assert.strictEqual(clean.length, n);
  for (let i = 10; i <= 15; i++) assert.strictEqual(clean[i], 0, 'self-hit dropped');
  assert.strictEqual(clean[61], 0, 'veiling spike dropped');
  assert.strictEqual(clean[120], 0, 'isolated 2-ray spike 120 dropped');
  assert.strictEqual(clean[121], 0, 'isolated 2-ray spike 121 dropped');
  near(clean[50], 1.2, 1e-6, 'wall preserved');
  near(clean[200], 3.0, 1e-6, 'far wall preserved');
});

test('cleanSlamGrid removes floating 2-4 cell islands and keeps real walls vs compact furniture', () => {
  const w = 24, h = 24;
  const occ = new Int8Array(w * h).fill(10); // free floor
  // Long wall along y=3, x=2..18 (17 cells)
  for (let x = 2; x <= 18; x++) occ[3 * w + x] = 95;
  // Compact 3x3 furniture piece at y=10..12, x=14..16 (9 cells, occ=90, span=3 -> not wall)
  for (let y = 10; y <= 12; y++) for (let x = 14; x <= 16; x++) occ[y * w + x] = 90;
  // Floating 3-cell speck in free space (y=15, x=6..8)
  occ[15 * w + 6] = 75; occ[15 * w + 7] = 80; occ[15 * w + 8] = 70;
  // Floating 2-cell strong speck surrounded by free floor
  occ[19 * w + 10] = 95; occ[19 * w + 11] = 95;

  const { grid, compSize, compSpan } = S.cleanSlamGrid(occ, w, h);
  assert.strictEqual(grid[15 * w + 7], 12, '3-cell floating island cleared to free');
  assert.strictEqual(grid[19 * w + 10], 12, '2-cell floating island cleared to free');
  assert.ok(grid[3 * w + 10] >= 90, 'real wall preserved');
  assert.ok(compSize[3 * w + 10] >= 10 && compSpan[3 * w + 10] >= 10, 'real wall classified as wall');
  assert.strictEqual(compSize[11 * w + 15], 9, 'compact furniture size=9');
  assert.strictEqual(compSpan[11 * w + 15], 3, 'compact furniture span=3 < 7');
});

test('iPhone fences follow the three clearance zones and flag near obstacles', () => {
  const f = S.phoneFences({ mounted: true, left_clearance_mm: 1500, center_clearance_mm: 400, right_clearance_mm: 1200 }, { x: 0, y: 0, yaw: 0 });
  assert.strictEqual(f.length, 3);
  assert.ok(f[1].near && !f[0].near);
  near((f[1].x0 + f[1].x1) / 2, S.PHONE.forwardM + 0.4 * Math.cos(9.5 * Math.PI / 180), 0.02);
  assert.strictEqual(S.phoneFences({ mounted: false }, { x: 0, y: 0, yaw: 0 }).length, 0);
});

console.log(`\n${passed} tests passed`);
