// Node test for map_3d.js geometry and floor picking:  node app/src/test/js/map_3d_test.js
'use strict';
const assert = require('assert');
const path = require('path');
const m3 = require(path.join(__dirname, '../../main/assets/map_3d.js'));

let passed = 0;
const test = (name, fn) => { fn(); passed++; console.log('ok  -', name); };
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg || ''} expected ${b}, got ${a}`);

// 5x5 grid, 0.05 m cells, origin (1, 2).  A 3x3 wall block with a 1-cell furniture cell beside it.
const res = 0.05, ox = 1, oy = 2, w = 5, h = 5;
const cell = (ix, iy) => [ox + (ix + 0.5) * res, oy + (iy + 0.5) * res];
const sm = { w, h, res, ox, oy, wallPts: [], furniturePts: [] };
for (let ix = 0; ix < 3; ix++) for (let iy = 0; iy < 3; iy++) sm.wallPts.push(...cell(ix, iy));
sm.furniturePts.push(...cell(4, 4));

test('only visible faces are emitted for a 3x3 wall block + 1 furniture cell', () => {
  const g = m3.buildGeometry(sm, m3.HEIGHTS.full);
  // wall block: 9 tops + perimeter sides (12 cell edges); furniture: 1 top + 4 sides
  assert.strictEqual(g.quads, 9 + 12 + 1 + 4);
  assert.strictEqual(g.vertexCount, g.quads * 6);
  assert.strictEqual(g.pos.length, g.vertexCount * 3);
});

test('heights follow the chosen wall mode and furniture stays lower', () => {
  const full = m3.buildGeometry(sm, m3.HEIGHTS.full), doll = m3.buildGeometry(sm, m3.HEIGHTS.dollhouse);
  const maxZ = g => { let z = 0; for (let i = 2; i < g.pos.length; i += 3) z = Math.max(z, g.pos[i]); return z; };
  near(maxZ(full), 2.4, 1e-5, 'full');
  near(maxZ(doll), 0.9, 1e-5, 'dollhouse');
});

test('geometry lies inside the grid footprint', () => {
  const g = m3.buildGeometry(sm, m3.HEIGHTS.dollhouse);
  for (let i = 0; i < g.pos.length; i += 3) {
    assert.ok(g.pos[i] >= ox - 1e-6 && g.pos[i] <= ox + w * res + 1e-6);
    assert.ok(g.pos[i + 1] >= oy - 1e-6 && g.pos[i + 1] <= oy + h * res + 1e-6);
  }
});

test('a wall cell wins over furniture in the same cell', () => {
  const both = { w: 2, h: 2, res, ox, oy, wallPts: cell(0, 0), furniturePts: cell(0, 0) };
  const g = m3.buildGeometry(both, m3.HEIGHTS.full);
  let z = 0; for (let i = 2; i < g.pos.length; i += 3) z = Math.max(z, g.pos[i]);
  near(z, 2.4, 1e-5);
  assert.strictEqual(g.quads, 5);
});

test('points outside the grid are ignored, empty maps build nothing', () => {
  const g = m3.buildGeometry({ w, h, res, ox, oy, wallPts: [50, 50, -3, -3], furniturePts: [] }, m3.HEIGHTS.full);
  assert.strictEqual(g.quads, 0);
});

test('tapping a projected floor point picks the same point (round trip)', () => {
  const W = 640, H = 480;
  for (const cam of [
    { az: 0, el: 55 * Math.PI / 180, dist: 7, tx: 3, ty: 4, tz: 0 },
    { az: 1.1, el: 30 * Math.PI / 180, dist: 4, tx: -2, ty: 1.5, tz: 0 },
    { az: -2.4, el: 88 * Math.PI / 180, dist: 12, tx: 0, ty: 0, tz: 0 },
  ]) {
    for (const [x, y] of [[cam.tx, cam.ty], [cam.tx + 0.8, cam.ty - 0.6], [cam.tx - 1.3, cam.ty + 1.1]]) {
      const s = m3.projectPoint(cam, W, H, x, y, 0);
      assert.ok(s, 'point should be in front of the camera');
      const g = m3.groundPick(cam, W, H, s[0], s[1]);
      assert.ok(g, 'pick should hit the floor');
      near(g[0], x, 1e-3, 'x'); near(g[1], y, 1e-3, 'y');
    }
  }
});

test('the target point lands at the middle of the screen', () => {
  const cam = { az: 0.4, el: 50 * Math.PI / 180, dist: 6, tx: 1, ty: 2, tz: 0 };
  const s = m3.projectPoint(cam, 800, 600, 1, 2, 0);
  near(s[0], 400, 1e-3); near(s[1], 300, 1e-3);
});

test('rays above the horizon do not pick the floor', () => {
  const cam = { az: 0, el: 12 * Math.PI / 180, dist: 3, tx: 0, ty: 0, tz: 0 };
  assert.strictEqual(m3.groundPick(cam, 640, 480, 320, -4000), null);
});

test('display <-> world rotation matches the 2D map convention and round-trips', () => {
  for (const rot of [0, 0.3, -1.2, 2.5]) {
    const [dx, dy] = m3.worldToDisplay(1.7, -0.4, rot);
    const [wx, wy] = m3.displayToWorld(dx, dy, rot);
    near(wx, 1.7, 1e-9); near(wy, -0.4, 1e-9);
  }
  const [rx, ry] = m3.worldToDisplay(1, 0, Math.PI / 2);   // same formula as app_v2 mapToScreen
  near(rx, 0, 1e-9); near(ry, 1, 1e-9);
});

test('the rotation matrix used by the shader agrees with worldToDisplay', () => {
  const R = m3.rotZ(0.7), [dx, dy] = m3.worldToDisplay(2, 1, 0.7);
  near(R[0] * 2 + R[4] * 1, dx, 1e-6); near(R[1] * 2 + R[5] * 1, dy, 1e-6);
});

test('live-piece builder emits triangles with matching attribute lengths', () => {
  const mb = new m3.MeshBuilder();
  mb.cyl(0, 0, 0, 0.2, 0.17, [1, 0, 0], 12); mb.box(1, 1, 0, 0.1, 0.05, 0.05, 0.5, [0, 1, 0]);
  mb.ribbon(0, 0, 1, 0, 0.03, 0.02, [1, 1, 0]); mb.arrow(0, 0, 0, 0.5, 0.1, 0.01, [1, 1, 0]);
  assert.strictEqual(mb.p.length, mb.n.length); assert.strictEqual(mb.p.length, mb.c.length);
  assert.strictEqual(mb.p.length % 9, 0);
  assert.ok(mb.p.every(Number.isFinite));
});

console.log(`\n${passed} tests passed`);
