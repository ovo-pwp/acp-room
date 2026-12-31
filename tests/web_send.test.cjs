// node --test tests/web_send.test.cjs
// 在独立上下文中按网页顺序载入脚本，所有文件、网络和计时器事件均由测试控制。
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const tick = () => new Promise(resolve => setImmediate(resolve));

function page() {
  const byId = new Map();
  class Element {
    constructor(id = '') {
      this.id = id;
      this.style = {};
      this.value = '';
      this.children = [];
      this.events = {};
      this.classList = { add() {}, remove() {}, contains() { return false; } };
    }
    set id(id) { this._id = id; if (id) byId.set(id, this); }
    get id() { return this._id; }
    set innerHTML(html) {
      this.children = [];
      for (const [, id] of html.matchAll(/id="([^"]+)"/g)) new Element(id);
    }
    appendChild(child) { this.children.push(child); child.parentNode = this; }
    insertBefore(child) { this.appendChild(child); }
    querySelector() { return null; }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    emit(name, props = {}) {
      const ev = {
        target: this, preventDefault() { this.defaultPrevented = true; },
        stopImmediatePropagation() { this.stopped = true; }, ...props
      };
      for (const fn of this.events[name] || []) {
        fn.call(this, ev);
        if (ev.stopped) break;
      }
      if (!ev.stopped && name === 'click') this.onclick?.();
      return ev;
    }
    click() { if (!this.disabled) this.emit('click'); }
  }
  const get = id => byId.get(id);
  const footer = new Element();
  const aside = new Element();
  const row = new Element();
  footer.appendChild(row);
  for (const id of ['agents', 'log', 'status', 'stop', 'auto', 'rounds', 'input', 'send']) {
    row.appendChild(new Element(id));
  }
  const input = get('input');
  get('auto').checked = true;
  get('rounds').value = '2';
  const document = {
    head: new Element(), body: new Element(), readyState: 'complete',
    createElement: () => new Element(), getElementById: get, querySelectorAll: () => [],
    querySelector: q => ({ 'main footer': footer, 'footer .row': row, aside }[q] || get(q.slice(1))),
  };

  const readers = [], requests = [], frames = [];
  class WebSocket {
    static OPEN = 1;
    readyState = 1;
    send(payload) { frames.push(JSON.parse(payload)); }
  }
  const env = vm.createContext({
    document, WebSocket, location: { host: 'test.invalid', protocol: 'http:' },
    setTimeout() {}, clearTimeout() {}, setInterval() {}, clearInterval() {},
    MutationObserver: class { observe() {} },
    FileReader: class { readAsDataURL(file) { this.result = file.name; readers.push(this); } },
    fetch(url, options) {
      if (url === '/api/agent-presets') return Promise.resolve({ json: async () => [] });
      return new Promise((resolve, reject) => requests.push({
        url, body: JSON.parse(options.body), reject,
        reply(json, status = 200) { resolve({ ok: status < 400, status, json: async () => json }); }
      }));
    }
  });
  env.window = env;
  for (const name of ['app.js', 'p11-mention.js', 'p12-mode.js', 'p14-agents-media.js']) {
    vm.runInContext(readFileSync(join(__dirname, '..', 'web', name), 'utf8'), env, { filename: name });
  }
  vm.runInContext("state = { agents: [{ id: 'bot', name: '小蓝' }, { id: 'bob' }] }; order = ['bot','bob'];", env);
  get('send').onclick = () => env.send();
  const paste = () => input.emit('paste', { clipboardData: { items: [{
    kind: 'file', type: 'image/png', getAsFile: () => ({ type: 'image/png', name: 'pic.png', size: 1 })
  }] } });
  async function upload(id) {
    paste();
    readers.shift().onload();
    await tick();
    const req = requests.pop();
    assert.equal(req.url, '/api/upload');
    req.reply({ ok: true, id, name: 'pic.png', url: '/image/' + id });
    await tick();
  }
  const enter = props => input.emit('keydown', { key: 'Enter', ...props });
  return { env, input, get, enter, paste, readers, upload, requests, frames, click: () => get('send').click() };
}

test('点名读取当前名册，点击和回车只发送一次，输入法、长按与换行不发', () => {
  const p = page();
  assert.equal(p.env.state, undefined);
  assert.equal(p.env.P11.resolve('bo'), null);
  assert.equal(p.env.P11.parse('@bot @all').speakers, null);
  assert.equal(p.env.P11.parse('note@bot.test').speakers, null);
  p.input.value = '@小蓝 @bot 你好';
  for (const props of [{ isComposing: true }, { keyCode: 229 }, { shiftKey: true }, { repeat: true }]) {
    p.enter(props);
  }
  assert.equal(p.frames.length, 0);
  p.enter();
  p.input.value = '@bob 到你了';
  p.click();
  assert.deepEqual(p.frames.map(m => m.speakers), [['bot'], ['bob']]);
  assert.equal(p.requests.length, 0);
  assert.equal(p.input.value, '');
});

test('断线时保留普通消息', () => {
  const p = page();
  vm.runInContext('ws.readyState = 3', p.env);
  p.input.value = '等重连';
  p.click();
  assert.equal(p.frames.length, 0);
  assert.equal(p.input.value, '等重连');
});

test('讨论回车走讨论接口，失败保留草稿，成功保留后续编辑，跨模式不重复发送', async () => {
  const p = page();
  p.env.P12.setMode('discuss');
  p.input.value = '@bot 讨论一下';
  p.enter();
  p.click();
  p.env.P12.setMode('chat');
  p.click();
  assert.equal(p.frames.length, 0);
  assert.equal(p.requests.length, 1);
  assert.equal(p.requests[0].url, '/api/discuss');
  assert.deepEqual(p.requests[0].body.speakers, ['bot']);
  p.requests.shift().reply({ ok: false, error: '忙' }, 409);
  await tick();
  assert.equal(p.input.value, '@bot 讨论一下');
  p.env.P12.setMode('discuss');
  p.click();
  p.input.value = '新问题';
  p.requests.shift().reply({ ok: true });
  await tick();
  assert.equal(p.input.value, '新问题');
});

test('读取或上传中不发纯文本，带图讨论不切模式，切到说话后保留点名和附件', async () => {
  const p = page();
  p.input.value = '@bot 看图';
  p.paste();
  p.enter();
  p.readers[0].onload();
  await tick();
  p.click();
  assert.equal(p.frames.length, 0);
  p.requests.shift().reply({ ok: true, id: 'img' });
  await tick();
  p.env.P12.setMode('discuss');
  p.enter();
  assert.equal(p.env.P12.mode(), 'discuss');
  assert.match(p.get('status').textContent, /不支持图片/);
  assert.equal(p.requests.length, 0);
  assert.equal(p.input.value, '@bot 看图');
  p.env.P12.setMode('chat');
  p.click();
  p.enter();
  assert.equal(p.requests.length, 1);
  const req = p.requests.shift();
  assert.equal(req.url, '/api/say');
  assert.deepEqual(req.body.speakers, ['bot']);
  assert.equal(req.body.images[0].id, 'img');
  req.reply({ ok: true, notice: '已记录' });
  await tick();
  assert.equal(p.input.value, '');
  assert.equal(p.env.P14Media.hasAttachments(), false);
  assert.match(p.get('p14-toast').textContent, /已记录/);
});

test('图片消息遇到 HTTP、业务或网络错误不清草稿、不自动重试', async () => {
  const p = page();
  await p.upload('img');
  p.input.value = '图片说明';
  for (const fail of [r => r.reply({ ok: true }, 500), r => r.reply({ ok: false }), r => r.reject(Error('断线'))]) {
    p.click();
    const req = p.requests.shift();
    assert.equal(req.body.images[0].id, 'img');
    fail(req);
    await tick();
    assert.equal(p.input.value, '图片说明');
    assert.equal(p.env.P14Media.hasAttachments(), true);
    assert.equal(p.requests.length, 0);
  }
});

test('图片消息发送期间输入新文字、上传新图片，成功后只清除已发送的附件', async () => {
  const p = page();
  await p.upload('first');
  p.input.value = '第一张';
  p.click();
  p.input.value = '第二张';
  await p.upload('next');
  p.requests.shift().reply({ ok: true });
  await tick();
  assert.equal(p.input.value, '第二张');
  p.click();
  assert.deepEqual(p.requests[0].body.images.map(x => x.id), ['next']);
});

test('读取失败和上传失败后保留文件，用户手动重试前不发送残缺消息', async () => {
  const p = page();
  p.input.value = '看图';
  p.paste();
  p.readers.shift().onerror();
  await tick();
  const retry = () => p.get('p14-tray').children[0].children[0].click();
  p.click();
  assert.equal(p.requests.length, 0);
  assert.equal(p.frames.length, 0);
  assert.equal(p.input.value, '看图');
  retry();
  p.readers.shift().onload();
  await tick();
  p.requests.shift().reply({ ok: false, error: '保存失败' }, 400);
  await tick();
  p.enter();
  assert.equal(p.frames.length, 0);
  assert.equal(p.requests.length, 0);
  retry();
  p.readers.shift().onload();
  await tick();
  p.requests.shift().reply({ ok: true, id: 'retry' });
  await tick();
  p.enter();
  assert.equal(p.requests[0].body.images[0].id, 'retry');
});

test('并发上传按选择顺序发送，移除后迟到的响应不恢复图片', async () => {
  const p = page();
  p.input.value = '多张图';
  for (let i = 0; i < 3; i++) p.paste();
  for (const reader of p.readers) reader.onload();
  await tick();
  const [first, removed, last] = p.requests.splice(0);
  p.get('p14-tray').children[1].children[1].click();
  last.reply({ ok: true, id: 'last' });
  removed.reply({ ok: true, id: 'removed' });
  first.reply({ ok: true, id: 'first' });
  await tick();
  p.click();
  assert.deepEqual(p.requests[0].body.images.map(x => x.id), ['first', 'last']);
});

test('独立讨论面板的请求尚未确认时，主发送按钮不重复提交', () => {
  const p = page();
  p.env.P2 = { isSending: () => true };
  p.input.value = '还在提交的议题';
  p.click();
  p.env.P12.setMode('discuss');
  p.enter();
  assert.equal(p.frames.length, 0);
  assert.equal(p.requests.length, 0);
  assert.equal(p.input.value, '还在提交的议题');
});
