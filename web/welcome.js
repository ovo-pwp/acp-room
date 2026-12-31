// 引导放在消息流之外，不参与历史、导出或审批卡片的渲染。
(() => {
  'use strict';

  const get = id => document.getElementById(id);

  function boot() {
    const demo = document.body.dataset.demo === 'true';
    const welcome = get('welcome'), examples = get('welcome-examples');
    const input = get('input'), tip = get('welcome-tip');
    const log = get('log'), agents = get('agents'), members = get('members-toggle');
    const add = get('welcome-add');
    const team = get('welcome-team'), job = get('welcome-job');
    team.onclick = () => window.TeamSetup.open();
    job.onclick = () => window.JobBoard.open();
    get('welcome-real').hidden = !demo;

    function expand(on) {
      get('sidebar').classList.toggle('expanded', on);
      members.setAttribute('aria-expanded', String(on));
    }
    members.addEventListener('click', () => expand(members.getAttribute('aria-expanded') !== 'true'));
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && members.getAttribute('aria-expanded') === 'true') {
        expand(false);
        members.focus();
      }
    });
    agents.addEventListener('click', event => {
      if (event.target.closest('.agent') && !event.target.closest('button')) expand(false);
    });
    add.addEventListener('click', () => {
      if (members.offsetWidth) expand(true);
      if (get('p14-body')?.hidden) get('p14-toggle').click();
      get('p14-preset')?.focus();
    });

    const help = '点选示例只会填入输入框，确认后点「发送」。';
    let lastExample = '';
    input.addEventListener('input', () => {
      lastExample = '';
      if (tip.textContent !== help && examples.childElementCount) tip.textContent = help;
    });

    function example(text, mention = '') {
      const button = document.createElement('button');
      button.type = 'button';
      if (mention) {
        const tag = document.createElement('strong');
        tag.textContent = mention;
        button.append(tag, ' ');
      }
      button.append(text);
      button.addEventListener('click', () => {
        // 允许在未编辑的示例间切换。手写内容（包括已点名的成员）永远保留。
        if (input.value && input.value !== lastExample) {
          tip.textContent = '已保留你的草稿。清空输入框后可以再选示例。';
        } else {
          input.value = button.textContent;
          input.dispatchEvent(new Event('input'));
          lastExample = input.value;
        }
        input.focus();
      });
      examples.appendChild(button);
    }

    let previous;
    function sync() {
      // 和 P11 一样读取 app.js 已接受的名册。P14 刷新成员时不一定有新消息。
      if (typeof state === 'undefined' || !state) return;
      const roster = state.agents;
      const label = '成员 ' + roster.length;
      if (members.textContent !== label) members.textContent = label;
      if (log.childElementCount) {
        // 发送成功时 app.js 直接清空 value，不触发 input。重新展示时重置草稿提示。
        welcome.hidden = true;
        previous = undefined;
        return;
      }
      welcome.hidden = false;

      const discuss = window.P12?.mode() === 'discuss';
      const first = roster.find(a => a.connection === '在线') || roster[0];
      const key = [discuss, roster.length, first?.id].join(':');
      if (key === previous) return;
      previous = key;
      const title = get('welcome-title'), hint = get('welcome-hint');
      examples.replaceChildren();
      add.hidden = demo || !!roster.length;
      team.hidden = demo || !!roster.length;
      job.hidden = demo || !roster.length;
      if (!add.hidden) {
        title.textContent = '组建你的 Agent 团队';
        hint.textContent = '选择工作目录，批量测试连接。让多个 Agent 分工执行，或接力完成一项作业。';
        tip.textContent = '真实助手可能调用工具并消耗模型额度。';
        return;
      }
      title.textContent = discuss ? '选一个议题开始讨论' : '从一个问题开始';
      if (!demo && !discuss) title.textContent = '今天，一起完成什么？';
      hint.textContent = demo
        ? '策划 @plan 和评审 @review 使用离线模板回复。退出演示后记录会清空。'
        : discuss ? '成员会分别作答、互相评审，最后汇总意见。'
                  : '布置作业，让成员接力或并行执行。也可以直接在下方提问。';
      tip.textContent = help;
      if (discuss) {
        example('是否把周会缩短到十五分钟？');
        example('团队应该用书面周报代替进度会吗？');
      } else if (demo) {
        example('帮我设计一次短会试点', '@plan');
        example('把周会缩短到十五分钟，有哪些风险？', '@review');
        example('怎样判断试点是否值得推广？');
      } else {
        const tag = '@' + first.id;
        // 只生成点名解析器确实能识别的 id，避免把单人问题误发给全员。
        if (window.P11?.parse(tag).speakers?.[0] === first.id) {
          example('请用一句话介绍你能帮我做什么。', tag);
        }
        example('帮我列出开源项目发布前最重要的三项检查。');
        example('怎样让新用户在五分钟内上手一个命令行工具？');
      }
    }

    // room:message 早于 state 赋值。只观察容器的直接子节点，跳过逐字更新。
    document.addEventListener('room:message', event => {
      if (event.detail.type === 'state') queueMicrotask(sync);
    });
    const observer = new MutationObserver(sync);
    observer.observe(log, {childList: true});
    observer.observe(agents, {childList: true});
    const mode = get('p12-disc');
    if (mode) observer.observe(mode, {attributes: true, attributeFilter: ['class']});
    sync();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
