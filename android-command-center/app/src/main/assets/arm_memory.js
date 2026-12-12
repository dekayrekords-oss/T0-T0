// Toto Remote additions, 2026-11-17: the 6-axis arm panel and the item memory from
// Antigravity's Meow Toto Preview 0.4.0 (TotoV14Kinematics.kt, TotoSpatialMemory.kt, TotoScreen.kt),
// which the Remote did not have.  Loaded after core.js; changes nothing that is already there.
//
// What it sends: only {action: 'v14_control', preset: <name>} or {action: 'v14_control', k2so: <name>}
// to Toto's own dashboard, through the same bridge call the gesture buttons use, and only while the
// switch on the card is on.  A name, never an angle: Toto's controller keeps its own poses and limits.
// 3.3.2 adds the "Servos fitted" switches: {action: 'set_neck_servos', <servo>: true|false}, a setting that
// moves nothing.  It is never sent as a v14_control: an arm command without a pose sends his arm to neutral.
(() => {
  'use strict';

  // ---- numbers copied from TotoV14Kinematics.kt (joint order: yaw, shoulder, elbow, wrist, head, roll)
  const JOINTS = [
    ['yaw', -15, 15], ['sh', 0, 140], ['el', -25, 55], ['wr', -125, 5], ['hd', -45, 45], ['rl', -90, 90],
  ];
  const PRESETS = {
    park: [0, 0, 25, 5, 0, 90],
    landscape: [0, 60, 30, -50, 0, 90],
    portrait: [0, 60, 30, -50, 0, 0],
    high_reach: [0, 140, -20, -120, 0, 0],
    low_inspect: [0, 0, 55, -55, 0, 0],
    lectern_touch: [0, 78, 42, -45, 0, 0],
    lean_whisper: [0, 75, 48, -58, 0, 90],
    look_left: [-8, 60, 30, -50, -35, 84],
    look_right: [8, 60, 30, -50, 35, 86],
  };
  const MOTIFS = [
    'k2so_alert_snap', 'k2so_skeptical_tilt', 'k2so_sentry_scan', 'k2so_affirm_nod',
    'k2so_dismissive_lookaway', 'happy_wiggle', 'double_take', 'shy_retreat', 'stretch_wake',
    'music_bop', 'breathing_sway', 'pet_lean_in',
  ];

  function clampPose(pose) {
    return JOINTS.map(([, lo, hi], i) => {
      const v = Number(pose[i]);
      return Math.min(hi, Math.max(lo, Number.isFinite(v) ? v : 0));
    });
  }
  // Same rule as TotoV14Kinematics.computeEnvelope: an estimate from the angles, not a measurement.
  function envelope(pose) {
    const c = clampPose(pose);
    const lidarClear = c[1] <= 5 && c[2] >= 20;
    const reach = Math.min(1, Math.max(0, (c[1] / 140) * 0.75 + (Math.max(0, -c[2]) / 25) * 0.25));
    const wheelScale = lidarClear ? 1 : c[1] > 90 ? 0.5 : 0.85;
    return { lidarClear, reach, wheelScale };
  }
  function poseText(pose) {
    const c = clampPose(pose);
    return JOINTS.map(([name], i) => `${name} ${Math.round(c[i])}°`).join(' · ');
  }
  function envelopeText(env) {
    return `LiDAR plane ${env.lidarClear ? 'clear' : 'not clear'} · wheel speed cap ${Math.round(env.wheelScale * 100)}%`
      + ` · reach ${Math.round(env.reach * 100)}%`;
  }
  const label = name => name.replace(/^k2so_/, '').replace(/_/g, ' ');

  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === 'text') node.textContent = v; else node.setAttribute(k, v);
    }
    node.append(...kids);
    return node;
  }
  function card(title, note) {
    const head = el('div', { class: 'card-head' }, el('h2', { text: title }));
    if (note) head.append(el('span', { text: note }));
    const body = el('div', { class: 'card-body' });
    return { node: el('section', { class: 'card extra-card' }, head, body), body };
  }

  let connected = false;
  let pending = null;             // {name, at}: the arm request Toto has not answered yet

  // ------------------------------------------------------------------ 6-axis arm
  const arm = card('6-axis arm', 'Poses and moves from the Meow Toto Preview');
  const armTarget = el('dd', { id: 'arm-target', text: 'Waiting for Toto' });
  const armPose = el('dd', { id: 'arm-pose', text: 'Waiting for Toto' });
  const armEnvelope = el('dd', { id: 'arm-envelope', text: 'Waiting for Toto' });
  const armAllow = el('input', { id: 'arm-allow', type: 'checkbox' });
  const armStatus = el('p', { id: 'arm-status', class: 'ops-status', role: 'status' });
  const presetBar = el('div', { class: 'btn-group', 'aria-label': 'Arm poses' });
  const motifBar = el('div', { class: 'btn-group', 'aria-label': 'Arm moves' });
  // ---- which servos are fitted.  Alex, 2 Dec 2026: "im adding servo1 back, and let it be an option to run
  // with servo 5 and 6 inline".  One switch per servo, so "with 5 and 6 in line" is both of those on.
  const SERVOS = [['base_yaw_1', 'Servo 1', 'base turn'], ['head_yaw_5', 'Servo 5', 'head turn'], ['phone_roll_6', 'Servo 6', 'phone roll']];
  const armDriven = el('dd', { id: 'arm-driven', text: 'Waiting for Toto' });
  const servoStatus = el('p', { id: 'servo-status', class: 'ops-status', role: 'status' });
  const servoSet = el('div', { class: 'servo-set', id: 'servo-set' });
  const servoBox = {};            // key -> {input, state}
  let servoSeen = null;           // what Toto reports: {base_yaw_1, head_yaw_5, phone_roll_6, driven} or null
  let servoPending = null;        // {key, name, want, at}: the switch Toto has not answered yet
  let servoSaid = 0;              // a message stays this long before the plain line returns
  let servoHold = null;           // {key, value, until}: right after a save, a report already on its way must not flip the switch back
  const servoWord = v => (v === true ? 'fitted' : v === false ? 'not fitted' : 'not set');
  function servoSay(text, ms) { servoStatus.textContent = text; servoSaid = Date.now() + (ms || 6000); }
  function showServos() {
    const have = connected && !!servoSeen;
    for (const [key] of SERVOS) {
      const { input, state } = servoBox[key];
      const mine = servoPending && servoPending.key === key;
      const v = mine ? servoPending.want : (have ? servoSeen[key] : null);
      input.disabled = !have || !!servoPending || !!pending;
      input.checked = v === true;
      input.indeterminate = have && v !== true && v !== false;
      state.textContent = !have ? '' : mine ? 'asking…' : servoWord(v);
    }
    const driven = have && Array.isArray(servoSeen.driven) ? servoSeen.driven.filter(n => Number.isInteger(n) && n >= 1 && n <= 6) : null;
    armDriven.textContent = !connected ? 'Waiting for Toto' : !driven ? 'Not reported'
      : driven.length ? `Servo${driven.length > 1 ? 's' : ''} ${driven.join(', ').replace(/, (\d)$/, ' and $1')}` : 'None';
    if (Date.now() < servoSaid || servoPending) return;
    servoStatus.textContent = !connected ? '' : have ? 'A switch only tells Toto what his arm has. Nothing moves.'
      : 'Toto does not have these switches yet.';
  }
  function servoDone(text) { servoPending = null; servoSay(text); showServos(); }
  for (const [key, name, role] of SERVOS) {
    const input = el('input', { type: 'checkbox', id: `servo-${key}`, 'data-servo': key, disabled: '' });
    const state = el('span', { class: 'servo-state' });
    servoBox[key] = { input, state };
    servoSet.append(el('label', { class: 'servo-switch', for: `servo-${key}` }, input, el('span', { text: `${name} · ${role}` }), state));
    input.addEventListener('change', () => {
      const want = input.checked;
      const bridgeOk = !!window.TotoAndroid && typeof window.TotoAndroid.postBrainAction === 'function';
      if (!connected || !servoSeen || servoPending || pending || !bridgeOk) { showServos(); return; }
      const at = Date.now();
      servoPending = { key, name, want, at };
      window.TotoAndroid.postBrainAction(JSON.stringify({ action: 'set_neck_servos', [key]: want, source: 'remote_app' }));
      servoSay(`Telling Toto: ${name} ${servoWord(want)}…`, 9000);
      showServos();
      setTimeout(() => { if (servoPending && servoPending.at === at) servoDone(`No answer from Toto. ${name} shows what he last reported.`); }, 8000);
    });
  }

  arm.body.append(
    el('dl', { class: 'ops-health', 'aria-live': 'polite' },
      el('div', null, el('dt', { text: 'Last arm target' }), armTarget),
      el('div', null, el('dt', { text: 'Its angles' }), armPose),
      el('div', null, el('dt', { text: 'Estimate' }), armEnvelope),
      el('div', null, el('dt', { text: 'Toto drives' }), armDriven)),
    el('h3', { class: 'section-label', text: 'Servos fitted' }), servoSet, servoStatus,
    el('label', { class: 'arm-allow', for: 'arm-allow' }, armAllow,
      el('span', { text: 'Let these buttons move Toto’s arm (off every time the app opens)' })),
    el('h3', { class: 'section-label', text: 'Poses' }), presetBar,
    el('h3', { class: 'section-label', text: 'Moves' }), motifBar,
    armStatus);

  function sendArm(field, name) {
    if (!armAllow.checked) return false;
    if (servoPending) { armStatus.textContent += ' Not sent: wait for Toto’s answer about the servo switch.'; return false; }
    if (!connected || !window.TotoAndroid || typeof window.TotoAndroid.postBrainAction !== 'function') {
      armStatus.textContent += ' Not sent: Toto is not connected.';
      return false;
    }
    pending = { name: label(name), at: Date.now() };
    showServos();                 // the switches wait until this arm request is answered
    window.TotoAndroid.postBrainAction(JSON.stringify({ action: 'v14_control', [field]: name }));
    armStatus.textContent += ' Sent to Toto…';
    return true;
  }
  for (const name of Object.keys(PRESETS)) {
    const button = el('button', { type: 'button', 'data-arm-preset': name, text: label(name) });
    button.addEventListener('click', () => {
      armStatus.textContent = `${label(name)}: ${poseText(PRESETS[name])}. ${envelopeText(envelope(PRESETS[name]))}.`;
      if (!armAllow.checked) armStatus.textContent += ' Shown only: the switch above is off.';
      sendArm('preset', name);
    });
    presetBar.append(button);
  }
  for (const name of MOTIFS) {
    const button = el('button', { type: 'button', 'data-arm-motif': name, text: label(name) });
    button.addEventListener('click', () => {
      armStatus.textContent = `${label(name)}.`;
      if (!armAllow.checked) armStatus.textContent += ' Not sent: turn on the switch above first.';
      sendArm('k2so', name);
    });
    motifBar.append(button);
  }
  armAllow.addEventListener('change', () => {
    armStatus.textContent = armAllow.checked
      ? 'On: a pose or move button now asks Toto to move his arm. Keep clear of it.'
      : 'Off: the buttons only show what a pose would be.';
  });

  const priorReply = window.__onTotoActionReply;
  window.__onTotoActionReply = res => {
    if (typeof priorReply === 'function') priorReply(res);
    const good = res && res.ok !== false && !res.error;
    if (servoPending && (res?.action === 'set_neck_servos' || (!good && !res?.action))) {      // the answer to a servo switch
      const { key, name, want } = servoPending;
      if (good) {
        const told = res.neck_servos && typeof res.neck_servos === 'object' ? res.neck_servos : null;
        servoSeen = told || { ...(servoSeen || {}), [key]: want };
        servoHold = { key, value: servoSeen[key], until: Date.now() + 3000 };
        servoDone(servoSeen[key] === want ? `${name}: saved as ${servoWord(want)}. Nothing moved.` : `Toto kept ${name} as ${servoWord(servoSeen[key])}.`);
      } else if (res?.action === 'set_neck_servos') {
        servoDone(`Not saved: ${String(res.error || 'Toto gave no reason').slice(0, 70)}`);      // his own no
      } else {
        servoDone(String(res?.error || 'No answer from Toto.').slice(0, 90));                    // it may not have reached him at all
      }
      return;
    }
    if (!pending || Date.now() - pending.at > 8000) { pending = null; showServos(); return; }
    const ok = res && res.ok !== false && !res.error;
    if (ok && res.action && res.action !== 'v14_control') return;    // the answer to some other button
    armStatus.textContent = ok
      ? `Toto accepted ${pending.name}. Check that the arm did what you expected.`
      : `Toto did not accept ${pending.name}. He may not know it until Antigravity’s robot files are on him.`;
    pending = null;
    showServos();
  };

  function showArm(neck) {
    const pose = neck && Array.isArray(neck.pose_deg) && neck.pose_deg.length === 6 ? neck.pose_deg : null;
    if (!pose) {
      for (const node of [armTarget, armPose, armEnvelope]) node.textContent = connected ? 'Not reported' : 'Waiting for Toto';
      return;
    }
    armTarget.textContent = String(neck.target || 'unnamed').replace(/_/g, ' ');
    armPose.textContent = poseText(pose);
    armEnvelope.textContent = envelopeText(envelope(pose));
  }

  // ------------------------------------------------------------------ where things are (item memory)
  const STORE = 'toto-item-memory-v1';
  const KEEP = 40;
  const memory = { sightings: [], places: [] };
  try {
    const saved = JSON.parse(localStorage.getItem(STORE) || 'null');
    if (saved && Array.isArray(saved.sightings)) {
      memory.sightings = saved.sightings.filter(s => s && typeof s.item === 'string' && typeof s.place === 'string').slice(0, KEEP);
    }
    if (saved && Array.isArray(saved.places)) memory.places = saved.places.filter(p => typeof p === 'string').slice(0, 200);
  } catch { /* nothing saved yet, or storage is off: the card still works until the app closes */ }
  function save() {
    try { localStorage.setItem(STORE, JSON.stringify(memory)); return true; } catch { return false; }
  }
  const clean = text => String(text || '').trim().toLowerCase();
  function addPlaces(names) {
    let changed = false;
    for (const raw of names) {
      const name = clean(raw);
      if (name && !memory.places.includes(name)) { memory.places.push(name); changed = true; }
    }
    return changed;
  }
  // Same rules as TotoSpatialMemory: one entry per item, newest first, at most 40.
  function remember(item, place) {
    const what = clean(item);
    if (!what) return null;
    const where = clean(place) || 'current room';
    addPlaces([where]);
    memory.sightings = memory.sightings.filter(s => s.item !== what);
    memory.sightings.unshift({ item: what, place: where, at: Date.now() });
    memory.sightings.length = Math.min(memory.sightings.length, KEEP);
    return { item: what, place: where, saved: save() };
  }
  function find(query) {
    const q = clean(query);
    if (!q) return null;
    return memory.sightings.find(s => s.item.includes(q) || q.includes(s.item)) || null;
  }
  function ago(at) {
    const minutes = Math.max(0, Math.round((Date.now() - at) / 60000));
    if (minutes < 1) return 'just now';
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 48) return `${hours} h ago`;
    return `${Math.round(hours / 24)} days ago`;
  }

  const things = card('Where things are', 'Kept on this phone only');
  const itemInput = el('input', { id: 'item-name', type: 'text', placeholder: 'Item (e.g. keys)', 'aria-label': 'Item', autocomplete: 'off' });
  const placeInput = el('input', { id: 'item-place', type: 'text', placeholder: 'Room or spot', 'aria-label': 'Room or spot', list: 'item-places', autocomplete: 'off' });
  const placeList = el('datalist', { id: 'item-places' });
  const rememberButton = el('button', { type: 'button', id: 'item-remember', class: 'primary', text: 'Remember spot' });
  const findButton = el('button', { type: 'button', id: 'item-find', text: 'Find item' });
  const itemStatus = el('p', { id: 'item-status', class: 'ops-status', role: 'status' });
  const itemList = el('ul', { id: 'item-list', class: 'item-list' });
  things.body.append(
    el('div', { class: 'input-bar item-inputs' }, itemInput, placeInput, placeList),
    el('div', { class: 'btn-group' }, rememberButton, findButton),
    itemStatus, itemList);

  function drawThings() {
    placeList.replaceChildren(...memory.places.map(p => el('option', { value: p })));
    itemList.replaceChildren(...memory.sightings.slice(0, 8).map(s => {
      const forget = el('button', { type: 'button', 'aria-label': `Forget ${s.item}`, text: 'Forget' });
      forget.addEventListener('click', () => {
        memory.sightings = memory.sightings.filter(x => x !== s);
        save();
        itemStatus.textContent = `Forgot ${s.item}.`;
        drawThings();
      });
      return el('li', null, el('span', { text: `${s.item} · ${s.place} · ${ago(s.at)}` }), forget);
    }));
  }
  rememberButton.addEventListener('click', () => {
    const done = remember(itemInput.value, placeInput.value);
    itemStatus.textContent = !done ? 'Type the item first.'
      : `Saved ${done.item} at ${done.place}.` + (done.saved ? '' : ' This phone would not store it, so it lasts only until the app closes.');
    drawThings();
  });
  findButton.addEventListener('click', () => {
    const q = clean(itemInput.value);
    const hit = find(q);
    itemStatus.textContent = !q ? 'Type the item first.'
      : hit ? `${hit.item}: last put at ${hit.place}, ${ago(hit.at)}.` : `Nothing saved for ${q}.`;
  });

  // ------------------------------------------------------------------ into the page, and live data
  const controlsPanel = document.getElementById('panel-controls');
  const mapPanel = document.getElementById('panel-map');
  if (!controlsPanel || !mapPanel) return;      // the screens are missing: add nothing
  controlsPanel.append(arm.node);
  mapPanel.append(things.node);
  drawThings();

  const affect = el('dd', { id: 'ops-affect' });
  const affectRow = el('div', { hidden: '' }, el('dt', { text: 'Mood values' }), affect);
  const health = document.querySelector('#panel-operations .ops-health');
  if (health) health.append(affectRow);
  function showAffect(mood) {
    const values = mood && ['pleasure', 'arousal', 'dominance'].map(k => mood[k]);
    const have = !!values && values.every(v => typeof v === 'number' && Number.isFinite(v));
    affectRow.hidden = !have;
    if (have) affect.textContent = values.map((v, i) => `${'PAD'[i]} ${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(2)}`).join(' · ');
  }

  const priorUpdate = window.__onTotoLiveUpdate;
  window.__onTotoLiveUpdate = bundle => {
    if (typeof priorUpdate === 'function') priorUpdate(bundle);
    connected = !!bundle && bundle.connected === true;
    const brain = connected && bundle.brain ? bundle.brain : null;
    showArm(brain && brain.v14_neck);
    const told = brain && brain.app_link && brain.app_link.neck_servos;
    servoSeen = told && typeof told === 'object' ? told : null;
    if (servoHold && servoSeen && Date.now() < servoHold.until) servoSeen = { ...servoSeen, [servoHold.key]: servoHold.value };
    else servoHold = null;
    if (pending && Date.now() - pending.at > 8000) pending = null;
    if (!connected && servoPending) servoPending = null;
    showServos();
    showAffect(brain && brain.mood);
    const places = brain && brain.house_map && brain.house_map.places;
    if (places && typeof places === 'object') {
      const names = Object.entries(places).map(([key, p]) => (p && typeof p.label === 'string' && p.label) || key);
      if (addPlaces(names)) { save(); drawThings(); }
    }
  };
  showArm(null);
  showServos();

  window.__totoArmMemory = { envelope, clampPose, poseText, remember, find, PRESETS, MOTIFS };   // for the tests
})();
