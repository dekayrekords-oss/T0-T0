(() => {
  'use strict';
  const panels = [...document.querySelectorAll('[data-view]')];
  const links = [...document.querySelectorAll('[data-view-link]')];
  function showView() {
    const hash = window.location.hash.slice(1) || 'overview';
    const target = document.getElementById(hash);
    const view = panels.some(p => p.dataset.view === hash) ? hash : target?.closest('[data-view]')?.dataset.view || 'overview';
    panels.forEach(p => { p.hidden = p.dataset.view !== view; });
    links.forEach(link => {
      if (link.dataset.viewLink === view) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    if (target?.tagName === 'DETAILS') target.open = true;
    document.title = `Toto · ${view[0].toUpperCase() + view.slice(1)}`;
    if (target) target.scrollIntoView({block:'start'});
    else window.scrollTo({top:0,behavior:'instant'});
  }
  document.querySelectorAll('[data-open-view]').forEach(button => button.addEventListener('click', () => {window.location.hash = button.dataset.openView;}));
  document.querySelectorAll('[data-open-settings]').forEach(button => button.addEventListener('click', () => {window.location.hash = 'conversation-api-settings';}));
  window.addEventListener('hashchange', showView);
  showView();
  const stop = document.getElementById('dashboard-stop');
  const status = document.getElementById('dashboard-action-status');
  stop.addEventListener('click', async () => {
    if (stop.disabled) return;
    stop.disabled = true;
    status.textContent = 'Sending stop request…';
    document.getElementById('stop-speech')?.click();
    try {
      const response = await fetch('/api/brain/action', {
        method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-Toto-Request':'1'},
        body:JSON.stringify({action:'stop',speak:false}),signal:AbortSignal.timeout(8000)
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw Error('Stop request was not accepted.');
      status.textContent = 'Stop request acknowledged. Check that Toto has stopped.';
    } catch (_) {
      status.textContent = 'Could not confirm stop. Use Toto’s physical controls if needed.';
    } finally { stop.disabled = false; }
  });
})();
