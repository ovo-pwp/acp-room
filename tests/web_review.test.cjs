// node --test tests/web_review.test.cjs
// 只使用构造的补丁和路径，模拟 HTTP、剪贴板和原生 dialog。
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const script = new vm.Script(readFileSync(join(__dirname, '../web/review.js'), 'utf8'), {filename: 'review.js'});
const flush = () => new Promise(resolve => setImmediate(resolve));
const members = ['a', 'b'].map(agent => ({
  agent, name: agent.toUpperCase(), workspace: {path: '/mock/' + agent, branch: 'proposal-' + agent, base: 'deadbeef'},
}));
const job = {id: 'job 1', title: '测试作业', assignments: [...members, {agent: 'skip'}]};
const path = 'src/<demo>.js';
const file = {
  path, status: 'M', additions: 3, deletions: 2,
  diff: ['diff --git a/x b/x', '--- a/x', '+++ b/x', '@@ -8,2 +10,2 @@', ' context', '---before',
         '+++after', '\\ No newline at end of file', '@@ -20 +22,2 @@', '-zero', '+<b>one</b>', '+two', ''].join('\n'),
};
const extra = {path: 'lib/new.js', status: 'A', additions: 1, deletions: 0, diff: '@@ -0,0 +1 @@\n+new\n'};
const changes = {files: [file, extra], truncated: false};

function page(demo = false) {
  const document = new EventTarget(), calls = [], copied = [], events = [], downloads = [];
  class Element extends EventTarget {
    children = []; parts = {}; value = ''; attrs = {}; hidden = false;
    classList = {toggle: (key, on) => { this[key] = on; }};
    set textContent(value) { this.text = String(value); this.children = []; }
    get textContent() { return (this.text || '') + this.children.map(child => child.textContent).join(''); }
    set innerHTML(markup) {
      // 动态的文件内容、名称或错误不得传给 innerHTML。
      assert.equal(this.tag, 'dialog');
      for (const [tag, name, id] of markup.matchAll(/<(\w+)[^<>]*\bid="([^"]+)"[^>]*>/g)) {
        this.parts['#' + id] = Object.assign(new Element(), {tag: name, hidden: tag.includes(' hidden')});
      }
    }
    querySelector(key) { return this.parts[key]; }
    append(...elements) { elements.forEach(child => this.appendChild(child)); }
    appendChild(child) { this.children.push(child); child.parent = this; }
    remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
    replaceChildren(...children) { this.children = []; this.append(...children); }
    setAttribute(name, value) { this.attrs[name] = value; }
    removeAttribute(name) { delete this[name]; delete this.attrs[name]; }
    click() {
      if (this.hidden || this.disabled) return;
      if (this.tag === 'a' && !this.onclick) return downloads.push(this.download);
      return this.onclick({preventDefault() {}});
    }
    type(value) { this.value = value; this.oninput(); }
    choose(value) { this.value = value; return this.onchange(); }
    focus() { document.activeElement = this; }
    select() { this.selected = true; }
    scrollIntoView() { this.scrolled = true; }
    showModal() { this.open = true; }
    close() { this.open = false; this.dispatchEvent(new Event('close')); }
  }
  document.body = Object.assign(new Element(), {dataset: demo ? {demo: 'true'} : {}});
  document.createElement = tag => Object.assign(new Element(), {tag});
  const clipboard = {writeText: async text => { copied.push(text); }};
  const env = {
    document, CustomEvent, AbortSignal, navigator: {clipboard}, roomChannelId: () => env.channel, channel: 'work/1',
    URL: {createObjectURL: () => 'blob:test', revokeObjectURL() {}}, setTimeout: fn => fn(),
    fetch(url, options = {}) {
      return new Promise((resolve, reject) => calls.push({
        url, method: options.method || 'GET', body: options.body && JSON.parse(options.body), reject,
        reply: (data, status = 200) => resolve({ok: status < 400, status, json: async () => data, blob: async () => data}),
      }));
    },
  };
  document.addEventListener('job:started', event => events.push(event.detail.job.id));
  env.window = env;
  script.runInNewContext(env);
  const dialog = () => document.body.children[0];
  const get = name => dialog().querySelector('#review-' + name);
  const open = (who = 'a', task = job) => env.WorkspaceReview.open(task, who);
  const lines = type => get('diff').children.at(-1).children.filter(row => row.className === 'review-line ' + type);
  return {
    env, document, dialog, get, open, calls, events, copied, clipboard, lines, downloads,
    click: name => get(name).click(),
    async show(data = changes, who = 'a') {
      const opening = open(who);
      calls.at(-1).reply(data);
      await opening;
    },
  };
}

test('只加载指定成员，编码房间和作业，解析多段差异、原始标签及增删行号', async () => {
  const p = page();
  await p.show(changes, 'b');
  const root = '/api/jobs/job%201/workspaces/b/';
  assert.equal(p.calls[0].url, root + 'diff?channel_id=work%2F1');
  assert.equal(p.get('patch').href, root + 'patch?channel_id=work%2F1');
  assert.equal(p.get('agent').children.length, 2);
  assert.equal(p.get('branch').textContent, 'proposal-b');
  assert.equal(p.get('files').children.length, 2);
  assert.ok(p.get('files').textContent.includes(path));
  assert.deepEqual(p.lines('add').map(line => line.children[1].textContent), ['11', '22', '23']);
  assert.deepEqual(p.lines('del').map(line => line.children[0].textContent), ['9', '20']);
  assert.equal(p.lines('add')[0].children.at(-1).textContent, '++after');
  assert.equal(p.lines('add')[1].children.at(-1).textContent, '<b>one</b>');
  await p.click('copy');
  assert.deepEqual(p.copied, ['/mock/b']);
  assert.equal(p.calls.length, 1);
});

test('全局及跨文件逐行批注在确认前不提交，返回编辑、连续确认和成功通知均只作用于当前方案', async () => {
  const p = page();
  await p.show();
  p.get('note').type('整体意见');
  p.lines('del')[0].click();
  p.get('note').type('保留这项');
  p.lines('add')[1].click();
  p.get('note').type('改成纯文本');
  p.get('files').children[1].click();
  p.lines('add')[0].click();
  p.get('note').type('补充示例');
  p.click('request');
  const feedback = p.get('feedback').textContent;
  assert.match(feedback, /整体意见/);
  assert.ok(feedback.includes(path + ':9（删除） 保留这项'));
  assert.ok(feedback.includes(path + ':22（新增） 改成纯文本'));
  assert.ok(feedback.includes('lib/new.js:1（新增） 补充示例'));
  p.click('back');
  assert.equal(p.get('note').value, '补充示例');
  p.click('request');
  assert.equal(p.calls.length, 1);
  const sending = p.click('confirm');
  p.get('confirm').onclick();
  assert.equal(p.calls.length, 2);
  const call = p.calls.at(-1);
  assert.equal(call.method, 'POST');
  assert.equal(call.url, '/api/jobs/job%201/revise');
  assert.deepEqual(call.body, {channel_id: 'work/1', agent: 'a', feedback});
  call.reply({ok: true, job: {id: 'new-job'}});
  await sending;
  assert.equal(p.dialog(), undefined);
  assert.deepEqual(p.events, ['new-job']);
});

test('刷新和切换成员隔离草稿，迟到的差异或加载错误不能替换新方案', async () => {
  const p = page();
  await p.show();
  p.lines('del')[1].click();
  p.get('note').type('只发给甲');
  const old = p.click('refresh');
  const loading = p.get('agent').choose('b');
  p.calls[2].reply({files: [extra]});
  await loading;
  p.calls[1].reject(new Error('上一份差异已失效'));
  await old;
  assert.equal(p.get('note').value, '');
  assert.match(p.get('diff').textContent, /new/);
  p.get('note').type('只发给乙');
  const reload = p.get('agent').choose('a');
  p.calls[3].reply(changes);
  await reload;
  assert.equal(p.get('note').value, '只发给甲');
  p.click('request');
  assert.doesNotMatch(p.get('feedback').textContent, /只发给乙/);
  assert.equal(p.calls.every(call => call.method === 'GET'), true);
});

test('提交失败仍能编辑，关闭再打开保留批注，长度按合并文本计入文件名和行号', async () => {
  const p = page();
  await p.show();
  p.lines('add')[0].click();
  p.get('note').type('A'.repeat(2000));
  assert.equal(p.get('request').disabled, true);
  p.get('note').type('修正类型');
  p.click('request');
  const sending = p.click('confirm');
  p.calls.at(-1).reply({ok: false, error: '房间正忙'}, 409);
  await sending;
  assert.match(p.get('message').textContent, /房间正忙/);
  assert.equal(p.get('note').value, '修正类型');
  p.click('close');
  await p.show();
  assert.equal(p.get('note').value, '修正类型');
  p.click('clear');
  assert.equal(p.get('request').disabled, true);
  p.get('note').type('   ');
  assert.equal(p.get('request').disabled, true);
  assert.deepEqual(p.events, []);
  assert.equal(p.calls.filter(call => call.method === 'POST').length, 1);
});

test('省略和二进制文件不暴露差异，截断和加载错误禁用补丁，剪贴板不可用时可手动复制', async () => {
  const p = page();
  await p.show({files: [
    {...file, omitted: '文件过大'},
    {...extra, binary: true},
  ], truncated: true});
  assert.match(p.get('diff').textContent, /文件过大/);
  assert.equal(p.get('warning').hidden, false);
  assert.equal(p.get('patch').href, undefined);
  p.get('file-select').choose(extra.path);
  assert.match(p.get('diff').textContent, /二进制文件/);
  p.clipboard.writeText = async () => { throw new Error('剪贴板不可用'); };
  await p.click('copy');
  assert.equal(p.get('path').value, '/mock/a');
  assert.equal(p.get('path').selected, true);
  const loading = p.click('refresh');
  p.calls.at(-1).reply({error: '工作树已移动'}, 400);
  await loading;
  assert.match(p.get('diff').textContent, /工作树已移动/);
  assert.equal(p.get('patch').href, undefined);
  const reload = p.click('refresh');
  p.calls.at(-1).reply({files: []});
  await reload;
  assert.match(p.get('diff').textContent, /暂无文件变更/);
});

test('超长文件分批渲染，从批注跳到对应文件的正确页', async () => {
  const p = page();
  await p.show({files: [{...file, diff: '@@ -0,0 +1,900 @@\n' + '+内容\n'.repeat(900)}, extra]});
  assert.ok(p.lines('add').length < 900);
  p.get('diff').children[0].children.at(-1).click();
  p.lines('add').at(-1).click();
  p.get('note').type('最后一行');
  p.get('file-select').choose(extra.path);
  p.get('tabs').children.at(-1).click();
  assert.equal(p.get('file-select').value, path);
  assert.equal(p.lines('add').at(-1).scrolled, true);
  assert.equal(p.get('note').value, '最后一行');
  p.click('request');
  assert.match(p.get('feedback').textContent, /:900/);
});

test('下载补丁只保存本次工作树的成功响应，不将 HTTP 错误或其他成员的迟到响应存为文件', async () => {
  const p = page();
  await p.show();
  const failed = p.click('patch');
  p.click('patch');
  assert.equal(p.calls.length, 2);
  assert.equal(p.calls[1].url, '/api/jobs/job%201/workspaces/a/patch?channel_id=work%2F1');
  p.calls[1].reply({error: '工作树已移动'}, 409);
  await failed;
  assert.match(p.get('message').textContent, /工作树已移动/);
  assert.deepEqual(p.downloads, []);
  const old = p.click('patch');
  const load = p.get('agent').choose('b');
  p.calls.at(-1).reply(changes);
  await load;
  p.calls[2].reply('old');
  await old;
  assert.deepEqual(p.downloads, []);
  const current = p.click('patch');
  p.calls.at(-1).reply('current');
  await current;
  assert.deepEqual(p.downloads, ['job-job-1-b.patch']);
});

test('跨房时阻止确认，关闭审阅，迟到回包不会启动新房作业', async () => {
  const p = page();
  await p.show();
  p.get('note').type('请修改');
  p.click('request');
  p.env.channel = 'other';
  p.click('confirm');
  assert.equal(p.calls.length, 1);
  p.env.channel = 'work/1';
  p.click('request');
  const sending = p.click('confirm');
  p.env.channel = 'other';
  p.document.dispatchEvent(new CustomEvent('room:message', {detail: {type: 'state', channel_id: 'other'}}));
  p.calls.at(-1).reply({ok: true, job: {id: 'older'}});
  await sending;
  await flush();
  assert.equal(p.dialog(), undefined);
  assert.deepEqual(p.events, []);
});

test('仅一个有效工作树时隐藏对比，基线不一致时不误称同一基线', async () => {
  const p = page();
  const first = p.open('a', {...job, assignments: [members[0], {agent: 'skip'}]});
  p.calls[0].reply(changes);
  await first;
  assert.equal(p.get('compare').hidden, true);
  p.click('close');
  const second = p.open('a', {...job, assignments: [
    members[0], {...members[1], workspace: {path: '/mock/b', base: 'abcd'}},
  ]});
  p.calls[1].reply(changes);
  await second;
  await p.click('compare');
  assert.match(p.get('basis').textContent, /无法确认共同基线/);
  assert.equal(p.calls.length, 2);
});

test('对比按响应时选中的文件展示，另一侧独立分页且不可批注，确认只针对主方案', async () => {
  const p = page();
  await p.show();
  p.lines('add')[0].click();
  p.get('note').type('给主方案的意见');
  const loading = p.click('compare');
  assert.equal(p.get('peer').value, 'b');
  assert.match(p.get('basis').textContent, /deadbeef/);
  p.get('file-select').choose(extra.path);
  p.get('diff').scrollTop = 98;
  p.calls[1].reply({files: [{...extra, diff: '@@ -0,0 +1,700 @@\n' + '+对比方案\n'.repeat(700)}]});
  await loading;
  const peer = p.get('peer-diff');
  assert.match(peer.textContent, /对比方案/);
  assert.equal(peer.children.at(-1).children.at(-1).tag, 'div');
  assert.equal(peer.children.at(-1).children.at(-1).onclick, undefined);
  peer.children[0].children.at(-1).click();
  assert.equal(p.get('diff').scrollTop, 98);
  assert.match(p.get('diff').textContent, /new/);
  p.get('tabs').children.at(-1).click();
  assert.match(peer.textContent, /未改动/);
  assert.equal(p.get('note').value, '给主方案的意见');
  p.click('request');
  assert.equal(p.get('compare').hidden, true);
  assert.match(p.get('recipient').textContent, /@a/);
  assert.equal(p.calls.length, 2);
});

test('右栏切换、主方案切换、刷新、关闭对比交错时，早先的成功与错误都不能写入新视图', async () => {
  const p = page();
  const third = {agent: 'c', name: 'C', workspace: {path: '/mock/c', base: 'deadbeef'}};
  const opening = p.open('a', {...job, assignments: [...members, third]});
  p.calls[0].reply(changes);
  await opening;
  const peer = p.get('peer-diff');
  const b = p.click('compare');
  const c = p.get('peer').choose('c');
  p.calls[2].reply({files: [], truncated: true});
  await c;
  p.calls[1].reply(changes);
  await b;
  assert.match(peer.textContent, /无法确认/);
  const switching = p.get('agent').choose('c');
  assert.equal(p.get('peer').value, 'a');
  p.calls[3].reply(changes);
  await flush();
  assert.match(p.calls[4].url, /workspaces\/a\/diff/);
  const refreshing = p.click('refresh');
  p.calls[5].reply({files: [extra]});
  await flush();
  p.calls[6].reply({files: [extra]});
  await refreshing;
  p.calls[4].reject(new Error('旧请求'));
  await switching;
  assert.match(peer.textContent, /new/);
  const pending = p.get('peer').choose('b');
  p.click('compare');
  p.calls[7].reply(changes);
  await pending;
  assert.equal(p.get('peer-panel').hidden, true);
  assert.doesNotMatch(peer.textContent, /new/);
  assert.equal(p.get('agent').value, 'c');
  assert.equal(p.calls.every(call => call.method === 'GET'), true);
});
