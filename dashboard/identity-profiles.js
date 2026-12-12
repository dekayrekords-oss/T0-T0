/* Explicit approved profiles only. No camera matching or model-driven writes. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const form = byId('profile-form');
  if (!form) return;
  const name = byId('profile-name'), kind = byId('profile-kind');
  const role = byId('profile-role'), description = byId('profile-description');
  const permission = byId('profile-permission'), result = byId('profile-result');
  const list = byId('profile-list'), reload = byId('profile-reload');
  const cancel = byId('profile-cancel'), save = byId('profile-save');
  let data = null, editing = null, busy = false, reloadRequired = false;
  const endpoint = '/api/companion/profiles';
  function valid(value) {
    return value && Number.isSafeInteger(value.revision) && value.revision >= 0 &&
      value.recognition_available === false && value.current_speaker_identity === 'unknown' &&
      value.profile_is_presence_evidence === false && Array.isArray(value.profiles) &&
      value.profiles.length <= 32 && new Set(value.profiles.map(p => p && p.id)).size === value.profiles.length &&
      value.profiles.every(p => p && /^[a-f0-9]{32}$/.test(p.id) && typeof p.name === 'string' &&
        p.name.length > 0 && p.name.length <= 60 && typeof p.description === 'string' &&
        p.description.length <= 240 && ['person','cat','dog','animal'].includes(p.kind) &&
        ['owner','visitor','household_pet','visiting_pet'].includes(p.role) && p.recognition_enrolled === false);
  }
  function controls() {
    const unavailable = busy || !data || reloadRequired;
    save.disabled = unavailable;
    kind.disabled = busy || !!editing;
    role.disabled = busy || !!editing || kind.value === 'person';
    name.disabled = description.disabled = permission.disabled = busy;
    cancel.disabled = busy;
    reload.disabled = busy;
    list.querySelectorAll('button').forEach(button => { button.disabled = unavailable; });
  }
  function clear() {
    editing = null; name.value = ''; description.value = '';
    kind.value = 'person'; role.value = 'visitor'; permission.checked = false;
    save.textContent = 'Save approved profile'; controls();
  }
  function chooseKind() {
    if (!editing) role.value = kind.value === 'person' ? 'visitor' : 'household_pet';
    controls();
  }
  function render() {
    list.replaceChildren();
    for (const profile of data.profiles) {
      const row = document.createElement('div');
      const label = document.createElement('p');
      label.textContent = `${profile.name} · ${profile.kind} · ${profile.role.replaceAll('_', ' ')}${profile.description ? ' — ' + profile.description : ''}`;
      const edit = document.createElement('button'); edit.type = 'button'; edit.textContent = 'Edit';
      edit.onclick = () => {
        if (busy || reloadRequired) return;
        editing = profile.id; name.value = profile.name; kind.value = profile.kind;
        role.value = profile.role; description.value = profile.description;
        permission.checked = false; save.textContent = 'Save profile changes'; controls(); name.focus();
      };
      const forget = document.createElement('button'); forget.type = 'button'; forget.textContent = 'Forget';
      forget.onclick = () => {
        if (busy || reloadRequired) return;
        if (!permission.checked) { result.textContent = 'Confirm permission before forgetting a profile.'; return; }
        if (window.confirm(`Forget the saved profile for ${profile.name}? This does not delete photographs or enrollments in other systems.`)) {
          mutate({action:'forget', id:profile.id});
        }
      };
      row.append(label, edit, forget); list.append(row);
    }
    if (!data.profiles.length) { const empty = document.createElement('p'); empty.textContent = 'No approved profiles saved.'; list.append(empty); }
    controls();
  }
  async function request(options) {
    const response = await fetch(endpoint, {credentials:'same-origin', cache:'no-store',
      signal:AbortSignal.timeout(8000), ...options});
    if (!response.ok) throw new Error(response.status === 409 ?
      'Profiles changed elsewhere. Draft retained; reload before making a new save.' :
      'Profile request failed. Draft retained. Reload to check saved records before trying again.');
    const value = await response.json();
    if (!valid(value)) throw new Error('Profile response unverified. Reload to check saved records.');
    return value;
  }
  async function load() {
    if (busy) return;
    busy = true; controls();
    try {
      data = await request({}); reloadRequired = false; render();
      // A reload never discards the operator's unsaved draft. If its profile
      // was deleted elsewhere it cannot be silently recreated as a new person.
      if (editing && !data.profiles.some(p => p.id === editing)) {
        reloadRequired = true;
        result.textContent = 'This profile was removed elsewhere. Draft retained; cancel it to add a new profile.';
      } else result.textContent = 'Approved profiles loaded. These do not identify anyone currently present.';
    } catch (error) {
      reloadRequired = true; result.textContent = error.message;
    } finally { busy = false; controls(); }
  }
  async function mutate(change) {
    if (busy || !data || reloadRequired || !permission.checked) return;
    busy = true; controls();
    try {
      data = await request({method:'POST', headers:{'Content-Type':'application/json', 'X-Toto-Request':'1'},
        body:JSON.stringify({...change, revision:data.revision, consent:true})});
      clear(); render(); result.textContent = 'Approved profile change saved. Recognition is not enrolled.';
    } catch (error) {
      reloadRequired = true; result.textContent = error.message;
    } finally { permission.checked = false; busy = false; controls(); }
  }
  form.onsubmit = event => {
    event.preventDefault();
    if (!permission.checked) { result.textContent = 'Confirm permission to save these details.'; return; }
    const change = {action:editing ? 'edit' : 'add', name:name.value.trim(), description:description.value.trim()};
    if (editing) change.id = editing;
    else { change.kind = kind.value; change.role = kind.value === 'person' ? 'visitor' : role.value; }
    return mutate(change);
  };
  kind.onchange = chooseKind;
  cancel.onclick = () => {
    if (busy) return;
    clear();
    // Cancel is not permission to trust a failed write; reload still required.
    if (reloadRequired) load();
  };
  reload.onclick = load;
  controls(); load();
})();
