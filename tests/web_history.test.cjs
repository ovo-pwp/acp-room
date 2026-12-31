// node --test tests/web_history.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const script = new vm.Script(readFileSync(join(__dirname, '../web/history.js'), 'utf8'), {filename:'history.js'});

function page(cost = 0) {
  const elements = {}, jobs = new Map(), highlights = new Map(), state = {channel_id:'a'};
  let sync, focus, now = 0, serial = 0;
  class Element extends EventTarget {
    dataset = {}; value = ''; hidden = false; textContent = '';
    classList = Object.assign(new Set(), {remove(key) { this.delete(key); }});
    set innerHTML(html) {
      assert.equal(this.id, 'history-bar', '不要改写消息区域');
      for (const [tag, id] of html.matchAll(/<[^>]+ id="([^"]+)"[^>]*>/g)) {
        const el = elements[id] = new Element();
        el.hidden = tag.includes(' hidden');
        el.disabled = tag.includes(' disabled');
      }
    }
    setAttribute(name, value) { this[name] = value; }
    focus() { focus = this; }
    click() { if (!this.disabled) this.dispatchEvent(new Event('click')); }
    getBoundingClientRect() { return {top:this.top - log.scrollTop, height:80}; }
  }
  const log = elements.log = new Element();
  Object.assign(log, {
    rows:[], scrollTop:1600, clientHeight:400, scrollHeight:2000,
    before(el) { elements[el.id] = el; },
    getBoundingClientRect() { return {top:0}; },
    querySelector(selector) {
      assert.equal(selector, '.turn[data-seq]');
      return this.rows.find(row => row.dataset.seq) || null;
    },
  });
  function turn(seq, parts, name = '小王', speaker = 'agent-a') {
    const row = new Element();
    if (seq) row.dataset = {seq:String(seq), speaker};
    row.top = seq * 100;
    row.reads = 0;
    row.querySelector = selector => {
      row.reads++;
      const nodes = selector === '.txt' ? parts : [name];
      return {textContent:nodes.join(''), nodes:nodes.map(text => ({length:text.length, row}))};
    };
    return row;
  }
  const env = {
    state, CSS:{highlights}, Highlight:class { constructor(range) { this.range = range; } },
    NodeFilter:{SHOW_TEXT:4},
    document:{
      getElementById:id => elements[id],
      createElement:() => new Element(),
      head:{appendChild() {}},
      createTreeWalker(field) { const it = field.nodes.values(); return {nextNode:() => it.next().value}; },
      createRange() {
        return {
          setStart(node, start) { this.first = node; this.start = start; },
          setEnd(node, end) { this.last = node; this.end = end; },
          getBoundingClientRect() { return {top:this.first.row.top - log.scrollTop + 20, height:20}; },
        };
      },
    },
    MutationObserver:class {
      constructor(fn) { sync = fn; }
      observe(el, opts) {
        assert.equal(el, log);
        assert.equal(opts.childList, true);
        assert.ok(!opts.subtree, '流式增量不得触发扫描');
      }
    },
    performance:{now:() => now += cost},
    setTimeout(fn) { jobs.set(++serial, fn); return serial; },
    clearTimeout(id) { jobs.delete(id); },
  };
  env.window = env;
  script.runInNewContext(env);
  const get = id => elements['history-' + id];
  function show(...rows) {
    log.rows = rows;
    rows.forEach((row, i) => row.nextElementSibling = rows[i + 1]);
    sync();
  }
  function tick() {
    const [id, fn] = jobs.entries().next().value;
    jobs.delete(id);
    fn();
  }
  function query(value, flush = true) {
    get('search').value = value;
    get('search').dispatchEvent(new Event('input'));
    if (flush) while (jobs.size) tick();
  }
  function key(key, opts = {}) {
    const e = new Event('keydown', {cancelable:true});
    Object.defineProperty(e, 'target', {value:get('search')});
    get('bar').dispatchEvent(Object.assign(e, {key}, opts));
    return e.defaultPrevented;
  }
  function scroll(top) {
    log.scrollTop = top;
    log.dispatchEvent(new Event('scroll'));
  }
  return {get, log, turn, show, scroll, query, key, tick, jobs, highlights, state, focused:() => focus};
}

test('空对话和流式首条消息不显示搜索，向上阅读后才显示回到最新', () => {
  const {get, log, turn, show, scroll} = page();
  assert.ok(get('bar').hidden);
  show(turn(null, ['流式']));
  assert.ok(get('bar').hidden);
  show(turn(1, ['第一条']));
  assert.ok(!get('bar').hidden);
  assert.ok(get('latest').hidden);
  scroll(300);
  assert.ok(!get('latest').hidden);
  get('open').click();
  assert.equal(log.scrollTop, 300);
  get('latest').click();
  assert.ok(get('form').hidden);
  assert.ok(get('latest').hidden);
  assert.equal(log.scrollTop, log.scrollHeight);
});

test('按消息查找字面量，跨标签定位，方向键按钮和回车循环，不抢浏览器快捷键', () => {
  const {get, log, turn, show, query, key, highlights, focused} = page();
  const a = turn(4, ['[a].* [A].*']), b = turn(8, ['01[', 'A].*尾']);
  show(a, turn(null, ['[a].*']), b);
  get('open').click();
  assert.equal(focused(), get('search'));
  assert.equal(key('f', {ctrlKey:true}), false);
  query(' [a].* ');
  assert.equal(get('count').textContent, '2/2');
  assert.ok(b.classList.has('history-hit'));
  const {range} = highlights.get('room-history');
  assert.notEqual(range.first, range.last);
  assert.equal(range.start, 2);
  assert.equal(range.end, 4);
  assert.equal(log.scrollTop, 630);
  get('prev').click();
  assert.equal(log.scrollTop, 230);
  assert.equal(key('Enter', {isComposing:true}), false);
  assert.equal(get('count').textContent, '1/2');
  assert.ok(key('Enter', {shiftKey:true}));
  assert.equal(get('count').textContent, '2/2');
  assert.ok(key('Enter'));
  assert.equal(get('count').textContent, '1/2');
  get('next').click();
  assert.equal(get('count').textContent, '2/2');
  assert.ok(key('Escape'));
  assert.equal(log.scrollTop, 630);
  assert.ok(get('form').hidden);
  assert.equal(focused(), get('open'));
  assert.equal(highlights.size, 0);
  assert.ok(!b.classList.has('history-hit'));
});

test('搜索姓名与成员 ID，未命中不滚动，不把输入当 HTML', () => {
  const {get, log, turn, show, query} = page();
  show(turn(5, ['甲'], '小白', 'alpha'), turn(9, ['乙']));
  get('open').click();
  query('小白');
  assert.equal(get('count').textContent, '1/1');
  query('AGENT-A');
  assert.equal(get('count').textContent, '1/1');
  const top = log.scrollTop;
  query('<img src=x>');
  assert.equal(get('count').textContent, '无结果');
  assert.ok(get('prev').disabled && get('next').disabled);
  assert.equal(log.scrollTop, top);
});

test('追加只检索新消息，同房重连按序号恢复选中项，换房清除查询，全程不跳动', () => {
  const {get, log, turn, show, scroll, query, state, tick} = page();
  const a = turn(4, ['结论']), b = turn(9, ['结论']);
  show(a);
  get('open').click();
  query('结论');
  const reads = a.reads;
  scroll(101);
  show(a, b);
  assert.equal(a.reads, reads);
  assert.equal(get('count').textContent, '1/2');
  assert.equal(log.scrollTop, 101);
  const copy = turn(4, ['结论']);
  show(copy, turn(9, ['结论']));
  tick();
  assert.ok(copy.classList.has('history-hit'));
  assert.ok(!a.classList.has('history-hit'));
  assert.equal(log.scrollTop, 101);
  state.channel_id = 'b';
  show(turn(1, ['结论']));
  assert.ok(get('form').hidden);
  assert.equal(get('search').value, '');
});

test('新回复首次命中只更新条数，用户选择后才跳转', () => {
  const {get, log, turn, show, scroll, query} = page();
  const a = turn(3, ['甲']), b = turn(10, ['乙']);
  show(a);
  get('open').click();
  scroll(190);
  query('乙');
  assert.equal(get('count').textContent, '无结果');
  show(a, b);
  assert.equal(get('count').textContent, '1 条');
  assert.equal(log.scrollTop, 190);
  get('next').click();
  assert.equal(get('count').textContent, '1/1');
  assert.equal(log.scrollTop, 830);
});

test('中文输入法组词期间取消上次查询，候选词按键不关闭搜索', () => {
  const {get, log, turn, show, scroll, query, key, jobs, tick} = page();
  show(turn(4, ['上个查询']), turn(7, ['输入法']));
  get('open').click();
  scroll(233);
  query('上个', false);
  const field = get('search');
  field.dispatchEvent(new Event('compositionstart'));
  field.value = 'shu';
  field.dispatchEvent(Object.assign(new Event('input'), {isComposing:true}));
  assert.equal(jobs.size, 0);
  assert.equal(key('Escape', {isComposing:true}), false);
  assert.equal(log.scrollTop, 233);
  field.value = '输入';
  field.dispatchEvent(new Event('compositionend'));
  tick();
  assert.equal(get('count').textContent, '1/1');
  assert.equal(log.scrollTop, 530);
});

test('长历史分片可取消，输入变化、关闭与清空后旧任务均不会再滚动', () => {
  const {get, log, turn, show, query, jobs, tick} = page(6);
  const rows = Array.from({length:100}, (_, i) => turn(i + 1, ['历史']));
  show(...rows);
  log.scrollTop = 307;
  get('open').click();
  query('历史', false);
  tick();
  assert.ok(jobs.size);
  assert.equal(rows[10].reads, 0);
  query('新词');
  assert.equal(get('count').textContent, '无结果');
  query('历史', false);
  get('close').click();
  assert.equal(jobs.size, 0);
  get('open').click();
  query('历史', false);
  tick();
  show();
  assert.equal(jobs.size, 0);
  assert.equal(log.scrollTop, 307);
  assert.ok(get('bar').hidden);
});
