// 批量接入真实客户端。打开弹窗只读取预设，唯一的写入口是「测试并加入」。
(() => {
  'use strict';

  const LIMIT = 8;
  const reserved = ['human', 'room', 'system', 'arbiter', 'all'];
  const common = ['codex', 'claude', 'gemini'];
  let active;

  function element(tag, className, text) {
    const el = document.createElement(tag);
    el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  function nextId(base, taken) {
    if (!taken.has(base)) return [base, ''];
    for (let n = 2; ; n++) {
      const suffix = '-' + n;
      const id = base.slice(0, 32 - suffix.length) + suffix;
      if (!taken.has(id)) return [id, ' ' + n];
    }
  }

  function open() {
    if (document.body.dataset.demo === 'true') return;
    if (active) {
      if (!active.open) active.showModal();
      return;
    }
    const dialog = active = document.createElement('dialog');
    dialog.id = 'team-dialog';
    dialog.setAttribute('aria-labelledby', 'team-title');
    dialog.innerHTML = `
      <div class="team-head">
        <h2 id="team-title">批量加入 Agent</h2>
        <button id="team-close" type="button" aria-label="关闭">×</button>
      </div>
      <div class="team-scroll">
        <div id="team-loading" role="status">正在读取可选客户端…</div>
        <button id="team-reload" type="button" hidden>重新读取</button>
        <fieldset id="team-controls" hidden>
          <div class="team-dir">
            <label for="team-cwd">工作目录</label>
            <span id="team-cwd-help"></span>
          </div>
          <input id="team-cwd" aria-describedby="team-cwd-help" autocomplete="off" spellcheck="false" placeholder="项目的绝对路径">
          <div class="team-caption">
            <b>选择客户端</b>
            <button id="team-custom" type="button">自定义命令</button>
          </div>
          <div class="team-presets" id="team-common"></div>
          <details id="team-more">
            <summary>更多客户端</summary>
            <div class="team-presets" id="team-others"></div>
          </details>
          <p class="team-note">同一客户端可重复点选。请先登录，npx 可能联网下载适配器。</p>
          <p class="team-note" id="team-warning" hidden>提交时会在本机执行命令，成功后写入 config.json。请勿填写密钥。</p>
          <div id="team-list"></div>
        </fieldset>
      </div>
      <div class="team-bottom">
        <div id="team-status" role="status"></div>
        <div class="team-actions">
          <button type="button" id="team-cancel">取消</button>
          <button type="button" id="team-continue" hidden>去布置作业</button>
          <button type="button" id="team-submit" class="primary" disabled>测试并加入</button>
        </div>
      </div>`;
    document.body.appendChild(dialog);
    const part = key => dialog.querySelector('#team-' + key);
    const cwd = part('cwd'), controls = part('controls'), submit = part('submit');
    const rows = [], cards = [];
    const pending = () => rows.filter(row => !row.done);
    const joined = () => rows.filter(row => row.done).map(row => row.id.value);
    let settings, taken, sending = false;

    function release() {
      if (dialog.open || sending) return;
      dialog.remove();
      if (active === dialog) active = null;
    }
    function close() {
      dialog.close();
      release();
    }
    part('close').onclick = part('cancel').onclick = close;
    dialog.addEventListener('close', release);

    function status(text, error = false) {
      part('status').textContent = text;
      part('status').className = error ? 'team-error' : '';
    }

    function sameRoom() {
      const current = window.roomChannelId?.();
      if (!current || current === settings.channel_id) return true;
      status('房间已切换，请关闭后重新打开。', true);
      return false;
    }

    function finish() {
      const ids = joined();
      if (!ids.length || !sameRoom() || sending || !dialog.open) return;
      close();
      document.dispatchEvent(new CustomEvent('team:ready', {detail: {ids}}));
    }
    part('continue').onclick = finish;

    function update() {
      const remaining = pending().length, done = joined().length;
      controls.disabled = sending;
      submit.disabled = sending || !remaining;
      submit.hidden = !!done && !remaining;
      submit.textContent = sending ? '连接中…' : '测试并加入' + (remaining ? '（' + remaining + '）' : '');
      part('continue').hidden = !done || sending;
      part('warning').hidden = !remaining;
      part('cancel').textContent = sending ? '转到后台' : done ? '关闭' : '取消';
      part('custom').disabled = remaining >= LIMIT;
      for (const {button, badge, preset} of cards) {
        const count = rows.filter(row => row.preset === preset).length;
        badge.textContent = count ? String(count) : '';
        button.disabled = remaining >= LIMIT;
        button.classList.toggle('selected', count > 0);
      }
      status(sending ? '正在测试 ' + remaining + ' 个连接，关闭窗口后仍会继续。'
        : done ? '已加入 ' + done + ' 位' + (remaining ? '，还有 ' + remaining + ' 位待处理。' : '。')
        : remaining ? '待加入 ' + remaining + ' / ' + LIMIT + ' 位' : '每批最多加入 ' + LIMIT + ' 位');
    }

    function mark(row, state, message) {
      row.box.dataset.state = state;
      row.note.textContent = message;
    }

    function add(preset) {
      if (sending || pending().length >= LIMIT) return;
      const used = new Set([...taken, ...rows.map(row => row.id.value.trim().toLowerCase())]);
      const [id, suffix] = nextId(preset?.id || 'agent', used);
      const box = element('div', 'team-item');
      box.innerHTML = `
        <div class="team-fields">
          <label>名称<input class="team-name" maxlength="40" autocomplete="off"></label>
          <label>点名 ID<input class="team-id" maxlength="32" autocapitalize="none" spellcheck="false" autocomplete="off"></label>
          <button type="button" class="team-remove" title="移除此成员">移除</button>
        </div>
        <label>ACP 启动命令<textarea class="team-command" rows="2" spellcheck="false"
          autocapitalize="none" autocomplete="off" placeholder="粘贴一行启动命令，如 kimi acp"></textarea></label>
        <div class="team-result"></div>`;
      const field = name => box.querySelector('.team-' + name);
      const command = preset?.cmd.map(arg => /\s/.test(arg) ? '"' + arg + '"' : arg).join(' ') || '';
      const row = {box, preset, command, name: field('name'), id: field('id'),
                   cmd: field('command'), note: field('result')};
      row.name.value = (preset?.name || '自定义助手') + suffix;
      row.id.value = id;
      row.cmd.value = command;
      field('remove').onclick = () => {
        if (sending || row.done) return;
        rows.splice(rows.indexOf(row), 1);
        box.remove();
        update();
      };
      rows.push(row);
      part('list').appendChild(box);
      update();
      if (!preset) row.cmd.focus();
    }
    part('custom').onclick = () => add();

    function card(preset, target) {
      const button = element('button', 'team-preset');
      button.type = 'button';
      button.dataset.id = preset.id;
      button.title = preset.cmd.join(' ');
      button.setAttribute('aria-label', '添加 ' + preset.name);
      const badge = element('span', 'team-badge');
      const hint = preset.via_npx ? '通过 npx 启动'
                                  : (preset.installed ? '已找到命令' : '未找到命令');
      button.append(element('b', '', preset.name), badge, element('small', '', hint));
      button.onclick = () => add(preset);
      cards.push({button, badge, preset});
      target.appendChild(button);
    }

    function payload() {
      const body = {channel_id: settings.channel_id, agents: []};
      if (!cwd.readOnly && cwd.value.trim() !== settings.cwd) {
        const path = cwd.value.trim();
        if (!/^(\/|[A-Za-z]:[\\/]|\\\\)/.test(path)) {
          status('请填写项目的绝对路径。', true);
          cwd.focus();
          return;
        }
        body.cwd = path;
      }
      const used = new Set(taken);
      for (const row of pending()) {
        const id = row.id.value.trim().toLowerCase();
        const name = row.name.value.trim(), cmd = row.cmd.value.trim();
        let invalid, message;
        if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id)) {
          invalid = row.id;
          message = 'ID 须以字母或数字开头，可包含小写字母、数字、下划线或短横线。';
        } else if (used.has(id)) {
          invalid = row.id;
          message = '这个 ID 已被占用，请换一个。';
        } else if (!cmd || /[\r\n]/.test(cmd)) {
          invalid = row.cmd;
          message = '请填写一行 ACP 启动命令。';
        }
        if (invalid) {
          mark(row, 'error', message);
          status('请检查标出的成员。', true);
          invalid.focus();
          return;
        }
        used.add(id);
        row.id.value = id;
        // 未修改的预设原样传递 argv，避免重新解析路径和引号。
        body.agents.push({id, name: name || id, cmd: cmd === row.command ? row.preset.cmd : cmd});
      }
      return body;
    }

    async function submitTeam() {
      if (sending || !pending().length || !sameRoom()) return;
      const body = payload();
      if (!body) return;
      sending = true;
      update();
      const submitted = pending();
      submitted.forEach(row => mark(row, 'testing', '正在测试连接…'));
      let error = '';
      try {
        const response = await fetch('/api/team', {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
        });
        const data = await response.json();
        if (!Array.isArray(data.results)) {
          throw new Error(data.error || (response.ok ? '未收到逐项结果' : 'HTTP ' + response.status));
        }
        // 全部失败也会返回逐项结果（HTTP 400），保留每个客户端各自的失败原因。
        if (!response.ok) error = data.error || 'HTTP ' + response.status;
        const results = new Map(data.results.map(result => [result.id, result]));
        for (const row of submitted) {
          const result = results.get(row.id.value);
          if (!response.ok || result?.ok !== true) {
            mark(row, 'error', result?.error || data.error || '没有收到此成员的连接结果。');
            continue;
          }
          taken.add(row.id.value);
          row.done = true;
          mark(row, 'done', '✓ ' + (row.name.value.trim() || row.id.value) + ' · @' + row.id.value + ' 已加入');
          row.box.replaceChildren(row.note);
        }
        if (joined().length) {
          cwd.readOnly = true;
          cwd.value = data.cwd || cwd.value;
          part('cwd-help').textContent = '成员共用这个工作目录。';
          await window.__renderAgents?.();
        }
      } catch (e) {
        error = e.message || '未收到服务器确认。';
        for (const row of submitted) if (!row.done) mark(row, 'error', error);
      } finally {
        sending = false;
        update();
        release();
      }
      if (!dialog.open || !sameRoom()) return;
      if (!pending().length) finish();
      else {
        status(error || '已加入 ' + joined().length + ' 位。请检查失败项，再次提交只测试未加入的成员。', true);
        pending()[0].box.scrollIntoView({block: 'nearest'});
      }
    }
    submit.onclick = submitTeam;

    async function load() {
      part('reload').hidden = true;
      part('loading').textContent = '正在读取可选客户端…';
      try {
        const response = await fetch('/api/team/presets', {cache: 'no-store'});
        const data = await response.json();
        if (!dialog.open) return;
        if (!response.ok || !Array.isArray(data.agents) || !Array.isArray(data.existing) ||
            typeof data.channel_id !== 'string' || typeof data.cwd !== 'string') {
          throw new Error(data.error || '无法获取当前房间的预设。');
        }
        settings = data;
        taken = new Set([...reserved, ...data.existing.map(id => id.toLowerCase())]);
        cwd.value = data.cwd;
        cwd.readOnly = !data.can_set_cwd;
        part('cwd-help').textContent = cwd.readOnly ? '本房间成员共用，暂不可改。'
          : '请填项目绝对路径，加入后所有成员共用。';
        const featured = common.map(id => data.agents.find(p => p.id === id)).filter(Boolean);
        for (const preset of data.agents) {
          if (featured.length < 3 && !featured.includes(preset)) featured.push(preset);
        }
        for (const preset of featured) card(preset, part('common'));
        for (const preset of data.agents) if (!featured.includes(preset)) card(preset, part('others'));
        part('more').hidden = featured.length === data.agents.length;
        part('loading').hidden = true;
        controls.hidden = false;
        update();
      } catch (e) {
        part('loading').textContent = '读取失败，' + e.message;
        part('reload').hidden = false;
      }
    }
    part('reload').onclick = load;
    dialog.showModal();
    return load();
  }

  window.TeamSetup = {open};
})();
