// Toto Remote 3.0: the Map screen.
//
// What is on the picture and where it comes from:
//   floor / walls / objects   Toto's own occupancy map (/api/map), drawn cell for cell, nothing removed
//   Toto                      his reported position, corrected by fitting the live lidar scan to the walls
//                             ("lidar lock").  When the scan does not fit, his reported position is shown as is.
//   blue dots                 the live lidar scan, drawn where the fit puts it
//   places, dock, path        from Toto (/api/brain house_map)
// Display options (square up, layers, zoom) never change map coordinates: a tapped goal is sent in Toto's frame.
(() => {
  'use strict';
  const T = window.Toto, ME = window.TotoMapEngine;
  if (!T || !ME) return;
  const { el, $ } = T;
  const fin = Number.isFinite;
  const canvas = $('map-canvas'), ctx = canvas.getContext('2d');
  const stage = $('map-stage'), sheet = $('map-sheet');
  // Every name Toto keeps for his dock (3.3.1: he has eight; 'charge base' and 'roomba base' used to show as extra
  // points that could never be deleted, because the dock cannot be). They are all the one Dock pin.
  const DOCK_ALIASES = new Set(['dock', 'charging dock', 'charger', 'home base', 'base', 'charge base', 'charging base', 'roomba base', 'charging nook']);
  const placeKey = k => String(k || '').trim().toLowerCase().replace(/_/g, ' ').split(/\s+/).filter(Boolean).join(' ');
  const LEGACY_OFFSET = -67.5 * Math.PI / 180;      // what 2.10 assumed; only a first guess here

  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (_) { return d; } },
    set(k, v) { try { localStorage.setItem(k, String(v)); } catch (_) {} },
  };
  const layers = { lidar: true, square: true, lock: true, trail: true, places: true, grid: true, specks: false, metric: T.metric };
  try { Object.assign(layers, JSON.parse(store.get('toto.map.layers', '{}'))); } catch (_) {}
  T.metric = !!layers.metric;

  const M = {
    grid: null, klass: null, field: null, layer: null, wallPts: [], objPts: [],
    wallDeg: null, wallSure: false, mapChangedAt: 0, mapSig: '', cached: false,
    view: { scale: 45, cx: 0, cy: 0, fitted: false, follow: false },
    fit: null,              // {x, y (lidar), yaw (scan zero), share, locked, at}
    offset: null,           // learned lidar mount angle: scan zero minus robot heading
    lost: 0, lastGlobal: 0,
    shown: null,            // pose drawn: {x, y, yaw, source}
    anim: null,
    trail: [],
    mode: null,             // null | goal | place | rename | move | pick | name | del | reset | measure | rebuild
    target: null, trip: null, sending: false,
    place: null, draft: null, measure: [],
    cssW: 0, cssH: 0, dpr: 1,
  };
  const savedOffset = parseFloat(store.get('toto.lidarOffset', ''));
  if (fin(savedOffset)) M.offset = savedOffset;
  T.map = M;

  // ------------------------------------------------------------------ view transform
  const rot = () => (layers.square && fin(M.wallDeg) ? -M.wallDeg * Math.PI / 180 : 0);
  function toS(x, y) {
    const v = M.view, r = rot(), c = Math.cos(r), s = Math.sin(r);
    return [v.cx + (x * c - y * s) * v.scale, v.cy - (x * s + y * c) * v.scale];
  }
  function toM(sx, sy) {
    const v = M.view, r = rot(), c = Math.cos(r), s = Math.sin(r);
    const rx = (sx - v.cx) / v.scale, ry = (v.cy - sy) / v.scale;
    return [rx * c + ry * s, -rx * s + ry * c];
  }
  function zoomAt(factor, sx, sy) {
    const v = M.view, [wx, wy] = toM(sx, sy);
    v.scale = Math.max(8, Math.min(400, v.scale * factor));
    const [nx, ny] = toS(wx, wy);
    v.cx += sx - nx; v.cy += sy - ny;
    draw();
  }
  function fit() {
    const pts = [];
    const b = M.klass?.bounds;
    if (b) pts.push([b.minX, b.minY], [b.maxX, b.maxY], [b.minX, b.maxY], [b.maxX, b.minY]);
    const p = M.shown || T.pose;
    if (p) pts.push([p.x, p.y]);
    for (const pin of pins()) pts.push([pin.x_m, pin.y_m]);
    const v = M.view;
    if (!pts.length) { v.scale = 45; v.cx = M.cssW / 2; v.cy = M.cssH / 2; return; }
    const r = rot(), c = Math.cos(r), s = Math.sin(r);
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const [x, y] of pts) {
      const rx = x * c - y * s, ry = x * s + y * c;
      x0 = Math.min(x0, rx); x1 = Math.max(x1, rx); y0 = Math.min(y0, ry); y1 = Math.max(y1, ry);
    }
    const padR = 70, pad = 22;
    const w = Math.max(60, M.cssW - pad - padR), h = Math.max(60, M.cssH - 2 * pad - 30);
    v.scale = Math.max(8, Math.min(220, Math.min(w / Math.max(1.5, x1 - x0), h / Math.max(1.5, y1 - y0))));
    v.cx = pad + w / 2 - (x0 + x1) / 2 * v.scale;
    v.cy = pad + 30 + h / 2 + (y0 + y1) / 2 * v.scale;
    v.fitted = true;
  }
  function centreOn(p) {
    const [sx, sy] = toS(p.x, p.y);
    M.view.cx += M.cssW / 2 - sx; M.view.cy += M.cssH / 2 - sy;
  }

  // ------------------------------------------------------------------ the map itself
  const COLORS = {      // r, g, b, a per class
    free: [30, 42, 54, 255], freeSoft: [24, 34, 44, 255], unsure: [17, 23, 30, 255],
    wall: [236, 242, 247, 255], object: [245, 158, 11, 255], speck: [245, 158, 11, 70],
  };
  function buildLayer() {
    const g = M.grid, k = M.klass;
    const c = M.layer || document.createElement('canvas');
    c.width = g.w; c.height = g.h;
    const lc = c.getContext('2d'), img = lc.createImageData(g.w, g.h), d = img.data;
    const wallPts = [], objPts = [];
    for (let y = 0; y < g.h; y++) {
      const dst = (g.h - 1 - y) * g.w;           // row 0 of the grid is the smallest y: flip so +y is up
      for (let x = 0; x < g.w; x++) {
        const i = y * g.w + x, cl = k.cls[i];
        if (cl === ME.CLS.UNKNOWN) continue;
        let col;
        if (cl === ME.CLS.WALL) { col = COLORS.wall; wallPts.push(g.ox + (x + 0.5) * g.res, g.oy + (y + 0.5) * g.res); }
        else if (cl === ME.CLS.OBJECT) { col = COLORS.object; objPts.push(g.ox + (x + 0.5) * g.res, g.oy + (y + 0.5) * g.res); }
        else if (cl === ME.CLS.SPECK) col = layers.specks ? COLORS.speck : COLORS.free;
        else if (cl === ME.CLS.FREE) col = g.occ[i] <= 15 ? COLORS.free : COLORS.freeSoft;
        else col = COLORS.unsure;
        const p = (dst + x) * 4;
        d[p] = col[0]; d[p + 1] = col[1]; d[p + 2] = col[2]; d[p + 3] = col[3];
      }
    }
    lc.putImageData(img, 0, 0);
    M.layer = c; M.wallPts = wallPts; M.objPts = objPts;
  }

  function applyMap(raw) {
    if (!raw || typeof raw !== 'object') return;
    if (raw.empty === true || raw.known_cells === 0) {
      M.grid = M.klass = M.field = M.layer = null; M.fit = null; M.mapSig = 'empty'; M.mapChangedAt = Date.now();
      draw(); return;
    }
    const g = ME.decodeGrid(raw);
    if (!g) return;
    const sig = `${raw.session || ''}:${raw.obs_ms || 0}:${g.w}x${g.h}:${raw.occupied_cells || 0}:${raw.free_cells || 0}`;
    const firstMap = !M.grid;
    if (sig !== M.mapSig) { M.mapSig = sig; M.mapChangedAt = Date.now(); }
    M.grid = g;
    M.klass = ME.classify(g);
    M.field = ME.likelihood(g);
    M.cached = !!raw.cached_from_orin;
    const a = ME.wallAngle(g, M.klass.cls, M.wallSure ? M.wallDeg : NaN, 1.0);
    if (a.confident) { M.wallDeg = a.deg; M.wallSure = true; } else if (!M.wallSure) M.wallDeg = 0;
    buildLayer();
    if (firstMap || !M.view.fitted) fit();
    updateFit(true);
    draw();
  }
  T.on('map', applyMap);

  // ------------------------------------------------------------------ lidar lock
  let rays = null, raysAt = 0;
  function updateFit(force) {
    const scan = T.scan;
    if (!scan || T.scanAt === raysAt && !force) { if (!scan) { rays = null; } return; }
    raysAt = T.scanAt;
    rays = ME.prepareScan(scan, { maxRange: 8 });
    T.rays = rays;
    const pose = T.pose;
    if (!layers.lock || !M.field || !rays || rays.count < 40 || !pose) { M.fit = null; settlePose(); return; }
    const now = Date.now();
    let m = null;
    if (M.fit && M.fit.locked && now - M.fit.at < 4000) {
      m = ME.matchTrack(M.field, rays, M.fit);
      if (m && !m.locked) { M.lost++; if (M.lost >= 3) M.fit = null; } else M.lost = 0;
    }
    if ((!M.fit || !M.fit.locked) && (force || now - M.lastGlobal > 1500)) {
      M.lastGlobal = now;
      const guessYaw = pose.yaw + (fin(M.offset) ? M.offset : LEGACY_OFFSET);
      const s = ME.robotToSensor(pose.x, pose.y, pose.yaw);
      const hints = fin(M.offset) ? [guessYaw] : [guessYaw, pose.yaw];
      m = ME.matchGlobal(M.field, rays, s, 1.2, hints);
      M.lost = 0;
    }
    if (m) {
      // a fit far from where Toto says he is means one of the two is wrong: do not move the marker on it
      const heading = m.yaw - (fin(M.offset) ? M.offset : ME.wrap(m.yaw - pose.yaw));
      const r = ME.sensorToRobot(m.x, m.y, heading);
      m.gap = Math.hypot(r.x - pose.x, r.y - pose.y);
      if (m.locked && m.gap > 2.0) m.locked = false;
      m.at = now;
      M.fit = m;
      if (m.locked) {
        const off = ME.wrap(m.yaw - pose.yaw);
        if (!fin(M.offset)) M.offset = off;
        else if (now - T.poseAt < 2500) M.offset = ME.wrap(M.offset + 0.03 * ME.wrap(off - M.offset));   // slow average
        if (!M._savedAt || now - M._savedAt > 20000) { M._savedAt = now; store.set('toto.lidarOffset', M.offset.toFixed(4)); }
      }
    }
    settlePose();
  }

  // The pose that gets drawn (and used for "where am I"): lidar lock when it holds, else Toto's own.
  function settlePose() {
    const pose = T.pose;
    let next = null;
    if (M.fit && M.fit.locked && fin(M.offset) && Date.now() - M.fit.at < 4000) {
      const heading = ME.wrap(M.fit.yaw - M.offset);
      const r = ME.sensorToRobot(M.fit.x, M.fit.y, heading);
      next = { x: r.x, y: r.y, yaw: heading, source: 'lidar' };
    } else if (pose) next = { x: pose.x, y: pose.y, yaw: pose.yaw, source: pose.source || 'map' };
    if (!next) { M.shown = null; T.shownPose = null; return; }
    const prev = M.shown;
    if (prev && Math.hypot(prev.x - next.x, prev.y - next.y) < 1.5) M.anim = { from: prev, to: next, t0: performance.now(), ms: 280 };
    else M.anim = null;
    M.shown = next; T.shownPose = next;
    const last = M.trail[M.trail.length - 1];
    if (!last || Math.hypot(last[0] - next.x, last[1] - next.y) > 0.08) { M.trail.push([next.x, next.y]); if (M.trail.length > 600) M.trail.shift(); }
    if (M.trip && M.trip.status === 'On his way' && Math.hypot(M.trip.x - next.x, M.trip.y - next.y) < 0.25) { M.trip.status = 'Arrived'; note('Toto is there.'); }
  }
  function drawnPose() {
    const a = M.anim;
    if (!a) return M.shown;
    const t = Math.min(1, (performance.now() - a.t0) / a.ms);
    if (t >= 1) { M.anim = null; return M.shown; }
    const e = t * (2 - t);
    return { x: a.from.x + (a.to.x - a.from.x) * e, y: a.from.y + (a.to.y - a.from.y) * e,
      yaw: a.from.yaw + ME.wrap(a.to.yaw - a.from.yaw) * e, source: a.to.source };
  }
  // where the live scan sits on the map right now: [sensor x, sensor y, yaw of scan zero, trusted]
  function scanPose() {
    if (M.fit && M.fit.locked && Date.now() - M.fit.at < 4000) return [M.fit.x, M.fit.y, M.fit.yaw, true];
    const p = T.pose; if (!p) return null;
    const s = ME.robotToSensor(p.x, p.y, p.yaw);
    return [s.x, s.y, p.yaw + (fin(M.offset) ? M.offset : LEGACY_OFFSET), false];
  }
  T.lidarOffset = () => (fin(M.offset) ? M.offset : LEGACY_OFFSET);

  // ------------------------------------------------------------------ places
  function pins() {
    const out = [], seen = new Set();
    let dock = T.dock && fin(T.dock.x_m) && fin(T.dock.y_m) && !T.dock.unverified ? T.dock : null;
    for (const [key, p] of Object.entries(T.places || {})) {
      if (!p || !fin(p.x_m) || !fin(p.y_m)) continue;
      const k = placeKey(key);
      if (DOCK_ALIASES.has(k) || DOCK_ALIASES.has(placeKey(p.label))) { if (!dock) dock = p; continue; }
      const label = String(p.label || key).trim();
      if (seen.has(label.toLowerCase())) continue;
      seen.add(label.toLowerCase());
      out.push({ key: String(key), label, x_m: Number(p.x_m), y_m: Number(p.y_m), isDock: false });
    }
    out.sort((a, b) => a.label.localeCompare(b.label));
    if (dock) out.unshift({ key: 'dock', label: 'Dock', x_m: Number(dock.x_m), y_m: Number(dock.y_m), isDock: true });
    return out;
  }
  T.pins = pins;
  function nearestPlace(p) {
    let best = null, d = 2.5;
    for (const pin of pins()) { const dd = Math.hypot(pin.x_m - p.x, pin.y_m - p.y); if (dd < d) { d = dd; best = pin; } }
    return best ? { pin: best, d } : null;
  }
  T.whereText = () => {
    const p = M.shown || T.pose;
    if (!p) return 'Position unknown';
    const n = nearestPlace(p);
    if (n) return n.d < 0.6 ? `At ${T.nice(n.pin.label)}` : `Near ${T.nice(n.pin.label)} (${T.dist(n.d, true)})`;
    return 'On the map';
  };

  let placesSig = '';
  function renderPlaces() {
    const list = pins(), p = M.shown || T.pose;
    const sig = JSON.stringify(list.map(x => [x.key, x.label, x.x_m.toFixed(1), x.y_m.toFixed(1)])) + (p ? `${p.x.toFixed(0)},${p.y.toFixed(0)}` : '') + (M.place?.key || '') + T.connected + T.metric;
    if (sig === placesSig) return;
    placesSig = sig;
    const box = $('map-places-list');
    box.replaceChildren(...list.map(pin => {
      const b = el('button', { type: 'button', className: 't-place' + (M.place?.key === pin.key ? ' sel' : '') },
        el('span', { text: (pin.isDock ? '⚡ ' : '') + T.nice(pin.label) }),
        el('small', { text: p ? `${T.dist(Math.hypot(pin.x_m - p.x, pin.y_m - p.y), true)} away` : '' }));
      b.addEventListener('click', () => { selectPlace(pin); const [sx, sy] = toS(pin.x_m, pin.y_m); if (sx < 20 || sy < 40 || sx > M.cssW - 80 || sy > M.cssH - 90) { M.view.follow = false; centreOn({ x: pin.x_m, y: pin.y_m }); } draw(); });
      return b;
    }));
  }

  // ------------------------------------------------------------------ bottom sheet (questions about a tap)
  function note(text, bad) { $('map-action-toast').textContent = text || ''; if (text) T.toast(text, bad); }
  function closeSheet() { M.mode = null; M.target = null; M.place = null; M.draft = null; sheet.hidden = true; sheet.replaceChildren(); $('map-measure').classList.remove('on'); M.measure = []; placesSig = ''; renderPlaces(); draw(); }
  function btn(text, cls, fn) { const b = el('button', { type: 'button', className: cls || '', text }); b.addEventListener('click', fn); return b; }
  function showSheet(title, detail, ...buttons) {
    sheet.replaceChildren(el('strong', { text: title }), el('p', { text: detail || '' }), el('div', { className: 'row' }, ...buttons));
    sheet.hidden = false;
  }
  const mapPoint = t => `map point ${t.x.toFixed(2)}, ${t.y.toFixed(2)}`;

  function askGoal(x, y) {
    const p = M.shown || T.pose;
    if (!T.connected) { note('Not connected to Toto.', true); return; }
    if (!p) { note('Toto’s position isn’t known yet, so he can’t be sent to a spot.', true); return; }
    if (M.sending) return;
    const what = M.grid ? ME.describePoint(M.grid, M.klass.cls, x, y, 0.22).kind : 'unexplored';
    M.mode = 'goal'; M.target = { x: Number(x.toFixed(2)), y: Number(y.toFixed(2)), what };
    const far = T.dist(Math.hypot(x - p.x, y - p.y));
    const lockNote = T.hasTether && T.tethered ? ' Wheels are locked, so he will only plan the route.' : '';
    if (what === 'blocked') showSheet('That spot is a wall or furniture', 'Tap open floor instead.', btn('OK', '', closeSheet));
    else showSheet('Send Toto here?',
      `${far} away.` + (what === 'tight' ? ' It is close to a wall.' : what !== 'free' ? ' Toto has not mapped this spot yet.' : '') + lockNote,
      btn('Go', 'primary', sendGoal), btn('Cancel', '', closeSheet));
    draw();
  }
  function sendGoal() {
    const t = M.target;
    if (!t || M.sending) return;
    const name = mapPoint(t);
    if (Object.prototype.hasOwnProperty.call(T.places || {}, name)) { note('A saved place has this exact name; tap a slightly different spot.', true); return; }
    const b = T.bridge();
    if (typeof b?.confirmMapGoal !== 'function') { note('Only in the Android app.', true); return; }
    M.sending = true;
    M.trip = { x: t.x, y: t.y, status: 'Sent' };
    M.mode = null; M.target = null; sheet.hidden = true;
    note('Sent to Toto…');
    b.confirmMapGoal(JSON.stringify({ action: 'plan_goal', target: name, x_m: t.x, y_m: t.y }));
    draw();
  }
  window.__onTotoMapGoalStatus = message => { M.sending = false; M.trip = null; note(message, true); draw(); };
  window.__onTotoMapGoalReply = res => {
    M.sending = false;
    if (!M.trip) return;
    if (!res || res.ok === false || res.error) { note(`Toto refused: ${res?.error || 'no reason given'}`, true); M.trip = null; }
    else {
      const moved = res.preview && res.preview.dispatched_live_motion === true;
      M.trip.status = moved ? 'On his way' : 'Planned only';
      note(moved ? 'Toto is on his way. STOP halts him.' : 'Toto planned the route but did not move (wheels locked?).');
    }
    draw();
  };
  window.__totoMapGoal = { get target() { return M.mode === 'goal' ? M.target : null; }, get trip() { return M.trip; } };
  window.__totoMapEditActive = () => ['move', 'pick', 'measure', 'rename', 'name', 'del', 'reset', 'rebuild'].includes(M.mode);
  window.addEventListener('toto-map-tap', e => {            // taps on the 3D view arrive here
    const { x, y } = e.detail || {};
    if (fin(x) && fin(y)) askGoal(x, y);
  });

  function selectPlace(pin) {
    M.mode = 'place'; M.place = pin; M.target = null;
    const p = M.shown || T.pose;
    const kids = [btn('Go there', 'primary', () => {
      if (T.send({ action: 'plan_goal', target: pin.key })) { M.trip = { x: pin.x_m, y: pin.y_m, status: 'On his way' }; note(`Sending Toto to ${T.nice(pin.label)}…`); }
      closeSheet();
    })];
    kids.push(btn('Move', '', () => { M.mode = 'move'; M.draft = { x: pin.x_m, y: pin.y_m };
      showSheet(`Move “${T.nice(pin.label)}”`, 'Tap the new spot on the map, then Save.', btn('Save', 'primary', () => {
        if (T.send({ action: 'move_place', name: pin.key, x_m: Number(M.draft.x.toFixed(3)), y_m: Number(M.draft.y.toFixed(3)) })) closeSheet();
      }), btn('Cancel', '', closeSheet)); draw(); }));
    if (!pin.isDock) {
      kids.push(btn('Rename', '', () => { M.mode = 'rename';
        const inp = el('input', { type: 'text', value: pin.label, maxlength: '32', 'aria-label': 'New name' });
        const save = () => { const next = inp.value.trim().toLowerCase(); if (!next) return; if (T.send({ action: 'rename_place', old_name: pin.key, new_name: next })) closeSheet(); };
        inp.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); save(); } });
        sheet.replaceChildren(el('strong', { text: `Rename “${T.nice(pin.label)}”` }), inp, el('div', { className: 'row' }, btn('Save', 'primary', save), btn('Cancel', '', closeSheet)));
        inp.focus(); }));
      kids.push(btn('Delete', 'danger', () => { M.mode = 'del';
        showSheet(`Delete “${T.nice(pin.label)}”?`, 'This removes the saved place from Toto.', btn('Delete', 'danger', () => { if (T.send({ action: 'delete_place', name: pin.key })) closeSheet(); }), btn('Cancel', '', closeSheet)); }));
    }
    kids.push(btn('Close', '', closeSheet));
    showSheet((pin.isDock ? '⚡ ' : '') + T.nice(pin.label), p ? `${T.dist(Math.hypot(pin.x_m - p.x, pin.y_m - p.y))} from Toto.` : '', ...kids);
    placesSig = ''; renderPlaces(); draw();
  }

  function askName(atPoint) {       // save a place: where Toto is now, or at a picked spot
    if (!T.connected) { note('Not connected to Toto.', true); return; }
    M.mode = 'name';
    const inp = el('input', { type: 'text', maxlength: '32', placeholder: 'Name, e.g. kitchen', 'aria-label': 'Place name' });
    const save = () => {
      const name = inp.value.trim().toLowerCase();
      if (!name) { inp.focus(); return; }
      const body = { action: 'pin_place', label: name, name };
      if (atPoint) { body.x_m = Number(atPoint.x.toFixed(3)); body.y_m = Number(atPoint.y.toFixed(3)); }
      if (T.send(body)) closeSheet();
    };
    inp.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); save(); } });
    sheet.replaceChildren(el('strong', { text: atPoint ? 'Name the picked spot' : 'Save where Toto is now' }), inp,
      el('div', { className: 'row' }, btn('Save', 'primary', save), btn('Cancel', '', closeSheet)));
    sheet.hidden = false;
    inp.focus();
  }
  $('pin-here-btn').addEventListener('click', () => { if (!(M.shown || T.pose)) { note('Toto’s position isn’t known yet.', true); return; } askName(null); });
  $('pin-pick-btn').addEventListener('click', () => {
    M.mode = 'pick'; M.draft = null;
    showSheet('Pick a spot', 'Tap the map where the place is.', btn('Next', 'primary', () => { if (M.draft) askName({ ...M.draft }); else note('Tap the map first.'); }), btn('Cancel', '', closeSheet));
  });
  $('map-measure').addEventListener('click', () => {
    if (M.mode === 'measure') { closeSheet(); return; }
    M.mode = 'measure'; M.measure = []; $('map-measure').classList.add('on');
    showSheet('Measure', 'Tap two points on the map. Compare with a tape measure to check the map’s scale.', btn('Done', '', closeSheet));
    draw();
  });
  $('map-tools-btn').addEventListener('click', () => { const t = $('map-tools'); t.hidden = !t.hidden; });
  $('map-scan-now').addEventListener('click', () => { if (T.send({ action: 'scan_now' })) note('Adding a lidar scan to the map…'); });
  $('map-clean-btn').addEventListener('click', () => { if (T.send({ action: 'clean_map' })) note('Cleaning stray specks…'); });
  $('map-pin-dock-here-btn').addEventListener('click', () => { if (T.send({ action: 'pin_place', label: 'dock', name: 'dock' })) note('Marking the dock where Toto is now…'); });
  $('map-fresh-room-btn').addEventListener('click', () => { M.mode = 'rebuild';
    showSheet('Rebuild the map from here?', 'Toto backs up the map, clears the walls and starts again from where he stands. Places are kept.',
      btn('Rebuild', 'danger', () => { if (T.send({ action: 'reset_map', confirm: true, clear_places: false, reset_pose: true })) { resetLocal(); closeSheet(); } }), btn('Cancel', '', closeSheet)); });
  $('map-reset-btn').addEventListener('click', () => { M.mode = 'reset';
    showSheet('Reset the house map?', 'Toto saves a backup first.',
      btn('Walls only', 'warn', () => { if (T.send({ action: 'reset_map', confirm: true, clear_places: false })) { resetLocal(); closeSheet(); } }),
      btn('Walls and places', 'danger', () => { if (T.send({ action: 'reset_map', confirm: true, clear_places: true, reset_pose: true })) { resetLocal(); closeSheet(); } }),
      btn('Cancel', '', closeSheet)); });
  $('map-relock-btn').addEventListener('click', () => { M.offset = null; M.fit = null; M.lastGlobal = 0; store.set('toto.lidarOffset', ''); updateFit(true); draw(); note('Fitting the lidar to the walls again…'); });
  function resetLocal() { M.fit = null; M.trail = []; M.view.fitted = false; M.wallSure = false; }
  T.on('reply', res => { if (res && res.ok !== false && ['pin_place', 'rename_place', 'move_place', 'delete_place'].includes(res.action)) { placesSig = ''; renderPlaces(); draw(); } });
  T.on('reply', res => { if (res && res.ok !== false && ['location_new', 'location_switch', 'location_delete'].includes(res.action)) { resetLocal(); placesSig = ''; renderPlaces(); draw(); } });

  // ------------------------------------------------------------------ toolbar + layers
  $('map-zoom-in').addEventListener('click', () => zoomAt(1.35, M.cssW / 2, M.cssH / 2));
  $('map-zoom-out').addEventListener('click', () => zoomAt(1 / 1.35, M.cssW / 2, M.cssH / 2));
  $('map-fit').addEventListener('click', () => { M.view.follow = false; syncFollow(); fit(); draw(); });
  $('map-center-toto').addEventListener('click', () => {
    M.view.follow = !M.view.follow; syncFollow();
    const p = M.shown || T.pose;
    if (M.view.follow && p) { if (M.view.scale < 40) M.view.scale = 60; centreOn(p); }
    draw();
  });
  function syncFollow() { $('map-center-toto').classList.toggle('on', M.view.follow); }
  $('map-layers-btn').addEventListener('click', () => { const p = $('map-layers'); p.hidden = !p.hidden; });
  document.querySelectorAll('#map-layers input[data-layer]').forEach(cb => {
    cb.checked = !!layers[cb.dataset.layer];
    cb.addEventListener('change', () => {
      const k = cb.dataset.layer;
      // keep the same spot in the middle of the screen when the picture is turned
      const mid = toM(M.cssW / 2, M.cssH / 2);
      layers[k] = cb.checked;
      store.set('toto.map.layers', JSON.stringify(layers));
      if (k === 'metric') { T.metric = cb.checked; store.set('toto.metric', cb.checked ? '1' : '0'); T.emit('units'); }
      if (k === 'specks' && M.grid) buildLayer();
      if (k === 'square') centreOn({ x: mid[0], y: mid[1] });
      if (k === 'lock') { M.fit = null; M.lastGlobal = 0; updateFit(true); }
      placesSig = ''; renderPlaces(); draw();
    });
  });

  // ------------------------------------------------------------------ touch
  const ptrs = new Map();
  let tap = null, pinch = null;
  canvas.addEventListener('pointerdown', e => {
    canvas.setPointerCapture?.(e.pointerId);
    ptrs.set(e.pointerId, [e.offsetX, e.offsetY]);
    $('map-layers').hidden = true;
    if (ptrs.size === 1) tap = { x: e.offsetX, y: e.offsetY, t: performance.now(), moved: false };
    else { tap = null; const [a, b] = [...ptrs.values()]; pinch = Math.hypot(a[0] - b[0], a[1] - b[1]); }
  });
  canvas.addEventListener('pointermove', e => {
    const prev = ptrs.get(e.pointerId);
    if (!prev) return;
    const cur = [e.offsetX, e.offsetY];
    ptrs.set(e.pointerId, cur);
    if (ptrs.size === 1) {
      if (tap && Math.hypot(cur[0] - tap.x, cur[1] - tap.y) > 9) tap.moved = true;
      if (!tap || tap.moved) {
        M.view.cx += cur[0] - prev[0]; M.view.cy += cur[1] - prev[1];
        if (M.view.follow) { M.view.follow = false; syncFollow(); }
        draw();
      }
    } else if (ptrs.size === 2) {
      const [a, b] = [...ptrs.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (pinch > 0 && d > 0) zoomAt(d / pinch, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
      pinch = d;
    }
  });
  const up = e => {
    const had = ptrs.delete(e.pointerId);
    if (ptrs.size < 2) pinch = null;
    if (!had || !tap || e.type === 'pointercancel') { if (!ptrs.size) tap = null; return; }
    const quick = !tap.moved && performance.now() - tap.t < 600;
    const pt = [tap.x, tap.y];
    tap = null;
    if (quick) onTap(pt[0], pt[1]);
  };
  canvas.addEventListener('pointerup', up);
  canvas.addEventListener('pointercancel', up);
  canvas.addEventListener('wheel', e => { e.preventDefault(); zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.offsetX, e.offsetY); }, { passive: false });

  function hitPin(sx, sy) {
    if (!layers.places) return null;
    let best = null, d = 26;
    for (const pin of pins()) { const [px, py] = toS(pin.x_m, pin.y_m); const dd = Math.hypot(px - sx, py - sy); if (dd < d) { d = dd; best = pin; } }
    return best;
  }
  function onTap(sx, sy) {
    const [x, y] = toM(sx, sy);
    if (M.mode === 'measure') {
      if (M.measure.length >= 2) M.measure = [];
      M.measure.push([x, y]);
      if (M.measure.length === 2) {
        const d = Math.hypot(M.measure[1][0] - M.measure[0][0], M.measure[1][1] - M.measure[0][1]);
        const ft = d * 3.28084;
        showSheet(`${ft.toFixed(2)} ft  ·  ${d.toFixed(2)} m`, `${Math.floor(ft)} ft ${Math.round((ft - Math.floor(ft)) * 12)} in. Tap again to measure something else.`, btn('Done', '', closeSheet));
      }
      draw(); return;
    }
    if (M.mode === 'move' || M.mode === 'pick') { M.draft = { x, y }; draw(); return; }
    if (['rename', 'name', 'del', 'reset', 'rebuild'].includes(M.mode)) return;
    const pin = hitPin(sx, sy);
    if (pin) { selectPlace(pin); return; }
    if (M.mode === 'place') { closeSheet(); return; }
    askGoal(x, y);
  }

  // ------------------------------------------------------------------ drawing
  function resize() {
    const r = stage.getBoundingClientRect();
    const w = Math.max(50, Math.round(r.width)), h = Math.max(50, Math.round(r.height));
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    if (w === M.cssW && h === M.cssH && dpr === M.dpr) return false;
    const first = !M.cssW;
    M.cssW = w; M.cssH = h; M.dpr = dpr;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    if (first || !M.view.fitted) fit();
    return true;
  }
  let pending = false;
  function draw() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; paint(); });
  }
  window.__totoDrawMap = draw;

  function label(x, y, text, color, sub) {
    ctx.font = '700 12px system-ui, sans-serif';
    const w1 = ctx.measureText(text).width;
    ctx.font = '500 10.5px system-ui, sans-serif';
    const w2 = sub ? ctx.measureText(sub).width : 0;
    const bw = Math.max(w1, w2) + 12, bh = sub ? 30 : 19;
    const bx = Math.max(4, Math.min(M.cssW - bw - 4, x - bw / 2)), by = Math.max(4, y - bh - 11);
    ctx.fillStyle = 'rgba(11,15,20,0.9)'; ctx.strokeStyle = color; ctx.lineWidth = 1.2;
    ctx.beginPath(); if (ctx.roundRect) ctx.roundRect(bx, by, bw, bh, 6); else ctx.rect(bx, by, bw, bh); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#f1f5f9'; ctx.font = '700 12px system-ui, sans-serif'; ctx.fillText(text, bx + 6, by + 13.5);
    if (sub) { ctx.fillStyle = '#94a3b8'; ctx.font = '500 10.5px system-ui, sans-serif'; ctx.fillText(sub, bx + 6, by + 25.5); }
  }
  function cross(x, y, color, r) {
    ctx.strokeStyle = color; ctx.lineWidth = 2.4;
    ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.moveTo(x - r - 5, y); ctx.lineTo(x + r + 5, y); ctx.moveTo(x, y - r - 5); ctx.lineTo(x, y + r + 5); ctx.stroke();
  }

  function paint() {
    if (T.screen !== 'map' || canvas.style.display === 'none') { window.__totoMap3dRender?.(); updateChips(); return; }
    resize();
    const v = M.view, w = M.cssW, h = M.cssH, r = rot();
    ctx.setTransform(M.dpr, 0, 0, M.dpr, 0, 0);
    ctx.fillStyle = '#0a0e13'; ctx.fillRect(0, 0, w, h);
    const pose = drawnPose();
    if (v.follow && pose) centreOn(pose);

    if (!M.grid && !pose) {
      ctx.fillStyle = '#8fa1b1'; ctx.textAlign = 'center';
      ctx.font = '700 16px system-ui, sans-serif'; ctx.fillText(T.connected ? 'No map yet' : 'Not connected', w / 2, h / 2 - 8);
      ctx.font = '500 13px system-ui, sans-serif';
      ctx.fillText(T.connected ? (T.sanctuary ? 'Toto’s body is off.' : 'Open Map tools and add a lidar scan, or drive Toto around.') : 'The map appears when Toto is reachable.', w / 2, h / 2 + 14);
      ctx.textAlign = 'left';
      updateChips(); return;
    }

    // 1 m grid, fixed to the map (it turns and scales with it)
    if (layers.grid && v.scale >= 14) {
      const c0 = toM(0, 0), c1 = toM(w, 0), c2 = toM(0, h), c3 = toM(w, h);
      const x0 = Math.floor(Math.min(c0[0], c1[0], c2[0], c3[0])), x1 = Math.ceil(Math.max(c0[0], c1[0], c2[0], c3[0]));
      const y0 = Math.floor(Math.min(c0[1], c1[1], c2[1], c3[1])), y1 = Math.ceil(Math.max(c0[1], c1[1], c2[1], c3[1]));
      if ((x1 - x0) + (y1 - y0) < 400) {
        ctx.strokeStyle = 'rgba(96,165,250,0.10)'; ctx.lineWidth = 1; ctx.beginPath();
        for (let x = x0; x <= x1; x++) { const a = toS(x, y0), b = toS(x, y1); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
        for (let y = y0; y <= y1; y++) { const a = toS(x0, y), b = toS(x1, y); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
        ctx.stroke();
      }
    }

    // the occupancy map: one image, cells kept crisp when zoomed in
    const g = M.grid;
    if (g && M.layer) {
      const [sx, sy] = toS(g.ox + g.w * g.res / 2, g.oy + g.h * g.res / 2);
      const dw = g.w * g.res * v.scale, dh = g.h * g.res * v.scale;
      ctx.save(); ctx.translate(sx, sy); ctx.rotate(-r);
      ctx.imageSmoothingEnabled = g.res * v.scale < 2.2;
      ctx.drawImage(M.layer, -dw / 2, -dh / 2, dw, dh);
      ctx.restore();
      // when zoomed far out a 1-cell wall is thinner than a pixel: thicken it so rooms stay readable
      if (g.res * v.scale < 2.2 && M.wallPts.length < 40000) {
        ctx.fillStyle = '#ecf2f7'; ctx.beginPath();
        for (let i = 0; i < M.wallPts.length; i += 2) { const p = toS(M.wallPts[i], M.wallPts[i + 1]); ctx.rect(p[0] - 0.9, p[1] - 0.9, 1.8, 1.8); }
        ctx.fill();
      }
    }

    // trail
    if (layers.trail && M.trail.length > 1) {
      ctx.strokeStyle = 'rgba(74,222,128,0.35)'; ctx.lineWidth = 2; ctx.beginPath();
      M.trail.forEach((p, i) => { const s = toS(p[0], p[1]); if (i) ctx.lineTo(s[0], s[1]); else ctx.moveTo(s[0], s[1]); });
      ctx.stroke();
    }

    // live lidar
    const sp = scanPose();
    if (layers.lidar && rays && sp && Date.now() - T.scanAt < 5000) {
      ctx.fillStyle = sp[3] ? 'rgba(56,189,248,0.85)' : 'rgba(56,189,248,0.4)';
      ctx.beginPath();
      for (let i = 0; i < rays.count; i++) {
        const a = sp[2] + rays.a[i], p = toS(sp[0] + rays.r[i] * Math.cos(a), sp[1] + rays.r[i] * Math.sin(a));
        ctx.rect(p[0] - 1, p[1] - 1, 2, 2);
      }
      ctx.fill();
    }

    // planned path
    if (pose && T.path.length) {
      ctx.strokeStyle = '#fde047'; ctx.lineWidth = 2.6; ctx.setLineDash([6, 4]); ctx.beginPath();
      const s0 = toS(pose.x, pose.y); ctx.moveTo(s0[0], s0[1]);
      for (const pt of T.path) { const x = Array.isArray(pt) ? pt[0] : pt?.x_m, y = Array.isArray(pt) ? pt[1] : pt?.y_m; if (fin(x) && fin(y)) { const s = toS(x, y); ctx.lineTo(s[0], s[1]); } }
      ctx.stroke(); ctx.setLineDash([]);
    }

    // places
    if (layers.places) for (const pin of pins()) {
      const [px, py] = toS(pin.x_m, pin.y_m), sel = M.place?.key === pin.key;
      const col = pin.isDock ? '#4ade80' : '#c4b5fd';
      ctx.fillStyle = sel ? '#60a5fa' : col; ctx.beginPath(); ctx.arc(px, py, 5.5, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = '#0b0f14'; ctx.lineWidth = 1.5; ctx.stroke();
      if (sel) { ctx.strokeStyle = '#60a5fa'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(px, py, 11, 0, Math.PI * 2); ctx.stroke(); }
      label(px, py, (pin.isDock ? '⚡ ' : '') + T.nice(pin.label), sel ? '#60a5fa' : col);
    }

    // cats: last sighting Toto recorded on the map
    const cat = Array.isArray(T.brain?.cat_sightings) ? T.brain.cat_sightings.at(-1) : null;
    if (cat && fin(cat.x_m) && fin(cat.y_m)) { const [cx2, cy2] = toS(cat.x_m, cat.y_m); ctx.fillStyle = '#f472b6'; ctx.beginPath(); ctx.arc(cx2, cy2, 5, 0, Math.PI * 2); ctx.fill(); label(cx2, cy2, `🐾 ${cat.cat_name || 'Cat'}`, '#f472b6', 'last seen'); }

    // goal / trip / drafts / measure
    if (M.trip) { const [tx, ty] = toS(M.trip.x, M.trip.y); cross(tx, ty, M.trip.status === 'Arrived' ? '#4ade80' : '#fbbf24', 8); label(tx, ty, M.trip.status, '#fbbf24'); }
    if (M.mode === 'goal' && M.target) { const [tx, ty] = toS(M.target.x, M.target.y); cross(tx, ty, M.target.what === 'blocked' ? '#f87171' : '#60a5fa', 9); }
    if ((M.mode === 'move' || M.mode === 'pick') && M.draft) { const [dx, dy] = toS(M.draft.x, M.draft.y); cross(dx, dy, '#4ade80', 9); }
    if (M.mode === 'measure' && M.measure.length) {
      ctx.strokeStyle = '#f0abfc'; ctx.fillStyle = '#f0abfc'; ctx.lineWidth = 2;
      const a = toS(M.measure[0][0], M.measure[0][1]);
      ctx.beginPath(); ctx.arc(a[0], a[1], 4, 0, Math.PI * 2); ctx.fill();
      if (M.measure[1]) { const b = toS(M.measure[1][0], M.measure[1][1]); ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke(); ctx.beginPath(); ctx.arc(b[0], b[1], 4, 0, Math.PI * 2); ctx.fill(); }
    }

    // Toto: drawn to scale (34 cm across), nose shows heading
    if (pose) {
      const [rx, ry] = toS(pose.x, pose.y);
      const rad = Math.max(8, 0.17 * v.scale), ang = -(pose.yaw + r);
      ctx.fillStyle = pose.source === 'lidar' ? 'rgba(74,222,128,0.22)' : 'rgba(251,191,36,0.20)';
      ctx.beginPath(); ctx.arc(rx, ry, rad + 6, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = pose.source === 'lidar' ? '#4ade80' : '#fbbf24';
      ctx.strokeStyle = '#0b0f14'; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(rx, ry, rad, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      // heading pointer: a wedge that sticks out past the body, so the way he faces reads at any zoom
      ctx.beginPath();
      ctx.moveTo(rx + Math.cos(ang) * rad * 1.75, ry + Math.sin(ang) * rad * 1.75);
      ctx.lineTo(rx + Math.cos(ang + 0.62) * rad * 1.02, ry + Math.sin(ang + 0.62) * rad * 1.02);
      ctx.lineTo(rx + Math.cos(ang - 0.62) * rad * 1.02, ry + Math.sin(ang - 0.62) * rad * 1.02);
      ctx.closePath(); ctx.fill(); ctx.stroke();
      ctx.fillStyle = '#0b0f14'; ctx.beginPath(); ctx.arc(rx, ry, Math.max(2, rad * 0.28), 0, Math.PI * 2); ctx.fill();
      // where Toto himself says he is, when the lidar fit moved the marker noticeably
      const own = T.pose;
      if (pose.source === 'lidar' && own && Math.hypot(own.x - pose.x, own.y - pose.y) > 0.25) {
        const [ox2, oy2] = toS(own.x, own.y);
        ctx.strokeStyle = 'rgba(251,191,36,0.8)'; ctx.setLineDash([3, 3]); ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(ox2, oy2, rad, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
      }
    }

    // scale bar
    const steps = T.metric ? [0.25, 0.5, 1, 2, 5, 10] : [0.3048, 0.9144, 1.524, 3.048, 6.096, 15.24];
    let bar = steps[steps.length - 1];
    for (const s of steps) if (s * v.scale >= 56) { bar = s; break; }
    const bp = bar * v.scale, bx = 12, by = h - 12;
    const txt = T.metric ? `${bar} m` : `${Math.round(bar * 3.28084)} ft`;
    ctx.fillStyle = 'rgba(11,15,20,0.85)'; ctx.fillRect(bx - 6, by - 22, Math.max(bp, 30) + 14, 28);
    ctx.strokeStyle = '#e2e8f0'; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(bx, by - 6); ctx.lineTo(bx, by); ctx.lineTo(bx + bp, by); ctx.lineTo(bx + bp, by - 6); ctx.stroke();
    ctx.fillStyle = '#e2e8f0'; ctx.font = '600 11px system-ui, sans-serif'; ctx.fillText(txt, bx + 3, by - 8);

    updateChips();
    window.__totoMap3dRender?.();
    if (M.anim) draw();
  }

  function updateChips() {
    const where = $('map-where-chip'), lock = $('map-lock-chip'), stats = $('map-slam-stats');
    if (!T.connected) { where.textContent = 'Not connected'; where.className = 't-tag warn'; lock.hidden = stats.hidden = true; return; }
    where.className = 't-tag'; where.textContent = T.whereText();
    if (M.fit && fin(M.fit.share) && layers.lock) {
      lock.hidden = false;
      const pct = Math.round(M.fit.share * 100);
      if (M.fit.locked) { lock.className = 't-tag ok'; lock.textContent = `Lidar lock ${pct}%`; }
      else if (M.fit.gap > 2.0) { lock.className = 't-tag warn'; lock.textContent = `Lidar and Toto disagree by ${T.dist(M.fit.gap, true)}`; }
      else { lock.className = 't-tag warn'; lock.textContent = `No lidar lock (${pct}%)`; }
    } else if (T.pose && !T.scan && !T.sanctuary) { lock.hidden = false; lock.className = 't-tag warn'; lock.textContent = 'No lidar data'; }
    else lock.hidden = true;
    if (M.klass) {
      stats.hidden = false;
      const a = M.klass.freeAreaM2;
      stats.textContent = `${T.metric ? a.toFixed(1) + ' m²' : Math.round(a * 10.7639) + ' sq ft'} mapped · changed ${T.ago(Date.now() - M.mapChangedAt)}${M.cached ? ' · saved copy' : ''}`;
    } else stats.hidden = true;
    const pg = T.brain?.phone_guard, pill = $('map-phone-depth-pill');
    if (pg && pg.mounted && pg.fresh && fin(pg.center_clearance_mm)) { pill.hidden = false; pill.className = 't-tag' + (pg.brake_active ? ' bad' : ''); pill.textContent = `Phone sees ${T.dist(pg.center_clearance_mm / 1000, true)} ahead`; }
    else pill.hidden = true;
  }

  // Same data for the 3D room view (map_3d.js): one map, one frame.
  window.__totoMapData = () => {
    const pose = M.shown, sp = scanPose();
    let lidar = null;
    if (layers.lidar && rays && sp && Date.now() - T.scanAt < 5000) {
      lidar = [];
      for (let i = 0; i < rays.count; i++) { const a = sp[2] + rays.a[i]; lidar.push(sp[0] + rays.r[i] * Math.cos(a), sp[1] + rays.r[i] * Math.sin(a)); }
    }
    const tof = [];
    for (const s of Array.isArray(T.sensors?.tof) ? T.sensors.tof : []) {
      if (s && s.fresh === true && Array.isArray(s.grid_mm)) tof.push({ label: s.observed_mount_label || { 1: 'robot_right', 2: 'robot_left', 3: 'robot_rear' }[s.board], grid: s.grid_mm });
    }
    const pg = T.brain?.phone_guard;
    const td = T.brain?.self_check?.subsystems?.kinect_motor?.tilt_deg;
    const g = M.grid;
    return {
      tof, tiltDeg: fin(td) ? td : null, phone: pg && pg.mounted && pg.fresh ? pg : null,
      connected: T.connected, hasMap: !!pose,
      slamMap: g ? { w: g.w, h: g.h, res: g.res, ox: g.ox, oy: g.oy, floorCanvas: M.layer, wallPts: M.wallPts, furniturePts: M.objPts, bounds: M.klass.bounds } : null,
      rot: rot(), pose: pose ? { x: pose.x, y: pose.y, yaw: pose.yaw } : { x: 0, y: 0, yaw: 0 },
      dock: T.dock && !T.dock.unverified ? T.dock : null,
      pins: pins().map(p => ({ key: p.key, label: p.label, x_m: p.x_m, y_m: p.y_m, isDock: p.isDock, color: p.isDock ? '#4ade80' : '#c4b5fd', icon: p.isDock ? '⚡' : '📍' })),
      plannedPath: T.path || [], lidar,
    };
  };

  // ------------------------------------------------------------------ wiring
  T.on('update', () => { updateFit(false); settlePose(); renderPlaces(); draw(); });
  T.on('fast', () => { updateFit(false); draw(); T.emit('pose'); });
  T.on('connection', on => { if (!on) { M.fit = null; M.shown = null; T.shownPose = null; M.trip = null; M.sending = false; rays = null; T.rays = null; closeSheet(); } draw(); });
  T.on('screen', name => { if (name === 'map') { resize(); T.bridge()?.refreshSlamMap?.(); } draw(); });
  T.on('units', () => { placesSig = ''; renderPlaces(); draw(); });
  if (typeof ResizeObserver === 'function') new ResizeObserver(() => { if (T.screen === 'map' && resize()) draw(); }).observe(stage);
  window.addEventListener('resize', () => { if (resize()) draw(); });
  setInterval(() => { if (T.screen === 'map') updateChips(); }, 2000);
  syncFollow();
  // cards that older add-ons put on the Map screen go under the map tools, not over the map
  window.addEventListener('load', () => { const dock = document.querySelector('.t-map-dock'); document.querySelectorAll('#panel-map > .card').forEach(n => dock.append(n)); });
})();
