/* P19 房间切换器 —— 把 B3 的多房间（channels）接到界面上
 *
 * 为什么只有一个下拉：
 *   一间房 = 一套 agent 进程 + 一份 cwd + 一份历史目录。同屏开两间要么共用
 *   WebSocket 广播（会串台），要么各建一条连接（页面重量翻倍）。这里要的是
 *   "少几个人少几个话题"，不是"同时看着两个项目"，所以一次只待在一间里。
 *
 * 只有一间房时**什么都不渲染**：默认配置（没有 channels 字段）就是老样子，
 * 页面不能因为后端加了个框架就多出一块没人用的控件。
 *
 * 换房之后为什么整页重载：
 *   旧房间的 sockets 上还挂着当前这条 WebSocket，新房间是另一个 Room 实例，
 *   不重载就再也收不到状态推送（看起来像"切完房间死了"）。
 */

(function () {
  'use strict';

  var CURRENT = '';

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g,
      function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }

  function injectStyle() {
    if (document.getElementById('p19-style')) return;
    var css = [
      '.p19-rooms{display:flex;align-items:center;gap:8px;margin:2px 0 10px;font-size:12.5px;}',
      '.p19-rooms>span{color:var(--dim);flex:none}',
      '.p19-rooms select{background:transparent;color:inherit;border:1px solid var(--line);',
      '  border-radius:6px;padding:2px 6px;font:inherit;max-width:180px}',
      '.p19-note{color:var(--warn)}',
      '.p19-note.hide{display:none}',
    ].join('');
    var st = document.createElement('style');
    st.id = 'p19-style';
    st.textContent = css;
    document.head.appendChild(st);
  }

  function mount(rooms, current) {
    var aside = document.querySelector('aside');
    var header = aside && aside.querySelector('header');
    if (!header) return;
    var box = document.createElement('div');
    box.className = 'p19-rooms';
    box.innerHTML = '<span>房间</span><select id="p19-sel"></select>' +
      '<span class="p19-note hide" id="p19-note"></span>';
    header.insertAdjacentElement('afterend', box);

    var sel = box.querySelector('#p19-sel');
    rooms.forEach(function (r) {
      var n = (r.roster || r.agents || []).length;
      var label = (r.name || r.id) + ' · ' + n + ' 人';
      if ((r.missing_agents || []).length) label += ' ⚠';   // 名册点了不存在的人
      var o = document.createElement('option');
      o.value = r.id;
      o.textContent = label;
      o.title = r.warn || ('历史目录 data/' + r.dir +
        (r.cwd ? '，工作目录 ' + r.cwd : ''));
      sel.appendChild(o);
    });
    CURRENT = window.roomChannelId?.() || current;
    sel.value = CURRENT;
    // 换房会让其他标签页也重连。以新连接的快照为准，避免标题仍指向旧房间。
    document.addEventListener('room:message', ({ detail }) => {
      if (detail.type !== 'state' || !detail.channel_id || detail.channel_id === CURRENT) return;
      CURRENT = detail.channel_id;
      sel.value = CURRENT;
      const note = box.querySelector('#p19-note');
      note.textContent = '房间已切换，请确认当前房间后再发送。';
      note.classList.remove('hide');
    });

    sel.addEventListener('change', function () {
      var to = sel.value;
      if (to === CURRENT) return;
      if ((document.getElementById('input')?.value || window.P14Media?.hasAttachments?.()) &&
          !confirm('切换房间将丢弃未发送的文字和图片。确定切换吗？')) {
        sel.value = CURRENT;
        return;
      }
      fetch('/api/channel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: to }),
      }).then(function (res) {
        return res.json().then(function (data) { return { code: res.status, data: data }; });
      }).then(function (r) {
        if (r.data.ok) {
          if (r.data.changed) location.reload();
          else { CURRENT = r.data.channel; sel.value = CURRENT; }
          return;
        }
        // 没换成功（还在跑 / 配置里没有）：选择框退回当前房间，否则界面在说假话
        sel.value = CURRENT;
        var note = box.querySelector('#p19-note');
        note.textContent = r.data.error || (r.code === 409 ? '这一场还在跑，先停止再换房间' : '换房间失败');
        note.classList.remove('hide');
      }).catch(function (e) {
        sel.value = CURRENT;
        var note = box.querySelector('#p19-note');
        note.textContent = '换房间请求没发出去：' + e;
        note.classList.remove('hide');
      });
    });
  }

  function boot() {
    fetch('/api/channels').then(function (res) { return res.json(); }).then(function (data) {
      var rooms = (data && data.rooms) || [];
      if (!data || !data.ok || rooms.length < 2) return;   // 一间房 = 不加控件
      injectStyle();
      mount(rooms, data.current);
    }).catch(function () { /* 后端没起：本来就看不到任何面板，不额外报错 */ });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
