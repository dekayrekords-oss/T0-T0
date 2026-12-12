// Simulated house for tests and the browser harness: walls as segments, rasterised to an occupancy grid,
// plus a ray-cast lidar.  Everything can be rotated to mimic a map frame that is not square to the walls.
'use strict';
function makeHouse(rotDeg) {
  const rot = (rotDeg || 0) * Math.PI / 180, c = Math.cos(rot), s = Math.sin(rot);
  const R = (x, y) => [x * c - y * s, x * s + y * c];
  const segs = [];
  const wall = (x0, y0, x1, y1) => { const a = R(x0, y0), b = R(x1, y1); segs.push([a[0], a[1], b[0], b[1]]); };
  // outer shell 9 m x 6.5 m, not symmetric
  wall(-3, -2.5, 6, -2.5); wall(6, -2.5, 6, 4); wall(6, 4, 1.5, 4); wall(1.5, 4, 1.5, 2.6); wall(1.5, 2.6, -3, 2.6); wall(-3, 2.6, -3, -2.5);
  // inner walls with door gaps
  wall(2.2, -2.5, 2.2, -0.9); wall(2.2, 0.1, 2.2, 2.6);
  wall(2.2, 1.2, 4.3, 1.2); wall(5.2, 1.2, 6, 1.2);
  // furniture: sofa, table legs, cat tree
  wall(-2.6, 1.4, -0.9, 1.4); wall(-2.6, 1.4, -2.6, 2.2); wall(-0.9, 1.4, -0.9, 2.2);
  for (const [x, y] of [[0.3, -1.5], [1.1, -1.5], [0.3, -0.8], [1.1, -0.8]]) { wall(x, y, x + 0.06, y); }
  wall(4.6, -1.9, 5.1, -1.9); wall(5.1, -1.9, 5.1, -1.4); wall(5.1, -1.4, 4.6, -1.4); wall(4.6, -1.4, 4.6, -1.9);
  return { segs, R, rot };
}
function rayHit(segs, ox, oy, ang, maxR) {
  const dx = Math.cos(ang), dy = Math.sin(ang);
  let best = Infinity;
  for (const [x0, y0, x1, y1] of segs) {
    const ex = x1 - x0, ey = y1 - y0, den = dx * ey - dy * ex;
    if (Math.abs(den) < 1e-9) continue;
    const t = ((x0 - ox) * ey - (y0 - oy) * ex) / den, u = ((x0 - ox) * dy - (y0 - oy) * dx) / den;
    if (t > 0.02 && u >= 0 && u <= 1 && t < best) best = t;
  }
  return best <= maxR ? best : Infinity;
}
function rng(seed) { let s = seed >>> 0; return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }
// lidarYaw: direction of scan angle 0 relative to robot heading.
function lidarScan(house, pose, lidarYaw, opts) {
  const o = opts || {}, n = o.n || 450, rnd = rng(o.seed || 7), noise = o.noise === undefined ? 0.012 : o.noise;
  const sx = pose.x + 0.0508 * Math.cos(pose.yaw), sy = pose.y + 0.0508 * Math.sin(pose.yaw);
  const inc = 2 * Math.PI / n, ranges = [];
  for (let i = 0; i < n; i++) {
    const r = rayHit(house.segs, sx, sy, pose.yaw + lidarYaw + i * inc, 10);
    ranges.push(Number.isFinite(r) ? r + (rnd() - 0.5) * 2 * noise : 0);
  }
  return { angle_min: 0, angle_increment: inc, ranges, age_s: 0.1 };
}
// Build the occupancy grid the way the mapper would: ray-cast from several viewpoints.
function buildMap(house, viewpoints, opts) {
  const o = opts || {}, res = o.res || 0.05, size = o.size || 340, half = size / 2;
  const lo = new Float32Array(size * size), rnd = rng(o.seed || 3);
  const toCell = (x, y) => [Math.floor(x / res + half), Math.floor(y / res + half)];
  for (const [vx, vy] of viewpoints) {
    for (let i = 0; i < 720; i++) {
      const ang = i * Math.PI / 360;
      let r = rayHit(house.segs, vx, vy, ang, 5.5);
      const hit = Number.isFinite(r); if (!hit) r = 5.5; else r += (rnd() - 0.5) * 0.03;
      const steps = Math.ceil(r / (res * 0.5));
      for (let k = 0; k < steps; k++) {
        const t = k / steps * r, [cx, cy] = toCell(vx + t * Math.cos(ang), vy + t * Math.sin(ang));
        if (cx >= 0 && cy >= 0 && cx < size && cy < size) lo[cy * size + cx] = Math.max(-4, lo[cy * size + cx] - 0.32);
      }
      if (hit) { const [cx, cy] = toCell(vx + r * Math.cos(ang), vy + r * Math.sin(ang)); if (cx >= 0 && cy >= 0 && cx < size && cy < size) lo[cy * size + cx] = Math.min(4.5, lo[cy * size + cx] + 0.85 * 2); }
    }
  }
  const bytes = Buffer.alloc(size * size);
  for (let i = 0; i < lo.length; i++) {
    if (Math.abs(lo[i]) < 0.05) { bytes[i] = 0; continue; }
    bytes[i] = Math.round(100 / (1 + Math.exp(-lo[i]))) + 1;
  }
  // a few random specks, as real maps have
  for (let k = 0; k < (o.specks || 0); k++) { const i = Math.floor(rnd() * lo.length); if (bytes[i] && bytes[i] < 30) bytes[i] = 70; }
  return { width: size, height: size, resolution: res, origin_x: -half * res, origin_y: -half * res, origin_yaw: 0,
    session: 'sim', obs_ms: 1, cells_b64: bytes.toString('base64') };
}
module.exports = { makeHouse, lidarScan, buildMap, rayHit, rng };
