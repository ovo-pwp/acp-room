// node --test tests/web_fleet.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const script = new vm.Script(readFileSync(join(__dirname, '../web/fleet.js'), 'utf8'), {filename:'fleet.js'});
const flush = () => new Promise(resolve => setImmediate(resolve));
const job = (id, status = 'completed', fields = {}) => ({
  id, status, mode:'parallel', title:'交付 ' + id, cwd:'C:/work', started_at:1722286012,
  assignments:['a','b'].map(agent => ({
    agent, name:agent === 'a' ? '小王' : 'Ben', task:'检查 ' + agent, status, tools:1,
    ms:status === 'running' ? null : 1330, result:status === 'running' ? '' : '报告 ' + id + agent,
  })), ...fields,
});

function page(current, demo = false) {
  const document = new EventTarget();
  const elements = {}, requests = [], frames = new Map(), timers = new Map(), actions = [];
  let serial = 0;
  class Element {
    children = []; attrs = {}; dataset = {}; value = ''; data = ''; hidden = false;
    open = false; scrollTop = 0; scrollHeight = 100; clientHeight = 100;
    constructor(tag) { this.tag = tag; }
    set innerHTML(markup) {
      assert.equal(this.id, 'fleet-dialog', '页面只应解析静态弹窗结构');
      for (const [html, tag, id] of markup.matchAll(/<(\w+)[^<>]*\bid="fleet-([^"]+)"[^>]*>/g)) {
        elements[id] = Object.assign(new Element(tag), {hidden:html.includes(' hidden')});
      }
    }
    set textContent(s) { this.children = []; this.data = String(s); }
    get textContent() { return this.data + this.children.map(c => c.textContent).join(''); }
    appendData(s) { this.data += s; }
    append(...nodes) { this.children.push(...nodes); }
    appendChild(n) { this.append(n); if (n.id === 'fleet-dialog') elements.dialog = n; }
    replaceChildren(...nodes) { this.data = ''; this.children = nodes; }
    setAttribute(k,v) { this.attrs[k] = v; }
    removeAttribute(k) { delete this.attrs[k]; delete this[k]; }
    showModal() { this.open = true; }
    close() { this.open = false; this.onclose?.(); }
    click() {
      if (this.download) actions.push({action:'download',name:this.download});
      if (!this.hidden && !this.disabled) this.onclick?.({preventDefault() {}});
    }
    find(cls) {
      if (this.className === 'fleet-' + cls) return this;
      for (const child of this.children) { const node = child.find(cls); if (node) return node; }
    }
  }
  Object.assign(document, {
    body:Object.assign(new Element('body'), {dataset:demo ? {demo:'true'} : {}}),
    createElement:tag => new Element(tag), createTextNode:text => Object.assign(new Element('#text'), {data:text}),
    getElementById:key => elements[key.slice(6)], querySelector:() => document.permission,
  });
  const get = id => elements[id];
  const env = {
    document, AbortController, queueMicrotask, performance:{now:() => 3600},
    URL:{createObjectURL() { return 'blob:test'; }, revokeObjectURL() {}},
    state:{channel_id:'room & 1',job:current, turns:[], running:current?.status === 'running'},
    live:Object.create(null),
    requestAnimationFrame(fn) { frames.set(++serial,fn); return serial; },
    cancelAnimationFrame(id) { frames.delete(id); },
    setTimeout(fn) { timers.set(++serial,fn); return serial; },
    clearTimeout(id) { timers.delete(id); },
    fetch(url, opts) {
      assert.ok(!opts.method || opts.method === 'GET');
      return new Promise((resolve,reject) => requests.push({
        url, signal:opts.signal, reject,
        reply(data, status = 200) { resolve({status,ok:status < 400,json:async () => data,blob:async () => data}); },
      }));
    },
    JobBoard:{open(j) { actions.push({action:'draft',job:j,open:get('dialog').open}); }},
    WorkspaceReview:{open(j, agent) { actions.push({action:'review',job:j,agent,open:get('dialog').open}); }},
  };
  env.window = env;
  env.setInterval = env.setTimeout;
  env.clearInterval = env.clearTimeout;
  script.runInNewContext(env);
  const emit = (type, detail) => document.dispatchEvent(new CustomEvent(type,{detail}));
  const message = detail => emit('room:message',detail);
  const paint = () => { const jobs = [...frames.values()]; frames.clear(); jobs.forEach(fn => fn()); };
  const setState = async fields => {
    const state = {...env.state,type:'state',...fields};
    message(state);
    env.state = state;
    await flush();
  };
  async function start(rows) {
    env.Fleet.open();
    assert.equal(requests[0].url,'/api/jobs/history?channel_id=room%20%26%201');
    requests[0].reply({jobs:rows});
    await flush();
    if (rows.length) {
      requests[1].reply({job:rows[0]});
      await flush();
      paint();
    }
  }
  const pane = i => get('cards').children[i];
  return {get, pane, requests, emit, message, setState, env, timers, frames, paint, start, actions};
}

test('默认读取最新作业，搜索标题和成员、筛选状态，保留原文并按房间下载报告', async () => {
  const recent = job('recent','partial',{title:'<svg onload=bad()>发布',mode:'race',isolated:true});
  recent.assignments[0].result = '<img src=x>';
  const old = job('old','completed');
  old.assignments[1].name = 'Ada';
  const p = page(recent), {get} = p;
  assert.equal(p.requests.length,0);
  await p.start([recent,old]);
  assert.equal(get('title').textContent,recent.title);
  assert.match(get('summary').textContent,/同题多方案.*独立工作树/);
  assert.equal(p.pane(0).find('output').textContent,'<img src=x>');
  assert.equal(get('download').href,'/api/jobs/recent/report.md?channel_id=room%20%26%201');
  get('search').value = '发布';
  get('search').oninput();
  assert.equal(get('list').children.length,1);
  get('search').value = 'ada';
  get('search').oninput();
  assert.match(get('list').textContent,/交付 old/);
  get('filter').value = 'failed';
  get('filter').onchange();
  assert.match(get('list').textContent,/没有匹配/);
  get('list').children[1].click();
  assert.equal(get('list').children.length,2);
  assert.equal(p.requests.length,2);
});

test('详情交错返回、换房、旧频道响应均不会展示错误结果',async () => {
  const a = job('latest'), b = job('older');
  const p = page(a), {get,requests} = p;
  await p.start([a,b]);
  get('list').children[1].click();
  get('list').children[0].click();
  assert.ok(requests[2].signal.aborted);
  requests[3].reply({job:a});
  requests[2].reply({job:b});
  await flush();
  assert.equal(get('title').textContent,a.title);
  get('list').children[1].click();
  await p.setState({channel_id:'other',job:null});
  assert.ok(!get('dialog').open && requests[4].signal.aborted);
  requests[4].reply({job:b});
  await flush();
  assert.equal(get('title').textContent,'');
  assert.equal(get('cards').children.length,0);
  p.env.Fleet.open('older');
  requests[6].reply({job:{...b,channel_id:'room & 1'}});
  await flush();
  assert.match(get('blank').textContent,/无法读取/);
});

test('并行增量合并到同一帧，独立阅读位置，完成后不再接收同名成员的聊天',async () => {
  const current = job('work','running');
  const p = page(current);
  p.env.live.a = {text:'前缀', startedAt:100};
  p.env.live.b = {text:'B', startedAt:600};
  await p.start([current]);
  const left = p.pane(0).find('output');
  assert.equal(left.textContent,'前缀');
  assert.equal(p.pane(1).find('duration').textContent,'3.0 秒');
  left.scrollHeight = 500;
  left.scrollTop = 150;
  for (let i = 0; i < 25; i++) {
    p.env.live.a.text += '字';
    p.message({type:'chunk',agent:'a',text:'字'});
  }
  p.message({type:'tool',agent:'b',title:'<读取文件>',status:'completed'});
  assert.equal(p.frames.size,1);
  p.paint();
  assert.equal(left.scrollTop,150);
  assert.equal(left.textContent,p.env.live.a.text);
  assert.equal(p.pane(1).find('activity').textContent,'完成 · <读取文件>');
  assert.equal(p.requests.length,2);
  const done = job('work');
  await p.setState({job:done,running:false});
  p.requests[2].reply({job:done});
  await flush();
  p.paint();
  assert.equal(left.textContent,'报告 worka');
  p.message({type:'chunk',agent:'a',text:'无关聊天'});
  assert.equal(p.frames.size,0);
  assert.equal(p.timers.size,0);
});

test('查看历史时不披露当前流式数据，复用仅填草稿，工作树审阅先关闭看板',async () => {
  const old = job('old','completed',{isolated:true,revision_of:'first'});
  old.assignments[0].workspace = {branch:'main-fix',path:'/work',base:'abc'};
  const p = page(job('live','running'));
  p.env.live.a = {text:'新任务输出'};
  await p.start([old]);
  p.message({type:'chunk',agent:'a',text:'新任务输出'});
  p.paint();
  assert.equal(p.pane(0).find('output').textContent,'报告 olda');
  assert.match(p.get('summary').textContent,/审阅返修/);
  p.pane(0).find('review').click();
  assert.deepEqual([p.actions[0].action,p.actions[0].agent,p.actions[0].open],['review','a',false]);
  await p.setState({running:false,job:old});
  p.env.Fleet.open('old');
  p.requests.at(-1).reply({job:old});
  await flush();
  p.get('reuse').click();
  assert.equal(p.actions[1].action,'draft');
  assert.equal(p.actions[1].job.channel_id,'room & 1');
  assert.equal(p.actions[1].job.title,old.title);
  assert.equal(p.actions[1].open,false);
});

test('作业启动通知只切换已开的看板，审批到达立即让位并停止所有更新', async () => {
  const recent = job('new','running');
  const p = page(recent);
  p.emit('job:started',{job:recent});
  assert.equal(p.requests.length,0);
  await p.start([job('old')]);
  p.emit('job:started',{job:recent});
  assert.equal(p.get('title').textContent,recent.title);
  p.message({type:'permission'});
  assert.ok(!p.get('dialog').open);
  assert.equal(p.timers.size,0);
  assert.equal(p.frames.size,0);
  assert.ok(p.requests.slice(-2).every(req => req.signal.aborted));
});

test('下载遇到失效作业不保存错误响应，切换任务丢弃未完成下载',async () => {
  const a = job('a'), b = job('b');
  const p = page(a);
  await p.start([a,b]);
  p.get('download').click();
  assert.equal(p.requests[2].url,'/api/jobs/a/report.md?channel_id=room%20%26%201');
  p.requests[2].reply({},409);
  await flush();
  assert.match(p.get('reason').textContent,/下载失败/);
  p.get('download').click();
  p.get('list').children[1].click();
  assert.ok(p.requests[3].signal.aborted);
  p.requests[3].reply('旧报告');
  p.requests[4].reply({job:b});
  await flush();
  assert.equal(p.actions.length,0);
  p.get('download').click();
  p.requests[5].reply('本次报告');
  await flush();
  assert.deepEqual(p.actions,[{action:'download',name:'job-b.md'}]);
});

test('接力交接时同一成员列不重建，迟到的运行中快照不会冲掉已交接结果',async () => {
  const start = job('r','running',{mode:'relay'});
  start.assignments[1].status = 'queued';
  const p = page(start);
  p.env.Fleet.open('r');
  const first = p.pane(0);
  const next = job('r','running',{mode:'relay'});
  Object.assign(next.assignments[0],{status:'completed',seq:5,ms:1400});
  await p.setState({job:next,turns:[{seq:5,speaker:'a',text:'交接回执'}]});
  p.requests[0].reply({jobs:[start]});
  p.requests[1].reply({job:start});
  await flush();
  p.paint();
  assert.equal(p.pane(0),first);
  assert.equal(first.find('output').textContent,'交接回执');
  assert.equal(first.find('duration').textContent,'1.4 秒');
  assert.equal(p.pane(1).find('status').textContent,'执行中');
});

test('空历史、网络失败、重试与离线演示',async () => {
  const p = page();
  p.env.Fleet.open();
  p.requests[0].reject(new Error('down'));
  await flush();
  assert.match(p.get('blank').textContent,/无法读取/);
  p.get('blank').children[0].click();
  p.requests[1].reply({jobs:[]});
  await flush();
  assert.match(p.get('blank').textContent,/还没有作业/);
  p.get('new').click();
  assert.equal(p.actions[0].job,undefined);
  assert.equal(page(null,true).env.Fleet,undefined);
});
