// node --test tests/web_permission.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const tick = () => new Promise(resolve => setImmediate(resolve));

function page() {
  const requests = [], timers = new Set(), cards = new Map();
  const document = new EventTarget();
  const log = { appendChild(card) { cards.set(card.id, card); } };
  const env = vm.createContext({
    document, AbortController,
    setTimeout(fn) { timers.add(fn); return fn; }, clearTimeout(fn) { timers.delete(fn); },
    fetch(url, opts) {
      return new Promise((resolve, reject) => {
        opts.signal?.addEventListener('abort', () => reject(new Error('超时')));
        requests.push({
          url, body: JSON.parse(opts.body), reject,
          reply(data, status = 200) { resolve({ ok: status === 200, status, json: async () => data }); },
        });
      });
    },
    p7Audit: { permRule: () => ({rule: '同一 agent 的旧规则'}) },
  });
  env.window = env;
  Object.assign(document, {
    head: { appendChild() {} },
    getElementById: id => id === 'log' ? log : cards.get(id),
    querySelectorAll: () => [...cards.values()],
    createElement: () => ({
      set innerHTML(markup) {
        const buttons = Array.from(markup.matchAll(/data-opt="([^"]*)"/g), ([, opt]) =>
          Object.assign(new EventTarget(), {dataset: {opt}, click() { this.dispatchEvent(new Event('click')); }}));
        const parts = {}, classes = new Set(['p9-approval']);
        this.firstElementChild = {
          id: markup.match(/id="([^"]*)"/)[1], buttons, innerHTML: markup,
          classList: { add: name => classes.add(name), contains: name => classes.has(name) },
          querySelectorAll: () => buttons,
          querySelector: key => (parts[key] ??= {}),
        };
      },
    }),
  });
  const script = join(__dirname, '..', 'web', 'p9-inline.js');
  vm.runInContext(readFileSync(script, 'utf8'), env, { filename: script });
  function mount(id, props = {}) {
    env.p9Inline({
      id, agent: 'bot', tool: '使用工具', why: '本次操作需人工确认',
      options: [{kind: 'allow_once', optionId: 'reject-looking-id'}, {kind: 'reject_once', optionId: '2'}],
      ...props,
    });
    return cards.get('p9-' + id);
  }
  return { mount, document, requests, timers };
}

test('审批理由绑定本次请求，等待确认时所有选项防重，按 kind 识别拒绝', async () => {
  const {mount, document, requests, timers} = page();
  const card = mount('a');
  document.dispatchEvent(new Event('p7:audit'));
  assert.equal(card.querySelector('.p9-rule').textContent, '本次操作需人工确认');
  assert.equal(mount('a'), card);
  const [yes, no] = card.buttons;
  no.click();
  yes.click();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/api/permission');
  assert.deepEqual(requests[0].body, {id: 'a', optionId: '2'});
  assert.ok(yes.disabled && no.disabled);
  assert.doesNotMatch(card.innerHTML, /已批准|已拒绝/);
  requests[0].reply({ok: true});
  await tick();
  assert.match(card.innerHTML, /已拒绝/);
  assert.equal(timers.size, 0);
  yes.click();
  assert.equal(requests.length, 1);
});

test('失效请求结束等待，不误报结果；其他卡片独立处理', async () => {
  const {mount, requests} = page();
  const first = mount('a'), second = mount('b', {why: ''});
  assert.equal(second.querySelector('.p9-rule').textContent, '同一 agent 的旧规则');
  first.buttons[0].click();
  second.buttons[0].click();
  requests[1].reply({ok: true});
  requests[0].reply({ok: false});
  await tick();
  assert.match(first.innerHTML, /已失效/);
  assert.doesNotMatch(first.innerHTML, /已批准|已拒绝/);
  assert.match(second.innerHTML, /已批准/);
  first.buttons[1].click();
  assert.equal(requests.length, 2);
});

test('断网、HTTP 错误、无效响应与超时仅允许手动重试，兜底拒绝可提交', async () => {
  const {mount, requests, timers} = page();
  const card = mount('a', {options: []});
  const cancel = card.buttons[0];
  for (const fail of [q => q.reject(new Error('offline')), q => q.reply({ok: true}, 503),
                       q => q.reply({ok: 'true'}), () => [...timers][0]()]) {
    cancel.click();
    assert.equal(requests.length, 1);
    fail(requests.shift());
    await tick();
    assert.equal(requests.length, 0);
    assert.equal(cancel.disabled, false);
    assert.match(card.querySelector('.p9-status').textContent, /重试/);
    assert.doesNotMatch(card.innerHTML, /已批准|已拒绝/);
  }
  cancel.click();
  assert.deepEqual(requests[0].body, {id: 'a', optionId: '__cancel__'});
  requests[0].reply({ok: true});
  await tick();
  assert.match(card.innerHTML, /已拒绝/);
});
