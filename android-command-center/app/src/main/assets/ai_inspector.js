// Toto Remote 3.4: Live -> AI & Meow Inspector, Voiceprint Enrollment, Custom Model Trainer,
// Multi-Room Missions, Expressive Voice Tester, and Quick-Tag Dataset Curation.
(() => {
  'use strict';
  const T = window.Toto;
  if (!T) return;
  const { el, $ } = T;
  const root = $('ai-inspector-root');

  let pendingId = 1;
  const pending = new Map();
  window.__onMeowBridgeReply = (res) => {
    if (!res || !res.id) return;
    const h = pending.get(res.id);
    if (h) { pending.delete(res.id); h.resolve(res); }
  };

  function u8ToB64(bytes) {
    let bin = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }
  function b64ToU8(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  async function meowCall(service, method, path, bodyBytes, contentType) {
    if (window.TotoAndroid && typeof window.TotoAndroid.meowRequest === 'function') {
      const id = 'mr_' + (pendingId++);
      const b64 = bodyBytes ? u8ToB64(bodyBytes) : '';
      return await new Promise((resolve) => {
        const tm = setTimeout(() => { pending.delete(id); resolve({ ok: false, error: 'timeout' }); }, 20000);
        pending.set(id, { resolve: (r) => { clearTimeout(tm); resolve(r); } });
        window.TotoAndroid.meowRequest(id, service, method, path, b64, contentType || 'application/octet-stream');
      });
    }
    const base = service === 'speech' ? '/meow/speech' : '/meow/vision';
    const opts = { method };
    if (bodyBytes) {
      opts.body = bodyBytes;
      opts.headers = { 'Content-Type': contentType || 'application/octet-stream' };
    }
    try {
      const resp = await fetch(base + path, opts);
      const ct = resp.headers.get('content-type') || '';
      if (ct.includes('audio/') || ct.includes('video/') || ct.includes('image/')) {
        const ab = await resp.arrayBuffer();
        return { ok: resp.ok, status: resp.status, body: u8ToB64(new Uint8Array(ab)), isBase64: true };
      }
      const txt = await resp.text();
      let parsed = null;
      try { parsed = JSON.parse(txt); } catch (_) {}
      return { ok: resp.ok, status: resp.status, json: parsed, body: txt };
    } catch (err) {
      return { ok: false, error: String(err) };
    }
  }

  function parseMeowJson(res) {
    if (!res) return null;
    if (res.json && typeof res.json === 'object') return res.json;
    if (typeof res.body === 'string' && res.body.trim().startsWith('{')) {
      try { return JSON.parse(res.body); } catch (_) {}
    }
    return null;
  }

  // Encode Float32 mono samples into a clean 16 kHz PCM16 WAV Uint8Array
  function encodeWav16k(samples, inputRate) {
    const targetRate = 16000;
    const ratio = inputRate / targetRate;
    const outLen = Math.max(1, Math.floor(samples.length / ratio));
    const pcm = new Int16Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const s = Math.max(-1, Math.min(1, samples[Math.floor(i * ratio)] || 0));
      pcm[i] = s < 0 ? s * 32768 : s * 32767;
    }
    const buf = new ArrayBuffer(44 + pcm.length * 2);
    const dv = new DataView(buf);
    const ws = (off, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(off + i, s.charCodeAt(i)); };
    ws(0, 'RIFF'); dv.setUint32(4, 36 + pcm.length * 2, true); ws(8, 'WAVE');
    ws(12, 'fmt '); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true);
    dv.setUint16(22, 1, true); dv.setUint32(24, targetRate, true);
    dv.setUint32(28, targetRate * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
    ws(36, 'data'); dv.setUint32(40, pcm.length * 2, true);
    new Int16Array(buf, 44).set(pcm);
    return new Uint8Array(buf);
  }

  async function recordMicWav16k(durationMs) {
    if (window.TotoAndroid && typeof window.TotoAndroid.recordVoiceWav === 'function') {
      const id = 'vr_' + (pendingId++);
      const r = await new Promise((resolve) => {
        const tm = setTimeout(() => { pending.delete(id); resolve({ ok: false, error: 'Mic timeout' }); }, durationMs + 10000);
        pending.set(id, { resolve: (x) => { clearTimeout(tm); resolve(x); } });
        window.TotoAndroid.recordVoiceWav(id, durationMs);
      });
      if (!r || !r.ok || !r.wav_b64) throw new Error((r && r.error) || 'Microphone capture failed');
      return b64ToU8(r.wav_b64);
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error('Microphone requires HTTPS or the Toto Remote Android app.');
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    proc.onaudioprocess = (ev) => chunks.push(new Float32Array(ev.inputBuffer.getChannelData(0)));
    src.connect(proc); proc.connect(ctx.destination);
    await new Promise((r) => setTimeout(r, durationMs));
    proc.disconnect(); src.disconnect(); stream.getTracks().forEach((t) => t.stop());
    const sr = ctx.sampleRate || 48000;
    try { await ctx.close(); } catch (_) {}
    const total = chunks.reduce((a, b) => a + b.length, 0);
    const merged = new Float32Array(total);
    let off = 0;
    for (const c of chunks) { merged.set(c, off); off += c.length; }
    return encodeWav16k(merged, sr);
  }

  // ---- Quick-Tag Dataset Curation Buttons under Live -> Cameras ----
  const curateBar = $('live-quick-curate');
  if (curateBar) {
    curateBar.addEventListener('click', async (ev) => {
      const btn = ev.target.closest('button[data-curate]');
      if (!btn) return;
      const mode = btn.dataset.curate;
      const cv = $('sensor-phone') || $('sensor-rgb');
      if (!cv) { T.toast('No camera image ready yet.', true); return; }
      btn.disabled = true;
      try {
        const blob = await new Promise((r) => cv.toBlob(r, 'image/jpeg', 0.88));
        if (!blob) throw new Error('Could not read camera frame');
        const bytes = new Uint8Array(await blob.arrayBuffer());
        const path = mode === 'hard_negative'
          ? '/dataset/hard_negative?expected=cat&label=pillow'
          : `/dataset/collect?label=${encodeURIComponent(mode)}`;
        const res = await meowCall('vision', 'POST', path, bytes, 'image/jpeg');
        const j = parseMeowJson(res);
        if (j && j.ok) {
          T.toast(mode === 'hard_negative'
            ? 'Saved as Not-a-Cat hard negative on Meow!'
            : `Saved ${mode.replace('_', ' ')} training sample (${j.count || '?'} total)!`);
          refresh();
        } else {
          T.toast((j && j.error) || 'Could not reach Meow :8456', true);
        }
      } catch (e) {
        T.toast(String(e.message || e), true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  // ---- AI & Meow Inspector Panel ----
  let summary = null, speechHealth = null, statusMsg = '', speakerName = 'Spenser', busy = false;
  let lastRefresh = 0;
  const shown = () => T.screen === 'live' && T.subs.live === 'ai';

  async function refresh() {
    lastRefresh = Date.now();
    const [rVis, rSp] = await Promise.all([
      meowCall('vision', 'GET', '/state/summary'),
      meowCall('speech', 'GET', '/health'),
    ]);
    summary = parseMeowJson(rVis);
    speechHealth = parseMeowJson(rSp);
    render();
  }

  async function enrollSpeaker() {
    const name = String(speakerName || '').trim();
    if (!name) { statusMsg = 'Type your name first.'; render(); return; }
    busy = true; statusMsg = `Listening for 4 seconds — speak normally, ${name}…`; render();
    try {
      const wav = await recordMicWav16k(4000);
      const res = await meowCall('vision', 'POST', `/voice/enroll?speaker=${encodeURIComponent(name)}`, wav, 'audio/wav');
      const j = parseMeowJson(res);
      if (j && j.ok) {
        statusMsg = `Enrolled voiceprint for ${j.speaker} (${j.samples} sample${j.samples === 1 ? '' : 's'}, ${j.voiced_s}s speech).`;
        await refresh();
      } else {
        statusMsg = `Enroll failed: ${(j && j.error) || (res && res.error) || 'check Meow :8456'}`;
      }
    } catch (e) {
      statusMsg = String(e.message || e);
    } finally { busy = false; render(); }
  }

  async function testIdentify() {
    busy = true; statusMsg = 'Listening for 3 seconds to identify speaker…'; render();
    try {
      const wav = await recordMicWav16k(3000);
      const res = await meowCall('vision', 'POST', '/voice/identify', wav, 'audio/wav');
      const j = parseMeowJson(res);
      if (j && j.ok) {
        statusMsg = j.matched
          ? `Matched speaker: ${j.speaker} (score ${Number(j.score || 0).toFixed(3)})`
          : `No match (closest: ${j.best_candidate || 'none'}, score ${Number(j.score || 0).toFixed(3)})`;
      } else {
        statusMsg = `Identify failed: ${(j && j.error) || 'check Meow :8456'}`;
      }
    } catch (e) {
      statusMsg = String(e.message || e);
    } finally { busy = false; render(); }
  }

  async function triggerTrain() {
    busy = true; statusMsg = 'Starting custom Mochi/Bonez YOLO11 training on Meow RTX 3090…'; render();
    try {
      const res = await meowCall('vision', 'POST', '/dataset/train?epochs=40', new TextEncoder().encode('{}'), 'application/json');
      const j = parseMeowJson(res);
      statusMsg = (j && j.started) ? 'Training launched on Meow GPU! Status will update automatically.' : ((j && j.reason) || 'Could not start training.');
      await refresh();
    } finally { busy = false; render(); }
  }

  let activeReelUrl = null;
  async function compileTodayReel() {
    busy = true; statusMsg = 'Compiling 30-second cat play highlight reel on Meow…'; render();
    try {
      const res = await meowCall('vision', 'POST', '/reels/compile', new TextEncoder().encode('{}'), 'application/json');
      const j = parseMeowJson(res);
      statusMsg = (j && j.ok) ? `Compiled ${j.filename} (${j.frames} frames)!` : ((j && j.error) || 'Need at least 2 play frames today.');
      await refresh();
    } finally { busy = false; render(); }
  }

  async function watchReel(filename) {
    busy = true; statusMsg = `Loading ${filename}…`; render();
    try {
      const res = await meowCall('vision', 'GET', `/reels/download/${encodeURIComponent(filename)}`);
      if (res && res.ok && res.body && res.isBase64) {
        if (activeReelUrl) URL.revokeObjectURL(activeReelUrl);
        activeReelUrl = URL.createObjectURL(new Blob([b64ToU8(res.body)], { type: 'video/mp4' }));
        statusMsg = `Loaded ${filename}`;
      } else {
        statusMsg = 'Could not download reel from Meow.';
      }
    } finally { busy = false; render(); }
  }

  async function ackAlerts() {
    await meowCall('vision', 'POST', '/care/alerts/ack', new TextEncoder().encode('{}'), 'application/json');
    await refresh();
  }

  async function playEmotionSample(emotion) {
    const sampleLine = {
      happy: "Hi there! Mochi and Bonez look super cozy today.",
      playful: "Pspsps! Here kitty kitty, come bat the string toy!",
      curious: "Hmm, let me tilt down and take a closer look at that.",
      whisper: "Shh, it's quiet evening time. I'll keep my voice nice and soft.",
      sleepy: "Goodnight! Heading to rest on my charger now.",
    }[emotion] || "Hello from Toto on Meow.";
    busy = true; statusMsg = `Rendering "${emotion}" voice on Meow RTX 3090…`; render();
    try {
      const payload = new TextEncoder().encode(JSON.stringify({ text: sampleLine, emotion }));
      const res = await meowCall('speech', 'POST', `/tts?emotion=${encodeURIComponent(emotion)}`, payload, 'application/json');
      if (res && res.ok && res.body && res.isBase64) {
        const u8 = b64ToU8(res.body);
        const url = URL.createObjectURL(new Blob([u8], { type: 'audio/wav' }));
        const audio = new Audio(url);
        audio.onended = () => URL.revokeObjectURL(url);
        await audio.play();
        statusMsg = `Played "${emotion}" emotional voice sample!`;
      } else {
        statusMsg = 'Could not render voice on Meow :8457.';
      }
    } catch (e) {
      statusMsg = String(e.message || e);
    } finally { busy = false; render(); }
  }

  function launchMission(text) {
    if (!T.connected) { T.toast('Connect to Toto to launch a room mission.', true); return; }
    T.send({ action: 'chat', text });
    T.toast(`Sent mission: "${text}"`);
  }

  function render() {
    if (!root) return;
    const h = (summary && summary.health) || {};
    const ds = (summary && summary.dataset) || {};
    const tr = (summary && summary.training) || {};
    const vps = (summary && summary.voice_profiles) || {};
    const sp = speechHealth || {};
    const vl = (T.brain && T.brain.vision_live) || {};

    const kids = [];
    // 1. Meow Dual-RTX-3090 AI & Grounding Card
    const pills = [
      `Vision: ${h.ok ? (h.model + (h.has_seg ? ' (seg masks)' : '') + ' · ' + (h.mean_ms ? h.mean_ms + 'ms' : 'ready')) : 'offline'}`,
      `VLM Verify: ${h.vlm_model || 'qwen3-vl:8b'} (${h.verifies || 0} checks, ${h.hard_negatives_saved || 0} rejected)`,
      `GPU ASR: ${sp.ok ? (sp.whisper_model + ' on ' + sp.whisper_device) : 'offline'}`,
      `Expressive TTS: ${sp.tts_upstream_ok ? (sp.tts_streaming ? 'Qwen3-TTS Streaming (<400ms)' : 'Qwen3-TTS Cloned Voice') : 'offline'}`,
    ];
    kids.push(el('section', { className: 'card' },
      el('div', { className: 'card-head' },
        el('h2', { text: '🧠 Meow Dual-RTX-3090 Brain & Vision' }),
        (() => { const b = el('button', { type: 'button', text: 'Refresh' }); b.onclick = () => refresh(); return b; })()),
      el('div', { className: 'card-body' },
        el('div', { className: 'btn-group' }, ...pills.map((p) => el('span', { className: 't-tag', text: p }))),
        el('p', { className: 't-hint', text: 'Test Toto’s expressive cloned voice right on your phone:' }),
        el('div', { className: 'btn-group', style: 'margin-bottom:0;' },
          ...['happy', 'playful', 'curious', 'whisper', 'sleepy'].map((em) => {
            const b = el('button', { type: 'button', text: '🔊 ' + em[0].toUpperCase() + em.slice(1) });
            b.disabled = busy;
            b.onclick = () => playEmotionSample(em);
            return b;
          })))));

    // 2. Autonomous Multi-Room Missions & House-Wide Pet Sightings
    const hsObj = (summary && summary.house_sightings) || {};
    const hsItems = Array.isArray(hsObj.sightings) ? hsObj.sightings.slice(0, 4) : [];
    const hsLines = hsItems.map((s) => `${s.entity} in ${s.room} (${s.camera}, ${s.age_s < 90 ? Math.round(s.age_s) + 's ago' : Math.round(s.age_s / 60) + 'm ago'})`);
    const catsNow = Array.isArray(vl.cats) ? vl.cats.map((c) => `${c.cat_name || 'Cat'}${c.corroborated ? ' ✓✓' : ''}`).join(', ') : '';
    kids.push(el('section', { className: 'card' },
      el('div', { className: 'card-head' }, el('h2', { text: '🐾 Multi-Room Missions & House Cams' }), el('span', { className: 't-tag', text: hsObj.house_cameras_active ? 'House Cams Live' : 'Local Ledger' })),
      el('div', { className: 'card-body' },
        el('p', { className: 't-hint', text: catsNow ? `On Toto's cameras now: ${catsNow}` : 'Missions start from the latest house-camera or episodic sighting.' }),
        hsLines.length ? el('p', { text: 'House sightings: ' + hsLines.join(' · ') }) : null,
        el('div', { className: 'btn-group', style: 'margin-bottom:0;' },
          (() => { const b = el('button', { type: 'button', className: 'primary', text: '🔍 Go Find Mochi' }); b.onclick = () => launchMission('Go find Mochi'); return b; })(),
          (() => { const b = el('button', { type: 'button', className: 'primary', text: '🔍 Go Find Bonez' }); b.onclick = () => launchMission('Go find Bonez'); return b; })(),
          (() => { const b = el('button', { type: 'button', text: '🥣 Go Check Bowls' }); b.onclick = () => launchMission('Go check the food bowls'); return b; })()))));

    // 2B. 7-Day Mochi & Bonez Health & Activity Chart
    const ph = (summary && summary.pet_health) || {};
    const phCats = ph.cats || {};
    const phAnom = Array.isArray(ph.anomalies) ? ph.anomalies : [];
    const buildCatBars = (cname, accent) => {
      const rows = Array.isArray(phCats[cname]) ? phCats[cname] : [];
      const totEat = rows.reduce((a, r) => a + (r.eat_visits || 0), 0);
      const totDrink = rows.reduce((a, r) => a + (r.drink_visits || 0), 0);
      const totPlayM = Math.round(rows.reduce((a, r) => a + (r.play_seconds || 0), 0) / 60);
      const maxScore = Math.max(1, ...rows.map((r) => (r.eat_visits || 0) + (r.drink_visits || 0) + Math.round((r.play_seconds || 0) / 30)));
      const bars = rows.map((r) => {
        const sc = (r.eat_visits || 0) + (r.drink_visits || 0) + Math.round((r.play_seconds || 0) / 30);
        const hPct = Math.max(8, Math.round((sc / maxScore) * 100));
        return el('div', { style: 'flex:1;display:flex;flex-direction:column;align-items:center;gap:3px;' },
          el('div', { style: `width:100%;height:44px;display:flex;align-items:flex-end;background:#0b1721;border-radius:5px;padding:2px;` },
            el('div', { style: `width:100%;height:${hPct}%;background:${accent};border-radius:3px;`, title: `${r.day}: ${r.eat_visits} eat, ${r.drink_visits} drink, ${r.play_seconds}s play` })),
          el('small', { style: 'font-size:10px;color:#8cb0c4;', text: String(r.day || '').slice(5) }));
      });
      return el('div', { style: 'margin-bottom:10px;' },
        el('div', { style: 'display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;' },
          el('strong', { text: `${cname} (7d)` }),
          el('span', { style: 'color:#9cc7dc;', text: `🍽 ${totEat} · 💧 ${totDrink} · 🧶 ${totPlayM}m` })),
        el('div', { style: 'display:flex;gap:5px;' }, ...bars));
    };
    kids.push(el('section', { className: 'card' },
      el('div', { className: 'card-head' }, el('h2', { text: '📊 Mochi & Bonez 7-Day Health' })),
      el('div', { className: 'card-body' },
        phAnom.length ? el('p', { className: 't-locs-warn', text: '⚠️ ' + phAnom.join(' ') }) : null,
        buildCatBars('Mochi', '#f472b6'),
        buildCatBars('Bonez', '#38bdf8'))));

    // 2C. 30-Second Cat Play Highlight Reels
    const rl = (summary && summary.reels) || {};
    const reelList = Array.isArray(rl.reels) ? rl.reels.slice(0, 5) : [];
    const reelBtns = reelList.map((r) => {
      const b = el('button', { type: 'button', text: `▶ ${r.filename.replace('toto_play_', '').replace('.mp4', '')}` });
      b.disabled = busy;
      b.onclick = () => watchReel(r.filename);
      return b;
    });
    const vidEl = activeReelUrl ? (() => {
      const v = el('video', { src: activeReelUrl, controls: true, playsinline: true, style: 'width:100%;border-radius:10px;margin-top:8px;background:#000;' });
      return v;
    })() : null;
    kids.push(el('section', { className: 'card' },
      el('div', { className: 'card-head' }, el('h2', { text: '🎬 Daily Cat Play Highlight Reels' }), el('span', { className: 't-tag', text: `${rl.today_frames || 0} frames today` })),
      el('div', { className: 'card-body' },
        el('div', { className: 'btn-group', style: 'margin-bottom:0;' },
          (() => { const b = el('button', { type: 'button', className: 'primary', text: '🎬 Compile Today’s 30s Reel' }); b.disabled = busy; b.onclick = compileTodayReel; return b; })(),
          ...reelBtns),
        vidEl)));

    // 2D. Proactive Care Alerts Feed (mirrored to Android Push Notifications)
    const ca = (summary && summary.care_alerts) || {};
    const caItems = Array.isArray(ca.items) ? ca.items.slice(-5).reverse() : [];
    if (caItems.length) {
      kids.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' },
          el('h2', { text: '🔔 Proactive Care Alerts' }),
          (() => { const b = el('button', { type: 'button', text: 'Mark Read' }); b.onclick = ackAlerts; return b; })()),
        el('div', { className: 'card-body' },
          ...caItems.map((a) => el('div', { className: 't-item' },
            el('div', { className: 't-item-head' }, el('b', { text: a.title || 'Alert' }), el('span', { className: 't-tag', text: a.read ? 'Read' : 'New' })),
            el('p', { text: a.body || '' }))))));
    }

    // 3. 1-Tap Voiceprint Enrollment
    const inp = el('input', { type: 'text', value: speakerName, placeholder: 'Speaker name (e.g. Spenser)', style: 'padding:8px 10px;border-radius:8px;border:1px solid #29455c;background:#0e1c28;color:#eaf4f8;margin-bottom:8px;width:100%;box-sizing:border-box;' });
    inp.oninput = () => { speakerName = inp.value; };
    const vpNames = Object.keys(vps);
    const vpText = vpNames.length ? 'Enrolled voices: ' + vpNames.map((n) => `${n} (${vps[n].samples || 1})`).join(', ') : 'No voiceprints enrolled yet.';
    kids.push(el('section', { className: 'card' },
      el('div', { className: 'card-head' }, el('h2', { text: '🎙 Voiceprint Speaker ID' })),
      el('div', { className: 'card-body' },
        inp,
        el('div', { className: 'btn-group' },
          (() => { const b = el('button', { type: 'button', className: 'primary', text: '🎙 Enroll My Voice (4s)' }); b.disabled = busy; b.onclick = enrollSpeaker; return b; })(),
          (() => { const b = el('button', { type: 'button', text: '🔍 Test Who’s Speaking' }); b.disabled = busy; b.onclick = testIdentify; return b; })()),
        el('p', { className: 't-hint', text: vpText }))));

    // 4. Custom Cat & Bowl Model Training on Meow
    const pos = ds.positives || {};
    const posParts = Object.keys(pos).length ? Object.entries(pos).map(([k, v]) => `${k}: ${v}`).join(' · ') : '0 positive crops so far';
    kids.push(el('section', { className: 'card' },
      el('div', { className: 'card-head' }, el('h2', { text: '🏷 Custom Household Cat Model' }), el('span', { className: 't-tag', text: ds.household_model_installed ? 'Custom Model Active' : 'Auto-Train 03:15 AM' })),
      el('div', { className: 'card-body' },
        el('p', { text: `Positives: ${posParts} | VLM Hard Negatives: ${ds.hard_negatives || 0}` }),
        el('div', { className: 'btn-group' },
          (() => { const b = el('button', { type: 'button', className: 'primary', text: tr.running ? '⏳ Training on Meow…' : '🚀 Train Custom Model on Meow' }); b.disabled = busy || Boolean(tr.running); b.onclick = triggerTrain; return b; })()),
        tr.last_log ? el('pre', { style: 'font-size:11px;white-space:pre-wrap;color:#9cc7dc;max-height:110px;overflow:auto;margin:6px 0 0;', text: tr.last_log }) : null)));

    if (statusMsg) {
      kids.unshift(el('p', { className: 't-alert', style: 'display:block;margin-bottom:8px;', text: statusMsg }));
    }
    root.replaceChildren(...kids.filter(Boolean));
  }

  T.on('screen', () => { if (shown() && Date.now() - lastRefresh > 6000) refresh(); });
  T.on('update', () => { if (shown()) render(); });
  $('live-subtabs')?.addEventListener('click', () => setTimeout(() => { if (shown()) refresh(); }, 0));
  $('live-quick-missions')?.addEventListener('click', (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('[data-mission]') : null;
    if (!btn) return;
    const cmd = btn.getAttribute('data-mission');
    if (cmd) {
      launchMission(cmd);
      const hint = $('live-tag-hint');
      if (hint) hint.textContent = 'Sent mission: "' + cmd + '"';
    }
  });
  render();
})();
