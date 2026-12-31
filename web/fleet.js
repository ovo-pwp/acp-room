// 作业中心只读取当前房间。分工和变更审阅由原来的对话框确认。
(() => {
  'use strict';
  if (document.body.dataset.demo || window.Fleet) return;

  const labels = {queued:'待执行', running:'执行中', completed:'已返回', partial:'部分返回', failed:'失败', cancelled:'已停止'};
  const modes = {relay:'顺序交接', parallel:'并行分工', race:'同题多方案'};
  const toolStates = {pending:'等待中', running:'执行中', in_progress:'执行中', completed:'完成', failed:'失败', error:'出错'};
  const room = () => typeof state === 'undefined' ? null : state;
  const dialog = document.createElement('dialog');
  dialog.id = 'fleet-dialog';
  dialog.setAttribute('aria-labelledby', 'fleet-heading');
  dialog.innerHTML = `
    <div class="fleet-head">
      <h2 id="fleet-heading"><svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
        <rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M9 9v11m6-11v11"/>
      </svg>作业中心</h2>
      <span id="fleet-offline" role="status">已断开，等待重连</span>
      <button type="button" id="fleet-new" class="primary">＋ 布置作业</button>
      <button type="button" id="fleet-close" aria-label="关闭作业中心" title="关闭（Esc）" autofocus>×</button>
    </div>
    <div class="fleet-body">
      <section class="fleet-sidebar" aria-label="最近作业">
        <div class="fleet-filter">
          <strong>最近作业</strong><span id="fleet-count"></span>
          <select aria-label="按状态筛选" id="fleet-filter">
            <option value="">全部状态</option><option value="running">执行中</option>
            <option value="completed">已返回</option><option value="partial">部分返回</option>
            <option value="failed">失败</option><option value="cancelled">已停止</option>
          </select>
          <button type="button" id="fleet-refresh" aria-label="刷新作业" title="刷新">↻</button>
        </div>
        <input type="search" id="fleet-search" aria-label="搜索标题或成员" placeholder="搜索标题或成员" autocomplete="off">
        <div id="fleet-list-error" role="status" hidden></div>
        <div id="fleet-list"></div>
      </section>
      <section id="fleet-main" aria-label="成员执行情况">
        <div id="fleet-blank" role="status"></div>
        <div id="fleet-overview" hidden>
          <div class="fleet-top">
            <span id="fleet-status" class="fleet-status"></span><span id="fleet-summary"></span>
            <div class="fleet-actions">
              <button type="button" id="fleet-reuse">复用分工</button>
              <a id="fleet-download" download>下载报告</a>
            </div>
          </div>
          <h3 id="fleet-title"></h3>
          <div class="fleet-path" id="fleet-cwd"></div>
          <p id="fleet-feedback" hidden></p>
          <div id="fleet-reason" role="status"></div>
        </div>
        <div id="fleet-cards" hidden></div>
      </section>
    </div>`;
  document.body.appendChild(dialog);
  const part = key => document.getElementById('fleet-' + key);
  const list = part('list'), search = part('search'), filter = part('filter'), board = part('cards');
  const panes = new Map(), requests = new Map();
  let channel, history = [], chosen, job, latest, frame, clock;

  function node(tag, cls, text = '') {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  }
  function badge(status) {
    const el = node('span', 'fleet-status', labels[status] || '未知');
    el.dataset.status = status;
    return el;
  }
  function stamp(sec) {
    if (!Number.isFinite(sec)) return '';
    const d = new Date(sec * 1000);
    return d.toLocaleString('zh-CN', {month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false});
  }
  const validId = id => typeof id === 'string' && /^[\w-]+$/.test(id);
  const validJob = j => validId(j?.id) && typeof j.title === 'string' && Array.isArray(j.assignments) &&
    j.assignments.length && (!j.channel_id || j.channel_id === channel) &&
    j.assignments.every(a => typeof a?.agent === 'string' && typeof a.task === 'string' &&
      (a.result == null || typeof a.result === 'string'));
  const active = () => dialog.open && channel && channel === room()?.channel_id;
  const url = path => '/api/jobs/' + path + '?channel_id=' + encodeURIComponent(channel);

  // 列表和详情能分别重试。被替代的请求即使晚到，也不能覆盖当前选择。
  function cancel(key) {
    requests.get(key)?.abort();
    requests.delete(key);
  }
  async function read(key, path, apply, fail) {
    cancel(key);
    const request = new AbortController();
    requests.set(key, request);
    const current = () => active() && requests.get(key) === request;
    const timeout = setTimeout(() => request.abort(), 15000);
    request.signal.addEventListener('abort', () => clearTimeout(timeout), {once:true});
    try {
      const response = await fetch(url(path), {signal:request.signal, cache:'no-store'});
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const data = key === 'report' ? await response.blob() : await response.json();
      if (current()) apply(data);
    } catch {
      if (current()) fail();
    } finally {
      clearTimeout(timeout);
      if (requests.get(key) === request) requests.delete(key);
    }
  }

  function renderList() {
    const q = search.value.trim().toLowerCase();
    const items = history.filter(j => (!filter.value || filter.value === j.status) &&
      [j.title, ...j.assignments.flatMap(a => [a.name, '@' + a.agent])]
        .some(s => String(s || '').toLowerCase().includes(q)));
    part('count').textContent = items.length;
    const buttons = items.map(j => {
      const row = node('button', 'fleet-row');
      row.type = 'button';
      row.dataset.id = j.id;
      row.title = j.title;
      row.setAttribute('aria-pressed', String(chosen === j.id));
      const meta = node('span', 'fleet-meta');
      meta.append(badge(j.status), node('span', '', stamp(j.started_at)));
      row.append(meta, node('strong', '', j.title),
        node('small', '', (j.revision_of ? '审阅返修' : modes[j.mode] || '作业') + ' · ' + j.assignments.length + ' 位成员'));
      row.onclick = () => choose(j.id);
      return row;
    });
    if (!items.length) {
      buttons.push(node('p', 'fleet-muted', history.length ? '没有匹配的作业' : '暂无作业'));
      if (history.length) {
        const clear = node('button', '', '清除筛选');
        clear.onclick = () => { search.value = filter.value = ''; renderList(); };
        buttons.push(clear);
      }
    }
    list.replaceChildren(...buttons);
  }

  function blank(text, retry) {
    job = null;
    panes.clear();
    board.replaceChildren();
    clearInterval(clock);
    part('overview').hidden = board.hidden = true;
    const box = part('blank');
    box.hidden = false;
    box.textContent = text;
    if (retry) {
      const button = node('button', '', '重试');
      button.onclick = retry;
      box.append(button);
    }
  }

  function makePane(item) {
    const el = node('article', 'fleet-pane');
    const header = node('div', 'fleet-person');
    const name = String(item.name || item.agent);
    const label = node('div', 'fleet-person-name');
    label.append(node('b', '', name), node('small', '', '@' + item.agent));
    const status = badge(item.status);
    header.append(node('span', 'fleet-avatar', Array.from(name).slice(0, 2).join('')), label, status);
    const assignment = node('div', 'fleet-task', item.task);
    const output = node('div', 'fleet-output');
    output.tabIndex = 0;
    output.dataset.empty = 'true';
    output.setAttribute('aria-label', name + ' 的回复');
    const text = document.createTextNode('');
    output.append(text);
    const error = node('div', 'fleet-error'), activity = node('div', 'fleet-activity');
    const footer = node('div', 'fleet-footer');
    const duration = node('span', 'fleet-duration'), tools = node('span', 'fleet-tools');
    const review = node('button', 'fleet-review', '审阅变更');
    review.onclick = () => {
      if (!active() || review.hidden || !window.WorkspaceReview) return;
      const target = job;
      close();
      window.WorkspaceReview.open(target, item.agent);
    };
    footer.append(duration, tools, review);
    el.append(header, assignment, error, output, activity, footer);
    board.append(el);
    panes.set(item.agent, {status, duration, error, activity, review, tools, output, text, previous:''});
  }

  function elapsed() {
    if (!job || !active()) return;
    for (const a of job.assignments) {
      const pane = panes.get(a.agent);
      let ms = a.ms;
      if (a.status === 'running' && job.id === room()?.job?.id) {
        const start = typeof live !== 'undefined' && live[a.agent]?.startedAt;
        if (typeof start === 'number') ms = performance.now() - start;
        else if (a.started_at) ms = Date.now() - a.started_at * 1000;
      }
      pane.duration.textContent = Number.isFinite(ms) ? (Math.max(0, ms) / 1000).toFixed(1) + ' 秒' : '—';
    }
  }

  // 从 app.js 读取已经合并的流式文本。各列只在读者停留于底部时跟随。
  function schedule() {
    if (frame != null) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      if (!active() || !job) return;
      const follow = [];
      for (const item of job.assignments) {
        const view = panes.get(item.agent);
        const isLive = job.id === room()?.job?.id && room().job.status === 'running' &&
          job.status === 'running' && item.status === 'running';
        const rec = isLive && typeof live !== 'undefined' ? live[item.agent] : null;
        const value = isLive ? (rec?.text || view.last || '') : (item.result || '');
        if (value !== view.previous) {
          const box = view.output;
          if (isLive && box.scrollHeight - box.clientHeight - box.scrollTop < 36) follow.push(box);
          if (value.startsWith(view.previous)) view.text.appendData(value.slice(view.previous.length));
          else view.text.data = value;
          view.previous = value;
          view.output.dataset.empty = String(!value);
        }
        if (rec && (view.toolSource !== rec || view.tool)) {
          const chips = rec.el?.querySelectorAll('span.tool');
          if (chips?.length) {
            view.activity.textContent = chips[chips.length - 1].textContent;
            view.visibleTools = chips.length;
            view.tools.textContent = Math.max(item.tools || 0, chips.length) + ' 次工具调用';
          }
          view.toolSource = rec;
        }
        if (view.tool) {
          view.activity.textContent = [toolStates[view.tool.status] || '工具', view.tool.title].join(' · ');
          view.activity.title = view.activity.textContent;
          view.tool = null;
        }
      }
      for (const box of follow) box.scrollTop = box.scrollHeight;
    });
  }

  function display(next) {
    const fresh = job?.id !== next.id || next.assignments.some(a => !panes.has(a.agent));
    job = {...next, channel_id:channel};
    part('blank').hidden = true;
    board.hidden = part('overview').hidden = false;
    if (fresh) {
      board.replaceChildren();
      panes.clear();
      for (const a of job.assignments) makePane(a);
      board.scrollTop = 0;
    }
    const done = job.assignments.filter(a => a.status === 'completed').length;
    const mode = [job.revision_of ? '审阅返修' : modes[job.mode], job.isolated && '独立工作树'];
    part('summary').textContent = [...mode, done + '/' + panes.size + ' 已返回', stamp(job.started_at)].filter(Boolean).join(' · ');
    part('status').dataset.status = job.status;
    part('status').textContent = labels[job.status] || '未知';
    part('title').textContent = job.title;
    part('feedback').textContent = job.feedback ? '审阅意见 · ' + job.feedback : '';
    part('feedback').hidden = !job.feedback;
    part('cwd').textContent = part('cwd').title = job.cwd || '';
    part('reason').textContent = job.reason || '';
    part('reuse').disabled = job.status === 'running' || !!room()?.running;
    part('download').href = url(job.id + '/report.md');
    for (const item of job.assignments) {
      const view = panes.get(item.agent);
      view.status.dataset.status = item.status;
      view.status.textContent = labels[item.status] || '未知';
      view.error.textContent = item.error || '';
      view.tools.textContent = Math.max(item.tools || 0, view.visibleTools || 0) + ' 次工具调用';
      view.review.hidden = !item.workspace || job.status === 'running' || !window.WorkspaceReview;
      view.review.title = item.workspace?.branch || item.workspace?.path || '';
      view.output.dataset.placeholder = item.status === 'queued' ? '等待执行' :
        item.status === 'running' ? '等待成员回复…' : '没有回复内容';
    }
    clearInterval(clock);
    elapsed();
    if (job.status === 'running') clock = setInterval(elapsed, 1000);
    schedule();
  }

  function withResults(summary, detail) {
    const assignments = summary.assignments.map(a => {
      const prior = detail?.assignments.find(b => b.agent === a.agent);
      const result = a.result || (prior?.seq === a.seq && prior?.result) ||
        (a.seq && room().turns?.find(t => t.seq === a.seq && t.speaker === a.agent)?.text);
      return {...a, result:result || ''};
    });
    return {...summary, assignments};
  }

  function choose(id) {
    if (!active() || !validId(id)) return;
    chosen = id;
    cancel('report');
    for (const row of list.children) {
      if (row.dataset.id) row.setAttribute('aria-pressed', String(row.dataset.id === id));
    }
    if (job?.id !== id) blank('正在读取分工…');
    const before = latest;
    if (!job && validJob(before) && before.id === id && before.status === 'running') {
      display(withResults(before));
    }
    read('detail', id, ({job: j}) => {
      if (!validJob(j) || j.id !== chosen) throw new Error();
      display(latest !== before && latest?.id === id ? withResults(latest, j) : j);
    }, () => {
      if (!job) blank('无法读取这项作业。', () => choose(id));
      else part('reason').textContent = '详情刷新失败，请稍后点击刷新。';
    });
  }

  function load(target = chosen) {
    part('list-error').hidden = true;
    const before = latest;
    read('history', 'history', data => {
      if (!Array.isArray(data.jobs)) throw new Error();
      history = data.jobs.filter(validJob).slice(0, 40);
      if (latest !== before && validJob(latest)) {
        history = [latest, ...history.filter(j => j.id !== latest.id)].slice(0, 40);
      }
      renderList();
      if (!chosen && !target && history.length) choose(history[0].id);
      if (!history.length && !chosen) blank('还没有作业。点击「布置作业」给成员分工。');
    }, () => {
      part('list-error').textContent = '列表加载失败，请点击刷新。';
      part('list-error').hidden = false;
      if (!chosen) blank('无法读取作业列表。', () => load());
    });
    if (target) choose(target);
  }

  function close() {
    cancel('history');
    cancel('detail');
    cancel('report');
    if (frame != null) cancelAnimationFrame(frame);
    frame = null;
    chosen = latest = channel = null;
    search.value = filter.value = '';
    history = [];
    list.replaceChildren();
    for (const key of ['title','summary','cwd','reason']) part(key).textContent = '';
    part('cwd').title = '';
    part('download').removeAttribute('href');
    blank('');
    if (dialog.open) dialog.close();
  }

  function approval() {
    close();
    queueMicrotask(() => document.querySelector('.p9-approval:not(.p9-result), #perm.show')
      ?.scrollIntoView({block:'center'}));
  }

  function open(id) {
    if (dialog.open) close();
    if (document.querySelector('.p9-approval:not(.p9-result), #perm.show')) { approval(); return; }
    channel = room()?.channel_id;
    if (!channel) return;
    latest = room().job;
    dialog.showModal();
    part('new').disabled = !!room().running;
    blank('正在读取作业…');
    load(validId(id) ? id : null);
  }

  function compose(draft) {
    if (!active() || !window.JobBoard || room().running) return;
    close();
    window.JobBoard.open(draft);
  }

  part('close').onclick = close;
  dialog.oncancel = e => { e.preventDefault(); close(); };
  dialog.onkeydown = e => { if (e.key === 'Escape') e.stopPropagation(); };
  dialog.onclose = () => { if (!dialog.open && channel) close(); };
  part('reuse').onclick = () => { if (job && !part('reuse').disabled) compose(job); };
  part('new').onclick = () => compose();
  part('download').onclick = e => {
    e.preventDefault();
    if (!active() || !job || requests.has('report')) return;
    const id = job.id;
    read('report', id + '/report.md', data => {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(data);
      link.download = 'job-' + id + '.md';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      part('reason').textContent = job.reason || '';
    }, () => { part('reason').textContent = '报告下载失败，请刷新后重试。'; });
  };
  part('refresh').onclick = () => load();
  search.oninput = filter.onchange = renderList;
  document.addEventListener('job:started', ({detail}) => {
    if (!active() || !validJob(detail.job) || (detail.channel_id && detail.channel_id !== channel)) return;
    search.value = filter.value = '';
    load(detail.job.id);
  });
  document.addEventListener('room:message', ({detail:m}) => {
    if (!dialog.open) return;
    if (m.type === 'permission') { approval(); return; }
    if (m.type === 'state') {
      if (m.channel_id !== channel) { close(); return; }
      if (m.permissions?.length || m.permission_ids?.length) { approval(); return; }
      queueMicrotask(() => {
        if (!active()) return;
        const current = room().job;
        part('new').disabled = !!room().running;
        if (job) part('reuse').disabled = job.status === 'running' || !!room().running;
        const previous = latest;
        latest = current;
        if (!current) {
          if (previous) close();
          return;
        }
        if (!validJob(current)) return;
        if (previous?.id !== current.id || previous.status !== current.status) {
          history = [current, ...history.filter(j => j.id !== current.id)].slice(0, 40);
          renderList();
        }
        if (!chosen) { choose(current.id); return; }
        if (chosen !== current.id || !job) return;
        if (current.status === 'running' || job.status === 'running') {
          display(withResults(current, job));
          if (current.status !== 'running') choose(current.id);
        }
      });
      return;
    }
    if (!active() || !job || job.id !== room().job?.id || job.status !== 'running' ||
        room().job.status !== 'running') return;
    const pane = panes.get(m.agent || m.turn?.speaker);
    if (!pane) return;
    if (m.type === 'tool') pane.tool = m;
    if (m.type === 'turn_end') pane.last = m.turn.text;
    if (m.type === 'turn_start') { pane.last = ''; pane.activity.textContent = ''; }
    schedule();
  });
  // 只在未编辑内容时拦截快捷键，保留输入法和浏览器文本编辑快捷键。
  document.addEventListener('keydown', e => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.repeat || e.isComposing ||
        e.key?.toLowerCase() !== 'k' || e.target?.closest?.('input,textarea,select,[contenteditable]') ||
        document.querySelector('dialog[open]') || !room()?.channel_id) return;
    e.preventDefault();
    open();
    if (dialog.open) search.focus();
  });
  window.Fleet = {open};
})();
