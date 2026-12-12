(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else {
    root.TotoReactionGallery = api;
    root.__totoGallery = api.createGallery(root.TOTO_REACTIONS, root.document);
  }
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  function assetPath(id, ext) { return 'assets/' + encodeURIComponent(id) + '.' + ext; }
  function modelPose(reaction, elapsed) {
    var frames = reaction.body_gesture.keyframes;
    var t = Math.max(0, Math.min(elapsed, reaction.duration_ms));
    for (var i = 1; i < frames.length; i++) {
      var a = frames[i - 1], b = frames[i];
      if (t <= b.at_ms) {
        var u = (t - a.at_ms) / (b.at_ms - a.at_ms); u = u * u * (3 - 2 * u);
        return { yaw: a.head_yaw_deg + (b.head_yaw_deg - a.head_yaw_deg) * u,
          pitch: a.head_pitch_deg + (b.head_pitch_deg - a.head_pitch_deg) * u };
      }
    }
    return { yaw: 0, pitch: 0 };
  }
  function createGallery(catalog, doc) {
    var list = catalog && Array.isArray(catalog.reactions) ? catalog.reactions : [];
    if (!doc) return { list: list, dispose: function () {} };
    var win = doc.defaultView;
    var family = doc.getElementById('family'), select = doc.getElementById('reaction');
    var face = doc.getElementById('face'), body = doc.getElementById('body');
    var details = doc.getElementById('details'), quiet = doc.getElementById('quiet');
    var play = doc.getElementById('play'), status = doc.getElementById('status');
    var audio = null, epoch = 0, animation = null, pendingTimer = null, disposed = false;
    quiet.checked = true;
    Array.from(new Set(list.map(function (r) { return r.family; }))).sort().forEach(function (f) {
      var option = doc.createElement('option');
      option.value = f; option.textContent = f; family.appendChild(option);
    });
    function current() { return list.find(function (r) { return r.id === select.value; }); }
    function stopAudio() {
      var old = audio; audio = null;
      if (old) {
        try { old.onplaying = null; old.onerror = null; old.pause(); old.currentTime = 0; old.removeAttribute('src'); old.load(); }
        catch (_) { /* Failed/detached media still loses its active reference. */ }
      }
    }
    function cancel() {
      epoch++; stopAudio();
      if (pendingTimer !== null) win.clearTimeout(pendingTimer);
      pendingTimer = null;
      if (animation !== null) win.cancelAnimationFrame(animation);
      animation = null;
    }
    function drawBody(reaction, elapsed) {
      var ctx = body.getContext('2d'), pose = modelPose(reaction, elapsed);
      ctx.fillStyle = '#050b16'; ctx.fillRect(0, 0, 240, 240);
      ctx.strokeStyle = '#65f4ef'; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.ellipse(120, 191, 62, 20, 0, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(120, 174); ctx.lineTo(120, 99); ctx.stroke();
      ctx.save(); ctx.translate(120 + pose.yaw * 2, 87 - pose.pitch * 3);
      ctx.rotate(pose.yaw * Math.PI / 360); ctx.strokeRect(-42, -28, 84, 56);
      ctx.restore(); // Neutral head model only; no replacement face artwork.
      ctx.fillStyle = '#abd5ce'; ctx.font = '12px system-ui';
      ctx.fillText('MODEL yaw ' + pose.yaw.toFixed(1) + ' / pitch ' + pose.pitch.toFixed(1), 15, 232);
    }
    function preview(withSound) {
      cancel(); var r = current();
      if (disposed || doc.hidden || !r) return;
      var token = epoch, strip = new win.Image();
      strip.onload = function () {
        if (disposed || doc.hidden || token !== epoch) return;
        var started = null;
        function startVisual(mediaOffset) {
          if (disposed || doc.hidden || token !== epoch || started !== null) return;
          if (pendingTimer !== null) win.clearTimeout(pendingTimer);
          pendingTimer = null;
          started = win.performance.now() - mediaOffset;
          tick(win.performance.now());
        }
        function tick(now) {
          if (disposed || doc.hidden || token !== epoch) return;
          var elapsed = Math.max(0, Math.min(now - started, r.duration_ms));
          var frame = Math.min(12, Math.floor(elapsed / r.duration_ms * 12));
          face.getContext('2d').drawImage(strip, frame * 240, 0, 240, 240, 0, 0, 240, 240);
          drawBody(r, elapsed);
          animation = elapsed < r.duration_ms ? win.requestAnimationFrame(tick) : null;
        }
        if (withSound && !quiet.checked) {
          var candidate;
          function failedSound() {
            if (audio !== candidate || token !== epoch || disposed) return;
            stopAudio(); status.textContent = 'Sound could not start. Showing silent preview.';
            startVisual(0);
          }
          try {
            candidate = new win.Audio(assetPath(r.id, 'wav')); audio = candidate;
            // Decode/loading can delay play(). Use actual media onset, not call time.
            candidate.onplaying = function () {
              if (audio === candidate) startVisual(Math.max(0, Number(candidate.currentTime) || 0) * 1000);
            };
            candidate.onerror = failedSound;
            pendingTimer = win.setTimeout(failedSound, 1500);
            var pending = candidate.play();
            if (pending && pending.catch) pending.catch(failedSound);
          } catch (_) {
            if (candidate) failedSound();
            else { status.textContent = 'Sound could not start. Showing silent preview.'; startVisual(0); }
          }
        } else startVisual(0);
      };
      strip.onerror = function () {
        if (token === epoch && !disposed) status.textContent = 'Preview asset could not load.';
      };
      strip.src = assetPath(r.id, 'strip.png');
    }
    function renderSelected() {
      cancel(); var r = current();
      if (!r) { details.textContent = 'No reactions in this family.'; return; }
      var eyeState = catalog.preview_eye_states && catalog.preview_eye_states[r.id];
      details.textContent = r.label + ' · ' + r.duration_ms + ' ms · ' + r.body_gesture.motif +
        (eyeState ? ' · Claude animation: ' + eyeState : '');
      status.textContent = 'Hardware disabled. Preview only.'; preview(false);
    }
    function refreshList() {
      if (disposed) return;
      var prior = select.value, items = list.filter(function (r) { return !family.value || r.family === family.value; });
      select.replaceChildren();
      items.forEach(function (r) {
        var option = doc.createElement('option'); option.value = r.id;
        option.textContent = r.label; select.appendChild(option);
      });
      select.value = items.some(function (r) { return r.id === prior; }) ? prior : (items[0] ? items[0].id : '');
      renderSelected();
    }
    function onPlay() { if (!disposed && !doc.hidden) preview(true); }
    function onQuiet() { if (quiet.checked) cancel(); }
    function onHide() { if (doc.hidden) { quiet.checked = true; cancel(); } }
    function onPageHide() { quiet.checked = true; cancel(); }
    family.addEventListener('change', refreshList); select.addEventListener('change', renderSelected);
    play.addEventListener('click', onPlay); quiet.addEventListener('change', onQuiet);
    doc.addEventListener('visibilitychange', onHide); win.addEventListener('pagehide', onPageHide);
    refreshList();
    return { list: list, refresh: refreshList, dispose: function () {
      disposed = true; cancel();
      family.removeEventListener('change', refreshList); select.removeEventListener('change', renderSelected);
      play.removeEventListener('click', onPlay); quiet.removeEventListener('change', onQuiet);
      doc.removeEventListener('visibilitychange', onHide); win.removeEventListener('pagehide', onPageHide);
    } };
  }
  return { createGallery: createGallery, assetPath: assetPath, modelPose: modelPose };
}));
