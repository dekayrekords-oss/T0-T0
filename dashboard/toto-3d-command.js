// Toto 3D Interactive Command Center, Live Brain, Goal Map & Direct Controls
// Strictly honors CSP (script-src 'self') and tethered-no-motion.json.
(function () {
  'use strict';

  const byId = id => document.getElementById(id);
  let brain = null;
  let telemetry = null, telemetryAt = 0;
  window.addEventListener('toto:telemetry', e => { telemetry = e.detail; telemetryAt = Date.now(); });
  function liveTelemetry() { return Date.now() - telemetryAt < 4000 ? telemetry : null; }
  function checkStatus(key) {
    const ok = brain?.self_check?.subsystems?.[key]?.ok;
    return brain?.self_check?.fresh === true && typeof ok === 'boolean' ? (ok ? 'Reported OK' : 'Needs attention') : 'Unavailable';
  }
  let selectedSensor = 'kinect_rgbd';
  function batteryReading(key) {
    const battery = brain?.battery;
    const value = battery?.[key];
    return battery?.valid === true && Number.isFinite(value) ? `${value.toFixed(2)} V` : 'unavailable';
  }
  function batteryShutdown() {
    const value = brain?.battery?.shutdown_v;
    return Number.isFinite(value) ? `${value.toFixed(2)} V` : 'unavailable';
  }
  let camYaw = -0.65;
  let camPitch = 0.42;
  let camZoom = 1.05;
  let dragging = false;
  let lastX = 0;
  let lastY = 0;
  let lidarSpin = 0;
  let simNeckDeg = null;
  let localAudioCtx = null;
  const layers3D = {
    lidar: true,
    tof: true,
    depth: true,
    orbit: false
  };

  function playBrowserMotif(motif) {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!localAudioCtx || localAudioCtx.state === 'closed') localAudioCtx = new Ctx();
      if (localAudioCtx.state === 'suspended') localAudioCtx.resume().catch(() => {});
      const notes = {
        happy: [[587, 0.08], [740, 0.08], [880, 0.11], [1175, 0.15]],
        cat_chirp: [[980, 0.06], [1320, 0.07], [1568, 0.08], [1320, 0.06], [1760, 0.12]],
        curious: [[523, 0.09], [659, 0.09], [988, 0.14]],
        yes: [[659, 0.09], [880, 0.14]],
        no: [[392, 0.11], [294, 0.16]]
      }[motif] || [[587, 0.08], [880, 0.12]];
      let t = localAudioCtx.currentTime + 0.01;
      notes.forEach(([freq, dur]) => {
        const osc = localAudioCtx.createOscillator();
        const gain = localAudioCtx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, t);
        gain.gain.setValueAtTime(0.08, t);
        gain.gain.exponentialRampToValueAtTime(0.001, t + dur);
        osc.connect(gain);
        gain.connect(localAudioCtx.destination);
        osc.start(t);
        osc.stop(t + dur + 0.01);
        t += dur + 0.025;
      });
    } catch (_) {}
  }

  const SENSOR_META = {
    kinect_rgbd: {title:'Kinect camera & depth', orbit:{yaw:-0.45,pitch:0.32},
      describe:()=>`RGB and depth camera · ${checkStatus('kinect_rgbd')}. Open Sensors for fresh frames.`},
    kinect_motor: {title:'Kinect tilt motor', orbit:{yaw:-0.95,pitch:0.25},
      describe:()=>`Native angle: ${Number.isFinite(measuredNeckDeg()) ? measuredNeckDeg().toFixed(1)+'°' : 'Unavailable'} · ${checkStatus('kinect_motor')}`},
    v14_arm: {title:'Phone mount & articulated neck', orbit:{yaw:-0.58,pitch:0.36},
      describe:()=> 'Schematic of the configured mount. This drawing does not verify physical joint positions.'},
    lidar_ld19: {title:'LD19 lidar', orbit:{yaw:-0.7,pitch:0.68},
      describe:()=>`2D distance scan · ${checkStatus('lidar_ld19')}. High-mounted lidar cannot see every low obstacle.`},
    tof_sensors: {title:'Three 8×8 ToF distance sensors', orbit:{yaw:-0.25,pitch:0.35},
      describe:()=>`Front left, front right and rear · ${checkStatus('tof_sensors')}. Open Sensors for individual zones.`},
    f3_imu: {title:'SPRacing F3 IMU', orbit:{yaw:0.55,pitch:0.48},
      describe:()=>`Motion and attitude readings · ${checkStatus('f3_imu')}`},
    body_eye: {title:'Eye display & audio', orbit:{yaw:-0.15,pitch:0.22},
      describe:()=>`Expression display and speakerphone · Audio: ${checkStatus('audio_m1a')}. Say “Toto” before each new question.`},
    power_m18: {title:'24 V battery & regulator', orbit:{yaw:2.35,pitch:0.42},
      describe:()=>`Main pack: ${batteryReading('voltage_v')} · Regulator: ${batteryReading('regulator_v')} · Configured shutdown: ${batteryShutdown()}. Charge percentage is not calibrated.`},
    roomba_base: {title:'Roomba 531 base', orbit:{yaw:-0.8,pitch:0.52},
      describe:()=>`Serial connection: ${checkStatus('roomba_serial')}. Tether mode limits travel but permits some dock movements.`}
  };

  let clickedMapCoord = null;

  function measuredNeckDeg() {
    const k = liveTelemetry()?.kinect_tilt;
    if (k?.age_s < 3 && Number.isFinite(k.angle_deg)) return k.angle_deg;
    const sc = brain?.self_check;
    return sc?.fresh === true && Number.isFinite(sc.subsystems?.kinect_motor?.tilt_deg) ? sc.subsystems.kinect_motor.tilt_deg : null;
  }
  function currentNeckDeg() {
    return typeof simNeckDeg === 'number' ? simNeckDeg : (measuredNeckDeg() ?? 0);
  }

  function setToast(msg) {
    const el = byId('cc-toast');
    if (el) el.textContent = msg;
  }

  async function postBrainAction(payload) {
    setToast(`Sending ${payload.action.replaceAll("_", " ")} request…`);
    try {
      const r = await fetch('/api/brain/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Toto-Request': '1' },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(25000)
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
      if (data.brain) {
        brain = data.brain;
        renderBrainUI();
      }
      if (payload.action === 'plan_goal') {
        setToast(data.preview?.spoken_preview || `Route preview requested for ${payload.target}.`);
      } else if (payload.action === 'pin_place') {
        setToast(`Saved place: ${data.place?.label || payload.label}.`);
      } else if (payload.action === 'set_tether') {
        setToast(`Tether mode ${data.tether?.tethered ? 'enabled' : 'disabled'}.`);
      } else if (payload.action === 'self_check') {
        setToast(data.report?.summary || 'Hardware check requested. Watch the status report for results.');
      } else {
        setToast(`Request acknowledged: ${payload.action.replaceAll('_', ' ')}. Physical completion is not confirmed by this message.`);
      }
      return data;
    } catch (e) {
      setToast(`Note: ${e.message}`);
      return null;
    }
  }

  async function pollBrain() {
    if (document.hidden) return;
    try {
      const r = await fetch('/api/brain', { cache: 'no-store', signal: AbortSignal.timeout(4500) });
      if (!r.ok) throw new Error('Dashboard unavailable');
      {
        brain = await r.json();
        renderBrainUI();
      }
    } catch (_) {
      brain = {battery:{valid:false}, self_check:{}, tether:{}, roomba_battery:{}, thoughts:['Status unavailable. Check Toto’s connection.']};
      renderBrainUI();
    }
  }

  function renderBrainUI() {
    if (!brain) return;
    const tetherKnown = typeof brain.tether?.tethered === 'boolean' && brain.tether?.reason !== 'default_untethered';
    const tethered = brain.tether?.tethered === true;
    const tetherPill = byId('cc-tether-pill');
    if (tetherPill) {
      tetherPill.className = 'cc-pill ' + (tethered ? 'tethered' : 'untethered');
      tetherPill.textContent = !tetherKnown ? 'Tether mode unavailable' : tethered ? 'Tether mode on' : 'Tether mode off';
    }
    const tetherBtn = byId('cmd-tether-toggle');
    if (tetherBtn) {
      tetherBtn.textContent = !tetherKnown ? 'Tether mode unavailable' : tethered ? 'Turn tether mode off' : 'Turn tether mode on';
      tetherBtn.disabled = !tetherKnown;
      tetherBtn.className = 'cc-btn ' + (tethered ? 'warn' : 'primary');
    }

    const bat = brain.battery || {};
    const batPill = byId('cc-battery-pill');
    if (batPill) {
      batPill.textContent = batteryReading('voltage_v');
      batPill.className = 'cc-pill ' + (bat.valid === true && bat.voltage_v > (bat.warning_v ?? bat.shutdown_v) ? 'battery-ok' : 'warn');
    }

    const mainNote = byId('main-battery-note');
    if (mainNote) mainNote.textContent = bat.valid === true ? `${bat.voltage_v <= bat.warning_v ? 'Low battery · ' : ''}Configured shutdown: ${batteryShutdown()}.` : 'Fresh battery reading unavailable.';

    const regulatorPill = byId('cc-regulator-pill');
    if (regulatorPill) regulatorPill.textContent = batteryReading('regulator_v');

    const rbat = brain.roomba_battery || {};
    const rbatPill = byId('cc-roomba-bat-pill');
    if (rbatPill) rbatPill.textContent = rbat.ok === true && Number.isFinite(rbat.voltage_v) ? `${rbat.voltage_v.toFixed(2)} V` : 'Unavailable';
    const checkAge = byId('dashboard-check-age');
    if (checkAge) checkAge.textContent = brain.self_check?.fresh === true ? `Latest hardware check: ${Math.round(brain.self_check.age_s)} seconds ago. Each result is from that check.` : 'Hardware check unavailable or older than two minutes.';

    const mood = brain.mood || { state: 'curious', energy: 0.85, social_warmth: 0.92 };
    const moodBadge = byId('cc-mood-badge');
    if (moodBadge) moodBadge.textContent = `Mood: ${(mood.state || 'curious').toUpperCase()}`;

    const micPill = byId('cc-mic-pill');
    const lastHeardEl = byId('cc-last-heard');
    const al = brain.audio_listener;
    if (micPill) micPill.textContent = 'Voice rule: say “Toto”';
    if (lastHeardEl) lastHeardEl.textContent = 'Each new question needs his name. Camera sightings do not start a spoken reply.';

    const energyFill = byId('cc-energy-fill'), energyVal = byId('cc-energy-val');
    const ePct = Math.round((Number(mood.energy) || 0.85) * 100);
    if (energyFill) energyFill.style.width = `${ePct}%`;
    if (energyVal) energyVal.textContent = `${ePct}%`;

    const warmFill = byId('cc-warmth-fill'), warmVal = byId('cc-warmth-val');
    const wPct = Math.round((Number(mood.social_warmth) || 0.92) * 100);
    if (warmFill) warmFill.style.width = `${wPct}%`;
    if (warmVal) warmVal.textContent = `${wPct}%`;

    const batFill = byId('cc-bat-fill'), batVal = byId('cc-bat-val');
    if (batFill) batFill.hidden = true;
    if (batVal) batVal.textContent = batteryReading('voltage_v');

    const thoughtsEl = byId('brain-thought-stream');
    if (thoughtsEl && Array.isArray(brain.thoughts)) {
      thoughtsEl.replaceChildren();
      brain.thoughts.forEach(t => {
        const p = document.createElement('p');
        p.textContent = '• ' + t;
        thoughtsEl.appendChild(p);
      });
    }

    const subs = brain.self_check?.subsystems || {};
    const audioLabel = subs.audio_m1a?.active_mic === 'kinect_4mic' ? 'Kinect 4-Mic' : 'M1A Audio';
    const subMap = [
      ['sub-lidar', '360° LiDAR', subs.lidar_ld19?.ok === true],
      ['sub-imu', 'F3 IMU', subs.f3_imu?.ok === true],
      ['sub-rgb', 'Kinect RGB-D', subs.kinect_rgbd?.ok === true],
      ['sub-motor', 'Neck Motor', subs.kinect_motor?.ok === true],
      ['sub-tof', '8×8 ToF ×3', subs.tof_sensors?.ok === true],
      ['sub-roomba', 'Roomba UART', subs.roomba_serial?.ok === true],
      ['sub-audio', audioLabel, subs.audio_m1a?.ok === true],
      ['sub-power', '24 V Battery', bat.valid === true]
    ];
    for (const [id, label, reportedOk] of subMap) {
      const el = byId(id);
      if (el) {
        const known = id === 'sub-power' ? bat.valid === true : brain.self_check?.fresh === true && Object.values(subs).some(x => typeof x?.ok === 'boolean') && ({'sub-lidar':'lidar_ld19','sub-imu':'f3_imu','sub-rgb':'kinect_rgbd','sub-motor':'kinect_motor','sub-tof':'tof_sensors','sub-roomba':'roomba_serial','sub-audio':'audio_m1a'}[id] in subs);
        const ok = known && reportedOk;
        el.innerHTML = `<span class="cc-dot ${ok ? 'ok' : 'warn'}"></span><span>${label}<small>${!known ? 'Unavailable' : ok ? 'Reported OK' : 'Needs attention'}</small></span>`;
      }
    }

    const insp = byId('cc-sensor-inspector-text');
    if (insp && SENSOR_META[selectedSensor]) {
      insp.innerHTML = `<strong>${SENSOR_META[selectedSensor].title}:</strong> ${SENSOR_META[selectedSensor].describe()}`;
    }

    renderHouseMapCanvas();
  }

  function renderHouseMapCanvas() {
    const canvas = byId('brain-map-canvas');
    if (!canvas || !canvas.getClientRects().length || document.hidden) return;
    const ctx = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Background grid (1 m = 44 px)
    const hm = brain?.house_map;
    if (!hm?.available || !hm?.pose) {
      ctx.fillStyle = '#bdd3db'; ctx.font = '14px system-ui';
      ctx.fillText('No saved map available.', 20, 35); return;
    }

    const scale = 44;
    const cx = w * 0.36;
    const cy = h * 0.56;
    const toScreen = (xm, ym) => [cx + xm * scale, cy - ym * scale];

    ctx.strokeStyle = '#152634';
    ctx.lineWidth = 1;
    for (let gx = -4; gx <= 10; gx++) {
      const [sx] = toScreen(gx, 0);
      ctx.beginPath(); ctx.moveTo(sx, 0); ctx.lineTo(sx, h); ctx.stroke();
    }
    for (let gy = -5; gy <= 5; gy++) {
      const [, sy] = toScreen(0, gy);
      ctx.beginPath(); ctx.moveTo(0, sy); ctx.lineTo(w, sy); ctx.stroke();
    }

    // Draw A* planned path if present
    const path = hm.last_planned_path || [];
    if (path.length > 0) {
      ctx.strokeStyle = '#fbbf24';
      ctx.lineWidth = 2.5;
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      const [rx, ry] = toScreen(hm.pose.x_m, hm.pose.y_m);
      ctx.moveTo(rx, ry);
      path.forEach(pt => {
        const px = Array.isArray(pt) ? pt[0] : pt.x_m;
        const py = Array.isArray(pt) ? pt[1] : pt.y_m;
        if (Number.isFinite(px) && Number.isFinite(py)) {
          const [sx, sy] = toScreen(px, py);
          ctx.lineTo(sx, sy);
        }
      });
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Draw Dock
    const [dx, dy] = toScreen(hm.dock_pose?.x_m || 0, hm.dock_pose?.y_m || 0);
    ctx.fillStyle = '#10b981';
    ctx.beginPath(); ctx.arc(dx, dy, 6, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = '#a7f3d0';
    ctx.font = '11px system-ui';
    ctx.fillText('⚡ Dock', dx + 9, dy + 4);

    // Draw Pinned Places
    const places = hm.places || {};
    Object.entries(places).forEach(([name, p]) => {
      if (!p || typeof p.x_m !== 'number') return;
      const [px, py] = toScreen(p.x_m, p.y_m);
      ctx.fillStyle = '#38bdf8';
      ctx.beginPath(); ctx.arc(px, py, 5, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#e0f2fe';
      ctx.fillText(`📍 ${name}`, px + 8, py - 4);
    });

    // Draw clicked map coordinate cursor if selected
    if (clickedMapCoord) {
      const [kx, ky] = toScreen(clickedMapCoord.x_m, clickedMapCoord.y_m);
      ctx.strokeStyle = '#f43f5e';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(kx, ky, 7, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = '#fda4af';
      ctx.fillText(`🎯 (${clickedMapCoord.x_m.toFixed(2)}m, ${clickedMapCoord.y_m.toFixed(2)}m)`, kx + 10, ky + 4);
    }

    // Draw Toto Pose
    const [tx, ty] = toScreen(hm.pose.x_m, hm.pose.y_m);
    const yawRad = (hm.pose.yaw_deg || 0) * Math.PI / 180;
    ctx.fillStyle = brain?.tether?.tethered !== false ? '#f59e0b' : '#6ee7be';
    ctx.beginPath(); ctx.arc(tx, ty, 8, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(tx, ty);
    ctx.lineTo(tx + Math.cos(yawRad) * 18, ty - Math.sin(yawRad) * 18);
    ctx.stroke();

    // HUD overlay text
    ctx.fillStyle = '#9ad8c6';
    ctx.font = '600 12px system-ui';
    ctx.fillText(
      `Saved map · Reported pose (${hm.pose.x_m.toFixed(2)} m, ${hm.pose.y_m.toFixed(2)} m) · Not live localization`,
      12, 20
    );
  }

  // --- 3D Projection Engine for Toto & His Sensors ---
  function project3D(x, y, z, w, h) {
    // Rotate around Z (yaw) then X (pitch)
    const cosY = Math.cos(camYaw), sinY = Math.sin(camYaw);
    const x1 = x * cosY - y * sinY;
    const y1 = x * sinY + y * cosY;
    const z1 = z;

    const cosP = Math.cos(camPitch), sinP = Math.sin(camPitch);
    const y2 = y1 * cosP - z1 * sinP;
    const z2 = y1 * sinP + z1 * cosP;

    const dist = 3.2 / camZoom;
    const depth = dist + y2;
    if (depth <= 0.1) return null;
    const focal = Math.min(w, h) * 1.65;
    return [
      w * 0.43 + (x1 / depth) * focal,
      h * 0.58 - ((z2 - 0.24) / depth) * focal,
      depth
    ];
  }

  function drawLine3D(ctx, p1, p2, w, h, color, width = 1.5, dash = []) {
    const a = project3D(p1[0], p1[1], p1[2], w, h);
    const b = project3D(p2[0], p2[1], p2[2], w, h);
    if (!a || !b) return;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    if (dash.length) ctx.setLineDash(dash);
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
    ctx.restore();
  }

  function drawPoly3D(ctx, pts, w, h, fill, stroke, lineWidth = 1.2) {
    const proj = pts.map(p => project3D(p[0], p[1], p[2], w, h));
    if (proj.some(p => !p)) return;
    ctx.save();
    ctx.beginPath();
    proj.forEach((p, i) => { if (i === 0) ctx.moveTo(p[0], p[1]); else ctx.lineTo(p[0], p[1]); });
    ctx.closePath();
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lineWidth; ctx.stroke(); }
    ctx.restore();
  }

  function drawBox3D(ctx, cx, cy, cz, dx, dy, dz, pitchRad, w, h, fill, stroke) {
    const hx = dx / 2, hy = dy / 2, hz = dz / 2;
    const corners = [
      [-hx, -hy, -hz], [hx, -hy, -hz], [hx, hy, -hz], [-hx, hy, -hz],
      [-hx, -hy, hz], [hx, -hy, hz], [hx, hy, hz], [-hx, hy, hz]
    ].map(([lx, ly, lz]) => {
      // Pitch around X axis (lateral axis is X, forward is -Y in viewer space)
      const cp = Math.cos(pitchRad), sp = Math.sin(pitchRad);
      const ry = ly * cp - lz * sp;
      const rz = ly * sp + lz * cp;
      return [cx + lx, cy + ry, cz + rz];
    });
    const faces = [
      [0, 1, 2, 3], [4, 5, 6, 7],
      [0, 1, 5, 4], [2, 3, 7, 6],
      [1, 2, 6, 5], [0, 3, 7, 4]
    ];
    faces.forEach(f => drawPoly3D(ctx, f.map(i => corners[i]), w, h, fill, stroke, 1.2));
  }

  function _tofDistancesForBoard(board, fallbackIdx) {
    const tofList = Array.isArray(liveTelemetry()?.tof) ? liveTelemetry().tof : null;
    if (tofList) {
      const entry = tofList.find(s => s && String(s.board) === String(board));
      if (entry && entry.age_s < 3 && Array.isArray(entry.grid_mm) && entry.grid_mm.length === 8) {
        return entry.grid_mm.flat();
      }
    }
    const legacy = liveTelemetry()?.tof?.result?.sensors;
    if (Array.isArray(legacy) && legacy[fallbackIdx]?.distances_mm) {
      return legacy[fallbackIdx].distances_mm;
    }
    return null;
  }

  function render3DTofVoxels(ctx, w, h) {
    if (!layers3D.tof) return;
    const pods = [
      { sx: -0.11, sy: -0.22, sz: 0.13, yawCenter: -0.28, distances: _tofDistancesForBoard('2', 0) },
      { sx: 0.11, sy: -0.22, sz: 0.13, yawCenter: 0.28, distances: _tofDistancesForBoard('1', 1) },
      { sx: 0.0, sy: 0.24, sz: 0.13, yawCenter: Math.PI, distances: _tofDistancesForBoard('3', 2) }
    ];
    pods.forEach((pod, pIdx) => {
      const hasLive = Array.isArray(pod.distances) && pod.distances.length === 64;
      if (!hasLive) return;
      for (let row = 0; row < 8; row += 2) {
        for (let col = 0; col < 8; col += 2) {
          const idx = row * 8 + col;
          const rawVal = hasLive ? pod.distances[idx] : null;
          const mm = (typeof rawVal === 'number' && Number.isFinite(rawVal))
            ? rawVal
            : NaN;
          if (!Number.isFinite(mm) || mm <= 30 || mm > 2600) continue;
          const distModel = Math.min(0.72, Math.max(0.14, (mm / 1000) * 0.36));
          const horizAngle = pod.yawCenter + ((col - 3.5) / 3.5) * 0.24;
          const vertAngle = ((3.5 - row) / 3.5) * 0.18;
          const vx = pod.sx + Math.sin(horizAngle) * distModel;
          const vy = pod.sy - Math.cos(horizAngle) * distModel;
          const vz = Math.max(0.02, pod.sz + Math.sin(vertAngle) * distModel);
          const pt = project3D(vx, vy, vz, w, h);
          if (pt) {
            ctx.fillStyle = mm < 380 ? '#f87171' : mm < 750 ? '#fbbf24' : '#38bdf8';
            ctx.fillRect(pt[0] - 2.2, pt[1] - 2.2, 4.4, 4.4);
          }
        }
      }
    });
  }


  function render3DToto() {
    const canvas = byId('toto-3d-canvas');
    if (!canvas || !canvas.getClientRects().length || document.hidden) return;
    const ctx = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    lidarSpin = (lidarSpin + 0.07) % (Math.PI * 2);
    if (layers3D.orbit && !dragging) {
      camYaw = (camYaw + 0.008) % (Math.PI * 2);
    }
    const tethered = brain?.tether?.tethered !== false;
    const neckDeg = currentNeckDeg();
    const neckRad = (neckDeg * Math.PI) / 180;

    // 1. Floor Grid (z = 0)
    for (let i = -3; i <= 3; i++) {
      const g = i * 0.35;
      drawLine3D(ctx, [-1.05, g, 0], [1.05, g, 0], w, h, 'rgba(38, 66, 86, 0.55)', 1);
      drawLine3D(ctx, [g, -1.05, 0], [g, 1.05, 0], w, h, 'rgba(38, 66, 86, 0.55)', 1);
    }

    // 2. Tether Lock / Safety Envelope Ring on Floor
    const ringSegs = 36;
    const ringPts = [];
    for (let i = 0; i < ringSegs; i++) {
      const a = (i / ringSegs) * Math.PI * 2;
      ringPts.push([Math.cos(a) * 0.42, Math.sin(a) * 0.42, 0.005]);
    }
    drawPoly3D(
      ctx, ringPts, w, h,
      tethered ? 'rgba(245, 158, 11, 0.08)' : 'rgba(16, 185, 129, 0.07)',
      tethered ? '#f59e0b' : '#10b981',
      selectedSensor === 'roomba_base' ? 2.8 : 1.5
    );

    // 3. Live 360° LD19 LiDAR Point Cloud Ring in 3D (z = 0.22 m)
    const lidarZ = 0.22;
    if (layers3D.lidar) {
      const scan = liveTelemetry()?.scan;
      if (scan && scan.age_s < 3 && Array.isArray(scan.ranges) && scan.ranges.length > 20) {
        const step = Math.max(1, Math.floor(scan.ranges.length / 90));
        for (let i = 0; i < scan.ranges.length; i += step) {
          const d = scan.ranges[i];
          if (!d || d < 0.12 || d > 3.5) continue;
          const a = scan.angle_min + i * scan.angle_increment;
          const rScaled = Math.min(1.05, d * 0.38);
          const px = -Math.sin(a) * rScaled;
          const py = -Math.cos(a) * rScaled;
          const pt = project3D(px, py, lidarZ, w, h);
          if (pt) {
            ctx.fillStyle = d < 0.45 ? '#f87171' : d < 0.85 ? '#fbbf24' : '#6ee7be';
            ctx.fillRect(pt[0] - 2, pt[1] - 2, 4, 4);
          }
        }
      }
    }

    // 4. Roomba 531 Cylindrical Base (r = 0.26 in model units, z = 0.02..0.11)
    const cylSegs = 24;
    const baseBot = [], baseTop = [];
    for (let i = 0; i < cylSegs; i++) {
      const a = (i / cylSegs) * Math.PI * 2;
      baseBot.push([Math.cos(a) * 0.26, Math.sin(a) * 0.26, 0.02]);
      baseTop.push([Math.cos(a) * 0.26, Math.sin(a) * 0.26, 0.11]);
    }
    const baseStroke = selectedSensor === 'roomba_base' ? '#6ee7be' : '#476578';
    drawPoly3D(ctx, baseBot, w, h, 'rgba(18, 32, 44, 0.92)', baseStroke, 1.5);
    for (let i = 0; i < cylSegs; i += 2) {
      const next = (i + 1) % cylSegs;
      drawPoly3D(ctx, [baseBot[i], baseBot[next], baseTop[next], baseTop[i]], w, h, 'rgba(26, 45, 60, 0.85)', baseStroke, 1);
    }
    drawPoly3D(ctx, baseTop, w, h, 'rgba(30, 52, 68, 0.95)', baseStroke, 1.8);

    // Forward heading arrow on Roomba deck (-Y is forward toward viewer-left)
    drawLine3D(ctx, [0, 0, 0.115], [0, -0.34, 0.115], w, h, '#38bdf8', 3);

    // 5. Main battery location schematic on rear deck (y = +0.11, z = 0.16)
    const m18Glow = selectedSensor === 'power_m18' ? '#f87171' : '#dc2626';
    drawBox3D(ctx, 0, 0.11, 0.16, 0.18, 0.13, 0.10, 0, w, h, 'rgba(185, 28, 28, 0.85)', m18Glow);

    // 6. Triple VL53L5CX 8×8 ToF Sensor Pods (Front-L, Front-R & Rear), Frustum Cones & 3D Voxel Cloud
    const tofStroke = selectedSensor === 'tof_sensors' ? '#fde047' : '#38bdf8';
    drawBox3D(ctx, -0.11, -0.22, 0.13, 0.05, 0.03, 0.04, 0, w, h, 'rgba(14, 116, 144, 0.9)', tofStroke);
    drawBox3D(ctx, 0.11, -0.22, 0.13, 0.05, 0.03, 0.04, 0, w, h, 'rgba(14, 116, 144, 0.9)', tofStroke);
    drawBox3D(ctx, 0.0, 0.24, 0.13, 0.05, 0.03, 0.04, 0, w, h, 'rgba(14, 116, 144, 0.95)', tofStroke);
    [[-0.11, -0.22], [0.11, -0.22]].forEach(([sx, sy], idx) => {
      const fan = idx === 0 ? [-0.28, -0.05] : [0.05, 0.28];
      fan.forEach(fx => {
        drawLine3D(ctx, [sx, sy, 0.13], [sx + fx, sy - 0.45, 0.03], w, h, 'rgba(56, 189, 248, 0.45)', 1.2, [3, 3]);
      });
    });
    // Rear ToF 3 frustum cone (+Y rear direction)
    [-0.18, 0.18].forEach(fx => {
      drawLine3D(ctx, [0.0, 0.24, 0.13], [fx, 0.66, 0.03], w, h, 'rgba(56, 189, 248, 0.45)', 1.2, [3, 3]);
    });
    render3DTofVoxels(ctx, w, h);

    // 7. SPRacing F3 IMU Board & 3D Attitude Triad (z = 0.15)
    const imuStroke = selectedSensor === 'f3_imu' ? '#a78bfa' : '#818cf8';
    drawBox3D(ctx, 0, -0.02, 0.14, 0.08, 0.08, 0.025, 0, w, h, 'rgba(67, 56, 202, 0.85)', imuStroke);
    drawLine3D(ctx, [0, -0.02, 0.15], [0.14, -0.02, 0.15], w, h, '#ef4444', 2); // Roll X
    drawLine3D(ctx, [0, -0.02, 0.15], [0, -0.16, 0.15], w, h, '#22c55e', 2);   // Pitch Y
    drawLine3D(ctx, [0, -0.02, 0.15], [0, -0.02, 0.27], w, h, '#3b82f6', 2);   // Yaw Z

    // 8. LD19 360° LiDAR Turret Puck (z = 0.22)
    const lidarStroke = selectedSensor === 'lidar_ld19' ? '#6ee7be' : '#34d399';
    drawBox3D(ctx, 0, -0.06, 0.22, 0.10, 0.10, 0.06, 0, w, h, 'rgba(6, 95, 70, 0.92)', lidarStroke);

    // 9. Vertical Mast & 3.5" Body-Eye LCD Screen (z = 0.12..0.52)
    drawBox3D(ctx, 0, 0.02, 0.32, 0.045, 0.045, 0.40, 0, w, h, 'rgba(51, 65, 85, 0.95)', '#94a3b8');

    // Body-Eye LCD Chest Panel (z = 0.35, facing forward -Y)
    const eyeStroke = selectedSensor === 'body_eye' ? '#6ee7be' : '#38bdf8';
    drawBox3D(ctx, 0, -0.03, 0.35, 0.16, 0.025, 0.11, 0, w, h, 'rgba(7, 18, 28, 0.96)', eyeStroke);
    const gx = (brain?.eye?.gaze_x || 0) * 0.02;
    const gy = (brain?.eye?.gaze_y || 0) * 0.015;
    const leftEye = project3D(-0.038 + gx, -0.045, 0.355 + gy, w, h);
    const rightEye = project3D(0.038 + gx, -0.045, 0.355 + gy, w, h);
    if (leftEye && rightEye) {
      ctx.fillStyle = '#6ee7be';
      ctx.beginPath();
      ctx.arc(leftEye[0], leftEye[1], 5.5 * camZoom, 0, Math.PI * 2);
      ctx.arc(rightEye[0], rightEye[1], 5.5 * camZoom, 0, Math.PI * 2);
      ctx.fill();
    }

    // 10. Motorized Xbox 360 Kinect Sensor Bar at Top of Mast (z = 0.54, tilting by neckRad)
    const kinectStroke = (selectedSensor === 'kinect_rgbd' || selectedSensor === 'kinect_motor') ? '#6ee7be' : '#cbd5e1';
    drawBox3D(ctx, 0, 0.0, 0.54, 0.28, 0.075, 0.065, neckRad, w, h, 'rgba(15, 23, 42, 0.95)', kinectStroke);

    // Kinect 3D RGB-D Field-of-View Frustum Cone & Live Depth Curtain (tilts live with neckRad!)
    const fovLen = 0.62;
    const cyFov = -Math.cos(neckRad) * fovLen;
    const czFov = 0.54 + Math.sin(neckRad) * fovLen;
    const fovCorners = [
      [-0.26, cyFov, czFov + 0.16],
      [0.26, cyFov, czFov + 0.16],
      [0.26, cyFov, czFov - 0.16],
      [-0.26, cyFov, czFov - 0.16]
    ];
    fovCorners.forEach(fc => {
      drawLine3D(ctx, [0, -0.03, 0.54], fc, w, h, 'rgba(110, 231, 190, 0.42)', 1.2, [4, 4]);
    });
    drawPoly3D(ctx, fovCorners, w, h, 'rgba(110, 231, 190, 0.04)', 'rgba(110, 231, 190, 0.35)', 1);


    // 10b. Articulated V14 Imperial Streamlined 6-Axis Arm + Direct-Drive MagSafe iPhone 17
    const v14Pose = brain?.v14_neck?.pose_deg || [0, 60, 30, -50, 0, 90];
    const qYaw = (Number(v14Pose[0] || 0) * Math.PI) / 180;
    const qShld = (Number(v14Pose[1] || 60) * Math.PI) / 180;
    const qElb = (Number(v14Pose[2] || 30) * Math.PI) / 180;
    const qTilt = (Number(v14Pose[3] || -50) * Math.PI) / 180;
    const qHeadYaw = (Number(v14Pose[4] || 0) * Math.PI) / 180;
    const qRoll = (Number(v14Pose[5] || 90) * Math.PI) / 180;
    const armHi = selectedSensor === 'v14_arm';
    // Base turret above platform (z = 0.56)
    const pTurret = [0.0, -0.02, 0.57];
    drawBox3D(ctx, pTurret[0], pTurret[1], pTurret[2], 0.08, 0.09, 0.05, 0, w, h, 'rgba(45, 51, 59, 0.95)', armHi ? '#6ee7be' : '#94a3b8');
    // Curved Link 1 (V14_shoulder_link, length ~0.125 m)
    const l1Len = 0.125;
    const pElbow = [
      pTurret[0] + Math.sin(qYaw) * Math.sin(qShld) * l1Len,
      pTurret[1] - Math.cos(qYaw) * Math.sin(qShld) * l1Len,
      pTurret[2] - Math.cos(qShld) * l1Len * 0.45 + 0.04
    ];
    drawLine3D(ctx, pTurret, pElbow, w, h, armHi ? '#6ee7be' : '#64748b', 5);
    // Curved Link 2 (V14_second_arm, length ~0.150 m)
    const l2Len = 0.15;
    const totPitch = qShld + qElb;
    const pWrist = [
      pElbow[0] + Math.sin(qYaw) * Math.cos(totPitch * 0.4) * 0.04,
      pElbow[1] - Math.cos(qYaw) * Math.cos(totPitch * 0.4) * 0.11,
      pElbow[2] + Math.sin(totPitch * 0.65) * l2Len
    ];
    drawLine3D(ctx, pElbow, pWrist, w, h, armHi ? '#38bdf8' : '#94a3b8', 4.5);
    // V14 Head Fork + Roll Pod + Direct-Drive MagSafe iPhone 17
    const pHead = [
      pWrist[0] + Math.sin(qYaw + qHeadYaw * 0.5) * 0.03,
      pWrist[1] - 0.04,
      pWrist[2] + 0.055 + Math.sin(-qTilt * 0.35) * 0.03
    ];
    drawLine3D(ctx, pWrist, pHead, w, h, '#e2e8f0', 3.5);
    const phoneW = Math.abs(Math.sin(qRoll)) > 0.5 ? 0.14 : 0.075;
    const phoneH = Math.abs(Math.sin(qRoll)) > 0.5 ? 0.075 : 0.14;
    drawBox3D(ctx, pHead[0], pHead[1] - 0.02, pHead[2], phoneW, 0.015, phoneH, 0.15, w, h, 'rgba(29, 42, 68, 0.94)', armHi ? '#6ee7be' : '#60a5fa');

    // 11. 3D Callout Labels
    const callouts = [
      { id: 'v14_arm', pos: [pHead[0] + 0.09, pHead[1], pHead[2] + 0.02], label: `V14 Imperial Arm (${(brain?.v14_neck?.target || 'landscape')})` },
      { id: 'kinect_rgbd', pos: [0, 0, 0.63], label: `Kinect RGB-D (${neckDeg.toFixed(1)}°)` },
      { id: 'body_eye', pos: [0.14, -0.04, 0.36], label: `LCD Eyes (${(brain?.mood?.state || 'curious')})` },
      { id: 'lidar_ld19', pos: [-0.14, -0.06, 0.24], label: '360° LD19 LiDAR' },
      { id: 'tof_sensors', pos: [-0.16, -0.25, 0.13], label: 'Front 8×8 ToF 1 & 2' },
      { id: 'tof_sensors', pos: [-0.16, 0.26, 0.13], label: 'Rear 8×8 ToF 3' },
      { id: 'power_m18', pos: [0.14, 0.14, 0.18], label: `24 V battery (${batteryReading('voltage_v')})` },
      { id: 'roomba_base', pos: [0.26, 0.12, 0.05], label: 'Roomba base' }
    ];
    ctx.font = '600 11px system-ui';
    callouts.filter(c => c.id === selectedSensor).forEach(c => {
      const p = project3D(c.pos[0], c.pos[1], c.pos[2], w, h);
      if (!p) return;
      const active = selectedSensor === c.id;
      ctx.fillStyle = active ? '#6ee7be' : 'rgba(226, 241, 248, 0.82)';
      ctx.font = '600 13px system-ui';
      const label = SENSOR_META[c.id]?.title || c.label;
      ctx.fillText(label, Math.max(12, Math.min(p[0] + 14, w - ctx.measureText(label).width - 12)), p[1] - 15);
    });

    // Top-left 3D HUD instruction
    ctx.fillStyle = '#8ca4b2';
    ctx.font = '11.5px system-ui';
    ctx.fillText('Body schematic · Drag to rotate · Scroll to zoom', 12, 20);
  }

  function wireControls() {
    const canvas = byId('toto-3d-canvas');
    if (!canvas) return;

    canvas.addEventListener('pointerdown', e => {
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    });
    canvas.addEventListener('pointermove', e => {
      if (!dragging) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      camYaw += dx * 0.01;
      camPitch = Math.max(-0.15, Math.min(1.25, camPitch + dy * 0.008));
    });
    const stopDrag = () => { dragging = false; };
    canvas.addEventListener('pointerup', stopDrag);
    canvas.addEventListener('pointercancel', stopDrag);
    canvas.addEventListener('wheel', e => {
      e.preventDefault();
      camZoom = Math.max(0.65, Math.min(1.65, camZoom - e.deltaY * 0.001));
    }, { passive: false });

    // 3D Layer toggle chips
    const layerLabels = {
      lidar: 'Lidar returns',
      tof: 'ToF returns',
      depth: '🎥 3D Kinect Depth Curtain',
      orbit: 'Rotate view'
    };
    document.querySelectorAll('[data-3d-layer]').forEach(btn => {
      btn.addEventListener('click', () => {
        const key = btn.getAttribute('data-3d-layer');
        if (!(key in layers3D)) return;
        layers3D[key] = !layers3D[key];
        btn.classList.toggle('active', layers3D[key]);
        btn.setAttribute('aria-pressed', String(layers3D[key]));
        btn.textContent = `${layerLabels[key]}: ${layers3D[key] ? 'ON' : 'OFF'}`;
      });
    });

    // Sensor selector chips
    document.querySelectorAll('[data-sensor-select]').forEach(btn => {
      btn.addEventListener('click', () => {
        selectedSensor = btn.getAttribute('data-sensor-select');
        document.querySelectorAll('[data-sensor-select]').forEach(b => b.classList.toggle('active', b === btn));
        const meta = SENSOR_META[selectedSensor];
        if (meta?.orbit) {
          camYaw = meta.orbit.yaw;
          camPitch = meta.orbit.pitch;
        }
        renderBrainUI();
      });
    });

    // Neck tilt slider & presets
    const slider = byId('cmd-neck-slider');
    const sliderVal = byId('cmd-neck-val');
    if (slider) {
      slider.addEventListener('input', () => {
        simNeckDeg = Number(slider.value);
        if (sliderVal) sliderVal.textContent = `${simNeckDeg.toFixed(1)}°`;
      });
      slider.addEventListener('change', () => {
        postBrainAction({ action: 'neck_tilt', deg: Number(slider.value), eye: 'curious' });
      });
    }
    document.querySelectorAll('[data-neck-preset]').forEach(btn => {
      btn.addEventListener('click', () => {
        const deg = Number(btn.getAttribute('data-neck-preset'));
        if (slider) slider.value = String(deg);
        if (sliderVal) sliderVal.textContent = `${deg.toFixed(1)}°`;
        simNeckDeg = deg;
        postBrainAction({ action: 'neck_tilt', deg, eye: deg > 10 ? 'happy' : 'curious' });
      });
    });

    // Expressive gestures & actions
    document.querySelectorAll('[data-brain-gesture]').forEach(btn => {
      btn.addEventListener('click', () => {
        postBrainAction({ action: 'gesture', gesture: btn.getAttribute('data-brain-gesture') });
      });
    });

    // Droid Binary Soundboard (browser WebAudio synth + physical M1A speaker)
    document.querySelectorAll('[data-play-motif]').forEach(btn => {
      btn.addEventListener('click', () => {
        const motif = btn.getAttribute('data-play-motif');
        playBrowserMotif(motif);
        postBrainAction({ action: 'play_motif', motif });
      });
    });

    // Speak Out Loud on Toto's physical M1A speaker
    const speakForm = byId('cmd-speak-form');
    const speakInput = byId('cmd-speak-input');
    if (speakForm && speakInput) {
      speakForm.addEventListener('submit', e => {
        e.preventDefault();
        const text = speakInput.value.trim();
        if (!text) return;
        speakInput.value = '';
        playBrowserMotif('happy');
        postBrainAction({ action: 'speak_phrase', text, motif: 'happy' });
      });
    }
    document.querySelectorAll('[data-speak-preset]').forEach(btn => {
      btn.addEventListener('click', () => {
        const text = btn.getAttribute('data-speak-preset');
        playBrowserMotif('happy');
        postBrainAction({ action: 'speak_phrase', text, motif: 'happy' });
      });
    });

    byId('cmd-scan-now')?.addEventListener('click', () => postBrainAction({ action: 'scan_now' }));
    byId('cmd-sentry-watch')?.addEventListener('click', () => postBrainAction({ action: 'sentry_watch' }));
    byId('cmd-self-check')?.addEventListener('click', () => postBrainAction({ action: 'self_check' }));
    byId('cmd-find-cats')?.addEventListener('click', () => postBrainAction({ action: 'play_with_cats' }));
    byId('cmd-find-face')?.addEventListener('click', () => postBrainAction({ action: 'find_face' }));
    byId('cmd-describe-scene')?.addEventListener('click', () => postBrainAction({ action: 'describe_scene' }));

    document.querySelectorAll('[data-v14-action]').forEach(btn => {
      btn.addEventListener('click', () => {
        const act = btn.getAttribute('data-v14-action');
        selectedSensor = 'v14_arm';
        playBrowserMotif(act === 'neck_k2so_tilt' || act === 'sound_direction' ? 'curious' : 'happy');
        postBrainAction({ action: act });
      });
    });

    byId('cmd-tether-toggle')?.addEventListener('click', () => {
      const current = brain?.tether?.tethered !== false;
      postBrainAction({ action: 'set_tether', tethered: !current, reason: 'dashboard_button' });
    });

    // Click on House Map canvas to select (x_m, y_m) for pinning or A* route preview
    const mapCanvas = byId('brain-map-canvas');
    if (mapCanvas) {
      mapCanvas.style.cursor = 'crosshair';
      mapCanvas.addEventListener('click', e => {
        const rect = mapCanvas.getBoundingClientRect();
        const sx = (e.clientX - rect.left) * (mapCanvas.width / Math.max(1, rect.width));
        const sy = (e.clientY - rect.top) * (mapCanvas.height / Math.max(1, rect.height));
        const scale = 44;
        const cx = mapCanvas.width * 0.36;
        const cy = mapCanvas.height * 0.56;
        const xm = Number(((sx - cx) / scale).toFixed(2));
        const ym = Number(((cy - sy) / scale).toFixed(2));
        clickedMapCoord = { x_m: xm, y_m: ym };
        renderHouseMapCanvas();
        const input = byId('cmd-pin-room-name');
        const label = (input?.value || '').trim();
        if (label) {
          setToast(`Selected (${xm.toFixed(2)}m, ${ym.toFixed(2)}m) — click "📍 Pin Goal" to pin "${label}" here!`);
        } else {
          setToast(`Selected map point (${xm.toFixed(2)}m, ${ym.toFixed(2)}m) — type a landmark name and click "📍 Pin Goal", or previewing A* route…`);
          postBrainAction({ action: 'plan_goal', target: `point (${xm.toFixed(1)}, ${ym.toFixed(1)})`, x_m: xm, y_m: ym, preview_only: true });
        }
      });
    }

    // Goal / A* Route Planner buttons
    document.querySelectorAll('[data-plan-goal]').forEach(btn => {
      btn.addEventListener('click', () => {
        const target = btn.getAttribute('data-plan-goal');
        postBrainAction({ action: 'plan_goal', target, preview_only: true });
      });
    });

    byId('cmd-pin-room-btn')?.addEventListener('click', () => {
      const input = byId('cmd-pin-room-name');
      const label = (input?.value || '').trim();
      if (!label) {
        setToast('Enter a room or landmark name (e.g., kitchen, cat tree) to pin.');
        return;
      }
      if (clickedMapCoord) {
        postBrainAction({ action: 'pin_place', label, x_m: clickedMapCoord.x_m, y_m: clickedMapCoord.y_m });
        clickedMapCoord = null;
      } else {
        postBrainAction({ action: 'pin_place', label, distance_m: 1.5, bearing_deg: 0.0 });
      }
      input.value = '';
    });

    // Quick Chat bar bridged to the main Talk to Toto chat form
    const qForm = byId('cmd-quick-chat-form');
    const qInput = byId('cmd-quick-chat-input');
    const forwardChat = (text, withVision = false) => {
      const mainInput = byId('chat-text');
      const mainForm = byId('chat-form');
      const lookBtn = byId('look');
      if (mainInput && mainForm) {
        mainInput.value = text;
        if (withVision && lookBtn) lookBtn.click();
        else mainForm.requestSubmit ? mainForm.requestSubmit() : mainForm.dispatchEvent(new Event('submit', { cancelable: true }));
        setToast(`Sent to Toto: "${text}" — see reply in Talk to Toto below.`);
      }
    };
    if (qForm && qInput) {
      qForm.addEventListener('submit', e => {
        e.preventDefault();
        const txt = qInput.value.trim();
        if (!txt) return;
        qInput.value = '';
        forwardChat(txt, false);
      });
    }
    document.querySelectorAll('[data-quick-chat]').forEach(btn => {
      btn.addEventListener('click', () => {
        const prompt = btn.getAttribute('data-quick-chat');
        const vis = btn.getAttribute('data-quick-vision') === '1';
        forwardChat(prompt, vis);
      });
    });

    setInterval(render3DToto, 60);
    pollBrain();
    setInterval(pollBrain, 2500);
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', wireControls);
    } else {
      wireControls();
    }
  }
})();
