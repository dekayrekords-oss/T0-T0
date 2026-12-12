// Toto Remote 3.0: the Drive screen.
// Hold the pad and drag: Toto drives that way.  Let go and he stops.  The app keeps saying "still holding"
// about 8 times a second, and Toto stops on his own a second after the last one, so a dropped
// connection or a closed app cannot leave him driving.
(() => {
  'use strict';
  const T = window.Toto, ME = window.TotoMapEngine;
  if (!T) return;
  const { $ } = T;
  const fin = Number.isFinite;
  const stick = $('stick'), knob = $('stick-knob'), badge = $('dpad-state-badge'), status = $('dpad-status');
  const DIRS = ['right', 'forward_right', 'forward', 'forward_left', 'left', 'reverse_left', 'reverse', 'reverse_right'];
  const WORDS = { forward: 'Forward', reverse: 'Backing up', left: 'Turning left', right: 'Turning right',
    forward_left: 'Forward left', forward_right: 'Forward right', reverse_left: 'Back left', reverse_right: 'Back right' };

  let speed = 'normal';
  try { const s = localStorage.getItem('toto.drivespeed'); if (['slow', 'normal', 'fast'].includes(s)) speed = s; } catch (_) {}
  let dir = null, timer = null, pointer = null, source = null;

  // The one line under the pad.  A message set by a press stays for a few seconds; after that the line goes back to
  // what matters most right now (3.3.2: why Toto is not moving, or what he is doing), see hintNow() further down.
  const HINT = 'Hold the pad and drag to drive. Let go to stop.';
  let hintUntil = 0;
  function say(text, cls, ms) {
    status.textContent = text;
    status.className = 't-hint' + (cls ? ' ' + cls : '');
    hintUntil = Date.now() + (ms === undefined ? 4000 : ms);
  }

  function canDrive() {
    if (!T.connected) return 'Not connected to Toto.';
    if (T.sanctuary) return 'Toto’s body is off.';
    if (T.hasTether && T.tethered) return 'The wheels are locked. Unlock them first.';
    return '';
  }

  // ------------------------------------------------------------------ 3.3.2: Come here, Follow me
  // The app only ASKS.  It sends the same words Toto understands by voice, so his own listener decides and his own
  // guards (wheel lock, battery, cats, bumpers) stay in charge.  What he is doing comes back from Toto himself in
  // brain.app_link (follow_status, listener, power) once his side has it; until then the app only remembers what it
  // asked for.  Stop is always the red STOP: one way to stop him, the confirmed one.
  const comeBtn = $('drive-come'), followBtn = $('drive-follow');
  const ASK = {
    come: { text: 'Toto, come here', intent: 'come_over', holdMs: 40000, sent: 'Asking Toto to come to you…' },
    follow: { text: 'Toto, follow me', intent: 'follow_me', holdMs: 600000, sent: 'Asking Toto to follow you…' },
  };
  let asked = null;       // {kind, at, until}: what this app asked for and Toto accepted
  let pending = null;     // {kind, at}: a press whose answer has not come back yet
  let stoppedAt = 0;      // when Stop was last pressed here: his "following" is not believed for a moment after it
  let shownMode = 'idle';

  const link = () => { const l = T.brain?.app_link; return l && typeof l === 'object' ? l : null; };
  // Toto's own word on what he is doing.  Old news (over 10 s by his own clock) is not shown.
  function followStatus() {
    const fs = link()?.follow_status;
    if (!fs || typeof fs !== 'object' || (fin(fs.age_s) && fs.age_s > 10)) return null;
    return fs;
  }
  function mode() {
    if (!T.connected || T.sanctuary) return 'idle';
    const now = Date.now(), fs = followStatus();
    const mine = asked && now < asked.until ? (asked.kind === 'follow' ? 'following' : 'coming') : 'idle';
    if (!fs) return mine;
    const m = String(fs.mode || 'idle');
    if (m === 'following' || m === 'coming') return now - stoppedAt < 3000 ? 'idle' : m;
    return asked && now - asked.at < 4000 ? mine : 'idle';     // just asked: give his status a moment to catch up
  }
  function idleBadge() {
    if (dir) return;
    const m = mode();
    badge.textContent = m === 'following' ? 'Following you' : m === 'coming' ? 'Coming to you' : 'Stopped';
    badge.className = m === 'idle' ? 't-tag' : 't-tag ok';
  }

  const lockWords = () => (/24v|charg/i.test(String(T.brain?.tether?.reason || ''))
    ? 'His battery is charging: wheels stay locked.' : 'Wheels are locked. Unlock them to drive.');
  function tooLow() {
    const pw = link()?.power, b = T.brain?.battery;
    if (pw && pw.movement_inhibited === true) return true;
    return !!(b && b.valid !== false && fin(b.voltage_v) && fin(b.movement_inhibit_v) && b.voltage_v <= b.movement_inhibit_v);
  }
  // Why a Come here / Follow me cannot work right now, in plain words.  '' = nothing the app knows against it.
  // Only what the app already knows for sure is checked here; every other rule (dock with a low base battery,
  // cats, bumpers) is Toto's own to apply, and his answer comes back in words.
  function cannotGo() {
    if (!T.connected) return 'Not connected to Toto.';
    if (T.sanctuary) return 'Toto’s body is off.';
    if (T.hasTether && T.tethered) return lockWords();
    if (tooLow()) return 'His battery is too low to drive.';
    // Without the app link on Toto a press would run inside his dashboard, where a spoken "stop" cannot end it.
    if (!link()) return 'Not set up on Toto yet. Say it to him instead.';
    return '';
  }
  // Toto's own short reason codes, in words.  '' = nothing worth a line.
  const WHY = {
    m18_soft_stop_reached: 'His battery is too low to drive.', battery_low: 'His battery is too low to drive.',
    movement_inhibited: 'His battery is too low to drive.', low_battery: 'His battery is too low to drive.',
    tethered: 'Wheels are locked. Unlock them to drive.', tethered_no_motion: 'Wheels are locked. Unlock them to drive.',
    '24v_battery_charging': 'His battery is charging: wheels stay locked.',
    on_charger: 'On the dock with a low base battery: he stays.', docked_critical_roomba_battery: 'On the dock with a low base battery: he stays.',
    lost_you: 'He lost sight of you. Stand in front of him.', lost_person: 'He lost sight of you. Stand in front of him.',
    no_person: 'He does not see anyone. Stand in front of him.', cannot_see_you: 'He does not see anyone. Stand in front of him.',
    obstacle: 'Something is in his way.', blocked: 'Something is in his way.', no_motion: 'He tried to move but got nowhere.',
    cat_close: 'A cat is close, so he is waiting.', front_bumper_pressed: 'His front bumper is pressed.',
    roomba_thermal_lockout: 'His base is too warm and is resting.', roomba_rail_or_thermal_lockout: 'His base is too warm and is resting.',
    timeout: 'He stopped following after ten minutes.',
    quiet: 'Quiet mode: say “Toto, unmute” so he listens.', stopped: '', preempted: '', arrived: '', none: '', ok: '',
    // 3.3.3: the reasons his fast follow gives (2 December 2026)
    close_enough: 'You are close, so he stays where he is.', checking_the_way: 'He is checking the way first.',
    looking_for_you: 'He is looking for you.', no_distance: 'He sees you but cannot tell how far away you are.',
  };
  // Reasons that are part of following as it should go: a plain line, not a warning.
  const CALM = new Set(['close_enough', 'checking_the_way', 'looking_for_you']);
  function whyWords(code) {
    const c = String(code || '').trim();
    if (!c || c === 'null') return '';
    const key = c.toLowerCase();
    if (Object.prototype.hasOwnProperty.call(WHY, key)) return WHY[key];
    return `He is not moving: ${c.replace(/_/g, ' ').slice(0, 24)}.`;
  }
  // The line under the pad when no press has just put a message there: the most important thing first.
  function hintNow() {
    if (!T.connected) return ['Not connected to Toto.', ''];
    if (T.sanctuary) return ['Toto’s body is off.', ''];
    if (dir) return ['Driving while you hold. Let go to stop.', ''];
    if (T.hasTether && T.tethered) return [lockWords(), 'warn'];
    if (tooLow()) return ['His battery is too low to drive.', 'warn'];
    const m = mode(), fs = followStatus(), l = link();
    if (fs) {
      const recent = !fin(fs.since_age_s) || fs.since_age_s <= 20;
      const w = (m !== 'idle' || recent) ? whyWords(fs.why_not_moving) : '';
      if (w) return [w, CALM.has(String(fs.why_not_moving || '').trim().toLowerCase()) ? '' : 'warn'];
    }
    if (m !== 'idle') {
      const vl = T.brain?.vision_live;
      if (vl && typeof vl === 'object') {
        const front = (Array.isArray(vl.people) ? vl.people.length : 0) + (Array.isArray(vl.faces) ? vl.faces.length : 0);
        const rv = vl.rear_vision || {};
        if (!front && rv.fresh && Array.isArray(rv.people) && rv.people.length) return ['You are behind him. Step in front of him.', 'warn'];
        if (!front) return ['He does not see anyone. Stand in front of him.', 'warn'];
      }
      const d = fs && fs.target && fin(fs.target.dist_m) ? `, ${T.dist(fs.target.dist_m, true)} away` : '';
      return [m === 'following' ? `Following you${d}. Stop ends it.` : `Coming to you${d}. STOP halts him.`, 'ok'];
    }
    if (l && l.listener && l.listener.quiet === true) return ['Quiet mode: say “Toto, unmute” so he listens.', 'warn'];
    const heard = l && l.listener && fin(l.listener.last_heard_age_s) && l.listener.last_heard_age_s <= 6 ? String(l.listener.last_heard || '').trim() : '';
    if (heard) return [`He heard: “${heard.length > 34 ? heard.slice(0, 33) + '…' : heard}”`, ''];
    return [HINT, ''];
  }
  function renderHint() {
    if (Date.now() < hintUntil) return;
    const [text, cls] = hintNow(), cn = 't-hint' + (cls ? ' ' + cls : '');
    if (status.textContent !== text) status.textContent = text;      // unchanged words are not announced again
    if (status.className !== cn) status.className = cn;
  }
  function renderFollow() {
    const now = Date.now();
    if (asked && now >= asked.until) asked = null;
    const fs = followStatus();
    if (asked && fs && !/^(following|coming)$/.test(String(fs.mode || 'idle')) && now - asked.at >= 4000) asked = null;   // he says he is done
    if (pending && now - pending.at > 9000) pending = null;
    const m = mode(), off = !T.connected || T.sanctuary, following = m === 'following', coming = m === 'coming';
    // The button carries a long and a short label (narrow side columns show the short one, see app3.css).
    const more = followBtn.querySelector('.t-more'), less = followBtn.querySelector('.t-less');
    const long = following ? 'Stop' : 'Follow me', short = following ? 'Stop' : 'Follow';
    if (more && more.textContent !== long) more.textContent = long;
    if (less && less.textContent !== short) less.textContent = short;
    followBtn.setAttribute('aria-label', following ? 'Stop following' : 'Follow me');
    followBtn.setAttribute('aria-pressed', following ? 'true' : 'false');
    followBtn.classList.toggle('on', following);
    followBtn.disabled = off || (!following && !!pending);
    comeBtn.classList.toggle('on', coming);
    comeBtn.disabled = off || !!pending;
    if (m !== shownMode) { shownMode = m; idleBadge(); }
  }
  function ask(kind) {
    const a = ASK[kind], why = cannotGo();
    if (why) { say(why, 'warn', 6000); T.toast(why, true); return; }
    if (dir) stop(true);                                   // a hand on the pad lets go first
    if (!T.send({ action: 'voice_command', text: a.text, intent: a.intent, source: 'remote_app' })) return;
    pending = { kind, at: Date.now() };
    say(a.sent, '', 9000);
    renderFollow();
  }
  comeBtn.addEventListener('click', () => ask('come'));
  followBtn.addEventListener('click', () => {
    if (mode() !== 'following') { ask('follow'); return; }
    const sb = $('stop-btn');
    if (sb.disabled) { T.emit('stop'); return; }           // a Stop is already on its way
    sb.click();                                            // the same confirmed Stop as the red button
  });
  // The answer to a press.  Replies carry no number, so the next voice_command answer (or bare error) is taken as ours.
  T.on('reply', res => {
    if (!pending) return;
    const failed = !res || res.ok === false || !!res.error;
    if (!(res && res.action === 'voice_command') && !(failed && !(res && res.action))) return;
    const p = pending, a = ASK[p.kind];
    pending = null;
    if (failed) {
      asked = null;
      const e = String(res?.error || '');
      let words = e || 'Toto could not do that.';
      // An error that is not Toto's own answer to these words means his side cannot take them from the app yet.
      if (!(res && (res.blocked || res.action === 'voice_command')) && !/could not send|check the connection/i.test(e)) {
        words = 'Not taken from the app. Say it to him instead.';
        T.toast(`Toto did not take that from the app. Say “${a.text}” to him instead.`, true);
      }
      say(words, 'bad', 9000);
    } else {
      asked = { kind: p.kind, at: Date.now(), until: Date.now() + a.holdMs };
      const sure = res.dispatched === 'listener';
      say(sure ? (p.kind === 'follow' ? 'Following you. Stop ends it.' : 'Coming to you. STOP halts him.') : 'Sent. If he stays put, say it to him.', sure ? 'ok' : '', 5000);
    }
    renderFollow();
  });
  setInterval(() => { if (T.screen === 'drive' && !document.hidden) { renderFollow(); renderHint(); } }, 1000);

  function show(d) {
    stick.classList.toggle('live', !!d);
    document.querySelectorAll('.t-stick-arrows i').forEach(i => i.classList.toggle('on', i.dataset.a === d));
    if (!d) { knob.style.transform = 'translate(-50%, -50%)'; }
  }
  function send(d) { try { T.bridge()?.sendManualDrive?.(d, speed); } catch (_) {} }
  function start(d, from) {
    if (d === dir) return;
    dir = d; source = from;
    show(d);
    badge.textContent = `${WORDS[d] || d} · ${speed}`; badge.className = 't-tag ok';
    send(d);
    if (!timer) timer = setInterval(() => {
      if (!dir || canDrive()) { stop(true); return; }
      send(dir);
    }, 130);
  }
  // Always tells Toto to stop, even when the app thinks nothing is moving: a second Stop is harmless.
  function stop(tell) {
    const was = dir;
    dir = null; pointer = null; source = null;
    if (timer) { clearInterval(timer); timer = null; }
    show(null);
    if (was || tell) idleBadge();
    if (tell && (was || T.connected)) send('stop');
  }
  T.driveStop = stop;

  function fromPoint(e) {
    const r = stick.getBoundingClientRect();
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2, R = r.width / 2;
    let dx = e.clientX - cx, dy = e.clientY - cy;
    const m = Math.hypot(dx, dy), lim = R * 0.62;
    if (m > lim) { dx *= lim / m; dy *= lim / m; }
    knob.style.transform = `translate(calc(-50% + ${dx.toFixed(1)}px), calc(-50% + ${dy.toFixed(1)}px))`;
    if (m < R * 0.22) return null;                       // dead zone in the middle
    const ang = Math.atan2(-dy, dx);                     // 0 = right, counter-clockwise
    return DIRS[((Math.round(ang / (Math.PI / 4)) % 8) + 8) % 8];
  }
  stick.addEventListener('contextmenu', e => e.preventDefault());
  stick.addEventListener('touchstart', e => { if (!e.target.closest('button')) e.preventDefault(); }, { passive: false });
  stick.addEventListener('pointerdown', e => {
    if (e.target.closest('button')) return;
    e.preventDefault();
    const why = canDrive();
    if (why) { say(why, 'warn'); T.toast(why, true); stick.classList.add('blocked'); setTimeout(() => stick.classList.remove('blocked'), 500); return; }
    pointer = e.pointerId;
    try { stick.setPointerCapture(e.pointerId); } catch (_) {}
    const d = fromPoint(e);
    if (d) start(d, 'touch');
    say('Driving while you hold. Let go to stop.', '', 0);
  });
  stick.addEventListener('pointermove', e => {
    if (pointer === null || e.pointerId !== pointer) return;
    const d = fromPoint(e);
    if (d) start(d, 'touch');
    else if (dir) { stop(true); pointer = e.pointerId; }   // back in the middle: stop but keep holding
  });
  const release = e => {
    if (pointer === null || e.pointerId !== pointer) return;
    stop(true);
    say('Stopped. Hold the pad and drag to drive.', '', 2500);
  };
  stick.addEventListener('pointerup', release);
  stick.addEventListener('pointercancel', release);
  stick.addEventListener('lostpointercapture', release);

  // Keyboard (a tablet keyboard or the desktop preview): arrows or WASD while held.
  const KEYS = { ArrowUp: 'forward', ArrowDown: 'reverse', ArrowLeft: 'left', ArrowRight: 'right', w: 'forward', s: 'reverse', a: 'left', d: 'right' };
  let heldKey = null;
  window.addEventListener('keydown', e => {
    if (T.screen !== 'drive' || e.repeat || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '')) return;
    if (e.key === ' ') { e.preventDefault(); stop(true); return; }
    const d = KEYS[e.key];
    if (!d) return;
    e.preventDefault();
    const why = canDrive();
    if (why) { say(why, 'warn'); return; }
    heldKey = e.key; start(d, 'keys');
  });
  window.addEventListener('keyup', e => { if (e.key === heldKey) { heldKey = null; stop(true); } });

  // Everything that must make him stop.
  T.on('stop', () => {                                                 // the STOP button sends its own stop
    asked = null; pending = null; stoppedAt = Date.now();
    stop(false); idleBadge(); renderFollow();
    hintUntil = 0; renderHint();
  });
  T.on('screen', name => { if (name !== 'drive' && dir) stop(true); renderAll(); });
  T.on('connection', on => { if (!on) { asked = null; pending = null; stop(false); } renderAll(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(true); });
  window.addEventListener('blur', () => { if (dir) stop(true); });
  window.addEventListener('pagehide', () => stop(true));

  window.__onTotoManualDrive = res => {
    if (!res) return;
    if (res.ok === false) {
      stop(false);
      badge.textContent = 'Blocked'; badge.className = 't-tag bad';
      say(res.error || 'Toto refused to drive.', 'bad', 6000);
      return;
    }
    const d = String(res.direction || 'stop');
    if (d === 'stop' && !dir) idleBadge();
  };
  // A paired game controller is read by the Android side, which also sends the drive commands itself.
  // This only shows what it is doing.
  window.__onTotoGamepad = g => {
    if (!g || source === 'touch' || source === 'keys') return;
    const d = String(g.dir || 'stop');
    if (d === 'stop') { if (source === 'pad') { dir = null; source = null; show(null); idleBadge(); } return; }
    dir = d; source = 'pad'; show(d);
    badge.textContent = `${WORDS[d] || d} · controller`; badge.className = 't-tag ok';
  };

  // ------------------------------------------------------------------ speed, buttons
  function syncSpeed() { document.querySelectorAll('[data-drive-speed]').forEach(b => b.classList.toggle('on', b.dataset.driveSpeed === speed)); }
  document.querySelectorAll('[data-drive-speed]').forEach(b => b.addEventListener('click', () => {
    speed = b.dataset.driveSpeed || 'normal';
    try { localStorage.setItem('toto.drivespeed', speed); } catch (_) {}
    syncSpeed();
    if (dir) badge.textContent = `${WORDS[dir] || dir} · ${speed}`;
  }));
  syncSpeed();
  $('stick-unlock').addEventListener('click', () => {
    if (T.send({ action: 'set_tether', tethered: false, reason: 'android_app_toggle' })) T.toast('Unlocking the wheels…');
  });
  $('drive-go-dock').addEventListener('click', () => {
    if (!T.connected) { T.toast('Not connected to Toto.', true); return; }
    if (T.send({ action: 'plan_goal', target: 'dock' })) T.toast(T.hasTether && T.tethered ? 'Wheels are locked: Toto will only plan the way to the dock.' : 'Sending Toto to his dock. STOP halts him.');
  });

  // ------------------------------------------------------------------ camera
  const camBox = $('drive-cam-box');
  function setCam(mode) {
    T.camsWanted.drive = mode;
    try { localStorage.setItem('toto.drivecam', mode); } catch (_) {}
    camBox.dataset.cam = mode;
    document.querySelectorAll('[data-cam]').forEach(b => { if (b.tagName === 'BUTTON') b.classList.toggle('on', b.dataset.cam === mode); });
    $('drive-cam-off').hidden = mode !== 'off';
    T.syncNativeViews();
    paintCams();
  }
  document.querySelectorAll('button[data-cam]').forEach(b => b.addEventListener('click', () => setCam(b.dataset.cam)));
  function paintCam(canvas, kind) {
    const f = T.images[kind], c = canvas.getContext('2d');
    if (!f || Date.now() - f.at > 6000) {
      c.fillStyle = '#05080b'; c.fillRect(0, 0, canvas.width, canvas.height);
      c.fillStyle = '#64748b'; c.font = `600 ${Math.round(canvas.width / 24)}px system-ui, sans-serif`; c.textAlign = 'center';
      c.fillText(!T.connected ? 'Not connected' : f ? 'Picture stopped' : 'No picture yet', canvas.width / 2, canvas.height / 2);
      c.textAlign = 'left';
      return;
    }
    const iw = f.img.naturalWidth || f.img.width, ih = f.img.naturalHeight || f.img.height;
    if (iw && ih && (canvas.width !== iw || canvas.height !== ih) && iw <= 1280) { canvas.width = iw; canvas.height = ih; }
    c.drawImage(f.img, 0, 0, canvas.width, canvas.height);
    T.drawVision?.(c, kind, iw || canvas.width, ih || canvas.height);     // names and boxes from Toto's own vision (live.js)
  }
  function paintCams() {
    if (T.screen !== 'drive' || T.camsWanted.drive === 'off') return;
    paintCam($('drive-phone-cam'), 'phone');
    paintCam($('drive-rear-cam'), 'rear');
  }
  T.on('image', kind => { if (kind === 'phone' || kind === 'rear') paintCams(); });

  // ------------------------------------------------------------------ what is around him
  // Clearances are measured from the lidar, minus Toto's own radius, in four quarters around him.
  const BODY_R = 0.17;
  function clearances() {
    const rays = T.rays;
    if (!rays || !ME || !T.scan || Date.now() - T.scanAt > 4000) return null;
    const s = ME.sectorClearance(rays, T.lidarOffset ? T.lidarOffset() : 0, 8);
    const q = (a, b, c) => Math.max(0, Math.min(s[a], s[b], s[c]) - BODY_R);
    return { front: Math.max(0, s[0] - BODY_R), left: q(1, 2, 3), rear: Math.max(0, s[4] - BODY_R), right: q(5, 6, 7), wideFront: q(7, 0, 1) };
  }
  T.clearances = clearances;
  function setClear(key, text, cls) {
    const box = document.querySelector(`#drive-clear [data-dir="${key}"]`);
    if (!box) return;
    box.querySelector('dd').textContent = text;
    box.className = cls || '';
  }
  const level = m => (m < 0.25 ? 'close' : m < 0.6 ? 'near' : '');
  function renderClear() {
    const c = clearances(), pg = T.brain?.phone_guard;
    for (const k of ['front', 'left', 'right', 'rear']) setClear(k, c ? T.dist(c[k], true) : '—', c ? level(c[k]) : '');
    const p = T.shownPose || T.pose;
    setClear('heading', p ? `${Math.round(((p.yaw * 180 / Math.PI) % 360 + 360) % 360)}°` : '—');
    setClear('where', T.connected ? (T.whereText ? T.whereText() : '—') : 'Not connected');

    const ahead = $('drive-ahead-chip');
    let a = c ? c.front : null, by = 'lidar';
    if (pg && pg.mounted && pg.fresh && fin(pg.center_clearance_mm) && (a === null || pg.center_clearance_mm / 1000 < a)) { a = pg.center_clearance_mm / 1000; by = 'phone'; }
    if (a === null) { ahead.textContent = 'Ahead —'; ahead.className = 't-tag'; }
    else { ahead.textContent = `Ahead ${T.dist(a, true)} (${by})`; ahead.className = 't-tag ' + (a < 0.25 ? 'bad' : a < 0.6 ? 'warn' : 'ok'); }

    const vb = $('dpad-vision-bar'), rb = $('dpad-rear-bar'), vl = T.brain?.vision_live || {};
    const obs = (Array.isArray(vl.path_obstacles) ? vl.path_obstacles : []).filter(o => o && o.in_path);
    if (pg && pg.brake_active) { vb.hidden = false; vb.className = 't-tag bad'; vb.textContent = 'Phone brake: something close'; }
    else if (obs.length) { vb.hidden = false; vb.className = 't-tag warn'; vb.textContent = `In the way: ${obs.slice(0, 2).map(o => o.cls).join(', ')}`; }
    else vb.hidden = true;
    const rv = vl.rear_vision || {};
    const behind = [...(rv.cats || []).map(x => x.cat_name || 'cat'), ...(rv.people || []).map(() => 'person')];
    if (rv.fresh && behind.length) { rb.hidden = false; rb.className = 't-tag warn'; rb.textContent = `Behind: ${behind.slice(0, 2).join(', ')}`; }
    else rb.hidden = true;
  }

  const radar = $('drive-radar'), rc = radar.getContext('2d');
  function renderRadar() {
    if (T.screen !== 'drive') return;
    const box = radar.getBoundingClientRect();
    if (box.width < 20) return;
    const dpr = Math.min(3, window.devicePixelRatio || 1), size = Math.round(box.width * dpr);
    if (radar.width !== size || radar.height !== size) { radar.width = size; radar.height = size; }
    const W = size, cx = W / 2, cy = W / 2, RANGE = 2.5, px = (W / 2 - 6 * dpr) / RANGE;
    rc.setTransform(1, 0, 0, 1, 0, 0);
    rc.fillStyle = '#0f151c'; rc.fillRect(0, 0, W, W);
    rc.strokeStyle = 'rgba(148,163,184,0.22)'; rc.lineWidth = dpr; rc.fillStyle = '#64748b'; rc.font = `${10 * dpr}px system-ui, sans-serif`;
    const rings = T.metric ? [0.5, 1, 2] : [0.3048, 0.9144, 1.8288];
    for (const m of rings) {
      rc.beginPath(); rc.arc(cx, cy, m * px, 0, Math.PI * 2); rc.stroke();
      rc.fillText(T.metric ? `${m} m` : `${Math.round(m * 3.28084)} ft`, cx + 3 * dpr, cy - m * px - 2 * dpr);
    }
    rc.beginPath(); rc.moveTo(cx, 0); rc.lineTo(cx, W); rc.moveTo(0, cy); rc.lineTo(W, cy); rc.stroke();
    const rays = T.rays, live = rays && ME && T.scan && Date.now() - T.scanAt < 4000;
    if (live) {
      const pts = ME.scanInRobotFrame(rays, T.lidarOffset ? T.lidarOffset() : 0);
      for (let i = 0; i < pts.length; i += 2) {
        const fx = pts[i], ly = pts[i + 1], d = Math.hypot(fx, ly);
        if (d > RANGE * 1.4) continue;
        rc.fillStyle = d < 0.42 ? '#f87171' : d < 0.77 ? '#fbbf24' : '#38bdf8';
        rc.fillRect(cx - ly * px - 1.5 * dpr, cy - fx * px - 1.5 * dpr, 3 * dpr, 3 * dpr);    // forward is up, left is left
      }
    }
    // rear ToF and phone depth, when Toto has them: short bars at the measured distance
    const pg = T.brain?.phone_guard;
    if (pg && pg.mounted && pg.fresh) {
      rc.strokeStyle = '#c084fc'; rc.lineWidth = 3 * dpr;
      [['left_clearance_mm', -0.35], ['center_clearance_mm', 0], ['right_clearance_mm', 0.35]].forEach(([k, off]) => {
        const mm = pg[k]; if (!fin(mm) || mm / 1000 > RANGE) return;
        const d = mm / 1000 * px, a0 = -Math.PI / 2 + off - 0.16, a1 = -Math.PI / 2 + off + 0.16;
        rc.beginPath(); rc.arc(cx, cy, d, a0, a1); rc.stroke();
      });
    }
    // Toto
    rc.fillStyle = dir ? '#4ade80' : '#e2e8f0'; rc.strokeStyle = '#0b0f14'; rc.lineWidth = 1.5 * dpr;
    rc.beginPath(); rc.arc(cx, cy, BODY_R * px, 0, Math.PI * 2); rc.fill(); rc.stroke();
    rc.fillStyle = '#0b0f14'; rc.beginPath();
    rc.moveTo(cx, cy - BODY_R * px * 0.9); rc.lineTo(cx - BODY_R * px * 0.5, cy - BODY_R * px * 0.1); rc.lineTo(cx + BODY_R * px * 0.5, cy - BODY_R * px * 0.1); rc.closePath(); rc.fill();
    if (!live) {
      rc.fillStyle = '#94a3b8'; rc.font = `600 ${12 * dpr}px system-ui, sans-serif`; rc.textAlign = 'center';
      rc.fillText(!T.connected ? 'Not connected' : T.sanctuary ? 'Body off' : 'No lidar data', cx, W - 10 * dpr); rc.textAlign = 'left';
    }
  }

  function renderLock() {
    const why = canDrive(), lock = $('stick-lock');
    lock.hidden = !why;
    if (why) {
      $('stick-lock-title').textContent = !T.connected ? 'Not connected' : T.sanctuary ? 'Body is off' : 'Wheels locked';
      $('stick-unlock').hidden = !(T.connected && !T.sanctuary && T.hasTether && T.tethered);
      if (dir) stop(true);
    }
    $('drive-go-dock').disabled = !T.connected || T.sanctuary;
    stick.classList.toggle('asked', !why && mode() !== 'idle');
  }
  function renderAll() {
    renderLock();
    renderFollow();
    if (T.screen !== 'drive') return;
    renderHint();
    renderClear(); renderRadar(); paintCams();
  }
  T.on('update', renderAll);
  T.on('fast', () => { if (T.screen === 'drive') { renderClear(); renderRadar(); } });
  T.on('units', renderAll);
  window.addEventListener('resize', renderRadar);

  // 3.3.1: the drive pad takes the room that is really left, so nothing overlaps on short or narrow phones
  // (Alex's folded cover screen). Never smaller than 150 px: below that the Drive screen scrolls instead.
  const stickEl = $('stick'), driveEl = stickEl.closest('.t-drive');
  let fitQueued = false;
  function fitStick() {
    fitQueued = false;
    if (T.screen !== 'drive' || !driveEl || !driveEl.clientHeight) return;
    const wrap = stickEl.parentElement, ctl = wrap.parentElement, view = driveEl.querySelector('.t-drive-view');
    const px = v => parseFloat(v) || 0, ds = getComputedStyle(driveEl), cs = getComputedStyle(ctl), ws = getComputedStyle(wrap);
    const wide = ds.flexDirection === 'row';
    const others = [...ctl.children].filter(n => n !== wrap && n.getClientRects().length);
    let room = driveEl.clientHeight - px(ds.paddingTop) - px(ds.paddingBottom)
      - others.reduce((s, n) => s + n.offsetHeight, 0) - px(cs.rowGap) * others.length;
    if (!wide && view) room -= view.offsetHeight + px(ds.rowGap);
    const sides = [...wrap.children].filter(n => n !== stickEl);
    const gaps = px(ws.columnGap) * sides.length;
    // The side buttons give up width for the pad, down to their smallest size.
    const across = wrap.clientWidth - gaps - sides.reduce((s, n) => s + (px(getComputedStyle(n).minWidth) || n.offsetWidth), 0);
    const size = Math.max(150, Math.floor(Math.min(room, across, wide ? 340 : 300)));
    if (stickEl.style.getPropertyValue('--size') !== size + 'px') { stickEl.style.setProperty('--size', size + 'px'); renderRadar(); }
  }
  function queueFit() { if (!fitQueued) { fitQueued = true; requestAnimationFrame(fitStick); } }
  if (window.ResizeObserver && driveEl) {
    const ro = new ResizeObserver(queueFit);
    ro.observe(driveEl);
    driveEl.querySelectorAll('.t-drive-view, .t-drive-row, #dpad-status').forEach(n => ro.observe(n));
  }
  window.addEventListener('resize', queueFit);
  T.on('screen', name => { if (name === 'drive') queueFit(); });
  T.fitStick = fitStick;
  setCam(['front', 'rear', 'off'].includes(T.camsWanted.drive) ? T.camsWanted.drive : 'front');
  renderAll();
  queueFit();
})();
