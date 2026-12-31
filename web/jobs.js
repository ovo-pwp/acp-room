// 作业由房间统一执行。浏览器只发一次明确的分工，重连只同步状态。
(() => {
  'use strict';
  if (document.body.dataset.demo === 'true') return;
  const part = name => document.getElementById('job-' + name);
  const dialog = part('dialog'), title = part('title'), list = part('list');
  const names = {
    queued: '待执行', running: '执行中', completed: '已返回',
    partial: '部分返回', failed: '失败', cancelled: '已停止'
  };
  let room, mode = 'relay', rows = [], sending = false, viewing = false;
  let savedDraft, draftCwd, reportVersion = 0;
  let gitInfo, inspection = 0, separate = false;
  const isolate = part('isolate');
  const usingGit = () => mode === 'race' || (mode === 'parallel' && separate);

  async function inspectRepo() {
    const ticket = ++inspection;
    gitInfo = null;
    part('repo').textContent = '正在检查本地仓库…';
    update();
    try {
      const res = await fetch('/api/workspace?channel_id=' + encodeURIComponent(room.channel_id), {cache:'no-store'});
      const info = await res.json();
      if (ticket !== inspection || !dialog.open || viewing || !usingGit()) return;
      if (!res.ok || !info.available || info.cwd !== draftCwd || info.channel_id !== room.channel_id) {
        throw new Error(info.reason || info.error || '工作目录已变化，请重新打开');
      }
      gitInfo = info;
      part('repo').textContent = (info.dirty ? '未提交的修改不会带入。' : '') +
        '以 ' + (info.branch || 'HEAD') + ' · ' + info.head.slice(0, 8) +
        ' 为起点。每位成员以客户端默认配置开启独立会话和分支。工作树保留在本机，不自动合并。';
    } catch (e) {
      if (ticket !== inspection) return;
      part('repo').textContent = e.message + '。可切换到共享目录并行或顺序交接。';
    }
    update();
  }

  function syncIsolation() {
    inspection++;
    gitInfo = null;
    part('isolation').hidden = mode === 'relay';
    isolate.disabled = mode === 'race';
    isolate.checked = usingGit();
    part('refresh').hidden = !usingGit();
    part('template').hidden = mode === 'race';
    if (usingGit()) inspectRepo();
    else part('repo').textContent = '共用当前工作目录。请分别指定不同文件，避免覆盖。';
  }

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  }

  function message(text, bad = false) {
    part('message').textContent = text;
    part('message').classList.toggle('job-bad', bad);
  }

  function suggestion(index, total) {
    if (total === 1) return '执行作业，验证结果并列出交付物。';
    if (mode === 'parallel') {
      return [
        '负责实现核心功能，只修改相关实现文件，列出改动路径。',
        '负责测试与边界用例，只修改测试文件，说明验证方法。',
        '负责使用说明，只更新文档并给出可复现的示例。',
        '独立审查风险和异常分支，提供问题清单，不修改文件。',
      ][index] || '独立检查目标中尚未覆盖的部分，给出补充建议，不修改文件。';
    }
    if (index === total - 1) return '核对前序产物，按目标做独立验证，列出未解决的问题与最终交付路径。';
    if (total > 2 && index === 0) return '先检查现状，明确实施步骤和验收标准，交给下一位。';
    if (index === 0 || index === 1) return '按共同目标执行，完成实际改动并自测，将产物路径和验证结果交给下一位。';
    return '检查前序结果，补齐遗漏并说明给下一位核验的要点。';
  }

  function fill(force = false) {
    const selected = rows.filter(r => r.check.checked);
    selected.forEach((row, index) => {
      if (!force && row.edited) return;
      row.input.value = suggestion(index, selected.length);
      row.edited = false;
    });
  }

  function update() {
    if (!room || viewing) return;
    if (draftCwd !== room.cwd) {
      part('start').disabled = true;
      message('工作目录已变更，请关闭后重新核对。', true);
      return;
    }
    const chosen = rows.filter(row => row.check.checked);
    let offline = false;
    for (const row of rows) {
      const agent = room.agents.find(a => a.id === row.id);
      const available = agent?.connection === '在线' && agent.cwd === room.cwd;
      const label = !agent ? '已离开' : agent.cwd !== room.cwd ? '目录不同' : agent.connection || '连接中';
      row.connection.textContent = label;
      row.connection.classList.toggle('ready', available);
      row.input.disabled = !row.check.checked || mode === 'race';
      row.input.hidden = mode === 'race';
      row.box.classList.toggle('off', !row.check.checked);
      if (!available && row.check.checked) offline = true;
    }
    const invalid = !title.value.trim() || !chosen.length || chosen.length > 8 ||
      (mode === 'race' ? chosen.length < 2 : chosen.some(row => !row.input.value.trim())) ||
      (usingGit() && !gitInfo);
    part('start').disabled = sending || room.running || offline || invalid;
    part('start').textContent = sending ? '提交中…' : '开始作业';
    if (sending) return;
    if (room.running) message('房间正在运行，请稍后再提交。');
    else if (chosen.length > 8) message('一次最多选择 8 位。', true);
    else if (offline) message('请等待所选成员上线，或取消勾选不可用的成员。');
    else if (mode === 'race' && chosen.length < 2) message('请至少选择两位在线成员。');
    else if (usingGit() && !gitInfo) message('需要可用的 Git 仓库与基线。');
    else if (invalid) message('请填写目标并为已选成员分配工作。');
    else message('已选 ' + chosen.length + ' 位 · ' + (mode === 'relay' ? '按列表顺序交接' : '同时执行'));
  }

  function chooseMode(next) {
    mode = next;
    for (const key of ['parallel', 'relay', 'race']) part(key).setAttribute('aria-pressed', String(key === next));
    syncIsolation();
    fill();
    update();
  }

  function makeRow(agent, selected, text) {
    const box = node('div', 'job-row', '');
    const header = node('div', 'job-row-head', '');
    const label = node('label', '', '');
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = selected;
    label.append(check, document.createTextNode(agent.name + ' · @' + agent.id));
    const connection = node('span', 'job-connection', '');
    header.append(label, connection);
    const input = document.createElement('textarea');
    input.value = text || '';
    input.rows = 2;
    input.maxLength = 2000;
    input.setAttribute('aria-label', agent.id + ' 的分工');
    const row = { id: agent.id, input, check, box, connection, edited: !!text };
    for (const step of [-1, 1]) {
      const button = node('button', 'job-move', step < 0 ? '↑' : '↓');
      button.type = 'button';
      button.setAttribute('aria-label', (step < 0 ? '上移 ' : '下移 ') + agent.name);
      button.onclick = () => {
        const idx = rows.indexOf(row), target = idx + step;
        if (!rows[target]) return;
        [rows[idx], rows[target]] = [rows[target], rows[idx]];
        list.replaceChildren(...rows.map(r => r.box));
        fill();
        update();
        button.focus();
      };
      header.appendChild(button);
    }
    check.onchange = () => { fill(); update(); };
    input.oninput = () => { row.edited = true; update(); };
    box.append(header, input);
    return row;
  }

  function saveDraft() {
    savedDraft = {
      title: title.value, mode, channel_id: room.channel_id, isolated: usingGit(),
      assignments: rows.map(r => ({ agent: r.id, selected: r.check.checked, task: r.input.value, edited: r.edited })),
    };
  }

  function view(results) {
    viewing = results;
    part('form').hidden = results;
    part('output').hidden = !results;
    part('start').hidden = results;
    part('export').hidden = true;
    part('repeat').hidden = true;
    part('cancel').textContent = results ? '关闭' : '取消';
    part('heading').textContent = results ? '作业进度与结果' : '布置作业';
    if (!dialog.open) dialog.showModal();
    dialog.querySelector('.job-scroll').scrollTop = 0;
  }

  function open(draft = savedDraft) {
    if (!room || sending) return;
    if (!room.agents.length) { window.TeamSetup.open(); return; }
    if (draft?.channel_id && draft.channel_id !== room.channel_id) draft = null;
    if (draft?.id && savedDraft && (savedDraft.title || savedDraft.assignments.some(a => a.edited)) &&
        !window.confirm('复用这份作业将替换未提交的分工草稿，继续吗？')) return;
    separate = !!draft?.isolated;
    const prior = draft?.assignments || [];
    const ids = new Set([...prior.map(a => a.agent), ...room.agents.map(a => a.id)]);
    let checked = 0;
    rows = [];
    for (const id of ids) {
      const agent = room.agents.find(a => a.id === id);
      if (!agent) continue;
      const item = prior.find(a => a.agent === id);
      const picked = prior.length ? !!item && item.selected !== false :
        checked < 8 && agent.cwd === room.cwd && ['在线', '连接中…'].includes(agent.connection);
      if (picked) checked++;
      const row = makeRow(agent, picked, item?.task);
      if (item?.edited !== undefined) row.edited = item.edited;
      rows.push(row);
    }
    list.replaceChildren(...rows.map(r => r.box));
    title.value = draft?.title || '';
    draftCwd = room.cwd;
    part('cwd').textContent = draftCwd;
    part('notice').textContent = '已选客户端会收到作业指令，可能修改文件并消耗额度。' +
      (room.run_budget_seconds ? '本房间整场限时 ' + room.run_budget_seconds + ' 秒。' : '');
    view(false);
    chooseMode(draft?.mode || 'relay');
    title.focus();
  }

  function close() {
    if (sending) return;
    if (!viewing && room) saveDraft();
    dialog.close();
  }

  async function start() {
    if (sending || part('start').disabled) return;
    const payload = {
      title: title.value.trim(), mode, channel_id: room.channel_id, cwd: draftCwd,
      assignments: rows.filter(r => r.check.checked).map(r => ({agent: r.id, task: r.input.value.trim()}))
    };
    let problem = '';
    if (usingGit()) {
      if (!gitInfo || gitInfo.cwd !== draftCwd) return;
      payload.isolated = true;
      payload.base = gitInfo.head;
      if (mode === 'race') payload.assignments.forEach(a => { a.task = '独立完成共同目标并验证方案'; });
    }
    sending = true;
    part('form').inert = true;
    update();
    message('正在提交分工…');
    try {
      const r = await fetch('/api/jobs', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
      });
      const data = await r.json();
      if (!r.ok || !data.ok) throw new Error(data.error || '请检查房间和分工');
      if (room.channel_id !== payload.channel_id || viewing) return;
      savedDraft = null;
      dialog.close();
      document.dispatchEvent(new CustomEvent('job:started', {detail:{job:data.job}}));
      if (room.channel_id === payload.channel_id && room.job?.id !== data.job.id) {
        render({...room, job: data.job, running: true});
      }
    } catch (e) {
      problem = '未确认提交，请先查看房间进度。' + e.message;
    } finally {
      sending = false;
      part('form').inert = false;
      if (!viewing && room.channel_id === payload.channel_id) {
        update();
        if (problem) message(problem, true);
      }
    }
  }

  async function showReport() {
    if (!room?.job) return;
    const version = ++reportVersion;
    const id = room.job.id;
    const query = '?channel_id=' + encodeURIComponent(room.channel_id);
    view(true);
    message('读取结果…');
    part('output').replaceChildren();
    try {
      const r = await fetch('/api/jobs' + query, {cache:'no-store'});
      const {job} = await r.json();
      if (version !== reportVersion || !viewing || !dialog.open) return;
      if (!r.ok || job?.id !== id) throw new Error('房间已更新，请重新打开。');
      part('output').append(node('h3', '', job.title), node('code', 'job-location', job.cwd));
      if (job.feedback) part('output').append(node('p', 'job-feedback', '审阅意见 · ' + job.feedback));
      for (const item of job.assignments) {
        const article = node('article', 'job-result', '');
        article.append(node('b', '', item.name + ' · ' + names[item.status]),
          node('p', '', item.task), node('small', '', item.tools + ' 次工具通知' + (item.ms ? ' · ' + (item.ms/1000).toFixed(1) + ' 秒' : '')));
        if (item.workspace) {
          article.append(node('code', 'job-location', item.workspace.branch));
          const review = node('button', 'open-changes', '审阅改动');
          review.onclick = () => { dialog.close(); window.WorkspaceReview.open(job, item.agent); };
          article.append(review);
        }
        if (item.error) article.append(node('p', 'job-bad', item.error));
        if (item.result) article.append(node('pre', '', item.result));
        part('output').append(article);
      }
      part('output').append(node('p', 'job-note', '已返回表示收到成员回复。实际文件与验证结论请对照工作目录核对。'));
      message(job.reason || names[job.status], job.status === 'failed');
      part('repeat').hidden = job.status === 'running' || room.running;
      part('export').href = '/api/jobs/report.md' + query + '&job_id=' + encodeURIComponent(id);
      part('export').hidden = false;
      part('repeat').onclick = () => open(job);
    } catch (e) {
      if (version === reportVersion && viewing && dialog.open) message(e.message, true);
    }
  }

  let lastVersion;
  function render(snapshot) {
    if (room && room.channel_id !== snapshot.channel_id) {
      if (dialog.open) dialog.close();
      savedDraft = null;
    }
    room = snapshot;
    const total = room.agents.length;
    const ready = room.agents.filter(a => a.connection === '在线').length;
    const name = room.channels?.find(c => c.id === room.channel_id)?.name || room.channel_id;
    part('name').textContent = !name || name === 'main' ? '默认房间' : name;
    part('bar').hidden = false;
    part('count').textContent = total ? ready + ' / ' + total + ' 在线' : '等待加入';
    part('count').setAttribute('data-empty', String(!total));
    part('new').disabled = !total || room.running;
    part('team').disabled = room.running;
    const job = room.job;
    part('detail').hidden = !job;
    part('progress').hidden = !job;
    part('progress').replaceChildren();
    if (job) {
      part('detail').textContent = job.status === 'running' ? '查看进度' : '查看结果';
      for (const item of job.assignments) {
        const chip = node('button', 'job-chip ' + item.status, item.name + ' · ' + names[item.status]);
        chip.type = 'button';
        chip.title = item.task;
        chip.onclick = showReport;
        part('progress').append(chip);
      }
    }
    const version = job && JSON.stringify([job.id,job.status,job.assignments.map(a=>a.status)]);
    if (dialog.open && viewing && version !== lastVersion) {
      if (job) showReport();
      else dialog.close();
    }
    lastVersion = version;
    if (dialog.open && !viewing) update();
  }

  part('new').onclick = () => open();
  part('team').onclick = () => window.TeamSetup.open();
  part('close').onclick = part('cancel').onclick = close;
  dialog.oncancel = e => { e.preventDefault(); close(); };
  part('start').onclick = start;
  part('detail').onclick = showReport;
  title.oninput = update;
  isolate.onchange = () => { separate = isolate.checked; syncIsolation(); update(); };
  part('refresh').onclick = inspectRepo;
  part('fleet').onclick = () => window.Fleet.open();
  for (const key of ['relay', 'parallel', 'race']) part(key).onclick = () => chooseMode(key);
  part('template').onclick = () => { fill(true); update(); };
  document.addEventListener('room:message', ({detail}) => {
    if (detail.type === 'state') render(detail);
    if (detail.type === 'permission' && dialog.open) close();
  });
  document.addEventListener('job:started', ({ detail }) => {
    if (viewing && dialog.open) dialog.close();
    if (room && detail.job && detail.job.id !== room.job?.id) render({...room, running:true, job:detail.job});
  });
  document.addEventListener('team:ready', ({detail}) => {
    if (typeof state !== 'undefined' && state) render(state);
    // 把同房间已有的在线成员和本次新加入的成员一起列出。
    savedDraft = null;
    if (!room?.agents.length) return;
    const ids = new Set([...(detail.ids || []), ...room.agents.filter(a => a.connection === '在线').map(a => a.id)]);
    open({assignments: [...ids].slice(0, 8).map(agent => ({agent}))});
  });
  window.JobBoard = {open};
  if (typeof state !== 'undefined' && state) render(state);
})();
