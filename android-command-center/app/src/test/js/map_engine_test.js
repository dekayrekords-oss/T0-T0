'use strict';
const assert = require('assert');
const ME = require('../../main/assets/map_engine.js');
const { makeHouse, lidarScan, buildMap } = require('./sim_house.js');
const deg = r => r * 180 / Math.PI, rad = d => d * Math.PI / 180;
let passed = 0; const t = (name, fn) => { fn(); passed++; console.log('ok  ' + name); };

t('decodeGrid: packed bytes, bad sizes', () => {
  const g = ME.decodeGrid({ width: 2, height: 2, resolution: 0.05, origin_x: -1, origin_y: 2, cells_b64: Buffer.from([0, 1, 51, 101]).toString('base64') });
  assert.deepStrictEqual(Array.from(g.occ), [-1, 0, 50, 100]);
  assert.strictEqual(ME.decodeGrid({ width: 2, height: 2, resolution: 0.05, origin_x: 0, origin_y: 0, cells_b64: 'AAA=' }), null);
  assert.strictEqual(ME.decodeGrid({ width: 2, height: 1, resolution: 0, origin_x: 0, origin_y: 0, cells: [1, 2] }), null);
  const h = ME.decodeGrid({ width: 2, height: 1, resolution: 0.1, origin_x: 0, origin_y: 0, cells: [-1, 80] });
  assert.deepStrictEqual(Array.from(h.occ), [-1, 80]);
  assert.strictEqual(ME.cellAt(h, 0.15, 0.05), 80);
  assert.strictEqual(ME.cellAt(h, 0.25, 0.05), -1);
});

for (const rot of [0, 17, -31, 44]) {
  const house = makeHouse(rot);
  const vps = [[0, 0], [-1.5, -1], [1, 1.8], [4, -1], [4, 2.5], [3, 0.4], [5.3, 3]].map(([x, y]) => house.R(x, y));
  const raw = buildMap(house, vps, { specks: 60 });
  const g = ME.decodeGrid(raw), k = ME.classify(g), field = ME.likelihood(g);

  t(`rot ${rot}: classify finds floor and walls`, () => {
    assert.ok(k.freeAreaM2 > 35 && k.freeAreaM2 < 60, 'free area ' + k.freeAreaM2);
    let walls = 0, specks = 0; for (const c of k.cls) { if (c === ME.CLS.WALL) walls++; if (c === ME.CLS.SPECK) specks++; }
    assert.ok(walls > 600, 'walls ' + walls); assert.ok(specks >= 3, 'specks ' + specks);
  });

  t(`rot ${rot}: wall angle within 0.6 deg, stable branch`, () => {
    const a = ME.wallAngle(g, k.cls);
    const want = ((rot + 45) % 90 + 90) % 90 - 45;
    let err = a.deg - want; err = ((err + 45) % 90 + 90) % 90 - 45;
    assert.ok(a.confident && Math.abs(err) < 0.6, `got ${a.deg.toFixed(2)} want ${want}`);
    const again = ME.wallAngle(g, k.cls, a.deg + 0.4, 1.0);
    assert.strictEqual(again.deg, a.deg + 0.4, 'small changes are held');
    const branch = ME.wallAngle(g, k.cls, a.deg + 90, 1.0);
    assert.ok(Math.abs(branch.deg - (a.deg + 90)) < 1.01, 'keeps the previous quarter turn');
  });

  for (const [lidarYawDeg, px, py, pyawDeg] of [[-67.5, 0.4, 0.2, 30], [113, 4.1, -0.6, -140], [0, -1.6, -0.9, 80], [-90, 4.4, 2.6, 185]]) {
    const [tx, ty] = house.R(px, py);
    const truth = { x: tx, y: ty, yaw: rad(pyawDeg + rot) };
    const scan = lidarScan(house, truth, rad(lidarYawDeg), { seed: 11 + pyawDeg });
    const rays = ME.prepareScan(scan);
    const sensor = ME.robotToSensor(truth.x, truth.y, truth.yaw);
    const scanYawTrue = ME.wrap(truth.yaw + rad(lidarYawDeg));

    t(`rot ${rot} lidar ${lidarYawDeg} @(${px},${py}): global lock from a pose 0.5 m off, unknown mount angle`, () => {
      const m = ME.matchGlobal(field, rays, { x: sensor.x + 0.35, y: sensor.y - 0.35 }, 1.2, []);
      assert.ok(m && m.locked, 'not locked: ' + JSON.stringify(m));
      assert.ok(Math.hypot(m.x - sensor.x, m.y - sensor.y) < 0.06, `pos err ${Math.hypot(m.x - sensor.x, m.y - sensor.y).toFixed(3)}`);
      assert.ok(Math.abs(deg(ME.wrap(m.yaw - scanYawTrue))) < 1.0, `yaw err ${deg(ME.wrap(m.yaw - scanYawTrue)).toFixed(2)}`);
      assert.ok(m.share > 0.7);
    });

    t(`rot ${rot} lidar ${lidarYawDeg} @(${px},${py}): tracking follows a move`, () => {
      // robot drives 0.2 m and turns 8 degrees between updates
      const next = { x: truth.x + 0.2 * Math.cos(truth.yaw), y: truth.y + 0.2 * Math.sin(truth.yaw), yaw: truth.yaw + rad(8) };
      const s2 = lidarScan(house, next, rad(lidarYawDeg), { seed: 99 });
      const r2 = ME.prepareScan(s2), sen2 = ME.robotToSensor(next.x, next.y, next.yaw);
      const m = ME.matchTrack(field, r2, { x: sensor.x, y: sensor.y, yaw: scanYawTrue });
      assert.ok(m.locked);
      assert.ok(Math.hypot(m.x - sen2.x, m.y - sen2.y) < 0.05, 'pos ' + Math.hypot(m.x - sen2.x, m.y - sen2.y));
      assert.ok(Math.abs(deg(ME.wrap(m.yaw - (next.yaw + rad(lidarYawDeg))))) < 0.8);
      const robot = ME.sensorToRobot(m.x, m.y, m.yaw - rad(lidarYawDeg));
      assert.ok(Math.hypot(robot.x - next.x, robot.y - next.y) < 0.05);
    });

    t(`rot ${rot} lidar ${lidarYawDeg} @(${px},${py}): clearance sectors and robot-frame points`, () => {
      const sec = ME.sectorClearance(rays, rad(lidarYawDeg), 8);
      const ahead = lidarScan(house, truth, 0, { n: 720, noise: 0 });
      // straight ahead from the lidar in a 45 degree fan
      let min = Infinity; for (let i = -45; i <= 45; i++) { const r = ahead.ranges[(i + 720) % 720]; if (r > 0.2 && r < min) min = r; }
      assert.ok(Math.abs(sec[0] - min) < 0.08, `ahead ${sec[0]} vs ${min}`);
      const pts = ME.scanInRobotFrame(rays, rad(lidarYawDeg));
      assert.strictEqual(pts.length, rays.count * 2);
    });
  }

  t(`rot ${rot}: a person standing in the room does not break the lock`, () => {
    const [tx, ty] = house.R(0.4, 0.2); const truth = { x: tx, y: ty, yaw: rad(10 + rot) };
    const scan = lidarScan(house, truth, 0, {});
    for (let i = 20; i < 60; i++) scan.ranges[i] = 0.7;             // 32 degrees blocked by legs
    const rays = ME.prepareScan(scan), sen = ME.robotToSensor(truth.x, truth.y, truth.yaw);
    const m = ME.matchTrack(field, rays, { x: sen.x + 0.1, y: sen.y - 0.08, yaw: truth.yaw + rad(5) });
    assert.ok(m.locked && Math.hypot(m.x - sen.x, m.y - sen.y) < 0.05, JSON.stringify(m));
  });

  t(`rot ${rot}: describePoint and lineIsFree`, () => {
    const p = house.R(0.4, 0.2), w = house.R(6, 0), out = house.R(9, 9), far = house.R(-1.5, -1.0), near = house.R(-2.85, 0);
    assert.strictEqual(ME.describePoint(g, k.cls, p[0], p[1], 0.2).kind, 'free');
    assert.ok(['blocked', 'tight', 'unexplored'].includes(ME.describePoint(g, k.cls, w[0], w[1], 0.2).kind));
    assert.ok(['unexplored', 'outside'].includes(ME.describePoint(g, k.cls, out[0], out[1], 0.2).kind));
    assert.strictEqual(ME.describePoint(g, k.cls, near[0], near[1], 0.25).kind, 'tight');
    assert.strictEqual(ME.lineIsFree(g, p[0], p[1], far[0], far[1]), true);
    assert.strictEqual(ME.lineIsFree(g, p[0], p[1], out[0], out[1]), false);
  });
}

t('prepareScan drops lone returns and bad input', () => {
  const ranges = new Array(360).fill(2.0); ranges[100] = 0.5; ranges[200] = NaN; ranges[201] = 99;
  const r = ME.prepareScan({ angle_min: 0, angle_increment: Math.PI / 180, ranges });
  assert.strictEqual(r.count, 357);
  assert.strictEqual(ME.prepareScan({ ranges: [1, 2] }), null);
  assert.strictEqual(ME.prepareScan(null), null);
});

t('no lock on an empty or tiny map', () => {
  const g = ME.decodeGrid({ width: 10, height: 10, resolution: 0.05, origin_x: 0, origin_y: 0, cells: new Array(100).fill(-1) });
  const f = ME.likelihood(g);
  const rays = ME.prepareScan({ angle_min: 0, angle_increment: 0.014, ranges: new Array(450).fill(1.5) });
  assert.strictEqual(ME.matchGlobal(f, rays, { x: 0, y: 0 }, 1, []), null);
  assert.strictEqual(ME.matchTrack(f, rays, { x: 0, y: 0, yaw: 0 }), null);
});
console.log(`\n${passed} passed`);
