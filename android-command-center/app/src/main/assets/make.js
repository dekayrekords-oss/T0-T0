// Toto Remote 3.1: the Make screen, Toto's workbench with permission first.
//   * Toto never starts or carries on a project by himself.  He asks; you say yes or no.
//   * Stop means stop: a stopped project is locked until you resume it.
//   * Remove means gone: it is deleted on Toto, and if it ever shows up again it is deleted again
//     and any request about it is refused, until you ask him to remake it.
// When Toto carries the permission gate himself (3.1.1: his workshop reports `gate.enabled`), the rules are
// enforced on the robot even with this app closed; the app then only shows them and keeps the two lists in step.
// This file adds to the workshop module kept from 2.x (it does not replace it; the classic view still works).
(() => {
  'use strict';
  const T = window.Toto;
  if (!T) return;
  const { el, $ } = T, bridge = T.bridge;
  const mount = $('make-mount');
  if (!mount) return;

  let ws = null;                    // latest /api/workshop snapshot
  const sent = new Map();           // key -> time, so the same automatic command is not repeated in a burst
  const once = (key, ms) => { const now = Date.now(); if (now - (sent.get(key) || 0) < ms) return false; sent.set(key, now); return true; };
  function post(payload, quiet) {
    if (!T.connected) { if (!quiet) T.toast('Not connected to Toto.', true); return false; }
    const b = bridge();
    if (!b?.postWorkshopAction) { if (!quiet) T.toast('This only works inside the Android app.', true); return false; }
    b.postWorkshopAction(JSON.stringify(payload));
    return true;
  }

  // ------------------------------------------------------------------ removed for good
  const RKEY = 'toto.make.removed', LKEY = 'toto.make.lock', TKEY = 'toto.make.think';
  let removed = [];                 // {title, norm, ids: [], at}
  try { const raw = JSON.parse(localStorage.getItem(RKEY) || '[]'); if (Array.isArray(raw)) removed = raw.filter(r => r && r.norm); } catch (_) {}
  const saveRemoved = () => { try { localStorage.setItem(RKEY, JSON.stringify(removed.slice(-200))); } catch (_) {} };
  const norm = s => String(s || '').toLowerCase().replace(/\bv\d+\b/g, ' ').replace(/[^a-z0-9]+/g, ' ').trim();
  const tomb = (title, id) => removed.find(r => (id && r.ids.includes(id)) || (norm(title) && r.norm === norm(title)));
  T.isRemoved = (title, id) => !!tomb(title, id);
  let lockOn = true;
  try { lockOn = localStorage.getItem(LKEY) !== '0'; } catch (_) {}
  // With the gate on Toto: may he think of ideas and ask? (He can never build without a yes either way.)
  let thinkOn = true;
  try { thinkOn = localStorage.getItem(TKEY) !== '0'; } catch (_) {}
  const setThink = on => { thinkOn = !!on; try { localStorage.setItem(TKEY, thinkOn ? '1' : '0'); } catch (_) {} };
  const gateOn = () => !!(ws && ws.gate && ws.gate.enabled);
  const lifted = new Map();         // norm -> time: names just allowed again, so a stale robot list does not re-add them

  const stopped = it => !!it && (it.status === 'stopped' || it.status === 'shelved' || !!it.work_stopped || !!it.locked);
  const THEME = { cad_3d_print: '3D print', toto_diagnostic_utility: 'self-upgrade', house_planner_utility: 'house tool', cat_chase: 'game', beat_tapper: 'game', hallway_radar: 'game', dock_balance: 'game' };
  const themeOf = it => THEME[it.theme] || (it.co_created_with_user ? 'made together' : String(it.theme || '').replace(/_/g, ' '));

  // ------------------------------------------------------------------ what the lock does on every update
  let lockTries = 0, pendingBuild = null;
  function enforce() {
    if (!T.connected || !ws) return;
    if (gateOn()) {
      // 1a. Toto holds the lock himself. The app only keeps "may he think of ideas and ask" where you set it.
      if (typeof ws.autonomous_enabled === 'boolean' && ws.autonomous_enabled !== thinkOn) {
        if (once('think', lockTries < 3 ? 12000 : 300000)) { lockTries++; post({ action: 'toggle_autonomy', enabled: thinkOn }, true); }
      } else lockTries = 0;
      syncRemoved();
    } else if (lockOn && ws.autonomous_enabled === true) {
      // 1b. no gate on Toto: his own workshop loop stays off while the permission lock is on
      if (once('lock', lockTries < 3 ? 12000 : 300000)) { lockTries++; post({ action: 'toggle_autonomy', enabled: false }, true); }
    } else if (ws.autonomous_enabled === false) lockTries = 0;
    // 2. removed for good: if it is back, delete it again and refuse anything about it
    for (const p of Array.isArray(ws.projects) ? ws.projects : []) {
      const t = tomb(p.title, p.id);
      if (t && once('rm:' + p.id, 20000)) { if (!t.ids.includes(p.id)) { t.ids.push(p.id); saveRemoved(); } post({ action: 'remove_project', project_id: p.id, idea_id: '' }, true); }
    }
    for (const i of Array.isArray(ws.ideas) ? ws.ideas : []) {
      const t = tomb(i.title, i.id);
      if (t && once('rm:' + i.id, 20000)) { if (!t.ids.includes(i.id)) { t.ids.push(i.id); saveRemoved(); } post({ action: 'remove_project', project_id: i.project_id || '', idea_id: i.id }, true); }
    }
    for (const r of pendingRequests()) {
      if ((tomb(r.title, r.project_id) || tomb('', r.idea_id) || removed.some(t => t.norm.length > 3 && norm(r.title).includes(t.norm))) && once('no:' + r.id, 60000)) {
        post({ action: 'decide_request', request_id: r.id, decision: 'declined' }, true);
      }
    }
    // 3. something you asked him to make: now that it is on his list, tell him to build it
    if (pendingBuild && Date.now() - pendingBuild.at < 60000) {
      const idea = (ws.ideas || []).find(i => !i.project_id && norm(i.title) === pendingBuild.norm);
      if (idea) { pendingBuild = null; post({ action: 'build_idea', idea_id: idea.id }, true); T.toast(`Toto is making “${idea.title}”. This can take a minute.`); }
    } else pendingBuild = null;
  }
  // Toto's own "removed for good" list is the one that counts. Names removed on this phone before he had the
  // gate are handed to him once; names he no longer lists (you asked for them back somewhere) are dropped here.
  function syncRemoved() {
    const theirs = Array.isArray(ws.gate.removed) ? ws.gate.removed.filter(g => g && norm(g.title)) : [];
    const has = new Set(theirs.map(g => norm(g.title)));
    let changed = false;
    const now = Date.now();
    for (const [n, at] of lifted) if (now - at > 30000 || !has.has(n)) lifted.delete(n);
    removed = removed.filter(r => {
      if (has.has(r.norm)) { if (!r.synced) { r.synced = true; changed = true; } return true; }
      if (r.synced) { changed = true; return false; }                       // he lifted it: follow him
      if (once('up:' + r.norm, 60000)) post({ action: 'gate_remove_name', title: r.title, ids: (r.ids || []).slice(0, 8) }, true);
      return true;
    });
    for (const g of theirs) {
      const n = norm(g.title);
      if (lifted.has(n) || removed.some(r => r.norm === n)) continue;
      removed.push({ title: String(g.title), norm: n, ids: [], at: g.at ? g.at * 1000 : now, synced: true });
      changed = true;
    }
    if (changed) { saveRemoved(); sig = ''; }
  }
  function allowAgain(r) {
    removed = removed.filter(x => x !== r);
    saveRemoved();
    if (gateOn()) { lifted.set(r.norm, Date.now()); post({ action: 'gate_allow_remake', title: r.title }, true); }
    sig = '';
  }
  const pendingRequests = () => {
    const out = [], seen = new Set();
    for (const r of [...(Array.isArray(ws?.pending_requests) ? ws.pending_requests : []), ...(Array.isArray(ws?.requests) ? ws.requests : []).filter(r => r.status === 'pending')]) {
      if (r && r.id && !seen.has(r.id)) { seen.add(r.id); out.push(r); }
    }
    return out;
  };
  const pendingApprovals = () => (Array.isArray(ws?.approvals) ? ws.approvals : []).filter(a => a && a.status === 'pending_approval');

  // ------------------------------------------------------------------ actions
  function removeForGood(item, ids) {
    const title = String(item.title || 'this');
    let t = tomb(title, ids.project_id || ids.idea_id);
    if (!t) { t = { title, norm: norm(title), ids: [], at: Date.now() }; removed.push(t); }
    for (const id of [ids.project_id, ids.idea_id]) if (id && !t.ids.includes(id)) t.ids.push(id);
    saveRemoved();
    if (post({ action: 'remove_project', project_id: ids.project_id || '', idea_id: ids.idea_id || '' })) T.toast(`Removed “${title}” for good.`);
    sig = ''; render();
  }
  function stopAll() {
    if (!T.connected) { T.toast('Not connected to Toto.', true); return; }
    let n = 0;
    setThink(false);                // with the gate on Toto this also pauses his ideas and questions
    post({ action: 'toggle_autonomy', enabled: false }, true);
    for (const p of Array.isArray(ws?.projects) ? ws.projects : []) if (!stopped(p)) { post({ action: 'stop_project', project_id: p.id, idea_id: '', stopped: true }, true); n++; }
    for (const r of pendingRequests()) post({ action: 'decide_request', request_id: r.id, decision: 'declined' }, true);
    T.toast(n ? `Stopped. ${n} project${n === 1 ? '' : 's'} locked until you resume ${n === 1 ? 'it' : 'them'}.` : 'Stopped. Toto is not working on anything.');
    setTimeout(() => bridge()?.fetchWorkshop?.(), 900);
  }

  // ------------------------------------------------------------------ drawing
  const confirming = new Set();     // items showing "really remove?"
  const btn = (text, cls, fn) => { const b = el('button', { type: 'button', className: cls || '', text }); b.addEventListener('click', fn); return b; };
  function removeButtons(key, item, ids) {
    if (!confirming.has(key)) return [btn('Remove', 't-quiet danger', () => { confirming.add(key); sig = ''; render(); })];
    return [el('span', { className: 't-confirm', text: 'Delete it for good?' }),
      btn('Yes, delete', 'danger', () => { confirming.delete(key); removeForGood(item, ids); }),
      btn('Keep', '', () => { confirming.delete(key); sig = ''; render(); })];
  }
  const item = (title, chip, detail, actions, cls) => el('div', { className: 't-item' + (cls ? ' ' + cls : '') },
    el('div', { className: 't-item-head' }, el('b', { text: title }), chip ? el('span', { className: 't-tag', text: chip }) : null),
    detail ? el('p', { text: detail }) : null,
    actions.length ? el('div', { className: 't-item-actions' }, ...actions) : null);
  const card = (title, count, kids, hint) => el('section', { className: 'card' },
    el('div', { className: 'card-head' }, el('h2', { text: title }), el('span', { text: count })),
    el('div', { className: 'card-body' }, ...(kids.length ? kids : [el('p', { className: 't-hint', text: hint })])));

  // the parts that are built once (so typing in the box is never interrupted)
  const lockState = el('span', { className: 't-tag', text: '—' });
  const lockLine = el('p', { className: 't-hint', text: '' });
  const lockToggle = btn('', 't-quiet', () => {
    if (gateOn()) {                 // the lock itself lives on Toto; this button only pauses or resumes his ideas
      setThink(!thinkOn); lockTries = 0; sent.delete('think');
      T.toast(thinkOn ? 'Toto may think of ideas and ask you again.' : 'Paused. No ideas and no questions until you let him think again.');
      sig = ''; enforce(); render(); return;
    }
    if (lockOn && !confirming.has('lock')) { confirming.add('lock'); sig = ''; render(); return; }
    confirming.delete('lock');
    lockOn = !lockOn;
    try { localStorage.setItem(LKEY, lockOn ? '1' : '0'); } catch (_) {}
    if (!lockOn) post({ action: 'toggle_autonomy', enabled: true }, true);
    T.toast(lockOn ? 'Permission lock on. Toto asks before he starts anything.' : 'Permission lock off. Toto may start and change projects on his own.');
    sig = ''; enforce(); render();
  });
  const lockCard = el('section', { className: 'card t-lock' },
    el('div', { className: 'card-head' }, el('h2', { text: '🔒 Toto asks first' }), lockState),
    el('div', { className: 'card-body' },
      el('p', { text: 'Toto only works on what you allow. He does not start or carry on anything by himself. Stop locks a project. Remove deletes it for good.' }),
      lockLine,
      el('div', { className: 't-item-actions' }, btn('■ Stop everything he is making', 'danger', stopAll), lockToggle)));
  const waitBox = el('div'), workBox = el('div'), goneBox = el('div');
  const askInput = el('input', { type: 'text', maxlength: '80', placeholder: 'What should he make?', 'aria-label': 'What should Toto make', autocomplete: 'off' });
  const askKind = el('select', { 'aria-label': 'What kind of thing' },
    el('option', { value: 'house_planner_utility', text: 'A helpful tool for the house' }),
    el('option', { value: 'cad_3d_print', text: 'A part to 3D print' }),
    el('option', { value: 'toto_diagnostic_utility', text: 'An upgrade for himself' }),
    el('option', { value: 'game', text: 'A game to play together' }));
  const askForm = el('form', { className: 't-ask-form' }, askInput, askKind, el('button', { type: 'submit', className: 'primary', text: 'Make it' }));
  askForm.addEventListener('submit', e => {
    e.preventDefault();
    const title = askInput.value.trim();
    if (!title) { askInput.focus(); return; }
    askFor(title, askKind.value);
    askInput.value = '';
  });
  function askFor(title, kind) {
    // asking for it yourself lifts an earlier "removed for good" on the same name
    const again = removed.find(r => r.norm === norm(title));
    if (again) allowAgain(again);
    if (kind === 'game') { if (post({ action: 'make_game_together', title, theme: 'cat_chase' })) T.toast(`Toto is making “${title}” with you. This can take a minute.`); }
    else if (post({ action: 'add_idea', title, theme: kind })) { pendingBuild = { norm: norm(title), at: Date.now() }; T.toast(`Asked Toto to make “${title}”.`); }
    sig = '';
  }
  const askCard = el('section', { className: 'card' },
    el('div', { className: 'card-head' }, el('h2', { text: 'Ask Toto to make something' })),
    el('div', { className: 'card-body' }, askForm,
      el('div', { className: 't-item-actions', style: 'margin-top:8px;' },
        btn('Ask him for an idea of his own', '', () => { if (post({ action: 'sketch_idea' })) T.toast('Asked Toto for an idea. It will wait here for your yes.'); }))));
  mount.replaceChildren(lockCard, waitBox, workBox, askCard, goneBox);

  let sig = '';
  function render() {
    const on = T.connected && !!ws;
    const reqs = on ? pendingRequests().filter(r => !tomb(r.title, r.project_id)) : [];
    const aprs = on ? pendingApprovals() : [];
    const projects = on ? (Array.isArray(ws.projects) ? ws.projects : []).filter(p => !tomb(p.title, p.id)) : [];
    const ideas = on ? (Array.isArray(ws.ideas) ? ws.ideas : []).filter(i => !i.project_id && !tomb(i.title, i.id) && !projects.some(p => p.id === i.id)) : [];
    const waiting = reqs.length + aprs.length + ideas.filter(i => !stopped(i)).length;
    const dot = $('nav-make-dot');
    if (dot) dot.hidden = !(reqs.length + aprs.length) || T.screen === 'make';

    const gate = on && gateOn();
    const s = JSON.stringify([on, lockOn, gate, thinkOn, ws?.autonomous_enabled, [...confirming], removed.map(r => r.norm), lockTries,
      reqs.map(r => r.id), aprs.map(a => a.id), ideas.map(i => [i.id, i.status, stopped(i)]), projects.map(p => [p.id, p.version, p.status, stopped(p), p.title])]);
    if (s === sig) return;
    sig = s;

    // lock card
    const auto = ws?.autonomous_enabled;
    if (gate) {
      lockState.className = 't-tag ' + (thinkOn ? 'ok' : 'warn');
      lockState.textContent = thinkOn ? 'Locked on Toto' : 'Paused';
      lockLine.textContent = thinkOn
        ? 'Toto keeps this rule himself, even when the app is closed. He may think of an idea and ask you. He cannot build or change anything until you say yes.'
        : 'Paused: no ideas and no questions from him until you let him think again. He still cannot build anything without your yes.';
      lockToggle.textContent = thinkOn ? 'Pause his ideas' : 'Let him think of ideas again';
      lockToggle.className = thinkOn ? 't-quiet' : 'primary';
    } else {
      lockState.className = 't-tag ' + (!on ? '' : lockOn && auto === false ? 'ok' : lockOn ? 'warn' : 'bad');
      lockState.textContent = !lockOn ? 'Lock off' : !on ? 'Lock on' : auto === false ? 'Locked' : 'Locking…';
      lockLine.textContent = !T.connected ? 'Not connected. The lock is applied as soon as the app reaches Toto.'
        : !lockOn ? 'The lock is off: Toto may start, change and build projects on his own.'
          : auto === false ? 'His self-starting loop is off. Nothing happens here unless you tap it.'
            : lockTries >= 3 ? 'Toto keeps switching his self-starting loop back on. The app will keep turning it off while it is open.'
              : 'Turning his self-starting loop off…';
      lockToggle.textContent = lockOn ? (confirming.has('lock') ? 'Really let him work on his own? Tap again' : 'Turn the lock off') : 'Turn the lock back on';
      lockToggle.className = lockOn ? 't-quiet' : 'primary';
    }

    // waiting for your answer
    const waitKids = [
      ...reqs.map(r => item(String(r.title || 'A request'), 'he is asking', String(r.detail || ''), [
        btn('Yes, go ahead', 'primary', () => { post({ action: 'decide_request', request_id: r.id, decision: 'accepted' }); T.toast('You said yes.'); }),
        btn('Not now', '', () => { post({ action: 'decide_request', request_id: r.id, decision: 'declined' }); T.toast('You said not now. He will not ask about this again for a day.'); })], 'ask')),
      ...aprs.map(a => item(String(a.title || 'Approval'), String(a.kind || 'approval'), String(a.detail || ''), [
        btn('Approve', 'primary', () => post({ action: 'decide_approval', approval_id: a.id, decision: 'approved' })),
        btn('No', '', () => post({ action: 'decide_approval', approval_id: a.id, decision: 'rejected' }))], 'ask')),
      ...ideas.map(i => item(String(i.title || 'Idea'), stopped(i) ? 'stopped' : `idea · ${themeOf(i)}`, String(i.pitch || i.summary || i.detail || ''), [
        ...(stopped(i) ? [btn('Resume', '', () => post({ action: 'resume_project', project_id: '', idea_id: i.id, stopped: false }))]
          : [btn('Let him build it', 'primary', () => { if (post({ action: 'build_idea', idea_id: i.id })) T.toast(`Toto is building “${i.title}”. This can take a minute.`); })]),
        ...removeButtons('i:' + i.id, i, { idea_id: i.id })])),
    ];
    waitBox.replaceChildren(card('Waiting for your answer', waiting ? String(waiting) : '', waitKids,
      !T.connected ? 'Not connected.' : !ws ? 'Loading his workbench…' : 'Nothing is waiting. Toto is not working on anything you have not allowed.'));

    // his projects
    const workKids = projects.map(p => {
      const st = stopped(p);
      return item(String(p.title || 'Project'), `${st ? 'stopped · ' : ''}v${p.version || 1}${themeOf(p) ? ' · ' + themeOf(p) : ''}`, String(p.summary || p.tagline || ''), [
        btn('Open', 'primary', () => window.__onTotoDeepLink?.('workshop', p.id)),
        ...(st ? [btn('Resume', '', () => { if (post({ action: 'resume_project', project_id: p.id, idea_id: '', stopped: false })) T.toast(`“${p.title}” is unlocked.`); })]
          : [btn('Improve it once', '', () => { if (post({ action: 'revisit_project', project_id: p.id })) T.toast(`Toto is working on “${p.title}”. This can take a minute.`); }),
            btn('Stop', 'warn', () => { if (post({ action: 'stop_project', project_id: p.id, idea_id: '', stopped: true })) T.toast(`Stopped. “${p.title}” is locked until you resume it.`); })]),
        ...removeButtons('p:' + p.id, p, { project_id: p.id })], st ? 'stopped' : '');
    });
    workBox.replaceChildren(card('His projects', projects.length ? String(projects.length) : '', workKids,
      !T.connected ? 'Not connected.' : 'No projects. Ask him to make something below.'));

    // removed for good
    goneBox.replaceChildren(...(removed.length ? [card('Removed for good', String(removed.length), removed.slice().reverse().map(r =>
      item(r.title, '', gate ? 'Deleted. Toto will not think of it, ask about it or make it again.' : 'Deleted. If it ever comes back it is deleted again, and requests about it are refused.', [
        btn('Let him remake it', '', () => askFor(r.title, 'house_planner_utility')),
        btn('Lift the ban', 't-quiet', () => { allowAgain(r); render(); })])), '')] : []));
  }

  // ------------------------------------------------------------------ wiring: listen in on what the kept workshop module receives
  function take(data) {
    if (!data || data.ok === false) return;
    ws = data;
    enforce();
    render();
    T.emit('workshop', data);
  }
  const priorW = window.__onTotoWorkshop;
  window.__onTotoWorkshop = data => { try { priorW?.(data); } finally { take(data); } };
  const priorA = window.__onTotoWorkshopAction;
  window.__onTotoWorkshopAction = res => {
    try { priorA?.(res); } finally {
      if (res?.workshop) take(res.workshop);
      else if (res && res.ok !== false && res.action !== 'explain_why') bridge()?.fetchWorkshop?.();
    }
  };
  T.on('update', bundle => { if (bundle?.workshop) take(bundle.workshop); else render(); });
  T.on('connection', on => { if (!on) { ws = null; lockTries = 0; } sig = ''; render(); if (on) bridge()?.fetchWorkshop?.(); });
  T.on('screen', name => { if (name === 'make') { sig = ''; render(); if (T.connected) bridge()?.fetchWorkshop?.(); } else render(); });
  render();
})();
