// 工作树审阅只读差异。批注按作业和成员保存在页面内，确认后才会发起修改。
(() => {
  'use strict';
  if (document.body.dataset.demo === 'true') return;
  const sessions = new Map();
  let active;

  function request(url, options) {
    return fetch(url, {...options, signal: AbortSignal.timeout(30000)});
  }

  function describe(error) {
    if (error.name === 'TimeoutError') return '等待服务器响应超时';
    if (error.name === 'TypeError') return '无法连接到房间';
    if (error.name === 'SyntaxError') return '服务器未返回有效数据';
    return error.message;
  }

  function node(tag, cls, text) {
    const element = document.createElement(tag);
    element.className = cls;
    element.textContent = text;
    if (tag === 'button') element.type = 'button';
    return element;
  }

  // 只在 @@ 之后解读前缀。内容本身也可能以 +++ 或 --- 开头。
  function parseDiff(text) {
    const lines = [];
    let before, after;
    for (const raw of text.split(/\r?\n/)) {
      const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(raw);
      if (hunk) {
        before = Number(hunk[1]);
        after = Number(hunk[2]);
        lines.push({type: 'hunk', text: raw});
      } else if (before !== undefined && raw) {
        const sign = raw[0];
        if (sign === '+') lines.push({type: 'add', after: after++, text: raw.slice(1)});
        else if (sign === '-') lines.push({type: 'del', before: before++, text: raw.slice(1)});
        else if (sign === ' ') lines.push({type: 'context', before: before++, after: after++, text: raw.slice(1)});
        else lines.push({type: 'meta', text: raw});
      }
    }
    return lines;
  }

  function open(job, agent) {
    const members = job?.assignments?.filter(item => item.workspace?.path) || [];
    const channel = job?.channel_id || window.roomChannelId?.();
    if (!members.length || !job.id || !channel || active?.open) return;
    const key = JSON.stringify([channel, job.id]);
    if (!sessions.has(key)) sessions.set(key, new Map());
    const drafts = sessions.get(key);
    const root = '/api/jobs/' + encodeURIComponent(job.id);
    const query = '?channel_id=' + encodeURIComponent(channel);
    const dialog = active = document.createElement('dialog');
    dialog.id = 'review-dialog';
    dialog.setAttribute('aria-labelledby', 'review-title');
    dialog.innerHTML = `
      <div class="review-head">
        <h2 id="review-title">审阅变更</h2>
        <span id="review-job"></span>
        <button id="review-compare" type="button" aria-pressed="false" aria-controls="review-peer-panel" hidden>双栏对比</button>
        <button id="review-close" type="button" aria-label="关闭审阅">×</button>
      </div>
      <div id="review-toolbar">
        <select id="review-agent" aria-label="选择成员方案"></select>
        <span id="review-branch"></span>
        <div class="review-actions">
          <button id="review-copy" type="button">复制路径</button>
          <button id="review-refresh" type="button">刷新</button>
          <a id="review-patch" download>下载补丁</a>
        </div>
      </div>
      <input id="review-path" aria-label="工作树路径" readonly hidden>
      <div id="review-warning" hidden></div>
      <div id="review-basis" hidden></div>
      <div id="review-body">
        <div class="review-nav">
          <div id="review-count"></div>
          <div id="review-files"></div>
        </div>
        <div class="review-file">
          <div id="review-file-title"></div>
          <select id="review-file-select" aria-label="选择变更文件"></select>
          <div id="review-diff" tabindex="0" aria-label="文件差异"></div>
        </div>
        <div class="review-file" id="review-peer-panel" hidden>
          <div class="review-peer-head">
            <select id="review-peer" aria-label="选择对比成员"></select>
            <span>只读</span>
          </div>
          <div id="review-peer-diff" tabindex="0" aria-label="对比成员的同一文件差异"></div>
        </div>
      </div>
      <div id="review-compose">
        <div class="review-edit">
          <div id="review-tabs"></div>
          <button id="review-clear" type="button">清除此条</button>
        </div>
        <textarea id="review-note" rows="2" aria-label="审阅意见"></textarea>
        <div class="review-bottom">
          <span id="review-message" role="status"></span>
          <span id="review-length"></span>
          <button class="primary" type="button" id="review-request">请求修改</button>
        </div>
      </div>
      <div id="review-preview" hidden>
        <h3 id="review-recipient"></h3>
        <p>将启动一次新作业。该成员可能修改工作树中的文件并消耗模型额度。</p>
        <pre id="review-feedback"></pre>
        <div class="review-actions">
          <button id="review-back" type="button">返回编辑</button>
          <button class="primary" id="review-confirm" type="button">确认发送</button>
        </div>
      </div>`;
    document.body.appendChild(dialog);
    const get = id => dialog.querySelector('#review-' + id);
    const picker = get('agent'), files = get('files'), diff = get('diff');
    const fileSelect = get('file-select'), note = get('note'), tabs = get('tabs');
    const compare = get('compare'), peer = get('peer'), peerDiff = get('peer-diff');
    let comparing = false, peerVersion = 0, peerData;
    let member, draft, changes = [], version = 0, downloading = 0, ready = false, sending = false;
    const targets = new Map();

    function message(text, bad = false) {
      get('message').textContent = text;
      get('message').classList.toggle('review-error', bad);
    }
    function sameRoom() {
      const current = window.roomChannelId?.();
      return !current || current === channel;
    }
    function cleanup() {
      document.removeEventListener('room:message', onRoom);
      if (![...drafts.values()].some(d => d.notes.size) && sessions.get(key) === drafts) sessions.delete(key);
      dialog.remove();
      if (active === dialog) active = null;
    }
    function close() {
      dialog.close();
      cleanup();
    }
    function onRoom({detail}) {
      if (detail.type === 'permission' || (detail.type === 'state' && detail.channel_id !== channel)) close();
    }
    document.addEventListener('room:message', onRoom);
    dialog.addEventListener('close', cleanup);
    dialog.onkeydown = event => { if (event.key === 'Escape') event.stopPropagation(); };
    dialog.oncancel = event => { if (sending) event.preventDefault(); };
    get('close').onclick = () => { if (!sending) close(); };
    get('job').textContent = job.title;
    for (const item of members) {
      const option = node('option', '', item.name + ' · @' + item.agent);
      option.value = item.agent;
      picker.appendChild(option);
    }
    picker.value = members.find(item => item.agent === agent)?.agent || members[0].agent;

    function summary() {
      const parts = [];
      for (const [id, entry] of draft.notes) {
        const text = entry.text.trim();
        if (!text) continue;
        const loc = entry.location;
        parts.push(id ? loc.path + ':' + loc.line + (loc.sign === '+' ? '（新增）' : '（删除）') + ' ' + text : text);
      }
      return parts.join('\n\n');
    }
    function count() {
      const n = Array.from(summary()).length;
      get('length').textContent = n + ' / 2000';
      get('length').classList.toggle('review-error', n > 2000);
      get('request').disabled = !ready || !n || n > 2000 || sending;
      get('clear').hidden = !note.value && !draft.target;
    }
    function edit(location, focus = true) {
      draft.target = location;
      const id = location?.id || '';
      note.value = draft.notes.get(id)?.text || '';
      note.placeholder = location ? '针对这一行写下修改意见…' : '写下整体意见，或点选增删行添加批注…';
      tabs.replaceChildren();
      const choices = new Map([['', null]]);
      for (const [key, entry] of draft.notes) choices.set(key, entry.location);
      if (location) choices.set(id, location);
      let selected;
      for (const [key, loc] of choices) {
        const label = loc ? loc.path + '  ' + loc.sign + loc.line : '整体意见';
        const tab = node('button', 'review-tab', label);
        tab.title = label;
        tab.setAttribute('aria-pressed', String(id === key));
        if (id === key) selected = tab;
        tab.onclick = () => {
          if (loc && !targets.has(key)) showFile(loc.path, loc);
          edit(loc);
          if (loc && !targets.has(key)) message('原行不在本次差异中，请核对批注。', true);
          else if (loc) targets.get(key).scrollIntoView({block: 'nearest'});
        };
        tabs.appendChild(tab);
      }
      for (const [key, button] of targets) button.setAttribute('aria-pressed', String(key === id));
      selected.scrollIntoView({block: 'nearest', inline: 'nearest'});
      count();
      if (focus) note.focus();
    }
    note.oninput = () => {
      const location = draft.target, id = location?.id || '';
      if (note.value) draft.notes.set(id, {location, text: note.value});
      else draft.notes.delete(id);
      targets.get(id)?.classList.toggle('noted', !!note.value.trim());
      message('');
      count();
    };
    get('clear').onclick = () => { note.value = ''; note.oninput(); edit(null); };

    function empty(text, pane = diff) {
      pane.replaceChildren(node('div', 'review-empty', text));
      pane.scrollTop = 0;
    }
    function showFile(path, location) {
      const file = changes.find(f => f.path === path);
      if (!file) return;
      const changed = path !== draft.path;
      draft.path = path;
      fileSelect.value = path;
      for (const button of files.children) button.setAttribute('aria-pressed', String(button.value === path));
      get('file-title').textContent = path;
      get('file-title').title = path;
      targets.clear();
      showDiff(diff, file, location);
      if (changed && comparing && peerData) renderPeer();
    }
    function showDiff(pane, file, location) {
      if (file.omitted) return empty(typeof file.omitted === 'string' ? '此文件已省略（' + file.omitted + '）。' : '此文件已省略，请在本地核对。', pane);
      if (file.binary) return empty('二进制文件不支持逐行预览。', pane);
      const lines = parseDiff(file.diff || '');
      if (!lines.length) return empty(file.diff || '此文件没有可预览的文本差异。', pane);
      const index = location ? lines.findIndex(line => location.sign === '+'
        ? line.type === 'add' && line.after === location.line
        : line.type === 'del' && line.before === location.line) : 0;
      showLines(pane, lines, file.path, Math.max(0, index));
    }
    // 一个很小的文件也可能包含数万行。限制实时节点数，定位旧批注时直达对应页。
    function showLines(pane, lines, path, index) {
      const size = 500, start = Math.floor(index / size) * size, end = Math.min(lines.length, start + size);
      const editable = pane === diff;
      if (editable) targets.clear();
      pane.replaceChildren();
      pane.scrollTop = 0;
      if (lines.length > size) {
        const nav = node('div', 'review-pages', '');
        const prev = node('button', '', '上一页'), next = node('button', '', '下一页');
        prev.disabled = !start;
        next.disabled = end === lines.length;
        prev.onclick = () => showLines(pane, lines, path, start - size);
        next.onclick = () => showLines(pane, lines, path, end);
        nav.append(prev, node('span', '', (start + 1) + '–' + end + ' / ' + lines.length), next);
        pane.appendChild(nav);
      }
      const code = node('div', 'review-code', '');
      for (const line of lines.slice(start, end)) {
        const sign = line.type === 'add' ? '+' : line.type === 'del' ? '-' : '';
        const el = node(sign && editable ? 'button' : 'div', 'review-line ' + line.type, '');
        if (line.type === 'hunk' || line.type === 'meta') el.textContent = line.text;
        else {
          el.append(node('span', 'review-num', line.before ?? ''), node('span', 'review-num', line.after ?? ''),
                    node('span', 'review-sign', sign), node('span', 'review-source', line.text));
        }
        if (sign && editable) {
          const number = line.after ?? line.before;
          const id = JSON.stringify([path, sign, number]);
          el.title = '点击批注 ' + sign + number;
          el.setAttribute('aria-pressed', String(draft.target?.id === id));
          el.classList.toggle('noted', !!draft.notes.get(id)?.text.trim());
          el.onclick = () => edit({id, path, sign, line: number});
          targets.set(id, el);
        }
        code.appendChild(el);
      }
      pane.appendChild(code);
    }
    function chooseFile(path) {
      showFile(path);
      if (draft.target && draft.target.path !== path) edit(null, false);
    }
    fileSelect.onchange = () => chooseFile(fileSelect.value);

    // 一次读入另一份工作树的差异。响应回来时按当前路径匹配，不沿用请求时的文件。
    function renderPeer() {
      const file = peerData.files.find(f => f.path === draft.path);
      if (file) showDiff(peerDiff, file);
      else empty(peerData.truncated ? '对比预览不完整，无法确认此文件的改动。' : '此成员未改动该文件。', peerDiff);
    }
    async function loadPeer() {
      const token = ++peerVersion;
      peerData = null;
      if (!comparing) return;
      const other = members.find(item => item.agent === peer.value);
      const base = member.workspace.base || job.base;
      const shared = base && base === (other.workspace.base || job.base);
      get('basis').textContent = '@' + member.agent + ' 可批注 · ' + (shared
        ? '两份当前差异均相对基线 ' + base.slice(0, 10) : '无法确认共同基线');
      if (!shared) return empty('请选择使用同一基线的成员。', peerDiff);
      if (!ready || !changes.length) return empty('暂无可对比的文件。', peerDiff);
      empty('正在读取对比方案…', peerDiff);
      try {
        const dir = root + '/workspaces/' + encodeURIComponent(other.agent);
        const r = await request(dir + '/diff' + query, {cache: 'no-store'});
        const data = await r.json();
        if (token !== peerVersion || !dialog.open || !sameRoom()) return;
        if (!r.ok || !Array.isArray(data.files)) throw new Error(data.error || '无法读取文件列表');
        peerData = data;
        renderPeer();
      } catch (e) {
        if (token === peerVersion && dialog.open) empty('对比失败，' + describe(e) + '。请刷新重试。', peerDiff);
      }
    }
    function peerOptions(previous) {
      const options = members.filter(item => item.agent !== member.agent);
      const selected = options.find(item => item.agent === peer.value) || previous || options[0];
      peer.replaceChildren();
      for (const item of options) {
        const option = node('option', '', item.name + ' · @' + item.agent);
        option.value = item.agent;
        option.title = item.workspace.branch;
        peer.appendChild(option);
      }
      peer.value = selected.agent;
    }
    compare.hidden = members.length < 2;
    compare.onclick = () => {
      comparing = !comparing;
      compare.setAttribute('aria-pressed', String(comparing));
      get('body').classList.toggle('comparing', comparing);
      get('basis').hidden = get('peer-panel').hidden = !comparing;
      if (comparing) peerOptions();
      return loadPeer();
    };
    peer.onchange = loadPeer;

    function render(data, dir) {
      changes = data.files;
      get('count').textContent = '变更文件  ' + changes.length;
      get('warning').hidden = !data.truncated;
      get('warning').textContent = '有变更未显示，无法导出完整补丁。请在工作树中核对。';
      if (!data.truncated && changes.length) {
        get('patch').href = dir + '/patch' + query;
        get('patch').setAttribute('aria-disabled', 'false');
      }
      for (const file of changes) {
        const button = node('button', 'review-entry', '');
        button.value = file.path;
        button.title = file.path;
        button.onclick = () => chooseFile(file.path);
        const state = file.status === 'A' ? '新增' : file.status === 'D' ? '删除' : '修改';
        const adds = '+' + file.additions, dels = '−' + file.deletions;
        const stats = file.binary ? '二进制' : file.omitted ? '已省略' : '';
        const flag = node('span', 'review-flag', file.status);
        flag.title = state;
        button.append(flag, node('span', 'review-name', file.path));
        if (stats) button.append(node('small', '', stats));
        else button.append(node('small', 'review-plus', adds), node('small', 'review-minus', dels));
        files.appendChild(button);
        const option = node('option', '', file.path + '   ' + (stats || adds + ' ' + dels));
        option.value = file.path;
        fileSelect.appendChild(option);
      }
      fileSelect.disabled = !changes.length;
      if (changes.length) showFile(changes.find(f => f.path === draft.path)?.path || changes[0].path, draft.target);
      else empty('工作树中暂无文件变更。');
      ready = true;
      count();
    }

    async function load() {
      const token = ++version;
      ready = false;
      const previous = member;
      member = members.find(item => item.agent === picker.value);
      if (comparing) {
        ++peerVersion;
        peerData = null;
        peerOptions(previous);
        get('basis').textContent = '正在刷新两份差异…';
        empty('等待文件列表…', peerDiff);
      }
      if (!drafts.has(member.agent)) drafts.set(member.agent, {notes: new Map()});
      draft = drafts.get(member.agent);
      const ws = member.workspace;
      get('branch').textContent = ws.branch || '工作树';
      get('branch').title = (ws.base || '') + '  ' + ws.path;
      get('copy').title = ws.path;
      get('path').hidden = get('warning').hidden = true;
      get('file-title').textContent = '文件差异';
      get('count').textContent = '变更文件';
      const dir = root + '/workspaces/' + encodeURIComponent(member.agent);
      get('patch').removeAttribute('href');
      get('patch').setAttribute('aria-disabled', 'true');
      files.replaceChildren();
      fileSelect.replaceChildren();
      fileSelect.disabled = true;
      changes = [];
      targets.clear();
      edit(draft.target, false);
      message(draft.notes.size ? '已保留批注，请核对刷新后的行号。' : '当前工作树与初始提交的差异，点击增删行添加批注。');
      empty('正在读取差异…');
      try {
        if (!sameRoom()) throw new Error('房间已切换，请重新打开审阅。');
        const r = await request(dir + '/diff' + query, {cache: 'no-store'});
        const data = await r.json();
        if (token !== version || !dialog.open) return;
        if (!r.ok || !Array.isArray(data.files)) throw new Error(data.error || '无法读取文件列表');
        render(data, dir);
        if (comparing) return loadPeer();
      } catch (e) {
        if (token !== version || !dialog.open) return;
        empty('读取变更失败，' + describe(e) + '。请刷新重试。');
        if (comparing) return loadPeer();
      }
    }
    get('refresh').onclick = picker.onchange = load;
    get('copy').onclick = async () => {
      const token = version, path = member.workspace.path;
      try {
        await navigator.clipboard.writeText(path);
        if (token === version) message('已复制工作树路径。');
      } catch {
        if (token !== version || !dialog.open) return;
        const input = get('path');
        input.hidden = false;
        input.value = path;
        input.focus();
        input.select();
        message('浏览器无法直接复制，请手动复制上方路径。');
      }
    };
    // 生成补丁时工作树可能已经变化。先核对响应，避免把 409 错误保存成补丁。
    const patch = get('patch');
    patch.onclick = async event => {
      event.preventDefault();
      if (!patch.href || !sameRoom() || downloading === version) return;
      const token = downloading = version;
      patch.setAttribute('aria-disabled', 'true');
      try {
        const response = await request(patch.href, {cache: 'no-store'});
        if (!response.ok) throw new Error((await response.json()).error || '请刷新工作树');
        const blob = await response.blob();
        if (version !== token || !dialog.open || !sameRoom()) return;
        const link = node('a', '', '');
        link.href = URL.createObjectURL(blob);
        link.download = ('job-' + job.id + '-' + member.agent).replace(/[^\w-]/g, '-') + '.patch';
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      } catch (e) {
        if (token === version && dialog.open) message('下载失败，' + describe(e), true);
      } finally {
        if (token === version) {
          downloading = 0;
          patch.setAttribute('aria-disabled', 'false');
        }
      }
    };

    function preview(on) {
      get('toolbar').hidden = get('body').hidden = get('compose').hidden = on;
      compare.hidden = on || members.length < 2;
      get('basis').hidden = on || !comparing;
      get('preview').hidden = !on;
      if (on) {
        get('path').hidden = true;
        get('recipient').textContent = '请 @' + member.agent + ' 修改 · ' + (member.workspace.branch || '工作树');
        get('feedback').textContent = summary();
        get('back').focus();
      } else get('request').focus();
    }
    get('request').onclick = () => { if (!get('request').disabled) preview(true); };
    get('back').onclick = () => preview(false);
    get('confirm').onclick = async () => {
      if (sending || get('preview').hidden || !ready || !dialog.open) return;
      const feedback = summary();
      if (!sameRoom() || feedback !== get('feedback').textContent || !feedback || Array.from(feedback).length > 2000) {
        preview(false);
        message('房间或批注已变化，请重新核对。', true);
        return;
      }
      sending = true;
      get('close').disabled = get('confirm').disabled = get('back').disabled = true;
      get('confirm').textContent = '发送中…';
      try {
        const r = await request(root + '/revise', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({channel_id: channel, agent: member.agent, feedback}),
        });
        const data = await r.json();
        if (!r.ok || !data.ok || !data.job?.id) throw new Error(data.error || '未收到确认，请检查作业进度');
        if (!sameRoom() || !dialog.open) return;
        drafts.delete(member.agent);
        close();
        document.dispatchEvent(new CustomEvent('job:started', {detail: {job: data.job}}));
      } catch (e) {
        if (!dialog.open) return;
        preview(false);
        message('批注已保留。' + describe(e) + '。请先检查作业进度。', true);
      } finally {
        sending = false;
        get('close').disabled = get('confirm').disabled = get('back').disabled = false;
        get('confirm').textContent = '确认发送';
      }
    };
    dialog.showModal();
    return load();
  }

  window.WorkspaceReview = {open};
})();
