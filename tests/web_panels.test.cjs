// node --test tests/web_panels.test.cjs
// 离线跑实际面板脚本。只替身 DOM 挂载点、网络和时钟，不依赖代理或浏览器。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const flush = () => new Promise(resolve => setImmediate(resolve));
const ok = data => ({ ok: true, json: async () => data });

function room() {
  const document = new EventTarget(), calls = [], timers = new Map(), observers = new Map();
  const hooks = {}, ids = new Map();
  class Element extends EventTarget {
    constructor(tag) {
      super();
      Object.assign(this, {tag, style: {}, dataset: {}, children: [], parts: {}, value: ''});
      const names = new Set();
      this.classList = {
        contains: n => names.has(n), add: n => names.add(n), remove: n => names.delete(n),
        toggle: (n, on) => on ? names.add(n) : names.delete(n),
      };
    }
    appendChild(child) {
      this.children.push(child);
      child.parentElement = child.parentNode = this;
      if (child.id) ids.set(child.id, child);
    }
    insertBefore(child) { this.appendChild(child); }
    click() { this.onclick?.(); this.dispatchEvent(new Event('click')); }
    focus() { document.activeElement = this; this.dispatchEvent(new Event('focus')); }
    select() {}
    scrollIntoView() {}
    contains(child) {
      return child === this || [...this.children, ...Object.values(this.parts)].some(c => c.contains(child));
    }
    set innerHTML(html) { this.html = html; this.children = []; }
    querySelectorAll(s) {
      if (s === '.rail-tab' || s === '.rail-pane') return Object.values(panes);
      return [...this.children, ...Object.values(this.parts)].flatMap(c =>
        [s === '.' + c.className || s === c.tag ? c : null, ...c.querySelectorAll(s)].filter(Boolean));
    }
    querySelector(s) {
      if (s.startsWith('input:focus')) return document.activeElement;
      if (s === '.p1-pick input') return this.querySelector('.p1-pick').querySelector('input');
      if (s.startsWith('[data-pane=')) return panes[s.split('"')[1]];
      // 以 innerHTML 写入的固定控件只需能按选择器取得同一对象。
      return this.querySelectorAll(s)[0] || (this.parts[s] ??= new Element(s));
    }
  }
  const panes = {};
  for (const key of ['cfg', 'skill', 'perf', 'slow']) {
    panes[key] = new Element('div');
    panes[key].dataset = { pane: key, tab: key };
  }
  const aside = new Element('aside'), body = new Element('body');
  body.appendChild(aside);
  for (const id of ['agents', 'rail-btn', 'log', 'p13-close', 'p13-refresh', 'p13-body']) {
    aside.appendChild(Object.assign(new Element('div'), {id}));
  }
  const byId = id => ids.get(id);
  Object.assign(document, {
    readyState: 'loading', body, head: new Element('head'), getElementById: byId,
    createElement: tag => new Element(tag), querySelectorAll: () => [],
    querySelector(s) {
      if (s.startsWith('#log span.tool')) return document.auditDemand;
      if (s.startsWith('#')) return byId(s.slice(1));
      return body.querySelectorAll(s)[0];
    },
  });
  const window = new EventTarget();
  const env = vm.createContext({
    window, document, Event, CustomEvent, AbortController, queueMicrotask, console,
    localStorage: { getItem: () => null, setItem() {} },
    MutationObserver: class {
      constructor(fn) { this.fn = fn; }
      observe(el) { observers.set(el, this.fn); }
      disconnect() {}
    },
    setTimeout(fn, ms) { const id = {}; timers.set(id, {fn, ms}); return id; },
    setInterval(fn, ms) { const id = {}; timers.set(id, {fn, ms, repeat: true}); return id; },
    clearInterval: id => timers.delete(id), clearTimeout: id => timers.delete(id),
    async fetch(url, opts) {
      calls.push(url);
      if (hooks[url]) return hooks[url](opts);
      return ok({agents: [], enabled: true, rows: []});
    },
  });
  for (const script of ['p0-poll', 'p1-config', 'p7-audit', 'p7-cards', 'p13-health',
                        'p16-perf', 'p18-latency', 'p17-shell']) {
    const file = path.join(__dirname, '..', 'web', script + '.js');
    vm.runInContext(fs.readFileSync(file, 'utf8'), env, {filename: file});
  }
  document.readyState = 'interactive';
  document.dispatchEvent(new Event('DOMContentLoaded'));
  return {
    window, document, calls, hooks, byId, observers,
    async tick(ms) {
      for (const [id, t] of [...timers]) {
        if (t.ms !== ms) continue;
        if (!t.repeat) timers.delete(id);
        t.fn();
      }
      await flush();
    },
    async hide(hidden) {
      document.hidden = hidden;
      document.dispatchEvent(new Event('visibilitychange'));
      await flush();
    },
    open: key => window.P17Shell.openPanel(key),
  };
}

test('抽屉关闭、页面隐藏时不发请求，打开时只读当前页', async () => {
  const {window, calls, open, tick, hide, byId} = room();
  await flush();
  for (let n = 1; n <= 12; n++) {
    await tick(5000);
    if (n % 6 === 0) await tick(30000);
  }
  assert.deepEqual(calls, []);
  open('perf');
  await flush();
  assert.deepEqual(calls.splice(0), ['/api/health', '/api/bench']);
  await hide(true);
  await tick(30000);
  assert.deepEqual(calls, []);
  await hide(false);
  assert.deepEqual(calls.splice(0), ['/api/health', '/api/bench']);
  byId('rail-btn').click();
  open('slow');
  await flush();
  assert.deepEqual(calls.splice(0), ['/api/perf?refresh=1']);
  byId('rail-btn').click();
  window.P18Latency.onState({running: false});
  await tick(30000);
  assert.deepEqual(calls, []);
});

test('算力页在等待健康数据时被关闭，不触发基准探测', async () => {
  const {hooks, open, calls, byId} = room();
  let finish;
  hooks['/api/health'] = () => new Promise(resolve => { finish = resolve; });
  open('perf');
  await flush();
  byId('rail-btn').click();
  finish(ok({agents: []}));
  await flush();
  assert.deepEqual(calls, ['/api/health']);
});

test('工具和审批可在活动栏收起时查询审计，空闲后停止并保留策略', async () => {
  const {window, document, hooks, calls, tick, hide, byId} = room();
  const url = '/api/audit?limit=20';
  hooks[url] = () => ok({enabled: true, rows: [
    {agent: 'a', title: 'tool', event: 'permission', decision: 'ask', rule: 'manual'},
  ]});
  document.auditDemand = true;
  await tick(5000);
  assert.equal(window.p7Audit.decision('a', 'tool'), 'ask');
  await hide(true);
  await tick(5000);
  document.auditDemand = false;
  await hide(false);
  await tick(5000);
  assert.deepEqual(calls.splice(0), [url]);
  assert.equal(window.p7Audit.permRule('a').rule, 'manual');
  byId('p7-aud-tab').click();
  await flush();
  assert.deepEqual(calls, [url]);
});

test('健康面板慢请求不重叠，超时后可重试，收起停刷', async () => {
  const {window, hooks, calls, tick, byId} = room();
  hooks['/api/health'] = ({signal}) => new Promise((_, reject) =>
    signal.addEventListener('abort', () => reject(new Error('timeout'))));
  window.P13.setCollapsed(false);
  await tick(5000);
  window.P13.refresh();
  await tick(15000);
  assert.deepEqual(calls, ['/api/health']);
  assert.match(byId('p13-body').html, /timeout/);
  delete hooks['/api/health'];
  await tick(5000);
  window.P13.setCollapsed(true);
  await tick(5000);
  assert.equal(calls.length, 2);
  assert.match(byId('p13-body').html, /总轮次/);
});

test('首次点模型会定位搜索框，输入期间不覆盖，提交错误显示 HTTP 状态', async () => {
  const {window, document, open, hooks, calls, tick} = room();
  hooks['/api/options'] = opts => opts.method === 'POST'
    ? {ok: false, status: 502, json: async () => { throw new Error('bad gateway'); }}
    : ok({a: { options: [{id: 'model', category: 'model', options: [{value: 'x'}]}] }});
  open('cfg');
  window.P1Config.openFor('a');
  await flush();
  await tick(0);
  const input = document.activeElement;
  assert.equal(input.tag, 'input');
  await tick(30000);
  assert.deepEqual(calls, ['/api/options']);
  input.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Enter' }));
  await flush();
  assert.equal(input.disabled, false);
  assert.match(input.parentElement.querySelector('.p1-info').textContent, /HTTP 502/);
});

test('配置缓存已存在时连续点两个模型，刷新后只聚焦最后一个', async () => {
  const {window, document, open, hooks, tick, byId} = room();
  const entry = { options: [{id: 'model', category: 'model', options: [{value: 'x'}]}] };
  hooks['/api/options'] = () => ok({a: entry, b: entry});
  open('cfg');
  await flush();
  byId('rail-btn').click();
  window.P1Config.openFor('a');
  window.P1Config.openFor('b');
  await flush();
  await tick(0);
  await tick(0);
  assert.equal(window.P17Shell.isVisible('cfg'), true);
  const blocks = document.querySelector('.p1-config').querySelectorAll('.p1-agent');
  assert.ok(blocks.find(b => b.dataset.aid === 'b').contains(document.activeElement));
});

test('工具卡只响应工具变更，不因正文、耗时或自身重绘循环刷新', async () => {
  const {byId, observers, tick} = room();
  const log = byId('log'), observe = observers.get(log);
  let count = 0;
  log.querySelectorAll = () => { count++; return []; };
  const target = s => ({matches: selector => selector === s});
  observe([{target: target('.tools'), addedNodes: [target('span.tool')]}]);
  await tick(60);
  observe(['.p7-cbody', '.txt', '.elapsed'].map(s => ({target: target(s), addedNodes: []})));
  await tick(60);
  assert.equal(count, 1);
  observe([{target: target('span.tool'), addedNodes: []}]);
  await tick(60);
  assert.equal(count, 2);
});
