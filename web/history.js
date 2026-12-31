// 在已渲染的历史中查找。流式内容、审批和工具卡片不参与搜索。
(function () {
  'use strict';

  const log = document.getElementById('log');
  if (!log || document.getElementById('history-bar')) return;

  const style = document.createElement('style');
  style.textContent = `
    #history-bar, #history-form { display:flex; align-items:center; gap:6px; min-width:0 }
    #history-bar {
      container-type:inline-size; flex:none; height:46px; padding:0 var(--sp-7);
      border-bottom:1px solid var(--line-soft); font-size:var(--fs-sm);
    }
    #history-bar[hidden], #history-bar [hidden] { display:none }
    #history-bar button {
      display:inline-flex; align-items:center; justify-content:center; gap:6px;
      flex:none; height:32px; min-width:32px; padding:0 8px; line-height:1;
      border-radius:var(--r-sm); background:transparent; white-space:nowrap;
    }
    #history-open { border-color:transparent; color:var(--dim); margin-left:-8px }
    #history-latest { margin-left:auto; color:var(--accent) }
    #history-form { flex:1; max-width:580px }
    #history-form button { font-size:16px; padding:0 }
    #history-search {
      background:var(--bg); border:1px solid var(--line); border-radius:var(--r-sm);
      min-width:0; height:32px; flex:1; font:inherit; color:var(--text); padding:0 8px;
    }
    #history-count { color:var(--dim); font-variant-numeric:tabular-nums; white-space:nowrap }
    #history-count:empty { display:none }
    #log .turn.history-hit { border-color:var(--warn); box-shadow:0 0 0 2px #ffb86c25 }
    ::highlight(room-history) { background:var(--warn); color:var(--bg) }
    @media (max-width:1280px) { #history-bar { padding:0 var(--sp-5) } }
    @media (max-width:760px) { #history-bar { padding:0 var(--sp-3) } }
    @container (max-width:430px) {
      #history-form { gap:4px }
      #history-search { font-size:16px }
      #history-form:not([hidden]) + #history-latest span { display:none }
    }
  `;
  document.head.appendChild(style);

  const bar = document.createElement('div');
  bar.id = 'history-bar';
  bar.hidden = true;
  bar.innerHTML = `
    <button type="button" id="history-open" aria-controls="history-form" aria-expanded="false">
      <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <circle cx="8" cy="8" r="6"/><path d="M13 13 18 18"/>
      </svg>搜索对话
    </button>
    <div id="history-form" role="search" hidden>
      <input id="history-search" type="search" placeholder="消息或发言人" aria-label="搜索消息或发言人"
             autocomplete="off" spellcheck="false" enterkeyhint="search">
      <span id="history-count" role="status"></span>
      <button type="button" id="history-prev" title="上一条（Shift + Enter）" aria-label="上一条" disabled>↑</button>
      <button type="button" id="history-next" title="下一条（Enter）" aria-label="下一条" disabled>↓</button>
      <button type="button" id="history-close" title="关闭搜索（Esc）" aria-label="关闭搜索">×</button>
    </div>
    <button type="button" id="history-latest" aria-label="回到最新" title="回到最新" hidden>
      <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M10 2v11m-5-5 5 5 5-5M3 17h14"/>
      </svg><span>回到最新</span>
    </button>
  `;
  log.before(bar);

  const part = name => document.getElementById('history-' + name);
  const open = part('open'), form = part('form'), input = part('search'), count = part('count');
  const prev = part('prev'), next = part('next'), latest = part('latest');

  let first, last, channel, timer, pattern, selected;
  let hits = [], index = -1;

  // 匹配渲染后的文本，允许关键词跨过粗体或代码标签。只给当前命中创建 Range。
  function match(turn) {
    for (const selector of ['.txt', '.who .nm']) {
      const field = turn.querySelector(selector);
      const found = field && pattern.exec(field.textContent);
      if (found) return {field, start:found.index, end:found.index + found[0].length};
    }
    return pattern.test(turn.dataset.speaker || '') ? {} : null;
  }

  function textRange({field, start, end}) {
    if (!field) return;
    const range = document.createRange();
    const walker = document.createTreeWalker(field, NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode());) {
      if (start >= 0 && start < node.length) range.setStart(node, start);
      if (end <= node.length) {
        range.setEnd(node, end);
        return range;
      }
      start -= node.length;
      end -= node.length;
    }
  }

  function select(i, jump) {
    selected?.classList.remove('history-hit');
    window.CSS?.highlights?.delete('room-history');
    index = i;
    selected = hits[i];
    showCount();
    if (!selected) return;
    selected.classList.add('history-hit');
    const range = textRange(match(selected));
    if (range && window.CSS?.highlights && window.Highlight) {
      CSS.highlights.set('room-history', new Highlight(range));
    }
    if (jump) {
      const target = (range || selected).getBoundingClientRect();
      const pre = range?.startContainer?.parentElement?.closest('pre');
      if (pre && pre.scrollWidth > pre.clientWidth) {
        const box = pre.getBoundingClientRect();
        if (target.left < box.left || target.right > box.right) {
          pre.scrollLeft += target.left - box.left - 16;
        }
      }
      const margin = Math.max(0, (log.clientHeight - target.height) / 2);
      log.scrollTop += target.top - log.getBoundingClientRect().top - margin;
    }
  }

  function showCount() {
    if (!pattern) count.textContent = '';
    else if (!hits.length) count.textContent = '无结果';
    else count.textContent = index < 0 ? hits.length + ' 条' : (index + 1) + '/' + hits.length;
    prev.disabled = next.disabled = !hits.length;
  }

  function reset() {
    clearTimeout(timer);
    timer = last = pattern = null;
    hits = [];
    select(-1, false);
  }

  // 分片读取，避免大段历史堵住输入。下一片从最后一个已完成的节点继续，
  // 因而即使中间的 live 节点被替换，后续消息也不会漏掉。
  function scan(jump, restore) {
    const deadline = performance.now() + 5;
    for (let row = last ? last.nextElementSibling : first; row; row = row.nextElementSibling) {
      if (row.dataset.seq == null) continue;
      last = row;
      if (match(row)) hits.push(row);
      if (performance.now() > deadline && row.nextElementSibling) {
        timer = setTimeout(() => scan(jump, restore), 0);
        return;
      }
    }
    timer = null;
    if (jump) select(hits.length - 1, true);
    else if (restore != null) select(hits.findIndex(row => row.dataset.seq === restore), false);
    else showCount();
  }

  function search(jump) {
    const restore = selected?.dataset.seq;
    reset();
    const q = input.value.trim();
    if (!q) return;
    pattern = new RegExp(q.replace(/[.*+?^${}()[\]\\]/g, '\\$&'), 'iu');
    count.textContent = '搜索中';
    timer = setTimeout(() => scan(jump, restore), 100);
  }

  function move(step) {
    if (timer != null || !hits.length) return;
    const from = index < 0 && step < 0 ? 0 : index;
    select((from + step + hits.length) % hits.length, true);
  }

  function close() {
    reset();
    input.value = '';
    form.hidden = true;
    open.hidden = false;
    open.setAttribute('aria-expanded', 'false');
  }

  open.addEventListener('click', () => {
    open.hidden = true;
    form.hidden = false;
    open.setAttribute('aria-expanded', 'true');
    input.focus({preventScroll:true});
  });
  part('close').addEventListener('click', () => {
    close();
    open.focus({preventScroll:true});
  });
  input.addEventListener('compositionstart', reset);
  input.addEventListener('input', e => { if (!e.isComposing) search(true); });
  input.addEventListener('compositionend', () => search(true));
  prev.addEventListener('click', () => move(-1));
  next.addEventListener('click', () => move(1));
  bar.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229 || form.hidden) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      part('close').click();
    } else if (e.key === 'Enter' && e.target === input) {
      e.preventDefault();
      move(e.shiftKey ? -1 : 1);
    }
  });

  function updateLatest() {
    latest.hidden = log.scrollHeight - log.clientHeight - log.scrollTop <= 72;
  }
  latest.addEventListener('click', () => {
    close();
    log.scrollTop = log.scrollHeight;
    updateLatest();
  });

  function sync() {
    const row = log.querySelector('.turn[data-seq]');
    const room = typeof state === 'undefined' ? null : state?.channel_id;
    if (!row || room !== channel) close();
    channel = room;
    if (row && bar.hidden) {
      const bottom = log.scrollHeight - log.clientHeight - log.scrollTop <= 1;
      bar.hidden = false;
      if (bottom) log.scrollTop = log.scrollHeight;
    }
    bar.hidden = !row;
    if (pattern) {
      if (row !== first) search(false);
      else if (timer == null) scan(false);
    }
    first = row;
    updateLatest();
  }

  // 只观察 #log 直接子节点，避开每帧流式文本和工具卡片的更新。
  new MutationObserver(sync).observe(log, {childList:true});
  if (window.ResizeObserver) new ResizeObserver(updateLatest).observe(log);
  log.addEventListener('scroll', updateLatest, {passive:true});
  sync();
})();
