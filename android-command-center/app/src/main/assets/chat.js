// Toto Remote 3.1: the Chat screen.
//   A plain conversation with Toto (your words on the right, his on the left), kept on this phone.
//   When Toto wants to make or do something he asks here, and nothing happens until you answer.
//   "Mind" opens a live stream of what he is thinking, hearing, seeing and saying.
(() => {
  'use strict';
  const T = window.Toto;
  if (!T) return;
  const { el, $ } = T, bridge = T.bridge, fin = Number.isFinite;
  const chatShown = () => T.screen === 'chat' && !document.hidden;

  // ------------------------------------------------------------------ stored conversation
  const KEY = 'toto.chat.v1', MAX = 200;
  let msgs = [];            // {id, role: me|toto|ask|note, text, ts, meta, ask: {kind, ref, state}, title}
  try { const raw = JSON.parse(localStorage.getItem(KEY) || '[]'); if (Array.isArray(raw)) msgs = raw.filter(m => m && typeof m.role === 'string'); } catch (_) {}
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(msgs.slice(-MAX))); } catch (_) {} };
  let seq = Date.now();
  const box = $('chat-box'), empty = $('chat-empty'), input = $('chat-input-ui'), sendBtn = $('chat-send');
  let waiting = 0, waitTimer = null, unread = 0, reveal = null;

  const clock = ts => { try { return new Date(ts).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); } catch (_) { return ''; } };
  const dayLabel = ts => {
    const d = new Date(ts), now = new Date(), y = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (d.toDateString() === now.toDateString()) return 'Today';
    if (d.toDateString() === y.toDateString()) return 'Yesterday';
    try { return d.toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' }); } catch (_) { return ''; }
  };
  // **bold** and `code` only; everything else is shown exactly as Toto wrote it
  function rich(text) {
    const out = [], re = /\*\*([^*\n]+)\*\*|`([^`\n]+)`/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) out.push(document.createTextNode(text.slice(last, m.index)));
      out.push(m[1] !== undefined ? el('b', { text: m[1] }) : el('code', { text: m[2] }));
      last = re.lastIndex;
    }
    if (last < text.length) out.push(document.createTextNode(text.slice(last)));
    return out;
  }
  const nearBottom = () => box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  const toBottom = () => { box.scrollTop = box.scrollHeight; };

  function askActions(m, holder) {
    const st = m.ask.state;
    if (st !== 'waiting') {
      holder.replaceChildren(el('small', { className: 't-meta ' + (st === 'allowed' ? 'ok' : ''), text:
        st === 'allowed' ? `You said yes · ${clock(m.ask.at || m.ts)}` : st === 'declined' ? `You said no · ${clock(m.ask.at || m.ts)}` : 'No longer waiting' }));
      return;
    }
    const yes = el('button', { type: 'button', className: 't-yes', text: m.ask.kind === 'approval' ? 'Approve' : 'Yes, go ahead' });
    const no = el('button', { type: 'button', className: 't-no', text: 'Not now' });
    yes.addEventListener('click', () => answerAsk(m, true));
    no.addEventListener('click', () => answerAsk(m, false));
    holder.replaceChildren(yes, no);
  }
  function node(m) {
    if (m.role === 'me') return el('div', { className: 't-msg me', 'data-id': m.id }, el('div', { className: 't-bubble', text: m.text }));
    if (m.role === 'note') return el('div', { className: 't-msg note', 'data-id': m.id, text: m.text });
    const body = el('div', { className: 't-body' });
    if (m.role === 'ask') {
      const actions = el('div', { className: 't-ask-actions' });
      askActions(m, actions);
      body.append(el('span', { className: 't-asklabel', text: m.ask.kind === 'approval' ? 'Toto needs your approval' : 'Toto is asking you' }),
        el('b', { className: 't-asktitle', text: m.title || 'A new idea' }), el('div', { className: 't-text' }, ...rich(m.text || '')), actions);
    } else {
      body.append(el('div', { className: 't-text' }, ...rich(m.text || '')));
      body.append(el('small', { className: 't-meta', text: [m.meta, clock(m.ts)].filter(Boolean).join(' · ') }));
    }
    return el('div', { className: 't-msg toto' + (m.role === 'ask' ? ' ask' : '') + (m.bad ? ' bad' : ''), 'data-id': m.id }, el('div', { className: 't-ava', text: 'T' }), body);
  }
  function renderAll() {
    const kids = [];
    let lastDay = '';
    for (const m of msgs) {
      const d = dayLabel(m.ts);
      if (d !== lastDay) { kids.push(el('div', { className: 't-day', text: d })); lastDay = d; }
      kids.push(node(m));
    }
    empty.hidden = msgs.length > 0;
    box.replaceChildren(empty, ...kids);
    showWaiting();
    toBottom();
  }
  function add(m, quiet) {
    m.id = m.id || `m${++seq}`; m.ts = m.ts || Date.now();
    const stick = nearBottom() || m.role === 'me';
    const prev = msgs[msgs.length - 1];
    msgs.push(m);
    if (msgs.length > MAX) msgs = msgs.slice(-MAX);
    save();
    empty.hidden = true;
    if (!prev || dayLabel(prev.ts) !== dayLabel(m.ts)) box.insertBefore(el('div', { className: 't-day', text: dayLabel(m.ts) }), $('chat-waiting'));
    const n = node(m);
    box.insertBefore(n, $('chat-waiting'));
    if (stick) toBottom();
    if (!quiet && m.role !== 'me' && m.role !== 'note' && !chatShown()) { unread++; dots(); }
    return n;
  }
  function showWaiting() {
    let w = $('chat-waiting');
    if (waiting > 0 && !w) {
      w = el('div', { className: 't-msg toto', id: 'chat-waiting' }, el('div', { className: 't-ava', text: 'T' }),
        el('div', { className: 't-dots', 'aria-label': 'Toto is thinking' }, el('i'), el('i'), el('i')));
      box.appendChild(w);
      toBottom();
    } else if (waiting <= 0 && w) w.remove();
    sendBtn.disabled = waiting > 0;
    sendBtn.classList.toggle('busy', waiting > 0);
  }
  function dots() {
    const pending = msgs.some(m => m.role === 'ask' && m.ask.state === 'waiting');
    const d = $('nav-chat-dot');
    if (d) d.hidden = !(pending || unread > 0) || T.screen === 'chat';
  }

  // ------------------------------------------------------------------ talking
  function sendChat(text) {
    const txt = String(text || '').trim();
    if (!txt) return false;
    if (!T.connected) { T.toast('Not connected to Toto.', true); return false; }
    if (waiting > 0) { T.toast('Toto is still answering the last one.'); return false; }
    const b = bridge();
    if (!b || typeof b.sendChatMessage !== 'function') { T.toast('Chat only works inside the Android app.', true); return false; }
    finishReveal();
    add({ role: 'me', text: txt });
    waiting = 1;
    clearTimeout(waitTimer);
    waitTimer = setTimeout(() => { if (waiting > 0) { waiting = 0; showWaiting(); add({ role: 'toto', bad: true, text: 'I did not get an answer back. Check the connection and ask me again.' }); } }, 100000);
    showWaiting();
    b.sendChatMessage(txt);
    return true;
  }
  window.TotoUI.sendChat = sendChat;
  T.sendChat = sendChat;

  function badgeFor(res) {
    const model = String(res.model || '').trim(), prov = String(res.provider || '').trim(), tier = String(res.tier || '').trim();
    if (!model && !prov) return '';
    const short = model.split('/').pop();
    let badge;
    if (tier === 'cloud') badge = `${short || 'cloud'} · cloud`;
    else if (prov === 'meow_lion' || (tier === 'local' && !prov.includes('jetson'))) badge = `${short || 'local'} · Meow`;
    else if (tier === 'jetson' || prov.includes('jetson')) badge = `${short || 'local'} · on Toto`;
    else badge = [short, prov || tier].filter(Boolean).join(' · ');
    if (res.fallback_used) badge += ' (backup brain)';
    return badge;
  }
  function finishReveal() {
    if (!reveal) return;
    clearInterval(reveal.timer);
    reveal.target.replaceChildren(...rich(reveal.text));
    reveal = null;
  }
  window.__onTotoChatReply = payload => {
    if (!payload) return;
    clearTimeout(waitTimer);
    waiting = 0; showWaiting();
    const res = typeof payload === 'string' ? { ok: false, reply: payload } : payload;
    const reply = String(res.reply || (res.error ? `Toto error: ${res.error}` : '')).trim();
    if (!reply) return;
    finishReveal();
    const badge = badgeFor(res);
    const m = { role: 'toto', text: reply, meta: badge, bad: res.ok === false };
    const n = add(m);
    if (badge) { $('chat-model').textContent = badge; lastBadge = badge; }
    // the words appear quickly, a few at a time, instead of all at once
    const target = n.querySelector('.t-text');
    if (chatShown() && reply.length > 24 && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      const step = Math.max(2, Math.ceil(reply.length / 45));
      let shown = 0;
      target.textContent = '';
      reveal = { target, text: reply, timer: setInterval(() => {
        shown = Math.min(reply.length, shown + step);
        const stick = nearBottom();
        target.textContent = reply.slice(0, shown);
        if (stick) toBottom();
        if (shown >= reply.length) finishReveal();
      }, 22) };
    }
    if (res.ok !== false && T.connected) bridge()?.fetchModelsConfig?.();
  };

  $('chat-form-ui').addEventListener('submit', e => {
    e.preventDefault();
    if (sendChat(input.value)) { input.value = ''; grow(); }
  });
  function grow() { input.style.height = 'auto'; input.style.height = Math.min(140, input.scrollHeight) + 'px'; }
  input.addEventListener('input', grow);
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('chat-form-ui').requestSubmit(); }
  });
  document.querySelectorAll('[data-prompt]').forEach(b => b.addEventListener('click', () => { T.showScreen('chat'); sendChat(b.dataset.prompt); }));
  $('chat-aloud').addEventListener('click', () => {
    const txt = input.value.trim();
    if (!txt) { T.toast('Type the words first, then tap the speaker to have Toto say them out loud.'); input.focus(); return; }
    if (T.send({ action: 'speak_phrase', text: txt, motif: 'happy' })) {
      add({ role: 'note', text: `You had Toto say out loud: “${txt}”` });
      input.value = ''; grow();
    }
  });
  $('chat-new').addEventListener('click', () => {
    if (!msgs.length) return;
    finishReveal();
    const old = msgs;
    msgs = msgs.filter(m => m.role === 'ask' && m.ask.state === 'waiting');     // an unanswered question stays until you answer it
    save(); renderAll();
    T.toast(old.length === msgs.length ? 'Nothing to clear.' : 'New chat. The old one was cleared from this phone.');
  });

  // ------------------------------------------------------------------ Toto asking for permission, as part of the conversation
  let workshop = null;
  function answerAsk(m, yes) {
    if (!T.connected) { T.toast('Not connected to Toto.', true); return; }
    const b = bridge();
    if (!b?.postWorkshopAction) { T.toast('This only works inside the Android app.', true); return; }
    b.postWorkshopAction(JSON.stringify(m.ask.kind === 'approval'
      ? { action: 'decide_approval', approval_id: m.ask.ref, decision: yes ? 'approved' : 'rejected' }
      : { action: 'decide_request', request_id: m.ask.ref, decision: yes ? 'accepted' : 'declined' }));
    m.ask.state = yes ? 'allowed' : 'declined'; m.ask.at = Date.now();
    save();
    const n = box.querySelector(`[data-id="${m.id}"] .t-ask-actions`);
    if (n) askActions(m, n);
    dots();
  }
  function syncAsks() {
    if (!T.connected) return;
    const reqs = [], seen = new Set();
    const push = (kind, r) => { if (r && r.id && !seen.has(kind + r.id)) { seen.add(kind + r.id); reqs.push({ kind, r }); } };
    for (const r of Array.isArray(workshop?.pending_requests) ? workshop.pending_requests : []) push('request', r);
    for (const r of Array.isArray(workshop?.requests) ? workshop.requests : []) if (r.status === 'pending') push('request', r);
    const latest = T.brain?.workshop_summary?.latest_pending_request;
    if (latest && (!latest.status || latest.status === 'pending')) push('request', latest);
    for (const a of Array.isArray(workshop?.pending_approvals) ? workshop.pending_approvals : []) push('approval', a);
    for (const a of Array.isArray(workshop?.approvals) ? workshop.approvals : []) if (a.status === 'pending_approval') push('approval', a);
    let changed = false;
    for (const { kind, r } of reqs) {
      if (T.isRemoved?.(r.title, r.project_id || r.idea_id)) continue;       // removed for good: make.js says no for you
      const have = msgs.find(m => m.role === 'ask' && m.ask.kind === kind && m.ask.ref === r.id);
      if (!have) add({ role: 'ask', title: String(r.title || 'A new idea'), text: String(r.detail || ''), ask: { kind, ref: r.id, state: 'waiting' } });
    }
    // anything answered somewhere else (the dashboard, his own timeout) stops waiting here too
    if (workshop) {
      for (const m of msgs) {
        if (m.role !== 'ask' || m.ask.state !== 'waiting') continue;
        if (!seen.has(m.ask.kind + m.ask.ref)) {
          const all = m.ask.kind === 'approval' ? workshop.approvals : workshop.requests;
          const now = (Array.isArray(all) ? all : []).find(x => x.id === m.ask.ref);
          const s = String(now?.status || '');
          m.ask.state = /accept|approv/.test(s) ? 'allowed' : /declin|reject/.test(s) ? 'declined' : 'gone';
          m.ask.at = Date.now(); changed = true;
          const n = box.querySelector(`[data-id="${m.id}"] .t-ask-actions`);
          if (n) askActions(m, n);
        }
      }
    }
    if (changed) save();
    dots();
  }
  T.on('workshop', data => { workshop = data; syncAsks(); });

  // ------------------------------------------------------------------ Toto's mind
  const MKEY = 'toto.mind.v1', MMAX = 160;
  let stream = [];          // newest first: {k, ts (ms), kind, text, sub}
  try { const raw = JSON.parse(localStorage.getItem(MKEY) || '[]'); if (Array.isArray(raw)) stream = raw.filter(x => x && x.text).slice(0, MMAX); } catch (_) {}
  let streamDirty = true, saveMindAt = 0;
  const last = { think: stream.find(s => s.kind === 'think')?.text || '', heard: '', said: '', mood: '', doing: '', sees: new Map() };
  const ICON = { think: '💭', hear: '👂', say: '🗣️', see: '👁️', mood: '🎭', do: '⚙️', ask: '🙋' };
  function note(kind, text, sub, ts, k) {
    text = String(text || '').trim();
    if (!text) return;
    k = k || `${kind}:${text}`;
    if (stream.slice(0, 12).some(s => s.k === k)) return;
    stream.unshift({ k, ts: ts || Date.now(), kind, text: text.slice(0, 400), sub: sub ? String(sub).slice(0, 200) : '' });
    stream.sort((a, b) => b.ts - a.ts);
    if (stream.length > MMAX) stream.length = MMAX;
    streamDirty = true;
    if (Date.now() - saveMindAt > 8000) { saveMindAt = Date.now(); try { localStorage.setItem(MKEY, JSON.stringify(stream.slice(0, 80))); } catch (_) {} }
  }
  const mindOpen = () => !$('mind-modal').hidden;
  function renderStream() {
    if (!mindOpen() || T.screen !== 'chat') return;
    const list = $('mind-stream-list');
    if (streamDirty) {
      streamDirty = false;
      const atTop = list.scrollTop < 30;
      list.replaceChildren(...(stream.length ? stream.slice(0, 90).map((s, i) => el('div', { className: `t-thought ${s.kind}` + (i === 0 ? ' new' : '') },
        el('i', { text: ICON[s.kind] || '•' }),
        el('div', {}, el('span', { text: s.text }), s.sub ? el('small', { text: s.sub }) : null, el('time', { 'data-ts': String(s.ts), text: T.ago(Date.now() - s.ts) }))))
        : [el('p', { className: 't-hint', text: T.connected ? 'Nothing yet. His thoughts will show up here as they come.' : 'Connect to Toto to see what he is thinking.' })]));
      if (atTop) list.scrollTop = 0;
    } else list.querySelectorAll('time[data-ts]').forEach(t => { t.textContent = T.ago(Date.now() - Number(t.dataset.ts)); });
  }
  function renderMind() {
    const brain = T.brain, on = T.connected && !!brain;
    document.querySelectorAll('.t-pulse').forEach(p => p.classList.toggle('on', on));
    $('mind-stream-live').textContent = on ? 'live' : 'paused';
    $('mind-stream-live').className = on ? 'ok' : '';
    if (!on) { $('mind-ticker-text').textContent = 'Not connected. His last thoughts are kept below.'; renderStream(); return; }
    const mind = brain.mind || {};
    const thinking = String(mind.thinking_now || (Array.isArray(brain.thoughts) && brain.thoughts[0]) || 'Watching the room.');
    const wants = String(mind.wants_to_do || '');
    $('home-thinking-now').textContent = thinking;
    $('home-wants-now').textContent = wants || 'Nothing in particular.';
    $('home-why-now').textContent = mind.why ? `Why: ${mind.why}` : '';
    $('mind-ticker-text').textContent = thinking;
    const mood = String(mind.mood_label || brain.mood?.state || '');
    const doing = String(mind.activity || '').replace(/_/g, ' ');
    $('mind-mood-pill').textContent = `${mood || 'Mood —'}${doing ? ' · ' + doing : ''}`;
    const music = brain.music || mind.music || {}, mp = $('mind-music-pill');
    mp.classList.toggle('music-on', music.music_playing === true);
    mp.textContent = music.music_playing === true ? `🎵 ${music.bpm ? Math.round(music.bpm) + ' BPM' : 'Music'}` : 'Music idle';
    const ws = brain.workshop_summary || {};
    $('sheet-worker-pill').textContent = T.sanctuary ? 'Mind on Meow Lion' : ((ws.worker_mode === 'meow' || ws.meow_online) ? 'Workbench · Meow online' : 'Workbench · on Toto');
    $('sheet-tether-pill').textContent = T.sanctuary ? 'Virtual body' : !T.hasTether ? 'Wheels —' : T.tethered ? 'Wheels locked' : 'Wheels free';
    const heard = String(brain.audio_listener?.last_transcript || '').trim();
    $('sheet-mic-pill').textContent = heard ? '🎤 ' + heard.slice(0, 40) : 'Mic · listening';

    // feed the stream: his own thoughts first, then what he heard, said, noticed and felt
    for (const it of (Array.isArray(mind.thought_stream) ? mind.thought_stream.slice(0, 24) : [])) {
      if (!it || !it.thinking_now) continue;
      const ts = fin(it.ts) ? it.ts * 1000 : Date.now();
      note('think', it.thinking_now, it.wants_to_do ? `Wants: ${it.wants_to_do}` : '', ts, `t:${it.id || ts}:${String(it.thinking_now).slice(0, 40)}`);
    }
    if (thinking && thinking !== last.think) { last.think = thinking; if (!stream.slice(0, 30).some(s => s.kind === 'think' && s.text === thinking)) note('think', thinking, wants ? `Wants: ${wants}` : ''); }
    if (heard && heard !== last.heard) { if (last.heard !== '' || stream.length) note('hear', `Heard: “${heard}”`); last.heard = heard; }
    const said = String(brain.iphone_telemetry?.last_speech || '').trim();
    if (said && said !== last.said) { if (last.said !== '' || stream.length) note('say', `Said: “${said}”`); last.said = said; }
    if (mood && mood !== last.mood) { if (last.mood) note('mood', `Feeling ${mood}`, `was ${last.mood}`); last.mood = mood; }
    if (doing && doing !== last.doing) { if (last.doing) note('do', `Now: ${doing}`); last.doing = doing; }
    const now = Date.now();
    for (const o of (T.seesNow ? T.seesNow() : [])) {
      if (o.cls !== 'cat' && o.cls !== 'person' && o.cls !== 'warn' && o.cls !== 'sign') continue;
      const was = last.sees.get(o.name);
      if (!was || now - was > 90000) note('see', `${o.cls === 'warn' ? 'Something in the way' : o.cls === 'sign' ? 'Hand signal' : 'Sees'}: ${o.name}`, o.sub, now, `see:${o.name}:${Math.floor(now / 90000)}`);
      last.sees.set(o.name, now);
    }
    renderStream();
  }
  function setMind(open) {
    $('mind-modal').hidden = !open;
    $('mind-open').setAttribute('aria-expanded', String(open));
    $('screen-chat').classList.toggle('mind-on', open);
    try { localStorage.setItem('toto.mind.open', open ? '1' : '0'); } catch (_) {}
    if (open) { streamDirty = true; renderStream(); }
  }
  $('mind-open').addEventListener('click', () => setMind(!mindOpen()));
  $('mind-ticker').addEventListener('click', () => setMind(true));
  $('mind-modal-close').addEventListener('click', () => setMind(false));
  setInterval(() => { if (mindOpen()) renderStream(); }, 5000);

  // ------------------------------------------------------------------ wiring
  let lastBadge = '';
  function header() {
    $('chat-welcome-msg').textContent = T.connected ? 'What shall we do together?' : 'Connect to Toto, then ask me anything.';
    $('chat-model').textContent = !T.connected ? 'not connected' : lastBadge || (T.sanctuary ? 'mind on Meow Lion' : 'listening');
    input.placeholder = T.connected ? 'Message Toto' : 'Not connected';
  }
  T.on('update', () => { renderMind(); syncAsks(); });
  T.on('connection', on => {
    header(); renderMind();
    if (!on && waiting > 0) { waiting = 0; clearTimeout(waitTimer); showWaiting(); add({ role: 'toto', bad: true, text: 'I lost the connection before I could answer.' }); }
  });
  T.on('screen', name => {
    if (name === 'chat') { unread = 0; toBottom(); streamDirty = true; renderStream(); }
    dots();
  });
  renderAll();
  header();
  // wide screens keep the mind open beside the chat; a phone opens it when asked
  let wantOpen = null;
  try { wantOpen = localStorage.getItem('toto.mind.open'); } catch (_) {}
  setMind(wantOpen === null ? window.innerWidth >= 820 : wantOpen === '1' && window.innerWidth >= 820);
})();
