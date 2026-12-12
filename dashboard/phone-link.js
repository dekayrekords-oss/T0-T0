(function () {
  'use strict';
  const ENDPOINTS = Object.freeze({status: '/api/companion/phone-link/status',
    invite: '/api/companion/phone-link/invite', grant: '/api/companion/phone-link/grant',
    revoke: '/api/companion/phone-link/revoke', pairRevoke: '/api/companion/phone-link/revoke-pairing'});
  const exact = (v, names) => v !== null && typeof v === 'object' && !Array.isArray(v) &&
    Object.keys(v).sort().join(',') === names.slice().sort().join(',');
  const integer = (v, min, max) => Number.isSafeInteger(v) && v >= min && v <= max;
  const flags = v => v.expression_only === true && v.motion_enabled === false;
  function validStatus(v) {
    return exact(v, ['schema', 'epoch', 'approval_revision', 'granted', 'begun',
      'lease_remaining_ms', 'expression_only', 'motion_enabled']) && v.schema === 1 && flags(v) &&
      integer(v.approval_revision, 0, Number.MAX_SAFE_INTEGER) &&
      typeof v.granted === 'boolean' && typeof v.begun === 'boolean' &&
      integer(v.lease_remaining_ms, 0, 30000) && (v.epoch === null ?
        v.lease_remaining_ms === 0 && !v.granted && !v.begun :
        integer(v.epoch, 1, Number.MAX_SAFE_INTEGER) && v.lease_remaining_ms > 0 && (!v.begun || v.granted));
  }
  class OwnerPhoneLink {
    constructor(options = {}) {
      this.doc = options.document || document;
      this.fetch = options.fetch || window.fetch.bind(window);
      this.now = options.now || (() => performance.now());
      this.setTimer = options.setTimeout || setTimeout;
      this.cancelTimer = options.clearTimeout || clearTimeout;
      this.nodes = {};
      ['link','invite','camera','imu','challenge','status','approve','stop','revoke','refresh']
        .forEach(id => { this.nodes[id] = this.doc.getElementById('phone-' + id); });
      this.generation = 0; this.lastNow = -1; this.clockFault = false; this.gone = false;
      this.busy = false; this.status = null; this.statusUntil = 0; this.controller = null;
      this.pollTimer = null; this.statusTimer = null; this.challengeTimer = null;
      const n = this.nodes;
      n.invite.addEventListener('click', () => this.invite());
      n.approve.addEventListener('click', () => this.grant());
      n.stop.addEventListener('click', () => this.revokeExpressions());
      n.revoke.addEventListener('click', () => this.revokePairing());
      n.refresh.addEventListener('click', () => this.refresh());
      n.link.addEventListener('toggle', () => this.visible() ? this.refresh() : this.pause());
      this.doc.addEventListener('visibilitychange', () => this.visible() ? this.refresh() : this.pause());
      if (this.doc.defaultView) this.doc.defaultView.addEventListener('pagehide', () => {
        this.gone = true; this.pause();
      });
      this.render();
      if (this.visible()) this.refresh();
    }
    visible() { return !this.gone && !this.clockFault && !this.doc.hidden && this.nodes.link.open === true; }
    time() {
      const value = this.now();
      if (!Number.isFinite(value) || value < 0 || value < this.lastNow) {
        this.clockFault = true; this.pause('Clock unavailable. Reload this panel before approving.');
        return null;
      }
      this.lastNow = value; return value;
    }
    clearTimer(name) { if (this[name] !== null) this.cancelTimer(this[name]); this[name] = null; }
    clearStatus() { this.clearTimer('statusTimer'); this.status = null; this.statusUntil = 0; }
    clearChallenge() { this.clearTimer('challengeTimer'); this.nodes.challenge.textContent = ''; }
    pause(message) {
      this.generation++; if (this.controller) this.controller.abort(); this.controller = null;
      this.busy = false; this.clearTimer('pollTimer'); this.clearStatus(); this.clearChallenge();
      this.nodes.camera.checked = false; this.nodes.imu.checked = false;
      this.render(message || 'Panel paused. Open it to read current phone status.');
    }
    render(message) {
      const n = this.nodes, fresh = this.status && this.lastNow < this.statusUntil;
      const s = fresh ? this.status : null;
      n.status.textContent = message || (s ? (s.epoch === null ? 'No current paired phone. Create an invitation to begin.' :
        s.begun ? 'Phone began screen access; this is not display or physical acceptance.' :
        s.granted ? 'Expressions approved; waiting for the phone display tap.' :
        'Paired. Expressions are off until separately approved.') : 'Phone status unknown or stale; approval is unavailable.');
      const disabled = !this.visible() || this.busy;
      ['invite','camera','imu','stop','revoke','refresh'].forEach(id => { n[id].disabled = disabled; });
      n.approve.disabled = disabled || !s || s.epoch === null || s.granted;
    }
    schedule() {
      this.clearTimer('pollTimer');
      if (this.visible() && !this.busy) this.pollTimer = this.setTimer(() => this.refresh(), 1000);
    }
    async json(path, body, generation) {
      if (!Object.values(ENDPOINTS).includes(path) || !this.visible()) return null;
      const started = this.time(); if (started === null) return null;
      const controller = new AbortController();
      if (this.controller) this.controller.abort(); this.controller = controller;
      const timer = this.setTimer(() => controller.abort(), 2000);
      try {
        const res = await this.fetch(path, {method: 'POST', credentials: 'same-origin', cache: 'no-store',
          redirect: 'error', headers: {'Content-Type': 'application/json', 'X-Toto-Request': '1'},
          body: JSON.stringify(body), signal: controller.signal});
        if (generation !== this.generation || !this.visible() || controller.signal.aborted) return null;
        if (!res.ok) throw new Error(res.status === 404 ? 'disabled' : 'request');
        if (res.headers.get('Content-Type').split(';')[0].trim() !== 'application/json') throw new Error('schema');
        let raw = '';
        if (res.body && res.body.getReader) {
          const reader = res.body.getReader(), decoder = new TextDecoder(); let bytes = 0;
          try {
            while (true) {
              const part = await reader.read(); if (part.done) break;
              bytes += part.value.byteLength; if (bytes > 8192) throw new Error('size');
              raw += decoder.decode(part.value, {stream: true});
            }
            raw += decoder.decode();
          } finally { await reader.cancel(); }
        } else { raw = await res.text(); if (raw.length > 8192) throw new Error('size'); }
        const received = this.time();
        if (received === null || generation !== this.generation || !this.visible() || controller.signal.aborted) return null;
        if (received - started >= 2000) throw new Error('stale');
        return {data: JSON.parse(raw), started, received};
      } catch (error) {
        if (generation === this.generation && this.visible()) {
          this.clearStatus(); this.clearChallenge();
          return {error: error.message === 'disabled' ? 'Phone link support is not enabled.' :
            'Phone link request not confirmed. Read current status before trying again.'};
        }
        return null;
      } finally { this.cancelTimer(timer); if (this.controller === controller) this.controller = null; }
    }
    async refresh() {
      if (!this.visible() || this.busy) return;
      this.clearTimer('pollTimer'); const generation = ++this.generation;
      const result = await this.json(ENDPOINTS.status, {}, generation);
      if (generation !== this.generation || !this.visible()) return;
      this.clearStatus();
      if (result && !result.error && validStatus(result.data)) {
        const until = result.started + Math.min(1500, result.data.epoch === null ? 1500 : result.data.lease_remaining_ms);
        if (result.received < until) {
          this.status = result.data; this.statusUntil = until;
          this.statusTimer = this.setTimer(() => { this.clearStatus(); this.render(); }, until - result.received);
        }
      }
      this.render(result && result.error); this.schedule();
    }
    async action(name, body, accept, done) {
      if (!this.visible() || this.busy || this.time() === null) return;
      this.clearTimer('pollTimer'); this.clearStatus(); this.clearChallenge();
      this.busy = true; this.render('Waiting for owner request confirmation…');
      const generation = ++this.generation, result = await this.json(ENDPOINTS[name], body, generation);
      if (generation !== this.generation || !this.visible()) return;
      this.busy = false;
      if (!result || result.error || !accept(result.data)) {
        this.render(result && result.error || 'Owner request not confirmed; no automatic retry.'); this.schedule(); return;
      }
      if (done) done(result);
      await this.refresh();
    }
    invite() {
      return this.action('invite', {camera: this.nodes.camera.checked === true, imu: this.nodes.imu.checked === true},
        v => exact(v, ['challenge','invitation_ttl_ms','capture_enabled']) &&
          typeof v.challenge === 'string' && /^[-_A-Za-z0-9]{43}$/.test(v.challenge) &&
          v.invitation_ttl_ms === 30000 && v.capture_enabled === false, result => {
          this.nodes.camera.checked = false; this.nodes.imu.checked = false;
          const remaining = result.started + result.data.invitation_ttl_ms - result.received;
          if (remaining > 0) {
            this.nodes.challenge.textContent = 'One-use challenge: ' + result.data.challenge;
            this.challengeTimer = this.setTimer(() => this.clearChallenge(), remaining);
          }
        });
    }
    grant() {
      const now = this.time(), s = this.status;
      if (now === null || !s || now >= this.statusUntil || s.epoch === null || s.granted) {
        this.clearStatus(); this.render(); return;
      }
      return this.action('grant', {epoch: s.epoch, approval_revision: s.approval_revision},
        v => exact(v, ['schema','epoch','granted','expression_only','motion_enabled']) &&
          v.schema === 1 && v.epoch === s.epoch && v.granted === true && flags(v));
    }
    revokeExpressions() {
      return this.action('revoke', {}, v => exact(v, ['schema','revoked','expression_only','motion_enabled']) &&
        v.schema === 1 && v.revoked === true && flags(v));
    }
    revokePairing() {
      return this.action('pairRevoke', {}, v => exact(v, ['revoked','capture_enabled']) &&
        v.revoked === true && v.capture_enabled === false);
    }
  }
  if (typeof module !== 'undefined') module.exports = {OwnerPhoneLink, validStatus, ENDPOINTS};
  if (typeof window !== 'undefined') window.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('phone-link')) window.phoneOwnerLink = new OwnerPhoneLink();
  }, {once: true});
})();
