const logEl = document.getElementById('log');
const agentsEl = document.getElementById('agents');
const inputEl = document.getElementById('input');
const sendEl = document.getElementById('send');
const stopEl = document.getElementById('stop');
const statusEl = document.getElementById('status');

let state = null;
window.roomChannelId = () => state?.channel_id;
const live = Object.create(null);        // agent -> {name, color, text, tools:[]}
let ws = null;
let order = [];

function esc(s) {
  // 先 String()：数字/0/false 直接 .replace 会 TypeError，而 `s || ''` 还会把 0
  // 静默变成空串（更隐蔽）。P9 的 turn_seq（数字）就踩到了这个坑。
  return String(s == null ? '' : s).replace(/[&<>"]/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

// 极简 markdown：围栏代码块 + 行内代码 + 粗体 + 列表（可嵌套一级）。
// 列表是后加的：agent 很爱写「- 要点」，之前原样进 pre-wrap，屏幕上就是一堆
// 顶着短横线的长句，读起来像没排版。只认「行首 + 标记 + 空格」，
// 所以 `**[WAIT]**` 这种以星号开头的行不会被误当成列表。
const _LI_RE = /^([ \t]*)(?:([-*+]|\d{1,9}[.)])[ \t]+)(.*)$/;

function _inline(s) {
  return esc(s)
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
}

// items: [{ordered, level, text}]，按第一条的层级分组，更深的递归成嵌套列表。
function _listHtml(items) {
  const tag = items[0].ordered ? 'ol' : 'ul';
  const top = items[0].level;
  let out = '<' + tag + '>';
  let i = 0;
  while (i < items.length && items[i].level === top) {
    out += '<li>' + _inline(items[i].text);
    i++;
    const kids = [];
    while (i < items.length && items[i].level > top) { kids.push(items[i]); i++; }
    if (kids.length) out += _listHtml(kids);
    out += '</li>';
  }
  // 层级突然变浅（1 → 3 → 2）时上面这个循环会把剩下的丢掉。宁可并列一张表，
  // 也不能少一行字——少字的表现是「agent 说的话不见了」，没人会想到是排版。
  if (i < items.length) out += _listHtml(items.slice(i));
  return out + '</' + tag + '>';
}

function _textHtml(v) {
  const lines = String(v == null ? '' : v).split('\n');
  let out = '', para = [], block = null, afterList = false;
  const flushPara = () => { if (para.length) { out += _inline(para.join('\n')); para = []; } };
  const flushBlock = () => { if (block) { out += _listHtml(block); block = null; afterList = true; } };
  for (const ln of lines) {
    const m = _LI_RE.exec(ln);
    if (m) {
      flushPara();
      // 缩进 2 格算下一级；标记是数字就是有序表。
      const item = { level: Math.min(2, Math.floor(m[1].replace(/\t/g, '  ').length / 2) + 1),
                     ordered: /^\d/.test(m[2]), text: m[3] };
      const sameList = block && item.level >= block[0].level && item.ordered === block[0].ordered;
      if (!sameList) flushBlock();
      if (sameList) block.push(item);
      else block = [item];
      afterList = false;
      continue;
    }
    flushBlock();
    // 列表后面紧跟的那个空行不补：列表块本身已经是块级元素，再留一行就多空一圈。
    if (afterList && ln === '' && !para.length) { afterList = false; continue; }
    para.push(ln);
  }
  flushBlock();
  flushPara();
  return out;
}

function md(s) {
  const parts = [];
  const rest = String(s ?? '');
  const fence = /```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g;
  let last = 0, m;
  while ((m = fence.exec(rest))) {
    parts.push({t: 'text', v: rest.slice(last, m.index)});
    parts.push({t: 'code', v: m[2]});
    last = m.index + m[0].length;
  }
  parts.push({t: 'text', v: rest.slice(last)});
  return parts.map(p => {
    if (p.t === 'code') return '<pre>' + esc(p.v) + '</pre>';
    return _textHtml(p.v);
  }).join('');
}

function initials(name) {
  const n = (name || '?').trim();
  return n.length <= 2 ? n : n.slice(0, 2);
}

// 颜色来自 config.json，会被直接插进 style 属性。只放行纯色值：
// 一个带引号的字符串能从这个属性里逃出去，拼出任意标签。
function safeColor(c, fallback = '#888888') {
  const s = String(c || '').trim();
  if (/^#[0-9a-f]{3,8}$/i.test(s)) return s;
  if (/^rgba?\(\s*[\d.,\s%]+\)$/i.test(s)) return s;
  return fallback;
}

function renderAgents() {
  if (!state) return;
  agentsEl.innerHTML = '';
  const byId = Object.fromEntries(state.agents.map(a => [a.id, a]));
  order.forEach((id, i) => {
    const a = byId[id];
    if (!a) return;
    const conn = a.connection || '未连接';
    const ok = conn === '在线' || conn === '发言中';
    const color = ok ? (conn === '发言中' ? 'var(--warn)' : 'var(--ok)') : 'var(--err)';
    // G2：agent 有没有接回上次的会话。"new" 意味着它其实不记得之前聊过什么，
    // 这一眼能区分"它装糊涂"和"它真记得"。
    const resumed = a.session_origin === 'resume' || a.session_origin === 'load';
    // G5：存过会话却没接回来——必须说出来，否则用户看到的是"它突然变蠢"。
    // 原因挂在 title 上（codex 常见的是那次会话当时还没落盘，没什么可接）。
    const lost = (!resumed && a.resume_error)
      ? `<span class="rs lost" title="${esc(a.resume_error)}">上次会话没接回</span>`
      : '';
    // G4：模型显示"当前真正生效的那个"（state.opts 里的 brief 值），不是 config.json
    // 写的静态基线——手点切换、启动预置、agent 自己的默认都只体现在前者上。
    // 没发现过配置时退回 model_hint，至少这一行不会空着。
    const live = (state.opts && state.opts[a.id] && state.opts[a.id].model) || '';
    const model = live || (a.config && a.config.model) || '';
    const chip = model
      ? `<button class="mchip" title="点这里换模型（当前 ${esc(model)}）">${esc(model)}</button>`
      : '';
    const hint = chip || esc(a.model_hint || '@' + a.id);
    const el = document.createElement('div');
    el.className = 'agent';
    el.dataset.tone = i % 4;
    el.dataset.agentId = a.id;      // P14：删除按钮按这个 id 找人
    el.title = '点名字在输入框中 @ 这位成员';
    el.addEventListener('click', ev => {
      if (ev.target.closest('button')) return;
      const tag = '@' + id;
      if (!inputEl.value.split(/\s+/).includes(tag)) {
        inputEl.value = tag + ' ' + inputEl.value;
        inputEl.dispatchEvent(new Event('input'));
      }
      inputEl.focus();
    });
    const ac = safeColor(a.color);
    el.style.setProperty('--c', ac);   // 名字颜色 / 高亮 / 光晕都从这里取
    el.innerHTML = `
      <div class="agent-face">${esc(initials(a.name))}<span class="dot" style="background:${color}"></span></div>
      <div class="meta">
        <div class="nm">${esc(a.name)}</div>
        <div class="hint">${hint}${resumed ? '<span class="rs">接回上次会话</span>' : ''}${lost}</div>
        <div class="st" style="color:${color}">${esc(conn)}</div>
      </div>
      <div class="idx">${i + 1}</div>`;
    const btn = el.querySelector('.mchip');
    if (btn) {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();      // 整行是「是否参与本轮」的开关，别一起触发
        openModelPicker(a.id);
      });
    }
    agentsEl.appendChild(el);
  });
}

// G4：模型选择器本体在 p1-config.js（可搜索的列表），抽屉外壳在 p17-shell.js。
// 这里只负责「把人送到那一个 agent 的那一个输入框前」，省掉开抽屉→找标签→找卡片三次点击。
function openModelPicker(aid) {
  if (window.P17Shell) window.P17Shell.openPanel('cfg');
  if (window.P1Config) window.P1Config.openFor(aid);
}

// P14 接缝：增删 agent 后需要重新拉 state 并重画侧栏。
// 单独暴露成函数而不是让 p14 自己 fetch，是因为 state 是 app.js 的模块级变量，
// 从外面直接改会和之后的 push_state 覆盖互相打架。
window.__renderAgents = async function () {
  try {
    const latest = await (await fetch('/api/state?summary=1')).json();
    if (!state || state.channel_id !== latest.channel_id) return;
    state.agents = latest.agents;
    order = latest.order || order;
    renderAgents();
  } catch (e) {
    console.warn('[renderAgents] 刷新失败', e);
  }
};

const clockFormat = new Intl.DateTimeFormat('zh-CN', {hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit'});

function turnHtml(t) {
  const isHuman = t.speaker === 'human';
  const a = state && state.agents.find(x => x.id === t.speaker);
  // 人类用中性浅色：Pi 的配置色正好也是 #6ea8fe，两边同色的话
  // 色条就分不出"我说的"和"Pi 说的"。人类已经靠卡片底色（蓝）区分，够明显了。
  const color = safeColor(isHuman ? '#e6edf3' : (a ? a.color : '#888'));
  const cls = 'turn' + (isHuman ? ' human' : '') + (t.status === 'error' ? ' err' : '');
  const tk = t.tokens ? `<span class="tk">${esc(t.tokens)} tok</span>` : '';
  const secs = t.ms ? (t.ms / 1000) : 0;
  const slow = secs >= 20 ? ` <span class="slow" title="这一轮比其它人慢很多">${secs.toFixed(1)}s 慢</span>`
                         : (secs ? ` <span class="tk">${secs.toFixed(1)}s</span>` : '');
  // P18：总耗时里有多少是"等第一个字"。12s 里 11s 是等待，和 12s 都在输出，
  // 是两种完全不同的问题（前者查通路，后者查模型），界面必须分得开。
  const ttf = t.ttft_ms ? ` <span class="firsttok" title="第一个字等了 ${(t.ttft_ms / 1000).toFixed(1)}s">首字 ${(t.ttft_ms / 1000).toFixed(1)}s</span>` : '';
  const time = new Date((t.ts || 0) * 1000);
  const tm = Number.isFinite(time.getTime()) ? clockFormat.format(time) : '';
  const images = (Array.isArray(t.attachments) ? t.attachments : [])
    .filter(a => typeof a?.id === 'string' && /^[0-9a-f]{16}$/.test(a.id))
    .map(a => `<a class="attachment" href="/api/attachment/${a.id}" target="_blank" rel="noopener">
      <img loading="lazy" src="/api/attachment/${a.id}" alt="${esc(a.name || '查看图片')}"></a>`).join('');
  // G4：每句话带上它出自哪个模型。同一个人换过模型后正文风格会跳变，
  // 没有这个戳就只能靠猜；猜错的复盘比没复盘更糟。
  const mdl = t.model ? ` <span class="mdl" title="这一轮用的模型">${esc(t.model)}</span>` : '';
  // --c 把说话人的颜色交给 CSS：左侧色条、头像光晕、悬停高亮都从这里取。
  // 只在这一处传，样式表里就不用再写死任何 agent 的颜色。
  const tone = Math.max(0, order.indexOf(t.speaker)) % 4;
  return `<div class="${cls}" data-tone="${tone}" data-seq="${esc(t.seq)}" data-speaker="${esc(t.speaker)}" style="--c:${color}">
    <div class="av" style="background-color:${color}">${esc(initials(t.name))}</div>
    <div class="body">
      <div class="who"><span class="nm">${esc(t.name)}</span>
        <span class="tm">${tm}</span>${mdl}${ttf}${tk}${slow}</div>
      <div class="txt">${md(t.text)}</div>${images}
    </div>
  </div>`;
}

function renderAll(readingAt = null) {
  if (!state) return;
  Object.keys(live).forEach(removeLive);
  logEl.innerHTML = state.turns.map(turnHtml).join('');
  for (const [id, text] of Object.entries(state.streaming || {})) {
    beginLive(id, text);
  }
  for (const card of state.permissions || []) handle(card);
  refreshStatus();
  if (readingAt === null) scrollBottom();
  else logEl.scrollTop = readingAt;
}

function refreshStatus() {
  const saved = document.getElementById('saved');
  if (saved) saved.textContent = '已保存 ' + state.turns.length + ' 条';
  renderAgents();
  setBusy(state.running);
  // P18：预算倒计时和耗时面板。state 是本文件的顶层 let，外部脚本看不到，
  // 所以由这里主动递一份，而不是让 p18 去猜 window.state。
  if (window.P18Latency) window.P18Latency.onState(state);
}

function scrollBottom() {
  logEl.scrollTop = logEl.scrollHeight;
}

function liveEl(id) {
  let el = document.getElementById('live-' + id);
  if (!el) {
    const a = state && state.agents.find(x => x.id === id);
    const color = safeColor(a?.color);
    el = document.createElement('div');
    el.id = 'live-' + id;
    el.dataset.tone = Math.max(0, order.indexOf(id)) % 4;
    el.className = 'turn';
    el.innerHTML = `
      <div class="av" style="background:${color}">${esc(initials(a ? a.name : id))}</div>
      <div class="body">
        <div class="who"><span class="nm" style="color:${color}">${esc(a ? a.name : id)}</span>
          <span class="elapsed">0.0s</span></div>
        <div class="tools"></div>
        <div class="txt"><span class="typing">…</span><span class="caret"></span></div>
      </div>`;
    logEl.appendChild(el);
    startTimer(id, el);
  }
  return el;
}

// 每个正在说话的 agent 一个计时器：慢不慢，用眼睛看不出来，得给数字。
const timers = Object.create(null);
function startTimer(id, el) {
  const t0 = performance.now();
  timers[id] = setInterval(() => {
    const box = el.querySelector('.elapsed');
    if (!box) return clearInterval(timers[id]);
    const s = (performance.now() - t0) / 1000;
    box.textContent = s.toFixed(1) + 's';
    if (s >= 20) box.style.color = 'var(--err)';
  }, 100);
}
function stopTimer(id) {
  if (timers[id]) { clearInterval(timers[id]); delete timers[id]; }
}

// 同一帧内的增量只触发一次排版。清理时解绑待绘制记录，避免旧帧复活已结束的回合。
const dirtyLive = new Set();
let paintFrame = null;
function removeLive(id) {
  stopTimer(id);
  dirtyLive.delete(id);
  delete live[id];
  document.getElementById('live-' + id)?.remove();
}

function beginLive(id, text = '') {
  removeLive(id);
  const rec = { text, startedAt: performance.now(), firstTokMs: text ? 0 : null, el: liveEl(id) };
  live[id] = rec;
  if (text) scheduleText(id);
  return rec;
}

function nearBottom() {
  return logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight <= 72;
}

function scheduleText(id) {
  dirtyLive.add(id);
  if (paintFrame !== null) return;
  paintFrame = requestAnimationFrame(() => {
    paintFrame = null;
    const follow = nearBottom();
    for (const key of dirtyLive) {
      const rec = live[key];
      rec.el.querySelector('.txt').innerHTML = md(rec.text) + '<span class="caret"></span>';
    }
    dirtyLive.clear();
    if (follow) scrollBottom();
  });
}

function setBusy(on) {
  stopEl.disabled = !on;
  statusEl.textContent = on ? 'agents 发言中…' : '就绪';
  statusEl.style.color = '';
}

function sendSocket(message) {
  if (ws?.readyState === WebSocket.OPEN) {
    try {
      ws.send(JSON.stringify(message));
      return true;
    } catch (err) { console.warn('发送失败', err); }
  }
  statusEl.textContent = '连接已断开，未发送。请在重连后重试。';
  statusEl.style.color = 'var(--warn)';
  return false;
}

let resyncing = false;
function syncHistory() {
  if (!resyncing) resyncing = sendSocket({type: 'sync'});
}

function connect() {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(protocol + '//' + location.host + '/ws?updates=1');
  ws = socket;
  socket.onmessage = e => {
    if (ws !== socket) return;
    handle(JSON.parse(e.data));
  };
  socket.onclose = () => {
    if (ws !== socket) return;
    clearTimeout(window.__noticeTimer);
    Object.keys(timers).forEach(stopTimer);
    document.body?.classList.add('disconnected');
    statusEl.textContent = '连接断开，3 秒后重连…';
    statusEl.style.color = 'var(--warn)';
    setTimeout(connect, 3000);
  };
}

function handle(m) {
  if (['state', 'notice', 'permission', 'chunk', 'tool', 'turn_start', 'turn_end'].includes(m.type)) {
    document.dispatchEvent(new CustomEvent('room:message', {detail: m}));
  }
  if (m.type === 'exported') {
    statusEl.textContent = `已导出：${m.path}`;
    statusEl.style.color = 'var(--ok)';
    clearTimeout(window.__noticeTimer);
    window.__noticeTimer = setTimeout(() => setBusy(state?.running), 8000);
    return;
  }
  // 回复守卫拦下一条时，界面要说明"它为什么没说话"。
  // 被拦下的回复不进转录（那本来就不是发言），所以不能靠消息流体现——
  // 没有这条提示的话，用户只会看到某个 agent 莫名其妙地沉默。
  if (m.type === 'notice') {
    statusEl.textContent = m.text || '有一轮被拦下';
    statusEl.style.color = m.level === 'warn' ? 'var(--warn)' : 'var(--dim)';
    // P18 认「这场到点了」这句播报来决定要不要摆「让它继续」。这句话本来
    // 就是给人看的，再往 state 里加一个布尔只会出现两处不同步。
    if (window.P18Latency) window.P18Latency.onNotice(m);
    clearTimeout(window.__noticeTimer);
    window.__noticeTimer = setTimeout(() => {
      statusEl.textContent = state && state.running ? 'agents 发言中…' : '就绪';
      statusEl.style.color = '';
    }, 12000);
    return;
  }
  if (m.type === 'state') {
    if (m.order) order = m.order.slice();
    document.getElementById('cwd').textContent = m.cwd || '';
    if (Array.isArray(m.turns)) {
      document.body?.classList.remove('disconnected');
      resyncing = false;
      const readingAt = state && state.channel_id === m.channel_id && !nearBottom()
        ? logEl.scrollTop : null;
      state = m;
      renderAll(readingAt);
      return;
    }
    const turns = state?.turns;
    if (!turns || state.channel_id !== m.channel_id ||
        (m.count && (turns.length !== m.count || turns[turns.length - 1]?.seq !== m.last_seq))) {
      syncHistory();
      return;
    }
    if (!m.count && turns.length) {
      turns.length = 0;
      logEl.replaceChildren();
      Object.keys(live).forEach(removeLive);
    }
    state = {...m, turns};
    if (Array.isArray(m.permission_ids)) {
      const pending = new Set(m.permission_ids);
      for (const card of document.querySelectorAll('.p9-approval:not(.p9-result)')) {
        if (!pending.has(card.__p9m?.id)) card.remove();
      }
      const modal = document.getElementById('perm');
      if (modal?.dataset.pid && !pending.has(modal.dataset.pid)) modal.classList.remove('show');
    }
    const active = new Set(m.active);
    for (const id of Object.keys(live)) if (!active.has(id)) removeLive(id);
    refreshStatus();
    return;
  }
  if (m.type === 'turn_start') {
    const follow = nearBottom();
    beginLive(m.agent);
    if (follow) scrollBottom();
    return;
  }
  if (m.type === 'chunk') {
    const rec = live[m.agent] || beginLive(m.agent);
    if (rec.firstTokMs === null) {
      rec.firstTokMs = performance.now() - rec.startedAt;
      const s = document.createElement('span');
      s.className = 'firsttok';
      s.textContent = '首字 ' + (rec.firstTokMs / 1000).toFixed(1) + 's';
      rec.el.querySelector('.who')?.appendChild(s);
    }
    rec.text += m.text || '';
    scheduleText(m.agent);
    return;
  }
  if (m.type === 'tool') {
    const follow = nearBottom();
    const el = (live[m.agent] || beginLive(m.agent)).el;
    const box = el.querySelector('.tools');
    const cls = 'tool ' + (m.status || '');
    let chip = [...box.querySelectorAll('span.tool')].find(c => c.dataset.title === m.title);
    if (!chip) {
      chip = document.createElement('span');
      chip.dataset.title = m.title;
      box.appendChild(chip);
    }
    chip.className = cls;
    chip.textContent = m.title + (m.status ? ' · ' + m.status : '');
    if (follow) scrollBottom();
    return;
  }
  if (m.type === 'turn_end') {
    if (!state) { syncHistory(); return; }
    const previous = state.turns[state.turns.length - 1]?.seq || 0;
    if (m.turn.seq <= previous) return;
    if (m.turn.seq !== previous + 1) { syncHistory(); return; }
    const follow = nearBottom() || m.turn.speaker === 'human';
    removeLive(m.turn.speaker);
    state.turns.push(m.turn);
    state.count = state.turns.length;
    logEl.insertAdjacentHTML('beforeend', turnHtml(m.turn));
    document.getElementById('saved').textContent = '已保存 ' + state.count + ' 条';
    if (follow) scrollBottom();
    return;
  }
  if (m.type === 'permission') {
    // P9 内联审批（claude）：P9_INLINE=true 时不弹全屏模态，由 p9-inline.js
    // 就地画卡片；p9-inline.js 没加载（或手动关掉内联）时落回原模态。只加守卫。
    if (window.P9_INLINE && window.p9Inline) { window.p9Inline(m); return; }
    showPermission(m);
    return;
  }
}

function showPermission(m) {
  document.getElementById('perm').dataset.pid = m.id;
  document.getElementById('perm-title').textContent = `${m.agent} 请求权限`;
  document.getElementById('perm-desc').textContent = m.tool || '工具调用';
  const opts = document.getElementById('perm-opts');
  opts.innerHTML = '';
  (m.options || []).forEach(o => {
    const b = document.createElement('button');
    b.textContent = o.name || o.optionId;
    b.onclick = () => {
      if (!sendSocket({type: 'permission', id: m.id, optionId: o.optionId})) return;
      document.getElementById('perm').classList.remove('show');
    };
    opts.appendChild(b);
  });
  const c = document.createElement('button');
  c.textContent = '拒绝';
  c.style.color = 'var(--err)';
  c.onclick = () => {
    if (!sendSocket({type: 'permission', id: m.id, optionId: '__cancel__'})) return;
    document.getElementById('perm').classList.remove('show');
  };
  opts.appendChild(c);
  document.getElementById('perm').classList.add('show');
}

function send() {
  const text = inputEl.value.trim();
  if (!text) return;
  if (!sendSocket({
    type: 'say', text,
    auto: document.getElementById('auto').checked,
    rounds: +document.getElementById('rounds').value || 1,
    speakers: window.P11?.parse(text)?.speakers || order
  })) return;
  inputEl.value = '';
  inputEl.style.height = 'auto';
}

function stopAll() {
  sendSocket({type: 'stop'});
}

async function reconnect() {
  await fetch('/api/reconnect', {method: 'POST'});
}

function exportMd() {
  sendSocket({type: 'export'});
}

async function clearAll() {
  if (!confirm('清空当前对话？旧记录会改名留档，不会真删。')) return;
  const channel = state?.channel_id;
  if (!channel) return;
  try {
    const r = await fetch('/api/clear?channel_id=' + encodeURIComponent(channel), {method: 'POST'});
    const result = await r.json();
    if (!r.ok || !result.ok) throw new Error(result.error || '房间未确认操作');
  } catch (e) {
    statusEl.textContent = '清空未确认：' + e.message;
    statusEl.style.color = 'var(--warn)';
  }
}

// G6：把房间的结论写进各 agent 自己的长期记忆文件。
// 为什么先拉一次 /api/memory 再确认：落点是各家不同的文件
// （~/.claude/CLAUDE.md、~/.codex/AGENTS.md、Hermes 的 memories/MEMORY.md…），
// 点一下就在别人目录下动文件，必须先把路径摆出来让人看一眼再动手。
// 没有落点的（那个 agent 没装）列出来反而比藏起来好——否则用户以为都写了。
async function promoteMemory() {
  statusEl.textContent = '正在看各 agent 的记忆落在哪里…';
  let targets = [];
  try {
    const d = await (await fetch('/api/memory')).json();
    targets = (d.agent_memory && d.agent_memory.targets) || [];
  } catch (e) {
    statusEl.textContent = '读不到落点：' + e;
    return;
  }
  if (!targets.length) { statusEl.textContent = '这个房间里没有 agent'; return; }
  const lines = targets.map(t => t.exists
    ? `• ${t.agent} → ${t.path}` + (t.chars ? `（${t.chars}）` : (t.present ? '（已有我写的块）' : ''))
    : `• ${t.agent} —— 跳过：${t.why}`);
  if (!targets.some(t => t.exists)) { statusEl.textContent = '没有可写的落点'; return; }
  if (!confirm('把房间的结论写进这些文件？\n只改 acp-room 自己那一段，你手写的部分不动；\n写之前各存一份备份到房间的 data 目录。\n生效时机：各 agent 的下一次会话。\n\n' + lines.join('\n'))) {
    statusEl.textContent = '就绪';
    return;
  }
  statusEl.textContent = '写入中…';
  const res = await fetch('/api/memory/promote', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  const d = await res.json().catch(() => ({ok: false, error: '返回不是 JSON'}));
  if (!d.ok) { statusEl.textContent = '写入失败：' + (d.error || res.status); return; }
  const rs = d.results || [];
  const n = k => rs.filter(r => r.status === k).length;
  // 每个 agent 一行原因。跳过和失败必须点名，否则"跳过 3"到底为什么没写，
  // 还得去翻审计 —— 而这正是这一行唯一要说清楚的事。
  const bad = rs.filter(r => r.status === 'failed' || r.status === 'skipped');
  const tail = bad.length
    ? '｜' + bad.map(r => `${r.agent}：${r.status === 'failed' ? '失败' : '跳过'}（${r.detail}）`).join(' ')
    : '';
  statusEl.textContent =
    `写入${n('written')}、未变${n('unchanged')}、跳过${n('skipped')}、失败${n('failed')}`
    + '（生效时机是它们的下一次会话）' + tail;
}

inputEl.addEventListener('keydown', e => {
  if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  if (!e.repeat) sendEl.click();
});
inputEl.addEventListener('input', () => {
  inputEl.style.height = 'auto';
  inputEl.style.height = Math.min(inputEl.scrollHeight, 180) + 'px';
});

connect();
