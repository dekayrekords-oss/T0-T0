// Toto Remote 3.1: the Live screen.
//   Cameras  every camera at once, with boxes and names drawn over what Toto's own vision reports
//   Sensors  a moving graph for every number Toto and the iPhone head send
// Pictures are only ever drawn to the screen.  Nothing here stores a frame.
(() => {
  'use strict';
  const T = window.Toto, ME = window.TotoMapEngine;
  if (!T) return;
  const { el, $ } = T;
  const fin = Number.isFinite;
  const camsShown = () => T.screen === 'live' && T.subs.live === 'cameras';
  const sensorsShown = () => T.screen === 'live' && T.subs.live === 'sensors';

  // ------------------------------------------------------------------ what Toto's vision says is in a picture
  // Everything comes from brain.vision_live (+ iphone_telemetry).  Boxes are in picture pixels.
  function tag(c, x, y, text, fg, small) {
    c.font = `700 ${small ? 11 : 14}px system-ui, sans-serif`;
    const w = c.measureText(text).width + 10, h = small ? 16 : 20;
    const bx = Math.max(0, Math.min(c.canvas.width - w, x)), by = Math.max(0, y - h - 2);
    c.fillStyle = 'rgba(7, 12, 18, 0.86)'; c.fillRect(bx, by, w, h);
    c.fillStyle = fg; c.fillText(text, bx + 5, by + h - (small ? 4 : 6));
  }
  function boxed(c, box, sx, sy, color, fg, text, small) {
    if (!Array.isArray(box) || box.length < 4 || !box.every(fin)) return false;
    const x1 = box[0] * sx, y1 = box[1] * sy, x2 = box[2] * sx, y2 = box[3] * sy;
    c.strokeStyle = color; c.lineWidth = small ? 2 : 3;
    c.strokeRect(x1, y1, x2 - x1, y2 - y1);
    tag(c, x1, y1, text, fg, small);
    return true;
  }
  const personName = p => p.name || p.person_name || p.who || p.identity || p.label || 'Person';
  const from = (list, source) => (Array.isArray(list) ? list : []).filter(x => x && (source === 'phone' ? (x.source === 'phone' || !x.source) : x.source === source));

  function drawMaskPoly(c, poly, cw, ch, color) {
    if (!Array.isArray(poly) || poly.length < 3) return;
    c.save();
    c.beginPath();
    for (let i = 0; i < poly.length; i++) {
      const pt = poly[i];
      if (!Array.isArray(pt) || pt.length < 2 || !fin(pt[0]) || !fin(pt[1])) continue;
      const px = pt[0] * cw, py = pt[1] * ch;
      if (i === 0) c.moveTo(px, py); else c.lineTo(px, py);
    }
    c.closePath();
    c.fillStyle = color + '33';
    c.fill();
    c.strokeStyle = color;
    c.lineWidth = cw < 400 ? 1.5 : 2.5;
    c.stroke();
    c.restore();
  }
  function detBadges(o) {
    const bits = [];
    if (fin(Number(o.track_id)) && Number(o.track_id) > 0) bits.push('#' + Math.round(Number(o.track_id)));
    if (o.corroborated) bits.push('✓✓');
    if (fin(Number(o.conf)) && Number(o.conf) > 0) bits.push(Math.round(Number(o.conf) * 100) + '%');
    return bits.length ? ' ' + bits.join(' ') : '';
  }
  // kind: phone | rgb | rear.  imgW/imgH: size of the picture the boxes refer to.
  function drawVision(c, kind, imgW, imgH) {
    const vl = T.brain?.vision_live;
    if (!vl) return;
    const cw = c.canvas.width, ch = c.canvas.height, sx = cw / Math.max(1, imgW), sy = ch / Math.max(1, imgH), small = cw < 400;
    if (kind === 'rear') {
      const rv = vl.rear_vision || {};
      for (const k of rv.cats || []) { drawMaskPoly(c, k.mask_poly, cw, ch, '#f472b6'); boxed(c, k.box, sx, sy, '#f472b6', '#fbcfe8', `🐾 ${k.cat_name || 'Cat'}${detBadges(k)}`, true); }
      for (const p of rv.people || []) { drawMaskPoly(c, p.mask_poly, cw, ch, '#4ade80'); boxed(c, p.box, sx, sy, '#4ade80', '#bbf7d0', `👤 ${personName(p)}${detBadges(p)}`, true); }
      for (const o of (rv.obstacles || rv.objects || []).slice(0, 4)) boxed(c, o.box, sx, sy, '#fb923c', '#fed7aa', o.cls || 'object', true);
      return;
    }
    const src = kind === 'phone' ? 'phone' : 'kinect';
    for (const k of from(vl.cats, src)) { drawMaskPoly(c, k.mask_poly, cw, ch, '#f472b6'); boxed(c, k.box, sx, sy, '#f472b6', '#fbcfe8', `🐾 ${k.cat_name || 'Cat'}${detBadges(k)}${k.activity ? ' · ' + String(k.activity).replace(/_/g, ' ') : ''}`, small); }
    for (const p of [...from(vl.people, src), ...from(vl.faces, src)]) { drawMaskPoly(c, p.mask_poly, cw, ch, '#4ade80'); boxed(c, p.box, sx, sy, '#4ade80', '#bbf7d0', `👤 ${personName(p)}${detBadges(p)}${p.emotion ? ' · ' + p.emotion : ''}`, small); }
    // things with a direction but no box: a ring where Toto says they are
    const ring = (o, color, fg, text) => {
      if (boxed(c, o.box, sx, sy, color, fg, text, small)) return;
      if (!fin(Number(o.bearing))) return;
      const x = (0.5 + Number(o.bearing) / 58) * cw, y = Math.min(ch - 14, Math.max(22, (0.5 - Number(o.pitch || 0) / 45) * ch));
      c.strokeStyle = color; c.lineWidth = small ? 2 : 3;
      c.beginPath(); c.arc(x, y, small ? 13 : 20, 0, Math.PI * 2); c.stroke();
      tag(c, x - 20, y - (small ? 14 : 22), text, fg, small);
    };
    if (kind === 'phone') {
      const obs = Array.isArray(vl.path_obstacles) ? vl.path_obstacles.slice(0, 4) : [];
      for (const o of obs) ring({ ...o, pitch: fin(o.pitch) ? o.pitch : -14 }, o.in_path ? '#fb923c' : '#38bdf8', o.in_path ? '#fed7aa' : '#e0f2fe',
        `${o.in_path ? '⚠ ' : ''}${o.cls}${fin(o.dist_m) ? ' ' + T.dist(o.dist_m, true) : ''}`);
      if (!obs.length) for (const o of from(vl.objects, 'phone').slice(0, 5)) ring(o, '#38bdf8', '#e0f2fe', `${o.cls}${fin(o.dist_m) ? ' ' + T.dist(o.dist_m, true) : ''}`);
    } else {
      for (const o of from(vl.objects, 'kinect').slice(0, 5)) ring(o, '#38bdf8', '#e0f2fe', `${o.cls}${fin(o.dist_m) ? ' ' + T.dist(o.dist_m, true) : ''}`);
    }
  }
  T.drawVision = drawVision;

  // The same facts as a list: who and what, where, how far.
  function seesNow() {
    const b = T.brain || {}, vl = b.vision_live || {}, it = b.iphone_telemetry || {}, out = [];
    const where = o => {
      const parts = [];
      if (fin(Number(o.bearing))) { const a = Math.round(Number(o.bearing)); parts.push(Math.abs(a) < 6 ? 'straight ahead' : `${Math.abs(a)}° ${a < 0 ? 'left' : 'right'}`); }
      if (fin(o.dist_m)) parts.push(T.dist(o.dist_m, true));
      return parts.join(' · ');
    };
    const cam = s => (s === 'phone' || !s ? 'iPhone' : s === 'kinect' ? 'Kinect' : T.nice(s));
    for (const k of Array.isArray(vl.cats) ? vl.cats : []) out.push({ icon: '🐾', cls: 'cat', name: (k.cat_name || 'A cat') + detBadges(k), sub: [k.activity && String(k.activity).replace(/_/g, ' '), where(k), cam(k.source)].filter(Boolean).join(' · ') });
    for (const p of [...(Array.isArray(vl.people) ? vl.people : []), ...(Array.isArray(vl.faces) ? vl.faces : [])]) out.push({ icon: '👤', cls: 'person', name: personName(p) + detBadges(p), sub: [p.emotion, where(p), cam(p.source)].filter(Boolean).join(' · ') });
    if (it.vision?.face_detected && !out.some(o => o.cls === 'person')) out.push({ icon: '👤', cls: 'person', name: 'A face', sub: [it.emotion && `looks ${it.emotion}`, 'iPhone'].filter(Boolean).join(' · ') });
    const gesture = String(it.vision?.hand_gesture || '');
    if (gesture && !gesture.startsWith('scene:')) out.push({ icon: '✋', cls: 'sign', name: T.nice(gesture), sub: 'hand signal · iPhone' });
    for (const o of (Array.isArray(vl.path_obstacles) ? vl.path_obstacles : [])) out.push({ icon: o.in_path ? '⚠️' : '▫️', cls: o.in_path ? 'warn' : '', name: T.nice(o.cls || 'thing'), sub: [o.in_path ? 'in his way' : o.zone, where(o)].filter(Boolean).join(' · ') });
    for (const o of (Array.isArray(vl.objects) ? vl.objects : []).filter(o => o && Number(o.conf ?? 1) >= 0.35).slice(0, 10)) {
      if (out.some(x => x.name === T.nice(o.cls || ''))) continue;
      out.push({ icon: '▫️', cls: '', name: T.nice(o.cls || 'thing'), sub: [where(o), cam(o.source)].filter(Boolean).join(' · ') });
    }
    const rv = vl.rear_vision || {};
    for (const k of rv.cats || []) out.push({ icon: '🐾', cls: 'cat', name: k.cat_name || 'A cat', sub: 'behind him' });
    for (const p of rv.people || []) out.push({ icon: '👤', cls: 'person', name: personName(p), sub: 'behind him' });
    return out;
  }
  T.seesNow = seesNow;
  let seesSig = '';
  function renderSees() {
    const list = T.connected ? seesNow() : [];
    const sig = JSON.stringify(list) + T.connected;
    if (sig === seesSig) return;
    seesSig = sig;
    $('sees-count').textContent = list.length ? `${list.length} right now` : '';
    $('sees-list').replaceChildren(...(list.length ? list.map(o => el('div', { className: 't-see ' + o.cls }, el('i', { text: o.icon }), el('span', {}, el('b', { text: o.name }), el('small', { text: o.sub || '' }))))
      : [el('p', { className: 't-hint', text: T.connected ? 'Nothing he can put a name to right now.' : 'Not connected.' })]));
  }

  // ------------------------------------------------------------------ cameras
  const CAMS = [['phone', 'sensor-phone', 'phone-cam-status'], ['rgb', 'sensor-rgb', 'rgb-status'], ['rear', 'sensor-rear', 'rear-cam-status'], ['depth', 'sensor-depth', 'depth-status']];
  const fps = {};
  function paintCam(kind, id, statusId) {
    const cv = $(id), g = cv.getContext('2d'), f = T.images[kind], st = $(statusId);
    if (f && Date.now() - f.at < 8000) {
      const iw = f.img.naturalWidth || f.img.width, ih = f.img.naturalHeight || f.img.height;
      if (iw && ih && iw <= 1920 && (cv.width !== iw || cv.height !== ih)) { cv.width = iw; cv.height = ih; cv.closest('.t-eye').style.flexGrow = (iw / ih).toFixed(3); }
      g.drawImage(f.img, 0, 0, cv.width, cv.height);
      if (kind !== 'depth') drawVision(g, kind, iw || cv.width, ih || cv.height);
      if (tg.pick && tg.pick.kind === kind) {
        const x = tg.pick.u * cv.width, y = tg.pick.v * cv.height, r = Math.max(14, cv.width / 22);
        g.strokeStyle = '#facc15'; g.lineWidth = Math.max(2, cv.width / 220);
        g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.moveTo(x - r * 1.6, y); g.lineTo(x + r * 1.6, y); g.moveTo(x, y - r * 1.6); g.lineTo(x, y + r * 1.6); g.stroke();
      }
      const r = fps[kind];
      st.textContent = r && r.rate ? `${r.rate.toFixed(1)} pictures a second` : 'live';
      st.className = 'ok';
    } else {
      g.fillStyle = '#05080b'; g.fillRect(0, 0, cv.width, cv.height);
      g.fillStyle = '#64748b'; g.font = `600 ${Math.round(cv.width / 18)}px system-ui, sans-serif`; g.textAlign = 'center';
      g.fillText(!T.connected ? 'Not connected' : T.sanctuary ? 'Body off' : f ? 'Picture stopped' : 'Waiting for a picture', cv.width / 2, cv.height / 2);
      g.textAlign = 'left';
      st.textContent = f ? 'stopped' : '—'; st.className = '';
    }
  }
  function paintCams(only) {
    if (!camsShown()) return;
    for (const [kind, id, statusId] of CAMS) if (!only || only === kind) paintCam(kind, id, statusId);
  }
  T.on('image', kind => {
    const r = fps[kind] || (fps[kind] = { last: 0, rate: 0 }), now = performance.now();
    if (r.last) { const inst = 1000 / Math.max(1, now - r.last); r.rate = r.rate ? r.rate * 0.8 + inst * 0.2 : inst; }
    r.last = now;
    paintCams(kind);
  });
  // ------------------------------------------------------------------ tagging a thing in the picture
  // You tap the thing and name it.  The app works out where that is on the map (direction from where you
  // tapped, distance from Toto's own estimate for a thing he detects there, else from the lidar) and saves
  // it as a named place.  Teaching him what the thing looks like needs the object memory on Toto.
  const tg = { on: false, pick: null };
  const FOV_DEG = 58;                       // width of the iPhone and Kinect pictures, as Toto's own overlay assumes
  function tagMode(on) {
    tg.on = on; if (!on) tg.pick = null;
    $('live-tag-btn').classList.toggle('active', on);
    $('live-tag-btn').textContent = on ? 'Cancel tagging' : '🏷 Tag something he sees';
    $('live-tag-hint').textContent = on ? 'Now tap the thing in the iPhone or Kinect picture.' : 'Tap a picture to make it big.';
    $('live-eyes').classList.toggle('tagging', on);
    if (!on) $('live-tag-sheet').hidden = true;
    paintCams();
  }
  function locate(kind, u, v) {
    const bearing = (u - 0.5) * FOV_DEG;                     // degrees, right of straight ahead is positive
    const vl = T.brain?.vision_live || {}, src = kind === 'phone' ? 'phone' : 'kinect';
    const cv = $(kind === 'phone' ? 'sensor-phone' : 'sensor-rgb');
    let best = null;
    for (const o of [...from(vl.cats, src), ...from(vl.people, src), ...from(vl.objects, src), ...(kind === 'phone' && Array.isArray(vl.path_obstacles) ? vl.path_obstacles : [])]) {
      if (!o || !fin(o.dist_m)) continue;
      const inBox = Array.isArray(o.box) && o.box.length >= 4 && u * cv.width >= o.box[0] && u * cv.width <= o.box[2] && v * cv.height >= o.box[1] && v * cv.height <= o.box[3];
      const off = fin(Number(o.bearing)) ? Math.abs(Number(o.bearing) - bearing) : 99;
      if (!inBox && off > 8) continue;
      const score = inBox ? -1 : off;
      if (!best || score < best.score) best = { score, d: o.dist_m, what: o.cat_name || o.name || o.cls || '' };
    }
    if (best) return { bearing, d: best.d, how: `Toto’s own distance for the ${String(best.what || 'thing').replace(/_/g, ' ')} he sees there`, guess: String(best.what || '') };
    const rays = T.rays, off = T.lidarOffset ? T.lidarOffset() : 0;
    if (rays && T.scan && Date.now() - T.scanAt < 4000) {
      const want = -bearing * Math.PI / 180;                 // robot frame: left is positive
      let near = Infinity;
      for (let i = 0; i < rays.count; i++) { const a = Math.atan2(Math.sin(rays.a[i] + off - want), Math.cos(rays.a[i] + off - want)); if (Math.abs(a) < 0.06 && rays.r[i] < near) near = rays.r[i]; }
      if (fin(near)) return { bearing, d: Math.max(0.3, Math.min(6, near - 0.1)), how: 'lidar in that direction (a low thing on the floor may really be nearer)', guess: '' };
    }
    return { bearing, d: 1.0, how: 'a guess, because nothing measured that direction', guess: '' };
  }
  function tagAt(kind, u, v) {
    tg.pick = { kind, u, v };
    paintCams();
    const sheet = $('live-tag-sheet'), pose = T.shownPose || T.pose;
    if (!pose) {
      sheet.replaceChildren(el('strong', { text: 'Toto does not know where he is on the map yet' }), el('p', { className: 't-hint', text: 'So the app cannot save where this thing is. Open the Map once he has a position and try again.' }),
        el('div', { className: 't-item-actions' }, (() => { const b = el('button', { type: 'button', text: 'OK' }); b.addEventListener('click', () => tagMode(false)); return b; })()));
      sheet.hidden = false; return;
    }
    const loc = locate(kind, u, v), a = Math.round(loc.bearing);
    const inp = el('input', { type: 'text', maxlength: '32', placeholder: loc.guess ? `Name, e.g. ${loc.guess}` : 'Name, e.g. water bowl', 'aria-label': 'Name for this thing', autocomplete: 'off' });
    const save = () => {
      const name = inp.value.trim().toLowerCase();
      if (!name) { inp.focus(); return; }
      const dir = pose.yaw - loc.bearing * Math.PI / 180;
      if (T.send({ action: 'pin_place', label: name, name, x_m: Number((pose.x + loc.d * Math.cos(dir)).toFixed(3)), y_m: Number((pose.y + loc.d * Math.sin(dir)).toFixed(3)) })) {
        T.toast(`Saving “${name}” on the map…`);
        tagMode(false);
      }
    };
    inp.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); save(); } });
    const ok = el('button', { type: 'button', className: 'primary', text: 'Save on the map' }), no = el('button', { type: 'button', text: 'Cancel' });
    ok.addEventListener('click', save); no.addEventListener('click', () => tagMode(false));
    sheet.replaceChildren(el('strong', { text: 'Name what you tapped' }), inp,
      el('p', { className: 't-hint', text: `About ${T.dist(loc.d, true)} away, ${Math.abs(a) < 4 ? 'straight ahead' : `${Math.abs(a)}° to his ${a < 0 ? 'left' : 'right'}`}. Distance from ${loc.how}.${kind === 'phone' ? ' Assumes his head is facing forward.' : ''}` }),
      el('p', { className: 't-hint', text: 'This saves where it is, as a place on the map you can nudge later. Teaching him what it looks like comes with the update on Toto.' }),
      el('div', { className: 't-item-actions' }, ok, no));
    sheet.hidden = false;
    inp.focus();
  }
  $('live-tag-btn').addEventListener('click', () => {
    if (!tg.on && !T.connected) { T.toast('Not connected to Toto.', true); return; }
    tagMode(!tg.on);
  });

  // tap a picture to give it the whole width; tap again to go back
  $('live-eyes').addEventListener('click', e => {
    const fig = e.target.closest('.t-eye');
    if (!fig) return;
    if (tg.on) {
      const kind = fig.dataset.eye;
      if (kind !== 'phone' && kind !== 'rgb') { T.toast('Tag things in the iPhone or Kinect picture.'); return; }
      const cv = fig.querySelector('canvas'), box = cv.getBoundingClientRect();
      // the picture is fitted inside its box: find the part of the box it really covers
      const ar = cv.width / cv.height, bw = box.width, bh = box.height;
      const w = Math.min(bw, bh * ar), h = w / ar, x0 = box.left + (bw - w) / 2, y0 = box.top + (bh - h) / 2;
      const u = (e.clientX - x0) / w, v = (e.clientY - y0) / h;
      if (u < 0 || u > 1 || v < 0 || v > 1) return;
      tagAt(kind, u, v);
      return;
    }
    const was = fig.classList.contains('big');
    document.querySelectorAll('#live-eyes .t-eye').forEach(f => f.classList.remove('big'));
    $('live-eyes').classList.toggle('focus', !was);
    if (!was) fig.classList.add('big');
  });

  // ------------------------------------------------------------------ sensors: one moving graph per number
  const KEEP = 150;                       // samples kept per graph (about a minute)
  const series = new Map();               // key -> {label, group, unit, vals: Float32Array ring, n, row elements}
  const GROUPS = ['Space around Toto (lidar)', 'Side and rear distance sensors', 'Body', 'Power and link', 'iPhone head', 'iPhone depth guard', 'iPhone location', 'Wheels'];
  function push(group, key, label, value, unit) {
    if (!fin(value)) return;
    let s = series.get(key);
    if (!s) { s = { key, label, group, unit: unit || '', vals: [], last: null, row: null }; series.set(key, s); layoutDirty = true; }
    s.vals.push(value); if (s.vals.length > KEEP) s.vals.shift();
    s.last = value;
  }
  let layoutDirty = true;
  // every number under an object, by its path: nothing the phone sends is left out
  function leaves(obj, prefix, depth, visit) {
    if (!obj || typeof obj !== 'object' || depth > 3) return;
    for (const [k, v] of Object.entries(obj)) {
      if (/(^|_)(ts|time|timestamp|seq|age_s|updated_at)$|_at$/.test(k)) continue;
      if (typeof v === 'number') visit(prefix ? `${prefix}.${k}` : k, v);
      else if (typeof v === 'boolean') visit(prefix ? `${prefix}.${k}` : k, v ? 1 : 0, true);
      else if (v && typeof v === 'object' && !Array.isArray(v)) leaves(v, prefix ? `${prefix}.${k}` : k, depth + 1, visit);
    }
  }
  const nicePath = p => p.split('.').map(x => x.replace(/_/g, ' ')).join(' › ').replace(/ (deg|mm|m|g|v|pct|s)$/, '');
  const unitOf = p => (/_deg$/.test(p) ? '°' : /_mm$/.test(p) ? 'mm' : /_m$/.test(p) ? 'm' : /_g$/.test(p) ? 'g' : /_v$|voltage/.test(p) ? 'V' : /_pct$|percent/.test(p) ? '%' : /_s$/.test(p) ? 's' : /fps$/.test(p) ? 'fps' : '');
  let lastSample = 0;
  function sample() {
    if (!T.connected) return;
    const now = Date.now();
    if (now - lastSample < 240) return;
    lastSample = now;
    const b = T.brain || {}, st = T.sensors || {};
    const c = T.clearances ? T.clearances() : null;
    if (c) for (const [k, l] of [['front', 'Ahead'], ['left', 'Left'], ['right', 'Right'], ['rear', 'Behind']]) push(GROUPS[0], 'lidar.' + k, l, c[k], 'm');
    for (const s of Array.isArray(st.tof) ? st.tof : []) {
      if (!s || !Array.isArray(s.grid_mm)) continue;
      const name = String(s.observed_mount_label || { 1: 'robot_right', 2: 'robot_left', 3: 'robot_rear' }[s.board] || `board ${s.board}`).replace(/^robot_/, '');
      const vals = s.grid_mm.flat().filter(v => fin(v) && v > 0);
      if (s.fresh === true && vals.length) push(GROUPS[1], 'tof.' + s.board, `${T.nice(name)} (nearest)`, Math.min(...vals) / 1000, 'm');
    }
    const att = st.imu?.sample?.attitude_deg;
    if (att) { push(GROUPS[2], 'imu.roll', 'Roll', att.roll, '°'); push(GROUPS[2], 'imu.pitch', 'Pitch', att.pitch, '°'); push(GROUPS[2], 'imu.yaw', 'Yaw', att.yaw, '°'); }
    leaves(st.imu, '', 0, (p, v) => { if (!/attitude_deg/.test(p) && !(att && /^(roll|pitch|yaw)_deg$/.test(p))) push(GROUPS[2], 'imu:' + p, nicePath(p.replace(/^sample\./, '')), v, unitOf(p)); });
    const td = b.self_check?.subsystems?.kinect_motor?.tilt_deg;
    push(GROUPS[2], 'kinect.tilt', 'Kinect tilt', td, '°');
    if (T.battery) { push(GROUPS[3], 'batt.main', 'Main battery', T.battery.v, 'V'); }
    if (T.roomba) push(GROUPS[3], 'batt.base', 'Wheel base battery', T.roomba.v, 'V');
    push(GROUPS[3], 'link.rtt', 'Reply time', T.rttMs, 'ms');
    leaves(b.iphone_telemetry, '', 0, (p, v) => { if (!/^screen_guard/.test(p)) push(GROUPS[4], 'iph:' + p, nicePath(p), v, unitOf(p)); });
    leaves(b.phone_guard || b.iphone_telemetry?.screen_guard, '', 0, (p, v) => push(GROUPS[5], 'pg:' + p, nicePath(p), /_mm$/.test(p) ? v / 1000 : v, /_mm$/.test(p) ? 'm' : unitOf(p)));
    leaves(b.phone_gps, '', 0, (p, v) => { if (!/(^|\.)(lat|lon|lng|latitude|longitude)$/.test(p)) push(GROUPS[6], 'gps:' + p, nicePath(p), v, unitOf(p)); });
    leaves(st.odometry_preview?.result, '', 0, (p, v) => push(GROUPS[7], 'odo:' + p, nicePath(p), v, unitOf(p)));
  }
  function fmt(s) {
    const v = s.last;
    if (!fin(v)) return '—';
    if (s.unit === 'm') return T.dist(v, true);
    const a = Math.abs(v), d = a >= 100 ? 0 : a >= 10 ? 1 : 2;
    return `${Number.isInteger(v) ? v : v.toFixed(d)}${s.unit ? ' ' + s.unit : ''}`.replace(' °', '°').replace(' %', '%');
  }
  function layout() {
    const box = $('live-sensors'), kids = [];
    // the three 8x8 distance grids as pictures, then the graphs
    kids.push(el('section', { className: 'card' }, el('div', { className: 'card-head' }, el('h2', { text: 'Distance grids' }), el('span', { text: 'near = red, far = blue' })),
      el('div', { className: 'card-body' }, el('div', { className: 't-tofs', id: 'live-tofs' }))));
    for (const g of GROUPS) {
      const list = [...series.values()].filter(s => s.group === g);
      if (!list.length) continue;
      const rows = list.map(s => {
        s.cv = el('canvas', { width: '300', height: '44' });
        s.valEl = el('b', { text: '—' });
        s.rangeEl = el('small', { text: '' });
        return el('div', { className: 't-spark' }, el('span', {}, document.createTextNode(s.label), s.rangeEl), s.cv, s.valEl);
      });
      kids.push(el('section', { className: 'card' }, el('div', { className: 'card-head' }, el('h2', { text: g }), el('span', { text: `${list.length} live` })), el('div', { className: 'card-body' }, ...rows)));
    }
    if (kids.length === 1) kids.push(el('p', { className: 't-hint', text: T.connected ? 'Waiting for the first readings…' : 'Not connected.' }));
    box.replaceChildren(...kids);
    layoutDirty = false;
  }
  function drawSpark(s) {
    const cv = s.cv; if (!cv) return;
    const g = cv.getContext('2d'), w = cv.width, h = cv.height, v = s.vals, n = v.length;
    g.clearRect(0, 0, w, h);
    if (n < 2) return;
    let lo = Infinity, hi = -Infinity;
    for (const x of v) { if (x < lo) lo = x; if (x > hi) hi = x; }
    const pad = (hi - lo) * 0.15 || Math.max(0.01, Math.abs(hi) * 0.05);
    lo -= pad; hi += pad;
    g.strokeStyle = '#38bdf8'; g.lineWidth = 2; g.beginPath();
    for (let i = 0; i < n; i++) { const x = (i + KEEP - n) / (KEEP - 1) * w, y = h - (v[i] - lo) / (hi - lo) * h; if (i) g.lineTo(x, y); else g.moveTo(x, y); }
    g.stroke();
    g.fillStyle = '#38bdf8'; g.beginPath(); g.arc(w - 2, h - (v[n - 1] - lo) / (hi - lo) * h, 2.5, 0, Math.PI * 2); g.fill();
    s.valEl.textContent = fmt(s);
    const f = x => (s.unit === 'm' ? T.dist(x, true) : `${Math.abs(x) >= 100 ? Math.round(x) : x.toFixed(1)}`);
    s.rangeEl.textContent = `${f(Math.min(...v))} to ${f(Math.max(...v))}`;
  }
  function drawTofs() {
    const box = $('live-tofs'); if (!box) return;
    const boards = (Array.isArray(T.sensors?.tof) ? T.sensors.tof : []).filter(s => s && Array.isArray(s.grid_mm));
    if (box.children.length !== boards.length) box.replaceChildren(...boards.map(() => el('figure', {}, el('canvas', { width: '96', height: '96' }), el('figcaption', {}))));
    boards.forEach((s, i) => {
      const fig = box.children[i], cv = fig.firstChild, g = cv.getContext('2d');
      const rows = Array.isArray(s.grid_mm[0]) ? s.grid_mm : (() => { const n = Math.round(Math.sqrt(s.grid_mm.length)) || 1, o = []; for (let r = 0; r < n; r++) o.push(s.grid_mm.slice(r * n, r * n + n)); return o; })();
      const n = rows.length, cell = cv.width / Math.max(1, n);
      g.clearRect(0, 0, cv.width, cv.height);
      rows.forEach((row, r) => row.forEach((mm, cidx) => {
        const t = fin(mm) && mm > 0 ? Math.max(0, Math.min(1, mm / 2000)) : null;
        g.fillStyle = t === null || s.fresh !== true ? '#1f2937' : `hsl(${Math.round(t * 220)}, 80%, ${t < 0.15 ? 50 : 45}%)`;
        g.fillRect(cidx * cell + 0.5, r * cell + 0.5, cell - 1, cell - 1);
      }));
      const name = String(s.observed_mount_label || { 1: 'robot_right', 2: 'robot_left', 3: 'robot_rear' }[s.board] || `board ${s.board}`).replace(/^robot_/, '');
      fig.lastChild.textContent = `${T.nice(name)}${s.fresh === true ? '' : ' (stale)'}`;
    });
  }
  function renderSensors() {
    if (!sensorsShown()) return;
    if (layoutDirty) layout();
    drawTofs();
    for (const s of series.values()) drawSpark(s);
  }

  // ------------------------------------------------------------------ wiring
  T.on('update', () => { sample(); if (camsShown()) { renderSees(); paintCams(); } renderSensors(); });
  T.on('fast', () => { sample(); renderSensors(); });
  T.on('screen', () => { if (tg.on && !camsShown()) tagMode(false); if (camsShown()) { seesSig = ''; renderSees(); paintCams(); } if (sensorsShown()) { layoutDirty = true; renderSensors(); } });
  T.on('connection', on => { if (!on) { for (const k of Object.keys(fps)) delete fps[k]; if (tg.on) tagMode(false); } seesSig = ''; if (camsShown()) { renderSees(); paintCams(); } });
  T.on('units', () => { layoutDirty = true; renderSensors(); });
})();
