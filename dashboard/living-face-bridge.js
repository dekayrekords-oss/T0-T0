// Living face host bridge (living-face-host.html). DISPLAY ONLY.
// Data flows robot -> face: it READS /api/living-face (odometry pose, F3
// attitude) and /api/companion/character (mood) with plain GETs and passes
// them to the face frame. It sends no commands, no POSTs and nothing to the
// robot. The face's own feeling report is shown in the status line only.
(() => {
  'use strict';
  const frame = document.getElementById('living-face');
  const status = document.getElementById('lf-status');
  if (!frame) return;

  const call = (name, args) => {
    try { frame.contentWindow.postMessage({ target: 'living-face', call: name, args }, location.origin); } catch (_) {}
  };
  const show = text => { if (status) status.textContent = text; };

  // Which face: ?ch=<id> (default nyx) and &cycle=<seconds> for taking turns. Display choice only.
  const IDS = ['nyx', 'noctiluca', 'mizu', 'kibo', 'pip', 'vela', 'momo'];
  const ALIAS = { meow: 'nyx', toto: 'noctiluca', clover: 'mizu', cinder: 'kibo', hoot: 'vela', zib: 'momo' };
  const TURN_SECONDS = 40;
  const choice = { ch: 'nyx', cycle: 0 };
  try {
    const q = new URLSearchParams(location.search), raw = q.get('ch'), cy = Number(q.get('cycle'));
    const ch = IDS.includes(raw) ? raw : ALIAS[raw];
    if (ch) choice.ch = ch;
    if (Number.isFinite(cy) && cy > 0) choice.cycle = Math.min(3600, Math.max(5, Math.round(cy)));
  } catch (_) {}
  const applyChoice = () => { call('character', [choice.ch]); call('cycle', [choice.cycle]); };
  const pick = document.getElementById('lf-pick');
  if (pick) {
    pick.value = choice.cycle ? 'turns' : choice.ch;
    pick.addEventListener('change', () => {
      if (pick.value === 'turns') { choice.cycle = TURN_SECONDS; } else if (IDS.includes(pick.value)) { choice.ch = pick.value; choice.cycle = 0; }
      try { history.replaceState(null, '', '?ch=' + choice.ch + (choice.cycle ? '&cycle=' + choice.cycle : '')); } catch (_) {}
      if (ready) applyChoice();
    });
  }

  // Optional 140-feeling interactive rehearsal drawer (strictly display-only).
  const drawer = document.getElementById('lf-drawer');
  const btnOpen = document.getElementById('lf-open');
  const btnClose = document.getElementById('lf-close');
  const btnSurprise = document.getElementById('lf-surprise');
  const btnAuto = document.getElementById('lf-auto');
  const btnSound = document.getElementById('lf-sound');
  const tabsEl = document.getElementById('lf-tabs');
  const pillsEl = document.getElementById('lf-pills');
  const barEl = document.querySelector('.lf-bar');
  const TAB_LABELS = {
    heart: 'Heart', tender: 'Tender', playful: 'Playful', spark: 'Spark',
    spicy: 'Spicy', vuln: 'Vulnerable', sleep: 'Rest', mystic: 'Mystic',
    anims: 'Anims', robot: 'Robot',
  };
  let tabsData = null, activeTab = 'heart', activePill = 'curious', autoOn = false, soundOn = false;

  function renderDrawer() {
    if (!tabsData || !tabsEl || !pillsEl) return;
    tabsEl.replaceChildren();
    for (const [tid, items] of Object.entries(tabsData)) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = `${TAB_LABELS[tid] || tid} (${items.length})`;
      if (tid === activeTab) b.className = 'active';
      b.addEventListener('click', () => { activeTab = tid; renderDrawer(); });
      tabsEl.appendChild(b);
    }
    pillsEl.replaceChildren();
    for (const it of (tabsData[activeTab] || [])) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = it.label;
      if (it.id === activePill) b.className = 'active';
      b.addEventListener('click', () => {
        activePill = it.id;
        if (it.type === 'mood') call('feel', [it.id, 0.85]);
        else call('play', [it.id]);
        renderDrawer();
      });
      pillsEl.appendChild(b);
    }
  }

  const setDrawer = open => {
    if (!drawer) return;
    drawer.hidden = !open;
    if (barEl) barEl.classList.toggle('open', open);
    if (btnOpen) btnOpen.classList.toggle('active', open);
  };
  if (btnOpen) btnOpen.addEventListener('click', () => setDrawer(drawer && drawer.hidden));
  if (btnClose) btnClose.addEventListener('click', () => setDrawer(false));
  if (btnSurprise) btnSurprise.addEventListener('click', () => call('surprise', []));
  if (btnAuto) btnAuto.addEventListener('click', () => {
    autoOn = !autoOn;
    call('auto', [autoOn]);
    btnAuto.textContent = autoOn ? 'Auto: On' : 'Auto: Off';
    btnAuto.classList.toggle('active', autoOn);
  });
  if (btnSound) btnSound.addEventListener('click', () => {
    soundOn = !soundOn;
    call('sound', [soundOn]);
    btnSound.textContent = soundOn ? 'Audio: On' : 'Audio: Off';
    btnSound.classList.toggle('active', soundOn);
  });

  let ready = false;
  window.addEventListener('message', e => {
    if (e.source !== frame.contentWindow || e.origin !== location.origin) return;
    const d = e.data;
    if (!d || d.source !== 'living-face') return;
    if (d.type === 'ready') {
      ready = true;
      if (d.tabs && typeof d.tabs === 'object') { tabsData = d.tabs; renderDrawer(); }
      applyChoice();
      lastMood = null;
    }
    if (typeof d.feeling === 'string') {
      activePill = d.feeling;
      const who = typeof d.name === 'string' && d.name ? d.name.slice(0, 20) : 'Toto';
      show(`${who} feels ${d.label || d.feeling}${typeof d.reason === 'string' && d.reason ? ' · ' + d.reason.slice(0, 60) : ''}`);
    }
  });

  // Fallback if the face's 'ready' message raced this script.
  frame.addEventListener('load', () => { if (!ready) { ready = true; applyChoice(); lastMood = null; } });

  const get = async path => {
    try {
      const r = await fetch(path, { cache: 'no-store', signal: AbortSignal.timeout(2500) });
      return r.ok ? await r.json() : null;
    } catch (_) { return null; }
  };

  // ── Motion: speed/turn from successive odometry poses; roll/pitch from the F3.
  const fin = v => typeof v === 'number' && Number.isFinite(v);
  let prev = null, speed = 0, turn = 0, changedAt = 0;
  function motion(t, now) {
    const p = t && t.pose;
    if (!p || !fin(p.x_m) || !fin(p.y_m) || !fin(p.yaw_rad)) { prev = null; speed = 0; turn = 0; return null; }
    const at = now - (fin(t.pose_age_s) ? t.pose_age_s * 1000 : 0);
    if (prev && prev.session === p.session && (p.x_m !== prev.x || p.y_m !== prev.y || p.yaw_rad !== prev.yaw)) {
      const dt = (at - prev.at) / 1000;
      if (dt > 0.03 && dt < 1.5) {
        const dx = p.x_m - prev.x, dy = p.y_m - prev.y;
        const dyaw = Math.atan2(Math.sin(p.yaw_rad - prev.yaw), Math.cos(p.yaw_rad - prev.yaw));
        const v = (dx * Math.cos(p.yaw_rad) + dy * Math.sin(p.yaw_rad)) / dt;
        const w = -dyaw / dt; // ROS yaw is counter-clockwise positive; the face wants clockwise positive.
        if (Math.abs(v) < 1.5 && Math.abs(w) < 8) { speed = speed * 0.4 + v * 0.6; turn = turn * 0.4 + w * 0.6; changedAt = now; }
      }
      prev = { x: p.x_m, y: p.y_m, yaw: p.yaw_rad, session: p.session, at };
    } else if (!prev || prev.session !== p.session) {
      prev = { x: p.x_m, y: p.y_m, yaw: p.yaw_rad, session: p.session, at };
    }
    if (now - changedAt > 600) { speed *= 0.5; turn *= 0.5; }
    if (Math.abs(speed) < 0.005) speed = 0;
    if (Math.abs(turn) < 0.01) turn = 0;
    return { speed, turn };
  }

  let lastDirSeq = null;
  async function tick() {
    let delay = 500;
    if (ready && !document.hidden) {
      const t = await get('/api/living-face');
      const now = performance.now();
      const m = motion(t, now);
      const a = t && t.attitude;
      if (m || a) {
        const sample = { speed: m ? m.speed : 0, turn: m ? m.turn : 0 };
        if (a && fin(a.roll_rad) && fin(a.pitch_rad)) { sample.roll = a.roll_rad; sample.pitch = a.pitch_rad; }
        call('robot', [sample]);
        if (m && (m.speed !== 0 || m.turn !== 0)) delay = 100;
      }
      const d = t && t.directive;
      if (d && typeof d.seq === 'number' && Number.isFinite(d.seq)) {
        delay = Math.min(delay, 250);
        if (d.seq !== lastDirSeq) {
          lastDirSeq = d.seq;
          if (typeof d.action === 'string' && d.action) {
            call('play', [d.action]);
          } else if (typeof d.mood === 'string' && d.mood) {
            call('feel', [d.mood, fin(d.intensity) ? d.intensity : 0.75, typeof d.reason === 'string' && d.reason ? d.reason.slice(0, 60) : null]);
          }
        }
      }
    }
    setTimeout(tick, delay);
  }

  // ── Mood: Toto's existing character state nudges the face's feelings.
  const moodFeel = {
    curious: ['curious', 0.6], content: ['happy', 0.5], delighted: ['euphoric', 0.85],
    uncertain: ['confused', 0.4], sleepy: ['tired', 0.7], affectionate: ['love', 0.85],
    playful: ['excitement', 0.75], cautious: ['nervous', 0.5], tender: ['comforted', 0.7],
  };
  let lastMood = null;
  async function mood() {
    if (ready && !document.hidden) {
      const c = await get('/api/companion/character');
      const name = c && typeof c.mood === 'string' ? c.mood : null;
      const key = name + (c && c.thinking ? ':thinking' : '');
      if (name && key !== lastMood) {
        lastMood = key;
        const reason = typeof c.reason === 'string' && c.reason ? c.reason.slice(0, 60) : `feeling ${name}`;
        const f = moodFeel[name];
        if (f) call('feel', [f[0], f[1], reason]); else call('pin', ['auto']);
        if (c.thinking) call('feel', ['curious_tilt', 0.5, 'thinking it over']);
      }
      if (!c) show('Character connection unavailable · face runs on its own');
    }
    setTimeout(mood, 3000);
  }

  tick();
  mood();
})();
