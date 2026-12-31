// 把常用动作放在固定侧栏。右侧面板的开关、刷新和持久化仍由原组件管理。
(() => {
  const get = id => document.getElementById(id);
  const sidebar = get('sidebar');
  function collapseMobile() {
    if (sidebar.classList.contains('expanded')) get('members-toggle').click();
  }
  get('add-shortcut').onclick = () => { collapseMobile(); window.TeamSetup?.open(); };
  for (const [button, tab, close, panel] of [
    ['audit-btn', 'p7-aud-tab', '#p7-audit .p7-aud-close', 'p7-rail-open'],
    ['health-btn', 'p13-tab', '#p13-close', 'p13-rail-open']
  ]) {
    get(button).onclick = () => {
      collapseMobile();
      if (document.body.classList.contains(panel)) document.querySelector(close)?.click();
      else get(tab)?.click();
    };
  }
  get('rail-btn').addEventListener('click', collapseMobile);
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || document.querySelector('dialog[open]')) return;
    if (document.body.classList.contains('p13-rail-open')) get('p13-close')?.click();
    if (document.body.classList.contains('p7-rail-open')) document.querySelector('#p7-audit .p7-aud-close')?.click();
  });
  function sync(info) {
    if (!info) return;
    get('roster-size').textContent = info.agents.length;
    const path = get('cwd');
    path.title = info.cwd || '';
    if (document.body.dataset.demo) path.textContent = '临时演示空间';
    else {
      const segments = (info.cwd || '').split(/[\\/]/).filter(Boolean);
      path.textContent = segments.length > 2 ? '… / ' + segments.slice(-2).join(' / ') : info.cwd;
    }
  }
  document.addEventListener('room:message', e => {
    if (e.detail.type === 'state') queueMicrotask(() => sync(e.detail));
  });
  if (typeof state !== 'undefined') sync(state);
})();