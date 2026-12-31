// node --test tests/web_team.test.cjs
// 执行真实弹窗脚本，HTTP 完全由测试接管，不探测或启动本机的客户端。
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const script = new vm.Script(readFileSync(join(__dirname, '../web/team.js'), 'utf8'), {filename: 'team.js'});
const ok = value => ({ok: true, json: async () => value});
const codex = {id: 'codex', name: 'Codex', cmd: ['npx', '-y', 'codex-acp'], installed: true, via_npx: true};
const gemini = {id: 'gemini', name: 'Gemini CLI', cmd: ['gemini', '--acp'], installed: true};

function page(settings = {}) {
  const document = new EventTarget(), events = [], requests = [], posts = [];
  class Element extends EventTarget {
    children = []; fields = {}; dataset = {}; value = ''; textContent = '';
    classList = {toggle: (name, on) => { this[name] = on; }};
    set innerHTML(html) {
      this.html = html;
      for (const [tag] of html.matchAll(/<[^<>]+>/g)) {
        const part = new Element();
        part.disabled = tag.includes(' disabled');
        part.hidden = tag.includes(' hidden');
        for (const [, attr, name] of tag.matchAll(/\b(id|class)="([^"]+)"/g)) {
          this.fields[(attr === 'id' ? '#' : '.') + name] = part;
        }
      }
    }
    querySelector(sel) { return this.fields[sel]; }
    setAttribute(name, value) { this[name] = value; }
    append(...children) { children.forEach(child => this.appendChild(child)); }
    appendChild(child) { child.parent = this; this.children.push(child); }
    replaceChildren(...children) { this.children = children; }
    remove() { this.parent.children = this.parent.children.filter(c => c !== this); }
    click() { if (!this.disabled && !this.hidden) return this.onclick(); }
    focus() { document.activeElement = this; }
    scrollIntoView() { this.scrolled = true; }
    showModal() { this.open = true; }
    close() { this.open = false; this.dispatchEvent(new Event('close')); }
  }
  document.body = new Element();
  document.createElement = () => new Element();
  document.addEventListener('team:ready', e => events.push([...e.detail.ids]));
  const presets = {agents: [gemini, codex], channel_id: 'work', existing: [], cwd: '/tmp/project',
                   can_set_cwd: true, ...settings};
  const api = {
    channel: 'work',
    read: () => ok(presets),
    write: body => ok({ok: true, results: body.agents.map(a => ({id: a.id, ok: true}))}),
  };
  const env = {document, CustomEvent, roomChannelId: () => api.channel, fetch: async (url, options) => {
    requests.push(url);
    if (url === '/api/team/presets') return api.read();
    assert.equal(url, '/api/team');
    assert.equal(options.method, 'POST');
    const body = JSON.parse(options.body);
    posts.push(body);
    return api.write(body);
  }};
  env.window = env;
  script.runInNewContext(env);
  const dialog = () => document.body.children[0];
  const get = name => dialog().querySelector('#team-' + name);
  const rows = () => get('list').children;
  return {
    api, document, events, requests, posts, dialog, get, rows,
    field: (idx, name) => rows()[idx].querySelector('.team-' + name),
    select: (index = 0) => get('common').children[index].click(),
    submit: () => get('submit').click(), open: env.TeamSetup.open,
  };
}

test('离线演示不加载真实预设，正常打开和取消只读取一次，不启动客户端', async () => {
  const p = page();
  p.document.body.dataset.demo = 'true';
  await p.open();
  assert.deepEqual(p.requests, []);
  delete p.document.body.dataset.demo;
  await p.open();
  p.open();
  assert.match(p.dialog().html, /npx 可能联网下载/);
  assert.equal(p.get('submit').disabled, true);
  p.select();
  p.select(1);
  p.get('cancel').click();
  assert.equal(p.dialog(), undefined);
  assert.deepEqual(p.requests, ['/api/team/presets']);
  assert.deepEqual(p.events, []);
});

test('同一客户端可加多份，避开既有 ID，命令数组与手填路径原样提交，等待期间防止二次点击', async () => {
  const p = page({existing: ['codex', 'codex-2']});
  await p.open();
  p.select();
  p.select();
  p.field(0, 'name').value = '规划';
  p.get('custom').click();
  const command = '"C:/My Apps/cli.exe" acp';
  p.field(2, 'command').value = command;
  p.get('cwd').value = 'C:/My Projects/demo';
  let reply;
  p.api.write = () => new Promise(resolve => { reply = resolve; });
  const sending = p.submit();
  p.get('submit').onclick();
  assert.equal(p.rows()[0].dataset.state, 'testing');
  assert.equal(p.get('controls').disabled, true);
  assert.deepEqual(p.posts, [{
    channel_id: 'work', cwd: 'C:/My Projects/demo', agents: [
      {id: 'codex-3', name: '规划', cmd: codex.cmd},
      {id: 'codex-4', name: 'Codex 4', cmd: codex.cmd},
      {id: 'agent', name: '自定义助手', cmd: command},
    ],
  }]);
  reply(ok({ok: true, results: ['agent', 'codex-4', 'codex-3'].map(id => ({id, ok: true}))}));
  await sending;
  assert.deepEqual(p.events, [['codex-3', 'codex-4', 'agent']]);
  assert.equal(p.dialog(), undefined);
});

test('部分成功后保留逐项错误，仅重试未加入的成员，成功后交给作业页', async () => {
  const p = page();
  await p.open();
  p.select();
  p.select(1);
  p.get('cwd').value = '/workspace';
  p.api.write = () => ok({ok: true, cwd: '/workspace', results: [
    {id: 'codex', ok: true}, {id: 'gemini', ok: false, error: '<无法连接>'},
  ]});
  await p.submit();
  assert.equal(p.get('cwd').readOnly, true);
  assert.equal(p.rows()[0].dataset.state, 'done');
  assert.equal(p.field(1, 'result').textContent, '<无法连接>');
  assert.deepEqual(p.events, []);
  p.field(1, 'command').value = 'gemini --acp --debug';
  p.api.write = () => ok({ok: true, results: [{id: 'gemini', ok: true}]});
  await p.submit();
  assert.deepEqual(p.posts[1], {channel_id: 'work', agents: [
    {id: 'gemini', name: 'Gemini CLI', cmd: 'gemini --acp --debug'},
  ]});
  assert.deepEqual(p.events, [['codex', 'gemini']]);
});

test('缺失的结果不算成功，允许只带成功成员去作业，锁定的工作目录不提交', async () => {
  const p = page({can_set_cwd: false});
  await p.open();
  p.get('cwd').value = '/other';
  p.select();
  p.select(1);
  p.api.write = () => ok({ok: true, results: [{id: 'gemini', ok: true}]});
  await p.submit();
  assert.equal('cwd' in p.posts[0], false);
  assert.equal(p.rows()[0].dataset.state, 'error');
  p.get('continue').click();
  assert.deepEqual(p.events, [['gemini']]);
});

test('批量上限、冲突 ID、空命令、相对目录与跨房提交在本地拦下', async () => {
  const p = page();
  await p.open();
  for (let i = 0; i < 9; i++) p.select();
  assert.equal(p.rows().length, 8);
  p.field(0, 'remove').click();
  assert.equal(p.get('custom').disabled, false);
  p.get('custom').click();
  await p.submit();
  assert.equal(p.document.activeElement, p.field(7, 'command'));
  p.field(7, 'command').value = 'my-cli acp';
  for (const id of ['all', 'human', 'system', 'room', 'arbiter', 'codex-2', '@oops']) {
    p.field(7, 'id').value = id;
    await p.submit();
    assert.equal(p.document.activeElement, p.field(7, 'id'));
  }
  p.field(7, 'id').value = 'bot';
  p.get('cwd').value = '../relative';
  await p.submit();
  assert.equal(p.document.activeElement, p.get('cwd'));
  p.get('cwd').value = '/workspace';
  p.api.channel = 'other';
  await p.submit();
  assert.match(p.get('status').textContent, /切换/);
  assert.deepEqual(p.posts, []);
});

test('加载失败可以重试，提交时断线不自动重发', async () => {
  const p = page();
  const read = p.api.read;
  p.api.read = () => { throw new Error('断线'); };
  await p.open();
  assert.match(p.get('loading').textContent, /断线/);
  p.api.read = read;
  await p.get('reload').click();
  p.select();
  p.api.write = () => { throw new Error('没有确认'); };
  await p.submit();
  assert.equal(p.posts.length, 1);
  assert.equal('cwd' in p.posts[0], false);
  assert.equal(p.get('submit').disabled, false);
  assert.match(p.field(0, 'result').textContent, /没有确认/);
  assert.deepEqual(p.events, []);
});

test('全部失败时保留 HTTP 400 返回的每个客户端的具体错误', async () => {
  const p = page();
  await p.open();
  p.select();
  p.select(1);
  p.api.write = () => ({ok: false, status: 400, json: async () => ({
    ok: false, error: '都没通过', results: [
      {id: 'codex', ok: false, error: '认证错误'},
      {id: 'gemini', ok: false, error: '命令不存在'},
    ],
  })});
  await p.submit();
  assert.equal(p.get('status').textContent, '都没通过');
  assert.equal(p.field(0, 'result').textContent, '认证错误');
  assert.equal(p.field(1, 'result').textContent, '命令不存在');
  assert.deepEqual(p.events, []);
});

test('后台连接可回到同一个弹窗，切换房间后的迟到结果不会打开作业', async () => {
  const p = page();
  await p.open();
  p.select();
  const original = p.dialog();
  let resolve;
  p.api.write = () => new Promise(done => { resolve = done; });
  const request = p.submit();
  p.get('cancel').click();
  assert.equal(original.open, false);
  await p.open();
  assert.equal(p.dialog(), original);
  assert.equal(original.open, true);
  assert.deepEqual(p.requests, ['/api/team/presets', '/api/team']);
  p.api.channel = 'another';
  resolve(ok({ok: true, results: [{id: 'codex', ok: true}]}));
  await request;
  assert.match(p.get('status').textContent, /切换/);
  p.get('continue').click();
  assert.deepEqual(p.events, []);
});
