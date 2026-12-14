// MCP 弹层（harness 输入卡「MCP」钮）：2026-12-01 从终端助手的 Claude 页签迁来
//
// 做法同 doc-dispatch.test.mjs：从**真实的** harness/mcp-pop.js 里切出弹层这几个函数，放进
// （全盘模块化阶段 3 M2：自 sense.js 拆出），
// vm 上下文真的执行，配一个最小的假页面（够 querySelector / innerHTML 用）。
// 只依赖 Node 内置模块，不需要 node_modules，不落盘。
//
// 钉住的行为：
//   · 弹层没开时不发请求、不起定时器；关掉后下一拍自己停表
//   · 开着时按 /api/ai/mcp_info 的数据填：状态点、后端地址、两个计数、工具列表、
//     最近调用（最多 20 条、新的在上、失败的那条带 fail 类）
//   · 脏检查：数据没变不重建列表
//   · 子页签「工具 / 最近调用」切换
//   · 输入卡「MCP」钮的运行状态：运行中 / 未运行 / 状态未知三态，写进界面状态（钮由 React 画）
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const SRC = read('web/js/harness/mcp-pop.js');

/** 从源码里切出一个顶层函数（到行首的右花括号为止）。 */
function cutFn(sig) {
  const a = SRC.indexOf(sig);
  assert.ok(a >= 0, 'harness/mcp-pop.js 里找不到 ' + sig);
  return SRC.slice(a, SRC.indexOf('\n}\n', a) + 3);
}

// 模块级状态声明从真实源码里切（审计 P2）：手工复制一份的话，生产代码漏掉
// 这些声明时测试仍然全绿——切出来执行才能跟生产保持一致
const _declStart = SRC.indexOf('let _mcpToolsKey');
const _declEnd = SRC.indexOf(';', SRC.indexOf('let _mcpPopTimer')) + 1;
assert.ok(_declStart >= 0 && _declEnd > _declStart, 'harness/mcp-pop.js 里找不到模块级状态声明');
const DECL = SRC.slice(_declStart, _declEnd);

const CODE = [
  DECL,
  cutFn('function mcpPopHtml()'),
  cutFn('function mcpPopOpen(anchor)'),
  cutFn('function _mcpText(p, sel, text)'),
  cutFn('async function refreshMcpInfo()'),
  cutFn('async function mcpStateRefresh()'),
].join('\n');

// ---- 最小假页面 ----

let htmlWrites = 0;
function fakeEl(tag = 'div') {
  const e = {
    tagName: tag, dataset: {}, title: '', isConnected: true, children: [],
    _cls: new Set(), _text: '', _html: '', _handlers: {},
    classList: {
      toggle(c, f) { if (f === undefined) f = !e._cls.has(c); if (f) e._cls.add(c); else e._cls.delete(c); return f; },
      add(c) { e._cls.add(c); },
      remove(c) { e._cls.delete(c); },
      contains(c) { return e._cls.has(c); },
    },
  };
  Object.defineProperty(e, 'className', {
    get() { return [...e._cls].join(' '); },
    set(v) { e._cls = new Set(String(v).split(/\s+/).filter(Boolean)); },
  });
  Object.defineProperty(e, 'textContent', {
    get() { return e._text; },
    set(v) { e._text = String(v); },
  });
  Object.defineProperty(e, 'innerHTML', {
    get() { return e._html; },
    set(v) { e._html = String(v); htmlWrites += 1; },
  });
  return e;
}

/** 弹层：querySelector('[data-xxx]') 按 data 属性取子元素，第一次用到时建。 */
function fakePop() {
  const p = fakeEl();
  const kids = new Map();
  p.querySelector = (sel) => {
    const m = /^\[data-([\w-]+)\]$/.exec(sel);
    if (!m) return null;
    const k = m[1].replace(/-([a-z])/g, (_x, c) => c.toUpperCase());
    if (!kids.has(k)) { const c = fakeEl(); c.dataset[k] = ''; kids.set(k, c); p.children.push(c); }
    return kids.get(k);
  };
  p.querySelectorAll = (sel) => {
    if (sel === '[data-mcp-sheet]') return p.sheets;
    if (sel === '[data-mcp-pane]') return p.panes;
    return [];
  };
  return p;
}

function setup({ reply, hasPop = true, wrap = { isConnected: true } } = {}) {
  htmlWrites = 0;
  const calls = { fetch: [], intervals: [], cleared: [] };
  let pop = hasPop ? fakePop() : null;
  const ctx = {
    document: { querySelector: (sel) => (sel === '.hg-pop.mcp' ? pop : null) },
    // 按钮状态写进界面状态（base.js 的 _HG.mcpOn），面板根节点在不在看 _hgWrap（state.js）
    _HG: {}, _hgWrap: wrap,
    // 与 util.js 的同名实现同口径（& < > " '）——桩放宽会在生产转义更多时假绿
    esc: (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;'),
    fetch: async (url) => { calls.fetch.push(url); return { json: async () => reply(url) }; },
    setInterval: (fn, ms) => { const id = { fn, ms }; calls.intervals.push(id); return id; },
    clearInterval: (id) => { calls.cleared.push(id); },
    openPop: (kind, anchor, html) => {
      const q = fakePop();
      q.openKind = kind; q.anchor = anchor; q.html = html;
      // 真实环境里 openPop 按 html 渲染，初始「工具」页签选中——这里照着给初始态
      q.sheets = ['tools', 'calls'].map((k) => {
        const t = fakeEl(); t.dataset.mcpSheet = k;
        if (k === 'tools') t.classList.add('active');
        return t;
      });
      q.panes = ['tools', 'calls'].map((k) => {
        const t = fakeEl(); t.dataset.mcpPane = k;
        if (k === 'tools') t.classList.add('active');
        return t;
      });
      pop = q;
      return q;
    },
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { ctx, calls, pop: () => pop, run: (code) => vm.runInContext(code, ctx) };
}

const DATA = {
  ok: true, backend_url: 'http://127.0.0.1:5167',
  tools: [{ name: 'open_document', desc: '在右侧文档面板打开 <文档>' },
          { name: 'doc_tools_status', desc: '文档工具链的就绪状态' }],
  recent_calls: [
    { ts: 1700000000, tool: 'open_document', args: 'a.docx', ok: true },
    { ts: 1700000001, tool: 'search_document', args: 'q=x', ok: false },
  ],
};

test('弹层没开：不发请求、不起定时器', async () => {
  const h = setup({ hasPop: false, reply: () => DATA });
  await h.run('refreshMcpInfo()');
  assert.equal(h.calls.fetch.length, 0);
  assert.equal(h.calls.intervals.length, 0);
});

test('开着时按 /api/ai/mcp_info 的数据填', async () => {
  const h = setup({ reply: () => DATA });
  const p = h.pop();
  await h.run('refreshMcpInfo()');
  assert.deepEqual(h.calls.fetch, ['/api/ai/mcp_info']);
  assert.equal(p.querySelector('[data-mcp-dot]').className, 'dot on');
  assert.equal(p.querySelector('[data-mcp-text]').textContent, 'MCP 后端运行中');
  assert.equal(p.querySelector('[data-mcp-url]').textContent, 'http://127.0.0.1:5167');
  assert.equal(p.querySelector('[data-mcp-tools-n]').textContent, '2');
  assert.equal(p.querySelector('[data-mcp-calls-n]').textContent, '2');
  const tools = p.querySelector('[data-mcp-tools]').innerHTML;
  assert.ok(tools.includes('<span class="tname">open_document</span>'), tools);
  assert.ok(tools.includes('在右侧文档面板打开 &lt;文档&gt;'), '描述要转义：' + tools);   // < > 都转义（同 util.js）
  const callsHtml = p.querySelector('[data-mcp-calls]').innerHTML;
  assert.ok(callsHtml.indexOf('search_document') < callsHtml.indexOf('open_document'), '新的在上：' + callsHtml);
  assert.equal((callsHtml.match(/mcp-call ok/g) || []).length, 1);
  assert.equal((callsHtml.match(/mcp-call fail/g) || []).length, 1);
});

test('后端没在跑：状态点灭、地址给占位说明', async () => {
  const h = setup({ reply: () => ({ ok: true, backend_url: '', tools: [], recent_calls: [] }) });
  const p = h.pop();
  await h.run('refreshMcpInfo()');
  assert.equal(p.querySelector('[data-mcp-dot]').className, 'dot');
  assert.equal(p.querySelector('[data-mcp-text]').textContent, 'MCP 后端未运行');
  assert.match(p.querySelector('[data-mcp-url]').textContent, /endpoint\.json 未找到/);
  assert.match(p.querySelector('[data-mcp-calls]').innerHTML, /暂无调用记录/);
});

test('脏检查：数据没变不重建列表，变了才重建', async () => {
  let data = DATA;
  const h = setup({ reply: () => data });
  const p = h.pop();
  await h.run('refreshMcpInfo()');
  const wrote = htmlWrites;
  await h.run('refreshMcpInfo()');
  await h.run('refreshMcpInfo()');
  assert.equal(htmlWrites, wrote, '同样的数据不该再写 innerHTML');
  data = { ...DATA, tools: DATA.tools.concat([{ name: 'new_tool', desc: '' }]) };
  await h.run('refreshMcpInfo()');
  assert.equal(htmlWrites, wrote + 1);
  assert.ok(p.querySelector('[data-mcp-tools]').innerHTML.includes('new_tool'));
  assert.equal(p.querySelector('[data-mcp-tools-n]').textContent, '3');
});

test('关掉再打开：新弹层是空壳，列表要重新填，不能被脏检查跳过', async () => {
  // 2026-12-01 真机实测：第一次打开正常，第二次打开工具列表是空的——脏检查的 key
  // 是模块级的，弹层却是每次新建的 DOM；数据没变就被当成「不用填」。
  const h = setup({ hasPop: false, reply: () => DATA });
  h.ctx.__anchor = {};
  const settle = () => new Promise((r) => setTimeout(r, 0));   // 让没 await 的那次拉取跑完
  h.run('mcpPopOpen(__anchor)');
  await settle();
  const first = h.pop();
  const rows = (el) => (el.querySelector('[data-mcp-tools]').innerHTML.match(/mcp-tool/g) || []).length;
  assert.equal(rows(first), 2, '第一次打开应该有两行');
  h.run('mcpPopOpen(__anchor)');             // 关掉再打开：openPop 给的是全新的空壳
  await settle();
  const second = h.pop();
  assert.notEqual(second, first);
  assert.equal(rows(second), 2, '第二次打开工具列表是空的');
  assert.match(second.querySelector('[data-mcp-calls]').innerHTML, /mcp-call ok/);
  assert.equal(second.querySelector('[data-mcp-url]').textContent, 'http://127.0.0.1:5167');
});

test('弹层关掉后下一拍自己停表', async () => {
  const h = setup({ reply: () => DATA });
  await h.run('refreshMcpInfo()');
  h.ctx.__anchor = {};
  h.run('mcpPopOpen(__anchor)');
  const timer = h.calls.intervals.at(-1);
  assert.equal(timer.ms, 5000);
  assert.ok(!h.calls.cleared.includes(timer), '弹层开着时那个 5 秒定时器不该被清');
  h.ctx.document.querySelector = () => null;          // 关掉了：DOM 没了
  await h.run('refreshMcpInfo()');
  assert.ok(h.calls.cleared.includes(timer), '停表那一拍清掉的正是它');
  const n = h.calls.fetch.length;
  await h.run('refreshMcpInfo()');
  assert.equal(h.calls.fetch.length, n, '停表后不再拉');
});

test('打开弹层：建在「MCP」钮上、立即拉一次、每 5 秒再拉', async () => {
  const h = setup({ hasPop: false, reply: () => DATA });
  h.ctx.__anchor = { id: 'chip' };
  h.run('mcpPopOpen(__anchor)');          // 不返回 promise：里面只发起一次拉取
  const p = h.pop();
  assert.equal(p.openKind, 'mcp');
  assert.equal(p.anchor.id, 'chip');
  assert.ok(p.html.includes('data-mcp-sheet="tools"') && p.html.includes('data-mcp-sheet="calls"'));
  assert.ok(p.html.includes('后端地址'));
  assert.equal(h.calls.fetch.length, 1);
  assert.equal(h.calls.intervals.length, 1);
  assert.equal(h.calls.intervals[0].ms, 5000);
});

test('子页签「工具 / 最近调用」切换', () => {
  const h = setup({ hasPop: false, reply: () => DATA });
  h.ctx.__anchor = {};
  h.run('mcpPopOpen(__anchor)');
  const p = h.pop();
  const [tools, calls] = p.sheets;
  const [paneTools, paneCalls] = p.panes;
  assert.ok(paneTools.classList.contains('active') && !paneCalls.classList.contains('active'));
  calls.onclick();
  assert.ok(calls.classList.contains('active') && !tools.classList.contains('active'));
  assert.ok(paneCalls.classList.contains('active') && !paneTools.classList.contains('active'));
  tools.onclick();
  assert.ok(paneTools.classList.contains('active') && !paneCalls.classList.contains('active'));
});

test('没有锚点时什么都不做；弹层机制是静态导入的契约，不再运行时探测', () => {
  const h = setup({ hasPop: false, reply: () => DATA });
  h.run('mcpPopOpen(null)');
  assert.equal(h.calls.fetch.length, 0);
  // 2026-12-03（恒真 import 守卫清理）：原来这里把 ctx.openPop 设成 undefined、
  // 断言「弹层机制不在就静默不做」——那是 classic 脚本时代的场景（模块可能没加载）。
  // ES module 下 openPop 是 import 绑定，恒有定义；模块图加载失败是整页失败，
  // 不存在「某个函数悄悄变 undefined」。所以这里改验契约：openPop 必须是静态导入。
  assert.match(read('web/js/harness/mcp-pop.js'), /import \{ openPop \} from '\.\/input-fx\.js';/);
  assert.doesNotMatch(read('web/js/harness/mcp-pop.js'), /typeof openPop/);
});

test('窄窗口：弹层比输入卡宽时以视口为界，不被推到右边溢出', () => {
  // 2026-12-01 真机实测（视口 520）：通用 openPop 按 .hg-card-wrap 的矩形算 left，
  // 窄模式下 card-wrap 只有 175 宽，这个弹层被推到左缘 285、宽 504，右边溢出视口。
  const h = setup({ hasPop: false, reply: () => DATA });
  h.ctx.innerWidth = 520;
  // 锚点是「⋯」按钮：在视口 x=320；定位容器 card-wrap 左缘 279；弹层宽 504
  h.ctx.__anchor = { getBoundingClientRect: () => ({ left: 320, right: 356, top: 669, bottom: 697 }) };
  const origOpen = h.ctx.openPop;
  h.ctx.openPop = (kind, anchor, html) => {
    const q = origOpen(kind, anchor, html);
    q.offsetParent = { getBoundingClientRect: () => ({ left: 279 }) };
    Object.defineProperty(q, 'offsetWidth', { value: 504 });
    q.style = { left: '6px' };              // 通用 openPop 按 175 宽的容器算出来的结果
    return q;
  };
  h.run('mcpPopOpen(__anchor)');
  const p = h.pop();
  // 视口 x = max(6, min(320, 520 - 6 - 504)) = 10 → 相对容器 = 10 - 279 = -269
  assert.equal(p.style.left, '-269px');
  // 宽屏（1280）：按钮左缘 320 就是答案，位置不被改动
  h.ctx.innerWidth = 1280;
  h.run('mcpPopOpen(__anchor)');
  assert.equal(h.pop().style.left, '41px');  // 320 - 279
});

// ---- 输入卡「MCP」钮的运行状态 ----
// 这一拍只写界面状态里的 mcpOn（true 在 / false 不在 / null 还不知道）；钮上的图标、弱化、提示由 composer/foot.jsx
// 按它画（tests/js/composer.test.mjs 钉着三态各自的样子）。不去页面上找那颗钮：它是 React 挂载之后才有的，
// 建面板那一刻的刷新找不到。

const STATE_LINE = '_HG.mcpOn = (j && j.ok) ? !!j.backend_url : null;';

test('按钮状态：后端运行中记成 true，未运行记成 false', async () => {
  let reply = DATA;
  const h = setup({ reply: () => reply });
  assert.equal(h.ctx._HG.mcpOn, undefined, '还没刷新过：没有这个状态');
  await h.run('mcpStateRefresh()');
  assert.deepEqual([h.ctx._HG.mcpOn, h.calls.fetch], [true, ['/api/ai/mcp_info']]);
  reply = { ok: true, backend_url: '' };
  await h.run('mcpStateRefresh()');
  assert.equal(h.ctx._HG.mcpOn, false, '应答是好的、后端地址空着：未运行');
  // 两头对接：这里写的键就是组件读的键
  assert.ok(SRC.includes(STATE_LINE));
  assert.match(read('web/js/harness/composer/foot.jsx'), /useUi\(store, 'mcpOn'\)/);
});

test('按钮状态：没取到状态时记成 null——界面标成弱化、提示写「状态未知」，不冒充「未运行」', async () => {
  for (const reply of [() => { throw new Error('net'); }, () => ({ ok: false }), () => null]) {
    const h = setup({ reply });
    await h.run('mcpStateRefresh()');
    assert.equal(h.ctx._HG.mcpOn, null, '取不到就是不知道');
  }
  // 对照（变异）：取不到状态记成「未运行」
  const bad = setup({ reply: () => null });
  assert.ok(CODE.includes(STATE_LINE), '对照的基准串过时了');
  vm.runInContext(cutFn('async function mcpStateRefresh()').replace(STATE_LINE, STATE_LINE.replace(': null;', ': false;')), bad.ctx);
  await bad.run('mcpStateRefresh()');
  assert.equal(bad.ctx._HG.mcpOn, false, '变异体：网络断了也说后端没在跑');
});

test('按钮状态：harness tab 不在（面板根节点已从页面上摘掉）就不发请求、不动状态', async () => {
  const h = setup({ reply: () => DATA, wrap: { isConnected: false } });
  h.ctx._HG.mcpOn = false;
  await h.run('mcpStateRefresh()');
  assert.deepEqual([h.calls.fetch.length, h.ctx._HG.mcpOn], [0, false]);
  h.ctx._hgWrap = null;
  await h.run('mcpStateRefresh()');
  assert.equal(h.calls.fetch.length, 0, '面板还没建出来时也不发');
  // 对照（变异）：不看面板在不在
  const bad = setup({ reply: () => DATA, wrap: { isConnected: false } });
  const guard = 'if (!_hgWrap || !_hgWrap.isConnected) return;';
  assert.ok(SRC.includes(guard), '对照的基准串过时了');
  vm.runInContext(cutFn('async function mcpStateRefresh()').replace(guard, ''), bad.ctx);
  await bad.run('mcpStateRefresh()');
  assert.equal(bad.calls.fetch.length, 1, '变异体：tab 不在也去问后端');
});
