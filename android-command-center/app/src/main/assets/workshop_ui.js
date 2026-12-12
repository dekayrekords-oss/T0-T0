(() => {
  'use strict';
  if (!window.TotoUI) return;
  const { el, selectScreen, sendRobotAction } = window.TotoUI;

  const mainContent = document.getElementById('main-content');
  const wsMount = document.getElementById('workshop-mount');

  // Home Elements
  const homeOpenBtn = document.getElementById('home-open-latest-btn');
  const homeGotoLifeBtn = document.getElementById('home-goto-life-btn');
  const homeWorldCanvas = document.getElementById('home-world-canvas');
  const homeWorldRoom = document.getElementById('home-world-room');
  const homeWorldDoing = document.getElementById('home-world-doing');
  const homeWorkTitle = document.getElementById('home-work-title');
  const homeWorkPct = document.getElementById('home-work-pct');
  const homeWorkBar = document.getElementById('home-work-bar');
  const homeBlendsBar = document.getElementById('home-blends-bar');
  const homeReqTitle = document.getElementById('home-req-title');
  const homeReqDetail = document.getElementById('home-req-detail');
  const homeReqAccept = document.getElementById('home-req-accept');
  const homeReqDecline = document.getElementById('home-req-decline');
  const hudQuickDeclineBtn = document.getElementById('hud-quick-decline-btn');
  const homeMakingCanvas = document.getElementById('home-making-canvas');
  const homeMakingBadge = document.getElementById('home-making-badge');
  const homeMakingTitle = document.getElementById('home-making-title');
  const homeMakingVer = document.getElementById('home-making-ver');
  const homeMakingPills = document.getElementById('home-making-pills');
  const homeMakingWhyBox = document.getElementById('home-making-why-box');
  const homeMakingOpenBtn = document.getElementById('home-making-open-btn');
  const homeMakingWhyBtn = document.getElementById('home-making-why-btn');
  const homeMaking3dBtn = document.getElementById('home-making-3d-btn');
  const homeMakingVerifyBtn = document.getElementById('home-making-verify-btn');
  const homeMakingStopBtn = document.getElementById('home-making-stop-btn');
  const homeMakingRemoveBtn = document.getElementById('home-making-remove-btn');

  // Notifications & Player Modal
  const bellBtn = document.getElementById('notif-bell-btn');
  const bellBadge = document.getElementById('notif-badge');
  const notifModal = document.getElementById('notif-modal');
  const notifList = document.getElementById('notif-list');
  const notifClose = document.getElementById('notif-close-btn');
  const notifMarkAll = document.getElementById('notif-mark-all-btn');

  const playerModal = document.getElementById('player-modal');
  const playerFrame = document.getElementById('creation-frame');
  const playerTitle = document.getElementById('player-title');
  const playerVerSel = document.getElementById('player-version-select');
  const playerChangelog = document.getElementById('player-changelog');
  const playerWhyBtn = document.getElementById('player-why-btn');
  const playerRevisitBtn = document.getElementById('player-revisit-btn');
  const playerStopBtn = document.getElementById('player-stop-btn');
  const playerRemoveBtn = document.getElementById('player-remove-btn');
  const playerCloseBtn = document.getElementById('player-close-btn');
  const playerBodyLinkBtn = document.getElementById('player-body-link-btn');
  const playerWheelsBtn = document.getElementById('player-wheels-btn');

  const bgNotifBtn = document.getElementById('btn-toggle-bg-notifs');
  const testNotifBtn = document.getElementById('btn-send-test-notif');
  const opsNotifStatus = document.getElementById('ops-notif-status');

  let workshopData = null;
  let latestSummary = null;
  let notifData = { unread_count: 0, items: [] };
  let appSettings = { bgNotifications: false, hasNotifPermission: false, versionName: '2.2.0' };
  let activePlayerProject = null;
  let selectedPreviewId = null;
  let previewYaw = -0.68;
  let previewPitch = 0.46;
  let previewDragging = false;
  let previewLastX = 0;
  let previewLastY = 0;
  const PRINT_PART_ROTATION = ['toto_cable_clip', 'cat_treat_puzzle', 'tof_bumper_hood', 'dock_guide_ramp', 'under_desk_cable_tray', 'battery_caddy', 'wall_hook_organizer'];
  let nextPrintIdx = 0;
  let workshopFetchedAt = 0;
  let wsSubTab = 'world'; // 'world' | 'play' | 'ideas' | 'diary'
  let lastWorkshopSig = '';
  let activeWhyTarget = null; // { boxEl, key }
  const whyExplanationCache = new Map();

  function isItemWorkStopped(item) {
    if (!item) return false;
    return item.status === 'stopped' || item.status === 'shelved' || !!item.work_stopped || !!item.locked;
  }

  function toggleStopWorkOnItem({ projectId = '', ideaId = '', item = null }) {
    const currentlyStopped = isItemWorkStopped(item);
    const title = item?.title || 'this project';
    postWorkshop({
      action: currentlyStopped ? 'resume_project' : 'stop_project',
      project_id: projectId,
      idea_id: ideaId,
      stopped: !currentlyStopped,
    }, true);
    window.TotoUI.setToast(
      currentlyStopped
        ? `Resumed Toto’s updates for "${title}".`
        : `Stopped Toto from working any further on "${title}".`
    );
  }

  function removeWorkshopItem({ projectId = '', ideaId = '', item = null, closePlayer = false }) {
    const title = item?.title || 'this project';
    if (!window.confirm(`Remove "${title}" and stop Toto from working on it any further?`)) {
      return;
    }
    if (closePlayer && playerModal) {
      playerModal.hidden = true;
      activeBodyPort = null;
      playerFrame.srcdoc = '';
      activePlayerProject = null;
    }
    if (selectedPreviewId && selectedPreviewId === projectId) {
      selectedPreviewId = null;
    }
    if (homeMakingWhyBox) homeMakingWhyBox.hidden = true;
    postWorkshop({
      action: 'remove_project',
      project_id: projectId,
      idea_id: ideaId,
    }, true);
    window.TotoUI.setToast(`Removed "${title}" from Toto’s Workshop.`);
  }

  function buildLocalExplanation(item) {
    if (!item) return null;
    const is3d = item.theme === 'cad_3d_print' || !!item.stl_audit;
    const isUtil = String(item.theme || '').includes('utility');
    const lastRev = Array.isArray(item.revisions) && item.revisions.length ? item.revisions[item.revisions.length - 1] : null;
    const ver = item.verification || lastRev?.verification || {};
    const audit = item.stl_audit || {};
    const dims = Array.isArray(audit.dimensions_mm) && audit.dimensions_mm.length === 3
      ? `${audit.dimensions_mm[0]}×${audit.dimensions_mm[1]}×${audit.dimensions_mm[2]} mm`
      : '';
    const howItWorks = is3d
      ? `3D-printable parametric CAD part (${dims || 'PETG/PLA'}, ${audit.triangle_count || 68} triangles, watertight .STL + editable OpenSCAD .SCAD). ${item.brief || ''}`
      : (isUtil
        ? `Interactive house/droid diagnostic & planning tool (${item.brief || 'live calculators and interactive controls'}).`
        : (item.brief || item.pitch || 'Interactive sandboxed creation linked to Toto’s virtual workbench.'));
    const whyUseful = item.why_useful
      || (is3d
        ? 'Designed so you can 3D print physical hardware upgrades for Toto’s chassis/sensors or helpful organizers and cat toys around the house.'
        : (isUtil
          ? 'Built to help plan Toto’s 340 mm doorway navigation, Kinect FOV cat tracking, 24 V battery runtime, or Mochi & Bonez care routines.'
          : (item.pitch || 'Built to practice sensor-linked interaction and share something fun from Toto’s workbench.')));
    const whatInspired = item.inspirer || lastRev?.why_changed || item.last_why_changed || 'Live house observations, Mochi & Bonez activity, and workbench experiments.';
    const verifyText = ver.summary
      ? `${ver.summary}${ver.critique ? ' — ' + ver.critique : ''}`
      : 'Verified by workbench structural & sandbox safety audit.';
    return {
      title: item.title || 'Toto’s Creation',
      version: item.version || 1,
      explanation: item.explanation || `${item.title || 'This creation'} is ${howItWorks} I built it because: ${whatInspired} How it helps us: ${whyUseful}`,
      inspirer: whatInspired,
      why_useful: whyUseful,
      how_it_works: howItWorks,
      what_changed: lastRev?.what_changed || item.last_what_changed || '',
      why_changed: lastRev?.why_changed || item.last_why_changed || '',
      verification_summary: verifyText,
    };
  }

  function renderWhyBoxContent(boxEl, info, loadingMore = false) {
    if (!boxEl || !info) return;
    boxEl.hidden = false;
    const rows = [
      el('div', { style: 'font-weight:700;color:#7dd3fc;margin-bottom:4px;', text: `❓ Toto Explains: ${info.title}${info.version ? ' (v' + info.version + ')' : ''}` }),
      el('div', { style: 'color:#f0f9ff;line-height:1.45;margin-bottom:6px;', text: info.explanation || '' }),
      el('div', { style: 'font-size:11.5px;color:#bae6fd;margin-top:3px;', text: `💡 Why I made it & what inspired it: ${info.inspirer || info.why_useful || ''}` }),
      el('div', { style: 'font-size:11.5px;color:#a7f3d0;margin-top:3px;', text: `⚙️ How it works & helps us: ${info.how_it_works || info.why_useful || ''}` }),
    ];
    if (info.what_changed || info.why_changed) {
      rows.push(el('div', { style: 'font-size:11.5px;color:#fde68a;margin-top:3px;', text: `🔧 Latest revision: ${info.what_changed || ''}${info.why_changed ? ' (' + info.why_changed + ')' : ''}` }));
    }
    if (info.verification_summary || info.verification?.summary) {
      const vTxt = info.verification_summary || `${info.verification.summary}: ${info.verification.critique || ''}`;
      rows.push(el('div', { style: 'font-size:11.5px;color:#6ee7be;margin-top:3px;', text: `✅ Smart-Model Verification: ${vTxt}` }));
    }
    if (loadingMore) {
      rows.push(el('div', { style: 'font-size:11px;color:#93c5fd;margin-top:4px;font-style:italic;', text: '🧠 Asking Toto’s smart model for deeper details…' }));
    }
    boxEl.replaceChildren(...rows);
  }

  function requestWhyExplanation({ projectId = '', ideaId = '', item = null, boxEl = null }) {
    const key = projectId ? `proj:${projectId}` : (ideaId ? `idea:${ideaId}` : `item:${item?.id || ''}`);
    if (boxEl && !boxEl.hidden && activeWhyTarget?.boxEl === boxEl && activeWhyTarget?.key === key) {
      boxEl.hidden = true;
      activeWhyTarget = null;
      return;
    }
    const cached = whyExplanationCache.get(key);
    const localInfo = cached || buildLocalExplanation(item);
    if (boxEl && localInfo) {
      renderWhyBoxContent(boxEl, localInfo, !cached && window.TotoUI.isConnected());
    }
    activeWhyTarget = { boxEl, key };
    if (window.TotoUI.isConnected() && (projectId || ideaId)) {
      postWorkshop({ action: 'explain_why', project_id: projectId, idea_id: ideaId }, false);
    }
  }

  // Game <-> Robot Body Link State
  let bodyLinkEnabled = true;
  let allowGameWheels = false;
  let activeBodyPort = null;
  let lastReactionSentAt = 0;

  function formatTs(ts) {
    if (!Number.isFinite(ts) || ts <= 0) return '';
    try {
      return new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
    } catch { return ''; }
  }

  function postWorkshop(payload, forceRender = false) {
    if (!window.TotoUI.isConnected()) {
      window.TotoUI.setToast('Connect to Toto first.');
      return;
    }
    if (forceRender) lastWorkshopSig = '';
    window.TotoAndroid?.postWorkshopAction?.(JSON.stringify(payload));
  }

  // --- Shared Animated Virtual World Canvas Renderer ---
  let worldAnimT = 0;
  function drawVirtualWorld(canvas, ws, brain) {
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height;
    const vw = ws?.virtual_world || {};
    const loc = vw.location || 'workbench';
    const tod = vw.time_of_day || 'night';
    const music = brain?.music || brain?.mind?.music || {};
    const musicPlaying = music.music_playing === true;
    const hasCatReal = Array.isArray(brain?.cat_sightings) && brain.cat_sightings.length > 0;
    const thinking = brain?.mind?.activity || '';

    // Sky / backdrop lighting
    const skyColors = {
      night: ['#091220', '#101d2d'],
      evening: ['#25172b', '#141f2d'],
      morning: ['#193347', '#132635'],
      afternoon: ['#15384d', '#112533'],
    }[tod] || ['#091220', '#101d2d'];
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, skyColors[0]);
    grad.addColorStop(1, skyColors[1]);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    // Stars at night / evening
    if (tod === 'night' || tod === 'evening') {
      ctx.fillStyle = 'rgba(226,242,255,0.55)';
      for (let i = 0; i < 18; i++) {
        const sx = ((i * 97 + 41) % (w - 40)) + 20;
        const sy = ((i * 53 + 17) % Math.round(h * 0.42)) + 12;
        const r = (i % 3 === 0 ? 1.8 : 1.1) * (0.75 + 0.25 * Math.sin(worldAnimT * 2 + i));
        ctx.beginPath(); ctx.arc(sx, sy, r, 0, Math.PI * 2); ctx.fill();
      }
    }

    // Floor rug
    ctx.fillStyle = '#152535';
    ctx.fillRect(0, h * 0.68, w, h * 0.32);
    ctx.fillStyle = '#1d3347';
    ctx.beginPath();
    ctx.ellipse(w * 0.5, h * 0.80, w * 0.42, h * 0.13, 0, 0, Math.PI * 2);
    ctx.fill();

    // Skylight window blended with room state
    ctx.fillStyle = tod === 'night' ? '#0b182a' : '#244b66';
    ctx.strokeStyle = '#365872';
    ctx.lineWidth = 3;
    ctx.fillRect(w * 0.64, h * 0.14, w * 0.28, h * 0.36);
    ctx.strokeRect(w * 0.64, h * 0.14, w * 0.28, h * 0.36);
    if (tod === 'night') {
      ctx.fillStyle = '#fde68a';
      ctx.beginPath(); ctx.arc(w * 0.72, h * 0.25, 11, 0, Math.PI * 2); ctx.fill();
    }

    // Room-specific centerpiece
    if (loc === 'workbench' || loc === 'archive_library') {
      ctx.fillStyle = '#243c4f';
      ctx.fillRect(w * 0.08, h * 0.53, w * 0.34, h * 0.18);
      // Monitor glowing with game code / radar
      ctx.fillStyle = '#07141d';
      ctx.strokeStyle = '#6ee7be';
      ctx.lineWidth = 2;
      ctx.fillRect(w * 0.13, h * 0.36, w * 0.20, h * 0.17);
      ctx.strokeRect(w * 0.13, h * 0.36, w * 0.20, h * 0.17);
      ctx.fillStyle = '#6ee7be';
      const scanX = w * 0.145 + ((Math.sin(worldAnimT * 2.2) + 1) * 0.5) * (w * 0.15);
      ctx.fillRect(scanX, h * 0.41, 8, 8);
      ctx.fillStyle = 'rgba(252,211,77,0.18)';
      ctx.beginPath(); ctx.arc(w * 0.37, h * 0.49, 26, 0, Math.PI * 2); ctx.fill();
    }
    if (loc === 'music_nook' || musicPlaying) {
      ctx.fillStyle = '#1b2b3d';
      ctx.strokeStyle = musicPlaying ? '#f9a8d4' : '#3e5e78';
      ctx.lineWidth = 2;
      ctx.fillRect(w * 0.07, h * 0.42, 34, 62);
      ctx.strokeRect(w * 0.07, h * 0.42, 34, 62);
      if (musicPlaying) {
        ctx.fillStyle = '#f9a8d4';
        ctx.font = 'bold 16px sans-serif';
        ctx.fillText('♪', w * 0.13, h * 0.35 - ((worldAnimT * 18) % 24));
        ctx.fillText('♫', w * 0.19, h * 0.30 - (((worldAnimT + 0.7) * 16) % 24));
      }
    }
    if (loc === 'charging_hammock') {
      ctx.strokeStyle = '#6ee7be';
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(w * 0.14, h * 0.46);
      ctx.quadraticCurveTo(w * 0.32, h * 0.68, w * 0.50, h * 0.46);
      ctx.stroke();
    }

    // Virtual Mochi & Bonez silhouettes when real cats are in Toto's memory
    if (hasCatReal || loc === 'observation_window') {
      const cx = w * 0.78, cy = h * 0.67;
      ctx.fillStyle = '#e2e8f0';
      ctx.beginPath(); ctx.arc(cx, cy, 11, 0, Math.PI * 2); ctx.fill();
      ctx.beginPath();
      ctx.moveTo(cx - 9, cy - 6); ctx.lineTo(cx - 5, cy - 16); ctx.lineTo(cx - 1, cy - 8);
      ctx.moveTo(cx + 9, cy - 6); ctx.lineTo(cx + 5, cy - 16); ctx.lineTo(cx + 1, cy - 8);
      ctx.fill();
      ctx.strokeStyle = '#e2e8f0'; ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.moveTo(cx + 10, cy + 4);
      ctx.quadraticCurveTo(cx + 22, cy - 4 + Math.sin(worldAnimT * 3) * 4, cx + 26, cy + 5);
      ctx.stroke();
    }

    // Toto Virtual Droid Avatar
    const bob = thinking === 'resting_respectfully' ? Math.sin(worldAnimT * 1.4) * 1.8 : Math.sin(worldAnimT * 3.0) * 3.5;
    const dx = loc === 'observation_window' ? w * 0.58 : loc === 'charging_hammock' ? w * 0.32 : w * 0.48;
    const dy = h * 0.64 + bob;
    // Shadow
    ctx.fillStyle = 'rgba(0,0,0,0.35)';
    ctx.beginPath(); ctx.ellipse(dx, h * 0.72, 26, 7, 0, 0, Math.PI * 2); ctx.fill();
    // Base + shell
    ctx.fillStyle = '#1b2c3b'; ctx.strokeStyle = '#6ee7be'; ctx.lineWidth = 2.2;
    ctx.beginPath(); ctx.roundRect(dx - 24, dy - 12, 48, 28, 12); ctx.fill(); ctx.stroke();
    // Eye faceplate
    ctx.fillStyle = '#091521';
    ctx.beginPath(); ctx.roundRect(dx - 17, dy - 6, 34, 15, 7); ctx.fill();
    const blink = (Math.sin(worldAnimT * 1.3) > 0.96);
    ctx.fillStyle = thinking === 'resting_respectfully' ? '#93c5fd' : '#6ee7be';
    if (blink) {
      ctx.fillRect(dx - 10, dy + 1, 7, 2);
      ctx.fillRect(dx + 3, dy + 1, 7, 2);
    } else {
      ctx.beginPath(); ctx.arc(dx - 7, dy + 2, 3.3, 0, Math.PI * 2); ctx.arc(dx + 7, dy + 2, 3.3, 0, Math.PI * 2); ctx.fill();
    }
    // Kinect head bar on mast
    ctx.fillStyle = '#94a3b8'; ctx.fillRect(dx - 3, dy - 26, 6, 14);
    ctx.fillStyle = '#0f172a'; ctx.strokeStyle = '#7dd3fc'; ctx.lineWidth = 1.6;
    ctx.beginPath(); ctx.roundRect(dx - 22, dy - 35, 44, 10, 4); ctx.fill(); ctx.stroke();

    // Location tag badge
    ctx.fillStyle = 'rgba(8,17,26,0.78)';
    ctx.beginPath(); ctx.roundRect(10, 10, 162, 24, 8); ctx.fill();
    ctx.fillStyle = '#6ee7be'; ctx.font = '600 11px sans-serif';
    ctx.fillText(`📍 ${vw.location_label || 'Cozy Workbench'}`, 18, 26);

    // Floating holographic blueprint above Toto's workbench showing what he is making
    const activeProj = getActivePreviewProject();
    if (activeProj) {
      const hx = w * 0.23, hy = h * 0.22;
      ctx.fillStyle = 'rgba(56,189,248,0.10)';
      ctx.beginPath();
      ctx.moveTo(w * 0.16, h * 0.36);
      ctx.lineTo(w * 0.30, h * 0.36);
      ctx.lineTo(hx + 58, hy - 18);
      ctx.lineTo(hx - 58, hy - 18);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = 'rgba(110,231,190,0.75)';
      ctx.lineWidth = 1.4;
      ctx.save();
      ctx.translate(hx, hy);
      const a = worldAnimT * 0.8;
      for (let i = -1; i <= 1; i++) {
        const ox = Math.cos(a + i) * 18, oy = Math.sin(a + i) * 7;
        ctx.strokeRect(ox - 14, oy - 9, 28, 18);
      }
      ctx.restore();
      ctx.fillStyle = '#7dd3fc';
      ctx.font = '600 10px sans-serif';
      ctx.fillText(`🔨 Making: ${(activeProj.title || '').slice(0, 26)}`, 14, h - 10);
    }
  }

  function getActivePreviewProject() {
    const projs = Array.isArray(workshopData?.projects) ? workshopData.projects : [];
    if (selectedPreviewId) {
      const found = projs.find(p => p.id === selectedPreviewId);
      if (found) return found;
    }
    return workshopData?.latest_project || projs[0] || latestSummary || null;
  }

  function buildPreviewBoxes(partKind, params, sliceFrac = 1.0) {
    const w = Number(params?.outer_width_mm || 46);
    const d = Number(params?.outer_depth_mm || 34);
    const fullH = Number(params?.height_mm || 20);
    const h = Math.max(2, fullH * sliceFrac);
    const wall = Number(params?.wall_mm || 3.0);
    const ch = Math.min(w * 0.45, Number(params?.channel_mm || 8.5));
    const hw = w / 2, hd = d / 2;
    const b = [];
    if (partKind === 'under_desk_cable_tray') {
      b.push([-hw, -hd, 0, hw, hd, Math.min(h, wall)]);
      if (h > wall) {
        b.push([-hw, -hd, wall, hw, -hd + wall, h]);
        const slots = 5, pitch = w / slots, tw = Math.max(wall, pitch - ch);
        for (let i = 0; i < slots; i++) {
          const xl = -hw + i * pitch;
          b.push([xl, -hd + wall, wall, Math.min(hw, xl + tw), hd, h]);
        }
      }
    } else if (partKind === 'wall_hook_organizer') {
      b.push([-hw, -hd, 0, hw, -hd + wall * 1.4, h]);
      b.push([-hw, -hd, 0, hw, hd, Math.min(h, wall * 1.5)]);
      b.push([-hw, hd - wall * 1.3, 0, hw, hd, Math.min(h, 26)]);
    } else if (partKind === 'cat_treat_puzzle') {
      b.push([-hw, -hd, 0, hw, hd, Math.min(h, wall)]);
      if (h > wall) {
        b.push([-hw, -hd, wall, hw, -hd + wall, h]);
        b.push([-hw, hd - wall, wall, hw, hd, h]);
        b.push([-hw, -hd + wall, wall, -hw + wall, hd - wall, h]);
        b.push([hw - wall, -hd + wall, wall, hw, hd - wall, h]);
        b.push([-hw * 0.55, -wall * 0.5, wall, hw * 0.55, wall * 0.5, h * 0.82]);
        b.push([-wall * 0.5, -hd * 0.55, wall, wall * 0.5, hd * 0.55, h * 0.82]);
      }
    } else if (partKind === 'dock_guide_ramp') {
      b.push([-hw, -hd, 0, hw, hd, Math.min(h, wall)]);
      if (h > wall) {
        const rw = Math.max(wall * 2, (w - ch * 2.2) * 0.25);
        b.push([-hw, -hd, wall, -hw + rw, hd, h]);
        b.push([hw - rw, -hd, wall, hw, hd, h]);
        b.push([-hw + rw, hd - wall * 1.5, wall, hw - rw, hd, h * 0.65]);
      }
    } else {
      const ear = Math.max(7, wall * 2.5);
      b.push([-hw, -hd, 0, hw, hd, Math.min(h, wall)]);
      if (h > wall) {
        b.push([-hw + ear, -hd, wall, -hw + ear + wall, hd, h]);
        b.push([hw - ear - wall, -hd, wall, hw - ear, hd, h]);
        b.push([-hw + ear, hd - wall, wall, hw - ear, hd, h]);
        const lip = Math.max(wall, ((w - 2 * ear) - ch) * 0.5);
        b.push([-hw + ear, -hd, wall, -hw + ear + lip, -hd + wall, h]);
        b.push([hw - ear - lip, -hd, wall, hw - ear, -hd + wall, h]);
      }
    }
    return { boxes: b, w, d, fullH, wall };
  }

  function bindPreviewOrbit(canvas) {
    if (!canvas || canvas.dataset.orbitBound === '1') return;
    canvas.dataset.orbitBound = '1';
    canvas.addEventListener('pointerdown', e => {
      previewDragging = true;
      previewLastX = e.clientX;
      previewLastY = e.clientY;
      try { canvas.setPointerCapture(e.pointerId); } catch {}
    });
    canvas.addEventListener('pointermove', e => {
      if (!previewDragging) return;
      previewYaw += (e.clientX - previewLastX) * 0.011;
      previewPitch = Math.max(0.12, Math.min(1.22, previewPitch + (e.clientY - previewLastY) * 0.011));
      previewLastX = e.clientX;
      previewLastY = e.clientY;
    });
    const stop = () => { previewDragging = false; };
    canvas.addEventListener('pointerup', stop);
    canvas.addEventListener('pointercancel', stop);
  }

  function drawMakingPreview(canvas, proj) {
    if (!canvas) return;
    bindPreviewOrbit(canvas);
    const ctx = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height;
    ctx.fillStyle = '#050c14';
    ctx.fillRect(0, 0, w, h);

    if (!proj) {
      ctx.fillStyle = '#8fb1c7';
      ctx.font = '600 13px sans-serif';
      ctx.fillText('Workbench clean — Toto builds self-upgrades & helpful tools (no solo games).', 20, h * 0.48);
      return;
    }

    const theme = proj.theme || 'cad_3d_print';
    const ver = proj.verification || {};
    const aud = proj.stl_audit || {};
    const cad = proj.cad_files || {};

    if (theme === 'cad_3d_print' || proj.stl_audit) {
      const partKind = cad.part_kind || aud.part_kind || (
        /cat|bowl|puzzle|treat/i.test(proj.title) ? 'cat_treat_puzzle'
        : /tof|bumper|hood/i.test(proj.title) ? 'tof_bumper_hood'
        : /dock|wedge|ramp/i.test(proj.title) ? 'dock_guide_ramp'
        : /comb|desk|tray/i.test(proj.title) ? 'under_desk_cable_tray'
        : /hook/i.test(proj.title) ? 'wall_hook_organizer'
        : 'toto_cable_clip'
      );
      const sliceCycle = 0.72 + 0.28 * (0.5 + 0.5 * Math.sin(worldAnimT * 0.7));
      const mesh = buildPreviewBoxes(partKind, aud.params || {}, sliceCycle);
      const scale = Math.min(w, h) / Math.max(92, Math.max(mesh.w, mesh.d) * 1.48);
      const cy = Math.cos(previewYaw), sy = Math.sin(previewYaw);
      const cp = Math.cos(previewPitch), sp = Math.sin(previewPitch);
      const proj3 = (x, y, z) => {
        const x1 = x * cy - y * sy, y1 = x * sy + y * cy;
        const y2 = y1 * cp - z * sp, z2 = y1 * sp + z * cp;
        return [w * 0.5 + x1 * scale, h * 0.64 - z2 * scale, y2];
      };

      // 3D print bed grid (20 mm squares)
      ctx.strokeStyle = 'rgba(56,189,248,0.18)';
      ctx.lineWidth = 1;
      for (let g = -100; g <= 100; g += 20) {
        const a = proj3(g, -100, 0), b = proj3(g, 100, 0);
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
        const c = proj3(-100, g, 0), d = proj3(100, g, 0);
        ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.lineTo(d[0], d[1]); ctx.stroke();
      }

      const faces = [];
      for (const [x0, y0, z0, x1, y1, z1] of mesh.boxes) {
        const c = [
          [x0,y0,z0],[x1,y0,z0],[x1,y1,z0],[x0,y1,z0],
          [x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1]
        ].map(p => proj3(p[0], p[1], p[2]));
        const defs = [
          [[0,1,2,3], '#103147'], [[4,5,6,7], '#257ca8'],
          [[0,1,5,4], '#1b5d80'], [[2,3,7,6], '#164b68'],
          [[1,2,6,5], '#1f688e'], [[0,3,7,4], '#14435d']
        ];
        for (const [idx, col] of defs) {
          const pts = idx.map(i => c[i]);
          const depth = (pts[0][2] + pts[1][2] + pts[2][2] + pts[3][2]) * 0.25;
          faces.push({ pts, col, depth });
        }
      }
      faces.sort((a, b) => b.depth - a.depth);
      for (const f of faces) {
        ctx.beginPath();
        f.pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
        ctx.closePath();
        ctx.fillStyle = f.col;
        ctx.fill();
        ctx.strokeStyle = '#6ee7be';
        ctx.lineWidth = 1.05;
        ctx.stroke();
      }

      // Top HUD overlay on canvas
      ctx.fillStyle = 'rgba(7,16,24,0.82)';
      ctx.beginPath(); ctx.roundRect(10, 10, w - 20, 28, 8); ctx.fill();
      ctx.fillStyle = '#6ee7be'; ctx.font = '700 11.5px sans-serif';
      const bbox = aud.bounding_box_mm || { x: mesh.w, y: mesh.d, z: mesh.fullH };
      ctx.fillText(
        `🖨️ 3D CAD: ${bbox.x}×${bbox.y}×${bbox.z} mm · ${aud.min_wall_mm || mesh.wall}mm wall · ${aud.estimated_filament_g || 12}g PLA · Drag to Spin`,
        18, 28
      );
    } else if (theme === 'toto_diagnostic_utility') {
      const cx = w * 0.5, cy = h * 0.58;
      const doorHalf = 135;
      ctx.fillStyle = '#38bdf8';
      ctx.fillRect(cx - doorHalf - 16, cy - 10, 16, 20);
      ctx.fillRect(cx + doorHalf, cy - 10, 16, 20);
      const sweep = Math.sin(worldAnimT * 1.1) * 0.18;
      ctx.fillStyle = 'rgba(110,231,190,0.18)';
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.arc(cx, cy, 118, -Math.PI * 0.74 + sweep, -Math.PI * 0.26 + sweep);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = '#6ee7be'; ctx.lineWidth = 2.6;
      ctx.beginPath(); ctx.arc(cx, cy, 58, 0, Math.PI * 2); ctx.stroke();
      ctx.strokeStyle = 'rgba(252,211,77,0.65)'; ctx.setLineDash([5, 4]);
      ctx.beginPath(); ctx.arc(cx, cy, 88, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
      ctx.fillStyle = '#6ee7be'; ctx.font = '700 12px sans-serif';
      ctx.fillText('🔧 Toto 340 mm Base Doorway Clearance & Kinect Cat-Tracking Cone', 16, 26);
    } else {
      // Live visual preview for games & house utilities
      const cx = w * 0.5 + Math.cos(worldAnimT * 1.6) * (w * 0.22);
      const cy = h * 0.54 + Math.sin(worldAnimT * 2.2) * (h * 0.16);
      ctx.strokeStyle = 'rgba(56,189,248,0.16)';
      for (let x = 0; x < w; x += 36) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
      for (let y = 0; y < h; y += 36) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
      ctx.fillStyle = '#fb7185';
      ctx.beginPath(); ctx.arc(cx, cy, 12, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = '#6ee7be'; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(cx, cy, 22 + Math.sin(worldAnimT * 4) * 5, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = '#e2e8f0';
      ctx.beginPath(); ctx.arc(w * 0.28, h * 0.62, 14, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#94a3b8';
      ctx.beginPath(); ctx.arc(w * 0.72, h * 0.44, 15, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#6ee7be'; ctx.font = '700 12px sans-serif';
      ctx.fillText(`🎮 Live Preview: ${proj.title} (v${proj.version || 1})`, 16, 26);
    }

    if (ver.summary) {
      ctx.fillStyle = 'rgba(6,33,26,0.88)';
      ctx.beginPath(); ctx.roundRect(10, h - 34, w - 20, 24, 7); ctx.fill();
      ctx.fillStyle = '#6ee7be'; ctx.font = '600 11px sans-serif';
      ctx.fillText(`✅ ${ver.summary} — ${(ver.critique || '').slice(0, 68)}`, 16, h - 18);
    }
  }

  function worldTick() {
    worldAnimT += 0.05;
    if (!previewDragging) previewYaw += 0.009;
    if (document.hidden || !playerModal.hidden) return;
    const primary = window.TotoUI.getActivePrimary?.() || 'home';
    const activeProj = getActivePreviewProject();
    if (primary === 'home') {
      if (homeWorldCanvas) drawVirtualWorld(homeWorldCanvas, workshopData, window.TotoUI.getLatestBrain?.());
      if (homeMakingCanvas) drawMakingPreview(homeMakingCanvas, activeProj);
    } else if (primary === 'workshop') {
      if (wsSubTab === 'world') {
        const wtCanvas = document.getElementById('world-tab-canvas');
        if (wtCanvas) drawVirtualWorld(wtCanvas, workshopData, window.TotoUI.getLatestBrain?.());
      }
      const wsMakeCanvas = document.getElementById('ws-making-canvas');
      if (wsMakeCanvas) drawMakingPreview(wsMakeCanvas, activeProj);
    }
  }
  setInterval(worldTick, 55);

  // --- Bi-Directional MessageChannel Game <-> Robot Body Player ---
  function pushTelemetryToGame() {
    if (!activeBodyPort || !bodyLinkEnabled || playerModal.hidden) return;
    const br = window.TotoUI.getLatestBrain?.();
    if (!br) return;
    const cats = Array.isArray(br.cat_sightings) ? br.cat_sightings : [];
    const lastCat = cats.at(-1);
    const catNear = !!(lastCat && (!lastCat.ts || (Date.now() / 1000 - lastCat.ts) < 90));
    try {
      activeBodyPort.postMessage({
        type: 'toto-robot-state',
        neckDeg: br.self_check?.subsystems?.kinect_motor?.tilt_deg ?? -5,
        rollDeg: br.observations?.imu_roll_deg ?? 0,
        batteryV: br.battery?.voltage_v ?? 24.0,
        musicPlaying: br.music?.music_playing === true,
        bpm: br.music?.bpm ?? 0,
        catNear,
        catName: lastCat?.cat_name || lastCat?.color_name || 'Kitty',
      });
    } catch {}
  }

  playerFrame.addEventListener('load', () => {
    if (playerModal.hidden) return;
    try {
      const ch = new MessageChannel();
      activeBodyPort = ch.port1;
      activeBodyPort.onmessage = ev => {
        const d = ev.data;
        if (!d || d.type !== 'toto-game-event' || !bodyLinkEnabled) return;
        const allowed = ['start', 'score', 'combo', 'fever', 'hit', 'ping', 'gameover'];
        if (!allowed.includes(d.event)) return;
        const now = Date.now();
        const immediate = d.event === 'start' || d.event === 'fever' || d.event === 'gameover' || d.event === 'ping';
        if (!immediate && now - lastReactionSentAt < 1400) return;
        lastReactionSentAt = now;
        if (window.TotoUI.isConnected()) {
          sendRobotAction({
            action: 'game_reaction',
            event: d.event,
            theme: String(d.theme || 'workshop'),
            score: Number(d.score || 0),
            combo: Number(d.combo || 1),
            allow_wheels: allowGameWheels,
          });
        }
      };
      playerFrame.contentWindow?.postMessage({ type: 'toto-body-link-init' }, '*', [ch.port2]);
      pushTelemetryToGame();
    } catch {}
  });

  playerBodyLinkBtn.addEventListener('click', () => {
    bodyLinkEnabled = !bodyLinkEnabled;
    playerBodyLinkBtn.className = bodyLinkEnabled ? 'primary' : '';
    playerBodyLinkBtn.textContent = bodyLinkEnabled ? '🤖 Body Link: ON' : '🤖 Body Link: Off';
    if (bodyLinkEnabled) pushTelemetryToGame();
  });
  playerWheelsBtn.addEventListener('click', () => {
    allowGameWheels = !allowGameWheels;
    playerWheelsBtn.className = allowGameWheels ? 'warn' : '';
    playerWheelsBtn.textContent = allowGameWheels ? '🛞 Wiggles: ON' : '🛞 Wiggles: Off';
  });

  function openPlayerForProject(project, versionNum) {
    if (!project) return;
    activePlayerProject = project;
    const ver = versionNum || project.version || 1;
    const stopped = isItemWorkStopped(project);
    playerTitle.textContent = `${project.title} (v${ver}${stopped ? ' · ⏸️ Locked' : ''})`;
    if (playerStopBtn) {
      playerStopBtn.textContent = stopped ? '▶ Resume Work' : '⏸️ Stop Work';
    }

    const revs = Array.isArray(project.revisions) && project.revisions.length
      ? project.revisions : [{ version: ver, what_changed: 'Playable workshop creation', why_changed: project.inspirer || '' }];
    playerVerSel.replaceChildren(...revs.map(r =>
      el('option', { value: String(r.version), text: `v${r.version}` })
    ));
    playerVerSel.value = String(ver);
    const chosenRev = revs.find(r => Number(r.version) === Number(ver)) || revs[revs.length - 1];
    playerChangelog.textContent = chosenRev
      ? `v${chosenRev.version}: ${chosenRev.what_changed || ''} — Why: ${chosenRev.why_changed || ''}` : '';

    const path = ver === project.version
      ? `/workshop/${project.id}/index.html`
      : `/workshop/${project.id}/v${ver}.html`;
    playerFrame.srcdoc = '<html><body style="background:#08111a;color:#93b2c4;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">Loading game &amp; linking Toto’s body…</body></html>';
    playerModal.hidden = false;
    window.TotoAndroid?.fetchCreationHtml?.(path);
  }

  playerVerSel.addEventListener('change', () => {
    if (activePlayerProject) openPlayerForProject(activePlayerProject, Number(playerVerSel.value));
  });
  playerWhyBtn?.addEventListener('click', () => {
    if (!activePlayerProject) return;
    const info = whyExplanationCache.get(`proj:${activePlayerProject.id}`) || buildLocalExplanation(activePlayerProject);
    if (info) {
      playerChangelog.textContent = `❓ Toto Explains ${info.title}: ${info.explanation} · 💡 Why: ${info.inspirer} · ✅ ${info.verification_summary}`;
    }
    activeWhyTarget = {
      boxEl: null,
      key: `proj:${activePlayerProject.id}`,
      onResult: res => {
        playerChangelog.textContent = `❓ Toto Explains ${res.title}: ${res.explanation || ''}`;
      },
    };
    if (window.TotoUI.isConnected()) {
      postWorkshop({ action: 'explain_why', project_id: activePlayerProject.id }, false);
    }
  });
  playerRevisitBtn.addEventListener('click', () => {
    if (!activePlayerProject) return;
    playerChangelog.textContent = 'Asking Toto to revisit and improve this project…';
    postWorkshop({ action: 'revisit_project', project_id: activePlayerProject.id }, true);
  });
  playerStopBtn?.addEventListener('click', () => {
    if (!activePlayerProject) return;
    const stopped = isItemWorkStopped(activePlayerProject);
    toggleStopWorkOnItem({ projectId: activePlayerProject.id, item: activePlayerProject });
    activePlayerProject.status = stopped ? 'playable' : 'stopped';
    activePlayerProject.work_stopped = !stopped;
    playerStopBtn.textContent = !stopped ? '▶ Resume Work' : '⏸️ Stop Work';
    playerChangelog.textContent = !stopped
      ? `⏸️ Locked "${activePlayerProject.title}" — Toto will not modify or revisit it any further.`
      : `▶ Unlocked "${activePlayerProject.title}" so Toto can work on it again.`;
  });
  playerRemoveBtn?.addEventListener('click', () => {
    if (!activePlayerProject) return;
    removeWorkshopItem({ projectId: activePlayerProject.id, item: activePlayerProject, closePlayer: true });
  });
  playerCloseBtn.addEventListener('click', () => {
    playerModal.hidden = true;
    activeBodyPort = null;
    playerFrame.srcdoc = '';
  });
  window.__onTotoCreationHtml = (path, html) => {
    playerFrame.srcdoc = html || '<html><body style="background:#08111a;color:#fca5a5;font-family:sans-serif;padding:24px;">Could not load creation preview.</body></html>';
  };

  // --- Quick Accept / Decline Controls ---
  hudQuickDeclineBtn.addEventListener('click', () => {
    postWorkshop({ action: 'decline_current', reason: 'Declined from top Mind bar' }, true);
  });
  homeReqDecline.addEventListener('click', () => {
    const req = (workshopData?.pending_requests || [])[0] || window.TotoUI.getLatestBrain?.()?.workshop_summary?.latest_pending_request;
    if (req?.id) postWorkshop({ action: 'decide_request', request_id: req.id, decision: 'declined' }, true);
    else postWorkshop({ action: 'decline_current', reason: 'Not right now' }, true);
  });
  homeReqAccept.addEventListener('click', () => {
    const req = (workshopData?.pending_requests || [])[0] || window.TotoUI.getLatestBrain?.()?.workshop_summary?.latest_pending_request;
    if (req?.id) postWorkshop({ action: 'decide_request', request_id: req.id, decision: 'accepted' }, true);
  });

  homeOpenBtn.addEventListener('click', () => {
    const latest = workshopData?.latest_project || latestSummary;
    if (latest) openPlayerForProject(latest, latest.version);
    else {
      wsSubTab = 'play';
      selectScreen('workshop');
      window.TotoAndroid?.fetchWorkshop?.();
    }
  });
  homeGotoLifeBtn.addEventListener('click', () => {
    wsSubTab = 'world';
    selectScreen('workshop');
    window.TotoAndroid?.fetchWorkshop?.();
  });
  homeMakingOpenBtn?.addEventListener('click', () => {
    const p = getActivePreviewProject();
    if (p) openPlayerForProject(p, p.version);
    else { wsSubTab = 'play'; selectScreen('workshop'); window.TotoAndroid?.fetchWorkshop?.(); }
  });
  homeMakingWhyBtn?.addEventListener('click', () => {
    const p = getActivePreviewProject();
    if (!p) {
      window.TotoUI.setToast('Connect to Toto to ask him about his creation.');
      return;
    }
    requestWhyExplanation({ projectId: p.id, item: p, boxEl: homeMakingWhyBox });
  });
  homeMaking3dBtn?.addEventListener('click', () => {
    const part = PRINT_PART_ROTATION[nextPrintIdx % PRINT_PART_ROTATION.length];
    nextPrintIdx++;
    postWorkshop({ action: 'build_3d_print', part_query: part }, true);
  });
  homeMakingVerifyBtn?.addEventListener('click', () => {
    const p = getActivePreviewProject();
    postWorkshop({ action: 'verify_project', project_id: p?.id || '' }, true);
  });
  homeMakingStopBtn?.addEventListener('click', () => {
    const p = getActivePreviewProject();
    if (!p) return;
    toggleStopWorkOnItem({ projectId: p.id, item: p });
  });
  homeMakingRemoveBtn?.addEventListener('click', () => {
    const p = getActivePreviewProject();
    if (!p) return;
    removeWorkshopItem({ projectId: p.id, item: p });
  });

  function renderHomeOverview() {
    const ws = workshopData;
    const brain = window.TotoUI.getLatestBrain?.();
    const sum = brain?.workshop_summary || {};
    const vw = ws?.virtual_world || sum.virtual_world_summary || {};

    homeWorldRoom.textContent = vw.location_label || 'Cozy Workbench';
    homeWorldDoing.textContent = vw.doing_now || 'Quietly keeping his digital workbench tidy and watching the room.';

    const cw = vw.current_work;
    const workTitle = cw?.title || sum.virtual_world_summary?.work_title || 'Daily Field Notes';
    const workPct = Number.isFinite(cw?.progress_pct) ? cw.progress_pct : (sum.virtual_world_summary?.work_pct ?? 25);
    homeWorkTitle.textContent = `${workTitle}${cw?.latest_note ? ' · ' + cw.latest_note : ''}`;
    homeWorkPct.textContent = `${workPct}%`;
    homeWorkBar.style.width = `${Math.max(4, Math.min(100, workPct))}%`;

    const blends = Array.isArray(vw.real_world_blends) ? vw.real_world_blends : [];
    homeBlendsBar.replaceChildren(...blends.slice(0, 4).map(b =>
      el('span', { className: 'mini-pill', text: `🔗 ${b.source}: ${b.real_signal}` })
    ));

    const latest = ws?.latest_project || latestSummary || sum.latest_project;
    if (latest?.title) {
      homeOpenBtn.textContent = `▶ Open ${latest.title} v${latest.version || 1}`;
    } else {
      homeOpenBtn.textContent = '🛠️ Open Life & Workshop';
    }

    const activeProj = getActivePreviewProject();
    if (activeProj) {
      const is3d = activeProj.theme === 'cad_3d_print' || !!activeProj.stl_audit;
      const isUtil = String(activeProj.theme || '').includes('utility');
      const isCoop = !!activeProj.co_created_with_user;
      if (homeMakingBadge) {
        const stoppedTag = isItemWorkStopped(activeProj) ? ' · ⏸️ Locked' : '';
        homeMakingBadge.textContent = (is3d ? '🖨️ 3D Print (.STL + .SCAD)' : (isUtil ? '🔧 Self-Upgrade / Tool' : (isCoop ? '🤝 Co-Op Game' : '🎮 Creation'))) + stoppedTag;
      }
      if (homeMakingStopBtn) {
        const stopped = isItemWorkStopped(activeProj);
        homeMakingStopBtn.textContent = stopped ? '▶ Resume Work' : '⏸️ Stop Work';
        homeMakingStopBtn.className = stopped ? 'info' : 'warn';
      }
      if (homeMakingTitle) {
        homeMakingTitle.textContent = `${activeProj.title} (v${activeProj.version || 1})`;
      }
      if (homeMakingVer) {
        const ver = activeProj.verification || {};
        homeMakingVer.textContent = ver.summary
          ? `✅ ${ver.summary}: ${ver.critique || ''}`
          : (activeProj.brief || activeProj.inspirer || '');
      }
      if (homeMakingPills && Array.isArray(ws?.projects)) {
        const projs = ws.projects.slice(0, 6);
        const pillSig = projs.map(p => `${p.id}:${p.id === activeProj.id}`).join('|');
        if (homeMakingPills.dataset.sig !== pillSig) {
          homeMakingPills.dataset.sig = pillSig;
          homeMakingPills.replaceChildren(...projs.map(p => {
            const ic = p.theme === 'cad_3d_print' ? '🖨️' : (String(p.theme || '').includes('utility') ? '🔧' : (p.co_created_with_user ? '🤝' : '🎮'));
            const b = el('button', {
              type: 'button',
              className: p.id === activeProj.id ? 'primary' : '',
              style: 'min-height:28px;padding:3px 9px;font-size:11px;',
              text: `${ic} ${p.title.slice(0, 24)}`,
            });
            b.addEventListener('click', () => {
              selectedPreviewId = p.id;
              renderHomeOverview();
              if (homeMakingCanvas) drawMakingPreview(homeMakingCanvas, p);
            });
            return b;
          }));
        }
      }
      if (homeMakingCanvas) drawMakingPreview(homeMakingCanvas, activeProj);
    } else {
      if (homeMakingBadge) homeMakingBadge.textContent = '🧹 Workbench Clean';
      if (homeMakingTitle) homeMakingTitle.textContent = 'No workshop builds yet — ready for self-upgrades, helpful tools, or co-op games.';
      if (homeMakingVer) homeMakingVer.textContent = 'Toto will not make games on his own; if he gets bored, he will ask to make one together.';
      if (homeMakingPills) homeMakingPills.replaceChildren();
      if (homeMakingCanvas) drawMakingPreview(homeMakingCanvas, null);
    }

    const pendingReq = (ws?.pending_requests || [])[0] || sum.latest_pending_request;
    if (pendingReq) {
      homeReqTitle.textContent = `🙋 Toto asks: ${pendingReq.title}`;
      homeReqDetail.textContent = pendingReq.detail || '';
      homeReqAccept.hidden = false;
      homeReqDecline.textContent = '✕ Decline';
    } else {
      homeReqTitle.textContent = 'Toto’s Current Desire';
      homeReqDetail.textContent = 'You can tell Toto to pause or skip what he wants anytime.';
      homeReqAccept.hidden = true;
      homeReqDecline.textContent = '✕ Not Now / Rest';
    }
  }

  function makeSubTabBar() {
    const tabs = [
      ['world', '🌍 World'],
      ['play', '🎮 Play'],
      ['ideas', '💡 Ideas'],
      ['diary', '📓 Diary'],
    ];
    return el('div', { className: 'sub-tabs' }, ...tabs.map(([key, label]) => {
      const b = el('button', {
        type: 'button',
        'aria-selected': String(wsSubTab === key),
        className: wsSubTab === key ? 'active' : '',
        text: label,
      });
      b.addEventListener('click', () => {
        wsSubTab = key;
        lastWorkshopSig = '';
        renderWorkshop(true);
        if (mainContent) mainContent.scrollTop = 0;
      });
      return b;
    }));
  }

  function renderWorkshop(force = false) {
    if (!wsMount) return;
    if (!workshopData) {
      wsMount.replaceChildren(
        makeSubTabBar(),
        el('section', { className: 'card' }, el('div', { className: 'card-body', text: 'Connect to Toto to explore his virtual world & workshop.' }))
      );
      return;
    }

    // Do not wipe DOM while user is typing in Idea Seed input or when nothing changed
    const activeEl = document.activeElement;
    if (!force && activeEl && wsMount.contains(activeEl) && ['INPUT', 'SELECT', 'TEXTAREA'].includes(activeEl.tagName)) {
      return;
    }
    const sig = JSON.stringify([
      wsSubTab,
      workshopData.last_tick_at,
      workshopData.autonomous_enabled,
      workshopData.latest_project?.version,
      (workshopData.projects || []).map(p => `${p.id}:v${p.version}:${p.status}:${p.work_stopped}`).join(','),
      workshopData.ideas?.length,
      (workshopData.ideas || []).map(i => `${i.id}:${i.status}:${i.work_stopped}`).join(','),
      (workshopData.requests || []).map(r => `${r.id}:${r.status}`).join(','),
      (workshopData.approvals || []).map(a => `${a.id}:${a.status}`).join(','),
      workshopData.virtual_world?.updated_at,
      workshopData.virtual_world?.location,
      workshopData.virtual_world?.current_work?.progress_pct,
      workshopData.diary?.length,
    ]);
    if (!force && sig === lastWorkshopSig) {
      renderHomeOverview();
      return;
    }
    lastWorkshopSig = sig;

    const prevScroll = mainContent ? mainContent.scrollTop : 0;
    const nodes = [makeSubTabBar()];
    const vw = workshopData.virtual_world || {};
    const latest = workshopData.latest_project;
    const wStatus = workshopData.worker_status || {};
    const workerTxt = wStatus.mode === 'meow' ? 'Meow Online' : 'Jetson Local';

    if (wsSubTab === 'world') {
      const worldCanvas = el('canvas', { id: 'world-tab-canvas', className: 'world-canvas', width: '640', height: '360' });
      const roomBtns = [
        ['workbench', '🛠️ Workbench'],
        ['observation_window', '🪟 Window'],
        ['music_nook', '🎵 Music Nook'],
        ['charging_hammock', '🛋️ Hammock'],
        ['archive_library', '📚 Shelf'],
      ].map(([rKey, rLbl]) => {
        const b = el('button', {
          type: 'button',
          className: vw.location === rKey ? 'primary' : '',
          style: 'min-height:32px;padding:4px 9px;font-size:11.5px;',
          text: rLbl,
        });
        b.addEventListener('click', () => postWorkshop({ action: 'set_virtual_room', room: rKey }, true));
        return b;
      });
      const stepWorkBtn = el('button', { type: 'button', className: 'info', text: '⚡ Advance Virtual Work Beat' });
      stepWorkBtn.addEventListener('click', () => postWorkshop({ action: 'virtual_step' }, true));

      const cw = vw.current_work || {};
      const keepsakes = Array.isArray(vw.desk_keepsakes) ? vw.desk_keepsakes : [];
      const blends = Array.isArray(vw.real_world_blends) ? vw.real_world_blends : [];

      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '🌍 Toto’s Virtual World' }), el('span', { text: vw.location_label || 'Cozy Workbench' })),
        el('div', { className: 'card-body' },
          worldCanvas,
          el('p', { style: 'margin:0 0 8px;font-size:13px;color:#dbeaf3;', text: vw.doing_now || '' }),
          el('div', { className: 'btn-group' }, ...roomBtns),
          el('div', { className: 'meter', style: 'margin-bottom:10px;' },
            el('div', { className: 'meter-top' }, el('span', { text: `Project: ${cw.title || 'Journal'}` }), el('span', { text: `${cw.progress_pct ?? 0}%` })),
            el('div', { className: 'meter-bar' }, el('div', { className: 'meter-fill', style: `width:${Math.max(4, cw.progress_pct ?? 0)}%` }))
          ),
          cw.latest_note ? el('p', { style: 'margin:0 0 9px;font-size:12px;color:#9cc0d4;', text: cw.latest_note }) : '',
          el('div', { className: 'btn-group' }, stepWorkBtn),
          el('h3', { className: 'section-label', text: 'Real-World Signals Mixing Into Virtual Life' }),
          el('div', { className: 'btn-group' }, ...blends.map(b => el('span', { className: 'mini-pill', text: `${b.source}: ${b.virtual_effect}` }))),
          el('h3', { className: 'section-label', text: `Desk Keepsakes (${keepsakes.length})` }),
          el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, ...keepsakes.map(k => el('span', { className: 'mini-pill live-ok', text: `${k.icon || '✨'} ${k.label}` })))
        )
      ));

      // Pending Requests (Accept / Decline)
      const reqs = Array.isArray(workshopData.requests) ? workshopData.requests.slice(0, 6) : [];
      const reqCards = reqs.map(r => {
        const actions = [];
        if (r.status === 'pending') {
          const okB = el('button', { type: 'button', className: 'primary', style: 'min-height:34px;padding:4px 12px;', text: '✓ Allow' });
          okB.addEventListener('click', () => postWorkshop({ action: 'decide_request', request_id: r.id, decision: 'accepted' }, true));
          const noB = el('button', { type: 'button', className: 'danger', style: 'min-height:34px;padding:4px 12px;', text: '✕ Decline' });
          noB.addEventListener('click', () => postWorkshop({ action: 'decide_request', request_id: r.id, decision: 'declined' }, true));
          actions.push(okB, noB);
        }
        return el('div', { className: 'item-card' },
          el('div', { className: 'item-card-head' },
            el('strong', { text: r.title }),
            el('span', { className: 'status-chip ' + (r.status || ''), text: r.status || '' })
          ),
          el('p', { text: r.detail || '' }),
          ...(actions.length ? [el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, ...actions)] : [])
        );
      });
      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '🙋 Toto’s Requests' }), el('span', { text: `${(workshopData.pending_requests || []).length} pending` })),
        el('div', { className: 'card-body' },
          ...(reqCards.length ? reqCards : [el('p', { style: 'margin:0;font-size:12px;color:#93afc0;', text: 'No requests waiting. Toto respects a 24-hour cooldown whenever you decline an idea.' })])
        )
      ));
    }

    if (wsSubTab === 'play') {
      const heroKids = [
        el('div', { className: 'workshop-meta' },
          el('span', { className: 'status-chip playable', text: latest ? `Latest · v${latest.version}` : 'Workbench Clean' }),
          el('span', { className: 'status-chip', text: workerTxt }),
          el('span', { className: 'status-chip', text: '🛠️ Self-Upgrades & Co-Op Games' })
        ),
      ];
      if (latest) {
        const lastRev = Array.isArray(latest.revisions) ? latest.revisions.at(-1) : null;
        const ver = latest.verification || lastRev?.verification || null;
        const wsMakeCanvas = el('canvas', { id: 'ws-making-canvas', className: 'world-canvas', width: '640', height: '300', style: 'margin-bottom:8px;' });
        const heroWhyBox = el('div', { id: 'ws-hero-why-box', className: 'changelog-box', hidden: true, style: 'border-color:#38bdf8;margin-bottom:8px;' });
        const playBtn = el('button', { type: 'button', className: 'primary play-big-btn', text: `▶ Open ${latest.title} (v${latest.version})` });
        playBtn.addEventListener('click', () => openPlayerForProject(latest, latest.version));
        const whyBtn = el('button', { type: 'button', className: 'info', text: '❓ Why?' });
        whyBtn.addEventListener('click', () => requestWhyExplanation({ projectId: latest.id, item: latest, boxEl: heroWhyBox }));
        const revBtn = el('button', { type: 'button', className: 'info', text: '✨ Revisit & Improve' });
        revBtn.addEventListener('click', () => postWorkshop({ action: 'revisit_project', project_id: latest.id }, true));
        const verBtn = el('button', { type: 'button', className: 'primary', text: '✅ Smart-Model Verify' });
        verBtn.addEventListener('click', () => postWorkshop({ action: 'verify_project', project_id: latest.id }, true));
        const cadBtn = el('button', { type: 'button', text: '🖨️ Build 3D Print Part' });
        cadBtn.addEventListener('click', () => {
          const part = PRINT_PART_ROTATION[nextPrintIdx % PRINT_PART_ROTATION.length];
          nextPrintIdx++;
          postWorkshop({ action: 'build_3d_print', part_query: part }, true);
        });
        const pubBtn = el('button', { type: 'button', text: '📤 Request Publish Approval' });
        pubBtn.addEventListener('click', () => postWorkshop({
          action: 'request_approval', kind: 'publish', project_id: latest.id,
          title: `Publish ${latest.title} v${latest.version}`,
          detail: `Export '${latest.title}' outside private workbench (needs your explicit approval).`,
        }, true));
        const latestStopped = isItemWorkStopped(latest);
        const stopHeroBtn = el('button', {
          type: 'button',
          className: latestStopped ? 'info' : 'warn',
          text: latestStopped ? '▶ Resume Work' : '⏸️ Stop Further Work',
        });
        stopHeroBtn.addEventListener('click', () => toggleStopWorkOnItem({ projectId: latest.id, item: latest }));
        const remHeroBtn = el('button', { type: 'button', className: 'danger', text: '🗑️ Remove Project' });
        remHeroBtn.addEventListener('click', () => removeWorkshopItem({ projectId: latest.id, item: latest }));
        heroKids.push(
          el('h3', { text: `${latest.title}${latestStopped ? ' (⏸️ Work Stopped)' : ''}` }),
          wsMakeCanvas,
          el('p', { style: 'margin:0 0 8px;font-size:12.5px;color:#cde0eb;', text: latest.brief || '' }),
          heroWhyBox,
          ver ? el('div', { className: 'changelog-box', style: 'border-color:#6ee7be;' },
            el('div', { style: 'color:#6ee7be;font-weight:700;', text: `✅ ${ver.summary || 'Smart-Model Verified'}` }),
            el('div', { style: 'color:#dbeafe;margin-top:3px;', text: ver.critique || ver.spec_summary || '' })
          ) : '',
          lastRev ? el('div', { className: 'changelog-box' },
            el('div', { text: `Changed in v${lastRev.version}: ${lastRev.what_changed || ''}` }),
            el('div', { style: 'color:#93c5fd;margin-top:3px;', text: `Why: ${lastRev.why_changed || ''}` })
          ) : '',
          el('div', { style: 'margin-bottom:8px;' }, playBtn),
          el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, whyBtn, revBtn, verBtn, stopHeroBtn, remHeroBtn, cadBtn, pubBtn)
        );
      } else {
        const coopStartBtn = el('button', { type: 'button', className: 'primary', text: '🤝 Make a Game Together' });
        coopStartBtn.addEventListener('click', () => postWorkshop({ action: 'make_game_together', theme: 'cat_chase' }, true));
        const cadStartBtn = el('button', { type: 'button', className: 'info', text: '🖨️ Build Self-Upgrade 3D Part' });
        cadStartBtn.addEventListener('click', () => postWorkshop({ action: 'build_3d_print', part_query: 'toto_cable_clip' }, true));
        heroKids.push(
          el('h3', { text: 'Workbench Clean' }),
          el('p', { text: 'Toto only builds self-upgrades and helpful tools on his own. If he gets bored, he’ll ask to make a game together!' }),
          el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, cadStartBtn, coopStartBtn)
        );
      }
      nodes.push(el('div', { className: 'workshop-hero' }, ...heroKids));

      const coopThemeSel = el('select', { 'aria-label': 'Co-op game style', style: 'flex:0 0 auto;' },
        el('option', { value: 'cat_chase', text: '🐱 Cat Laser Chase' }),
        el('option', { value: 'beat_tapper', text: '🎵 Droid Beat Jam' }),
        el('option', { value: 'hallway_radar', text: '📡 LiDAR Treasure Sweep' }),
        el('option', { value: 'dock_balance', text: '🔋 Dock Precision Drift' })
      );
      const coopTitleIn = el('input', { type: 'text', placeholder: 'Name a game to make together (optional)…', 'aria-label': 'Co-op game title' });
      const coopForm = el('form', { className: 'input-bar', style: 'margin-bottom:8px;' },
        coopTitleIn,
        coopThemeSel,
        el('button', { type: 'submit', className: 'primary', text: '🤝 Make Together' })
      );
      coopForm.addEventListener('submit', e => {
        e.preventDefault();
        const t = coopTitleIn.value.trim();
        coopTitleIn.value = '';
        postWorkshop({ action: 'make_game_together', title: t, theme: coopThemeSel.value }, true);
      });
      const askBoredBtn = el('button', { type: 'button', text: '🥱 Trigger Bored Check' });
      askBoredBtn.addEventListener('click', () => postWorkshop({ action: 'think_step', force_action: 'bored' }, true));
      const purgeAllBtn = el('button', { type: 'button', className: 'danger', text: '🧹 Remove Everything Built' });
      purgeAllBtn.addEventListener('click', () => {
        if (window.confirm('Remove every project and idea Toto has made so far?')) {
          selectedPreviewId = null;
          postWorkshop({ action: 'clear_all_creations' }, true);
        }
      });
      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '🤝 Co-Op Games (Made Together)' }), el('span', { text: 'Play together or Toto solo' })),
        el('div', { className: 'card-body' },
          el('p', { style: 'margin:0 0 8px;font-size:12px;color:#b8cfdd;', text: 'Games are only created together with you. Once built, Toto can play solo rounds whenever he gets bored.' }),
          coopForm,
          el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, askBoredBtn, purgeAllBtn)
        )
      ));

      const projs = Array.isArray(workshopData.projects) ? workshopData.projects : [];
      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '🛠️ Workshop Builds & Co-Op Games' }), el('span', { text: `${projs.length}` })),
        el('div', { className: 'card-body' },
          ...(projs.length ? projs.map(p => {
            const pStopped = isItemWorkStopped(p);
            const isCoop = !!p.co_created_with_user;
            const pWhyBox = el('div', { className: 'changelog-box', hidden: true, style: 'border-color:#38bdf8;margin-bottom:8px;' });
            const pBtn = el('button', { type: 'button', className: 'primary', style: 'min-height:32px;padding:4px 10px;', text: `▶ Open v${p.version}` });
            pBtn.addEventListener('click', () => openPlayerForProject(p, p.version));
            const wBtn = el('button', { type: 'button', className: 'info', style: 'min-height:32px;padding:4px 10px;', text: '❓ Why?' });
            wBtn.addEventListener('click', () => requestWhyExplanation({ projectId: p.id, item: p, boxEl: pWhyBox }));
            const rBtn = el('button', { type: 'button', className: 'info', style: 'min-height:32px;padding:4px 10px;', text: '✨ Improve' });
            rBtn.addEventListener('click', () => postWorkshop({ action: 'revisit_project', project_id: p.id }, true));
            const vBtn = el('button', { type: 'button', style: 'min-height:32px;padding:4px 10px;', text: '✅ Verify' });
            vBtn.addEventListener('click', () => postWorkshop({ action: 'verify_project', project_id: p.id }, true));
            const sBtn = el('button', {
              type: 'button',
              className: pStopped ? 'info' : 'warn',
              style: 'min-height:32px;padding:4px 10px;',
              text: pStopped ? '▶ Resume' : '⏸️ Stop Work',
            });
            sBtn.addEventListener('click', () => toggleStopWorkOnItem({ projectId: p.id, item: p }));
            const delBtn = el('button', {
              type: 'button',
              className: 'danger',
              style: 'min-height:32px;padding:4px 10px;',
              text: '🗑️ Remove',
            });
            delBtn.addEventListener('click', () => removeWorkshopItem({ projectId: p.id, item: p }));
            const extraBtns = [];
            if (isCoop) {
              const soloBtn = el('button', { type: 'button', className: 'info', style: 'min-height:32px;padding:4px 10px;', text: '🕹️ Toto Play Solo' });
              soloBtn.addEventListener('click', () => postWorkshop({ action: 'play_own_game', project_id: p.id }, true));
              extraBtns.push(soloBtn);
            }
            const verBadge = p.verification?.summary ? ` · ✅ ${p.verification.summary}` : '';
            const soloBadge = isCoop && p.solo_play_stats ? ` · 🤝 Co-Op (Solo ${p.solo_play_stats.rounds_played || 0}x, Best ${p.solo_play_stats.best_score || 0})` : '';
            const lockBadge = pStopped ? ' · ⏸️ Stopped' : '';
            return el('div', { className: 'item-card' },
              el('div', { className: 'item-card-head' }, el('strong', { text: p.title }), el('span', { className: 'status-chip ' + (pStopped ? 'shelved' : 'playable'), text: `v${p.version}${soloBadge}${lockBadge}${verBadge}` })),
              el('p', { text: p.solo_play_stats?.last_note || p.verification?.critique || p.last_why_changed || p.inspirer || '' }),
              pWhyBox,
              el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, pBtn, ...extraBtns, wBtn, rBtn, vBtn, sBtn, delBtn)
            );
          }) : [el('p', { text: 'Nothing built yet.' })])
        )
      ));
    }

    if (wsSubTab === 'ideas') {
      const thinkBtn = el('button', { type: 'button', className: 'primary', text: '🧠 Let Toto Think Now' });
      thinkBtn.addEventListener('click', () => postWorkshop({ action: 'think_step' }, true));
      const cadClipBtn = el('button', { type: 'button', className: 'primary', text: '🖨️ 3D Print: Mast Clip' });
      cadClipBtn.addEventListener('click', () => postWorkshop({ action: 'build_3d_print', part_query: 'toto_cable_clip' }, true));
      const cadBowlBtn = el('button', { type: 'button', className: 'primary', text: '🖨️ 3D Print: Cat Puzzle Bowl' });
      cadBowlBtn.addEventListener('click', () => postWorkshop({ action: 'build_3d_print', part_query: 'cat_treat_puzzle' }, true));
      const cadHoodBtn = el('button', { type: 'button', text: '🖨️ 3D Print: ToF Bumper' });
      cadHoodBtn.addEventListener('click', () => postWorkshop({ action: 'build_3d_print', part_query: 'tof_bumper_hood' }, true));
      const cadCombBtn = el('button', { type: 'button', text: '🖨️ 3D Print: Cable Comb' });
      cadCombBtn.addEventListener('click', () => postWorkshop({ action: 'build_3d_print', part_query: 'under_desk_cable_tray' }, true));
      const sketchBtn = el('button', { type: 'button', text: '✏️ Sketch Self-Upgrade' });
      sketchBtn.addEventListener('click', () => postWorkshop({ action: 'sketch_idea' }, true));
      const quietBtn = el('button', { type: 'button', text: '🌙 Watch Quietly' });
      quietBtn.addEventListener('click', () => postWorkshop({ action: 'think_step', force_action: 'watch_quietly' }, true));

      const ideaInput = el('input', { type: 'text', placeholder: 'Seed a 3D print upgrade or helpful tool…', 'aria-label': 'New idea seed' });
      const themeSel = el('select', { 'aria-label': 'Theme', style: 'flex:0 0 auto;' },
        el('option', { value: 'cad_3d_print', text: '🖨️ 3D Print CAD' }),
        el('option', { value: 'toto_diagnostic_utility', text: '🔧 Toto Self-Upgrade' }),
        el('option', { value: 'house_planner_utility', text: '🏠 Helpful House Tool' })
      );
      const addForm = el('form', { className: 'input-bar' }, ideaInput, themeSel, el('button', { type: 'submit', className: 'info', text: 'Add' }));
      addForm.addEventListener('submit', e => {
        e.preventDefault();
        const t = ideaInput.value.trim();
        if (!t) return;
        ideaInput.value = '';
        postWorkshop({ action: 'add_idea', title: t, theme: themeSel.value }, true);
      });

      const ideasList = Array.isArray(workshopData.ideas) ? workshopData.ideas : [];
      const projMap = new Map((workshopData.projects || []).map(p => [p.id, p]));
      const shelfCards = ideasList.map(idea => {
        const proj = idea.project_id ? projMap.get(idea.project_id) : null;
        const iStopped = isItemWorkStopped(proj || idea);
        const iWhyBox = el('div', { className: 'changelog-box', hidden: true, style: 'border-color:#38bdf8;margin-bottom:8px;' });
        const btns = [];
        if (!proj) {
          const b = el('button', { type: 'button', className: 'primary', style: 'min-height:32px;padding:4px 10px;', text: '🔨 Build v1' });
          b.addEventListener('click', () => postWorkshop({ action: 'build_idea', idea_id: idea.id }, true));
          btns.push(b);
        } else {
          const pB = el('button', { type: 'button', className: 'primary', style: 'min-height:32px;padding:4px 10px;', text: `▶ Play v${proj.version}` });
          pB.addEventListener('click', () => openPlayerForProject(proj, proj.version));
          btns.push(pB);
        }
        const wB = el('button', { type: 'button', className: 'info', style: 'min-height:32px;padding:4px 10px;', text: '❓ Why?' });
        wB.addEventListener('click', () => requestWhyExplanation({ projectId: proj?.id || '', ideaId: idea.id, item: proj || idea, boxEl: iWhyBox }));
        btns.push(wB);
        const sB = el('button', {
          type: 'button',
          className: iStopped ? 'info' : 'warn',
          style: 'min-height:32px;padding:4px 10px;',
          text: iStopped ? '▶ Resume' : '⏸️ Stop Work',
        });
        sB.addEventListener('click', () => toggleStopWorkOnItem({ projectId: proj?.id || '', ideaId: idea.id, item: proj || idea }));
        btns.push(sB);
        const dB = el('button', {
          type: 'button',
          className: 'danger',
          style: 'min-height:32px;padding:4px 10px;',
          text: '🗑️ Remove',
        });
        dB.addEventListener('click', () => removeWorkshopItem({ projectId: proj?.id || '', ideaId: idea.id, item: proj || idea }));
        btns.push(dB);
        return el('div', { className: 'item-card' },
          el('div', { className: 'item-card-head' }, el('strong', { text: idea.title }), el('span', { className: 'status-chip ' + (idea.status || 'sketch'), text: (idea.status || 'sketch') + (iStopped ? ' · ⏸️' : '') })),
          el('p', { text: `${idea.pitch || ''} (${idea.inspirer || ''})` }),
          iWhyBox,
          el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, ...btns)
        );
      });

      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '💡 Idea Shelf & Autonomous Controls' }), el('span', { text: `${ideasList.length} ideas` })),
        el('div', { className: 'card-body' },
          el('div', { className: 'btn-group' }, thinkBtn, cadClipBtn, cadBowlBtn, cadHoodBtn, cadCombBtn, sketchBtn, quietBtn),
          addForm,
          ...(shelfCards.length ? shelfCards : [el('p', { text: 'No ideas on shelf yet.' })])
        )
      ));
    }

    if (wsSubTab === 'diary') {
      const autoBtn = el('button', {
        type: 'button',
        className: workshopData.autonomous_enabled ? 'active' : 'warn',
        text: workshopData.autonomous_enabled ? '⚡ Autonomous Loop: ON' : '⏸ Autonomous Loop: Paused',
      });
      autoBtn.addEventListener('click', () => postWorkshop({ action: 'toggle_autonomy', enabled: !workshopData.autonomous_enabled }, true));

      const approvals = Array.isArray(workshopData.approvals) ? workshopData.approvals : [];
      const aprCards = approvals.slice(0, 6).map(a => {
        const btns = [];
        if (a.status === 'pending_approval') {
          const okB = el('button', { type: 'button', className: 'primary', style: 'min-height:32px;padding:4px 10px;', text: '✓ Approve' });
          okB.addEventListener('click', () => postWorkshop({ action: 'decide_approval', approval_id: a.id, decision: 'approved' }, true));
          const noB = el('button', { type: 'button', className: 'danger', style: 'min-height:32px;padding:4px 10px;', text: '✕ Decline' });
          noB.addEventListener('click', () => postWorkshop({ action: 'decide_approval', approval_id: a.id, decision: 'rejected' }, true));
          btns.push(okB, noB);
        }
        return el('div', { className: 'item-card' },
          el('div', { className: 'item-card-head' }, el('strong', { text: `[${String(a.kind).toUpperCase()}] ${a.title}` }), el('span', { className: 'status-chip ' + a.status, text: a.status })),
          el('p', { text: a.detail || '' }),
          ...(btns.length ? [el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, ...btns)] : [])
        );
      });
      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '🛡️ Workbench Safety & Approvals' }), el('span', { text: `${workshopData.pending_approvals || 0} pending` })),
        el('div', { className: 'card-body' },
          el('p', { style: 'margin:0 0 8px;font-size:12px;color:#b8cfdd;', text: 'Publishing, spending, and self-modifying stay locked behind your approval.' }),
          el('div', { className: 'btn-group' }, autoBtn),
          ...(aprCards.length ? aprCards : [el('p', { style: 'margin:0;font-size:12px;color:#93afc0;', text: 'No gated approvals pending.' })])
        )
      ));

      const diary = Array.isArray(workshopData.diary) ? workshopData.diary.slice(0, 24) : [];
      nodes.push(el('section', { className: 'card' },
        el('div', { className: 'card-head' }, el('h2', { text: '📓 Toto’s Unified Diary' }), el('span', { text: `${diary.length}` })),
        el('div', { className: 'card-body' },
          ...(diary.length ? diary.map(d => el('div', { className: 'item-card' },
            el('div', { className: 'item-card-head' }, el('strong', { text: d.title || d.kind }), el('span', { className: 'status-chip', text: d.day || formatTs(d.ts) })),
            el('p', { text: d.body || '' }),
            (d.what_changed || d.why_changed) ? el('div', { className: 'changelog-box' },
              d.what_changed ? el('div', { text: `Changed: ${d.what_changed}` }) : '',
              d.why_changed ? el('div', { style: 'color:#93c5fd;margin-top:3px;', text: `Why: ${d.why_changed}` }) : ''
            ) : ''
          )) : [el('p', { text: 'No diary entries yet.' })])
        )
      ));
    }

    wsMount.replaceChildren(...nodes);
    if (mainContent) mainContent.scrollTop = prevScroll;
    renderHomeOverview();
    worldTick();
  }

  function renderNotifications() {
    const unread = Number(notifData?.unread_count || 0);
    bellBadge.dataset.count = String(unread);
    bellBadge.textContent = unread > 99 ? '99+' : String(unread);
    const items = Array.isArray(notifData?.items) ? notifData.items : [];
    if (!items.length) {
      notifList.replaceChildren(el('p', { style: 'color:#93afc0;', text: 'No notifications from Toto right now.' }));
      return;
    }
    notifList.replaceChildren(...items.map(it => {
      const btns = [];
      if (it.request_id) {
        const allowB = el('button', { type: 'button', className: 'primary', style: 'min-height:32px;padding:4px 10px;', text: '✓ Allow' });
        allowB.addEventListener('click', () => {
          postWorkshop({ action: 'decide_request', request_id: it.request_id, decision: 'accepted' }, true);
          notifModal.hidden = true;
        });
        const decB = el('button', { type: 'button', className: 'danger', style: 'min-height:32px;padding:4px 10px;', text: '✕ Decline' });
        decB.addEventListener('click', () => {
          postWorkshop({ action: 'decide_request', request_id: it.request_id, decision: 'declined' }, true);
        });
        btns.push(allowB, decB);
      } else {
        const openB = el('button', { type: 'button', className: 'primary', style: 'min-height:32px;padding:4px 10px;', text: 'Open' });
        openB.addEventListener('click', () => {
          window.TotoAndroid?.ackNotification?.(JSON.stringify({ id: it.id }));
          notifModal.hidden = true;
          handleDeepNavigation(it.target || 'workshop', it.project_id || '');
        });
        btns.push(openB);
      }
      const dimB = el('button', { type: 'button', style: 'min-height:32px;padding:4px 10px;', text: 'Dismiss' });
      dimB.addEventListener('click', () => window.TotoAndroid?.ackNotification?.(JSON.stringify({ id: it.id, dismiss: true })));
      btns.push(dimB);
      return el('div', { className: 'item-card', style: it.read ? 'opacity:0.76;' : 'border-color:#6ee7be;' },
        el('div', { className: 'item-card-head' }, el('strong', { text: (it.read ? '' : '● ') + (it.title || 'Toto') }), el('span', { className: 'status-chip', text: formatTs(it.ts) })),
        el('p', { text: it.body || '' }),
        el('div', { className: 'btn-group', style: 'margin-bottom:0;' }, ...btns)
      );
    }));
  }

  function handleDeepNavigation(screen, projectId) {
    wsSubTab = projectId ? 'play' : 'world';
    selectScreen(screen || 'workshop');
    window.TotoAndroid?.fetchWorkshop?.();
    if (projectId && workshopData?.projects) {
      const proj = workshopData.projects.find(p => p.id === projectId);
      if (proj) openPlayerForProject(proj, proj.version);
    }
  }

  bellBtn.addEventListener('click', () => { notifModal.hidden = false; window.TotoAndroid?.fetchNotifications?.(); renderNotifications(); });
  notifClose.addEventListener('click', () => { notifModal.hidden = true; });
  notifMarkAll.addEventListener('click', () => window.TotoAndroid?.ackNotification?.(JSON.stringify({ mark_all_read: true })));

  bgNotifBtn.addEventListener('click', () => window.TotoAndroid?.setBackgroundNotifications?.(!appSettings.bgNotifications));
  testNotifBtn.addEventListener('click', () => {
    opsNotifStatus.textContent = 'Asking Toto to send a live notification…';
    window.TotoAndroid?.sendTestNotification?.();
  });

  window.__onTotoWorkshop = data => {
    if (data && data.ok !== false) {
      workshopData = data;
      workshopFetchedAt = Date.now();
      renderWorkshop(false);
    }
  };
  window.__onTotoWorkshopAction = res => {
    if (res && res.action === 'explain_why' && res.result) {
      const r = res.result;
      const info = {
        title: r.title || 'Toto’s Creation',
        version: r.version || 1,
        explanation: r.explanation || '',
        inspirer: r.inspirer || '',
        why_useful: r.why_useful || '',
        how_it_works: r.how_it_works || r.why_useful || '',
        what_changed: r.what_changed || '',
        why_changed: r.why_changed || '',
        verification_summary: typeof r.verification === 'string'
          ? r.verification
          : (r.verification?.summary
            ? `${r.verification.summary}${r.verification.critique ? ' — ' + r.verification.critique : ''}`
            : ''),
      };
      if (r.project_id) whyExplanationCache.set(`proj:${r.project_id}`, info);
      if (r.idea_id) whyExplanationCache.set(`idea:${r.idea_id}`, info);
      if (activeWhyTarget?.onResult) {
        activeWhyTarget.onResult(info);
      } else if (activeWhyTarget?.boxEl) {
        renderWhyBoxContent(activeWhyTarget.boxEl, info, false);
      } else if (homeMakingWhyBox) {
        renderWhyBoxContent(homeMakingWhyBox, info, false);
      }
      return;
    }
    if (res && res.workshop) {
      workshopData = res.workshop;
      workshopFetchedAt = Date.now();
      renderWorkshop(true);
      if (!playerModal.hidden && res.action === 'revisit_project' && res.result?.id) {
        openPlayerForProject(res.result, res.result.version);
      }
      window.TotoAndroid?.fetchNotifications?.();
    } else if (res?.error) {
      window.TotoUI.setToast(res.error);
    }
  };
  window.__onTotoNotifications = data => {
    if (data && Array.isArray(data.items)) {
      notifData = data;
      renderNotifications();
      opsNotifStatus.textContent = `Synced ${data.items.length} notification(s) (${data.unread_count || 0} unread).`;
    }
  };
  window.__onTotoAppSettings = settings => {
    if (!settings) return;
    appSettings = settings;
    bgNotifBtn.className = settings.bgNotifications ? 'primary' : '';
    bgNotifBtn.textContent = settings.bgNotifications ? '🔔 Background Monitor: ON' : '🔔 Background Monitor: Off';
    document.getElementById('ops-app-version').textContent = 'v' + (settings.versionName || '2.1.0');
  };
  window.__onTotoDeepLink = (screen, projectId) => handleDeepNavigation(screen, projectId);

  window.addEventListener('toto-screen', e => {
    if (e.detail === 'workshop' && window.TotoUI.isConnected()) window.TotoAndroid?.fetchWorkshop?.();
    if (e.detail === 'chat' && window.TotoUI.isConnected()) window.TotoAndroid?.fetchModelsConfig?.();
  });

  // --- LLM Orchestrator, Jetson / Meow Lion Models & OpenAI / Anthropic / Gemini / Groq API Key Controls ---
  const APP_PROVIDER_MODELS = {
    openai: [
      'gpt-6.2-astra-pro',
      'gpt-6.2-astra',
      'gpt-6.2-sol-pro',
      'gpt-6.2-sol',
      'gpt-6.1-terra-pro',
      'gpt-6.1-terra',
      'gpt-6.1-sol-pro',
      'gpt-6.1-sol',
      'gpt-6-luna',
      'gpt-4.1',
      'o3',
    ],
    anthropic: [
      'claude-fable-5-2',
      'claude-opus-5-5',
      'claude-sonnet-5-5',
      'claude-haiku-5-5',
      'claude-opus-4-6',
      'claude-sonnet-4-6',
      'claude-opus-4-20250514',
      'claude-sonnet-4-20250514',
    ],
    google_gemini: [
      'gemini-4-neon',
      'gemini-4-carbon',
      'gemini-4-argon',
      'gemini-4-hydrogen',
      'gemini-3.8-flash',
      'gemini-3.5-flash-lite',
      'gemini-2.5-pro',
      'gemini-2.5-flash',
    ],
    openrouter: [
      'openrouter/free',
      'openrouter/auto',
      'openrouter/auto-code',
      'google/gemini-4-neon',
      'openai/gpt-6.2-astra-pro',
      'openai/gpt-6.2-astra',
      'openai/gpt-6.2-sol-pro',
      'openai/gpt-6.2-sol',
      'google/gemini-4-hydrogen',
      'google/gemini-4-carbon',
      'anthropic/claude-fable-5.2',
      'google/gemini-4-argon',
      'anthropic/claude-opus-5.5',
      'anthropic/claude-sonnet-5.5',
      'anthropic/claude-haiku-5.5',
      'openai/gpt-6.1-terra-pro',
      'openai/gpt-6.1-terra',
      'qwen/qwen4-max',
      'moonshotai/kimi-k3.1-pro',
      'google/gemma-4-31b-it:free',
      'nvidia/nemotron-3-ultra-550b-a55b:free',
      'inclusionai/ling-3.2-flash:free',
    ],
    groq: ['llama-3.3-70b-versatile', 'qwen-qwq-32b', 'llama-3.1-8b-instant'],
    cerebras: ['qwen-3-32b', 'llama-3.3-70b'],
  };
  let liveProviderModels = {};
  let liveProviderFreeModels = {};
  const appOrchestratorMode = document.getElementById('app-orchestrator-mode');
  const appSimpleTarget = document.getElementById('app-simple-target');
  const appHardTarget = document.getElementById('app-hard-target');
  const appLocalModel = document.getElementById('app-local-model');
  const appJetsonModel = document.getElementById('app-jetson-model');
  const appCloudProv = document.getElementById('app-cloud-prov');
  const appCloudPreset = document.getElementById('app-cloud-preset');
  const appCloudModel = document.getElementById('app-cloud-model');
  const appOpenaiKey = document.getElementById('app-openai-key');
  const appAnthropicKey = document.getElementById('app-anthropic-key');
  const appOtherKey = document.getElementById('app-other-key');
  const appSaveLlmBtn = document.getElementById('app-save-llm-btn');
  const appTestLlmBtn = document.getElementById('app-test-llm-btn');
  const appRefreshOrBtn = document.getElementById('app-refresh-or-btn');
  const appClearLlmBtn = document.getElementById('app-clear-llm-btn');
  const appLlmStatus = document.getElementById('app-llm-status');
  const appOpenrouterRecent = document.getElementById('app-openrouter-recent');
  const llmActiveBadge = document.getElementById('llm-active-badge');
  const llmKeyPills = document.getElementById('llm-key-pills');
  let llmUiInitialized = false;

  function getProviderModelList(prov) {
    const live = liveProviderModels[prov];
    if (Array.isArray(live) && live.length) return live;
    return APP_PROVIDER_MODELS[prov] || [];
  }

  function isOpenRouterFree(mid) {
    const freeSet = liveProviderFreeModels.openrouter;
    if (freeSet instanceof Set && freeSet.has(mid)) return true;
    const s = String(mid || '').trim().toLowerCase();
    return s === 'openrouter/free' || s.endsWith(':free');
  }

  function formatProviderModelLabel(prov, mid) {
    if (prov === 'openrouter' && isOpenRouterFree(mid)) {
      return `🟢 [FREE] ${mid}`;
    }
    return mid;
  }

  function populateAppPresetModels(prov, selectedModel) {
    if (!appCloudPreset) return;
    const list = getProviderModelList(prov);
    appCloudPreset.replaceChildren(...list.map(m => el('option', {
      value: m,
      text: formatProviderModelLabel(prov, m),
    })));
    if (selectedModel && list.includes(selectedModel)) {
      appCloudPreset.value = selectedModel;
    }
  }

  appCloudProv?.addEventListener('change', () => {
    const prov = appCloudProv.value;
    const def = getProviderModelList(prov)[0] || '';
    populateAppPresetModels(prov, def);
    if (appCloudModel) appCloudModel.value = def;
  });
  appCloudPreset?.addEventListener('change', () => {
    if (appCloudModel) appCloudModel.value = appCloudPreset.value;
  });

  document.getElementById('power-pill')?.addEventListener('click', () => {
    selectScreen('chat');
    setTimeout(() => document.getElementById('llm-selector-card')?.scrollIntoView({ behavior: 'smooth' }), 120);
  });

  function applyModelsSnapshot(md, forceFields = false) {
    if (!md || !md.local || !md.cloud) return;
    if (md.presets) {
      Object.entries(md.presets).forEach(([k, p]) => {
        if (Array.isArray(p?.models) && p.models.length) {
          liveProviderModels[k] = p.models;
        }
        if (Array.isArray(p?.free_models)) {
          liveProviderFreeModels[k] = new Set(p.free_models);
        }
      });
    }
    const orch = md.orchestrator || {};
    const jetsonMdl = md.jetson?.model || 'qwen3:4b';
    const meowMdl = md.local.model || 'qwen3:8b';
    if (llmActiveBadge) {
      if (orch.mode === 'hierarchy') {
        llmActiveBadge.textContent = `🎯 Hierarchy · 🦁${meowMdl} / 🤖${jetsonMdl} -> ☁️${md.cloud.model}`;
      } else if (md.active_tier === 'cloud') {
        llmActiveBadge.textContent = `☁️ ${md.cloud.provider} · ${md.cloud.model}`;
      } else {
        llmActiveBadge.textContent = `🖥️ 🦁${meowMdl} · 🤖${jetsonMdl}`;
      }
    }
    if (llmKeyPills && md.presets) {
      const entries = Object.values(md.presets);
      const pills = [
        el('span', { className: 'mini-pill live-ok', text: `🦁 Meow: ${meowMdl}` }),
        el('span', { className: 'mini-pill live-ok', text: `🤖 Jetson: ${jetsonMdl}` }),
        ...entries.map(p => el('span', {
          className: 'mini-pill ' + (p.has_api_key ? 'live-ok' : ''),
          text: `${p.provider}: ${p.has_api_key ? '✓ Key Set' : 'No Key'}`,
        })),
      ];
      llmKeyPills.replaceChildren(...pills);
    }
    if (appOpenrouterRecent) {
      const orList = getProviderModelList('openrouter');
      const freeCount = orList.filter(m => isOpenRouterFree(m)).length;
      const preview = orList.slice(0, 14).map(m => isOpenRouterFree(m) ? `🟢[FREE] ${m}` : m).join(' · ');
      if (orList.length) {
        appOpenrouterRecent.textContent = `🌐 OpenRouter Catalog (${orList.length} models · ${freeCount} 🟢[FREE]): ${preview}`;
      }
    }
    const activeTag = document.activeElement?.id || '';
    if ((!llmUiInitialized || forceFields) && !activeTag.startsWith('app-')) {
      llmUiInitialized = true;
      if (appOrchestratorMode) appOrchestratorMode.value = orch.mode || (md.cloud.prefer_cloud ? 'hierarchy' : 'local_only');
      if (appSimpleTarget) appSimpleTarget.value = orch.simple_thinking_target || 'local_meow';
      if (appHardTarget) appHardTarget.value = orch.hard_thinking_target || 'cloud';
      if (appLocalModel) appLocalModel.value = meowMdl;
      if (appJetsonModel) appJetsonModel.value = jetsonMdl;
      if (appCloudProv) appCloudProv.value = md.cloud.provider || 'google_gemini';
      populateAppPresetModels(md.cloud.provider || 'google_gemini', md.cloud.model);
      if (appCloudModel) appCloudModel.value = md.cloud.model || '';
    } else if (appCloudProv && !activeTag.startsWith('app-cloud-')) {
      populateAppPresetModels(appCloudProv.value || md.cloud.provider, appCloudModel?.value || md.cloud.model);
    }
  }

  appSaveLlmBtn?.addEventListener('click', () => {
    if (!window.TotoUI.isConnected()) {
      window.TotoUI.setToast('Connect to Toto first.');
      return;
    }
    const apiKeys = {};
    if (appOpenaiKey?.value.trim()) apiKeys.openai = appOpenaiKey.value.trim();
    if (appAnthropicKey?.value.trim()) apiKeys.anthropic = appAnthropicKey.value.trim();
    const prov = appCloudProv?.value || 'google_gemini';
    const otherKey = appOtherKey?.value.trim() || '';
    const activeKey = (prov === 'openai' ? apiKeys.openai : prov === 'anthropic' ? apiKeys.anthropic : otherKey) || otherKey;
    const orchMode = appOrchestratorMode?.value || 'hierarchy';
    const meowMdl = appLocalModel?.value || 'qwen3:8b';
    const jetsonMdl = appJetsonModel?.value || 'qwen3:4b';
    const payload = {
      action: 'configure',
      local_model: meowMdl,
      meow_lion_model: meowMdl,
      jetson_model: jetsonMdl,
      orchestrator_mode: orchMode,
      simple_thinking_target: appSimpleTarget?.value || 'local_meow',
      hard_thinking_target: appHardTarget?.value || 'cloud',
      cloud_provider: prov,
      cloud_model: appCloudModel?.value.trim() || appCloudPreset?.value || '',
      cloud_enabled: true,
      prefer_cloud: orchMode !== 'local_only',
      api_keys: apiKeys,
    };
    if (activeKey) payload.api_key = activeKey;
    if (appLlmStatus) appLlmStatus.textContent = 'Saving Orchestrator hierarchy, Jetson/Meow Lion models & API keys…';
    window.TotoAndroid?.postModelsConfig?.(JSON.stringify(payload));
    if (appOpenaiKey) appOpenaiKey.value = '';
    if (appAnthropicKey) appAnthropicKey.value = '';
    if (appOtherKey) appOtherKey.value = '';
  });

  appTestLlmBtn?.addEventListener('click', () => {
    if (!window.TotoUI.isConnected()) {
      window.TotoUI.setToast('Connect to Toto first.');
      return;
    }
    const prov = appCloudProv?.value || 'google_gemini';
    const key = (prov === 'openai' ? appOpenaiKey?.value.trim() : prov === 'anthropic' ? appAnthropicKey?.value.trim() : '')
      || appOtherKey?.value.trim() || undefined;
    const payload = {
      action: 'test_cloud',
      cloud_provider: prov,
      cloud_model: appCloudModel?.value.trim() || appCloudPreset?.value || '',
    };
    if (key) payload.api_key = key;
    if (appLlmStatus) appLlmStatus.textContent = `Testing ${prov} (${payload.cloud_model})…`;
    window.TotoAndroid?.postModelsConfig?.(JSON.stringify(payload));
  });

  appRefreshOrBtn?.addEventListener('click', () => {
    if (!window.TotoUI.isConnected()) {
      window.TotoUI.setToast('Connect to Toto first.');
      return;
    }
    if (appLlmStatus) appLlmStatus.textContent = 'Fetching newest OpenRouter model catalog from openrouter.ai…';
    window.TotoAndroid?.postModelsConfig?.(JSON.stringify({ action: 'refresh_openrouter' }));
  });

  appClearLlmBtn?.addEventListener('click', () => {
    if (!window.TotoUI.isConnected()) return;
    const prov = appCloudProv?.value || 'google_gemini';
    if (appLlmStatus) appLlmStatus.textContent = `Clearing saved key for ${prov}…`;
    window.TotoAndroid?.postModelsConfig?.(JSON.stringify({ action: 'clear_key', cloud_provider: prov }));
  });

  window.__onTotoModelsConfig = data => {
    if (data && data.ok !== false) applyModelsSnapshot(data, true);
  };
  window.__onTotoModelsReply = res => {
    if (!res) return;
    if (res.models) applyModelsSnapshot(res.models, true);
    if (res.action === 'refresh_openrouter') {
      const orInfo = res.openrouter || {};
      if (appCloudProv) {
        appCloudProv.value = 'openrouter';
        const firstMdl = (orInfo.models || getProviderModelList('openrouter'))[0] || 'openrouter/free';
        populateAppPresetModels('openrouter', firstMdl);
        if (appCloudModel) appCloudModel.value = firstMdl;
      }
      if (appLlmStatus) {
        appLlmStatus.textContent = res.ok
          ? `🔄 Loaded ${orInfo.count || 0} newest OpenRouter models (${orInfo.free_count || 0} tagged 🟢[FREE])!`
          : `⚠️ Using cached OpenRouter list (${orInfo.error || 'offline'}).`;
      }
    } else if (res.action === 'test_cloud') {
      const t = res.test || {};
      if (appLlmStatus) {
        appLlmStatus.textContent = res.ok
          ? `✅ Connected to ${t.provider} · ${t.model} (${t.latency_ms}ms): "${t.sample_reply}"`
          : `❌ Test failed: ${t.error || res.error || 'Check API key'}`;
      }
    } else if (appLlmStatus) {
      appLlmStatus.textContent = res.ok
        ? `✅ Saved! Active tier: ${res.models?.active_tier === 'cloud' ? res.models.cloud.provider + ' · ' + res.models.cloud.model : 'Local · ' + (res.models?.local?.model || 'qwen3:8b')}`
        : `❌ Error: ${res.error || 'Could not save settings'}`;
    }
  };

  const priorUpdate = window.__onTotoLiveUpdate;
  window.__onTotoLiveUpdate = bundle => {
    if (typeof priorUpdate === 'function') priorUpdate(bundle);
    const connected = bundle?.connected === true;
    bgNotifBtn.disabled = false;
    testNotifBtn.disabled = !connected;
    if (bundle?.notifications) {
      notifData = bundle.notifications;
      renderNotifications();
    }
    if (bundle?.workshop && bundle.workshop.ok !== false) {
      workshopData = bundle.workshop;
      workshopFetchedAt = Date.now();
      renderWorkshop(false);
    }
    const wsSum = bundle?.brain?.workshop_summary;
    if (wsSum?.latest_project) latestSummary = wsSum.latest_project;
    if (bundle?.brain?.models) applyModelsSnapshot(bundle.brain.models, false);
    if (connected) {
      renderHomeOverview();
      pushTelemetryToGame();
      if (Date.now() - workshopFetchedAt > 25000 || !workshopData) {
        workshopFetchedAt = Date.now();
        window.TotoAndroid?.fetchWorkshop?.();
      }
    }
  };

  window.TotoAndroid?.getAppSettings?.();
  renderWorkshop(false);
})();
