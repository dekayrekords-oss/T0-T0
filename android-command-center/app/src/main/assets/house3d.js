// Toto Remote 3.2: the 3D house on the Map tab.
//
// Draws the Gaussian-splat model of the house (see house3d_core.js for what that is and the file layout)
// with WebGL2, written from scratch for this app.  You can orbit it, look straight down, or look through
// Toto's eyes from where he is standing.  Toto and the saved places are drawn on top, because the model
// is in the same frame as the house map.
//
// Where the model comes from: it is built on Meow and Toto hands it to the app.
//   * Toto's snapshot says what exists:  brain.house3d = { enabled, models: [{ id, name, location, count, bytes,
//       built_at }], building: { stage, percent } | null }
//       3.3 adds: scan (a running scan), scans (kept on Meow), can_scan, note, last_error; and the actions
//       house3d_scan_start / house3d_scan_stop / house3d_build / house3d_delete sent with T.send
//   * the app asks for one:              TotoAndroid.fetchHouse3d(id)
//   * it arrives in pieces:              window.__onTotoHouse3d({ id, seq, b64, total_bytes, last })   or { id, error }
// Until Toto has a model, this screen says so and asks him for nothing.
// Nothing here drives Toto.  Since 3.3 this screen can start and stop a scan (his Kinect's pictures go to Meow while one runs).
(() => {
  'use strict';
  const T = window.Toto, C = window.TotoHouse3dCore;
  if (!T || !C) return;
  const { el, $ } = T;
  const stage = $('map-stage'), toggle = $('map-house-toggle');
  if (!stage || !toggle) return;

  const FOV = 55 * Math.PI / 180, NEAR = 0.05, FAR = 250;
  const EL_MIN = 5 * Math.PI / 180, EL_MAX = 89 * Math.PI / 180, FP_EL = 60 * Math.PI / 180;
  const S = {
    on: false, model: null, info: null, gen: 0,
    cam: C.fitCamera(null, FOV, 1), fitted: false,
    loading: null,            // { id, name, parts: [], got, total }
    err: '', glErr: '', panelOpen: false,
    waiting: '', waitTimer: null, confirm: null,      // 3.3: a scan / build / delete Toto has been asked for; what Delete is waiting to be confirmed
    order: 0, sortedRow: null, sorting: false, sortDirty: false, sortMs: 0,
    moving: false, moveTimer: null, lost: false,
  };
  let box = null, glc = null, hud = null, hctx = null, panel = null, chip = null, btns = null;
  let gl = null, prog = null, vao = null, quadBuf = null, idxBuf = null, geoTex = null, colTex = null, U = null, maxBlobs = 0;
  let worker = null, workerBad = false, mainSort = null, pending = false;

  const VS = `#version 300 es
precision highp float; precision highp int;
uniform highp sampler2D uGeo; uniform highp sampler2D uCol;
uniform mat4 uView; uniform mat4 uProj; uniform vec2 uFocal; uniform vec2 uViewport;
layout(location = 0) in vec2 aCorner;
layout(location = 1) in uint aIndex;
out vec4 vColor; out vec2 vPos;
const int W = ${C.GEO_W};
void main() {
  int i = int(aIndex), t = i * 3;
  vec3 c = texelFetch(uGeo, ivec2(t % W, t / W), 0).xyz;
  vec4 cam = uView * vec4(c, 1.0);
  vec4 clip = uProj * cam;
  float lim = 1.4 * clip.w;
  vec4 col = texelFetch(uCol, ivec2(i % W, i / W), 0);
  if (cam.z > -${NEAR.toFixed(3)} || clip.x < -lim || clip.x > lim || clip.y < -lim || clip.y > lim || col.a < 0.004) { gl_Position = vec4(0.0, 0.0, 2.0, 1.0); return; }
  vec3 ca = texelFetch(uGeo, ivec2((t + 1) % W, (t + 1) / W), 0).xyz;
  vec3 cb = texelFetch(uGeo, ivec2((t + 2) % W, (t + 2) / W), 0).xyz;
  mat3 cov = mat3(ca.x, ca.y, ca.z, ca.y, cb.x, cb.y, ca.z, cb.y, cb.z);
  float d = -cam.z;
  mat3 J = mat3(uFocal.x / d, 0.0, 0.0, 0.0, uFocal.y / d, 0.0, uFocal.x * cam.x / (d * d), uFocal.y * cam.y / (d * d), 0.0);
  mat3 Tm = J * mat3(uView);
  mat3 c2 = Tm * cov * transpose(Tm);
  float a = c2[0][0] + 0.3, b = c2[0][1], cc = c2[1][1] + 0.3;
  float mid = 0.5 * (a + cc), rad = length(vec2(0.5 * (a - cc), b));
  float l1 = mid + rad, l2 = max(mid - rad, 0.1);
  vec2 v1 = abs(b) < 1e-6 ? (a >= cc ? vec2(1.0, 0.0) : vec2(0.0, 1.0)) : normalize(vec2(b, l1 - a));
  vec2 major = min(sqrt(2.0 * l1), 1024.0) * v1;
  vec2 minor = min(sqrt(2.0 * l2), 1024.0) * vec2(v1.y, -v1.x);
  gl_Position = vec4(clip.xy / clip.w + (aCorner.x * major + aCorner.y * minor) * 2.0 / uViewport, 0.0, 1.0);
  vColor = col; vPos = aCorner;
}`;
  const FS = `#version 300 es
precision highp float;
in vec4 vColor; in vec2 vPos; out vec4 o;
void main() { float A = -dot(vPos, vPos); if (A < -4.0) discard; float B = exp(A) * vColor.a; o = vec4(B * vColor.rgb, B); }`;

  // ------------------------------------------------------------------ WebGL
  function compile(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader did not compile');
    return s;
  }
  function initGL() {
    if (gl && !S.lost) return true;
    try {
      if (!glc) glc = el('canvas', { className: 'h3d-gl' });
      gl = glc.getContext('webgl2', { antialias: false, alpha: false, depth: false, stencil: false, powerPreference: 'high-performance' });
      if (!gl) throw new Error('this phone’s browser part has no WebGL2');
      prog = gl.createProgram();
      gl.attachShader(prog, compile(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FS));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog) || 'shader did not link');
      U = {}; for (const n of ['uGeo', 'uCol', 'uView', 'uProj', 'uFocal', 'uViewport']) U[n] = gl.getUniformLocation(prog, n);
      vao = gl.createVertexArray(); gl.bindVertexArray(vao);
      quadBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-2, -2, 2, -2, -2, 2, 2, 2]), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      idxBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, idxBuf);
      gl.enableVertexAttribArray(1); gl.vertexAttribIPointer(1, 1, gl.UNSIGNED_INT, 0, 0); gl.vertexAttribDivisor(1, 1);
      gl.bindVertexArray(null);
      geoTex = gl.createTexture(); colTex = gl.createTexture();
      const maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE) || 2048;
      maxBlobs = Math.floor(Math.min(maxTex, 8192) * C.GEO_W / 3);
      if (!glc.__h3dBound) {
        glc.__h3dBound = true;
        glc.addEventListener('webglcontextlost', ev => { ev.preventDefault(); S.lost = true; S.order = 0; });
        glc.addEventListener('webglcontextrestored', () => { S.lost = true; if (initGL() && S.model) { upload(); S.sortedRow = null; requestRender(); } });
      }
      S.lost = false; S.glErr = '';
      return true;
    } catch (err) { S.glErr = String(err && err.message || err); gl = null; return false; }
  }
  function tex(t, unit, internal, w, h, format, type, data) {
    gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, internal, w, h, 0, format, type, data);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
  }
  function upload() {
    const m = S.model;
    tex(geoTex, 0, gl.RGBA32F, C.GEO_W, m.geoH, gl.RGBA, gl.FLOAT, m.geo);
    tex(colTex, 1, gl.RGBA8, C.GEO_W, m.colH, gl.RGBA, gl.UNSIGNED_BYTE, m.col);
    S.order = 0;
  }

  // ------------------------------------------------------------------ depth order (a worker when the phone allows one)
  function startWorker() {
    if (worker || workerBad) return;
    try {
      const src = 'const sort=(' + C.sorterFactory.toString() + ')();let pos=null,n=0;' +
        'onmessage=e=>{const m=e.data;if(m.pos){pos=m.pos;n=m.n;return;}if(!pos)return;const t=Date.now();const o=sort(pos,n,m.r[0],m.r[1],m.r[2],m.r[3],m.near);postMessage({gen:m.gen,order:o,ms:Date.now()-t},[o.buffer]);};';
      const url = URL.createObjectURL(new Blob([src], { type: 'text/javascript' }));
      worker = new Worker(url);
      worker.onmessage = ev => onSorted(ev.data.gen, ev.data.order, ev.data.ms);
      worker.onerror = () => { workerBad = true; try { worker.terminate(); } catch (_) {} worker = null; S.sorting = false; S.sortedRow = null; requestRender(); };
    } catch (_) { workerBad = true; worker = null; }
  }
  function giveWorkerModel() {
    startWorker();
    if (!worker) return;
    const copy = S.model.pos.slice();
    worker.postMessage({ pos: copy, n: S.model.count }, [copy.buffer]);
  }
  function wantSort(view) {
    const r = [view[2], view[6], view[10], view[14]];
    const s = S.sortedRow;
    if (s && r[0] * s[0] + r[1] * s[1] + r[2] * s[2] > 0.9998 && Math.abs(r[3] - s[3]) < 0.03) return;
    if (S.sorting) { S.sortDirty = true; return; }
    S.sorting = true; S.sortDirty = false; S.sortRow = r;
    const gen = S.gen;
    if (worker) { worker.postMessage({ gen, r, near: NEAR }); return; }
    setTimeout(() => {
      if (!S.model || gen !== S.gen) { S.sorting = false; return; }
      if (!mainSort) mainSort = C.sorterFactory();
      const t = Date.now();
      onSorted(gen, mainSort(S.model.pos, S.model.count, r[0], r[1], r[2], r[3], NEAR), Date.now() - t);
    }, 0);
  }
  function onSorted(gen, order, ms) {
    S.sorting = false;
    if (gen !== S.gen || !gl || S.lost || !S.model) return;
    gl.bindBuffer(gl.ARRAY_BUFFER, idxBuf);
    gl.bufferData(gl.ARRAY_BUFFER, order, gl.DYNAMIC_DRAW);
    S.order = order.length; S.sortedRow = S.sortRow; S.sortMs = ms;
    requestRender();
  }

  // ------------------------------------------------------------------ drawing
  function size() {
    const w = Math.max(1, glc.clientWidth), h = Math.max(1, glc.clientHeight);
    const scale = S.moving ? 1 : Math.min(window.devicePixelRatio || 1, 2);
    const W = Math.round(w * scale), H = Math.round(h * scale);
    if (glc.width !== W || glc.height !== H) { glc.width = W; glc.height = H; }
    const hs = Math.min(window.devicePixelRatio || 1, 2);
    if (hud.width !== Math.round(w * hs) || hud.height !== Math.round(h * hs)) { hud.width = Math.round(w * hs); hud.height = Math.round(h * hs); }
    return { w, h, W, H, hs };
  }
  function render() {
    pending = false;
    if (!S.on || !gl || S.lost || !box) return;
    const z = size();
    gl.viewport(0, 0, z.W, z.H);
    gl.clearColor(0.039, 0.055, 0.075, 1); gl.clear(gl.COLOR_BUFFER_BIT);
    if (S.model) {
      const view = C.viewOf(S.cam);
      wantSort(view);
      if (S.order) {
        const f = z.H / 2 / Math.tan(FOV / 2);
        gl.useProgram(prog);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, geoTex);
        gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, colTex);
        gl.uniform1i(U.uGeo, 0); gl.uniform1i(U.uCol, 1);
        gl.uniformMatrix4fv(U.uView, false, view);
        gl.uniformMatrix4fv(U.uProj, false, C.perspective(FOV, z.W / z.H, NEAR, FAR));
        gl.uniform2f(U.uFocal, f, f); gl.uniform2f(U.uViewport, z.W, z.H);
        gl.disable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.bindVertexArray(vao);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, S.order);
        gl.bindVertexArray(null);
      }
      if (S.sortDirty && !S.sorting) wantSort(view);
    }
    drawHud(z);
  }
  function requestRender() { if (!S.on || pending) return; pending = true; requestAnimationFrame(render); }

  // Toto and the saved places, drawn over the model.
  function drawHud(z) {
    if (!hctx) return;
    z = z || size();
    hctx.setTransform(z.hs, 0, 0, z.hs, 0, 0);
    hctx.clearRect(0, 0, z.w, z.h);
    if (!S.model) return;
    const P = (x, y, h) => C.projectPoint(S.cam, FOV, z.w, z.h, x, y, h);
    const label = (p, text, color) => {
      hctx.font = '600 12px system-ui, sans-serif';
      const tw = hctx.measureText(text).width + 12, x = Math.max(4, Math.min(z.w - tw - 4, p[0] - tw / 2)), y = p[1] - 30;
      hctx.fillStyle = 'rgba(10, 14, 19, 0.82)'; hctx.strokeStyle = color; hctx.lineWidth = 1;
      hctx.beginPath(); hctx.roundRect ? hctx.roundRect(x, y, tw, 20, 7) : hctx.rect(x, y, tw, 20); hctx.fill(); hctx.stroke();
      hctx.fillStyle = '#e6edf3'; hctx.textBaseline = 'middle'; hctx.fillText(text, x + 6, y + 10.5);
      hctx.strokeStyle = color; hctx.beginPath(); hctx.moveTo(p[0], y + 20); hctx.lineTo(p[0], p[1]); hctx.stroke();
    };
    if (!T.connected) return;
    const d = typeof window.__totoMapData === 'function' ? window.__totoMapData() : null;
    for (const pin of (d && d.pins) || []) {
      if (!Number.isFinite(pin.x_m) || !Number.isFinite(pin.y_m)) continue;
      const p = P(pin.x_m, pin.y_m, 0.02);
      if (!p || p[0] < -40 || p[0] > z.w + 40 || p[1] < -10 || p[1] > z.h + 40) continue;
      hctx.fillStyle = pin.color || '#c4b5fd'; hctx.beginPath(); hctx.arc(p[0], p[1], 4, 0, 7); hctx.fill();
      label(p, T.nice(pin.label || pin.key), pin.color || '#c4b5fd');
    }
    const pose = T.shownPose || (d && d.hasMap ? d.pose : null);
    if (!pose || S.cam.fp) return;
    const ring = [];
    for (let k = 0; k <= 24; k++) { const a = k / 24 * Math.PI * 2, p = P(pose.x + 0.17 * Math.cos(a), pose.y + 0.17 * Math.sin(a), 0.03); if (!p) { ring.length = 0; break; } ring.push(p); }
    const nose = P(pose.x + 0.42 * Math.cos(pose.yaw), pose.y + 0.42 * Math.sin(pose.yaw), 0.03), mid = P(pose.x, pose.y, 0.03);
    if (!ring.length || !mid) return;
    hctx.strokeStyle = '#4ade80'; hctx.fillStyle = 'rgba(74, 222, 128, 0.28)'; hctx.lineWidth = 2;
    hctx.beginPath(); ring.forEach((p, k) => (k ? hctx.lineTo(p[0], p[1]) : hctx.moveTo(p[0], p[1]))); hctx.closePath(); hctx.fill(); hctx.stroke();
    if (nose) { hctx.beginPath(); hctx.moveTo(mid[0], mid[1]); hctx.lineTo(nose[0], nose[1]); hctx.stroke(); }
    label(mid, 'Toto', '#4ade80');
  }

  // ------------------------------------------------------------------ the model
  function setModel(buffer, info) {
    if (!initGL()) throw new Error('3D could not start: ' + S.glErr);
    const m = C.parse(buffer, maxBlobs);
    if (!m.count) throw new Error('The 3D house file is empty.');
    S.model = m; S.info = Object.assign({}, info, { name: (info && info.name) || m.meta.name || 'House' });
    S.gen++; S.sortedRow = null; S.sorting = false; S.sortDirty = false; S.err = '';
    upload();
    giveWorkerModel();
    S.cam = C.fitCamera(m.bounds, FOV, glc.clientWidth / Math.max(1, glc.clientHeight)); S.fitted = true;
    S.panelOpen = false;
    renderUi(); requestRender();
  }
  function dropModel() { S.model = null; S.info = null; S.gen++; S.order = 0; S.sortedRow = null; if (worker) worker.postMessage({ pos: new Float32Array(0), n: 0 }); }

  const house = () => (T.connected && T.brain && T.brain.house3d && T.brain.house3d.enabled ? T.brain.house3d : null);
  const mb = b => (b >= 1048576 ? (b / 1048576).toFixed(b >= 10485760 ? 0 : 1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB');
  function load(info) {
    const b = T.bridge();
    S.err = '';
    if (!b || typeof b.fetchHouse3d !== 'function') { S.err = 'This version of the app cannot fetch the 3D house from Toto yet.'; renderUi(); return; }
    S.loading = { id: String(info.id), name: info.name || 'House', info, parts: [], got: 0, total: Number(info.bytes) || 0, at: Date.now() };
    try { b.fetchHouse3d(String(info.id)); } catch (err) { S.loading = null; S.err = 'Could not ask Toto for the 3D house.'; }
    renderUi();
  }
  window.__onTotoHouse3d = msg => {
    const L = S.loading;
    if (!msg || !L || String(msg.id) !== L.id) return;
    if (msg.error) { S.loading = null; S.err = String(msg.error); renderUi(); return; }
    try {
      if (msg.seq !== L.parts.length) throw new Error('The 3D house arrived out of order. Try again.');
      const bin = atob(msg.b64 || ''), part = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) part[i] = bin.charCodeAt(i);
      L.parts.push(part); L.got += part.length; L.at = Date.now();
      if (Number(msg.total_bytes) > 0) L.total = Number(msg.total_bytes);
      if (!msg.last) { renderUi(); return; }
      const all = new Uint8Array(L.got);
      let o = 0; for (const p of L.parts) { all.set(p, o); o += p.length; }
      S.loading = null;
      setModel(all.buffer, L.info);
      try { localStorage.setItem('toto.house3d.last', L.id); } catch (_) {}
    } catch (err) { S.loading = null; S.err = String(err && err.message || err); renderUi(); }
  };
  setInterval(() => { if (S.loading && Date.now() - S.loading.at > 20000) { S.loading = null; S.err = 'The 3D house stopped arriving. Try again.'; renderUi(); } }, 4000);

  // ------------------------------------------------------------------ 3.3: scans
  // A scan is started and stopped HERE, by a press.  Toto never starts one by himself.  While it runs his
  // Kinect's colour and depth pictures go to Meow and stay there; this app never receives a picture, only
  // the finished model.
  function act(payload) {
    S.err = '';
    if (!T.send(payload)) return false;
    S.waiting = payload.action;
    clearTimeout(S.waitTimer);
    S.waitTimer = setTimeout(() => { if (S.waiting) { S.waiting = ''; S.err = 'Toto did not answer. Try again.'; renderUi(); } }, 20000);
    renderUi();
    return true;
  }
  function scanUi(h, kids, btn) {
    const sc = h.scan;
    if (sc) {
      const left = Math.max(0, Number(sc.seconds_left) || 0);
      const tag = sc.capture === 'running' ? ['Kinect is sending', 'warn'] : sc.capture === 'starting' ? ['Starting', ''] : ['Helper stopped', 'bad'];
      kids.push(el('div', { className: 't-item ask' },
        el('div', { className: 't-item-head' }, el('b', { text: `Scanning “${sc.name || 'House'}”` }), el('span', { className: 't-tag ' + tag[1], text: tag[0] })),
        el('p', { text: `${sc.looks || 0} looks sent to Meow · stops by itself in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}${sc.note ? ' · ' + sc.note : ''}` }),
        el('p', { className: 't-hint', text: 'Turn or drive Toto slowly and pause about two seconds in each direction. He takes a look each time he has moved or turned a little.' }),
        el('div', { className: 't-item-actions' }, btn('Stop and build', 'primary', () => act({ action: 'house3d_scan_stop' })), btn('Stop, do not build', '', () => act({ action: 'house3d_scan_stop', build: false })))));
    } else if (h.can_scan) {
      kids.push(el('div', { className: 't-item' },
        el('div', { className: 't-item-head' }, el('b', { text: 'Scan the rooms' })),
        el('p', { text: 'While a scan runs, Toto sends what his Kinect sees (colour and depth pictures) to Meow. They stay on Meow and are only used to build the model. The scan stops when you press Stop, or by itself after 20 minutes.' }),
        el('div', { className: 't-item-actions' }, btn('Start a scan', 'primary', () => act({ action: 'house3d_scan_start' })))));
    }
  }
  T.on('reply', res => {
    const a = String(res && res.action || '');
    if (!S.waiting || (a && !a.startsWith('house3d_'))) return;
    if (a === 'house3d_chunk') return;
    S.waiting = ''; clearTimeout(S.waitTimer);
    if (!res || res.ok === false || res.error) S.err = String(res && res.error || 'Toto could not do that.');
    else if (res.house3d && T.brain) T.brain.house3d = res.house3d;
    if (S.on) renderUi();
  });

  // ------------------------------------------------------------------ what is on screen besides the picture
  function renderUi() {
    if (!box) return;
    const h = house(), models = h && Array.isArray(h.models) ? h.models : [];
    const kids = [];
    const btn = (text, cls, fn) => { const b = el('button', { type: 'button', className: cls || '', text }); if (S.waiting) b.disabled = true; b.addEventListener('click', fn); return b; };
    if (S.glErr) kids.push(el('strong', { text: 'The 3D house cannot be shown on this phone' }), el('p', { text: S.glErr + '. The flat map and the 3D room view still work.' }));
    else if (S.loading) {
      const L = S.loading, pct = L.total ? Math.min(100, Math.round(L.got / L.total * 100)) : 0;
      kids.push(el('strong', { text: `Fetching “${L.name}” from Toto…` }),
        el('div', { className: 'h3d-bar' }, el('i', { style: `width:${pct}%` })),
        el('p', { className: 't-hint', text: L.total ? `${mb(L.got)} of ${mb(L.total)}` : mb(L.got) }),
        btn('Cancel', '', () => { S.loading = null; try { T.bridge()?.cancelHouse3d?.(); } catch (_) {} renderUi(); }));
    } else if (!S.model || S.panelOpen) {
      kids.push(el('strong', { text: '3D house' }));
      if (!T.connected && !S.model) kids.push(el('p', { text: 'Not connected to Toto.' }));
      else if (!h && !S.model) kids.push(el('p', { text: 'The 3D house is not switched on in Toto yet. Until then the flat map and the 3D room view show what his lidar knows.' }));
      else if (h) {
        if (h.note) kids.push(el('p', { className: 't-locs-warn', text: h.note }));
        scanUi(h, kids, btn);
        if (h.building) kids.push(el('p', { text: `Meow is building a model: ${h.building.stage || 'working'}${Number.isFinite(h.building.percent) ? ` (${Math.round(h.building.percent)}%)` : ''}.` }));
        else if (!models.length && !h.scan) kids.push(el('p', { className: 't-hint', text: 'No model has been built yet. Start a scan, then press Stop and build.' }));
        if (h.last_error) kids.push(el('p', { className: 't-locs-warn', text: h.last_error }));
      }
      for (const m of models) {
        const facts = [];
        if (Number.isFinite(m.count)) facts.push(`${Math.round(m.count / 1000)}k blobs`);
        if (Number.isFinite(m.bytes)) facts.push(mb(m.bytes));
        if (Number.isFinite(m.looks) && m.looks) facts.push(`${m.looks} looks`);
        if (Number.isFinite(m.built_at) && m.built_at) facts.push(`built ${T.ago(Date.now() - m.built_at * 1000)}`);
        const shown = S.info && String(S.info.id) === String(m.id);
        const asking = S.confirm && S.confirm.kind === 'model' && S.confirm.id === String(m.id);
        kids.push(el('div', { className: 't-item' + (shown ? ' ask' : '') },
          el('div', { className: 't-item-head' }, el('b', { text: m.name || 'House' }), shown ? el('span', { className: 't-tag ok', text: 'Showing' }) : null),
          el('p', { text: facts.join(' · ') }),
          m.tilt_checked === false ? el('p', { className: 't-hint', text: 'The Kinect’s tilt could not be checked in this scan, so walls may lean a little.' }) : null,
          asking
            ? el('div', { className: 't-item-actions' }, btn('Delete this model for good', 'danger', () => { S.confirm = null; act({ action: 'house3d_delete', kind: 'model', id: String(m.id) }); if (shown) dropModel(); }), btn('Keep it', '', () => { S.confirm = null; renderUi(); }))
            : el('div', { className: 't-item-actions' }, btn(shown ? 'Fetch again' : 'Show this', 'primary', () => load(m)), btn('Delete', 't-quiet danger', () => { S.confirm = { kind: 'model', id: String(m.id) }; renderUi(); }))));
      }
      const scans = h && Array.isArray(h.scans) ? h.scans.filter(sc => !sc.open) : [];
      if (scans.length) kids.push(el('p', { className: 't-hint', text: 'Scans kept on Meow (the pictures a model is built from):' }));
      for (const sc of scans) {
        const asking = S.confirm && S.confirm.kind === 'scan' && S.confirm.id === String(sc.id);
        const facts = [`${sc.looks || 0} looks`, `${sc.mb || 0} MB`];
        if (Number.isFinite(sc.started) && sc.started) facts.push(T.ago(Date.now() - sc.started * 1000));
        if (sc.has_model) facts.push('model built');
        kids.push(el('div', { className: 't-item' },
          el('div', { className: 't-item-head' }, el('b', { text: sc.name || 'House' })),
          el('p', { text: facts.join(' · ') }),
          asking
            ? el('div', { className: 't-item-actions' }, btn('Delete these pictures for good', 'danger', () => { S.confirm = null; act({ action: 'house3d_delete', kind: 'scan', id: String(sc.id) }); }), btn('Keep them', '', () => { S.confirm = null; renderUi(); }))
            : el('div', { className: 't-item-actions' },
              (sc.looks && h && !h.building && h.can_build !== false) ? btn(sc.has_model ? 'Build again' : 'Build model', '', () => act({ action: 'house3d_build', scan_id: String(sc.id) })) : null,
              btn('Delete pictures', 't-quiet danger', () => { S.confirm = { kind: 'scan', id: String(sc.id) }; renderUi(); }))));
      }
      if (S.model) kids.push(btn('Close', '', () => { S.panelOpen = false; renderUi(); }));
    }
    if (S.err) kids.push(el('p', { className: 't-locs-warn', text: S.err }));
    panel.hidden = !kids.length;
    panel.replaceChildren(...kids.filter(Boolean));
    chip.hidden = !S.model;
    if (S.model) chip.textContent = `${S.info.name} · ${Math.round(S.model.count / 1000)}k blobs${S.model.count < S.model.total ? ' (trimmed for this phone)' : ''}${S.cam.fp ? ' · through Toto’s eyes' : ''}`;
    btns.hidden = !S.model;
  }

  function buildUi() {
    hud = el('canvas', { className: 'h3d-hud' });
    hctx = hud.getContext('2d');
    panel = el('div', { className: 'h3d-panel', hidden: true });
    chip = el('span', { className: 't-tag h3d-chip', hidden: true });
    const mk = (id, text, fn) => { const b = el('button', { type: 'button', id, text }); b.addEventListener('click', fn); return b; };
    btns = el('div', { className: 'h3d-btns', hidden: true },
      mk('h3d-whole', 'Whole house', () => { S.cam = C.fitCamera(S.model.bounds, FOV, glc.clientWidth / Math.max(1, glc.clientHeight)); renderUi(); requestRender(); }),
      mk('h3d-top', 'From above', () => { const c = C.fitCamera(S.model.bounds, FOV, glc.clientWidth / Math.max(1, glc.clientHeight)); c.el = EL_MAX; S.cam = c; renderUi(); requestRender(); }),
      mk('h3d-eyes', 'Toto’s eyes', () => {
        const pose = T.shownPose;
        if (!pose) { T.toast('Toto does not know where he is on the map yet.'); return; }
        S.cam = C.totoCamera(pose, Number(S.model.meta.eye_height_m)); renderUi(); requestRender();
      }),
      mk('h3d-models', 'Models', () => { S.panelOpen = !S.panelOpen; renderUi(); }));
    if (!glc) glc = el('canvas', { className: 'h3d-gl' });
    box = el('div', { id: 'house3d-box', className: 'h3d-box' }, glc, hud, chip, btns, panel);
    stage.append(box);
    attachPointer();
    if (typeof ResizeObserver === 'function') new ResizeObserver(() => requestRender()).observe(box);
  }

  // ------------------------------------------------------------------ touch / mouse
  function moved() {
    S.moving = true;
    clearTimeout(S.moveTimer);
    S.moveTimer = setTimeout(() => { S.moving = false; requestRender(); }, 260);
    requestRender();
  }
  function zoomBy(f) {
    const c = S.cam;
    if (c.fp) { const step = (1 - f) * 2.5; c.tx += -Math.sin(c.az) * step; c.ty += Math.cos(c.az) * step; }
    else c.dist = Math.max(0.6, Math.min(150, c.dist * f));
    moved();
  }
  function attachPointer() {
    const ptrs = new Map();
    let pinch = null;
    const pt = ev => { const r = hud.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    hud.addEventListener('pointerdown', ev => {
      hud.setPointerCapture?.(ev.pointerId);
      ptrs.set(ev.pointerId, pt(ev));
      if (ptrs.size === 2) { const [a, b] = [...ptrs.values()]; pinch = { cx: (a[0] + b[0]) / 2, cy: (a[1] + b[1]) / 2, d: Math.max(10, Math.hypot(b[0] - a[0], b[1] - a[1])) }; }
    });
    hud.addEventListener('pointermove', ev => {
      if (!ptrs.has(ev.pointerId) || !S.model) return;
      const prev = ptrs.get(ev.pointerId), cur = pt(ev), c = S.cam;
      ptrs.set(ev.pointerId, cur);
      if (ptrs.size === 1) {
        const dx = cur[0] - prev[0], dy = cur[1] - prev[1];
        if (c.fp) { c.az += dx * 0.005; c.el = Math.max(-FP_EL, Math.min(FP_EL, c.el + dy * 0.005)); }
        else { c.az -= dx * 0.008; c.el = Math.max(EL_MIN, Math.min(EL_MAX, c.el + dy * 0.006)); }
        moved();
      } else if (ptrs.size === 2 && pinch) {
        const [a, b] = [...ptrs.values()];
        const ncx = (a[0] + b[0]) / 2, ncy = (a[1] + b[1]) / 2, nd = Math.max(10, Math.hypot(b[0] - a[0], b[1] - a[1]));
        const rdx = ncx - pinch.cx, rdy = ncy - pinch.cy;
        if (c.fp) {
          const step = (nd / pinch.d - 1) * 2.5;
          c.tx += -Math.sin(c.az) * step - Math.cos(c.az) * rdx * 0.004; c.ty += Math.cos(c.az) * step - Math.sin(c.az) * rdx * 0.004;
          c.tz = Math.max(0.1, Math.min(3, c.tz + rdy * 0.004));
        } else {
          c.dist = Math.max(0.6, Math.min(150, c.dist * pinch.d / nd));
          const mpp = 2 * Math.tan(FOV / 2) * c.dist / Math.max(1, hud.clientHeight), se = Math.max(0.25, Math.sin(c.el));
          c.tx += (-Math.cos(c.az) * rdx - Math.sin(c.az) * rdy / se) * mpp;
          c.ty += (-Math.sin(c.az) * rdx + Math.cos(c.az) * rdy / se) * mpp;
        }
        pinch = { cx: ncx, cy: ncy, d: nd };
        moved();
      }
    });
    const end = ev => { if (ptrs.delete(ev.pointerId) && ptrs.size < 2) pinch = null; };
    hud.addEventListener('pointerup', end);
    hud.addEventListener('pointercancel', end);
    hud.addEventListener('wheel', ev => { ev.preventDefault(); if (S.model) zoomBy(1 + ev.deltaY * 0.0015); }, { passive: false });
  }

  // ------------------------------------------------------------------ on / off
  function setOn(on) {
    if (on) {
      const flat3d = $('map-3d-toggle');
      if (flat3d && flat3d.classList.contains('active')) flat3d.click();      // one 3D view at a time
      if (!box) buildUi();
      initGL();
    }
    S.on = !!on;
    toggle.classList.toggle('active', S.on);
    toggle.textContent = S.on ? '🗺️ Map' : '🏠 House';
    if (box) box.hidden = !S.on;
    if (S.on) { S.panelOpen = false; renderUi(); requestRender(); }
    try { localStorage.setItem('toto.house3d', S.on ? '1' : '0'); } catch (_) {}
  }
  toggle.addEventListener('click', () => setOn(!S.on));
  $('map-3d-toggle')?.addEventListener('click', () => { if (S.on) setOn(false); }, true);
  // + / − / Fit / Follow in the shared map buttons drive this view while it is open.
  toggle.closest('.map-toolbar')?.addEventListener('click', ev => {
    if (!S.on || !S.model) return;
    const id = (ev.target && ev.target.closest && ev.target.closest('button') || {}).id;
    if (id === 'map-zoom-in') zoomBy(1 / 1.3);
    else if (id === 'map-zoom-out') zoomBy(1.3);
    else if (id === 'map-fit') $('h3d-whole').click();
    else if (id === 'map-center-toto') { const p = T.shownPose; if (p && !S.cam.fp) { S.cam.tx = p.x; S.cam.ty = p.y; moved(); } }
    else return;
    ev.stopPropagation(); ev.stopImmediatePropagation();
  }, true);

  T.on('update', () => { if (S.on) { renderUi(); drawHud(); } });
  T.on('fast', () => { if (S.on && S.model) drawHud(); });
  T.on('pose', () => { if (S.on && S.model) drawHud(); });
  T.on('connection', on => { if (!on && S.loading) { S.loading = null; S.err = 'Lost the connection while fetching the 3D house.'; } if (S.on) { renderUi(); drawHud(); } });
  T.on('screen', name => { if (name === 'map' && S.on) requestRender(); });
  window.addEventListener('resize', requestRender);

  // For the browser tests and for whoever hands the app a model another way.
  window.__totoHouse3d = {
    state: S, core: C,
    show: on => setOn(on !== false),
    setModel: (buffer, info) => { if (!box) buildUi(); setModel(buffer, info || {}); },
    dropModel: () => { dropModel(); renderUi(); requestRender(); },
    renderNow: () => { pending = false; render(); },
    usesWorker: () => !!worker,
    pixel: (x, y) => {                    // colour at a CSS pixel, drawn fresh (tests only)
      pending = false; render();
      const px = new Uint8Array(4), sx = glc.width / Math.max(1, glc.clientWidth);
      gl.readPixels(Math.round(x * sx), glc.height - 1 - Math.round(y * sx), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
      return [px[0], px[1], px[2]];
    },
  };
  try { if (localStorage.getItem('toto.house3d') === '1') setTimeout(() => setOn(true), 0); } catch (_) {}
})();
