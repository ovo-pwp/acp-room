// P11 只负责解析点名。文字、图片和讨论在各自的发送入口调用 parse，
// 避免在 click 或 WebSocket.prototype 上拦截消息而绕过附件和讨论模式。
(function () {
  'use strict';

  function roster() {
    // app.js 的顶层 let 不会成为 window 的属性。每次读最新名册，支持切房和增删。
    return typeof state !== 'undefined' && Array.isArray(state?.agents) ? state.agents : [];
  }

  function resolve(token, agents = roster()) {
    const key = String(token || '').trim().toLowerCase();
    if (!key) return null;
    if (['all', '全体', '大家'].includes(key)) return '__all__';
    const exact = agents.find(a => a.id.toLowerCase() === key)
      || agents.find(a => (a.name || '').toLowerCase() === key);
    if (exact) return exact.id;
    const matches = agents.filter(a => a.id.toLowerCase().startsWith(key));
    return matches.length === 1 ? matches[0].id : null;
  }

  function parse(text) {
    const agents = roster();
    const ids = new Set();
    // 邮箱中的 @ 不参与点名。原文始终保留，供对话双方查看。
    const pattern = /(?:^|[^A-Za-z0-9_.+-])@([A-Za-z0-9_-]+|[\u4e00-\u9fff]{1,8})/g;
    for (const match of text.matchAll(pattern)) {
      const id = resolve(match[1], agents);
      if (id === '__all__') { ids.clear(); break; }
      if (id) ids.add(id);
    }
    const hit = [...ids];
    return { speakers: hit.length ? hit : null, cleaned: text, hit };
  }

  function suggest() {
    const match = /(?:^|[^A-Za-z0-9_.+-])@([^\s@]*)$/.exec(this.value);
    if (!match) return;
    const prefix = match[1].toLowerCase();
    const names = roster().filter(a => a.id.toLowerCase().startsWith(prefix)
      || (a.name || '').toLowerCase().startsWith(prefix));
    const status = document.getElementById('status');
    if (names.length && status) {
      status.textContent = '按 @ 选：' + names.map(a => a.id).join(' / ');
      status.style.color = 'var(--dim)';
    }
  }

  function boot() {
    document.getElementById('input')?.addEventListener('input', suggest);
  }

  window.P11 = { parse, resolve, boot };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
