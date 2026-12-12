(() => {
  'use strict';
  const el = id => document.getElementById(id);
  if (!el('conversation-api-form')) return;
  const profiles = {
    openrouter: {label:'OpenRouter', form:'conversation-api-form', key:'conversation-api-key',
      model:'conversation-model', paid:'conversation-allow-paid', note:'conversation-key-note',
      store:'conversation-store', save:'conversation-save', remove:'conversation-remove'},
    openai: {label:'OpenAI', form:'conversation-openai-form', key:'conversation-openai-api-key',
      model:'conversation-openai-model', paid:'conversation-openai-allow-paid', note:'conversation-openai-key-note',
      store:'conversation-openai-store', save:'conversation-openai-save', remove:'conversation-openai-remove'}
  };
  const status = el('conversation-api-status');
  let busy = false, loaded = false;
  function clearKeys() {
    Object.values(profiles).forEach(p => {el(p.key).value = '';});
  }
  function lock(value) {
    busy = value;
    Object.values(profiles).forEach(p => {
      ['key','model','paid','store','save','remove'].forEach(field => {el(p[field]).disabled = value || !loaded;});
    });
    el('conversation-local').disabled = value || !loaded;
  }
  function show(data) {
    if (!data || !data.profiles || !['jetson','openrouter','openai'].includes(data.provider)) throw Error('Invalid settings response');
    for (const [name,p] of Object.entries(profiles)) {
      const profile = data.profiles[name];
      if (!profile || typeof profile.key_saved !== 'boolean' || typeof profile.model !== 'string' ||
          typeof profile.allow_paid !== 'boolean') throw Error('Invalid settings response');
      el(p.model).value = profile.model;
      el(p.paid).checked = profile.allow_paid;
      el(p.note).textContent = profile.key_saved ? 'A ' + p.label + ' key is saved. Leave blank to keep it.' : 'No ' + p.label + ' key saved.';
    }
    status.textContent = data.provider === 'jetson' ? 'Toto is using local Jetson chat.' :
      profiles[data.provider].label + ' enabled for the next spoken turn: ' + data.profiles[data.provider].model + '.';
    if (typeof data.test_seconds === 'number') status.textContent += ' Text test: ' + data.test_seconds.toFixed(2) + ' seconds. Voice timing is separate.';
    if (data.saved && profiles[data.saved_provider]) {
      const label = profiles[data.saved_provider].label;
      status.textContent = label + ' key saved. ' + status.textContent;
      if (data.test_error) status.textContent += ' Test failed: ' + data.test_error + '. The key is still saved.';
      else if (!data.tested) status.textContent += ' Use Save, test & use when ready to activate it.';
    }
    const summary = el('dashboard-chat-provider');
    if (summary) summary.textContent = data.provider === 'jetson' ? 'Selected: local Jetson' : 'Selected: ' + profiles[data.provider].label + ' · ' + data.profiles[data.provider].model;
    for (const [name,p] of Object.entries(profiles)) {
      const badge = el('provider-badge-' + name);
      if (badge) badge.textContent = data.provider === name ? 'Selected for spoken chat' : data.profiles[name].key_saved ? 'Key saved · not selected' : 'No key saved';
    }
    loaded = true;
  }
  async function request(payload) {
    if (busy) return;
    lock(true);
    status.textContent = payload ? (payload.action === 'save' ? 'Testing your key and model…' : 'Saving…') : 'Loading conversation settings…';
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 20000);
    try {
      const options = {credentials:'same-origin', cache:'no-store', signal:abort.signal};
      if (payload) Object.assign(options, {method:'POST', headers:{'Content-Type':'application/json', 'X-Toto-Request':'1'}, body:JSON.stringify(payload)});
      const response = await fetch('/api/conversation/settings', options);
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'Conversation settings unavailable');
      show(data);
      if (payload && profiles[payload.provider]) el(profiles[payload.provider].key).value = '';
    } catch (error) {
      const summary = el('dashboard-chat-provider');
      if (summary) summary.textContent = 'Conversation provider unavailable';
      status.textContent = error.name === 'AbortError' ? 'Request timed out. Your entry is still here; retry when Toto is connected.' :
        error.message === 'Failed to fetch' ? 'Could not reach Toto. Your entry is still here; retry when he is connected.' : error.message;
    } finally {
      clearTimeout(timer);
      if (payload) delete payload.api_key;
      lock(false);
    }
  }
  for (const [name,p] of Object.entries(profiles)) {
    function submit(action) {
      if (busy || !loaded) return;
      const payload = {action, provider:name, model:el(p.model).value.trim(), allow_paid:el(p.paid).checked};
      if (el(p.key).value.trim()) payload.api_key = el(p.key).value.trim();
      request(payload);
    }
    el(p.form).addEventListener('submit', event => {event.preventDefault(); submit('save');});
    el(p.store).addEventListener('click', () => submit('store'));
    el(p.remove).addEventListener('click', () => request({action:'remove', provider:name}));
  }
  el('conversation-local').addEventListener('click', () => request({action:'local'}));
  const panel = el('conversation-api-settings');
  function reveal() {
    if (window.location.hash === '#conversation-api-settings') panel.open = true;
  }
  el('conversation-settings-link').addEventListener('click', () => {
    window.location.hash = 'conversation-api-settings';
    panel.open = true;
    panel.scrollIntoView({behavior:'smooth', block:'start'});
  });
  window.addEventListener('hashchange', reveal);
  window.addEventListener('pagehide', clearKeys);
  reveal();
  request();
})();
