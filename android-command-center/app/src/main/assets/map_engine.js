// Toto Remote 3.0: map engine.  Pure maths, no DOM, so it runs under node for tests.
//
// What it does:
//   decodeGrid     compact /api/map payload -> occupancy grid (row 0 = smallest y, ROS order)
//   classify       cells -> unknown / free / unsure / object / wall (nothing is deleted; specks are only tagged)
//   wallAngle      dominant wall direction (mod 90 deg) with hysteresis so the picture never flips between updates
//   likelihood     distance-to-nearest-wall field used to score a lidar scan against the map
//   prepareScan    LaserScan -> clean (range, bearing) rays
//   matchGlobal / matchTrack   find where the live scan fits the map ("lidar lock")
//   sectorClearance            nearest obstacle per direction around the robot
//
// Frames: map x right, y up, yaw 0 = +x, counter-clockwise positive (same as Toto's house mapper).
(function () {
  'use strict';

  const OCC_T = 65;      // >= this: occupied
  const FREE_T = 35;     // <= this: free
  const CLS = { UNKNOWN: 0, FREE: 1, UNSURE: 2, OBJECT: 3, WALL: 4, SPECK: 5 };
  const LIDAR_FWD_M = 0.0508;   // lidar sits 2 in ahead of the wheel centre (LIDAR_MOUNT.md)

  function wrap(a) { return Math.atan2(Math.sin(a), Math.cos(a)); }

  function b64ToBytes(b64) {
    if (typeof atob === 'function') {
      const bin = atob(b64), out = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
      return out;
    }
    return new Uint8Array(Buffer.from(b64, 'base64'));
  }

  // raw: {width,height,resolution,origin_x,origin_y,cells_b64 | cells}.  Packed byte 0 = unknown, else occupancy+1.
  function decodeGrid(raw) {
    if (!raw || typeof raw !== 'object') return null;
    const w = raw.width | 0, h = raw.height | 0;
    const res = Number(raw.resolution), ox = Number(raw.origin_x), oy = Number(raw.origin_y);
    if (w <= 0 || h <= 0 || w * h > 4000000) return null;
    if (!(res > 0) || !Number.isFinite(ox) || !Number.isFinite(oy)) return null;
    const occ = new Int8Array(w * h);
    if (typeof raw.cells_b64 === 'string' && raw.cells_b64.length) {
      let bytes;
      try { bytes = b64ToBytes(raw.cells_b64); } catch (_) { return null; }
      if (bytes.length !== w * h) return null;
      for (let i = 0; i < bytes.length; i++) occ[i] = bytes[i] === 0 ? -1 : Math.min(100, bytes[i] - 1);
    } else if (Array.isArray(raw.cells) && raw.cells.length === w * h) {
      for (let i = 0; i < occ.length; i++) {
        const v = raw.cells[i];
        occ[i] = (typeof v === 'number' && v >= 0) ? Math.min(100, Math.round(v)) : -1;
      }
    } else return null;
    return { w, h, res, ox, oy, occ, yaw: Number.isFinite(Number(raw.origin_yaw)) ? Number(raw.origin_yaw) : 0 };
  }

  function worldToCell(g, x, y) { return [Math.floor((x - g.ox) / g.res), Math.floor((y - g.oy) / g.res)]; }
  function cellToWorld(g, cx, cy) { return [g.ox + (cx + 0.5) * g.res, g.oy + (cy + 0.5) * g.res]; }
  function cellAt(g, x, y) {
    const cx = Math.floor((x - g.ox) / g.res), cy = Math.floor((y - g.oy) / g.res);
    if (cx < 0 || cy < 0 || cx >= g.w || cy >= g.h) return -1;
    return g.occ[cy * g.w + cx];
  }

  // Tags every cell.  Occupied cells are grouped (8-connected): long or large groups are walls, small ones are
  // objects, and one- or two-cell weak groups are "specks" (shown faintly, never removed from the data).
  function classify(g) {
    const { w, h, occ } = g, n = w * h;
    const cls = new Uint8Array(n);
    const comp = new Int32Array(n);
    const stack = [];
    let free = 0, occupied = 0, known = 0;
    let minX = w, maxX = -1, minY = h, maxY = -1;
    for (let i = 0; i < n; i++) {
      const v = occ[i];
      if (v < 0) continue;
      known++;
      const x = i % w, y = (i / w) | 0;
      if (x < minX) minX = x; if (x > maxX) maxX = x; if (y < minY) minY = y; if (y > maxY) maxY = y;
      if (v <= FREE_T) { cls[i] = CLS.FREE; free++; }
      else if (v < OCC_T) cls[i] = CLS.UNSURE;
      else occupied++;
    }
    let nextId = 0;
    for (let i = 0; i < n; i++) {
      if (occ[i] < OCC_T || comp[i]) continue;
      const id = ++nextId;
      comp[i] = id; stack.push(i);
      const cells = [];
      let x0 = w, x1 = -1, y0 = h, y1 = -1, strongest = 0;
      while (stack.length) {
        const u = stack.pop();
        cells.push(u);
        const ux = u % w, uy = (u / w) | 0;
        if (ux < x0) x0 = ux; if (ux > x1) x1 = ux; if (uy < y0) y0 = uy; if (uy > y1) y1 = uy;
        if (occ[u] > strongest) strongest = occ[u];
        for (let dy = -1; dy <= 1; dy++) {
          const ny = uy + dy; if (ny < 0 || ny >= h) continue;
          for (let dx = -1; dx <= 1; dx++) {
            const nx = ux + dx; if (nx < 0 || nx >= w || (!dx && !dy)) continue;
            const v = ny * w + nx;
            if (occ[v] >= OCC_T && !comp[v]) { comp[v] = id; stack.push(v); }
          }
        }
      }
      const span = Math.max(x1 - x0, y1 - y0) + 1;
      const kind = (cells.length <= 2 && strongest < 85) ? CLS.SPECK
        : (cells.length >= 12 || span >= 8) ? CLS.WALL : CLS.OBJECT;
      for (const c of cells) cls[c] = kind;
    }
    const bounds = known ? {
      minX: g.ox + minX * g.res, maxX: g.ox + (maxX + 1) * g.res,
      minY: g.oy + minY * g.res, maxY: g.oy + (maxY + 1) * g.res,
    } : null;
    return { cls, free, occupied, known, bounds, freeAreaM2: free * g.res * g.res };
  }

  // Dominant wall direction, returned in degrees.  Method: turn the wall cells by a trial angle and histogram
  // them along both axes; when the walls line up with the axes the histograms collapse into a few tall bins.
  // The sharpest angle wins (1 degree sweep, then 0.1 degree refine).  `previousDeg` keeps the answer on the same
  // quarter turn and ignores changes under `holdDeg`, so a map refresh cannot make the picture jump.
  function wallAngle(g, cls, previousDeg, holdDeg) {
    const { w, h } = g;
    const xs = [], ys = [];
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (cls[y * w + x] === CLS.WALL) { xs.push(x); ys.push(y); }
    const n = xs.length;
    const keep = { deg: Number.isFinite(previousDeg) ? previousDeg : 0, confident: false };
    if (n < 80) return keep;
    const step = Math.max(1, Math.floor(n / 6000));
    const span = Math.ceil(Math.hypot(w, h)) + 2, hu = new Float32Array(2 * span), hv = new Float32Array(2 * span);
    const sharp = deg => {
      const t = deg * Math.PI / 180, c = Math.cos(t), s = Math.sin(t);
      hu.fill(0); hv.fill(0);
      for (let i = 0; i < n; i += step) {
        // split each cell between the two nearest bins so the grid itself does not favour 0 or 45 degrees
        const u = xs[i] * c + ys[i] * s + span, v = -xs[i] * s + ys[i] * c + span;
        const u0 = Math.floor(u), v0 = Math.floor(v), fu = u - u0, fv = v - v0;
        hu[u0] += 1 - fu; hu[u0 + 1] += fu; hv[v0] += 1 - fv; hv[v0 + 1] += fv;
      }
      let sum = 0;
      for (let i = 0; i < hu.length; i++) sum += hu[i] * hu[i] + hv[i] * hv[i];
      return sum;
    };
    let best = 0, bestS = -1, total = 0;
    for (let d = -45; d < 45; d += 1) { const s = sharp(d); total += s; if (s > bestS) { bestS = s; best = d; } }
    const coarse = best;
    for (let d = coarse - 1; d <= coarse + 1.0001; d += 0.1) { const s = sharp(d); if (s > bestS) { bestS = s; best = d; } }
    const share = bestS / (total / 90);          // how much the best angle stands out from the average
    if (share < 1.25) return keep;               // no clear wall direction (round room, clutter only)
    let deg = ((best + 45) % 90 + 90) % 90 - 45;
    if (Number.isFinite(previousDeg)) {
      let diff = deg - previousDeg;
      diff = ((diff + 45) % 90 + 90) % 90 - 45;        // nearest equivalent turn
      if (Math.abs(diff) < (Number.isFinite(holdDeg) ? holdDeg : 1.0)) return { deg: previousDeg, confident: true, share };
      deg = previousDeg + diff;
    }
    return { deg, confident: true, share };
  }

  // Likelihood field: for every cell, how well a lidar hit landing there agrees with the map.
  // 1 at a wall, falling off over ~2 cells; slightly negative deep inside known-free floor.
  function likelihood(g) {
    const { w, h, occ } = g, n = w * h;
    const CAP = 8;
    const d = new Float32Array(n).fill(CAP);
    for (let i = 0; i < n; i++) if (occ[i] >= OCC_T) d[i] = 0;
    const D1 = 1, D2 = 1.4142;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {      // forward pass
      const i = y * w + x; let v = d[i];
      if (x > 0) v = Math.min(v, d[i - 1] + D1);
      if (y > 0) {
        v = Math.min(v, d[i - w] + D1);
        if (x > 0) v = Math.min(v, d[i - w - 1] + D2);
        if (x < w - 1) v = Math.min(v, d[i - w + 1] + D2);
      }
      d[i] = v;
    }
    for (let y = h - 1; y >= 0; y--) for (let x = w - 1; x >= 0; x--) {   // backward pass
      const i = y * w + x; let v = d[i];
      if (x < w - 1) v = Math.min(v, d[i + 1] + D1);
      if (y < h - 1) {
        v = Math.min(v, d[i + w] + D1);
        if (x < w - 1) v = Math.min(v, d[i + w + 1] + D2);
        if (x > 0) v = Math.min(v, d[i + w - 1] + D2);
      }
      d[i] = v;
    }
    const L = new Float32Array(n);
    let occCount = 0;
    for (let i = 0; i < n; i++) {
      const di = d[i];
      if (di === 0) occCount++;
      let v = Math.exp(-(di * di) / (2 * 1.3 * 1.3));
      if (di >= 4 && occ[i] >= 0 && occ[i] <= FREE_T) v = -0.12;    // a "wall" seen in the middle of known floor
      L[i] = v;
    }
    return { L, dist: d, occCount, w, h, res: g.res, ox: g.ox, oy: g.oy };
  }

  // LaserScan -> rays.  Drops out-of-range and lone "flying" returns (no neighbour within tolerance).
  function prepareScan(scan, opts) {
    if (!scan || !Array.isArray(scan.ranges)) return null;
    const aMin = Number(scan.angle_min), aInc = Number(scan.angle_increment);
    if (!Number.isFinite(aMin) || !Number.isFinite(aInc) || aInc === 0) return null;
    const minR = (opts && opts.minRange) || 0.20, maxR = (opts && opts.maxRange) || 8.0;
    const src = scan.ranges, n = src.length;
    const fullCircle = Math.abs(n * aInc) > 5.6;
    const ok = i => {
      const j = fullCircle ? ((i % n) + n) % n : i;
      if (j < 0 || j >= n) return 0;
      const r = src[j];
      return (typeof r === 'number' && r >= minR && r <= maxR) ? r : 0;
    };
    const r = [], a = [];
    for (let i = 0; i < n; i++) {
      const v = ok(i);
      if (!v) continue;
      const tol = Math.max(0.06, 0.05 * v);
      const p = ok(i - 1), q = ok(i + 1), p2 = ok(i - 2), q2 = ok(i + 2);
      const near = (p && Math.abs(p - v) <= tol ? 1 : 0) + (q && Math.abs(q - v) <= tol ? 1 : 0)
        + (p2 && Math.abs(p2 - v) <= 2 * tol ? 1 : 0) + (q2 && Math.abs(q2 - v) <= 2 * tol ? 1 : 0);
      if (near < 1) continue;
      r.push(v); a.push(aMin + i * aInc);
    }
    return { r: Float32Array.from(r), a: Float32Array.from(a), count: r.length, total: n };
  }

  function thin(rays, maxRays) {
    if (rays.count <= maxRays) return rays;
    const step = rays.count / maxRays, r = new Float32Array(maxRays), a = new Float32Array(maxRays);
    for (let i = 0; i < maxRays; i++) { const j = Math.floor(i * step); r[i] = rays.r[j]; a[i] = rays.a[j]; }
    return { r, a, count: maxRays, total: rays.total };
  }

  // Score of the scan drawn from sensor pose (sx, sy) with scan-zero pointing along `yaw`.
  function scoreAt(field, rays, sx, sy, yaw) {
    const { L, w, h, res, ox, oy } = field;
    const inv = 1 / res;
    let s = 0;
    for (let i = 0; i < rays.count; i++) {
      const ang = yaw + rays.a[i], r = rays.r[i];
      const cx = Math.floor((sx + r * Math.cos(ang) - ox) * inv);
      const cy = Math.floor((sy + r * Math.sin(ang) - oy) * inv);
      if (cx >= 0 && cy >= 0 && cx < w && cy < h) s += L[cy * w + cx];
    }
    return s;
  }

  function inlierShare(field, rays, sx, sy, yaw) {
    const { dist, w, h, res, ox, oy } = field;
    const inv = 1 / res;
    let hit = 0;
    for (let i = 0; i < rays.count; i++) {
      const ang = yaw + rays.a[i], r = rays.r[i];
      const cx = Math.floor((sx + r * Math.cos(ang) - ox) * inv);
      const cy = Math.floor((sy + r * Math.sin(ang) - oy) * inv);
      if (cx >= 0 && cy >= 0 && cx < w && cy < h && dist[cy * w + cx] <= 1.5) hit++;
    }
    return rays.count ? hit / rays.count : 0;
  }

  function searchBox(field, rays, c, spanXY, stepXY, spanYaw, stepYaw) {
    let best = { x: c.x, y: c.y, yaw: c.yaw, score: -Infinity };
    const nXY = Math.round(spanXY / stepXY), nYaw = Math.round(spanYaw / stepYaw);
    for (let k = -nYaw; k <= nYaw; k++) {
      const yaw = c.yaw + k * stepYaw;
      for (let i = -nXY; i <= nXY; i++) {
        const x = c.x + i * stepXY;
        for (let j = -nXY; j <= nXY; j++) {
          const y = c.y + j * stepXY;
          // tiny pull toward the centre so a featureless corridor does not drift
          const s = scoreAt(field, rays, x, y, yaw) - 0.02 * (i * i + j * j) - 0.01 * k * k;
          if (s > best.score) best = { x, y, yaw, score: s };
        }
      }
    }
    return best;
  }

  function finish(field, rays, p) {
    const share = inlierShare(field, rays, p.x, p.y, p.yaw);
    return { x: p.x, y: p.y, yaw: wrap(p.yaw), score: p.score, share, rays: rays.count,
      locked: rays.count >= 40 && share >= 0.55 };
  }

  // Follow a known fit: small window around `prior` (sensor pose + scan yaw), coarse then fine.
  function matchTrack(field, raysIn, prior) {
    if (!field || !raysIn || raysIn.count < 25 || field.occCount < 40) return null;
    const rays = thin(raysIn, 160);
    let p = searchBox(field, rays, prior, 0.30, 0.10, 12 * Math.PI / 180, 3 * Math.PI / 180);
    p = searchBox(field, rays, p, 0.075, 0.025, 2.25 * Math.PI / 180, 0.75 * Math.PI / 180);
    p = searchBox(field, rays, p, 0.02, 0.01, 0.5 * Math.PI / 180, 0.25 * Math.PI / 180);
    return finish(field, raysIn, p);
  }

  // No fit yet: try every heading, and positions within `reachM` of where Toto says he is.
  // `hintYaws` (radians) break ties between look-alike fits (a rectangular room matches at 0 and 180 degrees).
  function matchGlobal(field, raysIn, around, reachM, hintYaws) {
    if (!field || !raysIn || raysIn.count < 25 || field.occCount < 40) return null;
    const rays = thin(raysIn, 72);
    const reach = Number.isFinite(reachM) ? reachM : 1.2;
    const stepXY = 0.15, nXY = Math.round(reach / stepXY), stepYaw = 4 * Math.PI / 180;
    const cands = [];
    for (let k = 0; k < 90; k++) {
      const yaw = -Math.PI + k * stepYaw;
      let best = null;
      for (let i = -nXY; i <= nXY; i++) for (let j = -nXY; j <= nXY; j++) {
        const x = around.x + i * stepXY, y = around.y + j * stepXY;
        const s = scoreAt(field, rays, x, y, yaw) - 0.004 * (i * i + j * j);
        if (!best || s > best.score) best = { x, y, yaw, score: s };
      }
      cands.push(best);
    }
    cands.sort((a, b) => b.score - a.score);
    const top = cands[0];
    let pick = top;
    if (Array.isArray(hintYaws) && hintYaws.length) {
      const nearHint = c => hintYaws.some(hy => Math.abs(wrap(c.yaw - hy)) < 20 * Math.PI / 180);
      const alt = cands.find(c => nearHint(c) && c.score >= top.score * 0.93);
      if (alt) pick = alt;
    }
    const full = thin(raysIn, 160);
    let p = searchBox(field, full, pick, 0.15, 0.05, 4 * Math.PI / 180, 1 * Math.PI / 180);
    p = searchBox(field, full, p, 0.04, 0.02, 1 * Math.PI / 180, 0.25 * Math.PI / 180);
    const out = finish(field, raysIn, p);
    // how much better than the best fit at a clearly different heading
    const rival = cands.find(c => Math.abs(wrap(c.yaw - pick.yaw)) > 25 * Math.PI / 180);
    out.margin = rival && pick.score > 0 ? 1 - rival.score / pick.score : 1;
    return out;
  }

  // Robot centre from the lidar pose: the lidar is LIDAR_FWD_M ahead of the wheel centre.
  function sensorToRobot(sx, sy, headingRad) {
    return { x: sx - LIDAR_FWD_M * Math.cos(headingRad), y: sy - LIDAR_FWD_M * Math.sin(headingRad) };
  }
  function robotToSensor(x, y, headingRad) {
    return { x: x + LIDAR_FWD_M * Math.cos(headingRad), y: y + LIDAR_FWD_M * Math.sin(headingRad) };
  }

  // Nearest return in each of `n` equal sectors around the robot.  Sector 0 is centred on straight ahead,
  // then counter-clockwise (left).  `offset` = scan-zero direction minus robot heading.
  function sectorClearance(rays, offset, n) {
    const out = new Float32Array(n).fill(Infinity);
    if (!rays) return out;
    const width = 2 * Math.PI / n;
    for (let i = 0; i < rays.count; i++) {
      let a = wrap(rays.a[i] + offset);
      let k = Math.floor((a + width / 2) / width);
      k = ((k % n) + n) % n;
      if (rays.r[i] < out[k]) out[k] = rays.r[i];
    }
    return out;
  }

  // Scan as points in the robot frame (x forward, y left) for the radar view.
  function scanInRobotFrame(rays, offset) {
    if (!rays) return new Float32Array(0);
    const out = new Float32Array(rays.count * 2);
    for (let i = 0; i < rays.count; i++) {
      const a = rays.a[i] + offset;
      out[2 * i] = LIDAR_FWD_M + rays.r[i] * Math.cos(a);
      out[2 * i + 1] = rays.r[i] * Math.sin(a);
    }
    return out;
  }

  // Straight line between two map points: true when every cell on it is known free.
  function lineIsFree(g, x0, y0, x1, y1) {
    const steps = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / (g.res * 0.5)));
    for (let i = 0; i <= steps; i++) {
      const t = i / steps, v = cellAt(g, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t);
      if (v < 0 || v > FREE_T) return false;
    }
    return true;
  }

  // What is at this map point, for the tap-to-go check.
  function describePoint(g, cls, x, y, clearanceM) {
    const [cx, cy] = worldToCell(g, x, y);
    if (cx < 0 || cy < 0 || cx >= g.w || cy >= g.h) return { kind: 'outside' };
    const c = cls[cy * g.w + cx];
    if (c === CLS.WALL || c === CLS.OBJECT) return { kind: 'blocked' };
    if (c === CLS.UNKNOWN || c === CLS.UNSURE) return { kind: 'unexplored' };
    const r = Math.ceil((clearanceM || 0.2) / g.res);
    for (let dy = -r; dy <= r; dy++) for (let dx = -r; dx <= r; dx++) {
      if (dx * dx + dy * dy > r * r) continue;
      const nx = cx + dx, ny = cy + dy;
      if (nx < 0 || ny < 0 || nx >= g.w || ny >= g.h) continue;
      const k = cls[ny * g.w + nx];
      if (k === CLS.WALL || k === CLS.OBJECT) return { kind: 'tight' };
    }
    return { kind: 'free' };
  }

  const api = { OCC_T, FREE_T, CLS, LIDAR_FWD_M, wrap, decodeGrid, worldToCell, cellToWorld, cellAt, classify, wallAngle,
    likelihood, prepareScan, thin, scoreAt, inlierShare, matchTrack, matchGlobal, sensorToRobot, robotToSensor,
    sectorClearance, scanInRobotFrame, lineIsFree, describePoint };
  if (typeof window !== 'undefined') window.TotoMapEngine = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
