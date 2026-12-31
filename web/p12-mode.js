// 讨论模式使用同一发送按钮和输入框，捕获 click 后只提交一次议题。
(function () {
  'use strict';

  var MODE_KEY = 'acp-room-mode';

  var mode = 'chat';
  var saved = null;
  try { saved = localStorage.getItem(MODE_KEY); } catch (e) {}
  if (saved === 'discuss' || saved === 'chat') mode = saved;

  /* ---------- UI ---------- */

  function injectStyle() {
    if (document.getElementById('p12-style')) return;
    var css = [
      '.p12-bar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:8px;',
      '  font-size:12.5px;color:var(--dim)}',
      '.p12-seg{display:inline-flex;border:1px solid var(--line);border-radius:7px;overflow:hidden}',
      '.p12-seg button{background:transparent;color:inherit;border:none;padding:3px 12px;',
      '  cursor:pointer;font:inherit}',
      '.p12-seg button.on{background:var(--ok);color:#0b0e14;font-weight:600}',
      '.p12-bar select,.p12-bar input{background:transparent;color:inherit;',
      '  border:1px solid var(--line);border-radius:6px;padding:2px 6px;font:inherit}',
      '.p12-bar input[type=number]{width:56px}',
      '.p12-hint{color:var(--dim);font-size:11.5px}',
      '.p12-hint b{color:var(--warn)}',
    ].join('');
    var st = document.createElement('style');
    st.id = 'p12-style';
    st.textContent = css;
    document.head.appendChild(st);
  }

  function buildBar() {
    var footer = document.querySelector('main footer');
    if (!footer || document.getElementById('p12-bar')) return false;
    var bar = document.createElement('div');
    bar.className = 'p12-bar';
    bar.id = 'p12-bar';
    bar.innerHTML =
      '<span>模式</span>' +
      '<span class="p12-seg">' +
      '  <button id="p12-chat"><svg class="ui-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" aria-hidden="true"><path d="M20.8 10.8c0 4.7-3.9 8.5-8.8 8.5a10 10 0 0 1-4.3-1L3 20l1.3-4.6A8.4 8.4 0 0 1 3.2 11c0-4.7 4-8.5 8.8-8.5s8.8 3.7 8.8 8.3Z"/></svg>聊天</button>' +
      '  <button id="p12-disc"><svg class="ui-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" aria-hidden="true"><path d="M4 20a6.4 6.4 0 0 1 12.8 0M14 7.5a3.7 3.7 0 1 1-7.4 0 3.7 3.7 0 1 1 7.4 0 M17 4a4 4 0 0 1 0 7.5M18 14a6 6 0 0 1 3 5"/></svg>讨论</button>' +
      '</span>' +
      '<span id="p12-disc-opts" style="display:none;gap:8px;align-items:center">' +
      '  <label>讨论法 <select id="p12-method">' +
      '    <option value="standard">Standard 五阶段</option>' +
      '    <option value="advocate">Advocate 魔鬼代言人</option>' +
      '    <option value="oxford">Oxford 正反方</option>' +
      '  </select></label>' +
      '  <label>交锋轮上限 <input type="number" id="p12-rounds" value="3" min="1" max="8"></label>' +
      '</span>' +
      '<span class="p12-hint" id="p12-hint"></span>';

    var anchor = footer.querySelector('.bar');
    var slot = document.getElementById('mode-slot');
    if (slot) slot.appendChild(bar);
    else if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(bar, anchor.nextSibling);
    else footer.appendChild(bar);

    document.getElementById('p12-chat').onclick = function () { setMode('chat'); };
    document.getElementById('p12-disc').onclick = function () { setMode('discuss'); };
    paint();
    return true;
  }

  function paint() {
    var chat = document.getElementById('p12-chat');
    var disc = document.getElementById('p12-disc');
    if (!chat || !disc) return;
    chat.className = mode === 'chat' ? 'on' : '';
    disc.className = mode === 'discuss' ? 'on' : '';
    var opts = document.getElementById('p12-disc-opts');
    if (opts) opts.style.display = mode === 'discuss' ? 'inline-flex' : 'none';
    var hint = document.getElementById('p12-hint');
    if (hint) {
      hint.innerHTML = mode === 'discuss'
        ? '分阶段讨论，观点收敛时可提前结束'
        : '说话：agents 依次接话（可用 <b>@名字</b> 只叫一个）';
    }
    var ta = document.getElementById('input');
    if (ta) {
      ta.placeholder = mode === 'discuss'
        ? '输入议题，回车开始讨论'
        : '输入消息，或用 @ 点名成员…';
    }
  }

  function setMode(m) {
    mode = m;
    try { localStorage.setItem(MODE_KEY, m); } catch (e) {}
    paint();
  }

  /* ---------- 发送 ---------- */

  var busy = false;

  async function onSendClickCaptured(ev) {
    // 当前请求尚未确认时切换模式，也不能把同一份草稿重复发出去。
    const sending = busy || window.P2?.isSending?.() || window.P14Media?.isSending();
    if (!sending && mode !== 'discuss') return;
    ev.stopImmediatePropagation();
    ev.preventDefault();
    if (sending) return;

    const st = document.getElementById('status');
    if (window.P14Media?.hasAttachments()) {
      if (st) {
        st.textContent = '讨论模式不支持图片。请切换到说话模式或移除图片。';
        st.style.color = 'var(--warn)';
      }
      return;
    }
    const input = document.getElementById('input');
    const draft = input?.value || '';
    const topic = draft.trim();
    if (!topic) return;

    const body = {
      topic,
      channel_id: window.roomChannelId?.(),
      method: document.getElementById('p12-method')?.value || 'standard',
      max_rounds: Number(document.getElementById('p12-rounds')?.value) || 3,
      max_tokens: 200000
    };
    const speakers = window.P11?.parse(topic).speakers;
    if (speakers) body.speakers = speakers;

    busy = true;
    if (st) { st.textContent = '讨论发起中…'; st.style.color = 'var(--warn)'; }
    try {
      const res = await fetch('/api/discuss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || (res.ok ? '未启动讨论' : 'HTTP ' + res.status));
      if (input.value === draft) { input.value = ''; input.style.height = 'auto'; }
      if (st) { st.textContent = '讨论进行中：' + (data.method || body.method); st.style.color = ''; }
    } catch (e) {
      if (st) { st.textContent = '讨论发起失败：' + e.message; st.style.color = 'var(--err)'; }
    } finally {
      busy = false;
    }
  }

  /* ---------- 启动 ---------- */

  function boot() {
    injectStyle();
    if (!buildBar()) { setTimeout(boot, 400); return; }   // footer 可能还没渲染
    var btn = document.getElementById('send');
    if (btn) btn.addEventListener('click', onSendClickCaptured, true);
  }

  window.P12 = { isSending: () => busy, setMode: setMode, mode: function () { return mode; } };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
