// node --test tests/web_stream.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const app = new vm.Script(readFileSync(join(__dirname, '../web/app.js'), 'utf8'), { filename: 'app.js' });

function page() {
  const sockets = [], sent = [], frames = [], timeouts = [], timers = new Set(), events = [];
  class WebSocket {
    static OPEN = 1;
    readyState = 1;
    constructor(url) { this.url = url; sockets.push(this); }
    send(data) { sent.push(JSON.parse(data)); }
    receive(msg) { this.onmessage({ data: JSON.stringify(msg) }); }
  }
  class Element extends EventTarget {
    children = []; parts = {}; style = { setProperty() {} }; dataset = {};
    html = ''; writes = 0; scrollHeight = 2000; clientHeight = 400; scrollTop = 0;
    set innerHTML(html) { this.children = []; this.html = html; this.writes++; }
    insertAdjacentHTML(where, html) { assert.equal(where, 'beforeend'); this.html += html; }
    appendChild(child) { this.children.push(child); child.parent = this; }
    remove() { this.parent.children = this.parent.children.filter(c => c !== this); }
    replaceChildren() { this.innerHTML = ''; }
    querySelector(key) { return this.parts[key] ??= new Element(); }
  }
  const elements = {}, log = elements.log = new Element();
  const get = id => id.startsWith('live-') ? log.children.find(el => el.id === id) : elements[id] ??= new Element();
  const env = {
    WebSocket, performance, location: { protocol: 'https:', host: 'test.invalid' },
    document: { getElementById: get, querySelectorAll: () => elements.approvals || [], createElement: () => new Element(), dispatchEvent: e => events.push(e) },
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } },
    requestAnimationFrame(fn) { return frames.push(fn); },
    setInterval(fn) { timers.add(fn); return fn; }, clearInterval(fn) { timers.delete(fn); },
    setTimeout(fn) { timeouts.push(fn); }, clearTimeout() {},
  };
  env.window = env;
  app.runInNewContext(env);
  const emit = msg => sockets.at(-1).receive(msg);
  const state = fields => emit({ type: 'state', agents: [], order: [], channel_id: 'main', ...fields });
  const chunk = (agent, text) => emit({ type: 'chunk', agent, text });
  const end = seq => emit({ type: 'turn_end', turn: turn(seq) });
  const paint = () => frames.splice(0).forEach(fn => fn());
  return { elements, get, log, emit, state, chunk, end, paint, sockets, sent, frames, timers, timeouts, events };
}
const turn = seq => ({ seq, speaker: 'a', name: '甲', text: '消息' + seq });

test('重连恢复流式前缀，旧连接迟到的事件不干扰新连接', () => {
  const p = page();
  const first = p.sockets[0];
  assert.equal(first.url, 'wss://test.invalid/ws?updates=1');
  p.state({ turns: [], streaming: { a: '旧前缀' } });
  assert.equal(p.timers.size, 1);
  first.onclose();
  assert.equal(p.timers.size, 0);
  p.timeouts.shift()();
  assert.equal(p.sockets.length, 2);
  p.state({ turns: [turn(1)], streaming: { a: '恢复' } });
  first.receive({ type: 'chunk', agent: 'a', text: '已过期' });
  first.onclose();
  p.chunk('a', '继续');
  p.paint();
  assert.match(p.get('live-a').querySelector('.txt').html, /^恢复继续</);
  assert.equal(p.timeouts.length, 0);
  assert.equal(p.timers.size, 1);
  assert.match(p.log.html, /消息1/);
});

test('并行增量每帧每人只绘制一次，状态更新保留原节点和历史阅读位置', () => {
  const p = page();
  p.state({ turns: [turn(1)] });
  assert.ok(p.log.scrollTop > 0);
  p.log.scrollTop = 125;
  for (const agent of ['a', 'b']) p.emit({ type: 'turn_start', agent });
  const a = p.get('live-a').querySelector('.txt'), b = p.get('live-b').querySelector('.txt');
  p.chunk('a', '甲'); p.chunk('b', '乙'); p.chunk('a', '一'); p.chunk('b', '二');
  p.state({ count: 1, last_seq: 1, active: ['a', 'b'], running: true });
  assert.equal(p.frames.length, 1);
  assert.equal(a.writes + b.writes, 0);
  p.paint();
  assert.match(a.html, /^甲一</);
  assert.match(b.html, /^乙二</);
  assert.equal(a.writes + b.writes, 2);
  assert.equal(p.log.writes, 1);
  assert.equal(p.events.at(-1).type, 'room:message');
  p.chunk('a', '待绘制');
  p.end(2); p.end(2);
  p.paint();
  assert.equal(a.writes, 1);
  assert.equal(p.get('live-a'), undefined);
  assert.equal(p.get('live-b').querySelector('.txt'), b);
  assert.equal(p.log.html.match(/消息2/g).length, 1);
  assert.equal(p.get('saved').textContent, '已保存 2 条');
  assert.equal(p.log.scrollTop, 125);
  assert.equal(p.sent.length, 0);
});

test('消息缺口只同步一次，完整快照恢复后可再次同步并保留阅读位置', () => {
  const p = page();
  p.state({ turns: [turn(1)] });
  p.log.scrollTop = 230;
  p.end(3);
  p.state({ count: 3, last_seq: 3, active: [] });
  assert.deepEqual(p.sent, [{ type: 'sync' }]);
  assert.doesNotMatch(p.log.html, /消息3/);
  p.state({ turns: [turn(1), turn(2), turn(3)] });
  assert.match(p.log.html, /消息1.*消息2.*消息3/s);
  assert.equal(p.log.scrollTop, 230);
  p.state({ count: 3, last_seq: 4, active: [] });
  assert.deepEqual(p.sent, [{ type: 'sync' }, { type: 'sync' }]);
});

test('清空时释放流式节点与计时器，已排队的帧不能恢复旧消息，序号从头开始', () => {
  const p = page();
  p.state({ turns: [turn(1)], streaming: { a: '上轮' } });
  p.state({ count: 0, last_seq: 0, active: [] });
  p.paint();
  assert.equal(p.log.html, '');
  assert.equal(p.log.children.length, 0);
  assert.equal(p.timers.size, 0);
  assert.equal(p.get('saved').textContent, '已保存 0 条');
  p.end(1);
  assert.match(p.log.html, /消息1/);
  assert.equal(p.sent.length, 0);
});

test('停止或其他标签页处理后，只清理已失效审批', () => {
  const p = page();
  p.state({ turns: [] });
  const removed = [];
  p.elements.approvals = ['one', 'two'].map(id => ({__p9m: {id}, remove: () => removed.push(id)}));
  p.state({ count: 0, active: [], permission_ids: ['two'] });
  assert.deepEqual(removed, ['one']);
});
