// Toto Remote 3: the Health pane of the Live screen.  Everything Toto reports, in plain words, most important first.
// A tile turns amber or red only for something worth acting on.  "All raw telemetry" at the bottom
// shows every field exactly as Toto sent it.
(() => {
  'use strict';
  const T = window.Toto;
  if (!T) return;
  const { el, $ } = T;
  const fin = Number.isFinite;
  const tiles = $('status-tiles');
  const shown = () => T.screen === 'live' && T.subs.live === 'health';
  const pctOf = v => (fin(v) ? Math.round(Math.max(0, Math.min(1, v)) * 100) : null);
  const deg = r => `${Math.round(((r * 180 / Math.PI) % 360 + 360) % 360)}°`;
  const SUBSYSTEMS = [['lidar_ld19', 'Lidar'], ['f3_imu', 'Body IMU'], ['kinect_rgbd', 'Kinect camera'], ['kinect_motor', 'Kinect tilt'],
    ['tof_sensors', 'Side sensors'], ['roomba_serial', 'Wheel base'], ['audio_m1a', 'Mic + speaker'], ['power_m18', '24 V pack']];

  function tile(title, note, cls, ...kids) {
    return el('div', { className: 't-tile' + (cls ? ' ' + cls : '') },
      el('h3', {}, document.createTextNode(title), note ? el('em', { text: note }) : null), ...kids.filter(Boolean));
  }
  const big = (text, small) => el('div', { className: 't-big' }, document.createTextNode(text), small ? el('small', { text: small }) : null);
  const sub = text => el('div', { className: 't-sub', text });
  function bar(pct, cls) { const i = el('i'); i.style.width = `${Math.max(0, Math.min(100, pct || 0))}%`; return el('div', { className: 't-bar' + (cls ? ' ' + cls : '') }, i); }
  function rows(list) {
    const dl = el('dl', { className: 't-rows' });
    for (const [k, v] of list) if (v !== null && v !== undefined && v !== '') dl.append(el('dt', { text: k }), el('dd', { text: String(v) }));
    return dl;
  }

  function imuAttitude() {
    const imu = T.sensors?.imu;
    const att = imu?.sample?.attitude_deg;
    if (att && [att.roll, att.pitch].every(fin)) return { roll: att.roll, pitch: att.pitch };
    if (imu && fin(imu.roll_deg)) return { roll: imu.roll_deg, pitch: fin(imu.pitch_deg) ? imu.pitch_deg : 0 };
    return null;
  }
  function horizon(att) {
    const c = el('canvas', { id: 'horizon', width: '180', height: '180' });
    const g = c.getContext('2d'), R = 84;
    g.translate(90, 90);
    g.save(); g.beginPath(); g.arc(0, 0, R, 0, Math.PI * 2); g.clip();
    g.rotate(-att.roll * Math.PI / 180);
    const off = Math.max(-R, Math.min(R, att.pitch * 4));
    g.fillStyle = '#1d4ed8'; g.fillRect(-200, -200 + off, 400, 200);
    g.fillStyle = '#7c4a1e'; g.fillRect(-200, off, 400, 200);
    g.strokeStyle = '#f8fafc'; g.lineWidth = 2; g.beginPath(); g.moveTo(-200, off); g.lineTo(200, off); g.stroke();
    g.restore();
    g.strokeStyle = '#fbbf24'; g.lineWidth = 3; g.beginPath(); g.moveTo(-46, 0); g.lineTo(-14, 0); g.moveTo(14, 0); g.lineTo(46, 0); g.stroke();
    g.fillStyle = '#fbbf24'; g.beginPath(); g.arc(0, 0, 3, 0, Math.PI * 2); g.fill();
    g.strokeStyle = '#334155'; g.lineWidth = 2; g.beginPath(); g.arc(0, 0, R, 0, Math.PI * 2); g.stroke();
    return c;
  }

  function build() {
    const b = T.brain || {}, out = [];
    if (!T.connected) {
      tiles.replaceChildren(tile('Toto', '', 'wide warn', big('Not connected'),
        sub('The app keeps looking on home Wi-Fi and over the remote link. Open More to change where it looks.')));
      return;
    }

    // --- power
    const bt = T.battery, rb = T.roomba;
    if (bt) {
      const pct = fin(bt.pct) ? bt.pct : null;
      const cls = pct !== null && pct <= 12 ? 'bad' : pct !== null && pct <= 25 ? 'warn' : '';
      out.push(tile('Main battery', '24 V pack', cls, big(pct !== null ? `${Math.round(pct)}%` : `${bt.v.toFixed(1)} V`, pct !== null ? `${bt.v.toFixed(2)} V` : ''),
        pct !== null ? bar(pct, cls) : null, sub('Runs the computer, sensors and neck. The dock does not charge it.')));
    } else out.push(tile('Main battery', '24 V pack', 'warn', big('—'), sub(T.sanctuary ? 'Toto’s body is off.' : 'No reading from Toto.')));
    if (rb) {
      const pct = fin(rb.pct) ? rb.pct : null;
      const cls = pct !== null && pct <= 15 ? 'bad' : pct !== null && pct <= 30 ? 'warn' : '';
      out.push(tile('Wheel base battery', rb.charging ? 'charging' : '', cls, big(pct !== null ? `${Math.round(pct)}%` : `${rb.v.toFixed(1)} V`, pct !== null ? `${rb.v.toFixed(2)} V` : ''),
        pct !== null ? bar(pct, cls) : null, sub('Runs the wheels. Charges on the dock.')));
    }

    // --- link
    const age = Date.now() - T.receivedAt;
    out.push(tile('Link', '', age > 5000 ? 'warn' : '', big(fin(T.rttMs) ? `${Math.round(T.rttMs)}` : '—', 'ms'),
      rows([['Via', T.endpoint || '—'], ['Last update', T.ago(age)], ['Running on', T.sanctuary ? 'Meow Lion (body off)' : 'Toto’s Jetson']])));

    // --- wheels + position
    const p = T.shownPose || T.pose, fit = T.map?.fit;
    out.push(tile('Wheels', '', T.hasTether && T.tethered ? 'warn' : '',
      big(T.sanctuary ? 'Body off' : !T.hasTether ? '—' : T.tethered ? 'Locked' : 'Free'),
      sub(T.hasTether && T.tethered ? 'Toto plans routes but will not move until unlocked.' : T.hasTether ? 'Toto can drive. STOP always halts him.' : 'No wheel-lock reading.')));
    out.push(tile('Position', p ? (p.source === 'lidar' ? 'lidar-checked' : 'Toto’s own estimate') : '', p ? '' : 'warn',
      big(p ? (T.whereText ? T.whereText() : 'On the map') : 'Unknown'),
      p ? rows([['Heading', deg(p.yaw)], ['Map x, y', `${p.x.toFixed(2)}, ${p.y.toFixed(2)} m`],
        ['Lidar fit', fit && fin(fit.share) ? `${Math.round(fit.share * 100)}%${fit.locked ? '' : ' (not locked)'}` : '—'],
        ['Fit vs Toto', fit && fin(fit.gap) ? T.dist(fit.gap, true) : '—']]) : sub('Toto has not reported where he is.')));

    // --- space around him
    const c = T.clearances ? T.clearances() : null;
    if (c) {
      const worst = Math.min(c.front, c.left, c.right, c.rear);
      out.push(tile('Space around Toto', 'lidar', worst < 0.25 ? 'bad' : worst < 0.6 ? 'warn' : '',
        rows([['Ahead', T.dist(c.front, true)], ['Left', T.dist(c.left, true)], ['Right', T.dist(c.right, true)], ['Behind', T.dist(c.rear, true)]])));
    } else if (!T.sanctuary) out.push(tile('Space around Toto', 'lidar', 'warn', big('No lidar data')));

    // --- balance
    const att = imuAttitude();
    if (att) {
      const tilt = Math.max(Math.abs(att.roll), Math.abs(att.pitch));
      out.push(tile('Balance', 'body IMU', tilt > 12 ? 'bad' : tilt > 6 ? 'warn' : '', horizon(att),
        sub(`Roll ${att.roll.toFixed(1)}° · Pitch ${att.pitch.toFixed(1)}°${tilt > 12 ? ' · tilted!' : ''}`)));
    }

    // --- side / rear distance sensors
    const tof = (Array.isArray(T.sensors?.tof) ? T.sensors.tof : []).filter(s => s && Array.isArray(s.grid_mm));
    if (tof.length) {
      const list = tof.map(s => {
        const name = String(s.observed_mount_label || { 1: 'robot_right', 2: 'robot_left', 3: 'robot_rear' }[s.board] || `board ${s.board}`).replace(/^robot_/, '');
        const vals = s.grid_mm.flat().filter(v => fin(v) && v > 0);
        return [T.nice(name), s.fresh === true && vals.length ? T.dist(Math.min(...vals) / 1000, true) : 'no reading'];
      });
      out.push(tile('Side sensors', 'nearest thing', '', rows(list)));
    }

    // --- iPhone head
    const it = b.iphone_telemetry || {}, pg = b.phone_guard || it.screen_guard || {}, vl = b.vision_live || {};
    if (b.iphone_telemetry || b.phone_guard) {
      const imu = it.imu || {};
      const objs = (vl.objects || []).filter(o => o && o.source === 'phone').map(o => o.cls).slice(0, 4);
      out.push(tile('iPhone head', pg.fresh ? 'live' : 'not fresh', pg.brake_active ? 'bad' : '',
        big(it.mounted === false ? 'Off the mount' : pg.brake_active ? 'Brake!' : 'Mounted'),
        rows([['Sees ahead', fin(pg.center_clearance_mm) ? T.dist(pg.center_clearance_mm / 1000, true) : '—'],
          ['Left / right', fin(pg.left_clearance_mm) && fin(pg.right_clearance_mm) ? `${T.dist(pg.left_clearance_mm / 1000, true)} / ${T.dist(pg.right_clearance_mm / 1000, true)}` : '—'],
          ['Pitch / roll', fin(imu.pitch_deg) && fin(imu.roll_deg) ? `${imu.pitch_deg.toFixed(0)}° / ${imu.roll_deg.toFixed(0)}°` : '—'],
          ['Compass', fin(imu.compass_yaw_deg) ? `${Math.round(imu.compass_yaw_deg)}°` : '—'],
          ['Objects', objs.length ? objs.join(', ') : 'none named'],
          ['Face', it.emotion || (it.vision?.face_detected ? 'someone in view' : '—')]])));
    }

    // --- rear camera
    const rv = vl.rear_vision;
    if (rv) {
      const seen = [...(rv.cats || []).map(x => x.cat_name || 'cat'), ...(rv.people || []).map(() => 'person')];
      out.push(tile('Behind Toto', rv.fresh ? 'live' : 'not fresh', seen.length ? 'warn' : '',
        big(seen.length ? seen.slice(0, 2).join(', ') : 'Clear'),
        rows([['Distance', fin(rv.rear_dist_m) ? T.dist(rv.rear_dist_m, true) : '—'], ['Notes', rv.summary || '—']])));
    }

    // --- cats
    const cb = b.cat_bowl || vl.cat_bowl, cat = Array.isArray(b.cat_sightings) ? b.cat_sightings.at(-1) : null;
    if (cb || cat) {
      const bowls = Array.isArray(cb?.bowls) ? cb.bowls.map(x => `${x.kind || x.type || 'bowl'}: ${x.level || x.status || x.state || '?'}`).join(' · ') : '';
      out.push(tile('Cats', '', '', big(cat ? (cat.cat_name || 'A cat') : 'No sighting'),
        rows([['Last seen', cat && fin(cat.dist_m) ? `${T.dist(cat.dist_m, true)} away` : '—'], ['Doing', cb?.activity || cb?.summary || '—'], ['Bowls', bowls || '—']])));
    }

    // --- mind
    const mood = b.mood || {}, mind = b.mind || {};
    if (b.mood || b.mind) {
      const e = pctOf(mood.energy), w = pctOf(mood.social_warmth);
      out.push(tile('Mood', '', '', big(T.nice(mood.state || mind.mood || '—')),
        rows([['Energy', e === null ? '—' : `${e}%`], ['Warmth', w === null ? '—' : `${w}%`],
          ['Heard last', b.audio_listener?.last_transcript ? `“${String(b.audio_listener.last_transcript).slice(0, 60)}”` : '—']])));
    }

    // --- 8-system check
    const subs = b.self_check?.subsystems;
    if (subs) {
      const bad = SUBSYSTEMS.filter(([k]) => subs[k] && subs[k].ok === false).length;
      const grid = el('div', { className: 't-subs' }, ...SUBSYSTEMS.map(([k, name]) => {
        const r = subs[k], state = !r ? '' : r.ok === true ? 'ok' : r.ok === false ? 'bad' : '';
        const detail = r && (r.detail || r.error || r.note || r.status);
        return el('div', { className: 't-sysrow ' + state }, el('b'), el('span', {}, document.createTextNode(name),
          el('small', { text: !r ? 'not reported' : r.ok === true ? (typeof detail === 'string' ? detail.slice(0, 40) : 'OK') : (typeof detail === 'string' ? detail.slice(0, 60) : 'problem') })));
      }));
      out.push(tile('Systems', bad ? `${bad} need a look` : 'from Toto’s last self-check', 'wide' + (bad ? ' warn' : ''), grid));
    }
    tiles.replaceChildren(...out);
  }

  // The dot on the Status tab: red or amber when a tile needs attention, so you know without opening it.
  function navDot() {
    const dot = $('nav-status-dot');
    if (!dot) return;
    let lvl = '';
    if (T.connected) {
      const b = T.battery, r = T.roomba, subs = T.brain?.self_check?.subsystems;
      if ((b && fin(b.pct) && b.pct <= 12) || (r && fin(r.pct) && r.pct <= 15) || T.brain?.phone_guard?.brake_active) lvl = 'bad';
      else if ((b && fin(b.pct) && b.pct <= 25) || (r && fin(r.pct) && r.pct <= 30) || (subs && SUBSYSTEMS.some(([k]) => subs[k]?.ok === false))) lvl = 'warn';
    }
    dot.hidden = !lvl;
    dot.className = 't-navdot' + (lvl ? ' ' + lvl : '');
  }

  // ------------------------------------------------------------------ raw telemetry
  const rawBox = $('status-raw-body'), rawOpen = new Set();
  function slim(v, depth) {            // long arrays (lidar ranges, depth grids) are summarised, not dumped
    if (Array.isArray(v)) {
      if (v.length > 24) return `[${v.length} values]`;
      return depth > 4 ? `[${v.length} items]` : v.map(x => slim(x, depth + 1));
    }
    if (v && typeof v === 'object') {
      if (depth > 5) return '{…}';
      const o = {};
      for (const [k, x] of Object.entries(v)) o[k] = /pass|token|secret|key$|authorization/i.test(k) ? '(hidden)' : slim(x, depth + 1);
      return o;
    }
    if (typeof v === 'string' && v.length > 400) return v.slice(0, 400) + '…';
    return v;
  }
  function renderRaw() {
    if (!shown() || !$('status-raw').open) return;
    const groups = [];
    for (const [k, v] of Object.entries(T.brain || {})) groups.push(['brain.' + k, v]);
    for (const [k, v] of Object.entries(T.sensors || {})) groups.push(['state.' + k, v]);
    groups.sort((a, b) => a[0].localeCompare(b[0]));
    if (!groups.length) { rawBox.replaceChildren(el('p', { className: 't-hint', text: 'Nothing received yet.' })); return; }
    const have = new Map([...rawBox.querySelectorAll('details')].map(d => [d.dataset.k, d]));
    const next = groups.map(([k, v]) => {
      let d = have.get(k);
      if (!d) {
        d = el('details', {}, el('summary', { text: k }), el('pre'));
        d.dataset.k = k;
        d.addEventListener('toggle', () => { if (d.open) rawOpen.add(k); else rawOpen.delete(k); renderRaw(); });
      }
      if (d.open) { let text; try { text = JSON.stringify(slim(v, 0), null, 1); } catch (_) { text = String(v); } d.querySelector('pre').textContent = text; }
      return d;
    });
    if (next.length !== rawBox.children.length || next.some((d, i) => rawBox.children[i] !== d)) rawBox.replaceChildren(...next);
  }
  $('status-raw').addEventListener('toggle', renderRaw);

  let lastBuild = 0;
  function render(force) {
    navDot();
    if (!shown()) return;
    const now = Date.now();
    if (!force && now - lastBuild < 700) return;
    lastBuild = now;
    build(); renderRaw();
  }
  T.on('update', () => render(false));
  T.on('fast', () => render(false));
  T.on('screen', () => render(true));
  T.on('connection', () => render(true));
  T.on('units', () => render(true));
  render(true);
})();
