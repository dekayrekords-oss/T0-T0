// Toto Remote 3.0 core: shared state, the top bar, screens, toasts, and the Toto / More screens.
// The Drive, Map and Status screens live in drive.js, map_view.js and status.js and listen on Toto.on(...).
(() => {
  'use strict';

  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null) continue;
      if (k === 'text') node.textContent = String(v);
      else if (k === 'className') node.className = String(v);
      else if (k === 'disabled') node.disabled = Boolean(v);
      else node.setAttribute(k, String(v));
    }
    node.append(...kids.filter(k => k !== null && k !== undefined));
    return node;
  }
  const $ = id => document.getElementById(id);
  const bridge = () => window.TotoAndroid;
  const fin = Number.isFinite;

  // ------------------------------------------------------------------ shared state + events
  const T = {
    connected: false,
    sanctuary: false,
    brain: null,          // last /api/brain
    sensors: null,        // last /api/state
    endpoint: '',
    rttMs: null,
    receivedAt: 0,        // last full update (phone clock)
    fastAt: 0,            // last fast sensor update
    hasTether: false,
    tethered: true,
    battery: null,        // {v, pct, approx}
    roomba: null,
    pose: null,           // {x, y, yaw} as Toto reports it (map frame, radians)
    poseAt: 0,
    places: {},
    dock: null,
    path: [],
    scan: null,           // raw LaserScan dict
    scanAt: 0,
    images: {},           // kind -> {img, at}
    screen: 'drive',
    subs: { live: 'cameras', more: 'settings' },   // which pane each screen with panes is showing
    metric: false,
    stopPending: false,
  };
  const listeners = {};
  T.on = (name, fn) => { (listeners[name] = listeners[name] || []).push(fn); };
  T.emit = (name, arg) => { for (const fn of listeners[name] || []) { try { fn(arg); } catch (err) { console.error('[toto]', name, err); } } };
  T.el = el;
  T.$ = $;
  T.bridge = bridge;
  try { T.metric = localStorage.getItem('toto.metric') === '1'; } catch (_) {}

  // Distances: feet and inches by default (Alex's house is measured that way), metres as an option.
  T.dist = (m, short) => {
    if (!fin(m)) return '—';
    if (T.metric) return m < 10 ? `${m.toFixed(2)} m` : `${m.toFixed(1)} m`;
    const inches = m * 39.3701;
    if (inches < 36) return `${Math.round(inches)} in`;
    const ft = inches / 12;
    if (short || ft >= 30) return `${ft.toFixed(1)} ft`;
    const whole = Math.floor(ft), rest = Math.round(inches - whole * 12);
    return rest === 12 ? `${whole + 1} ft` : rest ? `${whole} ft ${rest} in` : `${whole} ft`;
  };
  T.ago = ms => {
    if (!fin(ms) || ms < 0) return '—';
    const s = ms / 1000;
    if (s < 1.5) return 'now';
    if (s < 90) return `${Math.round(s)} s ago`;
    if (s < 5400) return `${Math.round(s / 60)} min ago`;
    return `${Math.round(s / 3600)} h ago`;
  };
  T.nice = s => String(s || '').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());

  // ------------------------------------------------------------------ toast + alert line
  let toastTimer = null;
  T.toast = (text, bad) => {
    const msg = String(text || '');
    const t = $('t-toast');
    if (!msg) { t.hidden = true; return; }
    t.textContent = msg;
    t.className = 't-toast' + (bad ? ' bad' : '');
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 6000 : 3200);
  };
  let flash = null;      // {text, cls, until}: a short-lived message (Stop sent, etc.)
  T.flash = (text, cls, ms) => { flash = { text, cls, until: Date.now() + (ms || 4000) }; renderAlert(); };
  function renderAlert() {
    const a = $('safety-status');
    let text = '', cls = '';
    const now = Date.now();
    if (flash && now < flash.until) { text = flash.text; cls = flash.cls; }
    else if (!T.connected) { text = 'Not connected. Looking for Toto on home Wi-Fi and VPN…'; cls = ''; }
    else if (T.sanctuary) { text = 'Toto’s body is off. You are talking to his mind on Meow Lion, so driving and the live map are unavailable.'; cls = 'info'; }
    else if (T.battery && fin(T.battery.pct) && !T.battery.approx && T.battery.pct <= 12) { text = `Battery very low (${Math.round(T.battery.pct)}%). Send Toto to the dock.`; cls = 'bad'; }
    else if (now - T.receivedAt > 5000) { text = `No update from Toto for ${Math.round((now - T.receivedAt) / 1000)} s. Readings may be old.`; cls = ''; }
    a.textContent = text;
    a.className = 't-alert' + (cls ? ' ' + cls : '');
    a.hidden = !text;
  }

  // ------------------------------------------------------------------ sending commands
  function sendRobotAction(payload) {
    if (!T.connected) { T.toast('Not connected to Toto.', true); return false; }
    const b = bridge();
    if (!b || typeof b.postBrainAction !== 'function') { T.toast('This only works inside the Android app.', true); return false; }
    b.postBrainAction(JSON.stringify(payload));
    return true;
  }
  T.send = sendRobotAction;

  // ------------------------------------------------------------------ screens
  const SCREENS = ['drive', 'map', 'live', 'chat', 'make', 'more'];
  const PANES = { live: ['cameras', 'sensors', 'health', 'house'], more: ['settings', 'moves', 'body', 'life'] };
  // The modules kept from 2.x (workshop, LLM card, moves) ask "which of the old screens is showing".
  function legacyName() {
    const sc = T.screen, sub = T.subs[sc];
    if (sc === 'chat') return 'chat';
    if (sc === 'make') return $('make-classic')?.open ? 'workshop' : 'make';
    if (sc === 'more') return sub === 'life' ? 'home' : sub === 'settings' ? 'operations' : 'controls';
    if (sc === 'live') return 'sensors';
    return sc === 'drive' ? 'controls' : 'map';
  }
  function showScreen(name, sub) {
    if (!SCREENS.includes(name)) name = 'drive';
    if (sub && PANES[name] && PANES[name].includes(sub)) T.subs[name] = sub;
    const changed = name !== T.screen;
    T.screen = name;
    document.body.dataset.screen = name;
    for (const s of SCREENS) $('screen-' + s).hidden = s !== name;
    document.querySelectorAll('.t-nav button[data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === name)));
    for (const sc of Object.keys(PANES)) {
      document.querySelectorAll(`#${sc}-subtabs button[data-sub]`).forEach(b => b.classList.toggle('on', b.dataset.sub === T.subs[sc]));
      document.querySelectorAll(`[data-pane^="${sc}:"]`).forEach(d => { d.hidden = d.dataset.pane !== `${sc}:${T.subs[sc]}`; });
    }
    try { sessionStorage.setItem('toto3-screen', name + ':' + JSON.stringify(T.subs)); } catch (_) {}
    if (changed) { const sc = $('screen-' + name); if (sc.classList.contains('t-scroll')) sc.scrollTop = 0; }
    T.emit('screen', name);
    syncNativeViews();
    // the kept modules (Workshop, LLM card) listen for this to load their data
    const legacy = legacyName();
    window.dispatchEvent(new CustomEvent('toto-screen', { detail: legacy === 'make' ? 'workshop' : legacy }));
    if (name === 'chat' || (name === 'more' && T.subs.more === 'settings')) {
      window.dispatchEvent(new CustomEvent('toto-screen', { detail: 'chat' }));      // loads the LLM settings
      if (name === 'more' && T.connected) bridge()?.refreshOperations?.();
    }
  }
  T.showScreen = showScreen;
  T.camsWanted = { drive: 'front', status: false };
  try { T.camsWanted.drive = localStorage.getItem('toto.drivecam') || 'front'; } catch (_) {}
  function syncNativeViews() {
    const b = bridge();
    if (!b) return;
    const vis = !document.hidden;
    try { b.setMapView?.(vis && T.screen === 'map'); } catch (_) {}
    try { b.setDriveView?.(vis && T.screen === 'drive' && T.camsWanted.drive !== 'off'); } catch (_) {}
    try { b.setSensorView?.(vis && T.screen === 'live' && T.subs.live === 'cameras'); } catch (_) {}
    try { b.setFastSensors?.(vis && (T.screen === 'drive' || T.screen === 'map' || T.screen === 'live')); } catch (_) {}
  }
  T.syncNativeViews = syncNativeViews;
  document.addEventListener('visibilitychange', syncNativeViews);

  // Old screen names still arrive from notifications and from the Workshop module.
  function selectScreen(rawKey) {
    const key = String(rawKey || '').toLowerCase();
    if (key === 'workshop' || key === 'make') showScreen('make');
    else if (key === 'life' || key === 'home') showScreen('more', 'life');
    else if (key === 'chat') showScreen('chat');
    else if (key === 'moves') showScreen('more', 'moves');
    else if (key === 'sensors' || key === 'status' || key === 'live') showScreen('live');
    else if (key === 'operations' || key === 'ops' || key === 'more') showScreen('more', 'settings');
    else if (key === 'map') showScreen('map');
    else showScreen('drive');
  }
  document.querySelectorAll('.t-nav button[data-tab]').forEach(b => b.addEventListener('click', () => showScreen(b.dataset.tab)));
  for (const sc of Object.keys(PANES)) {
    $(sc + '-subtabs').addEventListener('click', e => {
      const b = e.target.closest('button[data-sub]');
      if (b) showScreen(sc, b.dataset.sub);
    });
  }
  $('make-classic')?.addEventListener('toggle', () => { if (T.screen === 'make') showScreen('make'); });

  let latestBrain = null;
  window.TotoUI = {
    el, selectScreen, sendRobotAction,
    setToast: t => T.toast(t),
    isConnected: () => T.connected,
    getLatestBrain: () => latestBrain,
    getActivePrimary: () => legacyName(),
  };
  window.Toto = T;

  // ------------------------------------------------------------------ top bar
  function renderHud() {
    document.body.dataset.connection = T.connected ? 'connected' : 'offline';
    $('conn-dot').classList.toggle('live', T.connected);
    $('conn-pill').textContent = !T.connected ? (T.linkStatus || 'Looking for Toto…')
      : `${T.endpoint || 'Connected'}${fin(T.rttMs) ? ' · ' + Math.round(T.rttMs) + ' ms' : ''}`;

    const bt = $('hud-battery'), fill = $('hud-batt-fill'), txt = $('hud-batt-text');
    const b = T.connected ? T.battery : null;
    bt.classList.remove('low', 'crit');
    if (!b) { txt.textContent = '—'; fill.style.width = '0'; }
    else {
      const pct = fin(b.pct) ? Math.max(0, Math.min(100, b.pct)) : null;
      txt.textContent = (pct !== null && !b.approx) ? `${Math.round(pct)}%` : `${b.v.toFixed(1)} V`;
      fill.style.width = pct === null ? '0' : `calc(${pct}% - 2px)`;
      if (pct !== null && pct <= 12) bt.classList.add('crit'); else if (pct !== null && pct <= 25) bt.classList.add('low');
    }

    const tb = $('tether-btn');
    tb.classList.remove('locked', 'free');
    if (!T.connected || T.sanctuary || !T.hasTether) { tb.textContent = T.sanctuary ? 'Body off' : 'Wheels —'; tb.disabled = true; }
    else {
      tb.disabled = false;
      tb.textContent = T.tethered ? '🔒 Wheels locked' : 'Wheels free';
      tb.classList.add(T.tethered ? 'locked' : 'free');
    }
    const sb = $('stop-btn');
    sb.disabled = !bridge() || T.stopPending;
    renderAlert();
  }

  $('hud-link').addEventListener('click', () => {
    if (bridge()?.openLinkSettings) bridge().openLinkSettings(); else showScreen('more');
  });
  $('hud-battery').addEventListener('click', () => showScreen('live', 'health'));
  $('tether-btn').addEventListener('click', () => {
    if (!T.connected || !T.hasTether) return;
    const lock = !T.tethered;
    if (sendRobotAction({ action: 'set_tether', tethered: lock, reason: 'android_app_toggle' })) {
      T.toast(lock ? 'Locking the wheels…' : 'Unlocking the wheels…');
    }
  });
  $('stop-btn').addEventListener('click', () => {
    T.emit('stop');                       // the drive pad lets go at once
    const b = bridge();
    if (!b?.requestStop) return;
    T.stopPending = true;
    $('stop-btn').classList.add('sent');
    T.flash('Sending Stop…', '', 9000);
    renderHud();
    b.requestStop();
  });
  window.__onTotoStop = accepted => {
    T.stopPending = false;
    $('stop-btn').classList.remove('sent');
    T.flash(accepted ? 'Toto confirmed Stop.' : 'Stop was NOT confirmed. Check the connection and press it again.', accepted ? 'ok' : 'bad', accepted ? 3500 : 8000);
    renderHud();
  };

  // ------------------------------------------------------------------ taking in updates
  function setConnected(on) {
    const was = T.connected;
    T.connected = on;
    if (!on) {
      latestBrain = null; T.brain = null; T.sensors = null; T.sanctuary = false;
      T.hasTether = false; T.battery = null; T.roomba = null; T.pose = null; T.scan = null; T.path = []; T.dock = null;
      T.images = {}; T.rttMs = null;
    }
    document.querySelectorAll('[data-dashboard]').forEach(b => { b.disabled = !on; });
    $('open-build-model').disabled = !on || !bridge();
    $('ops-refresh').disabled = !on;
    if (was !== on) { $('build-model-status').textContent = on ? '' : 'Connect to Toto to open the build model.'; T.emit('connection', on); }
    renderHud();
  }

  function battery(obj) {
    if (!obj || typeof obj.voltage_v !== 'number' || !fin(obj.voltage_v)) return null;
    const pct = fin(obj.percent) ? Math.max(0, Math.min(100, obj.percent)) : null;
    return { v: obj.voltage_v, pct, approx: false, charging: obj.charging === true };
  }

  function ingestSensors(s) {
    if (!s || typeof s !== 'object') return;
    T.sensors = s;
    const scan = s.scan;
    if (scan && Array.isArray(scan.ranges) && (scan.age_s === undefined || scan.age_s < 3)) { T.scan = scan; T.scanAt = Date.now(); }
    else if (!scan || scan.age_s >= 3) { if (Date.now() - T.scanAt > 4000) T.scan = null; }
  }

  function ingestBrain(brain) {
    latestBrain = brain; T.brain = brain;
    T.sanctuary = brain.host_mode === 'meow_lion_sanctuary';
    if (brain.tether && typeof brain.tether.tethered === 'boolean') { T.hasTether = true; T.tethered = !!brain.tether.tethered; }
    else T.hasTether = false;
    T.battery = battery(brain.battery);
    if (T.battery && T.battery.pct === null) {      // no percent from Toto: rough guess from voltage, marked as such
      T.battery.pct = Math.max(0, Math.min(100, ((T.battery.v - 21.5) / 7.9) * 100)); T.battery.approx = true;
    }
    T.roomba = battery(brain.roomba_battery);
    const hm = brain.house_map || {};
    T.places = hm.places && typeof hm.places === 'object' ? hm.places : {};
    T.dock = hm.dock_pose || null;
    T.path = Array.isArray(hm.last_planned_path) ? hm.last_planned_path : [];
    const p = hm.pose;
    if (p && fin(p.x_m) && fin(p.y_m)) {
      // heading: scan-matched value when Toto gives one, else his odometry heading.  Read fresh every update.
      const yawDeg = fin(p.slam_yaw_deg) ? p.slam_yaw_deg : fin(p.yaw_deg) ? p.yaw_deg : null;
      const yaw = yawDeg !== null ? yawDeg * Math.PI / 180 : fin(p.yaw_rad) ? p.yaw_rad : (T.pose ? T.pose.yaw : 0);
      T.pose = { x: p.x_m, y: p.y_m, yaw, source: 'map' };
      T.poseAt = Date.now();
    } else {
      const o = T.sensors?.odometry_preview?.result;
      if (o && fin(o.x_m) && fin(o.y_m)) { T.pose = { x: o.x_m, y: o.y_m, yaw: fin(o.yaw_rad) ? o.yaw_rad : 0, source: 'odometry' }; T.poseAt = Date.now(); }
      else T.pose = null;
    }
  }

  function setImage(kind, b64) {
    if (!b64) return;
    const img = new Image();
    img.onload = () => { if (!T.connected) return; T.images[kind] = { img, at: Date.now() }; T.emit('image', kind); if (kind === 'depth') window.__onTotoDepthFrame?.(img); };
    img.src = 'data:image/jpeg;base64,' + b64;
  }
  window.__onTotoImage = setImage;

  window.__onTotoLiveUpdate = bundle => {
    if (!bundle) return;
    if (bundle.connected && bundle.brain) {
      T.receivedAt = Date.now();
      T.endpoint = bundle.endpoint || 'Toto';
      if (fin(bundle.rtt_ms)) T.rttMs = bundle.rtt_ms;
      if (bundle.state) ingestSensors(bundle.state);
      ingestBrain(bundle.brain);
      if (!T.connected) setConnected(true);
      renderHud();
      renderToto(bundle.brain);
      if (bundle.slam_map) T.emit('map', bundle.slam_map);
      T.emit('update', bundle);
    } else if (bundle.connected === false) {
      if (T.connected) T.flash('Lost the connection to Toto.', 'bad', 4000);
      setConnected(false);
      T.emit('update', bundle);
    }
    for (const k of ['phone', 'rear', 'rgb', 'depth']) if (bundle[k + '_b64']) setImage(k, bundle[k + '_b64']);
  };
  // Sensor readings between full updates (lidar, ToF, IMU): quicker, so the radar and the map stay live.
  window.__onTotoFast = obj => {
    if (!obj || !T.connected) return;
    T.fastAt = Date.now();
    if (fin(obj.rtt_ms)) T.rttMs = obj.rtt_ms;
    ingestSensors(obj.state);
    T.emit('fast');
  };
  // what the Android side is doing about the connection (probing, wrong password…), shown while offline
  window.__onTotoLinkStatus = text => { T.linkStatus = String(text || '').replace(/^[^\w(]+/, '').slice(0, 80); if (!T.connected) renderHud(); };
  window.__onTotoSlamMap = raw => { if (raw) T.emit('map', raw); };

  // ------------------------------------------------------------------ replies to commands
  window.__onTotoActionReply = res => {
    if (!res || res.ok === false || res.error) { T.toast(res?.error || 'Toto could not do that.', true); T.emit('reply', res || { ok: false }); return; }
    const act = res.action || '';
    const m = v => T.dist(Number(v));
    let msg = '';
    if (act === 'pin_place') msg = `Saved “${res.place?.label || 'place'}”.`;
    else if (act === 'rename_place') msg = `Renamed “${res.old_name}” to “${res.new_name}”.`;
    else if (act === 'move_place') msg = `Moved “${res.name}”.`;
    else if (act === 'delete_place') msg = `Deleted “${res.deleted}”.`;
    else if (act === 'clean_map') msg = `Map cleaned (${res.stats?.removed_specks ?? 0} specks removed).`;
    else if (act === 'scan_now') msg = 'Lidar scan added to the map.';
    else if (act === 'reset_map') msg = res.clear_places ? 'Map and places cleared (Toto kept a backup).' : 'Map walls cleared, places kept (Toto kept a backup).';
    else if (act === 'set_tether') msg = res.tethered === true || res.tether?.tethered === true ? 'Wheels locked.' : 'Wheels unlocked.';
    else if (act === 'plan_goal') msg = 'Toto is planning the trip.';
    else if (act === 'game_reaction') msg = '';
    else if (act.startsWith('location_')) msg = act === 'location_list' ? '' : res.message || 'Done.';
    else if (act.startsWith('camera_')) msg = '';      // the House cameras screen shows these itself
    else if (act.startsWith('house3d_')) msg = res.message || '';
    else if (act === 'voice_command' && res.message) msg = String(res.message);      // Toto's own words for Come here / Follow me (3.3.2)
    else if (act === 'set_neck_servos') msg = '';      // the arm card says it itself (3.3.2)
    else msg = res.move ? `Doing: ${String(res.move).replace(/_/g, ' ')}` : 'Toto got it.';
    void m;
    if (msg) T.toast(msg);
    if (['clean_map', 'scan_now', 'reset_map', 'location_new', 'location_switch', 'location_delete'].includes(act)) {
      bridge()?.refreshSlamMap?.();
      setTimeout(() => bridge()?.refreshSlamMap?.(), 1300);
      setTimeout(() => bridge()?.refreshSlamMap?.(), 3000);
    }
    if (res.brain && T.connected) { ingestBrain(res.brain); renderHud(); renderToto(res.brain); T.emit('update', { connected: true, brain: res.brain }); }
    T.emit('reply', res);
  };
  window.__onTotoOpsStatus = msg => { $('ops-status').textContent = msg; T.toast(msg); };
  window.__onTotoModelStatus = msg => { $('build-model-status').textContent = msg; };
  window.__onTotoOperations = report => {
    T.ops = report || null;
    const ctrl = report?.manual;
    $('ops-drive').textContent = ctrl?.physical_output_enabled === false ? 'Wheel output locked'
      : ctrl?.physical_output_enabled === true ? 'Wheel output enabled' : 'Unknown';
    const voice = report?.voice;
    $('ops-voice').textContent = voice?.ready === true ? (voice.provider === 'lion' ? 'Lion voice ready' : 'Voice ready')
      : voice?.ready === false ? 'Voice unavailable' : 'Unknown';
    T.emit('ops', report);
  };

  // ------------------------------------------------------------------ Toto screen: mind, soul, chat
  function formatAgo(ts) {
    if (!fin(ts)) return '';
    return T.ago(Date.now() - ts * 1000);
  }
  T.formatAgo = formatAgo;
  function renderToto(brain) {
    renderSoul(brain);
    const label = v => v ? `${v.v.toFixed(2)} V${fin(v.pct) && !v.approx ? ' · ' + Math.round(v.pct) + '%' : ''}` : 'Unavailable';
    $('ops-main-battery').textContent = label(T.battery);
    $('ops-base-battery').textContent = label(T.roomba);
    $('ops-face').textContent = typeof brain.eye?.state === 'string' ? brain.eye.state : 'Automatic';
    $('more-endpoint').textContent = T.endpoint || '—';
    $('more-rtt').textContent = fin(T.rttMs) ? `${Math.round(T.rttMs)} ms` : '—';
    $('more-mode').textContent = T.sanctuary ? 'Meow Lion (body off)' : 'Toto’s body (Jetson)';
  }

  function renderSoul(brain) {
    const mom = brain.emotional_momentum, qk = brain.personal_quirks, dj = brain.daily_journal;
    if (mom && typeof mom === 'object') {
      const lbl = String(mom.mood_label || 'steady');
      const badge = $('soul-mood-badge'); if (badge) badge.textContent = lbl.charAt(0).toUpperCase() + lbl.slice(1);
      const sum = $('soul-momentum-summary'); if (sum) sum.textContent = mom.summary || 'Steady and curious.';
      const wp = $('soul-whisper-pill');
      if (wp) { wp.hidden = !mom.whisper_mode; if (mom.whisper_mode) wp.textContent = `🤫 Whisper${mom.whisper_reason ? ' · ' + mom.whisper_reason : ''}`; }
      const val = fin(mom.valence) ? Math.round(Math.max(0, Math.min(1, (mom.valence + 1) * 0.5)) * 100) : null;
      const aro = fin(mom.arousal) ? Math.round(Math.max(0, Math.min(1, mom.arousal)) * 100) : null;
      const set = (t, b, v, d) => { if ($(t)) $(t).textContent = v === null ? '—' : `${v}%`; if ($(b)) $(b).style.width = `${v ?? d}%`; };
      set('soul-val-txt', 'soul-val-bar', val, 50); set('soul-aro-txt', 'soul-aro-bar', aro, 15);
    }
    const qp = $('soul-quirks-pills');
    if (qp && qk && typeof qk === 'object') {
      const pills = [];
      const top = o => (o && typeof o === 'object') ? Object.entries(o).sort((a, b) => Number(b[1]) - Number(a[1])) : [];
      const rooms = top(qk.rooms), tempos = top(qk.tempos);
      if (rooms.length) pills.push(el('span', { className: 'mini-pill live-ok', text: `🏠 Fav spot: ${rooms[0][0].replace(/_/g, ' ')}` }));
      if (tempos.length) pills.push(el('span', { className: 'mini-pill music-on', text: `🎵 Fav tempo: ${tempos[0][0]}` }));
      for (const [nm, cnt] of top(qk.objects).filter(([, c]) => Number(c) >= 2).slice(0, 2)) pills.push(el('span', { className: 'mini-pill', text: `👀 ${nm} (${cnt}×)` }));
      if (pills.length) qp.replaceChildren(...pills);
    }
    const jl = $('soul-journal-list');
    const jItems = Array.isArray(dj?.items) ? dj.items.slice(-5).reverse() : [];
    if (jl && jItems.length) jl.replaceChildren(...jItems.map(it => el('div', { text: `• ${it.text || ''}${it.ts ? ' (' + formatAgo(it.ts) + ')' : ''}` })));
  }

  $('btn-soul-ask-day')?.addEventListener('click', () => { showScreen('chat'); window.TotoUI.sendChat?.('Hey Toto, how has your day been and how are you feeling right now?'); });
  // ------------------------------------------------------------------ body controls + misc buttons
  document.querySelectorAll('[data-motif]').forEach(b => b.addEventListener('click', () => sendRobotAction({ action: 'play_motif', motif: b.dataset.motif })));
  document.querySelectorAll('[data-gesture]').forEach(b => b.addEventListener('click', () => sendRobotAction({ action: 'gesture', gesture: b.dataset.gesture })));
  const neckSlider = $('neck-slider'), neckVal = $('neck-val');
  if (neckSlider) {
    neckSlider.addEventListener('input', () => { neckVal.textContent = `${Number(neckSlider.value).toFixed(1)}°`; });
    neckSlider.addEventListener('change', () => sendRobotAction({ action: 'neck_tilt', deg: Number(neckSlider.value), eye: 'curious' }));
  }
  document.querySelectorAll('[data-tilt]').forEach(b => b.addEventListener('click', () => {
    const d = Number(b.dataset.tilt);
    if (neckSlider) { neckSlider.value = String(d); neckVal.textContent = `${d.toFixed(1)}°`; }
    sendRobotAction({ action: 'neck_tilt', deg: d, eye: 'curious' });
  }));
  document.querySelectorAll('[data-v14-gaze]').forEach(b => b.addEventListener('click', () => {
    const v = b.dataset.v14Gaze;
    if (v === 'neutral') sendRobotAction({ action: 'v14_control', preset: 'live_neutral', move_time_ms: 450 });
    else sendRobotAction({ action: 'v14_control', tilt_deg: Number(v), move_time_ms: 450 });
  }));
  T.on('update', () => {
    const td = T.brain?.self_check?.subsystems?.kinect_motor?.tilt_deg;
    if (neckSlider && fin(td) && document.activeElement !== neckSlider) { neckSlider.value = String(td); neckVal.textContent = `${td.toFixed(1)}°`; }
  });
  $('btn-goodnight-patrol')?.addEventListener('click', () => { if (sendRobotAction({ action: 'goodnight_patrol' })) T.toast('Starting the quiet goodnight patrol…'); });
  $('btn-scene')?.addEventListener('click', () => sendRobotAction({ action: 'describe_scene' }));
  $('btn-diag')?.addEventListener('click', () => { if (sendRobotAction({ action: 'self_check' })) T.toast('Running the 8-system check…'); });
  $('btn-check-bowls-now')?.addEventListener('click', () => sendRobotAction({ action: 'voice_command', text: 'Toto check the cat bowls' }));
  $('btn-ask-cats-doing')?.addEventListener('click', () => sendRobotAction({ action: 'voice_command', text: 'Toto what are the cats doing' }));
  $('btn-cats')?.addEventListener('click', () => {
    const c = Array.isArray(T.brain?.cat_sightings) ? T.brain.cat_sightings.at(-1) : null;
    if (!c) { T.toast('No recent cat sightings.'); return; }
    T.toast(`Last saw ${c.cat_name || c.color_name || 'a cat'}${fin(c.dist_m) ? ' ' + T.dist(c.dist_m) + ' away' : ''}.`);
  });
  $('open-build-model').addEventListener('click', () => bridge()?.openBuildModel?.());
  $('ops-refresh').addEventListener('click', () => bridge()?.refreshOperations?.());
  document.querySelectorAll('[data-ops]').forEach(b => b.addEventListener('click', () => bridge()?.openOperation?.(b.dataset.ops)));
  $('more-link-settings').addEventListener('click', () => { if (bridge()?.openLinkSettings) bridge().openLinkSettings(); else T.toast('Only in the Android app.'); });
  $('more-full-web').addEventListener('click', () => { if (bridge()?.openFullWeb) bridge().openFullWeb(); else T.toast('Only in the Android app.'); });

  // ------------------------------------------------------------------ start
  setInterval(() => {
    if (T.connected && Date.now() - T.receivedAt > 15000) { setConnected(false); T.emit('update', { connected: false }); }
    renderAlert();
  }, 1000);
  setConnected(false);
  let saved = 'drive';
  try { saved = sessionStorage.getItem('toto3-screen') || saved; } catch (_) {}
  const cut = saved.indexOf(':'), scr = cut < 0 ? saved : saved.slice(0, cut);
  try { if (cut > 0) Object.assign(T.subs, JSON.parse(saved.slice(cut + 1))); } catch (_) {}
  // other scripts attach after this one; show the first screen once they have
  setTimeout(() => showScreen(scr), 0);
})();
