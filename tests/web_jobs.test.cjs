// node --test tests/web_jobs.test.cjs
// 读取真实页面挂载点和作业脚本。房间事件、网络和响应顺序全部由测试控制。
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const web = file => readFileSync(join(__dirname, '../web', file), 'utf8');
const script = new vm.Script(web('jobs.js'), {filename: 'jobs.js'});
const html = web('index.html');
const flush = () => new Promise(resolve => setImmediate(resolve));
const agent = (id, fields = {}) => ({id, name: id.toUpperCase(), connection: '在线', cwd: '/project', ...fields});
const snapshot = (fields = {}) => ({
  type: 'state', channel_id: 'work', channels: [{id: 'work', name: '协作测试'}],
  agents: ['a', 'b', 'c'].map(id => agent(id)), cwd: '/project', running: false, ...fields,
});
const job = (fields = {}) => ({
  id: 'job-1', title: '检查发布包', mode: 'parallel', cwd: '/project', status: 'partial',
  assignments: [
    {agent: 'b', name: 'B', task: '检查脚本', status: 'completed', tools: 2, ms: 1200, result: '<b>原始输出</b>'},
    {agent: 'a', name: 'A', task: '补齐文档', status: 'failed', tools: 0, error: '缺少示例'},
  ], ...fields,
});

function page(initial = snapshot(), demo = false) {
  const document = new EventTarget(), elements = new Map(), requests = [];
  class Element {
    children = []; attributes = {}; value = ''; open = false; hidden = false;
    classList = {toggle: (key, on) => { this[key] = on; }};
    constructor(tag) { this.tag = tag; }
    set textContent(value) { this.text = value; this.children = []; }
    get textContent() { return (this.text || '') + this.children.map(child => child.textContent).join(''); }
    append(...nodes) { this.children.push(...nodes); }
    appendChild(node) { this.append(node); }
    replaceChildren(...nodes) { this.children = nodes; }
    setAttribute(name, value) { this.attributes[name] = value; }
    getAttribute(name) { return this.attributes[name]; }
    querySelector(selector) {
      if (selector === '.job-scroll') return this.scroll ??= new Element('div');
      return this.children.find(n => n.tag === selector || '.' + n.className === selector)
        || this.children.map(n => n.querySelector(selector)).find(Boolean);
    }
    focus() { document.activeElement = this; }
    click() { if (!this.disabled && !this.hidden) return this.onclick(); }
    typeText(value) { this.value = value; this.oninput(); }
    choose(on) { this.checked = on; this.onchange(); }
    showModal() { this.open = true; }
    close() { this.open = false; }
  }
  for (const [markup, tag, key] of html.matchAll(/<(\w+)[^<>]*\bid="job-([^"]+)"[^>]*>/g)) {
    elements.set('job-' + key, Object.assign(new Element(tag), {hidden: markup.includes(' hidden')}));
  }
  Object.assign(document, {
    body: {dataset: demo ? {demo: 'true'} : {}}, getElementById: id => elements.get(id),
    createElement: tag => new Element(tag),
    createTextNode: text => Object.assign(new Element('#text'), {textContent: text}),
  });
  const env = {
    document, state: initial, CustomEvent, Event,
    TeamSetup: {calls: 0, open() { this.calls++; }},
    fetch(url, options = {}) {
      return new Promise((resolve, reject) => requests.push({
        url, body: options.body && JSON.parse(options.body), method: options.method || 'GET', reject,
        reply(data, status = 200) { resolve({ok: status < 400, status, json: async () => data}); },
      }));
    },
  };
  env.window = env;
  script.runInNewContext(env);
  const get = id => elements.get('job-' + id);
  const click = id => get(id).click();
  const rows = () => get('list').children.map(box => {
    const header = box.querySelector('.job-row-head');
    const buttons = header.children.filter(el => el.tag === 'button');
    return {
      id: header.querySelector('label').textContent.match(/@([a-z0-9_-]+)/)[1],
      check: box.querySelector('input'), task: box.querySelector('textarea'),
      up: buttons[0], down: buttons[1], connection: box.querySelector('.job-connection'),
    };
  });
  const emit = (name, detail) => document.dispatchEvent(new CustomEvent(name, {detail}));
  return {
    env, get, click, rows, requests, emit, row: id => rows().find(row => row.id === id),
    state(fields) {
      const current = snapshot(fields);
      emit('room:message', current);
      env.state = current;
    },
  };
}

test('上下移动及勾选后按当前顺序自动分工，提交仅含所选成员，连续两次点击只发一份', async () => {
  const p = page();
  p.click('new');
  assert.equal(p.get('start').disabled, true);
  const templates = p.rows().map(row => row.task.value);
  assert.ok(templates.every(Boolean));
  p.row('b').up.click();
  assert.deepEqual(p.rows().map(row => row.id), ['b', 'a', 'c']);
  assert.deepEqual(p.rows().map(row => row.task.value), templates);
  p.row('a').down.click();
  p.row('c').check.choose(false);
  assert.equal(p.row('c').task.disabled, true);
  p.get('title').typeText('  写好项目介绍  ');
  const expected = p.rows().filter(r => r.check.checked).map(r => ({agent: r.id, task: r.task.value}));
  assert.deepEqual(expected.map(a => a.agent), ['b', 'a']);
  assert.notEqual(expected[0].task, expected[1].task);
  p.click('start');
  p.get('start').onclick();
  assert.equal(p.get('form').inert, true);
  assert.equal(p.requests.length, 1);
  const req = p.requests[0];
  assert.equal(req.url, '/api/jobs');
  assert.equal(req.method, 'POST');
  assert.deepEqual(req.body, {
    title: '写好项目介绍', mode: 'relay', channel_id: 'work', cwd: '/project', assignments: expected,
  });
  p.state({job: job()});
  req.reply({ok: true, job: job({status: 'running'})});
  await flush();
  assert.equal(p.get('dialog').open, false);
  assert.equal(p.get('detail').textContent, '查看结果');
});

test('切换模式、重新排序和取消后再打开保留手写分工，自动建议随模式更新', () => {
  const p = page();
  p.click('new');
  p.get('title').typeText('我的目标');
  const initial = p.row('a').task.value;
  p.row('b').task.typeText('只验证 Windows 的安装步骤');
  p.click('parallel');
  assert.notEqual(p.row('a').task.value, initial);
  p.row('b').down.click();
  p.row('c').check.choose(false);
  p.click('cancel');
  p.click('new');
  assert.equal(p.get('title').value, '我的目标');
  assert.deepEqual(p.rows().map(row => row.id), ['a', 'c', 'b']);
  assert.equal(p.row('c').check.checked, false);
  assert.equal(p.get('parallel').getAttribute('aria-pressed'), 'true');
  const prior = p.row('a').task.value;
  p.click('relay');
  assert.equal(p.row('b').task.value, '只验证 Windows 的安装步骤');
  assert.notEqual(p.row('a').task.value, prior);
  p.click('template');
  assert.notEqual(p.row('b').task.value, '只验证 Windows 的安装步骤');
  assert.equal(p.requests.length, 0);
});

test('HTTP 拒绝和断线不会丢失目标或分工，也不会自动重发', async () => {
  for (const network of [false, true]) {
    const p = page();
    p.click('new');
    p.get('title').typeText('修复安装问题');
    p.row('b').task.typeText('只改安装脚本');
    p.click('start');
    if (network) p.requests[0].reject(new Error('连接中断'));
    else p.requests[0].reply({ok: false, error: '房间占用'}, 409);
    await flush();
    assert.equal(p.get('dialog').open, true);
    assert.equal(p.get('form').inert, false);
    assert.equal(p.get('title').value, '修复安装问题');
    assert.equal(p.row('b').task.value, '只改安装脚本');
    assert.match(p.get('message').textContent, /房间占用|连接中断/);
    assert.equal(p.get('start').disabled, false);
    assert.equal(p.requests.length, 1);
  }
});

test('失联、离开或目录不同的已选成员阻止提交，取消勾选后可继续', () => {
  const p = page();
  p.click('new');
  p.get('title').typeText('检查配置');
  for (const members of [[agent('a', {connection: '未连接'})], [], [agent('a', {cwd: '/other'})]]) {
    p.state({agents: [...members, agent('b'), agent('c')]});
    assert.equal(p.get('start').disabled, true);
    p.click('start');
  }
  assert.match(p.row('a').connection.textContent, /目录不同/);
  p.row('a').check.choose(false);
  assert.equal(p.get('start').disabled, false);
  p.row('b').task.typeText('   ');
  assert.equal(p.get('start').disabled, true);
  assert.equal(p.requests.length, 0);
});

test('工作目录在编辑中变化后，旧目录下填写的分工不能直接执行', () => {
  const p = page();
  p.click('new');
  p.get('title').typeText('更新文档');
  p.state({cwd: '/new', agents: ['a', 'b', 'c'].map(id => agent(id, {cwd: '/new'}))});
  assert.ok(!p.get('dialog').open || p.get('start').disabled);
  assert.equal(p.requests.length, 0);
});

test('报告显示结果原文、失败原因与耗时，下载地址限定本房与作业，复用分工不直接提交', async () => {
  const report = job({id: 'a&b'});
  const p = page(snapshot({channel_id: 'r/1', job: report}));
  p.click('detail');
  assert.equal(p.requests[0].url, '/api/jobs?channel_id=r%2F1');
  p.requests[0].reply({job: report});
  await flush();
  const output = p.get('output');
  assert.equal(output.querySelector('pre').textContent, '<b>原始输出</b>');
  assert.match(output.textContent, /缺少示例/);
  assert.match(output.textContent, /1\.2 秒/);
  assert.equal(p.get('export').href, '/api/jobs/report.md?channel_id=r%2F1&job_id=a%26b');
  p.click('repeat');
  assert.equal(p.get('title').value, report.title);
  assert.deepEqual(p.rows().filter(row => row.check.checked).map(row => row.id), ['b', 'a']);
  assert.equal(p.row('b').task.value, '检查脚本');
  assert.equal(p.get('parallel').getAttribute('aria-pressed'), 'true');
  assert.equal(p.requests.length, 1);
});

test('进度变化重新读取报告，旧请求的迟到错误不能覆盖新报告', async () => {
  const p = page(snapshot({job: job({status: 'running'}), running: true}));
  p.click('detail');
  p.state({job: job({reason: '有一位失败'})});
  assert.equal(p.requests.length, 2);
  p.requests[1].reply({job: job({reason: '有一位失败'})});
  await flush();
  p.requests[0].reject(new Error('过时请求'));
  await flush();
  assert.equal(p.get('message').textContent, '有一位失败');
  assert.equal(p.get('export').hidden, false);
  p.state({job: null});
  assert.equal(p.get('dialog').open, false);
});

test('服务端已换成另一份报告时，不显示或导出错位的内容', async () => {
  const p = page(snapshot({job: job()}));
  p.get('progress').children[0].click();
  p.requests[0].reply({job: job({id: 'another', title: '不属于当前请求'})});
  await flush();
  assert.equal(p.get('output').textContent, '');
  assert.equal(p.get('repeat').hidden, true);
  assert.equal(p.get('export').hidden, true);
  assert.match(p.get('message').textContent, /重新打开/);
});

test('换房关闭旧表单、清除旧草稿和进度，迟到的提交确认不带回上一间的作业', async () => {
  const p = page(snapshot({job: job()}));
  p.click('new');
  p.get('title').typeText('上一间的目标');
  p.click('cancel');
  p.click('new');
  p.click('start');
  p.state({channel_id: 'other', agents: [agent('d')]});
  assert.equal(p.get('dialog').open, false);
  p.requests[0].reply({ok: true, job: job({id: 'old'})});
  await flush();
  assert.equal(p.get('detail').hidden, true);
  assert.equal(p.get('progress').hidden, true);
  p.click('new');
  assert.equal(p.get('title').value, '');
  assert.deepEqual(p.rows().map(r => r.id), ['d']);
  assert.equal(p.requests.length, 1);
});

test('切房后打开新报告，旧房的提交结果不能关闭弹窗或改写消息', async () => {
  for (const accepted of [true, false]) {
    const p = page();
    p.click('new');
    p.get('title').typeText('旧房目标');
    p.click('start');
    const current = job({id: 'new', reason: '新房报告'});
    p.state({channel_id: 'another', job: current});
    p.click('detail');
    p.requests[1].reply({job: current});
    await flush();
    if (accepted) p.requests[0].reply({ok: true, job: job({id: 'old'})});
    else p.requests[0].reject(new Error('旧房已关闭'));
    await flush();
    assert.equal(p.get('dialog').open, true);
    assert.equal(p.get('message').textContent, '新房报告');
  }
});

test('空房先添加成员，批量完成按最新名册打开分工，审批出现时让出页面', () => {
  const p = page(snapshot({agents: []}));
  p.env.JobBoard.open();
  assert.equal(p.env.TeamSetup.calls, 1);
  p.env.state = snapshot({agents: [agent('a'), agent('b'), agent('c', {connection: '未连接'})]});
  p.emit('team:ready', {ids: ['a', 'b']});
  assert.equal(p.get('dialog').open, true);
  assert.deepEqual(p.rows().filter(r => r.check.checked).map(r => r.id), ['a', 'b']);
  assert.equal(p.get('start').disabled, true);
  p.get('title').typeText('等审批');
  p.emit('room:message', {type: 'permission'});
  assert.equal(p.get('dialog').open, false);
  p.click('new');
  assert.equal(p.get('title').value, '等审批');
  assert.deepEqual(p.requests, []);
});

test('批量加入优先选择本批次成员，最多自动选择八位，手动超额不能下发', () => {
  const members = Array.from({length: 10}, (_, i) => agent('bot' + i));
  const p = page(snapshot({agents: members}));
  p.emit('team:ready', {ids: ['bot9', 'bot8']});
  assert.deepEqual(p.rows().filter(r => r.check.checked).map(r => r.id),
    ['bot9', 'bot8', 'bot0', 'bot1', 'bot2', 'bot3', 'bot4', 'bot5']);
  p.get('title').typeText('第一次协作');
  assert.equal(p.get('start').disabled, false);
  p.row('bot6').check.choose(true);
  assert.equal(p.get('start').disabled, true);
  assert.match(p.get('message').textContent, /8/);
  p.click('start');
  assert.deepEqual(p.requests, []);
});

test('离线演示不挂载真实作业，不响应成员加入事件', () => {
  const p = page(snapshot(), true);
  p.emit('team:ready', {ids: ['a']});
  p.state({job: job()});
  assert.equal(p.get('bar').hidden, true);
  assert.equal(p.get('dialog').open, false);
  assert.equal(p.env.JobBoard, undefined);
  assert.deepEqual(p.requests, []);
});

test('同题多方案锁定 Git 基线、至少两位成员，提交一致任务', async () => {
  const p = page();
  p.click('new');
  p.get('title').typeText('实现统一格式的导出');
  p.row('a').task.typeText('我为顺序交接保留的分工');
  p.click('race');
  assert.equal(p.requests[0].url,'/api/workspace?channel_id=work');
  assert.ok(p.get('isolate').checked && p.get('isolate').disabled);
  assert.ok(p.get('start').disabled);
  p.requests[0].reply({available:true,cwd:'/project',head:'a'.repeat(40),branch:'main',dirty:true,channel_id:'work'});
  await flush();
  assert.match(p.get('repo').textContent,/未提交/);
  assert.equal(p.get('start').disabled,false);
  p.row('b').check.choose(false);
  p.row('c').check.choose(false);
  assert.ok(p.get('start').disabled);
  p.row('b').check.choose(true);
  p.click('start');
  const body = p.requests[1].body;
  assert.equal(body.isolated,true);
  assert.equal(body.base,'a'.repeat(40));
  assert.equal(body.assignments[0].task,body.assignments[1].task);
  p.requests[1].reply({error:'基线已变化'},409);
  await flush();
  assert.match(p.get('message').textContent,/基线已变化/);
  p.click('relay');
  assert.equal(p.row('a').task.value,'我为顺序交接保留的分工');
});

test('可选隔离检查失败或过期不会误用共享目录', async () => {
  const p = page();
  p.click('new');
  p.get('title').typeText('并行验证');
  p.click('parallel');
  p.get('isolate').choose(true);
  p.click('refresh');
  p.requests[1].reply({available:false,reason:'没有可用仓库'});
  p.requests[0].reply({available:true,cwd:'/project',head:'a'.repeat(40),channel_id:'work'});
  await flush();
  assert.ok(p.get('start').disabled);
  assert.match(p.get('repo').textContent,/没有可用仓库/);
  p.get('isolate').choose(false);
  assert.equal(p.get('start').disabled,false);
  p.click('start');
  assert.equal('isolated' in p.requests[2].body,false);
  assert.equal('base' in p.requests[2].body,false);
});
