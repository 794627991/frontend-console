// MCP 弹层（harness 输入卡「MCP」钮）。内容是 React 画的（pop/mcp.jsx），数据由宿主拉（mcp-pop.js 的 mcpPoll：弹层挂着时
// 每 5 秒一次、卸掉就停、页面不可见不发），经界面状态里的 mcpInfo / mcpSheet 交进来；贴着「MCP」钮开、窄窗口下不溢出
// 视口归 pop/pos.js 的 popPos。
//
// 三层：
//   · 纯函数：composer/model.js 的 mcpInfoView / mcpCallRows、pop/pos.js 的 popPos——直接加载真的模块
//   · 组件：对着样本渲染成 HTML 串（helpers/react-server.mjs，挂载之后的事一件不跑）
//   · 宿主：mcp-pop.js 的 mcpPopOpen / mcpPoll / mcpStateRefresh 从源码切出来放进 vm 真跑——轮询器、请求、弹层机制全给替身
// 钉住的行为：
//   · 弹层没开不建轮询器；开着时每拍写界面状态，数据没变不换引用；卸掉就停、再挂上补一拍
//   · 关掉再打开要重新检测：上一场留下的状态与签名都清掉，同样的数据也重新写
//   · 过期的那一拍（轮询停了）不动界面
//   · 按数据画：状态点、后端地址、两个计数、工具列表（描述转义）、最近调用（新的在上、失败的那条带 fail 类）
//   · 子页签「工具 / 最近调用」切换；每次打开回到「工具」
//   · 窄窗口：弹层比输入卡宽时以视口为界、仍贴着按钮，不被推到右边溢出；贴着的那颗钮被藏起来了当作不在页面上
//   · 打开那一刻清掉上一场的数据（弹层挂着的第一帧不画出上一次的列表与页签）
//   · 输入卡「MCP」钮的运行状态：运行中 / 未运行 / 状态未知三态，写进界面状态（钮由 React 画）
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { loadSource, web } from './helpers/load-web.mjs';
import { cut, mutant, readWeb } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const SRC = readWeb('harness/mcp-pop.js');
const MODEL = await web('harness/composer/model.js');
const POS_SRC = readWeb('harness/pop/pos.js');
const { popPos } = await web('harness/pop/pos.js');
const { McpPop } = await web('harness/pop/mcp.js');
const { createStore } = await web('core/store.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 从源码里切出一个顶层函数（到行首的右花括号为止）。 */
function cutFn(sig) {
  const a = SRC.indexOf(sig);
  assert.ok(a >= 0, 'harness/mcp-pop.js 里找不到 ' + sig);
  return SRC.slice(a, SRC.indexOf('\n}\n', a) + 3);
}

// 模块级状态声明从真实源码里切：手工复制一份的话，生产代码漏掉这些声明时测试仍然全绿
const DECL = "let _mcpPoll = null, _mcpSig = '';";
assert.ok(SRC.includes(DECL), 'harness/mcp-pop.js 里找不到模块级状态声明');

const CODE = [
  DECL,
  cutFn('function mcpPopOpen(anchor)'),
  cutFn('function mcpPoll(on)'),
  cutFn('async function mcpStateRefresh()'),
].join('\n');

/** 轮询器的替身：建出来不自己发，每一拍由测试手动调 fn(live)。 */
const fakePoller = (log) => (fn, opts) => {
  const p = { fn, opts, stops: 0, pokes: 0, stop() { this.stops++; }, poke() { this.pokes++; } };
  log.push(p);
  return p;
};

function setup({ reply = () => DATA, wrap = { isConnected: true }, visible = 'visible' } = {}) {
  const calls = { fetch: [], polls: [], open: [] };
  const ctx = {
    document: { visibilityState: visible },
    _HG: {}, nodes: { wrap }, _hgConn: { portId: 'harness:gui' },
    fetch: async (url) => { calls.fetch.push(url); return { json: async () => reply(url) }; },
    openPop: (kind, anchor) => { calls.open.push([kind, anchor]); },
    poller: fakePoller(calls.polls),
    tabSignal: () => 'SIG',
    mcpInfoView: MODEL.mcpInfoView,
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const tick = (live = true) => calls.polls.at(-1).fn(() => live);
  return { ctx, calls, run: (code) => vm.runInContext(code, ctx), tick };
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

const paint = (info, sheet = 'tools') => render(createElement(McpPop, {
  store: createStore({ mcpInfo: info, mcpSheet: sheet }), on: { mcpPoll() {}, mcpSheet() {} },
}));
const tabOpen = (html, kind) => {
  const a = html.indexOf('data-mcp-sheet="' + kind + '"');
  return html.slice(html.lastIndexOf('<button', a), a);
};

// ---------------------------------------------------------------- 宿主：轮询

test('弹层没开：不建轮询器、不发请求', () => {
  const h = setup();
  h.run('mcpPoll(false)');
  assert.deepEqual([h.calls.polls.length, h.calls.fetch.length], [0, 0]);
});

test('弹层挂上：建一个 5 秒的轮询器，信号取标签页的、页面可见才发；先把上一场的状态清掉', () => {
  const h = setup();
  h.ctx._HG.mcpInfo = { on: true };
  h.ctx._HG.mcpSheet = 'calls';
  h.run('mcpPoll(true)');
  assert.equal(h.calls.polls.length, 1);
  const p = h.calls.polls[0];
  assert.deepEqual([p.opts.ms, p.opts.signal, p.opts.visible()], [5000, 'SIG', true]);
  const hid = setup({ visible: 'hidden' });
  hid.run('mcpPoll(true)');
  assert.equal(hid.calls.polls[0].opts.visible(), false, '页面藏着不发');
  assert.deepEqual([h.ctx._HG.mcpInfo, h.ctx._HG.mcpSheet], [null, 'tools'], '上一场留下的状态不带进来');
});

test('一拍回来：写进界面状态的是视图模型——后端在不在、地址、工具、最近调用', async () => {
  const h = setup();
  h.run('mcpPoll(true)');
  await h.tick();
  const v = h.ctx._HG.mcpInfo;
  assert.deepEqual(h.calls.fetch, ['/api/ai/mcp_info']);
  assert.deepEqual([v.on, v.url, v.tools.length], [true, 'http://127.0.0.1:5167', 2]);
  assert.deepEqual(v.calls.map((c) => [c.tool, c.args, c.ok]), [['search_document', 'q=x', false], ['open_document', 'a.docx', true]],
    '新的在上');
  // 接口没给可用数据：不写（弹层接着写「检测中…」）
  for (const reply of [() => null, () => ({ ok: false })]) {
    const bad = setup({ reply });
    bad.run('mcpPoll(true)');
    await bad.tick();
    assert.equal(bad.ctx._HG.mcpInfo, null, '取不到就是没写');
  }
});

test('过期的那一拍不动界面（轮询已经停了、或者后面又发过一拍）', async () => {
  const h = setup();
  h.run('mcpPoll(true)');
  await h.tick(false);
  assert.equal(h.ctx._HG.mcpInfo, null);
});

test('数据没变不换引用（组件不重画），变了才换', async () => {
  let data = DATA;
  const h = setup({ reply: () => data });
  h.run('mcpPoll(true)');
  await h.tick();
  const one = h.ctx._HG.mcpInfo;
  await h.tick();
  await h.tick();
  assert.equal(h.ctx._HG.mcpInfo, one, '同样的数据不该换引用');
  data = { ...DATA, tools: DATA.tools.concat([{ name: 'new_tool', desc: '' }]) };
  await h.tick();
  assert.notEqual(h.ctx._HG.mcpInfo, one, '工具多了一个：换引用');
  assert.equal(h.ctx._HG.mcpInfo.tools.length, 3);
});

test('卸掉就停；停了之后再挂上：重新检测——上一场的状态与签名都清掉，同样的数据也重新写', async () => {
  const h = setup();
  h.run('mcpPoll(true)');
  await h.tick();
  const p = h.calls.polls[0];
  const first = h.ctx._HG.mcpInfo;
  h.run('mcpPoll(false)');
  assert.equal(p.stops, 1, '卸掉时停轮询器');
  h.run('mcpPoll(true)');
  const q = h.calls.polls[1];
  assert.notEqual(q, p, '停了之后再挂是一个新的轮询器');
  assert.equal(h.ctx._HG.mcpInfo, null, '先清掉：关着的时候后端起没起过，要重新检测');
  await h.tick();
  assert.ok(h.ctx._HG.mcpInfo && h.ctx._HG.mcpInfo !== first, '同样的数据也重新写（不被签名跳过）');
  // 挂着的时候再挂：不新建，补一拍
  h.run('mcpPoll(true)');
  assert.deepEqual([h.calls.polls.length, q.pokes], [2, 1]);
});

// ---------------------------------------------------------------- 组件

test('组件按数据画：状态点、后端地址、两个计数、工具列表（描述转义）、最近调用新的在上、失败的那条带 fail 类', () => {
  const html = paint(MODEL.mcpInfoView(DATA));
  assert.ok(html.includes('<span class="dot on" data-mcp-dot="true"></span>'), html);
  assert.ok(html.includes('<span data-mcp-text="true">MCP 后端运行中</span>'));
  assert.ok(html.includes('<div class="mcp-mono" data-mcp-url="true">http://127.0.0.1:5167</div>'));
  assert.ok(html.includes('<span class="count" data-mcp-tools-n="">2</span>'), '两个工具');
  assert.ok(html.includes('<span class="count" data-mcp-calls-n="">2</span>'), '两次调用');
  assert.ok(html.includes('<span class="tname">open_document</span><span class="tdesc">在右侧文档面板打开 &lt;文档&gt;</span>'),
    '描述要转义');
  const list = html.slice(html.indexOf('data-mcp-calls="true"'));
  assert.ok(list.indexOf('search_document') < list.indexOf('open_document'), '新的在上：' + list);
  assert.equal((list.match(/mcp-call ok/g) || []).length, 1);
  assert.equal((list.match(/mcp-call fail/g) || []).length, 1);
});

test('后端没在跑：状态点灭、地址给占位说明、调用列表写「暂无调用记录」；没取到数据时各处写占位', () => {
  const html = paint(MODEL.mcpInfoView({ ok: true, backend_url: '', tools: [], recent_calls: [] }));
  assert.ok(html.includes('<span class="dot" data-mcp-dot="true"></span>'), html);
  assert.ok(html.includes('MCP 后端未运行'));
  assert.match(html, /endpoint\.json 未找到/);
  assert.match(html, /暂无调用记录/);
  const wait = paint(null);
  assert.ok(wait.includes('检测中…') && wait.includes('<div class="mcp-mono" data-mcp-url="true">—</div>'), wait);
  assert.ok(wait.includes('<span class="count" data-mcp-tools-n=""></span>'), '工具数还没到：空着');
  assert.ok(wait.includes('<span class="count" data-mcp-calls-n="">0</span>'));
  assert.match(wait, /data-mcp-tools="true">—</, '列表里是占位');
});

test('子页签「工具 / 最近调用」：开着哪个，哪个页签与面板带 active；点了经 on.mcpSheet 交回宿主', () => {
  const info = MODEL.mcpInfoView(DATA);
  const tools = paint(info, 'tools'), calls = paint(info, 'calls');
  assert.match(tabOpen(tools, 'tools'), /mcp-sheet-tab active"/);
  assert.doesNotMatch(tabOpen(tools, 'calls'), / active"/);
  assert.match(tabOpen(calls, 'calls'), /mcp-sheet-tab active"/);
  assert.doesNotMatch(tabOpen(calls, 'tools'), / active"/);
  assert.match(tools, /mcp-sheet-pane active" data-mcp-pane="tools"/);
  assert.match(tools, /mcp-sheet-pane" data-mcp-pane="calls"/);
  assert.match(calls, /mcp-sheet-pane active" data-mcp-pane="calls"/);
  // 页签是按钮，组件不自己改界面状态
  assert.match(readWeb('harness/pop/mcp.jsx'), /onClick=\{\(\) => on\.mcpSheet\(kind\)\}/);
});

// ---------------------------------------------------------------- 纯函数

test('mcpCallRows：最多 20 条、新的在上、时刻写成时:分:秒、入参缺着是空串', () => {
  const rows = MODEL.mcpCallRows(Array.from({ length: 25 }, (_, i) => ({ ts: 1700000000 + i, tool: 't' + i })));
  assert.deepEqual([rows.length, rows[0].tool, rows[19].tool], [20, 't24', 't5']);
  assert.deepEqual([rows[0].args, rows[0].ok], ['', false]);
  const one = MODEL.mcpCallRows([{ ts: 1700000000, tool: 'x', args: 'a', ok: 1 }]);
  assert.deepEqual([one[0].ts, one[0].ok], [new Date(1700000000 * 1000).toTimeString().slice(0, 8), true]);
  assert.deepEqual(MODEL.mcpCallRows(null), []);
});

test('窄窗口：弹层比输入卡宽时以视口为界、仍贴着按钮，不被推到右边溢出；贴着的那颗钮被藏起来了当作不在页面上', async () => {
  // 锚点是「⋯」按钮：视口 x=320；参照盒 card-wrap 左缘 279、宽 175（窄模式下只有这么宽）；弹层宽 504
  const box = { left: 279, width: 175, bottom: 700 };
  const anchor = { left: 320, top: 669, width: 28, height: 28 };
  // 视口 520：装不下，按视口夹 → 520 - 6 - 504 = 10，相对参照盒 10 - 279 = -269
  assert.deepEqual(popPos('mcp', box, anchor, null, 504, { w: 520 }), { left: -269, bottom: 37 });
  // 宽屏 1280：按钮左缘 320 就是答案（320 - 279 = 41）
  assert.equal(popPos('mcp', box, anchor, null, 504, { w: 1280 }).left, 41);
  // 参照盒装得下时：左缘对齐按钮，右边留 6，不小于 6
  const wide = { left: 279, width: 700, bottom: 700 };
  assert.equal(popPos('perm', wide, { left: 900, top: 669, width: 28, height: 28 }, null, 240, { w: 1280 }).left, 454, '900 - 279 与 700 - 240 - 6 取小');
  assert.equal(popPos('perm', wide, { left: 100, top: 669, width: 28, height: 28 }, null, 240, { w: 1280 }).left, 6);
  // 锚点已经不在页面上：按参照盒左下角贴边开
  assert.deepEqual(popPos('perm', wide, null, null, 240, { w: 1280 }), { left: 6, bottom: 6 });
  // 锚点被藏起来了（窄屏下那颗 chip 收进「⋯」菜单）：矩形宽高都是 0，同样当作不在页面上——照 0 去算，弹层会贴着参照盒
  // 的另一头、底边跑到参照盒上缘之外
  const hidden = { left: 900, top: 669, width: 0, height: 0 };
  assert.deepEqual(popPos('perm', wide, hidden, null, 240, { w: 1280 }), { left: 6, bottom: 6 });
  assert.deepEqual(popPos('mcp', box, { left: 320, top: 669, width: 0, height: 0 }, null, 504, { w: 520 }), { left: -269, bottom: 6 });
  // 对照（变异）：被藏起来的锚点照 0 去算
  const rule = cut(POS_SRC, 'if (anchor && !(anchor.width', 'anchor = null;');
  const { popPos: bad } = await loadSource(mutant(POS_SRC, rule, '') + '\n// pos-hidden\n', 'harness/pop/pos.js');
  assert.deepEqual(bad('perm', wide, hidden, null, 240, { w: 1280 }), { left: 454, bottom: 37 }, '变异体：贴着看不见的那颗钮开了');
  assert.equal(bad('mcp', box, { left: 320, top: 669, width: 0, height: 0 }, null, 504, { w: 520 }).bottom, 37,
    '变异体：底边跑到了参照盒上缘之外');
  // 斜杠菜单：与输入区同宽、贴着输入区上缘
  const stack = { left: 300, width: 400, top: 620 };
  assert.deepEqual(popPos('slash', wide, anchor, stack, 0, { w: 1280 }), { left: 21, width: 400, bottom: 86 });
  assert.equal(popPos('slash', wide, anchor, null, 0, { w: 1280 }), null, '量不到输入区就不定位');
});

// ---------------------------------------------------------------- 宿主：开关与入口

test('打开弹层：贴着「MCP」钮开；打开那一刻清掉上一场的数据；没有锚点时什么都不做；弹层机制是静态导入的契约', () => {
  const h = setup();
  const anchor = { id: 'chip' };
  h.ctx.__anchor = anchor;
  h.ctx._HG.mcpInfo = { on: true };
  h.ctx._HG.mcpSheet = 'calls';
  h.run('mcpPopOpen(__anchor)');
  assert.deepEqual(h.calls.open, [['mcp', anchor]]);
  // 上一场的数据不带进第一帧：数据轮询是组件挂上之后才开始的，等到那儿再清就晚一拍
  assert.deepEqual([h.ctx._HG.mcpInfo, h.ctx._HG.mcpSheet], [null, 'tools']);
  h.run('mcpPopOpen(null)');
  assert.equal(h.calls.open.length, 1, '没有锚点不开');
  assert.match(SRC, /import \{ openPop \} from '\.\/input-fx\.js';/);
  assert.doesNotMatch(SRC, /typeof openPop/);
  // 对照（变异）：打开时不清上一场的数据（列表与页签各去掉一处）
  for (const [from, to, want] of [['_HG.mcpInfo = null;', 'void 0;', [true, 'tools']],
                                  ["_HG.mcpSheet = 'tools';", 'void 0;', [null, 'calls']]]) {
    const bad = setup();
    bad.ctx.__anchor = anchor;
    bad.ctx._HG.mcpInfo = { on: true };
    bad.ctx._HG.mcpSheet = 'calls';
    vm.runInContext(mutant(cutFn('function mcpPopOpen(anchor)'), from, to), bad.ctx);
    bad.run('mcpPopOpen(__anchor)');
    assert.deepEqual([bad.ctx._HG.mcpInfo && bad.ctx._HG.mcpInfo.on, bad.ctx._HG.mcpSheet, bad.calls.open.length], [...want, 1], '变异体：' + from);
  }
});

// ---------------------------------------------------------------- 输入卡「MCP」钮的运行状态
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
  assert.match(readWeb('harness/composer/foot.jsx'), /useUi\(store, 'mcpOn'\)/);
});

test('按钮状态：没取到状态时记成 null——界面标成弱化、提示写「状态未知」，不冒充「未运行」', async () => {
  for (const reply of [() => { throw new Error('net'); }, () => ({ ok: false }), () => null]) {
    const h = setup({ reply });
    await h.run('mcpStateRefresh()');
    assert.equal(h.ctx._HG.mcpOn, null, '取不到就是不知道');
  }
  // 对照（变异）：取不到状态记成「未运行」
  const bad = setup({ reply: () => null });
  const fn = cutFn('async function mcpStateRefresh()');
  assert.ok(fn.includes(STATE_LINE), '对照的基准串过时了');
  vm.runInContext(fn.replace(STATE_LINE, STATE_LINE.replace(': null;', ': false;')), bad.ctx);
  await bad.run('mcpStateRefresh()');
  assert.equal(bad.ctx._HG.mcpOn, false, '变异体：网络断了也说后端没在跑');
});

test('按钮状态：harness tab 不在（面板根节点已从页面上摘掉）就不发请求、不动状态', async () => {
  const h = setup({ wrap: { isConnected: false } });
  h.ctx._HG.mcpOn = false;
  await h.run('mcpStateRefresh()');
  assert.deepEqual([h.calls.fetch.length, h.ctx._HG.mcpOn], [0, false]);
  h.ctx.nodes.wrap = null;
  await h.run('mcpStateRefresh()');
  assert.equal(h.calls.fetch.length, 0, '面板还没建出来时也不发');
  // 对照（变异）：不看面板在不在
  const bad = setup({ wrap: { isConnected: false } });
  const guard = 'if (!nodes.wrap || !nodes.wrap.isConnected) return;';
  const fn = cutFn('async function mcpStateRefresh()');
  assert.ok(fn.includes(guard), '对照的基准串过时了');
  vm.runInContext(fn.replace(guard, ''), bad.ctx);
  await bad.run('mcpStateRefresh()');
  assert.equal(bad.calls.fetch.length, 1, '变异体：tab 不在也去问后端');
});
