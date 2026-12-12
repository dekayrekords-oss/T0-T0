// Toto Remote 2.9.0: 3D room view of the SLAM map.
//
// Walls and furniture from the saved SLAM occupancy grid are extruded into a 3D room you can orbit.
// IMPORTANT: Toto's LiDAR only sees one flat slice of the room, so wall and furniture HEIGHTS here are
// estimates for looking at, not measurements.  Positions, walls and the floor are the real map.
//
// Tapping the floor still asks "Move Toto here?" through the same toto-map-tap event as the 2D map.
// If WebGL is unavailable the 2D map keeps working and the 3D button says so.
(() => {
  'use strict';

  const FOV = 45 * Math.PI / 180;
  const NEAR = 0.05, FAR = 300;
  const EL_MIN = 12 * Math.PI / 180, EL_MAX = 88 * Math.PI / 180;
  const WALL_COLOR = [0.88, 0.92, 0.96];
  const FURN_COLOR = [0.98, 0.58, 0.24];
  const HEIGHTS = {
    dollhouse: { wall: 0.9, furn: 0.5, label: 'Dollhouse walls' },
    full: { wall: 2.4, furn: 0.6, label: 'Full-height walls' },
    measured: { wall: 0.9, furn: 0.5, label: 'Measured heights', measured: true },
  };
  const WALL_MODES = ['dollhouse', 'full', 'measured'];

  // ---- column-major 4x4 helpers ----
  const ident = () => new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  const mul = (a, b) => {
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
      o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
    }
    return o;
  };
  const rotZ = rad => { const c = Math.cos(rad), s = Math.sin(rad), m = ident(); m[0] = c; m[4] = -s; m[1] = s; m[5] = c; return m; };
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

  // ---- camera (display space, after the Straight-Walls rotation) ----
  const eyeOf = cam => {
    const ce = Math.cos(cam.el), se = Math.sin(cam.el);
    return [cam.tx + cam.dist * ce * Math.sin(cam.az), cam.ty - cam.dist * ce * Math.cos(cam.az), cam.tz + cam.dist * se];
  };
  const viewProj = (cam, aspect) => mul(perspective(FOV, aspect, NEAR, FAR), lookAt(eyeOf(cam), [cam.tx, cam.ty, cam.tz], [0, 0, 1]));

  // Display-space point -> CSS pixels in a W x H canvas; null when behind the camera.
  function projectPoint(cam, W, H, x, y, z) {
    const m = viewProj(cam, W / H);
    const cx = m[0] * x + m[4] * y + m[8] * z + m[12];
    const cy = m[1] * x + m[5] * y + m[9] * z + m[13];
    const cw = m[3] * x + m[7] * y + m[11] * z + m[15];
    if (!(cw > 1e-6)) return null;
    return [(cx / cw * 0.5 + 0.5) * W, (1 - (cy / cw * 0.5 + 0.5)) * H];
  }

  // CSS pixel -> point on the floor (z = 0) in display space; null when the ray misses the floor.
  function groundPick(cam, W, H, sx, sy) {
    const eye = eyeOf(cam);
    let fx = cam.tx - eye[0], fy = cam.ty - eye[1], fz = cam.tz - eye[2];
    const fl = Math.hypot(fx, fy, fz) || 1; fx /= fl; fy /= fl; fz /= fl;
    let rx = fy, ry = -fx; const rl = Math.hypot(rx, ry) || 1; rx /= rl; ry /= rl;      // right = f x up(0,0,1)
    const ux = ry * fz, uy = -rx * fz, uz = rx * fy - ry * fx;                           // up' = right x f
    const t = Math.tan(FOV / 2), nx = (sx / W) * 2 - 1, ny = 1 - (sy / H) * 2, a = W / H;
    const dx = fx + rx * nx * t * a + ux * ny * t, dy = fy + ry * nx * t * a + uy * ny * t, dz = fz + 0 + uz * ny * t;
    if (!(dz < -1e-6)) return null;
    const s = -eye[2] / dz;
    return [eye[0] + s * dx, eye[1] + s * dy];
  }

  // Display space -> world (undo the Straight-Walls rotation), matching the 2D screenToMap.
  const displayToWorld = (dx, dy, rot) => {
    const c = Math.cos(rot), s = Math.sin(rot);
    return [dx * c + dy * s, -dx * s + dy * c];
  };
  const worldToDisplay = (x, y, rot) => {
    const c = Math.cos(rot), s = Math.sin(rot);
    return [x * c - y * s, x * s + y * c];
  };

  // ---- geometry: extrude wall / furniture cells into boxes, only emitting visible faces ----
  // heightAt(x, y, kind) may return a measured height (m) for a cell centre, or null to use the default.
  function buildGeometry(sm, heights, heightAt) {
    const w = sm.w, h = sm.h, res = sm.res, ox = sm.ox, oy = sm.oy;
    const kind = new Uint8Array(w * h);
    const mark = (pts, k) => {
      for (let i = 0; i + 1 < pts.length; i += 2) {
        const ix = Math.floor((pts[i] - ox) / res), iy = Math.floor((pts[i + 1] - oy) / res);
        if (ix >= 0 && ix < w && iy >= 0 && iy < h) kind[iy * w + ix] = k;
      }
    };
    mark(sm.furniturePts || [], 2);
    mark(sm.wallPts || [], 1);                                   // a wall wins over furniture in the same cell
    const H = [0, heights.wall, heights.furn];
    const cellH = new Float32Array(w * h);
    for (let iy = 0; iy < h; iy++) for (let ix = 0; ix < w; ix++) {
      const k = kind[iy * w + ix];
      if (!k) continue;
      let hh = H[k];
      if (heightAt) {
        const m = heightAt(ox + (ix + 0.5) * res, oy + (iy + 0.5) * res, k);
        if (Number.isFinite(m) && m > 0.04) hh = Math.min(3.0, m);
      }
      cellH[iy * w + ix] = hh;
    }
    const exposed = (nx, ny, hh) => {
      if (nx < 0 || nx >= w || ny < 0 || ny >= h) return true;
      const n = ny * w + nx;
      return kind[n] === 0 || hh > cellH[n] + 1e-6;
    };
    const each = emit => {
      for (let iy = 0; iy < h; iy++) for (let ix = 0; ix < w; ix++) {
        const k = kind[iy * w + ix];
        if (!k) continue;
        const hh = cellH[iy * w + ix], col = k === 1 ? WALL_COLOR : FURN_COLOR;
        const x0 = ox + ix * res, x1 = x0 + res, y0 = oy + iy * res, y1 = y0 + res;
        emit([x0, y0, hh], [x1, y0, hh], [x1, y1, hh], [x0, y1, hh], 0, 0, 1, col);
        if (exposed(ix + 1, iy, hh)) emit([x1, y0, 0], [x1, y1, 0], [x1, y1, hh], [x1, y0, hh], 1, 0, 0, col);
        if (exposed(ix - 1, iy, hh)) emit([x0, y1, 0], [x0, y0, 0], [x0, y0, hh], [x0, y1, hh], -1, 0, 0, col);
        if (exposed(ix, iy + 1, hh)) emit([x1, y1, 0], [x0, y1, 0], [x0, y1, hh], [x1, y1, hh], 0, 1, 0, col);
        if (exposed(ix, iy - 1, hh)) emit([x0, y0, 0], [x1, y0, 0], [x1, y0, hh], [x0, y0, hh], 0, -1, 0, col);
      }
    };
    let quads = 0;
    each(() => { quads++; });
    const pos = new Float32Array(quads * 18), nrm = new Float32Array(quads * 18), colr = new Float32Array(quads * 18);
    let o = 0;
    each((a, b, c, d, nx, ny, nz, col) => {
      for (const v of [a, b, c, a, c, d]) {
        pos[o] = v[0]; pos[o + 1] = v[1]; pos[o + 2] = v[2];
        nrm[o] = nx; nrm[o + 1] = ny; nrm[o + 2] = nz;
        colr[o] = col[0]; colr[o + 1] = col[1]; colr[o + 2] = col[2];
        o += 3;
      }
    });
    return { pos, nrm, col: colr, vertexCount: quads * 6, quads };
  }

  // Small builder for the live pieces (Toto, dock, pins, path) in world coordinates.
  class MeshBuilder {
    constructor() { this.p = []; this.n = []; this.c = []; }
    tri(a, b, c, n, col) { for (const v of [a, b, c]) { this.p.push(v[0], v[1], v[2]); this.n.push(n[0], n[1], n[2]); this.c.push(col[0], col[1], col[2]); } }
    quad(a, b, c, d, n, col) { this.tri(a, b, c, n, col); this.tri(a, c, d, n, col); }
    cyl(cx, cy, z0, z1, r, col, seg = 24) {
      for (let i = 0; i < seg; i++) {
        const a0 = i / seg * Math.PI * 2, a1 = (i + 1) / seg * Math.PI * 2, am = (a0 + a1) / 2;
        const p0 = [cx + r * Math.cos(a0), cy + r * Math.sin(a0)], p1 = [cx + r * Math.cos(a1), cy + r * Math.sin(a1)];
        this.quad([p0[0], p0[1], z0], [p1[0], p1[1], z0], [p1[0], p1[1], z1], [p0[0], p0[1], z1], [Math.cos(am), Math.sin(am), 0], col);
        this.tri([cx, cy, z1], [p0[0], p0[1], z1], [p1[0], p1[1], z1], [0, 0, 1], col);
      }
    }
    box(cx, cy, z0, z1, sx, sy, yaw, col) {
      const c = Math.cos(yaw), s = Math.sin(yaw);
      const P = [[-sx, -sy], [sx, -sy], [sx, sy], [-sx, sy]].map(([x, y]) => [cx + x * c - y * s, cy + x * s + y * c]);
      this.quad([P[0][0], P[0][1], z1], [P[1][0], P[1][1], z1], [P[2][0], P[2][1], z1], [P[3][0], P[3][1], z1], [0, 0, 1], col);
      for (let i = 0; i < 4; i++) {
        const a = P[i], b = P[(i + 1) % 4], nx = b[1] - a[1], ny = a[0] - b[0], nl = Math.hypot(nx, ny) || 1;
        this.quad([a[0], a[1], z0], [b[0], b[1], z0], [b[0], b[1], z1], [a[0], a[1], z1], [nx / nl, ny / nl, 0], col);
      }
    }
    ribbon(ax, ay, bx, by, hw, z, col) {
      const dx = bx - ax, dy = by - ay, l = Math.hypot(dx, dy);
      if (l < 1e-6) return;
      const nx = -dy / l * hw, ny = dx / l * hw;
      this.quad([ax - nx, ay - ny, z], [bx - nx, by - ny, z], [bx + nx, by + ny, z], [ax + nx, ay + ny, z], [0, 0, 1], col);
    }
    arrow(x, y, yaw, len, hw, z, col) {
      const c = Math.cos(yaw), s = Math.sin(yaw);
      this.tri([x + c * len, y + s * len, z], [x - s * hw, y + c * hw, z], [x + s * hw, y - c * hw, z], [0, 0, 1], col);
    }
  }

  const hexToRgb = hex => {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
    if (!m) return [0.98, 0.8, 0.08];
    const n = parseInt(m[1], 16);
    return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255];
  };

  const api = { buildGeometry, groundPick, projectPoint, eyeOf, displayToWorld, worldToDisplay, MeshBuilder, HEIGHTS, rotZ, mul };
  if (typeof window !== 'undefined') window.__totoMap3d = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;

  // ====================== browser UI ======================
  if (typeof document === 'undefined') return;
  const mCanvas = document.getElementById('map-canvas');
  const toggleBtn = document.getElementById('map-3d-toggle');
  if (!mCanvas || !toggleBtn) return;

  const state3d = {
    on: false,
    wallMode: 'dollhouse',
    cam: { az: 0, el: 55 * Math.PI / 180, dist: 7, tx: 0, ty: 0, tz: 0 },
    sig: '',
    fitted: false,
    glFailed: false,
    kinect: true,                // Kinect depth -> live points + voxel memory
    floor: null,                 // fitted floor { n, d, nominal? }
    live: [],                    // last Kinect frame, world points stride 3
    liveAt: 0,
    lastYaw: null,
    voxels: (typeof window !== 'undefined' && window.__totoSensors3d) ? new window.__totoSensors3d.VoxelMap() : null,
    voxVersion: -1,
    voxCount: 0,
    voxCols: null,
    frames: 0,
  };
  const S3 = (typeof window !== 'undefined') ? window.__totoSensors3d : null;
  let gl = null, glCanvas = null, hud = null, hudCtx = null, box = null, controls = null, noteEl = null;
  let progMesh = null, progFloor = null;
  let wallBuf = null, dynBuf = null, floorTex = null, floorBuf = null, floorSize = 0;
  let pending = false;
  const toast = msg => { if (noteEl) noteEl.textContent = msg; };
  const store = {
    get: k => { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (_) { /* storage can be disabled */ } },
  };

  function compile(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader');
    return s;
  }
  function program(vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || 'link');
    return p;
  }

  function initGL() {
    if (gl) return true;
    if (state3d.glFailed) return false;
    try {
      glCanvas = document.createElement('canvas');
      gl = glCanvas.getContext('webgl', { antialias: true, alpha: false });
      if (!gl) throw new Error('no webgl');
      progMesh = program(
        'attribute vec3 aPos;attribute vec3 aNrm;attribute vec3 aCol;uniform mat4 uVP;uniform mat4 uW;uniform float uPointSize;uniform float uWorldSize;uniform float uFocalPx;' +
        'varying vec3 vN;varying vec3 vC;varying float vZ;' +
        'void main(){vec4 w=uW*vec4(aPos,1.0);vN=mat3(uW[0].xyz,uW[1].xyz,uW[2].xyz)*aNrm;vC=aCol;vZ=aPos.z;gl_Position=uVP*w;' +
        'gl_PointSize=uWorldSize>0.0?clamp(uWorldSize*uFocalPx/max(gl_Position.w,0.01),1.5,48.0):uPointSize;}',
        'precision mediump float;varying vec3 vN;varying vec3 vC;varying float vZ;uniform float uUnlit;uniform float uIsPoint;' +
        'void main(){if(uIsPoint>0.5&&length(gl_PointCoord-vec2(0.5))>0.5)discard;vec3 N=normalize(vN);' +
        'vec3 L1=normalize(vec3(-0.35,-0.55,0.8));vec3 L2=normalize(vec3(0.6,0.4,0.3));' +
        'float d=0.42+0.5*max(dot(N,L1),0.0)+0.2*max(dot(N,L2),0.0);float g=mix(0.7,1.0,clamp(vZ/1.2,0.0,1.0));' +
        'vec3 c=uUnlit>0.5?vC:vC*d*g;gl_FragColor=vec4(c,1.0);}');
      progFloor = program(
        'attribute vec3 aPos;attribute vec2 aUV;uniform mat4 uVP;uniform mat4 uW;varying vec2 vUV;' +
        'void main(){vUV=aUV;gl_Position=uVP*uW*vec4(aPos,1.0);}',
        'precision mediump float;varying vec2 vUV;uniform sampler2D uTex;uniform float uUseTex;' +
        'void main(){vec4 t=texture2D(uTex,vUV);if(uUseTex<0.5)t=vec4(0.08,0.35,0.43,0.8);gl_FragColor=vec4(t.rgb,t.a*0.96);}');
      wallBuf = { pos: gl.createBuffer(), nrm: gl.createBuffer(), col: gl.createBuffer(), count: 0 };
      dynBuf = { pos: gl.createBuffer(), nrm: gl.createBuffer(), col: gl.createBuffer(), count: 0 };
      floorBuf = gl.createBuffer();
      floorTex = gl.createTexture();
      return true;
    } catch (err) {
      state3d.glError = String((err && err.message) || err).slice(0, 300);
      gl = null; glCanvas = null; state3d.glFailed = true;
      return false;
    }
  }

  function buildUI() {
    box = document.createElement('div');
    box.id = 'map-3d-box';
    box.className = 'map3d-box';
    box.style.display = 'none';
    controls = document.createElement('div');
    controls.className = 'map-toolbar map3d-controls';
    const mk = (id, text, title) => {
      const b = document.createElement('button');
      b.type = 'button'; b.id = id; b.textContent = text; b.title = title || '';
      controls.appendChild(b); return b;
    };
    const walls = mk('map3d-walls', '', 'Switch wall height');
    mk('map3d-top', '⬇️ Top view', 'Look straight down');
    mk('map3d-reset', '↺ Reset view', 'Fit the whole room');
    const holder = document.createElement('div');
    holder.className = 'map3d-stage';
    hud = document.createElement('canvas');
    hud.className = 'map3d-hud';
    glCanvas.className = 'map3d-gl';
    holder.append(glCanvas, hud);
    noteEl = document.createElement('p');
    noteEl.className = 'map3d-note';
    noteEl.textContent = 'Drag to orbit · pinch or scroll to zoom · two fingers to pan · tap the floor to send Toto. Coloured dots are real Kinect 3D (blue low → red high); orange dots are the 8×8 ToF; fences in front are the iPhone. Without Kinect data, wall heights are estimates.';
    box.append(controls, holder, noteEl);
    mCanvas.before(box);
    hudCtx = hud.getContext('2d');
    const setWallLabel = () => { walls.textContent = '🧱 ' + HEIGHTS[state3d.wallMode].label; };
    setWallLabel();
    walls.addEventListener('click', () => {
      state3d.wallMode = WALL_MODES[(WALL_MODES.indexOf(state3d.wallMode) + 1) % WALL_MODES.length];
      store.set('toto.map3d.walls', state3d.wallMode);
      setWallLabel(); state3d.sig = ''; requestRender();
    });
    const kin = document.createElement('button');
    kin.type = 'button'; kin.id = 'map3d-kinect'; kin.title = 'Build real 3D from the Kinect depth camera';
    const setKin = () => { kin.textContent = state3d.kinect ? '📡 Kinect 3D: On' : '📡 Kinect 3D: Off'; kin.classList.toggle('active', state3d.kinect); };
    setKin();
    kin.addEventListener('click', () => {
      state3d.kinect = !state3d.kinect; store.set('toto.map3d.kinect', state3d.kinect ? '1' : '0');
      setKin(); syncNative(); requestRender();
    });
    const clr = document.createElement('button');
    clr.type = 'button'; clr.id = 'map3d-clear'; clr.textContent = '🧽 Clear 3D scan'; clr.title = 'Forget the Kinect 3D points collected so far';
    clr.addEventListener('click', () => { state3d.voxels?.clear(); state3d.live = []; state3d.voxCols = null; state3d.sig = ''; requestRender(); });
    controls.insertBefore(kin, controls.children[1]);
    controls.appendChild(clr);
    document.getElementById('map3d-top').addEventListener('click', () => { state3d.cam.az = 0; state3d.cam.el = EL_MAX; requestRender(); });
    document.getElementById('map3d-reset').addEventListener('click', () => { fitCamera(true); requestRender(); });
    attachPointer();
  }

  const data = () => (typeof window.__totoMapData === 'function' ? window.__totoMapData() : null);

  function fitCamera(force) {
    const d = data(); if (!d) return;
    const cam = state3d.cam;
    const rot = d.rot || 0;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    const grow = (x, y) => {
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      const [dx, dy] = worldToDisplay(x, y, rot);
      minX = Math.min(minX, dx); maxX = Math.max(maxX, dx); minY = Math.min(minY, dy); maxY = Math.max(maxY, dy);
    };
    const b = d.slamMap && d.slamMap.bounds;
    if (b) { grow(b.minX, b.minY); grow(b.maxX, b.maxY); grow(b.minX, b.maxY); grow(b.maxX, b.minY); }
    if (d.hasMap && d.pose) grow(d.pose.x, d.pose.y);
    if (!Number.isFinite(minX)) { cam.tx = 0; cam.ty = 0; cam.tz = 0; cam.dist = 6; return; }
    const span = Math.max(maxX - minX, maxY - minY, 2.5);
    cam.tx = (minX + maxX) / 2; cam.ty = (minY + maxY) / 2; cam.tz = 0;
    cam.dist = Math.max(3, Math.min(60, span * 1.45));
    if (force) { cam.az = 0; cam.el = 55 * Math.PI / 180; }
    state3d.fitted = true;
  }
  function centerOnToto() {
    const d = data();
    if (!d || !d.hasMap || !d.pose) { fitCamera(false); return; }
    const [dx, dy] = worldToDisplay(d.pose.x, d.pose.y, d.rot || 0);
    state3d.cam.tx = dx; state3d.cam.ty = dy; state3d.cam.tz = 0;
  }

  function uploadStatic(sm) {
    const mode = HEIGHTS[state3d.wallMode];
    let heightAt = null;
    if (mode.measured && state3d.voxels) {
      const cols = state3d.voxels.columnHeights(3), vs = state3d.voxels.size;
      state3d.voxCols = cols;
      // tallest confirmed voxel column within one voxel of the cell centre
      heightAt = (x, y) => {
        const ix = Math.floor(x / vs), iy = Math.floor(y / vs);
        let best = null;
        for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) {
          const h = cols.get((ix + dx) + ',' + (iy + dy));
          if (h && (!best || h > best)) best = h;
        }
        return best;
      };
    }
    const geo = buildGeometry(sm, mode, heightAt);
    const put = (buf, arr) => { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW); };
    put(wallBuf.pos, geo.pos); put(wallBuf.nrm, geo.nrm); put(wallBuf.col, geo.col);
    wallBuf.count = geo.vertexCount;
    // Floor quad with the same floor picture the 2D map draws (image row 0 is the top, +Y).
    const x0 = sm.ox, x1 = sm.ox + sm.w * sm.res, y0 = sm.oy, y1 = sm.oy + sm.h * sm.res;
    const q = new Float32Array([
      x0, y0, 0, 0, 1, x1, y0, 0, 1, 1, x1, y1, 0, 1, 0,
      x0, y0, 0, 0, 1, x1, y1, 0, 1, 0, x0, y1, 0, 0, 0]);
    gl.bindBuffer(gl.ARRAY_BUFFER, floorBuf); gl.bufferData(gl.ARRAY_BUFFER, q, gl.STATIC_DRAW);
    floorSize = 6;
    state3d.texOk = false;
    try {
      const max = gl.getParameter(gl.MAX_TEXTURE_SIZE);
      if (sm.floorCanvas && sm.w <= max && sm.h <= max) {
        gl.bindTexture(gl.TEXTURE_2D, floorTex);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, sm.floorCanvas);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        state3d.texOk = true;
      }
    } catch (_) { state3d.texOk = false; }
  }

  function mapSignature(sm) {
    if (!sm) return 'none:' + state3d.wallMode;
    let sum = 0;
    const wp = sm.wallPts || [], fp = sm.furniturePts || [];
    for (let i = 0; i < wp.length; i++) sum += wp[i] * (1 + (i % 7));
    for (let i = 0; i < fp.length; i++) sum += fp[i] * (2 + (i % 5));
    const vox = HEIGHTS[state3d.wallMode].measured && state3d.voxels ? Math.floor(state3d.voxels.version / 5) : 0;
    return [sm.w, sm.h, sm.res, sm.ox, sm.oy, wp.length, fp.length, Math.round(sum * 1000), state3d.wallMode, vox].join('|');
  }

  function buildDynamic(d) {
    const mb = new MeshBuilder();
    const R = (x, y) => [x, y];                              // geometry stays in world space; uW applies the rotation
    if (d.hasMap && d.pose) {
      const { x, y, yaw } = d.pose;
      mb.cyl(x, y, 0.0, 0.14, 0.17, [0.16, 0.62, 0.55], 28);
      mb.cyl(x, y, 0.14, 0.23, 0.15, [0.43, 0.91, 0.75], 28);
      mb.box(x + Math.cos(yaw) * 0.12, y + Math.sin(yaw) * 0.12, 0.15, 0.21, 0.05, 0.07, yaw, [0.9, 0.98, 1.0]);
      mb.arrow(x, y, yaw, 0.5, 0.12, 0.012, [0.99, 0.88, 0.28]);
    }
    const dock = d.dock;
    if (dock && Number.isFinite(dock.x_m) && Number.isFinite(dock.y_m)) {
      mb.cyl(dock.x_m, dock.y_m, 0, 0.03, 0.2, [0.29, 0.87, 0.5], 28);
    }
    for (const p of d.pins || []) {
      if (!p || p.isDock || !Number.isFinite(p.x_m) || !Number.isFinite(p.y_m)) continue;
      const c = hexToRgb(p.color);
      mb.cyl(p.x_m, p.y_m, 0, 0.9, 0.018, c, 10);
      mb.cyl(p.x_m, p.y_m, 0.9, 0.98, 0.07, c, 14);
    }
    if (d.hasMap && d.pose && Array.isArray(d.plannedPath) && d.plannedPath.length) {
      let px = d.pose.x, py = d.pose.y;
      for (const pt of d.plannedPath) {
        const x = Array.isArray(pt) ? pt[0] : pt && pt.x_m, y = Array.isArray(pt) ? pt[1] : pt && pt.y_m;
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        mb.ribbon(px, py, x, y, 0.035, 0.02, [0.99, 0.88, 0.28]);
        px = x; py = y;
      }
    }
    const g = window.__totoMapGoal;
    const marks = [];
    if (g && g.trip) marks.push({ pt: g.trip, color: g.trip.status === 'Arrived' ? [0.54, 0.93, 0.82] : [0.95, 0.79, 0.51], label: g.trip.status });
    if (g && g.target) marks.push({ pt: g.target, color: [0.49, 0.83, 0.99], label: 'Here?' });
    for (const m of marks) {
      mb.cyl(m.pt.x, m.pt.y, 0, 0.012, 0.16, m.color, 24);
      mb.cyl(m.pt.x, m.pt.y, 0, 1.1, 0.02, m.color, 10);
    }
    return { mb, marks };
  }

  function bindAttribs(prog, buf) {
    const loc = n => gl.getAttribLocation(prog, n);
    for (const [name, key, size] of [['aPos', 'pos', 3], ['aNrm', 'nrm', 3], ['aCol', 'col', 3]]) {
      const l = loc(name);
      if (l < 0) continue;
      gl.bindBuffer(gl.ARRAY_BUFFER, buf[key]);
      gl.enableVertexAttribArray(l);
      gl.vertexAttribPointer(l, size, gl.FLOAT, false, 0, 0);
    }
  }

  function badge(ctx, x, y, text, color) {
    ctx.font = '700 11.5px sans-serif';
    const w = ctx.measureText(text).width + 14, h = 20;
    const bx = Math.max(4, Math.min(ctx.canvas._cssW - w - 4, x - w / 2)), by = Math.max(4, y - h - 8);
    ctx.fillStyle = 'rgba(7,17,26,0.92)'; ctx.strokeStyle = color; ctx.lineWidth = 1.3;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(bx, by, w, h, 6); else ctx.rect(bx, by, w, h);
    ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#f8fafc'; ctx.fillText(text, bx + 7, by + 14);
  }

  function render() {
    pending = false;
    if (!state3d.on || !gl) return;
    const cssW = hud.clientWidth, cssH = hud.clientHeight;
    if (!cssW || !cssH) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const pw = Math.round(cssW * dpr), ph = Math.round(cssH * dpr);
    if (glCanvas.width !== pw || glCanvas.height !== ph) { glCanvas.width = pw; glCanvas.height = ph; hud.width = pw; hud.height = ph; }
    hudCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    hudCtx.clearRect(0, 0, cssW, cssH);
    hudCtx.canvas._cssW = cssW;

    const d = data();
    gl.viewport(0, 0, pw, ph);
    gl.clearColor(0.027, 0.067, 0.1, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!d || !d.connected || (!d.hasMap && !d.slamMap)) {
      hudCtx.fillStyle = '#a3b7c5'; hudCtx.font = '600 14px sans-serif'; hudCtx.textAlign = 'center';
      hudCtx.fillText('Map unavailable', cssW / 2, cssH / 2 - 6);
      hudCtx.font = '12px sans-serif'; hudCtx.fillStyle = '#7893a5';
      hudCtx.fillText(d && d.connected ? 'Scan the room first' : 'Connect to view the house in 3D', cssW / 2, cssH / 2 + 16);
      hudCtx.textAlign = 'left';
      return;
    }
    const sm = d.slamMap;
    const sig = mapSignature(sm);
    if (sig !== state3d.sig) {
      state3d.sig = sig;
      if (sm) uploadStatic(sm); else { wallBuf.count = 0; floorSize = 0; }
      if (!state3d.fitted) fitCamera(true);
    }
    const rot = d.rot || 0;
    const uVP = viewProj(state3d.cam, cssW / cssH);
    const uW = rotZ(rot);
    gl.enable(gl.DEPTH_TEST);

    // floor picture
    if (floorSize) {
      gl.useProgram(progFloor);
      gl.uniformMatrix4fv(gl.getUniformLocation(progFloor, 'uVP'), false, uVP);
      gl.uniformMatrix4fv(gl.getUniformLocation(progFloor, 'uW'), false, uW);
      gl.uniform1f(gl.getUniformLocation(progFloor, 'uUseTex'), state3d.texOk ? 1 : 0);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, floorTex);
      gl.uniform1i(gl.getUniformLocation(progFloor, 'uTex'), 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, floorBuf);
      const aP = gl.getAttribLocation(progFloor, 'aPos'), aU = gl.getAttribLocation(progFloor, 'aUV');
      gl.enableVertexAttribArray(aP); gl.vertexAttribPointer(aP, 3, gl.FLOAT, false, 20, 0);
      gl.enableVertexAttribArray(aU); gl.vertexAttribPointer(aU, 2, gl.FLOAT, false, 20, 12);
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
      gl.drawArrays(gl.TRIANGLES, 0, floorSize);
      gl.depthMask(true); gl.disable(gl.BLEND);
      gl.disableVertexAttribArray(aU);
    }

    gl.useProgram(progMesh);
    gl.uniformMatrix4fv(gl.getUniformLocation(progMesh, 'uVP'), false, uVP);
    gl.uniformMatrix4fv(gl.getUniformLocation(progMesh, 'uW'), false, uW);
    gl.uniform1f(gl.getUniformLocation(progMesh, 'uPointSize'), 1);
    gl.uniform1f(gl.getUniformLocation(progMesh, 'uIsPoint'), 0);
    gl.uniform1f(gl.getUniformLocation(progMesh, 'uUnlit'), 0);

    if (wallBuf.count) { bindAttribs(progMesh, wallBuf); gl.drawArrays(gl.TRIANGLES, 0, wallBuf.count); }

    const { mb, marks } = buildDynamic(d);
    if (mb.p.length) {
      const put = (buf, arr) => { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(arr), gl.DYNAMIC_DRAW); };
      put(dynBuf.pos, mb.p); put(dynBuf.nrm, mb.n); put(dynBuf.col, mb.c);
      bindAttribs(progMesh, dynBuf);
      gl.drawArrays(gl.TRIANGLES, 0, mb.p.length / 3);
    }

    gl.uniform1f(gl.getUniformLocation(progMesh, 'uWorldSize'), 0);
    const focalPx = (ph / 2) / Math.tan(FOV / 2);
    const drawPoints = (pts, colorFn, opts) => {
      const n = pts.length / 3;
      if (!n) return;
      const p = new Float32Array(pts), nr = new Float32Array(n * 3), c = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) { nr[i * 3 + 2] = 1; const col = colorFn(pts[i * 3 + 2]); c[i * 3] = col[0]; c[i * 3 + 1] = col[1]; c[i * 3 + 2] = col[2]; }
      const put = (buf, arr) => { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.DYNAMIC_DRAW); };
      put(dynBuf.pos, p); put(dynBuf.nrm, nr); put(dynBuf.col, c);
      bindAttribs(progMesh, dynBuf);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uIsPoint'), 1);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uUnlit'), 1);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uFocalPx'), focalPx);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uWorldSize'), opts.world || 0);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uPointSize'), (opts.px || 3) * dpr);
      gl.drawArrays(gl.POINTS, 0, n);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uWorldSize'), 0);
    };
    if (S3 && state3d.kinect) {
      // remembered Kinect voxels (confirmed in >= 2 frames), rebuilt when the voxel map grows
      if (state3d.voxels && state3d.voxVersion !== state3d.voxels.version) {
        state3d.voxPts = state3d.voxels.solid(3);
        state3d.voxVersion = state3d.voxels.version;
      }
      if (state3d.voxPts && state3d.voxPts.length) drawPoints(state3d.voxPts, S3.heightColor, { world: S3.VOXEL_M * 1.05 });
      // the newest frame, brighter, so you can see what the Kinect sees right now
      if (state3d.live.length && Date.now() - state3d.liveAt < 4000) drawPoints(state3d.live, h => S3.heightColor(h).map(v => Math.min(1, v * 1.25 + 0.08)), { px: 2.2 });
    }
    // 8x8 ToF boards: live only (mount angles not verified, so never stored)
    if (S3 && d.hasMap && d.pose && Array.isArray(d.tof)) {
      const tp = [];
      for (const t of d.tof) tp.push(...S3.tofToWorld(t.grid, t.label, d.pose));
      state3d.tofCount = tp.length / 3;
      if (tp.length) drawPoints(tp, () => [0.99, 0.55, 0.2], { px: 5 });
    } else state3d.tofCount = 0;
    // iPhone forward clearance fences
    if (S3 && d.hasMap && d.pose && d.phone) {
      const fences = S3.phoneFences(d.phone, d.pose);
      state3d.phoneZones = fences.length;
      if (fences.length) {
        const fb = new MeshBuilder();
        for (const f of fences) {
          const col = f.near ? [0.98, 0.57, 0.24] : [0.2, 0.83, 0.6];
          const nx = f.y1 - f.y0, ny = f.x0 - f.x1, nl = Math.hypot(nx, ny) || 1;
          fb.quad([f.x0, f.y0, 0], [f.x1, f.y1, 0], [f.x1, f.y1, 0.3], [f.x0, f.y0, 0.3], [nx / nl, ny / nl, 0], col);
          fb.quad([f.x1, f.y1, 0], [f.x0, f.y0, 0], [f.x0, f.y0, 0.3], [f.x1, f.y1, 0.3], [-nx / nl, -ny / nl, 0], col);
        }
        const put = (buf, arr) => { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(arr), gl.DYNAMIC_DRAW); };
        put(dynBuf.pos, fb.p); put(dynBuf.nrm, fb.n); put(dynBuf.col, fb.c);
        bindAttribs(progMesh, dynBuf);
        gl.uniform1f(gl.getUniformLocation(progMesh, 'uIsPoint'), 0);
        gl.uniform1f(gl.getUniformLocation(progMesh, 'uUnlit'), 0);
        gl.drawArrays(gl.TRIANGLES, 0, fb.p.length / 3);
      }
    } else state3d.phoneZones = 0;

    // live LiDAR dots
    const lid = d.lidar;
    if (lid && lid.length >= 2) {
      const n = lid.length / 2, p = new Float32Array(n * 3), nr = new Float32Array(n * 3), c = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) { p[i * 3] = lid[i * 2]; p[i * 3 + 1] = lid[i * 2 + 1]; p[i * 3 + 2] = 0.12; nr[i * 3 + 2] = 1; c[i * 3] = 0.22; c[i * 3 + 1] = 0.74; c[i * 3 + 2] = 0.97; }
      const put = (buf, arr) => { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.DYNAMIC_DRAW); };
      put(dynBuf.pos, p); put(dynBuf.nrm, nr); put(dynBuf.col, c);
      bindAttribs(progMesh, dynBuf);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uPointSize'), 3 * dpr);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uIsPoint'), 1);
      gl.uniform1f(gl.getUniformLocation(progMesh, 'uUnlit'), 1);
      gl.drawArrays(gl.POINTS, 0, n);
    }

    // labels
    const proj = (x, y, z) => { const [dx, dy] = worldToDisplay(x, y, rot); return projectPoint(state3d.cam, cssW, cssH, dx, dy, z); };
    for (const p of d.pins || []) {
      if (!p || !Number.isFinite(p.x_m) || !Number.isFinite(p.y_m)) continue;
      const s = proj(p.x_m, p.y_m, p.isDock ? 0.25 : 1.05);
      if (!s) continue;
      badge(hudCtx, s[0], s[1], p.isDock ? '⚡ Charging Dock' : `${p.icon || '📍'} ${String(p.label || '').replace(/\b\w/g, ch => ch.toUpperCase())}`, p.isDock ? '#4ade80' : (p.color || '#facc15'));
    }
    if (d.hasMap && d.pose) {
      const s = proj(d.pose.x, d.pose.y, 0.34);
      if (s) badge(hudCtx, s[0], s[1], '🤖 Toto', '#6ee7be');
    }
    for (const m of marks) {
      const s = proj(m.pt.x, m.pt.y, 1.2);
      if (s) badge(hudCtx, s[0], s[1], m.label, '#' + m.color.map(v => Math.round(v * 255).toString(16).padStart(2, '0')).join(''));
    }
    hudCtx.font = '600 12px sans-serif';
    const head = `🧊 3D · ${HEIGHTS[state3d.wallMode].label}${sm ? '' : ' · no SLAM map yet'}`;
    const hw = hudCtx.measureText(head).width;
    hudCtx.fillStyle = 'rgba(7,17,26,0.86)'; hudCtx.fillRect(8, 8, hw + 18, 24);
    hudCtx.fillStyle = '#e2f1f8'; hudCtx.fillText(head, 17, 24);
    const parts = [];
    if (state3d.kinect) {
      const fresh = Date.now() - state3d.liveAt < 4000;
      if (!fresh && !state3d.frames) parts.push('📡 Kinect: waiting for depth…');
      else {
        const fl = state3d.floor;
        const tilt = fl ? Math.atan2(fl.n[2], -fl.n[1]) * 180 / Math.PI : NaN;
        parts.push(`📡 Kinect ${fresh ? 'live' : 'paused'} · ${(state3d.voxels?.count || 0).toLocaleString()} voxels` +
          (fl ? ` · cam ${fl.d.toFixed(2)} m, tilt ${tilt.toFixed(0)}°${fl.nominal ? ' (motor)' : ' (floor fit)'}` : ''));
      }
    }
    if (state3d.tofCount) parts.push(`🟠 ToF ${state3d.tofCount} pts`);
    if (state3d.phoneZones) parts.push('📱 iPhone clearance');
    if (parts.length) {
      hudCtx.font = '600 11px sans-serif';
      const line = parts.join('  ·  '), lw = hudCtx.measureText(line).width;
      hudCtx.fillStyle = 'rgba(7,17,26,0.86)'; hudCtx.fillRect(8, cssH - 30, lw + 18, 22);
      hudCtx.fillStyle = '#bfe3f2'; hudCtx.fillText(line, 17, cssH - 15);
    }
  }

  // ---- Kinect depth frames (from core.js, only while 3D + Kinect are on) ----
  let depthCanvas = null, depthCtx = null;
  function onDepthFrame(img) {
    if (!state3d.on || !state3d.kinect || !S3 || !img || !img.naturalWidth) return;
    const d = data();
    if (!d || !d.connected) return;
    const W = 160, H = Math.round(160 * img.naturalHeight / img.naturalWidth);
    if (!depthCanvas) { depthCanvas = document.createElement('canvas'); depthCtx = depthCanvas.getContext('2d', { willReadFrequently: true }); }
    if (depthCanvas.width !== W || depthCanvas.height !== H) { depthCanvas.width = W; depthCanvas.height = H; }
    depthCtx.imageSmoothingEnabled = false;             // never blend colours: blended TURBO colours are wrong depths
    depthCtx.drawImage(img, 0, 0, W, H);
    let pix;
    try { pix = depthCtx.getImageData(0, 0, W, H); } catch (_) { return; }
    const pts = S3.depthToPoints(pix, img.naturalWidth, img.naturalHeight);
    if (pts.length < 40) return;
    const fit = S3.fitFloor(pts);
    state3d.floor = fit ? S3.smoothFloor(state3d.floor, fit) : (state3d.floor && !state3d.floor.nominal ? state3d.floor : S3.nominalFloor(d.tiltDeg));
    if (!d.hasMap || !d.pose) return;
    const world = S3.opticalToWorld(pts, state3d.floor, d.pose);
    const obs = [];
    for (let i = 0; i < world.length; i += 3) {
      if (world[i + 2] >= 0.07) obs.push(world[i], world[i + 1], world[i + 2]);
    }
    state3d.live = obs; state3d.liveAt = Date.now(); state3d.frames++;
    // Only remember frames while Toto is not turning quickly (pose and depth may be out of step)
    const yaw = d.pose.yaw, turning = state3d.lastYaw !== null && Math.abs(Math.atan2(Math.sin(yaw - state3d.lastYaw), Math.cos(yaw - state3d.lastYaw))) > 0.12;
    state3d.lastYaw = yaw;
    if (!turning && state3d.voxels && obs.length) state3d.voxels.add(obs);
    requestRender();
  }
  window.__onTotoDepthFrame = onDepthFrame;
  function syncNative() {
    try { window.TotoAndroid?.setMap3dView?.(!!(state3d.on && state3d.kinect)); } catch (_) { /* older app shell */ }
  }

  function requestRender() {
    if (!state3d.on || pending) return;
    pending = true;
    requestAnimationFrame(render);
  }
  window.__totoMap3dRender = requestRender;

  // ---- touch / mouse ----
  function attachPointer() {
    const ptrs = new Map();
    let tap = null, moved = false, maxPtrs = 0, pinch = null;
    const pt = ev => { const r = hud.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    hud.addEventListener('pointerdown', ev => {
      hud.setPointerCapture?.(ev.pointerId);
      ptrs.set(ev.pointerId, pt(ev));
      maxPtrs = Math.max(maxPtrs, ptrs.size);
      if (ptrs.size === 1) { tap = { p: pt(ev), t: Date.now() }; moved = false; }
      if (ptrs.size === 2) {
        const [a, b] = [...ptrs.values()];
        pinch = { cx: (a[0] + b[0]) / 2, cy: (a[1] + b[1]) / 2, d: Math.max(10, Math.hypot(b[0] - a[0], b[1] - a[1])) };
      }
    });
    hud.addEventListener('pointermove', ev => {
      if (!ptrs.has(ev.pointerId)) return;
      const prev = ptrs.get(ev.pointerId), cur = pt(ev);
      ptrs.set(ev.pointerId, cur);
      const cam = state3d.cam;
      if (ptrs.size === 1 && tap) {
        if (!moved && Math.hypot(cur[0] - tap.p[0], cur[1] - tap.p[1]) > 8) moved = true;
        if (moved) {
          cam.az -= (cur[0] - prev[0]) * 0.008;
          cam.el = Math.max(EL_MIN, Math.min(EL_MAX, cam.el + (cur[1] - prev[1]) * 0.006));
          requestRender();
        }
      } else if (ptrs.size === 2 && pinch) {
        const [a, b] = [...ptrs.values()];
        const ncx = (a[0] + b[0]) / 2, ncy = (a[1] + b[1]) / 2, nd = Math.max(10, Math.hypot(b[0] - a[0], b[1] - a[1]));
        cam.dist = Math.max(1.2, Math.min(80, cam.dist * pinch.d / nd));
        const mpp = 2 * Math.tan(FOV / 2) * cam.dist / Math.max(1, hud.clientHeight);
        const rdx = ncx - pinch.cx, rdy = ncy - pinch.cy;
        cam.tx += (-Math.cos(cam.az) * rdx - Math.sin(cam.az) * rdy / Math.sin(cam.el)) * mpp;
        cam.ty += (-Math.sin(cam.az) * rdx + Math.cos(cam.az) * rdy / Math.sin(cam.el)) * mpp;
        pinch = { cx: ncx, cy: ncy, d: nd };
        moved = true;
        requestRender();
      }
    });
    const end = ev => {
      if (!ptrs.delete(ev.pointerId)) return;
      if (ptrs.size < 2) pinch = null;
      if (ptrs.size === 0) {
        const wasTap = tap && !moved && maxPtrs === 1 && Date.now() - tap.t < 700;
        const p = tap && tap.p;
        tap = null; maxPtrs = 0; moved = false;
        if (wasTap && p) onTap(p[0], p[1]);
      }
    };
    hud.addEventListener('pointerup', end);
    hud.addEventListener('pointercancel', end);
    hud.addEventListener('wheel', ev => {
      ev.preventDefault();
      state3d.cam.dist = Math.max(1.2, Math.min(80, state3d.cam.dist * (1 + ev.deltaY * 0.0015)));
      requestRender();
    }, { passive: false });
  }

  function onTap(sx, sy) {
    const d = data();
    if (!d || !d.connected) return;
    if (typeof window.__totoMapEditActive === 'function' && window.__totoMapEditActive()) {
      setMode(false);                                    // moving/picking pins needs the flat map
      toast('Switched to 2D to finish editing a place.');
      return;
    }
    const g = groundPick(state3d.cam, hud.clientWidth, hud.clientHeight, sx, sy);
    if (!g) return;
    const [x, y] = displayToWorld(g[0], g[1], d.rot || 0);
    window.dispatchEvent(new CustomEvent('toto-map-tap', { detail: { x, y, known: !!d.hasMap } }));
  }

  function setMode(on) {
    if (on) {
      if (!initGL()) { toggleBtn.title = '3D could not start: ' + (state3d.glError || 'WebGL unavailable'); toggleBtn.textContent = '🧊 3D unavailable'; return; }
      if (!box) buildUI();
    }
    state3d.on = !!on;
    store.set('toto.map3d', on ? '1' : '0');
    toggleBtn.classList.toggle('active', state3d.on);
    toggleBtn.textContent = state3d.on ? '🗺️ 2D' : '🧊 3D';
    if (box) box.style.display = state3d.on ? '' : 'none';
    mCanvas.style.display = state3d.on ? 'none' : '';
    if (state3d.on) { state3d.sig = ''; if (!state3d.fitted) fitCamera(true); requestRender(); }
    else if (typeof window.__totoDrawMap === 'function') window.__totoDrawMap();
    syncNative();
  }

  toggleBtn.addEventListener('click', () => setMode(!state3d.on));

  // Zoom / Fit / Toto in the shared toolbar drive the 3D camera while 3D is on.
  const toolbar = toggleBtn.closest('.map-toolbar');
  if (toolbar) {
    toolbar.addEventListener('click', ev => {
      if (!state3d.on) return;
      const id = ev.target && ev.target.closest ? (ev.target.closest('button') || {}).id : '';
      const cam = state3d.cam;
      if (id === 'map-zoom-in') cam.dist = Math.max(1.2, cam.dist / 1.3);
      else if (id === 'map-zoom-out') cam.dist = Math.min(80, cam.dist * 1.3);
      else if (id === 'map-fit') fitCamera(false);
      else if (id === 'map-center-toto') centerOnToto();
      else return;
      ev.stopPropagation(); ev.stopImmediatePropagation();
      requestRender();
    }, true);
  }
  window.addEventListener('resize', requestRender);
  window.addEventListener('orientationchange', () => setTimeout(requestRender, 250));

  const savedWalls = store.get('toto.map3d.walls');
  if (savedWalls && HEIGHTS[savedWalls]) state3d.wallMode = savedWalls;
  if (store.get('toto.map3d.kinect') === '0') state3d.kinect = false;
  if (store.get('toto.map3d') === '1') setTimeout(() => setMode(true), 0);
})();
