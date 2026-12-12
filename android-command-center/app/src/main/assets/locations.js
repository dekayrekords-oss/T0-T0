// Toto Remote 3.1.2: saved map locations ("save it as a location in case I take him somewhere").
//   A location = Toto's house map plus the places saved on it.  Toto keeps the copies himself
//   (the saved-locations add-on on the robot); this screen only asks him and shows what he says.
//   * Save this map as…        keep the map in use under a name
//   * Start a new map here…    Toto puts the map in use away under its name and starts a blank one
//   * Switch to…               Toto puts the map in use away and brings another one back
//   * Delete                   the saved copy is removed on Toto for good
// Swapping maps always asks first.  Nothing here drives Toto.
// If Toto does not have the add-on yet (his snapshot has no `locations` entry) nothing is sent to him.
(() => {
  'use strict';
  const T = window.Toto;
  if (!T) return;
  const { el, $ } = T;
  const panel = $('map-locations'), openBtn = $('map-locations-btn');
  if (!panel || !openBtn) return;

  let st = null;            // Toto's last full answer: { active, locations: [...], live_map, busy }
  let view = 'list';        // list | save | replace | new | switch | delete | rename
  let target = null;        // the saved location a question is about
  let draft = '';           // the name being typed
  let waiting = '';         // the action sent and not yet answered
  let waitTimer = null;
  let lastErr = '';
  let listAt = 0;           // when Toto last sent the full list

  const brief = () => (T.connected && T.brain && T.brain.locations && T.brain.locations.enabled ? T.brain.locations : null);
  const activeName = () => (st ? (st.active && st.active.name) || '' : (brief() && brief().active) || '');
  const norm = s => String(s || '').toLowerCase().replace(/['’]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const btn = (text, cls, fn) => { const b = el('button', { type: 'button', className: cls || '', text }); if (waiting) b.disabled = true; b.addEventListener('click', fn); return b; };
  const area = m2 => (T.metric ? `${Math.round(m2)} m²` : `${Math.round(m2 * 10.7639)} sq ft`);

  function send(payload) {
    lastErr = '';
    if (!T.send(payload)) return false;
    waiting = payload.action;
    clearTimeout(waitTimer);
    // 3.3: a map swap restarts part of Toto, and the app itself now waits up to 65 s for those four.
    const slow = ['location_new', 'location_switch', 'location_save', 'location_delete'].includes(payload.action);
    waitTimer = setTimeout(() => { if (waiting) { waiting = ''; lastErr = 'Toto did not answer. Try again.'; render(); } }, slow ? 70000 : 9000);
    render();
    return true;
  }
  function open() { panel.hidden = false; view = 'list'; target = null; lastErr = ''; if (brief()) send({ action: 'location_list' }); else render(); }
  function close() { panel.hidden = true; view = 'list'; target = null; render(); }
  function go(v, row) { view = v; target = row || null; draft = v === 'save' ? activeName() : v === 'rename' && row ? row.name : ''; lastErr = ''; render(); }

  function nameInput(placeholder, onEnter) {
    const inp = el('input', { type: 'text', maxlength: '40', placeholder, 'aria-label': 'Location name' });
    inp.value = draft;
    inp.addEventListener('input', () => { draft = inp.value; });
    inp.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); onEnter(); } });
    setTimeout(() => { try { inp.focus(); } catch (_) {} }, 30);
    return inp;
  }
  const row = (...kids) => el('div', { className: 'row' }, ...kids);
  const back = () => btn('Back', '', () => go('list'));

  function listView() {
    const kids = [];
    const using = activeName();
    kids.push(el('p', { text: using ? `Toto is using “${using}”.` : st.live_map ? 'The map Toto is using has no name yet. Save it to keep it.' : 'Toto has no map yet.' }));
    if (st.busy) kids.push(el('p', { className: 't-locs-warn', text: st.busy }));
    const saveBtn = btn('Save this map as…', 'primary', () => go('save'));
    if (!st.live_map) saveBtn.disabled = true;
    kids.push(row(saveBtn, btn('Start a new map here…', '', () => go('new'))));
    const rows = Array.isArray(st.locations) ? st.locations : [];
    if (!rows.length) kids.push(el('p', { className: 't-hint', text: 'Nothing saved yet.' }));
    for (const r of rows) {
      const facts = [];
      if (r.has_map) {
        facts.push(`${r.places} ${r.places === 1 ? 'place' : 'places'}`);
        if (Number.isFinite(r.mapped_m2)) facts.push(`${area(r.mapped_m2)} mapped`);
      } else facts.push('No map yet');
      if (Number.isFinite(r.saved_at)) facts.push(`saved ${T.ago(Date.now() - r.saved_at * 1000)}`);
      const actions = [];
      if (!r.active) actions.push(btn('Switch to this', 'primary', () => go('switch', r)));
      actions.push(btn('Rename', 't-quiet', () => go('rename', r)), btn('Delete', 't-quiet danger', () => go('delete', r)));
      kids.push(el('div', { className: 't-item' + (r.active ? ' ask' : '') },
        el('div', { className: 't-item-head' }, el('b', { text: r.name }), r.active ? el('span', { className: 't-tag ok', text: 'In use' }) : null),
        el('p', { text: facts.join(' · ') }),
        el('div', { className: 't-item-actions' }, ...actions)));
    }
    kids.push(el('p', { className: 't-hint', text: 'A location is the map and its saved places. Switching never loses a map: the one in use is put away first.' }));
    return kids;
  }

  function formView() {
    const using = activeName();
    const away = using ? `“${using}”` : 'the map in use (as “Unsaved map” with today’s date)';
    if (view === 'save') {
      const save = () => {
        const name = draft.trim();
        if (!name) return;
        const clash = (st.locations || []).find(r => !r.active && norm(r.name) === norm(name));
        if (clash) { go('replace', clash); draft = name; return; }
        send({ action: 'location_save', name });
      };
      return [el('strong', { text: 'Save this map as…' }), el('p', { text: 'Keeps the map Toto is using now, with its places, under this name.' }),
        nameInput('Name, e.g. Home', save), row(btn('Save', 'primary', save), back())];
    }
    if (view === 'replace') {
      return [el('strong', { text: `Replace “${target.name}”?` }), el('p', { text: `There is already a saved location called “${target.name}”. Replacing it keeps one older copy on Toto, one step back.` }),
        row(btn('Replace it', 'warn', () => send({ action: 'location_save', name: target.name, overwrite: true })), back())];
    }
    if (view === 'new') {
      const start = () => { const name = draft.trim(); if (name) send({ action: 'location_new', name, confirm: true }); };
      return [el('strong', { text: 'Start a new map here' }), el('p', { text: `Toto puts ${away} away and starts a blank map. Do this once he is in the new place.` }),
        nameInput('Name of the new place', start), row(btn('Start the new map', 'warn', start), back())];
    }
    if (view === 'switch') {
      return [el('strong', { text: `Switch to “${target.name}”?` }), el('p', { text: `Toto puts ${away} away and brings “${target.name}” back. Put him on his dock afterwards so he knows where he is.` }),
        row(btn('Switch', 'primary', () => send({ action: 'location_switch', name: target.name, confirm: true })), back())];
    }
    if (view === 'delete') {
      const live = !!target.active;
      return [el('strong', { text: `Delete “${target.name}”?` }),
        el('p', { text: live ? 'This is the map Toto is using now. Deleting it also wipes his live map. It cannot be undone.' : 'This deletes the saved map from Toto for good. It cannot be undone.' }),
        row(btn('Delete for good', 'danger', () => send(live ? { action: 'location_delete', name: target.name, confirm_live: true } : { action: 'location_delete', name: target.name })), back())];
    }
    const rename = () => { const name = draft.trim(); if (name && name !== target.name) send({ action: 'location_rename', name: target.name, new_name: name }); };
    return [el('strong', { text: `Rename “${target.name}”` }), nameInput('New name', rename), row(btn('Rename', 'primary', rename), back())];
  }

  function render() {
    const using = activeName();
    openBtn.textContent = using ? `Location: ${using}` : 'Locations';
    if (panel.hidden) return;
    const closeBtn = el('button', { type: 'button', className: 't-quiet', text: 'Close' });
    closeBtn.addEventListener('click', close);
    const kids = [el('div', { className: 't-locs-head' }, el('strong', { text: 'Locations' }), closeBtn)];
    if (!T.connected) kids.push(el('p', { text: 'Not connected to Toto.' }));
    else if (!brief() && !st) kids.push(el('p', { text: 'Toto can only keep one map for now. Saved locations arrive with an add-on on Toto (step 1 of the plan), which is not installed yet.' }));
    else if (!st) kids.push(el('p', { className: 't-hint', text: lastErr ? '' : 'Asking Toto…' }));
    else kids.push(...(view === 'list' ? listView() : formView()));
    if (waiting && st) kids.push(el('p', { className: 't-hint', text: 'Asking Toto…' }));
    if (lastErr) kids.push(el('p', { className: 't-locs-warn', text: lastErr }));
    panel.replaceChildren(...kids.filter(Boolean));
  }

  openBtn.addEventListener('click', () => { if (panel.hidden) open(); else close(); });
  T.on('reply', res => {
    const act = (res && res.action) || '';
    if (waiting && (!res || res.ok === false || res.error)) {        // a refusal carries no action name
      waiting = ''; clearTimeout(waitTimer);
      lastErr = (res && res.error) || 'Toto could not do that.';
      render();
      return;
    }
    if (!act.startsWith('location_')) return;
    waiting = ''; clearTimeout(waitTimer);
    if (res.locations) { st = res.locations; listAt = Date.now(); }
    if (act !== 'location_list') { view = 'list'; target = null; }
    render();
  });
  T.on('update', () => {
    if (!panel.hidden && !waiting && brief() && (!st || (view === 'list' && Date.now() - listAt > 10000))) send({ action: 'location_list' });
    else if (panel.hidden) render();
  });
  T.on('connection', on => { if (!on) { st = null; waiting = ''; clearTimeout(waitTimer); view = 'list'; target = null; } render(); });
  render();
})();
