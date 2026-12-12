// Toto Remote 3.2: the house cameras ("give him access to all the IP cameras in the house").
//   Live tab > House.  Add, test, name and remove cameras: Tapo, other TP-Link, Blink, or any camera with a stream.
//   Toto (with Meow doing the heavy looking) watches them and tells the app what each one sees.
//
// What this screen talks to: the house-cameras add-on on Toto.  His snapshot carries
//   brain.house_cameras = { enabled, watcher: "meow"|"toto"|"off", cameras: [{ id, kind, name, room, state, model,
//     last_seen, sees: [{ what, at }] }], blink: { state: "signed_out"|"need_pin"|"signed_in", account } }
// and the app sends camera_list, camera_find, camera_add, camera_rename, camera_remove, camera_watch,
// camera_blink_login, camera_blink_pin and camera_blink_logout.  Every answer carries the same `house_cameras`.
//
// Passwords: typed here by the owner, sent once to Toto over the app's own link, and forgotten by the app at once.
// They are never kept on the phone and Toto never sends one back.  If Toto does not have the add-on yet
// (no `house_cameras` in his snapshot) NOTHING is sent to him, so a password can never reach a part that
// does not know to keep it secret.
(() => {
  'use strict';
  const T = window.Toto;
  if (!T) return;
  const { el, $ } = T;
  const mount = $('house-cams');
  if (!mount) return;

  let st = null;            // Toto's last full answer
  let view = 'list';        // list | kind | tapo | tplink | other | blink | blink-pin | found | rename | remove
  let target = null;        // the camera a question is about
  let found = [];           // cameras Toto found on the network
  let draft = {};           // what is being typed (never stored)
  let waiting = '', waitTimer = null, lastErr = '', listAt = 0, note = '';

  const KIND = { tapo: 'Tapo', tplink: 'TP-Link', blink: 'Blink', other: 'Camera' };
  const STATE = { live: ['Watching', 'ok'], asleep: ['Asleep (battery)', 'warn'], alerts: ['Alerts only', 'warn'], offline: ['Offline', 'bad'], paused: ['Not watched', ''], checking: ['Checking…', ''] };
  const brief = () => (T.connected && T.brain && T.brain.house_cameras && T.brain.house_cameras.enabled ? T.brain.house_cameras : null);
  const shown = () => T.screen === 'live' && T.subs.live === 'house';
  const btn = (text, cls, fn) => { const b = el('button', { type: 'button', className: cls || '', text }); if (waiting) b.disabled = true; b.addEventListener('click', fn); return b; };
  const row = (...kids) => el('div', { className: 'row' }, ...kids);
  const back = () => btn('Back', '', () => go('list'));

  // 3.2.1: how long the page waits for each slow action (the app itself now waits up to 65 s for these).
  const WAIT_MS = { camera_add: 45000, camera_find: 20000, camera_blink_login: 68000, camera_blink_pin: 68000, camera_blink_logout: 30000 };

  function send(payload) {
    lastErr = ''; note = '';
    if (!brief()) { lastErr = 'Toto cannot watch house cameras yet.'; render(); return false; }
    if (!T.send(payload)) return false;
    waiting = payload.action;
    clearTimeout(waitTimer);
    waitTimer = setTimeout(() => { if (waiting) { waiting = ''; lastErr = 'Toto did not answer. Try again.'; render(); } }, WAIT_MS[payload.action] || 12000);
    render();
    return true;
  }
  function go(v, cam) { view = v; target = cam || null; draft = v === 'rename' && cam ? { name: cam.name || '', room: cam.room || '' } : {}; lastErr = ''; render(); }
  function field(key, label, opts) {
    const o = opts || {};
    const inp = el('input', { type: o.type || 'text', maxlength: String(o.max || 80), placeholder: o.hint || '', 'aria-label': label, autocomplete: 'off', autocapitalize: o.caps || 'off', spellcheck: 'false' });
    if (o.mode) inp.setAttribute('inputmode', o.mode);
    inp.value = draft[key] || '';
    inp.addEventListener('input', () => { draft[key] = inp.value; });
    return el('label', { className: 't-cam-field' }, el('span', { text: label }), inp);
  }
  const val = k => String(draft[k] || '').trim();

  function listView() {
    const kids = [];
    const cams = Array.isArray(st.cameras) ? st.cameras : [];
    kids.push(el('p', { text: cams.length ? (st.watcher === 'meow' ? 'Meow is watching these for Toto.' : st.watcher === 'toto' ? 'Toto is watching these himself, slowly, because Meow is not reachable.' : 'Nothing is watching the cameras right now.') : 'No house cameras yet. Add one and Toto will know what is going on in that room.' }));
    kids.push(row(btn('Add a camera', 'primary', () => go('kind')), btn('Find cameras', '', () => send({ action: 'camera_find' }))));
    for (const c of cams) {
      const s = STATE[c.state] || [T.nice(c.state || 'unknown'), ''];
      const sees = Array.isArray(c.sees) && c.sees.length ? c.sees.slice(0, 3).map(x => `${x.what}${Number.isFinite(x.at) ? ' ' + T.ago(Date.now() - x.at * 1000) : ''}`).join(' · ') : (c.state === 'live' ? 'Nothing moving.' : '');
      const acts = [];
      if (c.state === 'paused') acts.push(btn('Watch this', 'primary', () => send({ action: 'camera_watch', id: c.id, on: true })));
      else acts.push(btn('Stop watching', 't-quiet', () => send({ action: 'camera_watch', id: c.id, on: false })));
      acts.push(btn('Rename', 't-quiet', () => go('rename', c)), btn('Remove', 't-quiet danger', () => go('remove', c)));
      kids.push(el('div', { className: 't-item' },
        el('div', { className: 't-item-head' }, el('b', { text: c.name || 'Camera' }), el('span', { className: 't-tag ' + s[1], text: s[0] })),
        el('p', { text: [c.room, (KIND[c.kind] || 'Camera') + (c.model ? ' ' + c.model : '')].filter(Boolean).join(' · ') }),
        sees ? el('p', { className: 't-cam-sees', text: sees }) : null,
        el('div', { className: 't-item-actions' }, ...acts)));
    }
    const bl = st.blink || {};
    if (bl.state === 'signed_in') kids.push(el('p', { className: 't-hint', text: `Blink is signed in${bl.account ? ' as ' + bl.account : ''}. Blink only gives alerts and snapshots, about once a minute.` }), row(btn('Sign out of Blink', 't-quiet', () => send({ action: 'camera_blink_logout' }))));
    else if (bl.state === 'need_pin') kids.push(row(btn('Finish Blink sign-in', 'primary', () => go('blink-pin'))));
    kids.push(el('p', { className: 't-hint', text: 'Pictures are looked at live and never saved. Toto gets what a camera sees as words, not pictures.' }));
    return kids;
  }

  function formView() {
    if (view === 'kind') {
      const pick = (label, hint, v) => { const b = btn('', 't-cam-kind', () => go(v)); b.append(el('b', { text: label }), el('span', { text: hint })); return b; };
      return [el('strong', { text: 'What kind of camera?' }),
        pick('Tapo', 'Watched live on your own network.', 'tapo'),
        pick('Other TP-Link (Kasa, VIGI)', 'VIGI works like Tapo. Many Kasa models have no local stream.', 'tplink'),
        pick('Blink', 'Alerts and snapshots through Blink’s cloud. No live view.', 'blink'),
        pick('Any other camera', 'Anything with a stream address (RTSP) or ONVIF.', 'other'),
        row(back())];
    }
    if (view === 'tapo' || view === 'tplink') {
      const tapo = view === 'tapo';
      const add = () => {
        if (!val('host') || !val('username') || !draft.password) { lastErr = 'Fill in the address, the camera account name and its password.'; render(); return; }
        const p = { action: 'camera_add', kind: view, name: val('name') || (tapo ? 'Tapo camera' : 'TP-Link camera'), room: val('room'), host: val('host'), username: val('username'), password: draft.password };
        draft.password = '';
        send(p);
      };
      return [el('strong', { text: tapo ? 'Add a Tapo camera' : 'Add a TP-Link camera' }),
        el('p', { text: tapo ? 'First, in the Tapo app: open the camera, then Settings > Advanced Settings > Camera Account, and make a name and password. Type those here, not your Tapo login.' : 'The camera needs a local stream (RTSP or ONVIF) switched on in its own app, with a name and password for it.' }),
        field('name', 'Name', { hint: 'Front door', caps: 'words', max: 40 }), field('room', 'Room', { hint: 'Hallway', caps: 'words', max: 40 }),
        field('host', 'Address on your network', { hint: '192.0.2.12', mode: 'url' }),
        field('username', 'Camera account name'), field('password', 'Camera account password', { type: 'password' }),
        row(btn('Test and add', 'primary', add), back()),
        el('p', { className: 't-hint', text: tapo ? 'Battery Tapo cameras (C410, C420, C425, D230) cannot be watched live.' : 'Toto tries the camera first and only adds it if he gets a picture.' })];
    }
    if (view === 'other') {
      const add = () => {
        if (!val('url')) { lastErr = 'Type the stream address.'; render(); return; }
        const p = { action: 'camera_add', kind: 'other', name: val('name') || 'Camera', room: val('room'), url: val('url'), username: val('username'), password: draft.password || '' };
        draft.password = '';
        send(p);
      };
      return [el('strong', { text: 'Add any camera' }),
        el('p', { text: 'Type the camera’s stream address. Most cameras call it RTSP, and it starts with rtsp://' }),
        field('name', 'Name', { hint: 'Garage', caps: 'words', max: 40 }), field('room', 'Room', { hint: 'Garage', caps: 'words', max: 40 }),
        field('url', 'Stream address', { hint: 'rtsp://192.0.2.28:554/stream', mode: 'url', max: 200 }),
        field('username', 'User name (if it has one)'), field('password', 'Password (if it has one)', { type: 'password' }),
        row(btn('Test and add', 'primary', add), back())];
    }
    if (view === 'blink') {
      const go1 = () => {
        if (!val('email') || !draft.password) { lastErr = 'Type your Blink email and password.'; render(); return; }
        const p = { action: 'camera_blink_login', email: val('email'), password: draft.password };
        draft.password = '';
        send(p);
      };
      return [el('strong', { text: 'Sign in to Blink' }),
        el('p', { text: 'Blink cameras only work through Blink’s own cloud, so Toto has to sign in as you. Blink will email you a PIN to finish. Toto gets alerts and snapshots about once a minute, never a live view.' }),
        field('email', 'Blink email', { mode: 'email' }), field('password', 'Blink password', { type: 'password' }),
        row(btn('Sign in', 'primary', go1), back()),
        el('p', { className: 't-hint', text: 'This uses an unofficial way in. Blink can change it at any time, and then it stops until it is fixed.' })];
    }
    if (view === 'blink-pin') {
      const go2 = () => { if (val('pin')) send({ action: 'camera_blink_pin', pin: val('pin') }); };
      return [el('strong', { text: 'Type the PIN from Blink' }), el('p', { text: 'Blink has emailed or texted you a PIN.' }),
        field('pin', 'PIN', { mode: 'numeric', max: 10 }), row(btn('Finish', 'primary', go2), back())];
    }
    if (view === 'found') {
      const kids = [el('strong', { text: found.length ? 'Cameras on your network' : 'No cameras answered' }),
        el('p', { text: found.length ? 'Pick one to add it. You will still need its camera account.' : 'Cameras only answer when ONVIF is switched on. You can still add one by its address.' })];
      for (const f of found) {
        const k = f.kind === 'tapo' || f.kind === 'tplink' ? f.kind : 'other';
        kids.push(el('div', { className: 't-item' }, el('div', { className: 't-item-head' }, el('b', { text: f.model || f.name || 'Camera' }), f.added ? el('span', { className: 't-tag ok', text: 'Added' }) : null),
          el('p', { text: f.host || '' }),
          f.added ? null : el('div', { className: 't-item-actions' }, btn('Add this', 'primary', () => { go(k); draft = k === 'other' ? { url: f.url || ('rtsp://' + f.host + ':554/') } : { host: f.host, name: f.model || '' }; render(); }))));
      }
      kids.push(row(back()));
      return kids;
    }
    if (view === 'rename') {
      const save = () => { if (val('name')) send({ action: 'camera_rename', id: target.id, name: val('name'), room: val('room') }); };
      return [el('strong', { text: `Rename “${target.name}”` }), field('name', 'Name', { caps: 'words', max: 40 }), field('room', 'Room', { caps: 'words', max: 40 }), row(btn('Save', 'primary', save), back())];
    }
    return [el('strong', { text: `Remove “${target.name}”?` }),
      el('p', { text: 'Toto stops watching it and forgets its address and password. The camera itself is not changed.' }),
      row(btn('Remove', 'danger', () => send({ action: 'camera_remove', id: target.id })), back())];
  }

  function render() {
    const kids = [];
    if (!T.connected) kids.push(el('p', { text: 'Not connected to Toto.' }));
    else if (!brief() && !st) kids.push(el('p', { text: 'Toto cannot watch house cameras yet. That arrives with an add-on on Toto and a watcher on Meow, which are not installed yet. Nothing you type here is sent until then.' }));
    else if (!st) kids.push(el('p', { className: 't-hint', text: lastErr ? '' : 'Asking Toto…' }));
    else kids.push(...(view === 'list' ? listView() : formView()));
    if (waiting && st) kids.push(el('p', { className: 't-hint', text: waiting === 'camera_add' ? 'Toto is trying the camera…' : waiting === 'camera_find' ? 'Looking for cameras on your network…' : 'Asking Toto…' }));
    if (note) kids.push(el('p', { className: 't-cam-note', text: note }));
    if (lastErr) kids.push(el('p', { className: 't-locs-warn', text: lastErr }));
    mount.replaceChildren(...kids.filter(Boolean));
  }

  T.on('reply', res => {
    const act = (res && res.action) || '';
    if (waiting && (!res || res.ok === false || res.error)) {        // a refusal carries no action name
      waiting = ''; clearTimeout(waitTimer);
      lastErr = (res && res.error) || 'Toto could not do that.';
      render();
      return;
    }
    if (!act.startsWith('camera_')) return;
    waiting = ''; clearTimeout(waitTimer);
    if (res.house_cameras) { st = res.house_cameras; listAt = Date.now(); }
    if (act === 'camera_find') { found = Array.isArray(res.found) ? res.found : []; view = 'found'; target = null; }
    else if (act === 'camera_blink_login' && st && st.blink && st.blink.state === 'need_pin') { view = 'blink-pin'; draft = {}; }
    else if (act !== 'camera_list') { view = 'list'; target = null; draft = {}; note = res.message || ''; }
    render();
  });
  T.on('update', () => {
    if (!shown()) return;
    if (!waiting && brief() && (!st || (view === 'list' && Date.now() - listAt > 10000))) send({ action: 'camera_list' });
    else if (view === 'list' && !waiting) { if (brief() && st) st = Object.assign({}, st, { cameras: brief().cameras || st.cameras, watcher: brief().watcher || st.watcher }); render(); }
  });
  T.on('screen', () => { if (shown()) { if (brief() && !waiting) send({ action: 'camera_list' }); else render(); } else if (view !== 'list') { view = 'list'; draft = {}; } });
  T.on('connection', on => { if (!on) { st = null; waiting = ''; clearTimeout(waitTimer); view = 'list'; target = null; draft = {}; } render(); });
  $('live-subtabs')?.addEventListener('click', () => setTimeout(() => { if (shown()) { if (brief() && !waiting) send({ action: 'camera_list' }); else render(); } }, 0));
  render();
})();
