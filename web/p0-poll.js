/* 只管面板的只读请求。写操作和模型检测由发起者自己管理。 */
window.panelPoll = function ({ tab, every, visible = () => true }, load) {
  let pending = null, timer = null;

  function refresh() {
    if (pending) return pending;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    pending = Promise.resolve().then(() => load(controller.signal))
      .catch(e => console.warn('[panel]', e))
      .finally(() => { clearTimeout(timeout); pending = null; });
    return pending;
  }

  // 抽屉收起只改变 transform，offsetParent 仍然存在。
  function active() {
    return !document.hidden && (!tab || !window.P17Shell || window.P17Shell.isVisible(tab));
  }
  refresh.ifVisible = function () {
    if (active() && visible()) return refresh();
  };
  function sync() {
    clearInterval(timer);
    if (!active()) return;
    refresh.ifVisible();
    if (every) timer = setInterval(refresh.ifVisible, every);
  }
  document.addEventListener('visibilitychange', sync);
  if (tab) document.addEventListener('p17:tab', sync);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sync);
  else queueMicrotask(sync);
  return refresh;
};
