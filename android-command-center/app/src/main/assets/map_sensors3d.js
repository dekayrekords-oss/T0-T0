// Toto Remote 2.10.0: real 3D from Toto's sensors for the 3D map (used by map_3d.js).
//
//  * Kinect: the dashboard already streams the Kinect depth frame as a TURBO-coloured JPEG
//    (server.py: index = 255 * (1 - mm / 5000), black = no reading).  We invert that colour map
//    back to millimetres, fit the floor plane to find the camera's real height/tilt/roll, and
//    turn each frame into world-space points.  Points are kept in a 5 cm voxel grid, so the room
//    builds up in true 3D as Toto moves and looks around.  The voxel grid also gives MEASURED
//    wall/furniture heights for the 3D map.
//  * Triple 8x8 ToF (left / right / rear): live short-range points around the body.
//    Their mount angles are not verified on the robot, so they are shown live only and are
//    never written into the saved voxel map.
//  * Mounted iPhone (front TrueDepth): its three forward clearance zones are drawn as live
//    "fences".  It does not send a depth map, so it cannot add room geometry by itself.
(() => {
  'use strict';

  // OpenCV COLORMAP_TURBO, RGB, index 0..255 (read from cv2 on Toto so it matches server.py exactly).
  const TURBO_HEX = '30123b32154333184a341b51351e5836215f37246638276d392a733a2d793b2f803c32863d358b3e38913f3b973f3e9c4040a24143a74146ac4249b1424bb5434eba4451bf4454c34456c74559cb455ccf455ed34661d64664da4666dd4669e0466be3476ee64771e94773eb4776ee4778f0477bf2467df44680f64682f84685fa4687fb458afc458cfd448ffe4391fe4294ff4196ff4099ff3e9bfe3d9efe3ba0fd3aa3fc38a5fb37a8fa35abf833adf731aff52fb2f42eb4f22cb7f02ab9ee28bceb27bee925c0e723c3e422c5e220c7df1fc9dd1ecbda1ccdd81bd0d51ad2d21ad4d019d5cd18d7ca18d9c818dbc518ddc218dec018e0bd19e2bb19e3b91ae4b61ce6b41de7b21fe9af20eaac22ebaa25eca727eea42aefa12cf09e2ff19b32f29835f39438f4913cf58e3ff68a43f78746f8844af8804ef97d52fa7a55fa7659fb735dfc6f61fc6c65fd6969fd666dfe6271fe5f75fe5c79fe597dff5680ff5384ff5188ff4e8bff4b8fff4992ff4796fe4499fe429cfe409ffd3fa1fd3da4fc3ca7fc3aa9fb39acfb38affa37b1f936b4f836b7f735b9f635bcf534bef434c1f334c3f134c6f034c8ef34cbed34cdec34d0ea34d2e935d4e735d7e535d9e436dbe236dde037dfdf37e1dd37e3db38e5d938e7d739e9d539ebd339ecd13aeecf3aefcd3af1cb3af2c93af4c73af5c53af6c33af7c13af8be39f9bc39faba39fbb838fbb637fcb336fcb136fdae35fdac34fea933fea732fea431fea130fe9e2ffe9b2dfe992cfe962bfe932afe9029fd8d27fd8a26fc8725fc8423fb8122fb7e21fa7b1ff9781ef9751df8721cf76f1af66c19f56918f46617f36315f26014f15d13f05b12ef5811ed5510ec530feb500eea4e0de84b0ce7490ce5470be4450ae2430ae14109df3f08dd3d08dc3b07da3907d83706d63506d43305d23105d02f05ce2d04cc2b04ca2a04c82803c52603c32503c12302be2102bc2002b91e02b71d02b41b01b21a01af1801ac1701a91601a71401a41301a112019e10019b0f01980e01950d01920b018e0a018b09028808028507028106027e05027a0403';
  const DEPTH_MAX_MM = 5000;
  const KINECT = {           // nominal Kinect v1 depth camera; refined by the floor fit
    fx640: 580, fy640: 580, cx640: 319.5, cy640: 239.5,
    nominalHeightM: 0.39, forwardM: 0.13,
    minRangeM: 0.45, maxRangeM: 4.0,
  };
  const VOXEL_M = 0.05;
  const VOXEL_MAX = 160000;
  const H_MIN = 0.05, H_MAX = 2.6;
  const TOF = {               // VL53L5CX 8x8 nominal 45 x 45 deg; mount yaws ASSUMED from the mount labels
    fovDeg: 45, heightM: 0.22, radiusM: 0.17,
    yawDeg: { robot_left: 90, robot_right: -90, robot_rear: 180, robot_front: 0 },
    minMm: 40, maxMm: 2000,
  };
  const PHONE = { heightM: 0.55, forwardM: 0.12, zones: [['left', 19], ['center', 0], ['right', -19]] };

  // ---------- TURBO inverse ----------
  let lut = null;
  function turboLut() {
    if (lut) return lut;
    lut = new Uint8Array(768);
    for (let i = 0; i < 768; i++) lut[i] = parseInt(TURBO_HEX.substr(i * 2, 2), 16);
    return lut;
  }
  // Exact nearest TURBO index + squared RGB distance (memoised; JPEG frames reuse many colours).
  const memo = new Map();
  function turboMatch(r, g, b) {
    const key = (r << 16) | (g << 8) | b;
    const hit = memo.get(key);
    if (hit !== undefined) return hit;
    const L = turboLut();
    let best = 0, bestD = Infinity;
    for (let i = 0; i < 256; i++) {
      const dr = r - L[i * 3], dg = g - L[i * 3 + 1], db = b - L[i * 3 + 2];
      const d = dr * dr + dg * dg + db * db;
      if (d < bestD) { bestD = d; best = i; }
    }
    const packed = (bestD << 8) | best;
    if (memo.size > 250000) memo.clear();
    memo.set(key, packed);
    return packed;
  }
  // RGB pixel -> millimetres (0 = no reading or JPEG chroma/black halo)
  function rgbToMm(r, g, b) {
    if (r + g + b < 55 || Math.max(r, g, b) < 38) return 0; // black / near-black invalid or >= 5 m
    const packed = turboMatch(r, g, b);
    const idx = packed & 255;
    const bestD = packed >>> 8;
    if (idx <= 1 || bestD > 500) return 0;                // clipped at 5 m or JPEG edge-blended halo
    return DEPTH_MAX_MM * (1 - idx / 255);
  }
  function mmToRgb(mm) {                                  // for tests / synthetic frames
    const idx = Math.round(255 * (1 - Math.min(1, Math.max(0, mm / DEPTH_MAX_MM))));
    const L = turboLut();
    return [L[idx * 3], L[idx * 3 + 1], L[idx * 3 + 2]];
  }

  // ImageData-like {width,height,data} -> optical-frame points (metres; x right, y down, z forward)
  function depthToPoints(img, srcW, srcH) {
    const { width: w, height: h, data } = img;
    const zGrid = new Float32Array(w * h);
    for (let i = 0; i < w * h; i++) {
      const p = i * 4;
      const mm = rgbToMm(data[p], data[p + 1], data[p + 2]);
      if (!mm) continue;
      const z = mm / 1000;
      if (z >= KINECT.minRangeM && z <= KINECT.maxRangeM) zGrid[i] = z;
    }
    const sx = srcW / w, sy = srcH / h, kx = srcW / 640, ky = srcH / 480;
    const fx = KINECT.fx640 * kx, fy = KINECT.fy640 * ky, cx = KINECT.cx640 * kx, cy = KINECT.cy640 * ky;
    const pts = [];
    for (let v = 0; v < h; v++) for (let u = 0; u < w; u++) {
      const z = zGrid[v * w + u];
      if (!z) continue;
      const tol = Math.max(0.07, 0.045 * z);
      let closeNb = 0, zeroNb = 0;
      if (u > 0) { const zn = zGrid[v * w + u - 1]; if (zn === 0) zeroNb++; else if (Math.abs(zn - z) <= tol) closeNb++; }
      if (u + 1 < w) { const zn = zGrid[v * w + u + 1]; if (zn === 0) zeroNb++; else if (Math.abs(zn - z) <= tol) closeNb++; }
      if (v > 0) { const zn = zGrid[(v - 1) * w + u]; if (zn === 0) zeroNb++; else if (Math.abs(zn - z) <= tol) closeNb++; }
      if (v + 1 < h) { const zn = zGrid[(v + 1) * w + u]; if (zn === 0) zeroNb++; else if (Math.abs(zn - z) <= tol) closeNb++; }
      if (closeNb < 2 || (zeroNb > 0 && closeNb < 3)) continue;
      const us = (u + 0.5) * sx - 0.5, vs = (v + 0.5) * sy - 0.5;
      pts.push((us - cx) * z / fx, (vs - cy) * z / fy, z, v / h);
    }
    return pts;                                            // stride 4: x, y, z, rowFraction
  }

  // ---------- floor plane fit (RANSAC) ----------
  // Returns { n:[x,y,z] unit "up" in the optical frame, d: camera height (m), inliers } or null.
  function fitFloor(pts, opts = {}) {
    const rng = opts.rng || Math.random;
    const cand = [];
    for (let i = 0; i < pts.length; i += 4) if (pts[i + 3] > 0.45) cand.push(i);   // lower part of the image
    if (cand.length < 40) return null;
    const sample = cand.length > 900 ? Array.from({ length: 900 }, () => cand[Math.floor(rng() * cand.length)]) : cand;
    const tol = 0.035;
    let best = null;
    for (let it = 0; it < 80; it++) {
      const a = sample[Math.floor(rng() * sample.length)], b = sample[Math.floor(rng() * sample.length)], c = sample[Math.floor(rng() * sample.length)];
      const ux = pts[b] - pts[a], uy = pts[b + 1] - pts[a + 1], uz = pts[b + 2] - pts[a + 2];
      const vx = pts[c] - pts[a], vy = pts[c + 1] - pts[a + 1], vz = pts[c + 2] - pts[a + 2];
      let nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
      const nl = Math.hypot(nx, ny, nz);
      if (nl < 1e-9) continue;
      nx /= nl; ny /= nl; nz /= nl;
      if (ny > 0) { nx = -nx; ny = -ny; nz = -nz; }        // "up" points against optical +y (down)
      if (-ny < 0.75) continue;                           // floor must be within ~41 deg of level
      const d = -(nx * pts[a] + ny * pts[a + 1] + nz * pts[a + 2]);
      if (d < 0.12 || d > 1.0) continue;
      let count = 0;
      for (const i of sample) if (Math.abs(nx * pts[i] + ny * pts[i + 1] + nz * pts[i + 2] + d) < tol) count++;
      if (!best || count > best.count) best = { n: [nx, ny, nz], d, count };
    }
    if (!best || best.count < Math.max(30, sample.length * 0.2)) return null;
    // least-squares refine on inliers (fit y as a plane of x,z in the optical frame)
    let Sxx = 0, Sxz = 0, Szz = 0, Sx = 0, Sz = 0, Sy = 0, Sxy = 0, Szy = 0, N = 0;
    const [bx, by, bz] = best.n;
    for (const i of sample) {
      const x = pts[i], y = pts[i + 1], z = pts[i + 2];
      if (Math.abs(bx * x + by * y + bz * z + best.d) >= tol) continue;
      Sxx += x * x; Sxz += x * z; Szz += z * z; Sx += x; Sz += z; Sy += y; Sxy += x * y; Szy += z * y; N++;
    }
    const M = [[Sxx, Sxz, Sx], [Sxz, Szz, Sz], [Sx, Sz, N]], r = [Sxy, Szy, Sy];
    const sol = solve3(M, r);
    if (!sol) return { n: best.n, d: best.d, inliers: best.count };
    // y = a x + b z + c  ->  a x - y + b z + c = 0
    let nx = sol[0], ny = -1, nz = sol[1], d = sol[2];
    const l = Math.hypot(nx, ny, nz); nx /= l; ny /= l; nz /= l; d /= l;
    if (ny > 0) { nx = -nx; ny = -ny; nz = -nz; d = -d; }
    if (!(d > 0.12 && d < 1.0)) return { n: best.n, d: best.d, inliers: best.count };
    return { n: [nx, ny, nz], d, inliers: N };
  }
  function solve3(A, b) {
    const m = A.map((row, i) => [...row, b[i]]);
    for (let c = 0; c < 3; c++) {
      let p = c;
      for (let r = c + 1; r < 3; r++) if (Math.abs(m[r][c]) > Math.abs(m[p][c])) p = r;
      if (Math.abs(m[p][c]) < 1e-12) return null;
      [m[c], m[p]] = [m[p], m[c]];
      for (let r = 0; r < 3; r++) if (r !== c) { const f = m[r][c] / m[c][c]; for (let k = c; k < 4; k++) m[r][k] -= f * m[c][k]; }
    }
    return [m[0][3] / m[0][0], m[1][3] / m[1][1], m[2][3] / m[2][2]];
  }
  // Nominal floor from the Kinect tilt motor (degrees, + = up) when no floor is visible.
  function nominalFloor(tiltDeg) {
    const t = (Number.isFinite(tiltDeg) ? tiltDeg : 0) * Math.PI / 180;
    return { n: [0, -Math.cos(t), Math.sin(t)], d: KINECT.nominalHeightM, inliers: 0, nominal: true };
  }
  // Blend a new floor estimate into a running one (keeps the view steady).
  function smoothFloor(prev, next, k = 0.25) {
    if (!prev || prev.nominal) return next;
    if (!next || next.nominal) return prev;
    const n = prev.n.map((v, i) => v * (1 - k) + next.n[i] * k), l = Math.hypot(...n);
    return { n: n.map(v => v / l), d: prev.d * (1 - k) + next.d * k, inliers: next.inliers };
  }

  // Optical points + floor + robot pose -> world points (stride 3: x, y, height).
  function opticalToWorld(pts, floor, pose) {
    const [ux, uy, uz] = floor.n;
    // forward = optical z with its "up" part removed; left = up x forward
    let fx = -uz * ux, fy = -uz * uy, fz = 1 - uz * uz;
    const fl = Math.hypot(fx, fy, fz) || 1; fx /= fl; fy /= fl; fz /= fl;
    const lx = uy * fz - uz * fy, ly = uz * fx - ux * fz, lz = ux * fy - uy * fx;
    const c = Math.cos(pose.yaw), s = Math.sin(pose.yaw);
    const out = [];
    for (let i = 0; i < pts.length; i += 4) {
      const x = pts[i], y = pts[i + 1], z = pts[i + 2];
      const h = ux * x + uy * y + uz * z + floor.d;
      if (h < -0.15 || h > H_MAX + 0.4) continue;
      const f = KINECT.forwardM + fx * x + fy * y + fz * z, l = lx * x + ly * y + lz * z;
      out.push(pose.x + f * c - l * s, pose.y + f * s + l * c, h);
    }
    return out;
  }

  // ---------- voxel memory ----------
  class VoxelMap {
    constructor(size = VOXEL_M, max = VOXEL_MAX) { this.size = size; this.max = max; this.cells = new Map(); this.version = 0; }
    key(ix, iy, iz) { return ix + ',' + iy + ',' + iz; }
    add(worldPts) {
      const s = this.size; let added = 0;
      for (let i = 0; i < worldPts.length; i += 3) {
        const h = worldPts[i + 2];
        if (h < H_MIN || h > H_MAX) continue;
        const k = this.key(Math.floor(worldPts[i] / s), Math.floor(worldPts[i + 1] / s), Math.floor(h / s));
        const v = this.cells.get(k);
        if (v) { if (v < 250) this.cells.set(k, v + 1); }
        else if (this.cells.size < this.max) { this.cells.set(k, 1); added++; }
      }
      if (added) this.version++;
      return added;
    }
    clear() { this.cells.clear(); this.version++; }
    // Confirmed voxels (seen in >= minHits frames) as centres: stride 3
    solid(minHits = 2) {
      const out = [], s = this.size;
      for (const [k, v] of this.cells) {
        if (v < minHits) continue;
        const [ix, iy, iz] = k.split(',').map(Number);
        out.push((ix + 0.5) * s, (iy + 0.5) * s, (iz + 0.5) * s);
      }
      return out;
    }
    // Column top heights for the measured-wall mode: Map "ix,iy" -> max height (m)
    columnHeights(minHits = 2) {
      const cols = new Map(), s = this.size;
      for (const [k, v] of this.cells) {
        if (v < minHits) continue;
        const [ix, iy, iz] = k.split(',').map(Number);
        const top = (iz + 1) * s, ck = ix + ',' + iy, prev = cols.get(ck);
        if (!prev || top > prev) cols.set(ck, top);
      }
      return cols;
    }
    get count() { return this.cells.size; }
  }

  // ---------- 8x8 ToF ----------
  // grid: 8x8 array (or flat 64) of mm, label: robot_left|robot_right|robot_rear. Returns world points stride 3.
  function tofToWorld(grid, label, pose) {
    const yawDeg = TOF.yawDeg[label];
    if (!Number.isFinite(yawDeg) || !grid) return [];
    const flat = Array.isArray(grid[0]) ? grid.flat() : grid;
    if (flat.length !== 64) return [];
    const step = TOF.fovDeg / 8 * Math.PI / 180;
    const mountYaw = pose.yaw + yawDeg * Math.PI / 180;
    const ox = pose.x + TOF.radiusM * Math.cos(mountYaw), oy = pose.y + TOF.radiusM * Math.sin(mountYaw);
    const out = [];
    for (let r = 0; r < 8; r++) for (let c = 0; c < 8; c++) {
      const mm = flat[r * 8 + c];
      if (!Number.isFinite(mm) || mm < TOF.minMm || mm > TOF.maxMm) continue;
      // Drop isolated single-zone speckles unless at least one 8-neighbor agrees within range tolerance.
      const mmTol = Math.max(120, 0.22 * mm);
      let hasNb = false;
      for (let dr = -1; dr <= 1 && !hasNb; dr++) for (let dc = -1; dc <= 1; dc++) {
        if (dr === 0 && dc === 0) continue;
        const nr = r + dr, nc = c + dc;
        if (nr < 0 || nr >= 8 || nc < 0 || nc >= 8) continue;
        const nb = flat[nr * 8 + nc];
        if (Number.isFinite(nb) && nb >= TOF.minMm && nb <= TOF.maxMm && Math.abs(nb - mm) <= mmTol) { hasNb = true; break; }
      }
      if (!hasNb) continue;
      const az = (3.5 - c) * step, el = (3.5 - r) * step;     // row/column orientation is ASSUMED
      const d = mm / 1000, rawZ = TOF.heightM + d * Math.sin(el);
      if (rawZ < 0.08 || (r >= 6 && mm < 470)) continue;      // reject floor returns on bottom rows
      const horiz = d * Math.cos(el);
      out.push(ox + horiz * Math.cos(mountYaw + az), oy + horiz * Math.sin(mountYaw + az), rawZ);
    }
    return out;
  }

  // ---------- 360° LD19 LiDAR filtering ----------
  function filterLidarScan(ranges, angleIncrement = 0.014, opts = {}) {
    if (!Array.isArray(ranges) || !ranges.length) return [];
    const n = ranges.length;
    const minRange = Number.isFinite(opts.minRange) ? opts.minRange : 0.24;
    const maxRange = Number.isFinite(opts.maxRange) ? opts.maxRange : 6.0;
    const wrap = n * Math.abs(Number.isFinite(angleIncrement) ? angleIncrement : 0.014) > 5.5;
    const valid = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      const r = ranges[i];
      if (Number.isFinite(r) && r >= minRange && r <= maxRange) valid[i] = r;
    }
    const at = idx => {
      if (wrap) return valid[((idx % n) + n) % n];
      return idx >= 0 && idx < n ? valid[idx] : 0;
    };
    const out = new Array(n).fill(0);
    for (let i = 0; i < n; i++) {
      const r = valid[i];
      if (!r) continue;
      const tol = Math.max(0.08, 0.055 * r);
      const rL1 = at(i - 1), rR1 = at(i + 1), rL2 = at(i - 2), rR2 = at(i + 2);
      const left1Ok = rL1 > 0 && Math.abs(rL1 - r) <= tol;
      const right1Ok = rR1 > 0 && Math.abs(rR1 - r) <= tol;
      const closeCount = (left1Ok ? 1 : 0) + (right1Ok ? 1 : 0) +
        (rL2 > 0 && Math.abs(rL2 - r) <= tol ? 1 : 0) +
        (rR2 > 0 && Math.abs(rR2 - r) <= tol ? 1 : 0);
      if (!((left1Ok && right1Ok) || closeCount >= 2)) continue;
      if (left1Ok && right1Ok) {
        // 3-ray median calms wall range jitter without rounding corners
        const a = rL1, b = r, c = rR1;
        out[i] = a <= b ? (b <= c ? b : (a <= c ? c : a)) : (a <= c ? a : (b <= c ? c : b));
      } else {
        out[i] = r;
      }
    }
    return out;
  }

  // ---------- Client SLAM occupancy cleanup ----------
  function cleanSlamGrid(occGrid, w, h) {
    const len = w * h;
    const out = new Int8Array(len);
    for (let i = 0; i < len; i++) out[i] = occGrid[i];

    const labelOcc = () => {
      const compId = new Int32Array(len);
      const comps = [null]; // 1-indexed
      const stack = [];
      for (let i = 0; i < len; i++) {
        if (out[i] < 55 || compId[i]) continue;
        const id = comps.length;
        compId[i] = id;
        stack.push(i);
        const cells = [];
        let maxOcc = out[i], minX = i % w, maxX = minX, minY = (i / w) | 0, maxY = minY;
        while (stack.length) {
          const u = stack.pop();
          cells.push(u);
          if (out[u] > maxOcc) maxOcc = out[u];
          const ux = u % w, uy = (u / w) | 0;
          if (ux < minX) minX = ux; if (ux > maxX) maxX = ux;
          if (uy < minY) minY = uy; if (uy > maxY) maxY = uy;
          for (let dy = -1; dy <= 1; dy++) {
            const ny = uy + dy;
            if (ny < 0 || ny >= h) continue;
            for (let dx = -1; dx <= 1; dx++) {
              if (dx === 0 && dy === 0) continue;
              const nx = ux + dx;
              if (nx < 0 || nx >= w) continue;
              const v = ny * w + nx;
              if (out[v] >= 55 && !compId[v]) { compId[v] = id; stack.push(v); }
            }
          }
        }
        comps.push({ id, cells, maxOcc, span: Math.max(maxX - minX + 1, maxY - minY + 1) });
      }
      return { compId, comps };
    };

    const first = labelOcc();
    for (let id = 1; id < first.comps.length; id++) {
      const c = first.comps[id];
      if (c.cells.length > 7) continue;
      const border = new Set();
      for (const u of c.cells) {
        const ux = u % w, uy = (u / w) | 0;
        for (let dy = -1; dy <= 1; dy++) {
          const ny = uy + dy;
          if (ny < 0 || ny >= h) continue;
          for (let dx = -1; dx <= 1; dx++) {
            const nx = ux + dx;
            if (nx < 0 || nx >= w) continue;
            const v = ny * w + nx;
            if (first.compId[v] !== id) border.add(v);
          }
        }
      }
      let bigOccBorder = 0, anyOccBorder = 0, freeBorder = 0;
      for (const bIdx of border) {
        const bid = first.compId[bIdx];
        if (bid) {
          anyOccBorder++;
          if (first.comps[bid].cells.length >= 5) bigOccBorder++;
        } else if (out[bIdx] >= 0 && out[bIdx] < 40) {
          freeBorder++;
        }
      }
      if (c.cells.length <= 4 && bigOccBorder === 0 && (freeBorder >= 3 || c.maxOcc < 88)) {
        const fill = freeBorder >= 3 ? 12 : -1;
        for (const u of c.cells) out[u] = fill;
      } else if (c.cells.length >= 5 && c.cells.length <= 7 && c.span <= 3 && anyOccBorder === 0 && freeBorder >= 10 && c.maxOcc < 85) {
        for (const u of c.cells) out[u] = 12;
      }
    }

    // Clean isolated twilight gray cells & fill 1-cell unknown floor pinholes
    for (let y = 1; y < h - 1; y++) {
      for (let x = 1; x < w - 1; x++) {
        const idx = y * w + x;
        const v = out[idx];
        if (v >= 45 && v < 55) {
          let occNb = 0;
          for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
            if ((dx || dy) && out[(y + dy) * w + (x + dx)] >= 55) occNb++;
          }
          if (occNb === 0) out[idx] = 18;
        } else if (v < 0) {
          let freeNb = 0, occNb = 0;
          for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
            if (!dx && !dy) continue;
            const nv = out[(y + dy) * w + (x + dx)];
            if (nv >= 55) occNb++;
            else if (nv >= 0 && nv < 40) freeNb++;
          }
          if (occNb === 0 && freeNb >= 6) out[idx] = 14;
        }
      }
    }

    const fin = labelOcc();
    const compSize = new Int32Array(len);
    const compSpan = new Uint16Array(len);
    for (let i = 0; i < len; i++) {
      const id = fin.compId[i];
      if (!id) continue;
      compSize[i] = fin.comps[id].cells.length;
      compSpan[i] = fin.comps[id].span;
    }
    return { grid: out, compSize, compSpan };
  }

  // ---------- iPhone front clearance ----------
  // Returns [{ x0,y0,x1,y1, mm, near }] fence segments at each zone's clearance distance.
  function phoneFences(guard, pose) {
    if (!guard || !guard.mounted) return [];
    const out = [];
    for (const [zone, deg] of PHONE.zones) {
      const mm = guard[zone + '_clearance_mm'];
      if (!Number.isFinite(mm) || mm <= 0) continue;
      const d = Math.max(0.2, Math.min(2.0, mm / 1000));
      const half = 9.5 * Math.PI / 180, a0 = pose.yaw + deg * Math.PI / 180 - half, a1 = pose.yaw + deg * Math.PI / 180 + half;
      const bx = pose.x + PHONE.forwardM * Math.cos(pose.yaw), by = pose.y + PHONE.forwardM * Math.sin(pose.yaw);
      out.push({ x0: bx + d * Math.cos(a0), y0: by + d * Math.sin(a0), x1: bx + d * Math.cos(a1), y1: by + d * Math.sin(a1), mm, near: mm < 550 });
    }
    return out;
  }

  // Height -> colour ramp (floor blue -> green -> yellow -> red at 2 m)
  function heightColor(h) {
    const t = Math.max(0, Math.min(1, h / 2.0));
    if (t < 0.33) { const k = t / 0.33; return [0.15 + 0.1 * k, 0.55 + 0.35 * k, 0.95 - 0.35 * k]; }
    if (t < 0.66) { const k = (t - 0.33) / 0.33; return [0.25 + 0.7 * k, 0.9, 0.6 - 0.45 * k]; }
    const k = (t - 0.66) / 0.34; return [0.95, 0.9 - 0.55 * k, 0.15];
  }

  const api = { rgbToMm, mmToRgb, depthToPoints, fitFloor, nominalFloor, smoothFloor, opticalToWorld,
    VoxelMap, tofToWorld, filterLidarScan, cleanSlamGrid, phoneFences, heightColor, KINECT, TOF, PHONE, VOXEL_M };
  if (typeof window !== 'undefined') window.__totoSensors3d = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
