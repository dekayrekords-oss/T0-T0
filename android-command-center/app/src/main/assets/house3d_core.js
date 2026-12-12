// Toto Remote 3.2: the 3D house, pure maths.  No DOM and no WebGL, so it runs under node for tests.
//
// The 3D house is a Gaussian-splat model: a few hundred thousand soft coloured blobs that together look
// like the rooms.  It is built on Meow from Toto's cameras and depth sensors and reaches the phone as
// one file.  It sits in the same frame as the house map (metres, x and y on the floor, z up), so Toto
// and the saved places can be drawn where they really are.
//
// File format "TSPL" (little endian):
//   bytes 0-3   "TSPL"
//   u32         version (1)
//   u32         count
//   u32         length of the JSON header in bytes
//   JSON header { name, location, built_at, frame: "map", eye_height_m, ... }, padded with spaces to 4 bytes
//   count x 32-byte records, most important first (a viewer may stop early):
//     f32 x, y, z          centre, metres
//     f32 sx, sy, sz       size (one standard deviation along each of the blob's own axes), metres
//     u8  r, g, b, a       colour and opacity
//     u8  qw, qx, qy, qz   rotation, each component stored as round(q * 128 + 128)
// A file with no "TSPL" at the start whose length is a multiple of 32 is read as bare records.
(() => {
  'use strict';
  const REC = 32, GEO_W = 2048, MAGIC = 0x4c505354;      // "TSPL"
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);

  // ---- writing (tests, the harness and the converter's reference) ----
  // splats: array of { p:[x,y,z], s:[sx,sy,sz], c:[r,g,b,a] 0-255, q:[w,x,y,z] }
  function encode(splats, meta) {
    let json = JSON.stringify(meta || {});
    const enc = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;
    let jb = enc ? enc.encode(json) : Uint8Array.from(Buffer.from(json, 'utf8'));
    const pad = (4 - (jb.length % 4)) % 4;
    if (pad) { const p = new Uint8Array(jb.length + pad).fill(32); p.set(jb); jb = p; }
    const buf = new ArrayBuffer(16 + jb.length + splats.length * REC);
    const dv = new DataView(buf), u8 = new Uint8Array(buf);
    dv.setUint32(0, MAGIC, true); dv.setUint32(4, 1, true); dv.setUint32(8, splats.length, true); dv.setUint32(12, jb.length, true);
    u8.set(jb, 16);
    let o = 16 + jb.length;
    for (const g of splats) {
      const q = g.q || [1, 0, 0, 0], l = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
      for (let k = 0; k < 3; k++) dv.setFloat32(o + k * 4, g.p[k], true);
      for (let k = 0; k < 3; k++) dv.setFloat32(o + 12 + k * 4, g.s[k], true);
      for (let k = 0; k < 4; k++) u8[o + 24 + k] = clamp(Math.round(g.c[k]), 0, 255);
      for (let k = 0; k < 4; k++) u8[o + 28 + k] = clamp(Math.round(q[k] / l * 128 + 128), 0, 255);
      o += REC;
    }
    return buf;
  }

  // ---- reading ----
  // Returns { count, total, meta, pos (3 per blob), geo (GEO_W-wide RGBA32F texture data, 3 texels per blob:
  //   centre | covariance xx xy xz | covariance yy yz zz), geoH, col (GEO_W-wide RGBA8), colH, bounds }.
  // maxCount lets a phone with a small texture limit keep only the most important blobs.
  function parse(buffer, maxCount) {
    if (!(buffer instanceof ArrayBuffer)) throw new Error('The 3D house file did not arrive as data.');
    const dv = new DataView(buffer);
    let off = 0, total, meta = {};
    if (buffer.byteLength >= 16 && dv.getUint32(0, true) === MAGIC) {
      const ver = dv.getUint32(4, true), jl = dv.getUint32(12, true);
      if (ver !== 1) throw new Error('This 3D house file is a newer kind (version ' + ver + ') than this app can read.');
      total = dv.getUint32(8, true);
      off = 16 + jl;
      if (off > buffer.byteLength || jl % 4) throw new Error('The 3D house file is damaged (bad header).');
      try {
        const bytes = new Uint8Array(buffer, 16, jl);
        const txt = typeof TextDecoder !== 'undefined' ? new TextDecoder().decode(bytes) : Buffer.from(bytes).toString('utf8');
        meta = JSON.parse(txt.trim() || '{}') || {};
      } catch (_) { meta = {}; }
      if (off + total * REC > buffer.byteLength) throw new Error('The 3D house file is cut short (' + buffer.byteLength + ' bytes for ' + total + ' blobs).');
    } else if (buffer.byteLength && buffer.byteLength % REC === 0) {
      total = buffer.byteLength / REC;
    } else throw new Error('This is not a 3D house file.');
    const n = Math.max(0, Math.min(total, maxCount > 0 ? Math.floor(maxCount) : total));
    const geoH = Math.max(1, Math.ceil(n * 3 / GEO_W)), colH = Math.max(1, Math.ceil(n / GEO_W));
    const pos = new Float32Array(n * 3), geo = new Float32Array(GEO_W * geoH * 4), col = new Uint8Array(GEO_W * colH * 4);
    const src8 = new Uint8Array(buffer);
    const xs = new Float32Array(n), ys = new Float32Array(n), zs = new Float32Array(n);
    let bad = 0;
    for (let i = 0; i < n; i++) {
      const o = off + i * REC;
      const x = dv.getFloat32(o, true), y = dv.getFloat32(o + 4, true), z = dv.getFloat32(o + 8, true);
      let sx = dv.getFloat32(o + 12, true), sy = dv.getFloat32(o + 16, true), sz = dv.getFloat32(o + 20, true);
      let a = src8[o + 27];
      if (!(Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(z) && Number.isFinite(sx) && Number.isFinite(sy) && Number.isFinite(sz))) {
        bad++; a = 0; sx = sy = sz = 0.001;                 // keep the slot (order matters) but draw nothing
        pos[i * 3] = pos[i * 3 + 1] = pos[i * 3 + 2] = 0;
      } else { pos[i * 3] = x; pos[i * 3 + 1] = y; pos[i * 3 + 2] = z; }
      sx = clamp(Math.abs(sx), 1e-4, 50); sy = clamp(Math.abs(sy), 1e-4, 50); sz = clamp(Math.abs(sz), 1e-4, 50);
      let qw = (src8[o + 28] - 128) / 128, qx = (src8[o + 29] - 128) / 128, qy = (src8[o + 30] - 128) / 128, qz = (src8[o + 31] - 128) / 128;
      const ql = Math.hypot(qw, qx, qy, qz);
      if (ql < 1e-6) { qw = 1; qx = qy = qz = 0; } else { qw /= ql; qx /= ql; qy /= ql; qz /= ql; }
      // rotation matrix (rows) from the quaternion, then M = R * diag(s), covariance = M * M^T
      const r00 = 1 - 2 * (qy * qy + qz * qz), r01 = 2 * (qx * qy - qw * qz), r02 = 2 * (qx * qz + qw * qy);
      const r10 = 2 * (qx * qy + qw * qz), r11 = 1 - 2 * (qx * qx + qz * qz), r12 = 2 * (qy * qz - qw * qx);
      const r20 = 2 * (qx * qz - qw * qy), r21 = 2 * (qy * qz + qw * qx), r22 = 1 - 2 * (qx * qx + qy * qy);
      const m00 = r00 * sx, m01 = r01 * sy, m02 = r02 * sz, m10 = r10 * sx, m11 = r11 * sy, m12 = r12 * sz, m20 = r20 * sx, m21 = r21 * sy, m22 = r22 * sz;
      const g = i * 12;
      geo[g] = pos[i * 3]; geo[g + 1] = pos[i * 3 + 1]; geo[g + 2] = pos[i * 3 + 2];
      geo[g + 4] = m00 * m00 + m01 * m01 + m02 * m02; geo[g + 5] = m00 * m10 + m01 * m11 + m02 * m12; geo[g + 6] = m00 * m20 + m01 * m21 + m02 * m22;
      geo[g + 8] = m10 * m10 + m11 * m11 + m12 * m12; geo[g + 9] = m10 * m20 + m11 * m21 + m12 * m22; geo[g + 10] = m20 * m20 + m21 * m21 + m22 * m22;
      col[i * 4] = src8[o + 24]; col[i * 4 + 1] = src8[o + 25]; col[i * 4 + 2] = src8[o + 26]; col[i * 4 + 3] = a;
      xs[i] = pos[i * 3]; ys[i] = pos[i * 3 + 1]; zs[i] = pos[i * 3 + 2];
    }
    // Bounds from the 2nd to 98th percentile, so a few stray blobs far away do not set the view.
    const span = arr => { if (!n) return [0, 0]; const s = arr.slice().sort(); return [s[Math.floor((n - 1) * 0.02)], s[Math.floor((n - 1) * 0.98)]]; };
    const bx = span(xs), by = span(ys), bz = span(zs);
    return { count: n, total, bad, meta, pos, geo, geoH, col, colH, bounds: { min: [bx[0], by[0], bz[0]], max: [bx[1], by[1], bz[1]] } };
  }

  // ---- depth order ----
  // Returns a function sort(pos, n, r0, r1, r2, r3, near) -> Uint32Array of blob numbers, farthest first,
  // leaving out blobs nearer than `near` (behind the camera).  Depth = -(r0*x + r1*y + r2*z + r3), where
  // r0..r3 is the third row of the view matrix.  A 16-bit counting sort: one pass to measure, one to place.
  // It is self-contained on purpose: its source text is also what runs inside the sorting worker.
  function sorterFactory() {
    let depth = null, keys = null;
    const counts = new Uint32Array(65536);
    return function sort(pos, n, r0, r1, r2, r3, near) {
      if (!depth || depth.length < n) { depth = new Float32Array(n); keys = new Uint16Array(n); }
      let min = Infinity, max = -Infinity, kept = 0;
      for (let i = 0; i < n; i++) {
        const d = -(r0 * pos[i * 3] + r1 * pos[i * 3 + 1] + r2 * pos[i * 3 + 2] + r3);
        depth[i] = d;
        if (d > near) { kept++; if (d < min) min = d; if (d > max) max = d; }
      }
      const out = new Uint32Array(kept);
      if (!kept) return out;
      const scale = 65535 / Math.max(max - min, 1e-6);
      counts.fill(0);
      for (let i = 0; i < n; i++) { const d = depth[i]; if (d > near) { const k = ((max - d) * scale) | 0; keys[i] = k; counts[k]++; } }
      let sum = 0;
      for (let k = 0; k < 65536; k++) { const c = counts[k]; counts[k] = sum; sum += c; }
      for (let i = 0; i < n; i++) if (depth[i] > near) out[counts[keys[i]]++] = i;
      return out;
    };
  }

  // ---- camera (column-major 4x4, same convention as WebGL) ----
  const perspective = (fovY, aspect, n, f) => {
    const t = 1 / Math.tan(fovY / 2), nf = 1 / (n - f);
    return new Float32Array([t / aspect, 0, 0, 0, 0, t, 0, 0, 0, 0, (f + n) * nf, -1, 0, 0, 2 * f * n * nf, 0]);
  };
  const lookAt = (e, t, u) => {
    let zx = e[0] - t[0], zy = e[1] - t[1], zz = e[2] - t[2];
    let l = Math.hypot(zx, zy, zz) || 1; zx /= l; zy /= l; zz /= l;
    let xx = u[1] * zz - u[2] * zy, xy = u[2] * zx - u[0] * zz, xz = u[0] * zy - u[1] * zx;
    l = Math.hypot(xx, xy, xz) || 1; xx /= l; xy /= l; xz /= l;
    const yx = zy * xz - zz * xy, yy = zz * xx - zx * xz, yz = zx * xy - zy * xx;
    return new Float32Array([xx, yx, zx, 0, xy, yy, zy, 0, xz, yz, zz, 0,
      -(xx * e[0] + xy * e[1] + xz * e[2]), -(yx * e[0] + yy * e[1] + yz * e[2]), -(zx * e[0] + zy * e[1] + zz * e[2]), 1]);
  };
  // cam: { tx, ty, tz, az, el, dist, fp }.  Orbit: the eye circles the target.  fp ("through Toto's eyes"):
  // (tx, ty, tz) is the eye itself and az/el say where it looks.  az 0 looks along +y; el > 0 looks down in
  // orbit and up in fp.
  function eyeTarget(cam) {
    const ce = Math.cos(cam.el), se = Math.sin(cam.el);
    if (cam.fp) return { eye: [cam.tx, cam.ty, cam.tz], target: [cam.tx - ce * Math.sin(cam.az), cam.ty + ce * Math.cos(cam.az), cam.tz + se] };
    return { eye: [cam.tx + cam.dist * ce * Math.sin(cam.az), cam.ty - cam.dist * ce * Math.cos(cam.az), cam.tz + cam.dist * se], target: [cam.tx, cam.ty, cam.tz] };
  }
  const viewOf = cam => { const { eye, target } = eyeTarget(cam); return lookAt(eye, target, [0, 0, 1]); };

  // What the shader does, on the CPU: where a blob lands on a W x H screen and how big it looks there.
  // Returns null behind the camera, else { x, y (CSS-style pixels, y down), major:[x,y], minor:[x,y] (pixels, one
  // standard deviation along each screen axis of the blob), depth }.
  function projectBlob(view, fovY, W, H, p, cov) {
    const cx = view[0] * p[0] + view[4] * p[1] + view[8] * p[2] + view[12];
    const cy = view[1] * p[0] + view[5] * p[1] + view[9] * p[2] + view[13];
    const cz = view[2] * p[0] + view[6] * p[1] + view[10] * p[2] + view[14];
    const d = -cz;
    if (!(d > 1e-4)) return null;
    const f = H / 2 / Math.tan(fovY / 2);
    const out = { x: W / 2 + f * cx / d, y: H / 2 - f * cy / d, depth: d };
    if (!cov) return out;
    // T = J * W (2x3), cov2 = T * cov * T^T
    const j00 = f / d, j02 = f * cx / (d * d), j11 = f / d, j12 = f * cy / (d * d);
    const t = [
      j00 * view[0] + j02 * view[2], j00 * view[4] + j02 * view[6], j00 * view[8] + j02 * view[10],
      j11 * view[1] + j12 * view[2], j11 * view[5] + j12 * view[6], j11 * view[9] + j12 * view[10]];
    const [xx, xy, xz, yy, yz, zz] = cov;
    const u0 = t[0] * xx + t[1] * xy + t[2] * xz, u1 = t[0] * xy + t[1] * yy + t[2] * yz, u2 = t[0] * xz + t[1] * yz + t[2] * zz;
    const v0 = t[3] * xx + t[4] * xy + t[5] * xz, v1 = t[3] * xy + t[4] * yy + t[5] * yz, v2 = t[3] * xz + t[4] * yz + t[5] * zz;
    const a = u0 * t[0] + u1 * t[1] + u2 * t[2] + 0.3, b = u0 * t[3] + u1 * t[4] + u2 * t[5], c = v0 * t[3] + v1 * t[4] + v2 * t[5] + 0.3;
    const mid = 0.5 * (a + c), rad = Math.hypot(0.5 * (a - c), b), l1 = mid + rad, l2 = Math.max(mid - rad, 0.1);
    let vx, vy;
    if (Math.abs(b) < 1e-6) { vx = a >= c ? 1 : 0; vy = a >= c ? 0 : 1; } else { const l = Math.hypot(b, l1 - a); vx = b / l; vy = (l1 - a) / l; }
    const s1 = Math.sqrt(l1), s2 = Math.sqrt(l2);
    out.major = [vx * s1, -vy * s1]; out.minor = [vy * s2, vx * s2];      // y flipped: screen y runs down
    return out;
  }

  // Where a 3D point lands on screen (CSS pixels), or null when it is behind the camera.
  const projectPoint = (cam, fovY, W, H, x, y, z) => { const r = projectBlob(viewOf(cam), fovY, W, H, [x, y, z], null); return r ? [r.x, r.y, r.depth] : null; };

  // A view that shows the whole model: looking down at an angle from the south, like the 2D map.
  function fitCamera(bounds, fovY, aspect) {
    const b = bounds || { min: [-3, -3, 0], max: [3, 3, 2.4] };
    const cx = (b.min[0] + b.max[0]) / 2, cy = (b.min[1] + b.max[1]) / 2;
    const w = Math.max(1, b.max[0] - b.min[0]), h = Math.max(1, b.max[1] - b.min[1]);
    const half = Math.max(h / 2, w / 2 / Math.max(0.3, aspect || 1));
    return { tx: cx, ty: cy, tz: Math.max(0, b.min[2]) + 0.6, az: 0, el: 58 * Math.PI / 180, dist: clamp(half / Math.tan(fovY / 2) * 1.25, 2, 120), fp: false };
  }

  // Through Toto's eyes: the eye at his head, looking where he faces.  yaw 0 = +x, counter-clockwise (map frame).
  function totoCamera(pose, eyeHeight) {
    return { tx: pose.x, ty: pose.y, tz: eyeHeight > 0 ? eyeHeight : 0.75, az: (pose.yaw || 0) - Math.PI / 2, el: 0, dist: 1, fp: true };
  }

  const api = { REC, GEO_W, encode, parse, sorterFactory, perspective, lookAt, eyeTarget, viewOf, projectBlob, projectPoint, fitCamera, totoCamera };
  if (typeof window !== 'undefined') window.TotoHouse3dCore = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
