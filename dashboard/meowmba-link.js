(function () {
  'use strict';
  const caps = ['camera', 'imu', 'vision'];
  function validStatus(v) {
    return v && v.schema === 1 && typeof v.active === 'boolean' && v.motion_enabled === false &&
      Number.isInteger(v.lease_ms) && v.lease_ms >= 0 && v.lease_ms <= 900000 &&
      v.capabilities && caps.every(k => typeof v.capabilities[k] === 'boolean') &&
      v.received && Object.keys(v.received).every(k => caps.includes(k) &&
        Number.isInteger(v.received[k].seq) && v.received[k].seq > 0 &&
        Number.isInteger(v.received[k].age_ms) && v.received[k].age_ms >= 0 && v.received[k].age_ms < 2000);
  }
  class MeowmbaLink {
    constructor(doc = document, fetcher = window.fetch.bind(window)) {
      this.doc = doc; this.fetch = fetcher; this.busy = false; this.generation = 0;
      this.nodes = Object.fromEntries(['link','invite','revoke','status','code', ...caps].map(k => [k, doc.getElementById('meowmba-'+k)]));
      this.nodes.invite.onclick = () => this.invite();
      this.nodes.revoke.onclick = () => this.call('revoke', {});
      this.nodes.link.addEventListener('toggle', () => this.visibility());
      doc.addEventListener('visibilitychange', () => this.visibility());
      doc.defaultView.addEventListener('pagehide', () => this.pause());
    }
    visible() { return this.nodes.link.open && !this.doc.hidden; }
    pause() {
      this.generation++; this.controller?.abort(); this.busy = false;
      clearTimeout(this.timer); clearTimeout(this.expiry); this.nodes.code.textContent = '';
      this.nodes.status.textContent = 'Status paused. Open this panel to refresh.';
      this.nodes.invite.disabled = this.nodes.revoke.disabled = false;
    }
    visibility() { this.pause(); if (this.visible()) this.call('status', {}); }
    invite() {
      const capabilities = Object.fromEntries(caps.map(k => [k, this.nodes[k].checked]));
      if (!Object.values(capabilities).some(Boolean)) { this.nodes.status.textContent = 'Choose at least one sensor or processing option.'; return; }
      this.call('invite', {capabilities});
    }
    async call(action, body) {
      if (this.busy || !this.visible() || !['invite','status','revoke'].includes(action)) return;
      this.busy = true; clearTimeout(this.timer);
      this.nodes.invite.disabled = this.nodes.revoke.disabled = true;
      const generation = this.generation;
      const controller = new AbortController(); this.controller = controller;
      const timeout = setTimeout(() => controller.abort(), 2000);
      try {
        const response = await this.fetch('/api/meowmba/owner/'+action, {method: 'POST',
          credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: controller.signal,
          headers: {'Content-Type':'application/json','X-Toto-Request':'1'}, body: JSON.stringify(body)});
        if (!response.ok) throw new Error('unavailable');
        const result = await response.json();
        if (generation !== this.generation || !this.visible()) return;
        if (action === 'invite') {
          if (result.schema !== 1 || result.motion_enabled !== false || result.invitation_ms !== 60000 ||
            result.lease_ms !== 900000 || typeof result.code !== 'string' || !/^[A-Za-z0-9_-]{32}$/.test(result.code)) throw new Error('invalid');
          this.nodes.code.textContent = result.code;
          this.nodes.status.textContent = 'Enter this one-use code in Meowmba within 60 seconds. The phone must also opt in.';
          clearTimeout(this.expiry); this.expiry = setTimeout(() => { this.nodes.code.textContent = ''; }, 60000);
        } else if (action === 'revoke') {
          if (result.revoked !== true || result.motion_enabled !== false) throw new Error('invalid');
          this.nodes.code.textContent = ''; this.nodes.status.textContent = 'Phone disconnected. Stored observations cleared.';
        } else {
          if (!validStatus(result)) throw new Error('invalid');
          this.nodes.status.textContent = result.active ? 'Connected · '+Math.ceil(result.lease_ms/1000)+' seconds remaining. Recent data at last check: '+
            (Object.keys(result.received).map(k => k+' #'+result.received[k].seq).join(', ') || 'none yet') : 'No active Meowmba session.';
          if (result.active) this.nodes.code.textContent = '';
        }
      } catch (_) {
        if (generation === this.generation) {
          this.nodes.code.textContent = '';
          this.nodes.status.textContent = 'Phone link unavailable. Check the connection and that TOTO_MEOWMBA_LINK is enabled.';
        }
      } finally {
        clearTimeout(timeout);
        if (generation === this.generation) {
          this.busy = false; this.nodes.invite.disabled = this.nodes.revoke.disabled = false;
          if (this.visible()) this.timer = setTimeout(() => this.call('status', {}), 3000);
        }
      }
    }
  }
  if (typeof module !== 'undefined') module.exports = {validStatus, MeowmbaLink};
  if (typeof window !== 'undefined') window.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('meowmba-link')) new MeowmbaLink();
  }, {once:true});
})();
