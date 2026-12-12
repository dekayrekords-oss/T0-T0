/* Browser-only controller exercise. No network, ROS, serial, or hardware output.
 * All positions, velocities, and faults below are synthetic and tab-local.
 */
(function () {
  'use strict';
  class DriveSimulator {
    constructor(clock = () => performance.now() / 1000) {
      this.clock = clock;
      this.last = clock();
      this.generation = 0;
      this.phase = 'idle';
      this.reason = 'Hold a direction to move the virtual robot';
      this.pose = {x: 0, y: 0, yaw: 0};
      this.v = this.w = 0;
      this.targetV = this.targetW = 0;
      this.token = null;
    }
    halt(phase, reason) {
      this.phase = phase;
      this.reason = reason;
      this.token = null;
      this.v = this.w = this.targetV = this.targetW = 0;
    }
    tick() {
      const now = this.clock(), dt = now - this.last;
      this.last = now;
      if (!Number.isFinite(now) || dt < 0) {
        this.halt('fault', 'Invalid simulation clock');
        return this.snapshot();
      }
      if (this.phase !== 'holding') return this.snapshot();
      if (now >= this.until || now >= this.deadline || dt > 0.3) {
        this.halt('fault', now >= this.deadline ? 'Five-second hold limit' : 'Hold heartbeat expired / browser stalled');
        return this.snapshot();
      }
      const approach = (a, b, step) => a + Math.max(-step, Math.min(step, b-a));
      this.v = approach(this.v, this.targetV, 0.2 * dt);
      this.w = approach(this.w, this.targetW, 0.8 * dt);
      const yaw = this.pose.yaw + this.w * dt;
      if (Math.abs(this.w) < 1e-9) {
        this.pose.x += this.v * dt * Math.cos(yaw);
        this.pose.y += this.v * dt * Math.sin(yaw);
      } else {
        this.pose.x += this.v / this.w * (Math.sin(yaw)-Math.sin(this.pose.yaw));
        this.pose.y -= this.v / this.w * (Math.cos(yaw)-Math.cos(this.pose.yaw));
      }
      this.pose.yaw = Math.atan2(Math.sin(yaw), Math.cos(yaw));
      return this.snapshot();
    }
    press(v, w) {
      this.tick();
      if (this.phase !== 'idle') return null;
      if (![v, w].every(Number.isFinite)) {
        this.halt('fault', 'Invalid simulated command');
        return null;
      }
      this.targetV = Math.max(-0.12, Math.min(0.12, v));
      this.targetW = Math.max(-0.4, Math.min(0.4, w));
      this.token = ++this.generation;
      this.sequence = 0;
      this.until = this.last + 0.25;
      this.deadline = this.last + 5;
      this.phase = 'holding';
      this.reason = 'SIMULATED motion only';
      return this.token;
    }
    renew(token, sequence) {
      this.tick();
      // A released hold can never be resumed by queued input.
      if (this.phase !== 'holding' || token !== this.token) return false;
      if (!Number.isSafeInteger(sequence) || sequence <= this.sequence) {
        this.halt('fault', 'Out-of-order simulated input');
        return false;
      }
      this.sequence = sequence;
      this.until = this.last + 0.25;
      return true;
    }
    release(token) {
      this.tick();
      if (this.phase === 'holding' && token === this.token) {
        this.halt('idle', 'Released — virtual robot stopped');
      }
    }
    interrupt(reason) {
      if (this.phase === 'holding') this.halt('fault', reason);
    }
    fault(reason) {
      if (this.phase !== 'estopped') this.halt('fault', reason);
    }
    emergencyStop() { this.halt('estopped', 'Simulated emergency stop latched'); }
    clear() {
      this.tick();
      // Clearing never initiates or resumes a hold.
      if (this.phase !== 'holding') this.halt('idle', 'Cleared — a new press is required');
    }
    resetPose() {
      if (this.phase === 'idle') this.pose = {x: 0, y: 0, yaw: 0};
    }
    snapshot() {
      return {phase: this.phase, reason: this.reason, pose: {...this.pose},
        v: this.v, w: this.w, physical_output_enabled: false};
    }
  }

  function mountSimulator(doc, win, sim = new DriveSimulator()) {
    const byId = id => doc.getElementById(id);
    if (!byId('sim-status')) return;
    let hold = null, sequence = 0, trail = [];
    const canvas = byId('sim-map'), ctx = canvas.getContext('2d');
    canvas.style.aspectRatio = `${canvas.width} / ${canvas.height}`;
    canvas.style.maxWidth = '720px';
    const status = byId('sim-status'), pose = byId('sim-pose');
    const buttons = [...doc.querySelectorAll('[data-sim-drive]')];
    function render() {
      const state = sim.tick(), p = state.pose;
      if (state.phase !== 'holding') hold = null;
      status.textContent = `${state.phase.toUpperCase()} · ${state.reason} · Physical output: DISABLED`;
      pose.textContent = `Virtual position: ${p.x.toFixed(2)} m forward, ${p.y.toFixed(2)} m left · ${(p.yaw*180/Math.PI).toFixed(1)}° · ${state.v.toFixed(2)} m/s`;
      buttons.forEach(button => { button.disabled = ['fault', 'estopped'].includes(state.phase); });
      byId('sim-clear').disabled = state.phase === 'holding';
      byId('sim-reset').disabled = state.phase !== 'idle';
      const last = trail[trail.length-1];
      if (!last || Math.hypot(p.x-last.x, p.y-last.y) > 0.005) {
        trail.push({...p}); if (trail.length > 1000) trail.shift();
      }
      const w = canvas.width, h = canvas.height, scale = 90;
      const point = q => [w/2-(q.y-p.y)*scale, h/2-(q.x-p.x)*scale];
      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = '#264052'; ctx.lineWidth = 1;
      // Follow the virtual robot; grid spacing is one metre.
      ctx.beginPath();
      for (let x = Math.floor(p.x)-4; x <= p.x+4; x++) {
        const y = point({x, y:p.y})[1];ctx.moveTo(0,y);ctx.lineTo(w,y);
      }
      for (let y = Math.floor(p.y)-4; y <= p.y+4; y++) {
        const x = point({x:p.x, y})[0];ctx.moveTo(x,0);ctx.lineTo(x,h);
      }
      ctx.stroke();ctx.strokeStyle = '#6ee7be';ctx.lineWidth = 3;ctx.beginPath();
      trail.forEach((q,i) => { const [x,y] = point(q); if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y); });
      ctx.stroke();ctx.fillStyle = '#e9f1f5';ctx.beginPath();ctx.arc(w/2,h/2,13,0,Math.PI*2);ctx.fill();
      ctx.beginPath();ctx.moveTo(w/2,h/2);ctx.lineTo(w/2-Math.sin(p.yaw)*29,h/2-Math.cos(p.yaw)*29);ctx.stroke();
      ctx.font = '14px system-ui';ctx.fillText('SIMULATION · Not the house map · 1 m grid',12,24);
    }
    function begin(button, kind, id) {
      if (hold) { sim.interrupt('Multiple controls pressed');hold=null;render();return; }
      const directions = {forward:[0.12,0], back:[-0.12,0], left:[0,0.4], right:[0,-0.4]};
      const token = sim.press(...directions[button.dataset.simDrive]);
      if (token !== null) {hold={token,kind,id,button};sequence=0;}
      render();
    }
    function release(kind, id) {
      if (hold && hold.kind === kind && hold.id === id) {sim.release(hold.token);hold=null;render();}
    }
    function interrupt(reason) {sim.interrupt(reason);hold=null;render();}
    buttons.forEach(button => {
      button.style.touchAction='none';
      button.addEventListener('contextmenu',event=>event.preventDefault());
      button.addEventListener('pointerdown',event=>{
        if(event.button !== 0)return;event.preventDefault();
        begin(button,'pointer',event.pointerId);
        if(hold)button.setPointerCapture(event.pointerId);
      });
      button.addEventListener('pointerup',event=>release('pointer',event.pointerId));
      button.addEventListener('pointercancel',()=>interrupt('Pointer canceled'));
      button.addEventListener('lostpointercapture',event=>release('pointer',event.pointerId));
      button.addEventListener('keydown',event=>{
        if(![' ','Enter'].includes(event.key))return;event.preventDefault();
        if(!event.repeat)begin(button,'keyboard',event.key);
      });
      button.addEventListener('keyup',event=>release('keyboard',event.key));
      button.addEventListener('blur',()=>interrupt('Drive button lost focus'));
    });
    win.addEventListener('blur',()=>interrupt('Window lost focus'));
    win.addEventListener('pagehide',()=>interrupt('Page closed or hidden'));
    win.addEventListener('offline',()=>interrupt('Browser went offline'));
    doc.addEventListener('visibilitychange',()=>{if(doc.hidden)interrupt('Tab hidden');});
    byId('pause')?.addEventListener('click',()=>interrupt('Dashboard paused'));
    byId('drive-simulator')?.addEventListener('toggle',()=>{
      if(!byId('drive-simulator').open)interrupt('Simulator panel closed');
    });
    byId('sim-stop').addEventListener('click',()=>{sim.emergencyStop();hold=null;render();});
    byId('sim-clear').addEventListener('click',()=>{sim.clear();hold=null;render();});
    byId('sim-reset').addEventListener('click',()=>{sim.resetPose();trail=[];render();});
    byId('sim-fault').addEventListener('click',()=>{sim.fault('Injected synthetic sensor fault');hold=null;render();});
    win.setInterval(()=>{
      sim.tick();
      if(hold && !sim.renew(hold.token,++sequence))hold=null;
      render();
    },75);
    render();
    return sim;
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {DriveSimulator, mountSimulator};
  else mountSimulator(document, window);
})();
