// node --test tests/web_welcome.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const web = name => readFileSync(join(__dirname, '../web', name), 'utf8');
const html = web('index.html');

function page({demo = false, initial = null, mode = 'chat'} = {}) {
  const document = new EventTarget(), observers = new Map(), elements = new Map();
  class Element extends EventTarget {
    children = []; textContent = ''; value = ''; dataset = {}; attributes = {};
    classList = { toggle: (name, on) => { this[name] = on; } };
    get childElementCount() { return this.children.length; }
    append(...parts) { for (const part of parts) this.textContent += part.textContent ?? part; }
    appendChild(child) { this.children.push(child); }
    replaceChildren(...items) { this.children = items; }
    setAttribute(name, value) { this.attributes[name] = value; }
    getAttribute(name) { return this.attributes[name]; }
    click() { this.dispatchEvent(new Event('click')); }
    focus() { document.activeElement = this; }
  }
  for (const [tag, id] of html.matchAll(/<[^<>]*\bid="([^"]+)"[^>]*>/g)) {
    elements.set(id, Object.assign(new Element(), {hidden: tag.includes(' hidden')}));
  }
  const get = id => elements.get(id);
  for (const id of ['p12-disc', 'p14-body', 'p14-toggle', 'p14-preset']) elements.set(id, new Element());
  get('p14-body').hidden = true;
  get('p14-toggle').addEventListener('click', () => { get('p14-body').hidden = !get('p14-body').hidden; });
  Object.assign(document, {
    readyState: 'loading', body: {dataset: demo ? {demo: 'true'} : {}},
    getElementById: get, createElement: () => new Element(),
  });
  const env = vm.createContext({
    document, Event, queueMicrotask, P12: {mode: () => mode},
    MutationObserver: class {
      constructor(fn) { this.fn = fn; }
      observe(el) { observers.set(el, this.fn); }
    },
  });
  env.window = env;
  env.state = initial;
  for (const script of ['p11-mention.js', 'welcome.js']) vm.runInContext(web(script), env, {filename: script});
  document.dispatchEvent(new Event('DOMContentLoaded'));
  const notify = id => observers.get(get(id))();
  return {
    get, document, input: get('input'), welcome: get('welcome'), examples: () => get('welcome-examples').children,
    switchMode(next) { mode = next; notify('p12-disc'); },
    log(...items) { get('log').replaceChildren(...items); notify('log'); },
    roster(agents) { env.state.agents = agents; notify('agents'); },
    async snapshot(agents) {
      // app.js 先派发事件，后接受快照。
      const detail = {type: 'state', agents};
      document.dispatchEvent(new CustomEvent('room:message', {detail}));
      env.state = detail;
      await Promise.resolve();
    },
  };
}

test('离线演示明示模板和真实房间入口，示例只填入，可切换并保护手写草稿', () => {
  const p = page({demo: true, initial: {agents: [{id: 'plan'}, {id: 'review'}]}});
  assert.equal(p.welcome.hidden, false);
  assert.match(p.get('welcome-hint').textContent, /离线模板/);
  assert.equal(p.get('welcome-real').hidden, false);
  assert.match(html, /启动真实房间\.cmd/);
  assert.match(html, /bash quickstart\.sh --real/);
  let sends = 0, changes = 0;
  p.get('send').addEventListener('click', () => sends++);
  p.input.addEventListener('input', () => changes++);
  p.examples()[0].click();
  assert.match(p.input.value, /^@plan /);
  assert.equal(p.document.activeElement, p.input);
  p.examples()[1].click();
  assert.match(p.input.value, /^@review /);
  p.input.value = '保留我的草稿';
  p.input.dispatchEvent(new Event('input'));
  p.examples()[0].click();
  assert.equal(p.input.value, '保留我的草稿');
  assert.match(p.get('welcome-tip').textContent, /草稿/);
  assert.equal(changes, 3);
  assert.equal(sends, 0);
});

test('讨论模式的示例面向全体，切换模式不改动输入框', () => {
  const p = page({demo: true, initial: {agents: []}, mode: 'discuss'});
  assert.match(p.get('welcome-title').textContent, /讨论/);
  assert.ok(p.examples().length >= 2);
  assert.ok(p.examples().every(b => !b.textContent.includes('@')));
  p.examples()[0].click();
  const topic = p.input.value;
  assert.match(topic, /？$/);
  p.switchMode('chat');
  assert.match(p.examples()[0].textContent, /^@plan /);
  assert.equal(p.input.value, topic);
});

test('发送成功后直接清空 value，再次进入空房不残留草稿提醒', () => {
  const p = page({initial: {agents: [{id: 'bot'}]}});
  p.input.value = '已点名的草稿';
  p.examples()[0].click();
  assert.match(p.get('welcome-tip').textContent, /草稿/);
  p.input.value = '';
  p.log({className: 'turn human'});
  p.log();
  assert.doesNotMatch(p.get('welcome-tip').textContent, /草稿/);
  p.examples()[0].click();
  assert.match(p.input.value, /^@bot /);
});

test('空房间等到快照后才引导添加，移动端展开表单，增删成员刷新示例', async () => {
  const p = page();
  assert.equal(p.welcome.hidden, true);
  await p.snapshot([]);
  assert.equal(p.get('welcome-add').hidden, false);
  assert.match(p.get('welcome-hint').textContent, /测试连接/);
  assert.equal(p.examples().length, 0);
  const members = p.get('members-toggle');
  members.offsetWidth = 60;
  p.get('welcome-add').click();
  p.get('welcome-add').click();
  assert.equal(p.get('p14-body').hidden, false);
  assert.equal(p.document.activeElement, p.get('p14-preset'));
  assert.equal(members.getAttribute('aria-expanded'), 'true');
  members.click();
  assert.equal(members.getAttribute('aria-expanded'), 'false');
  p.roster([{id: 'plan'}, {id: 'review', connection: '在线'}]);
  assert.equal(p.get('welcome-real').hidden, true);
  assert.equal(p.get('welcome-add').hidden, true);
  assert.match(p.examples()[0].textContent, /^@review /);
  p.roster([]);
  assert.equal(p.get('welcome-add').hidden, false);
  assert.equal(p.examples().length, 0);
});

test('消息、流式回复或审批占用消息流时收起，清空后按当前名册和模式恢复', async () => {
  const p = page({initial: {agents: [{id: 'old'}]}});
  p.log({className: 'turn'});
  assert.equal(p.welcome.hidden, true);
  p.switchMode('discuss');
  await p.snapshot([{id: 'new'}]);
  assert.equal(p.welcome.hidden, true);
  p.log();
  assert.equal(p.welcome.hidden, false);
  assert.match(p.get('welcome-title').textContent, /讨论/);
  p.log({className: 'p9-approval'});
  assert.equal(p.welcome.hidden, true);
  p.log();
  p.switchMode('chat');
  assert.match(p.examples()[0].textContent, /^@new /);
});
