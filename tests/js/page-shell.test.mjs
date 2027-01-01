// 会话页骨架（page/frame.jsx 的 PageFrame）与随它迁出来的几件：page/welcome.jsx（欢迎页）、page/syscards.jsx（斜杠命令
// 本地结果卡）、page/ctxmenu.jsx（右键引用菜单）、page/recover.jsx（恢复会话模态）；节点表 domrefs.js 与只剩非 DOM
// 共享状态的 state.js；main.js 的 pageOn.node 分派与右键引用入口；sessions/chatctl 写欢迎页与系统卡的状态；回归页的
// 别名；流挂宿主时只摘自己的 .fl-root。
//
// 骨架的子组件在这里全部换成占位（各自在别的测试里量）——这里量骨架本身：槽容器、类名、data-hg-* 位、初始隐藏、
// 槽里画的是哪个组件、按状态画的三块。每条带变异对照。桩 hooks 只登记 effect、不模拟依赖比较——依赖数组由各用例直接断言。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { cut, mutant } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8').replace(/\r\n/g, '\n');
const MAIN = read('harness/main.js');
const FRAME = read('harness/page/frame.js');
const { createElement } = await import('react');
const render = await serverRenderer();
const { createStore } = await web('core/store.js');

/** 骨架的子组件换成占位：画出来带 data-stub 与收到的 props 的键名（谁只收到 store、谁还收到 on 一眼可见）。 */
const stub = (names) => "import { createElement as h } from 'react';\n" + names.map((n) =>
  `export const ${n} = (p) => h('i', { 'data-stub': '${n}', 'data-keys': Object.keys(p || {}).sort().join(',') });`).join('\n');
for (const [rel, names] of [
  ['harness/composer/side.js', ['SideList', 'SideSearch']],
  ['harness/composer/topbar.js', ['TaskPanelBtn', 'TopHead', 'TopState']],
  ['harness/composer/foot.js', ['Foot']],
  ['harness/composer/queue.js', ['QueueBar']],
  ['harness/composer/upper.js', ['AttBar', 'Head', 'QuoteBar']],
  ['harness/composer/overlay.js', ['InputOverlay']],
  ['harness/pop/mention.js', ['MentionDrop']],
  ['harness/pop/layer.js', ['PopLayer']],
  ['harness/ask/card.js', ['AskDock']],
  ['harness/composer/jumpbtm.js', ['JumpBtm']],
  ['harness/capsule/capsule.js', ['Capsule']],
  ['harness/subpane/tabs.js', ['SubTabs']],
]) stubWeb(rel, stub(names));

const { PageFrame } = await web('harness/page/frame.js');
const { Welcome } = await web('harness/page/welcome.js');
const { SysCards } = await web('harness/page/syscards.js');
const { CtxMenu } = await web('harness/page/ctxmenu.js');
const { RecoverModal } = await web('harness/page/recover.js');

/** 页面状态仓库（真 core/store.js）：按状态画的那几块的初值都在这里。 */
const uiOf = (patch) => createStore(Object.assign({ welcome: false, sysCards: [], ctxMenu: null,
  proxy: { txt: '检测中…', cls: '' } }, patch || {}));
const anyOn = () => new Proxy({}, { get: (o, k) => (typeof k === 'string' ? (...a) => {} : undefined) });
const page = (store) => render(createElement(PageFrame, { store, on: anyOn() }));

test('PageFrame：整棵 .hg 的槽、类名、data-hg-* 位都在；初始该藏的都藏着；槽里画的是对应组件', async () => {
  const html = page(uiOf());
  for (const cls of ['hg', 'hg-side', 'hg-side-head', 'hg-search-wrap', 'hg-sessions', 'hg-side-extras',
    'hg-main', 'hg-top', 'hg-flowwrap', 'hg-rail', 'hg-flow', 'hg-card-wrap', 'hg-input-card', 'hg-input-stack',
    'hg-subpane', 'hg-sub-resizer', 'hg-sub-wrap', 'hg-sub-head', 'hg-sub-tabs', 'hg-sub-x', 'hg-sub-body']) {
    assert.ok(html.includes('class="' + cls + '"') || html.includes('class="' + cls + ' '), '骨架里缺类名：' + cls);
  }
  for (const k of ['data-hg-new', 'data-hg-recover', 'data-hg-searchwrap', 'data-hg-sessions',
    'data-hg-skills-btn', 'data-hg-proxy-btn', 'data-hg-proxy-state', 'data-hg-side-extras', 'data-hg-tophead',
    'data-hg-toppanel', 'data-hg-topstate', 'data-hg-rail', 'data-hg-flow', 'data-hg-jumpslot', 'data-hg-capslot',
    'data-hg-cardwrap', 'data-hg-queuebar', 'data-hg-quotebar', 'data-hg-attbar', 'data-hg-askslot', 'data-hg-head', 'data-hg-overlay',
    'data-hg-input', 'data-hg-mention', 'data-hg-foot', 'data-hg-popslot', 'data-hg-subpane', 'data-hg-subres',
    'data-hg-subtabs', 'data-hg-subx', 'data-hg-subbody', 'data-hg-file']) {
    assert.ok(html.includes(k + '='), '骨架里缺节点位：' + k);
  }
  // 初始隐藏：右侧分屏、隐藏的文件框。标题行里不再有成员 tab 条那一层（团队机制已删）
  assert.ok(!html.includes('hg-mtabs'), '标题行里没有成员 tab 条');
  assert.match(html, /class="hg-subpane" data-hg-subpane="true" style="display:none"/);
  assert.match(html, /<input type="file" data-hg-file="true" multiple="" style="display:none" name="hg_file"\/>/);
  assert.match(html, /<textarea name="hg_input" class="hg-input" data-hg-input="true" rows="1"/);
  // 槽里画的是对应的组件：谁只收 store、谁还收 on（任务管理入口只收 on）
  for (const [comp, keys] of [['SideSearch', 'store'], ['SideList', 'store'], ['TopHead', 'store'], ['TopState', 'store'],
    ['TaskPanelBtn', 'on'], ['Head', 'on,store'], ['AttBar', 'on,store'], ['QuoteBar', 'on,store'], ['Foot', 'on,store'],
    ['QueueBar', 'on,store'], ['AskDock', 'on,store'], ['InputOverlay', 'on,store'], ['MentionDrop', 'on,store'],
    ['PopLayer', 'on,store'], ['Capsule', 'on,store'], ['SubTabs', 'on,store']]) {
    assert.ok(html.includes('<i data-stub="' + comp + '" data-keys="' + keys + '"></i>'), comp + ' 没画在槽里 / 收到的入口不对');
  }
  // 任务管理入口排在状态词前面（标题行的最右两格）
  assert.match(html, /data-hg-toppanel="true"><i data-stub="TaskPanelBtn"[^>]*><\/i><\/div><div data-hg-topstate="true">/);
  // 「回到最新」钮要等流容器挂上（flowEl 由 ref 回调交回）才建
  assert.ok(!html.includes('data-stub="JumpBtm"'), '流容器还没挂上就有回底钮');
  for (const t of ['新建会话', '恢复会话', '技能仓库', 'Proxy']) assert.ok(html.includes(t), '按钮文案：' + t);
  // 槽与组件的相邻关系：槽容器里直接就是那个组件（没有旧模板那层手工节点）
  assert.match(html, /data-hg-head="true"><i data-stub="Head"/);
  assert.match(html, /data-hg-askslot="true"><i data-stub="AskDock"/);
  assert.match(html, /data-hg-queuebar="true"><i data-stub="QueueBar"/);
  assert.match(html, /data-hg-subtabs="true"><i data-stub="SubTabs"/);
  // 对照（变异）：把提问卡的槽清空——槽还在，组件没了
  const bad = await loadSource(mutant(FRAME, 'children: /* @__PURE__ */ jsx(AskDock, { store, on })', 'children: null'),
    'harness/page/frame.js');
  const badHtml = render(createElement(bad.PageFrame, { store: uiOf(), on: anyOn() }));
  assert.ok(badHtml.includes('data-hg-askslot') && !badHtml.includes('data-stub="AskDock"'),
    '变异体：槽空了，正面断言应报');
});

test('左栏底部的 Proxy 钮：状态文案与类从界面状态 proxy 来；状态还没拉到时显示「检测中…」', async () => {
  assert.match(page(uiOf({ proxy: { txt: '· 运行中', cls: ' on' } })),
    /<span class="hg-proxy-state on" data-hg-proxy-state="true">· 运行中<\/span>/);
  assert.match(page(uiOf({ proxy: { txt: '· 未运行', cls: ' off' } })),
    /<span class="hg-proxy-state off" data-hg-proxy-state="true">· 未运行<\/span>/);
  assert.match(page(uiOf({ proxy: null })),
    /<span class="hg-proxy-state" data-hg-proxy-state="true">检测中…<\/span>/, '还没状态时如实写「检测中…」');
  // 对照（变异）：不读状态（写死空）——状态变了钮不变
  const bad = await loadSource(mutant(FRAME, 'const proxy = useUi(store, "proxy");', 'const proxy = null;'),
    'harness/page/frame.js');
  const b = render(createElement(bad.PageFrame, { store: uiOf({ proxy: { txt: '· 运行中', cls: ' on' } }), on: anyOn() }));
  assert.ok(!b.includes('· 运行中'), '变异体：不读状态，正面断言应报');
});

test('焦点在子代理详情上：消息流右上不再画会话动态胶囊——它说的是主会话的事，摆在子代理的过程旁边是错位的（用户拍板「这两去掉吧，多余了」）；主会话下照画', async () => {
  const slotOf = (html) => { const i = html.indexOf('data-hg-capslot'); return html.slice(i, html.indexOf('</div>', i)); };
  const focused = page(uiOf({ focusSub: { key: 'a1', type: '通用子代理', label: '通用子代理', desc: '看一圈' } }));
  assert.ok(focused.includes('data-hg-capslot'), '槽还在（胶囊以后的宿主还认这个位置）');
  assert.ok(!slotOf(focused).includes('data-stub="Capsule"'), '焦点视图里槽是空的：' + slotOf(focused));
  assert.ok(slotOf(page(uiOf())).includes('data-stub="Capsule"'), '主会话下胶囊照画（它是右侧分屏的开关）');
  // 对照（变异）：胶囊不看焦点恒画——上面那条要红（骨架测试读的是转译产物，变异串照产物的写法）
  const bad = await loadSource(mutant(FRAME, 'children: focusSub ? null : /* @__PURE__ */ jsx(Capsule, { store, on })',
    'children: /* @__PURE__ */ jsx(Capsule, { store, on })'), 'harness/page/frame.js');
  assert.ok(slotOf(render(createElement(bad.PageFrame, { store: uiOf({ focusSub: { key: 'a1' } }), on: anyOn() }))).includes('data-stub="Capsule"'),
    '变异体：焦点视图里胶囊又画出来了');
});

test('焦点在子代理详情上：输入卡只藏不卸——卡壳打上「不显示」的标记，卡里的组件与输入框节点都还在（用户拍板「要不子代理就不显示这个好了」；卸了输入框，主会话回去就没处接线）；主会话下没有标记', async () => {
  const wrapTag = (html) => { const i = html.indexOf('data-hg-cardwrap'); return html.slice(i, html.indexOf('>', i)); };
  const focus = { focusSub: { key: 'a1', type: '通用子代理', label: '通用子代理', desc: '看一圈' } };
  const main = page(uiOf()), focused = page(uiOf(focus));
  assert.ok(!wrapTag(main).includes('data-hg-cardoff'), '主会话下卡壳没有标记');
  assert.ok(/data-hg-cardoff="1"/.test(wrapTag(focused)), '焦点视图里卡壳带标记：' + wrapTag(focused));
  // 只藏不卸：卡里的八个组件与输入框节点都在（样式按标记藏）
  const inside = focused.slice(focused.indexOf('data-hg-cardwrap'));
  for (const comp of ['QueueBar', 'QuoteBar', 'AttBar', 'AskDock', 'Head', 'InputOverlay', 'MentionDrop', 'Foot']) {
    assert.ok(inside.includes('data-stub="' + comp + '"'), '焦点视图里卡里的 ' + comp + ' 被卸了');
  }
  assert.match(inside, /<textarea[^>]*data-hg-input="true"/, '输入框节点还在');
  assert.match(inside, /<textarea[^>]*disabled=""/, '焦点视图里输入框是禁用的');
  // 样式按标记藏的是哪几块；提问卡槽只在空的时候藏（子代理也会向用户提问）
  const css = fs.readFileSync(path.join(projectRoot, 'web', 'style', 'harness.css'), 'utf8');
  for (const sel of ['.hg-card-wrap[data-hg-cardoff] [data-hg-queuebar]', '.hg-card-wrap[data-hg-cardoff] [data-hg-quotebar]',
    '.hg-card-wrap[data-hg-cardoff] [data-hg-attbar]', '.hg-card-wrap[data-hg-cardoff] [data-hg-head]',
    '.hg-card-wrap[data-hg-cardoff] .hg-input-stack', '.hg-card-wrap[data-hg-cardoff] [data-hg-mention]',
    '.hg-card-wrap[data-hg-cardoff] [data-hg-foot]']) {
    assert.ok(css.includes(sel), '样式里缺：' + sel);
  }
  assert.ok(css.includes('.hg-card-wrap[data-hg-cardoff] [data-hg-askslot]:empty'), '空的提问卡槽才藏');
  assert.ok(!/\.hg-card-wrap\[data-hg-cardoff\] \[data-hg-askslot\] \{/.test(css), '提问卡槽有卡时不藏');
  // 对照（变异一）：标记不看焦点恒打——「主会话下没有标记」要红
  const always = await loadSource(mutant(FRAME, '"data-hg-cardoff": focusSub ? "1" : void 0,', '"data-hg-cardoff": "1",'),
    'harness/page/frame.js');
  assert.ok(wrapTag(render(createElement(always.PageFrame, { store: uiOf(), on: anyOn() }))).includes('data-hg-cardoff'),
    '变异体：主会话下也打了标记');
  // 对照（变异二）：焦点视图下卡里的内容改成不渲染（一开始写错的那种——卸了输入框，主会话回去就没处接线）——
  // 「卡里的组件都还在」要红
  const noQueue = await loadSource(mutant(FRAME, '"data-hg-queuebar": true, children: /* @__PURE__ */ jsx(QueueBar, { store, on })',
    '"data-hg-queuebar": true, children: focusSub ? null : /* @__PURE__ */ jsx(QueueBar, { store, on })'), 'harness/page/frame.js');
  const noQueueHtml = render(createElement(noQueue.PageFrame, { store: uiOf(focus), on: anyOn() }));
  assert.ok(!noQueueHtml.slice(noQueueHtml.indexOf('data-hg-cardwrap')).includes('data-stub="QueueBar"'),
    '变异体：焦点视图里卡里的排队条被卸了');
  assert.ok(render(createElement(noQueue.PageFrame, { store: uiOf(), on: anyOn() })).includes('data-stub="QueueBar"'),
    '变异体只在焦点视图里卸：主会话下照画（对照没跑偏）');
});

test('消息区里的两块按状态画：没有会话时画欢迎页；斜杠命令的结果卡排在流容器里，空列表不画', async () => {
  const w = page(uiOf({ welcome: true }));
  assert.ok(w.includes('class="hg-welcome"') && w.includes('你好，我是 AI 助手'), '欢迎页画在流容器里');
  assert.ok(!w.includes('h-syscard'), '没有卡就不画卡');
  const c = page(uiOf({ welcome: false, sysCards: [{ title: '内建命令（本地执行，不进入对话）', rows: [['/help', '看帮助'], ['/clear', '清空']] }] }));
  assert.ok(!c.includes('class="hg-welcome"'), '有卡时欢迎页不在');
  assert.match(c, /<div class="h-syscard"><div class="h-syscard-t">内建命令（本地执行，不进入对话）<\/div>/);
  assert.equal((c.match(/class="h-syscard-r"/g) || []).length, 2);
  assert.ok(c.includes('<b>/help</b><span>看帮助</span>') && c.includes('<b>/clear</b><span>清空</span>'));
  // 欢迎页自己的内容：标题、说明都在
  const wh = render(createElement(Welcome));
  assert.ok(wh.includes('你好，我是 AI 助手') && wh.includes('直接输入开始新对话'));
  // 系统卡组件：空列表什么都不画；没有 rows 的卡只有标题
  assert.equal(render(createElement(SysCards, { list: [] })), '');
  assert.equal(render(createElement(SysCards, { list: null })), '');
  assert.ok(render(createElement(SysCards, { list: [{ title: 'T' }] })).includes('<div class="h-syscard-t">T</div>'));
  // 对照（变异）：系统卡不画行
  const badSys = await loadSource(mutant(read('harness/page/syscards.js'), '(c.rows || []).map(', '[].map('),
    'harness/page/syscards.js');
  const bs = render(createElement(badSys.SysCards, { list: [{ title: 'T', rows: [['a', 'b']] }] }));
  assert.ok(bs.includes('h-syscard-t') && !bs.includes('h-syscard-r'), '变异体：卡画出来了但行没了，正面断言应报');
});

test('右键引用菜单：状态里有菜单才画（fixed 贴鼠标）、一颗「引用此消息」钮；没有就不占位', async () => {
  assert.ok(!page(uiOf({ ctxMenu: null })).includes('hg-ctxmenu'));
  const on = page(uiOf({ ctxMenu: { x: 12, y: 34, who: '我', text: '原文' } }));
  assert.match(on, /<div class="hg-ctxmenu" style="position:fixed;left:[^"]*;top:[^"]*">/);
  assert.ok(on.includes('data-hg-ctx-quote="true"') && on.includes('❝ 引用此消息'));
  assert.equal(render(createElement(CtxMenu, { store: uiOf({ ctxMenu: null }), on: anyOn() })), '');
  const one = render(createElement(CtxMenu, { store: uiOf({ ctxMenu: { x: 1, y: 2, who: 'AI', text: 't' } }), on: anyOn() }));
  assert.ok(one.includes('class="hg-ctxmenu"'));
  // 对照（变异）：不读状态（写死 null）——菜单开着也不画
  const bad = await loadSource(mutant(read('harness/page/ctxmenu.js'), 'const m = useUi(store, "ctxMenu");', 'const m = null;'),
    'harness/page/ctxmenu.js');
  assert.equal(render(createElement(bad.CtxMenu, { store: uiOf({ ctxMenu: { x: 1, y: 2, who: 'AI', text: 't' } }), on: anyOn() })), '');
});

// CtxMenu 的 effect 真跑：react 的 hooks 与 jsx-runtime 换成桩，把组件调成对象树、手动跑 effect 与事件。
const CTX_HOOKS = 'data:text/javascript,' + encodeURIComponent(`
export const S = { effects: [], layouts: [], states: [], refs: [], i: 0 };
export function useState(v) { const i = S.i++; if (i >= S.states.length) S.states.push(typeof v === 'function' ? v() : v); return [S.states[i], (x) => { S.states[i] = x; }]; }
export function useRef(v) { const r = { current: v }; S.refs.push(r); return r; }
export function useEffect(fn, deps) { S.effects.push({ fn, deps }); }
export function useLayoutEffect(fn, deps) { S.layouts.push({ fn, deps }); }
`);
const CTX_JSX = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\nexport const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
const CTX_UI = 'data:text/javascript,' + encodeURIComponent('export function useUi(store, key) { return store.get()[key]; }');
const CTX_S = (await import(CTX_HOOKS)).S;
/** 对象树遍历（jsx 桩产出的 {type, props}）：函数 type 先展开（骨架自己的组件 / 桩子组件），字符串 type 检查 props 再走 children。 */
const walkEl = (node, fn) => {
  if (node == null || typeof node === 'boolean' || typeof node === 'string' || typeof node === 'number') return;
  if (Array.isArray(node)) { node.forEach((x) => walkEl(x, fn)); return; }
  if (typeof node !== 'object') return;
  if (typeof node.type === 'function') { walkEl(node.type(node.props || {}), fn); return; }
  fn(node);
  if (node.props) walkEl(node.props.children, fn);
};
const findEls = (tree, pred) => { const out = []; walkEl(tree, (n) => { if (pred(n)) out.push(n); }); return out; };
async function ctxMenuStub(mut) {
  let src = mut ? mutant(read('harness/page/ctxmenu.js'), mut[0], mut[1]) : read('harness/page/ctxmenu.js');
  src = src.replace('"react/jsx-runtime"', JSON.stringify(CTX_JSX)).replace('"react"', JSON.stringify(CTX_HOOKS))
    .replace('"../useui.js"', JSON.stringify(CTX_UI));
  return (await loadSource(src + '\n// ' + Math.random() + '\n', 'harness/page/ctxmenu.js')).CtxMenu;
}

test('右键引用菜单的 effect 真跑：0ms 后挂 mousedown / resize / keydown(Esc)；点外面 / 缩放 / Esc 调 ctxClose、Esc 拦下 propagation；点菜单里面不关；卸载摘净监听', async () => {
  const mkTarget = () => ({ ls: new Map(),
    addEventListener(t, fn, cap) { if (!this.ls.has(t)) this.ls.set(t, []); this.ls.get(t).push([fn, cap]); },
    removeEventListener(t, fn) { const a = this.ls.get(t) || []; const i = a.findIndex((x) => x[0] === fn); if (i >= 0) a.splice(i, 1); },
    fire(t, ev) { for (const [fn] of [...(this.ls.get(t) || [])]) fn(ev); }, count(t) { return (this.ls.get(t) || []).length; } });
  const doc = mkTarget(), win = mkTarget();
  const prevDoc = globalThis.document, prevWin = globalThis.window;
  globalThis.document = doc; globalThis.window = win;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const MENU = { x: 5, y: 6, who: '我', text: '原文' };
  const store = { get: () => ({ ctxMenu: MENU }) };
  const boot = async (mut) => {
    CTX_S.effects.length = 0; CTX_S.layouts.length = 0; CTX_S.refs.length = 0; CTX_S.states.length = 0; CTX_S.i = 0;
    doc.ls.clear(); win.ls.clear();
    const calls = [];
    const on = { ctxClose: () => calls.push('close'), ctxQuote: () => calls.push('quote') };
    const CtxMenu = await ctxMenuStub(mut);
    const tree = CtxMenu({ store, on });
    return { calls, on, tree, CtxMenu };
  };
  try {
    const { calls, tree } = await boot();
    assert.equal(tree.props.className, 'hg-ctxmenu');
    const btn = tree.props.children;
    assert.equal(btn.props['data-hg-ctx-quote'], true);
    btn.props.onClick();
    assert.deepEqual(calls, ['quote'], '点「引用此消息」交 ctxQuote');
    assert.equal(CTX_S.effects.length, 1, '一个 useEffect（挂监听）');
    assert.equal(CTX_S.layouts[0].deps[0], MENU, '夹视口 effect 依赖菜单对象（换了新对象才重算）');
    const cleanup = CTX_S.effects[0].fn();
    assert.deepEqual([doc.count('keydown'), doc.count('mousedown'), win.count('resize')], [0, 0, 0],
      '没到 0ms：监听还没挂（当前这一下 mousedown 的传播先走完，免得刚开就被关）');
    await wait(10);
    assert.deepEqual([doc.count('keydown'), doc.count('mousedown'), win.count('resize')], [1, 1, 1], '0ms 后三条监听都挂上');
    const IN = { nodeType: 1, tag: 'IN' };
    const OUT = { nodeType: 1, tag: 'OUT' };
    CTX_S.refs[0].current = { contains: (t) => t === IN };
    doc.fire('mousedown', { target: IN });
    assert.deepEqual(calls, ['quote'], '点菜单里面：不关');
    doc.fire('mousedown', { target: OUT });
    assert.deepEqual(calls, ['quote', 'close'], '点外面：ctxClose');
    win.fire('resize', { target: win });     // resize 的目标是 window（不是 Node）——不许对它调 contains
    assert.deepEqual(calls, ['quote', 'close', 'close'], '窗口缩放：ctxClose');
    const kev = { key: 'Escape', stopped: 0, stopPropagation() { this.stopped++; } };
    doc.fire('keydown', kev);
    assert.deepEqual([calls.at(-1), kev.stopped], ['close', 1], 'Esc：关菜单，并拦下 propagation（同一个 Esc 不许再送到输入框去停生成）');
    doc.fire('keydown', { key: 'a', stopPropagation() {} });
    assert.equal(calls.length, 4, '别的键不动');
    cleanup();
    assert.deepEqual([doc.count('keydown'), doc.count('mousedown'), win.count('resize')], [0, 0, 0], '卸载清理摘净监听');
    // 对照（变异）四条：不挂 keydown / mousedown 里不调 ctxClose / Esc 不 stopPropagation / 按钮 onClick 空——每条都必须报
    const m1 = await boot(['document.addEventListener("keydown", onKey, true);', '']);
    const c1 = CTX_S.effects[0].fn();
    await wait(10);
    assert.equal(doc.count('keydown'), 0, '变异体：Esc 关不掉菜单');
    c1();
    const m2 = await boot(['on.ctxClose();\n    };\n    const onKey', '};\n    const onKey']);
    const c2 = CTX_S.effects[0].fn();
    await wait(10);
    CTX_S.refs[0].current = { contains: () => false };
    doc.fire('mousedown', { target: OUT });
    assert.deepEqual(m2.calls, [], '变异体：点外面关不掉菜单');
    c2();
    // 目标没 nodeType 就调 contains 的写法：resize 的 target 是 window，contains(window) 抛错、ctxClose 走不到
    const m5 = await boot(['if (tgt && tgt.nodeType && ref.current && ref.current.contains(tgt)) return;',
      'if (tgt && ref.current && ref.current.contains(tgt)) return;']);
    const c5 = CTX_S.effects[0].fn();
    await wait(10);
    CTX_S.refs[0].current = { contains: (x) => { if (!x || !x.nodeType) throw new TypeError('contains 的参数必须是 Node'); return false; } };
    let threw = null;
    try { win.fire('resize', { target: win }); } catch (e) { threw = e; }
    assert.ok(threw || m5.calls.length === 0, '变异体：resize 时对 window 调 contains 抛错，菜单关不掉');
    c5();
    // 菜单刚开（0ms 还没到）就卸掉：cleanup 取消定时器，三条监听一条不挂
    const early = await boot();
    const cEarly = CTX_S.effects[0].fn();
    cEarly();
    await wait(10);
    assert.deepEqual([doc.count('keydown'), doc.count('mousedown'), win.count('resize')], [0, 0, 0],
      '0ms 还没到就卸：cleanup 取消定时器，监听不外泄');
    // 对照（变异）：cleanup 不 clearTimeout——到点照样把监听挂上去、再没人摘
    const m6 = await boot(['clearTimeout(t);', '']);
    const c6 = CTX_S.effects[0].fn();
    c6();
    await wait(10);
    assert.equal(doc.count('keydown'), 1, '变异体：cleanup 没取消定时器，0ms 后监听照样挂上');
    c6();
    const m3 = await boot(['ev.stopPropagation();\n        on.ctxClose();', 'on.ctxClose();']);
    const c3 = CTX_S.effects[0].fn();
    await wait(10);
    const k3 = { key: 'Escape', stopped: 0, stopPropagation() { this.stopped++; } };
    doc.fire('keydown', k3);
    assert.deepEqual([m3.calls.at(-1), k3.stopped], ['close', 0], '变异体：Esc 没拦 propagation（会连带到输入框停生成）');
    c3();
    const m4 = await boot(['onClick: () => on.ctxQuote()', 'onClick: () => {}']);
    m4.tree.props.children.props.onClick();
    assert.deepEqual(m4.calls, [], '变异体：点「引用此消息」没反应');
  } finally {
    if (prevDoc === undefined) delete globalThis.document; else globalThis.document = prevDoc;
    if (prevWin === undefined) delete globalThis.window; else globalThis.window = prevWin;
  }
});

test('恢复会话模态：找回的会话逐行列出来，已恢复的那一行标成「已恢复到列表」不再给按钮；空表有一句话', async () => {
  const empty = render(createElement(RecoverModal, { rows: [], onRecover: async () => ({ ok: true }), onClose() {} }));
  assert.ok(empty.includes('恢复会话') && empty.includes('没有可恢复的会话') && empty.includes('data-hg-r-close="true"'));
  assert.ok(!empty.includes('class="hg-r-item'));
  const two = render(createElement(RecoverModal, { rows: [
    { i: 0, title: '旧会话甲', meta: '3 天前 · 你的消息×5 · 12 KB · proj', done: true },
    { i: 1, title: '旧会话乙', meta: '1 天前 · 你的消息×2 · 8 KB · proj', done: false },
  ], onRecover: async () => ({ ok: true }), onClose() {} }));
  assert.equal((two.match(/class="hg-r-item/g) || []).length, 2);
  assert.match(two, /class="hg-r-item done"><span class="hg-r-title">✓ 旧会话甲<\/span><span class="hg-r-meta">已恢复到列表<\/span>/);
  assert.match(two, /class="hg-r-item"><div class="hg-r-info"><div class="hg-r-title" title="旧会话乙">旧会话乙<\/div><div class="hg-r-meta">1 天前 · 你的消息×2 · 8 KB · proj<\/div><\/div><button class="btn ghost hg-r-btn" data-i="1">恢复<\/button>/);
  assert.match(two, /<button class="btn ghost" data-hg-r-close="true">关闭<\/button>/);
  // 恢复动作只认 rows 里的下标：点击回调把 i 交给宿主
  const RC = read('harness/page/recover.jsx');
  assert.ok(RC.includes('onClick={() => go(r.i)}') && RC.includes('await onRecover(i)') && RC.includes('onClick={() => onClose(null)}'));
  // 对照（变异）：已恢复的行当作没恢复——同一行又给恢复按钮
  const bad = await loadSource(mutant(read('harness/page/recover.js'), 'done.has(r.i) ?', 'false ?'),
    'harness/page/recover.js');
  const b = render(createElement(bad.RecoverModal, { rows: [{ i: 0, title: '旧会话甲', meta: 'm', done: true }],
    onRecover: async () => ({}), onClose() {} }));
  assert.ok(!b.includes('hg-r-item done') && b.includes('data-i="0"'), '变异体：已恢复的行又出现恢复按钮，正面断言应报');
  // 宿主打开它：走通用模态入口，按关闭钮的标记收掉
  assert.ok(MAIN.includes('openModal(wrap, RecoverModal, {') && MAIN.includes("}, '[data-hg-r-close]');"));
});

// frame.jsx 的 ref 真跑：jsx-runtime / react 的 hooks / useui 换成桩，把 PageFrame 展开成对象树，直接调各节点的 ref。
const FR_HOOKS = 'data:text/javascript,' + encodeURIComponent(`
export const H = { states: [] };
export function useState(v) { const i = H.states.length; H.states.push(typeof v === 'function' ? v() : v); return [H.states[i], (x) => { H.states[i] = x; }]; }
export function useCallback(fn) { return fn; }
export function useMemo(fn) { return fn(); }
export function useEffect() {}
export function useLayoutEffect() {}
export function useRef(v) { return { current: v }; }
`);
const FR_UI = 'data:text/javascript,' + encodeURIComponent('export function useUi(store, key) { return store.get()[key]; }');
const FR_SUB = (names) => 'data:text/javascript,' + encodeURIComponent(names.map((n) =>
  `export function ${n}(p) { return { type: 'i', props: { 'data-sub': '${n}', 'data-keys': Object.keys(p || {}).filter((k) => p[k] !== undefined).sort().join(',') } }; }`).join('\n'));
const FR_WELCOME = FR_SUB(['Welcome']);
const FR_SYS = FR_SUB(['SysCards']);
const FR_CTX = FR_SUB(['CtxMenu']);
async function frameStub(mut) {
  let src = mut ? mutant(read('harness/page/frame.js'), mut[0], mut[1]) : read('harness/page/frame.js');
  src = src.replace('"react/jsx-runtime"', JSON.stringify(CTX_JSX)).replace('"react"', JSON.stringify(FR_HOOKS))
    .replace('"../useui.js"', JSON.stringify(FR_UI))
    .replace('"./welcome.js"', JSON.stringify(FR_WELCOME)).replace('"./syscards.js"', JSON.stringify(FR_SYS))
    .replace('"./ctxmenu.js"', JSON.stringify(FR_CTX));
  return (await loadSource(src + '\n// ' + Math.random() + '\n', 'harness/page/frame.js')).PageFrame;
}

test('骨架的 ref 接线真跑：原生节点都把节点交回 on.node（流容器 / 导轨 / 输入框 / 输入卡 / 文件框 / 分屏四个）；断线变异要报', async () => {
  const PageFrame = await frameStub();
  const run = (mod) => {
    const got = [];
    const on = new Proxy({}, { get: (o, k) => (typeof k === 'string' ? (...a) => { if (k === 'node') got.push(a); } : undefined) });
    const tree = mod({ store: uiOf(), on });
    for (const sel of [
      (n) => n.props && n.props['data-hg-flow'] !== undefined,
      (n) => n.props && n.props['data-hg-flow-sub'] !== undefined,
      (n) => n.props && n.props['data-hg-rail'] !== undefined,
      (n) => n.props && n.props['data-hg-input'] !== undefined,
      (n) => n.props && n.props.className === 'hg-input-card',
      (n) => n.props && n.props['data-hg-file'] !== undefined,
      (n) => n.props && n.props['data-hg-subpane'] !== undefined,
      (n) => n.props && n.props['data-hg-subres'] !== undefined,
      (n) => n.props && n.props['data-hg-subtabs'] !== undefined,
      (n) => n.props && n.props['data-hg-subbody'] !== undefined,
    ]) {
      const node = findEls(tree, sel)[0];
      assert.ok(node && typeof node.props.ref === 'function', '骨架节点缺 ref');
      node.props.ref({ tag: 'el' });
      node.props.ref(null);
    }
    return { keys: got.filter((g) => g[1]).map((g) => g[0]).sort(), nullKeys: got.filter((g) => g[1] === null).map((g) => g[0]).sort() };
  };
  const full = run(PageFrame);
  assert.deepEqual(full.keys, ['file', 'flow', 'flowSub', 'input', 'inputCard', 'rail', 'subBody', 'subPane', 'subRes', 'subTabs'],
    '十个原生节点都把节点交回 on.node（子代理主区详情的 flow-sub 也是）');
  assert.deepEqual(full.nullKeys, ['file', 'flow', 'flowSub', 'input', 'inputCard', 'rail', 'subBody', 'subPane', 'subRes', 'subTabs'],
    '卸载（ref(null)）时十个节点同样都交回 null');
  // 对照（变异）：流容器的 ref 不交回 / 分隔条的 ref 不交回——同一条断言必须报
  const badFlow = await frameStub(['    on.node("flow", el);\n', '']);
  assert.ok(!run(badFlow).keys.includes('flow'), '变异体：流容器不交回，正面断言应报');
  const badRes = await frameStub(['res: (el) => on.node("subRes", el),', 'res: () => {},']);
  assert.ok(!run(badRes).keys.includes('subRes'), '变异体：分隔条不交回，正面断言应报');
  // 骨架把 on 一路递给了 SysCards（cardsLanded 链的中段）：data-keys 里要有 on 与 list
  const sysKeys = (mod) => {
    const onP = new Proxy({}, { get: () => () => {} });
    const sys = findEls(mod({ store: uiOf(), on: onP }), (n) => n.props && n.props['data-sub'] === 'SysCards')[0];
    return sys && sys.props['data-keys'];
  };
  assert.equal(sysKeys(PageFrame), 'list,on', '骨架把 on 递给了 SysCards（卡落 DOM 后回底的链中段）');
  assert.equal(sysKeys(await frameStub(['jsx(SysCards, { list: cards, on })', 'jsx(SysCards, { list: cards })'])), 'list',
    '变异体：骨架不递 on，卡落了不回底');
  assert.equal(sysKeys(await frameStub(['jsx(FlowExtras, { store, on })', 'jsx(FlowExtras, { store })'])), 'list',
    '变异体：FlowExtras 没收到 on，链断在骨架上');
});

test('接线：骨架与槽组件调的 on.* 都在 main.js 的 pageOn 里、pageOn 没有没人用的死键（改名两边没同步就红）', () => {
  const MAIN = read('harness/main.js');
  const a = MAIN.indexOf('  const pageOn = {');
  const b = MAIN.indexOf('\n  };\n', a);
  assert.ok(a > 0 && b > a, 'main.js 里找不到 pageOn');
  const KEYS = new Set();
  for (const line of MAIN.slice(a, b).split('\n')) {
    if (!/^    \S/.test(line)) continue;                     // 只收顶层键行（4 空格缩进；方法体 6 空格以上不算）
    const s = line.trim();
    if (s.startsWith('//') || s.startsWith('const pageOn')) continue;
    let head = s; const ci = head.indexOf(':'); if (ci >= 0) head = head.slice(0, ci);
    head = head.replace(/\(.*$/, '');
    for (const part of head.split(',')) { const k = part.trim(); if (/^\w+$/.test(k)) KEYS.add(k); }
  }
  assert.ok(KEYS.size >= 45, 'pageOn 的键抓少了：' + KEYS.size);
  const FILES = ['harness/page/frame.js', 'harness/page/ctxmenu.jsx', 'harness/page/syscards.jsx', 'harness/page/welcome.jsx',
    'harness/composer/side.jsx', 'harness/composer/topbar.jsx', 'harness/composer/foot.jsx', 'harness/composer/queue.jsx',
    'harness/composer/upper.jsx', 'harness/composer/overlay.jsx', 'harness/composer/jumpbtm.jsx',
    'harness/pop/mention.jsx', 'harness/pop/layer.jsx', 'harness/pop/mcp.jsx', 'harness/pop/skill.jsx', 'harness/pop/slash.jsx',
    'harness/ask/card.jsx', 'harness/capsule/capsule.jsx', 'harness/subpane/tabs.jsx'];
  const used = new Map();
  for (const rel of FILES) {
    for (const m of read(rel).matchAll(/on\.([a-zA-Z_]\w*)/g)) {
      if (m[1] === 'js') continue;                          // import 的 ../pop/mention.js 里那个 on.js
      if (!used.has(m[1])) used.set(m[1], []);
      used.get(m[1]).push(rel);
    }
  }
  const missing = [...used.keys()].filter((k) => !KEYS.has(k));
  assert.deepEqual(missing, [], '组件调了 pageOn 里没有的入口（改名了两边没同步）：' + JSON.stringify(missing.map((k) => [k, used.get(k)])));
  const unused = [...KEYS].filter((k) => !used.has(k));
  assert.deepEqual(unused, [], 'pageOn 里没有组件在用的入口：' + JSON.stringify(unused));
  // 对照（变异）：骨架把一个入口名拼错——对账必须报
  const FR = read('harness/page/frame.js');
  const badFrame = FR.replace('on.newChat', 'on.newChat2');
  assert.notEqual(badFrame, FR, '变异没有命中：frame.js 里找不到 on.newChat');
  const badUsed = new Set([...badFrame.matchAll(/on\.([a-zA-Z_]\w*)/g)].map((m) => m[1]));
  assert.ok(!KEYS.has('newChat2') && badUsed.has('newChat2'), '自检：拼错的入口名不在 pageOn 里，对账查得出');
});

// RecoverModal 的交互真跑：useState 换成桩（重画 = 重置游标再调组件函数），手动走异步。
const RE_HOOKS = 'data:text/javascript,' + encodeURIComponent(`
export const R = { states: [], i: 0 };
export function useState(v) { const i = R.i++; if (i >= R.states.length) R.states.push(typeof v === 'function' ? v() : v); return [R.states[i], (f) => { R.states[i] = typeof f === 'function' ? f(R.states[i]) : f; }]; }
`);
async function recoverStub(mut) {
  let src = mut ? mutant(read('harness/page/recover.js'), mut[0], mut[1]) : read('harness/page/recover.js');
  src = src.replace('"react/jsx-runtime"', JSON.stringify(CTX_JSX)).replace('"react"', JSON.stringify(RE_HOOKS));
  return (await loadSource(src + '\n// ' + Math.random() + '\n', 'harness/page/recover.js')).RecoverModal;
}

test('恢复会话模态的交互真跑（桩 hooks）：点「恢复」调 onRecover(i)；进行中所有行一起禁、点别的行不重入；完成标「已恢复到列表」且 busy 复位；关钮调 onClose(null)', async () => {
  const RecoverModal = await recoverStub();
  const RR = await import(RE_HOOKS).then((m) => m.R);
  RR.states.length = 0; RR.i = 0;
  const paint = (props) => { RR.i = 0; return RecoverModal(props); };
  const calls = [];
  let pending = null;
  const onRecover = (i) => { calls.push(i); return new Promise((res) => { pending = res; }); };
  const closed = [];
  const props = { rows: [{ i: 0, title: '甲', meta: 'm', done: false }, { i: 1, title: '乙', meta: 'm', done: false }],
    onRecover, onClose: (v) => closed.push(v) };
  const btn = (tree, i) => findEls(tree, (n) => n.type === 'button' && n.props['data-i'] === i)[0];
  const t0 = paint(props);
  assert.equal(btn(t0, 0).props.disabled, false, '没在恢复时按钮可点');
  btn(t0, 0).props.onClick();
  assert.deepEqual(calls, [0], '点了恢复：把这一行的下标交给宿主（onRecover(0)）');
  const t1 = paint(props);
  assert.deepEqual([btn(t1, 0).props.disabled, btn(t1, 1).props.disabled], [true, true], '恢复进行中：所有行的按钮一起禁');
  assert.ok(btn(t1, 0).props.children.includes('恢复中'), '正在恢复的那一行写「恢复中…」');
  btn(t1, 1).props.onClick();
  assert.deepEqual(calls, [0], '进行中再点别的行：不重入（go 第一句拦下）');
  pending({ ok: true });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  const t2 = paint(props);
  assert.equal(btn(t2, 0), undefined, '恢复完的那一行换成「已恢复到列表」不再给按钮');
  assert.ok(findEls(t2, (n) => n.type === 'span' && typeof n.props.children === 'string' && n.props.children.includes('已恢复到列表')).length >= 1);
  assert.equal(btn(t2, 1).props.disabled, false, 'busy 复位：别的行可以接着点');
  btn(t2, 1).props.onClick();
  assert.deepEqual(calls, [0, 1], '上一行恢复完：别的行可以接着点');
  const closeBtn = findEls(t2, (n) => n.type === 'button' && n.props['data-hg-r-close'])[0];
  closeBtn.props.onClick();
  assert.deepEqual(closed, [null], '关钮交 onClose(null)');
  // 对照（变异）三条：不拦重入 / finally 不复位 busy / 关钮空——每条都必须报
  const reenter = await recoverStub(['if (busy !== null) return;', '']);
  RR.states.length = 0; RR.i = 0;
  const c1 = [];
  const r1 = reenter({ rows: props.rows, onRecover: (i) => { c1.push(i); return new Promise(() => {}); }, onClose() {} });
  findEls(r1, (n) => n.type === 'button' && n.props['data-i'] === 0)[0].props.onClick();
  RR.i = 0;
  const r1b = reenter({ rows: props.rows, onRecover: (i) => { c1.push(i); return new Promise(() => {}); }, onClose() {} });
  findEls(r1b, (n) => n.type === 'button' && n.props['data-i'] === 1)[0].props.onClick();
  assert.deepEqual(c1, [0, 1], '变异体：不拦重入时第二行也发了（宿主会收到两次）');
  const noFinally = await recoverStub(['setBusy(null);', 'void 0;']);
  RR.states.length = 0; RR.i = 0;
  const c2 = [];
  let p2 = null;
  const f2 = noFinally({ rows: props.rows, onRecover: (i) => { c2.push(i); return new Promise((res) => { p2 = res; }); }, onClose() {} });
  findEls(f2, (n) => n.type === 'button' && n.props['data-i'] === 0)[0].props.onClick();
  p2({ ok: true });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  const f2b = paint({ rows: props.rows, onRecover: () => new Promise(() => {}), onClose() {} });
  assert.equal(findEls(f2b, (n) => n.type === 'button' && n.props['data-i'] === 1)[0].props.disabled, true,
    '变异体：finally 不复位 busy——恢复完按钮还灰着');
  const deadClose = await recoverStub(['onClick: () => onClose(null)', 'onClick: () => {}']);
  RR.states.length = 0; RR.i = 0;
  const c3 = [];
  const d3 = deadClose({ rows: props.rows, onRecover: async () => ({ ok: true }), onClose: (v) => c3.push(v) });
  findEls(d3, (n) => n.type === 'button' && n.props['data-hg-r-close'])[0].props.onClick();
  assert.deepEqual(c3, [], '变异体：关钮点了没交 onClose');
});

test('输入框键盘链（inputKey 真跑）：合成中的回车不发（React 合成事件读 nativeEvent.isComposing、原生事件读 e.isComposing）；非合成才发；Shift+回车不发送；正忙的 Escape 停生成', () => {
  const fn = cut(read('harness/main.js'), '  function inputKey(e) {', '\n  }\n');
  const rig = (src) => {
    const log = [];
    const run = new Function('handleMentionKey', 'handleSlashKey', 'handleHistoryKey', 'send', 'stopGen', '_HG', '_UI',
      src + '\nreturn inputKey;')(
      () => false, () => false, () => false, () => log.push('send'), () => log.push('stop'), { busy: true },
      { get: () => ({ focusSub: null }) });
    const ev = (extra) => Object.assign({ key: 'Enter', shiftKey: false, pd: 0, preventDefault() { this.pd++; } }, extra);
    return { log, run, ev };
  };
  const r = rig(fn);
  const a = r.ev({ nativeEvent: { isComposing: true } });
  r.run(a);
  assert.deepEqual([r.log, a.pd], [[], 0], '合成中的回车（React 合成事件形态）：不发、不拦默认');
  const b = r.ev({ key: 'Enter', isComposing: true });
  r.run(b);
  assert.deepEqual([r.log, b.pd], [[], 0], '合成中的回车（原生事件形态）：同样不发');
  const c = r.ev({ nativeEvent: { isComposing: false } });
  r.run(c);
  assert.deepEqual([r.log, c.pd], [['send'], 1], '非合成回车：发送并拦默认');
  r.log.length = 0;
  const d = r.ev({ shiftKey: true });
  r.run(d);
  assert.deepEqual([r.log, d.pd], [[], 0], 'Shift+回车不发送');
  const esc = r.ev({ key: 'Escape' });
  r.run(esc);
  assert.deepEqual([r.log, esc.pd], [['stop'], 1], 'Escape 且正忙：拦默认并停生成');
  // 对照（变异）：退回只读顶层的旧 bug → 合成事件形态下把半截拼音发出去了
  const oldBug = rig(mutant(fn, '!(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))', '!e.isComposing'));
  oldBug.run(oldBug.ev({ nativeEvent: { isComposing: true } }));
  assert.deepEqual(oldBug.log, ['send'], '变异体：只读顶层 isComposing，合成事件形态拦不住');
  // 对照（变异）：只认 nativeEvent → 原生事件形态拦不住
  const half = rig(mutant(fn, '!(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))', '!(e.nativeEvent && e.nativeEvent.isComposing)'));
  half.run(half.ev({ key: 'Enter', isComposing: true }));
  assert.deepEqual(half.log, ['send'], '变异体：只认 nativeEvent，原生形态拦不住');
  // 三处是同一个表达式
  for (const rel of ['harness/main.js', 'harness/chatctl.js', 'harness/input-fx.js'])
    assert.ok(read(rel).includes('!(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))'), rel + ' 的合成态判断与别处不一致');
});

test('右键引用菜单的夹视口（useLayoutEffect 真跑）：贴右缘 / 下缘时拉回视口内（留 8px）、至少 4px；没有菜单不动；变异不夹宽要报', async () => {
  const prevWin = globalThis.window;
  globalThis.window = { innerWidth: 300, innerHeight: 200 };
  try {
    const mount = async (mut, store) => {
      const CtxMenu = await ctxMenuStub(mut);
      CTX_S.effects.length = 0; CTX_S.layouts.length = 0; CTX_S.refs.length = 0; CTX_S.states.length = 0; CTX_S.i = 0;
      const tree = CtxMenu({ store, on: { ctxClose() {}, ctxQuote() {} } });
      return { tree, CtxMenu, lay: () => CTX_S.layouts[0].fn(), ref: () => CTX_S.refs[0], pos: () => CTX_S.states[0] };
    };
    const a = await mount(null, { get: () => ({ ctxMenu: { x: 500, y: 400, who: '我', text: '原文' } }) });
    a.ref().current = { offsetWidth: 100, offsetHeight: 50 };
    a.lay();
    assert.deepEqual(a.pos(), { x: 192, y: 142 }, '贴右缘 / 下缘：拉回视口内（各留 8px）');
    const b = await mount(null, { get: () => ({ ctxMenu: { x: 1, y: 2, who: '我', text: '原文' } }) });
    b.ref().current = { offsetWidth: 10, offsetHeight: 10 };
    b.lay();
    assert.deepEqual(b.pos(), { x: 4, y: 4 }, '左上角：至少留 4px');
    const c = await mount(null, { get: () => ({ ctxMenu: null }) });
    c.lay();
    assert.deepEqual(c.pos(), { x: 0, y: 0 }, '没有菜单：不动');
    // 对照（变异）：不夹宽——贴右缘时 x 原样 500（溢出视口）
    const bad = await mount(['if (x + el.offsetWidth > window.innerWidth - 8) x = window.innerWidth - el.offsetWidth - 8;', 'void el;'],
      { get: () => ({ ctxMenu: { x: 500, y: 400, who: '我', text: '原文' } }) });
    bad.ref().current = { offsetWidth: 100, offsetHeight: 50 };
    bad.lay();
    assert.equal(bad.pos().x, 500, '变异体：没夹宽，贴右缘溢出视口');
    // 夹取的结果画到 style 上（重画读的是更新后的 pos）：同 store 再画一次，style.left / top 是夹取后的值
    const ST = { x: 500, y: 400, who: '我', text: '原文' };
    const st = { get: () => ({ ctxMenu: ST }) };
    const a2 = await mount(null, st);
    a2.ref().current = { offsetWidth: 100, offsetHeight: 50 };
    a2.lay();
    CTX_S.i = 0;
    const t2 = a2.CtxMenu({ store: st, on: { ctxClose() {}, ctxQuote() {} } });
    assert.deepEqual([t2.props.style.left, t2.props.style.top], ['192px', '142px'], '夹取后的位置画到 style 上');
    // 对照（变异）：style 用鼠标原坐标——夹了也没画上去，贴右缘溢出视口
    const badStyle = await mount(['left: pos.x + "px", top: pos.y + "px"', 'left: m.x + "px", top: m.y + "px"'], st);
    badStyle.ref().current = { offsetWidth: 100, offsetHeight: 50 };
    badStyle.lay();
    CTX_S.i = 0;
    const t3 = badStyle.CtxMenu({ store: st, on: { ctxClose() {}, ctxQuote() {} } });
    assert.equal(t3.props.style.left, '500px', '变异体：style 用鼠标原坐标，夹取没画上去');
  } finally {
    if (prevWin === undefined) delete globalThis.window; else globalThis.window = prevWin;
  }
});

test('v4Switch 真跑：没有会话 → 流容器在时清提问卡并写欢迎页状态、标题复位、聚焦；进了会话 → 清欢迎页与系统卡、建 store 挂会话流；变异要报', () => {
  const V4 = read('harness/v4main.js');
  const VS = cut(V4, '  function v4Switch(sid, keepInput, cwdHint) {', '\n  }\n');
  const mk = (over) => {
    const log = [];
    const nodes = { flow: {}, rail: { classList: { remove: (c) => log.push(['rail', c]) } }, input: { focus: () => log.push(['focus']) } };
    const _HG = { title: '旧', hdrCwd: '旧', sessions: [] };
    const _UI = { patches: [], set(p) { this.patches.push(p); } };
    const deps = {
      v4Close: () => log.push(['v4Close']), askClear: () => log.push(['askClear']),
      showWelcome: () => log.push(['showWelcome']), nodes, _HG, _UI, FIRST_SCREEN_ROWS: 60,
      V4Store: function (sid2, topic, opt) { log.push(['store', sid2, topic, opt.tail]); this.connect = () => log.push(['connect']); },
      mountConversation: (store, flow, hooks) => { log.push(['mount', flow === nodes.flow, typeof hooks]); return { close() {} }; },
      flowHooks: () => ({ k: 1 }), v4PaintHeader: (sid2, k, c) => log.push(['header', sid2, k, c]),
    };
    Object.assign(deps, over || {});
    const body = new Function('v4Close', 'askClear', 'showWelcome', 'nodes', '_HG', '_UI', 'FIRST_SCREEN_ROWS', 'V4Store',
      'mountConversation', 'flowHooks', 'v4PaintHeader', 'var _cur = null;\n' + VS + '\nreturn { v4Switch, cur: () => _cur };')(
      deps.v4Close, deps.askClear, deps.showWelcome, deps.nodes, deps._HG, deps._UI, deps.FIRST_SCREEN_ROWS, deps.V4Store,
      deps.mountConversation, deps.flowHooks, deps.v4PaintHeader);
    return { ...deps, ...body, log, nodes, _HG, _UI };
  };
  // 没有会话：清提问卡、写欢迎页状态（showWelcome 真跑已另有测试）、标题复位、导轨收起、聚焦
  const a = mk();
  a.v4Switch(null, false);
  assert.deepEqual(a.log, [['v4Close'], ['askClear'], ['showWelcome'], ['rail', 'show'], ['focus']], '没有会话的分支');
  assert.deepEqual([a._HG.title, a._HG.hdrCwd], ['新会话', ''], '标题与工程路径复位');
  // 节点表还空着（面板未挂）：不调 askClear / showWelcome，但标题照样复位
  const b = mk({ nodes: { flow: null, rail: null, input: null } });
  b.v4Switch(null, false);
  assert.deepEqual(b.log, [['v4Close']], '节点不在：不碰节点');
  assert.equal(b._HG.title, '新会话');
  // 进了会话：清欢迎页与系统卡、建 store、挂会话流、设标题头
  const c = mk();
  c.v4Switch('s1', true, undefined);
  assert.deepEqual(c.log, [['v4Close'], ['rail', 'show'], ['store', 's1', 'main', 60], ['mount', true, 'object'], ['connect'], ['header', 's1', true, undefined]]);
  assert.deepEqual(c._UI.patches, [{ welcome: false, sysCards: [] }], '进了会话：欢迎页与本地结果卡让位给会话流');
  assert.equal(c._HG.sid, 's1');
  assert.deepEqual([c.cur() && c.cur().sid, c._HG.v4Cur === c.cur()], ['s1', true], '当前视图记在 _cur 与 _HG.v4Cur');
  // 流容器不在：早退，什么也不建
  const d = mk({ nodes: { flow: null, rail: null, input: null } });
  d.v4Switch('s1', false);
  assert.deepEqual([d.log, d._UI.patches], [[['v4Close']], []], '流容器不在：早退');
  // 对照（变异）：进会话不写 welcome / sysCards 状态 → 欢迎页与上一场的卡留在会话流上
  const bad1 = mk({});
  const VS1 = mutant(VS, '    _UI.set({ welcome: false, sysCards: [] });', '');
  new Function('v4Close', 'askClear', 'showWelcome', 'nodes', '_HG', '_UI', 'FIRST_SCREEN_ROWS', 'V4Store',
    'mountConversation', 'flowHooks', 'v4PaintHeader', 'var _cur = null;\n' + VS1 + '\nreturn v4Switch;')(
    bad1.v4Close, bad1.askClear, bad1.showWelcome, bad1.nodes, bad1._HG, bad1._UI, bad1.FIRST_SCREEN_ROWS, bad1.V4Store,
    bad1.mountConversation, bad1.flowHooks, bad1.v4PaintHeader)('s1', true);
  assert.deepEqual(bad1._UI.patches, [], '变异体：进会话没清欢迎页与系统卡');
  // 对照（变异）：没有会话的分支不调 showWelcome → 新建会话后没有欢迎页
  const bad2 = mk({});
  const VS2 = mutant(VS, 'try { showWelcome(); } catch (e) {}', '');
  new Function('v4Close', 'askClear', 'showWelcome', 'nodes', '_HG', '_UI', 'FIRST_SCREEN_ROWS', 'V4Store',
    'mountConversation', 'flowHooks', 'v4PaintHeader', 'var _cur = null;\n' + VS2 + '\nreturn v4Switch;')(
    bad2.v4Close, bad2.askClear, bad2.showWelcome, bad2.nodes, bad2._HG, bad2._UI, bad2.FIRST_SCREEN_ROWS, bad2.V4Store,
    bad2.mountConversation, bad2.flowHooks, bad2.v4PaintHeader)(null, false);
  assert.ok(!bad2.log.some((x) => x[0] === 'showWelcome'), '变异体：没有会话也不写欢迎页状态');
});

test('会话流挂根只摘上一次的 .fl-root（挂根段真跑）：容器里页面骨架画的欢迎页节点不动、旧流根被摘；变异整容器清空要报', () => {
  const CV = read('harness/flow/convhost.js');
  const a = CV.indexOf("  const prevRoot = host.querySelector('.fl-root');");
  const b = CV.indexOf('  const root = createRoot(el);', a);
  assert.ok(a > 0 && b > a, 'convhost.js 里找不到挂根那一段');
  const SEG = CV.slice(a, b);
  const mkKids = () => {
    const welcome = { cls: 'hg-welcome', removed: 0, remove() { this.removed++; } };
    const old = { cls: 'fl-root', removed: 0, remove() { this.removed++; } };
    return { welcome, old, kids: [welcome, old] };
  };
  const run = (src, k) => {
    const host = { kids: k.kids, querySelector: (s) => (s === '.fl-root' ? k.kids.find((x) => x.cls === 'fl-root') || null : null),
      appendChild: (n) => k.kids.push(n) };
    const doc = { createElement: () => ({ className: '' }) };
    return new Function('host', 'document', src + '\nreturn el;')(host, doc);
  };
  const k = mkKids();
  const el = run(SEG, k);
  assert.deepEqual([k.welcome.removed, k.old.removed, k.kids.length, el.className, k.kids[2] === el], [0, 1, 3, 'fl-root', true],
    '欢迎页节点不动、旧 .fl-root 摘掉、新 .fl-root 挂进去');
  // 对照（变异）：整容器清空——连欢迎页一起拔掉
  const k2 = mkKids();
  run('for (const c of [...host.kids]) c.remove();\n' + SEG, k2);
  assert.equal(k2.welcome.removed, 1, '变异体：欢迎页被连根拔掉，正面断言应报');
});

test('回归页的安装段真跑：for (const name of LIVE) 用 getter 读 REG 当前值、写经 WRITABLE；只有 getter 的名字没有 set；变异 getter 空要报', () => {
  const REGJ = read('regress.js');
  const a = REGJ.indexOf('for (const name of LIVE) {');
  const b = REGJ.indexOf('window.__FC_REGRESS_READY__ = true;') + 'window.__FC_REGRESS_READY__ = true;'.length;
  assert.ok(a > 0 && b > a, 'regress.js 里找不到安装段');
  const INSTALL = REGJ.slice(a, b);
  const run = (src) => {
    const win = {};
    const N = { flow: null, input: null };
    const REG = { _hgFlow: () => N.flow, _hgInput: () => N.input, _HG: () => 'HG' };
    const WRITABLE = { _hgFlow: (v) => { N.flow = v; return v; }, _hgInput: (v) => { N.input = v; return v; } };
    new Function('window', 'LIVE', 'REG', 'WRITABLE', src)(win, ['_hgFlow', '_hgInput', '_HG'], REG, WRITABLE);
    return { win, N };
  };
  const { win, N } = run(INSTALL);
  assert.equal(win.__FC_REGRESS_READY__, true);
  N.flow = { n: 1 };
  assert.equal(win._hgFlow, N.flow, 'getter 读的是 REG 当前返回的值（live binding）');
  const nv = { n: 2 };
  win._hgFlow = nv;
  assert.deepEqual([N.flow, win._hgFlow], [nv, nv], '写经 WRITABLE 的写入口');
  assert.equal(win._HG, 'HG');
  assert.equal(Object.getOwnPropertyDescriptor(win, '_HG').set, undefined, '没有写入口的只有 getter');
  assert.equal(Object.getOwnPropertyDescriptor(win, '_hgFlow').configurable, true, '属性可重定义（回归页多次装载不抛）');
  // 对照（变异）：getter 不给当前值——回归页上永远取不到
  const bad = run(INSTALL.replace('get: () => REG[name](),', 'get: () => undefined,'));
  N.flow = { n: 3 };
  assert.equal(bad.win._hgFlow, undefined, '变异体：getter 空，正面断言应报');
});

test('panel._hgInputState 真跑：节点表清空（面板关了）直接返回不抛；输入框在时按忙闲写占位文案，忙时那句跟「回车是插话还是排队」走；删判空变异要报', () => {
  const fn = cut(read('harness/panel.js'), '  function _hgInputState() {', '\n  }\n');
  const mk = (src, hg, running) => {
    const nodes = { input: null };
    const f = new Function('nodes', '_HG', '_hgAgentsRunning', src + '\nreturn _hgInputState;')(
      nodes, hg || { busy: false, hold: false }, running || (() => false));
    return { nodes, f };
  };
  /** 在给定的界面状态下跑一遍，返回写下的占位。src 给了就用它（变异对照）。 */
  const ph = (hg, src, running) => { const r = mk(src || fn, hg, running); r.nodes.input = { placeholder: '' }; r.f(); return r.nodes.input.placeholder; };
  const YES = () => true;
  const a = mk(fn);
  assert.doesNotThrow(() => a.f(), '输入框不在（面板关了）：不抛');
  const b = mk(fn);
  b.nodes.input = { placeholder: '旧占位' };
  b.f();
  assert.equal(b.nodes.input.placeholder, '发消息，@ 引用文件，/ 选择技能 · 可直接粘贴图片', '闲置：写回默认占位');
  // 忙时那句跟「回车是插话还是排队」走（输入卡底栏那个开关；带了附件或是斜杠命令的照旧排队，这里是空输入时的提示）
  assert.equal(ph({ busy: true, steerMode: 'steer' }), '回复执行中——继续输入将插进当前回合', '默认插话');
  assert.equal(ph({ busy: true, steerMode: 'queue' }), '回复执行中——继续输入将排队，结束后自动发送', '选了排队');
  assert.equal(ph({ busy: true, steerMode: 'steer' }, null, YES), '子代理执行中——回复进行中，继续输入将插进当前回合', '子代理也在跑：前半句换，后半句照选法');
  assert.equal(ph({ busy: true, steerMode: 'queue' }, null, YES), '子代理执行中——回复进行中，继续输入将排队，结束后自动发送');
  assert.equal(ph({ busy: true }, null, YES), '子代理执行中——回复进行中，继续输入将插进当前回合', '没选过：按插话说（与发送判据同看这一项）');
  assert.equal(ph({ busy: false, steerMode: 'steer' }, null, YES), '子代理后台执行中——现在输入将开启新回合（不影响子代理）', '回合收了、子代理还在跑：这句不随选法变');
  // 对照（变异）：后半句写死成排队——开关在插话上时占位说的还是排队
  const STeer = "const tail = _HG.steerMode === 'queue' ? '排队，结束后自动发送' : '插进当前回合';";
  const hard = mutant(fn, STeer, "const tail = '排队，结束后自动发送';");
  assert.equal(ph({ busy: true, steerMode: 'steer' }, hard), '回复执行中——继续输入将排队，结束后自动发送', '变异体没改坏');
  assert.notEqual(ph({ busy: true, steerMode: 'steer' }, hard), ph({ busy: true, steerMode: 'steer' }), '对照：写死的与原版在插话上说的不一样');
  // 对照（变异）：删掉判空——面板关了在途的 setBusy 走到这里抛 TypeError
  const bad = mk(mutant(fn, 'if (!nodes.input) return;', ''));
  assert.throws(() => bad.f(), TypeError, '变异体：不判空，节点表清空时直接抛');
});

test('关面板后在途回调的判空（切出源码里的各段真跑）：节点表清空时不抛、该做的照做；删判空变异要报', async () => {
  const MAIN = read('harness/main.js');
  const CH = read('harness/chatctl.js');
  // 1) 建页刷新清单的 finally：输入框不在就不聚焦
  const fin = MAIN.match(/\.finally\(\(\) => \{ (if \(nodes\.input\) nodes\.input\.focus\(\);) \}\);/);
  assert.ok(fin, 'main.js 里找不到 refreshSessions 的 finally 判空');
  const runFin = new Function('nodes', fin[1] + '\n');
  assert.doesNotThrow(() => runFin({ input: null }), 'finally：输入框不在不抛');
  const fo = { n: 0, focus() { fo.n++; } };
  runFin({ input: fo });
  assert.equal(fo.n, 1, '在就聚焦一次');
  assert.throws(() => new Function('nodes', mutant(fin[1], 'if (nodes.input) ', '') + '\n')({ input: null }), TypeError, 'finally 变异体：不判空抛');
  // 2) _hgRestoreInput 整个函数：发送失败回来时面板可能已关
  const ri = cut(CH, '  function _hgRestoreInput(text, atts, sid) {', '\n  }\n');
  const runRi = new Function('nodes', '_HG', 'renderOverlay', ri + '\nreturn _hgRestoreInput;');
  const house = { sessions: [], sid: 's1', atts: [] };
  assert.doesNotThrow(() => runRi({ input: null }, house, () => {})('话', [], 's1'), '_hgRestoreInput：输入框不在不抛');
  const ri2 = runRi({ input: { value: '旧', style: {}, scrollHeight: 50 } }, house, (v) => { house.ov = v; });
  ri2('话', [], 's1');
  assert.equal(house.ov, '旧\n话', '在：文字接在后面并重画');
  const riBad = new Function('nodes', '_HG', 'renderOverlay', mutant(ri, 'if (text && inp) {', 'if (text) {') + '\nreturn _hgRestoreInput;');
  assert.throws(() => riBad({ input: null }, house, () => {})('话', [], 's1'), TypeError, '_hgRestoreInput 变异体：不判空抛');
  // 3) 输入历史回溯的 rAF 回调：放光标
  const rafM = CH.match(/requestAnimationFrame\(\(\) => \{ (if \(nodes\.input\) nodes\.input\.setSelectionRange\([^;]+;) \}\);/);
  assert.ok(rafM, 'chatctl 里找不到输入历史回溯的 rAF 回调');
  const rafLn = rafM[1];
  assert.doesNotThrow(() => new Function('nodes', rafLn)({ input: null }), 'rAF 回调：输入框不在不抛');
  const sel = [];
  new Function('nodes', rafLn)({ input: { value: 'abc', setSelectionRange(a, b) { sel.push([a, b]); } } });
  assert.deepEqual(sel, [[3, 3]], '在：把光标放到末尾');
  assert.throws(() => new Function('nodes', mutant(rafLn, 'if (nodes.input) ', ''))({ input: null }), TypeError, 'rAF 变异体：不判空抛');
  // 4) send 里等上传之后的 return 判空（面板关了）
  const ln = '    if (!nodes.input) return;      // 等上传的这会儿面板关了：节点表清空，没处可发\n';
  assert.ok(CH.includes(ln), 'chatctl 里找不到判空行：' + ln.trim());
  const runG = new Function('nodes', ln + 'return "after";');
  assert.equal(runG({ input: null }), undefined, '节点表清空：早退（后面读 nodes.input 不会走到）');
  assert.equal(runG({ input: {} }), 'after', '输入框在：照常往下走');
  const gBad = new Function('nodes', 'return "after";');
  assert.equal(gBad({ input: null }), 'after', '变异体：删掉这行判空，节点表清空时照样往下走（后面读 nodes.input 会抛）');
  // 5) 按路径加附件：顶层函数 addFilesByPath 与建页里给它接输入框的那一行包装。面板已关（输入框不在）
  //    照加不聚焦、不抛——包装里判一次（没给回调）、函数里再判一次（回调没给）
  const af = cut(MAIN, 'async function addFilesByPath(paths, focusInput) {', '\n}\n');
  const WRAP = '  harnessAddFilesByPath = (paths) => addFilesByPath(paths, () => { if (nodes.input) nodes.input.focus(); });\n';
  assert.ok(MAIN.includes(WRAP), 'main.js 里找不到建页时给加附件接输入框的那一行');
  const mkAf = (src, input, focusSub = null, wrapSrc = WRAP) => {
    const log = [];
    const HG = { atts: [] };
    const add = new Function('_HARNESS_IMG_EXT', '_HG', 'focusInput', 'showBanner', 'fetch', '_UI',
      src + '\nreturn addFilesByPath;')(
      /\.(png|jpe?g)$/i, HG, undefined, (m) => log.push(['banner', m]),
      () => { throw new Error('非图片不该发请求'); }, { get: () => ({ focusSub }) });
    const run = new Function('addFilesByPath', 'nodes',
      'let harnessAddFilesByPath;\n' + wrapSrc + '\nreturn harnessAddFilesByPath;')(add, { input });
    return { run, log, HG, add };
  };
  const afA = mkAf(af, null);
  await afA.run(['D:/a.txt']);
  assert.deepEqual([afA.HG.atts.map((x) => x.name), afA.log.length], [['a.txt'], 1], '附件加上了（节点表清空也照加）');
  await afA.add(['D:/c.txt']);
  assert.deepEqual([afA.HG.atts.map((x) => x.name), afA.log.filter((x) => x[0] === 'banner').length,
    afA.log.filter((x) => x[0] === 'focus').length], [['a.txt', 'c.txt'], 2, 0], '直接调、没给聚焦回调：照加、提示、不聚焦、不抛');
  const afB = mkAf(af, { focus: () => afB.log.push(['focus']) });
  await afB.run(['D:/b.txt']);
  assert.deepEqual(afB.log.map((x) => x[0]), ['banner', 'focus'], '输入框在：加完聚焦一次');
  const afBad = mkAf(af, null, null, mutant(WRAP, 'if (nodes.input) nodes.input.focus();', 'nodes.input.focus();'));
  await assert.rejects(() => afBad.run(['D:/a.txt']), TypeError, '包装行变异体：不判空，节点表清空时抛');
  const afBad2 = mkAf(mutant(af, '    if (focusInput) focusInput();', '    focusInput();'), null);
  await assert.rejects(() => afBad2.add(['D:/a.txt']), TypeError, 'addFilesByPath 变异体：不判空，没给聚焦回调时抛');
  // 焦点在子代理详情上（只读视图）：不往主会话挂附件——附件条此刻不显示，挂上了也看不见、回主会话才冒出来；
  // 与附件钮、截图入口同一个口径。回 false：拖放的处理函数据此走通用打开，不是把文件吞掉
  const FOCUS_LINE = "if (_UI.get().focusSub) { showBanner('子代理详情是只读视图，回到主会话再加附件', 2500); return false; }\n";
  const afFocus = mkAf(af, { focus: () => afFocus.log.push(['focus']) }, { key: 'a1' });
  assert.equal(await afFocus.run(['D:/a.txt']), false, '焦点视图下回「没接住」');
  assert.deepEqual([afFocus.HG.atts.length, afFocus.log], [0, [['banner', '子代理详情是只读视图，回到主会话再加附件']]],
    '附件没挂、提示一句、不聚焦');
  // 对照（变异）：不判焦点——焦点视图下也挂上了
  const afNoFocus = mkAf(mutant(af, FOCUS_LINE, ''), { focus: () => {} }, { key: 'a1' });
  await afNoFocus.run(['D:/a.txt']);
  assert.equal(afNoFocus.HG.atts.length, 1, '变异体：焦点视图下附件照样挂上');
  // 拖放入口同步回「没接住」（有一条调用方不等结果，回 Promise 它认不出）
  assert.ok(MAIN.includes("if (_UI.get().focusSub) { harnessAddFilesByPath(paths); return false; }"),
    '焦点视图下拖放入口同步回 false');
});

test('节点表（domrefs.js）：十个节点初值全空；bindNode 只认表里的键；回归页的两个写入口直接写表', async () => {
  const { nodes, bindNode, set__hgFlow, set__hgInput } = await web('harness/domrefs.js');
  const KEYS = ['wrap', 'flow', 'flowSub', 'input', 'rail', 'file', 'inputCard', 'subPane', 'subBody', 'subTabs'];
  assert.deepEqual(Object.keys(nodes).sort(), KEYS.slice().sort());
  assert.deepEqual(KEYS.filter((k) => nodes[k] !== null), [], '一进来十个节点都还没有');
  const el = { tag: 'flow' };
  bindNode('flow', el);
  assert.equal(nodes.flow, el);
  bindNode('nope', { x: 1 });
  assert.deepEqual(Object.keys(nodes).sort(), KEYS.slice().sort(), '表外的键不写进表');
  assert.equal('nope' in nodes, false);
  bindNode('flow', null);
  assert.equal(nodes.flow, null, '卸掉时交回 null');
  assert.equal(set__hgFlow(el), el, '写入口把值原样交回（回归页的赋值语句要值）');
  assert.equal(nodes.flow, el);
  assert.equal(set__hgInput(el), el);
  assert.equal(nodes.input, el);
  nodes.flow = null; nodes.input = null;
  // 对照（变异）：不认表就写——传错的键悄悄进表
  const bad = await loadSource(mutant(read('harness/domrefs.js'),
    'if (Object.prototype.hasOwnProperty.call(nodes, key)) nodes[key] = el;', 'nodes[key] = el;'));
  bad.bindNode('nope2', 1);
  assert.equal('nope2' in bad.nodes, true, '变异体：表外的键进了表，正面断言应报');
});

test('state.js 只剩非 DOM 的共享状态：导出清单、isNearBottom 按 nodes.flow 量、_hgHasHistory 按会话列表查', async () => {
  const STATE = await web('harness/state.js');
  assert.deepEqual(Object.keys(STATE).sort(), ['_hgConn', '_hgCtxInFlight', '_hgCtxPollPending', '_hgHasHistory', 'isNearBottom',
    'set__hgConn', 'set__hgCtxInFlight', 'set__hgCtxPollPending']);
  const SRC = read('harness/state.js');
  assert.ok(!/\b(_hgFlow|_hgInput|_hgWrap|_hgSubPaneEl|_hgInputCard|_hgSubBodyEl|_hgSubTabsEl|_hgOverlayEl|_hgFileEl)\b/.test(SRC),
    'state.js 里还有 DOM 节点的名字');
  assert.ok(!/set__hg\w*El\b/.test(SRC), 'state.js 里还有节点 setter');
  const { nodes } = await web('harness/domrefs.js');
  nodes.flow = { scrollHeight: 500, scrollTop: 300, clientHeight: 100 };
  assert.equal(STATE.isNearBottom(), true, '离底 100px：算贴着底');
  nodes.flow.scrollTop = 281;
  assert.equal(STATE.isNearBottom(), true, '离底 119px：还算贴着底');
  nodes.flow.scrollTop = 280;
  assert.equal(STATE.isNearBottom(), false, '离底 120px：不算贴着底');
  nodes.flow = null;
  assert.equal(STATE.isNearBottom(), false, '节点表清空（面板关了）：返回 false 不抛');
  // 对照（变异）：不判空——节点表清空后直接抛（旧行为）
  const badNull = await loadSource(mutant(SRC, 'return !!f && f.scrollHeight', 'return f.scrollHeight'), 'harness/state.js');
  assert.throws(() => badNull.isNearBottom(), TypeError, '变异体：不判空时节点表清空就抛');
  // 对照（变异）：门槛改小——119px 离底被当成不在底了
  const bad = await loadSource(mutant(SRC, 'clientHeight < 120', 'clientHeight < 100'), 'harness/state.js');
  nodes.flow = { scrollHeight: 500, scrollTop: 281, clientHeight: 100 };
  assert.equal(bad.isNearBottom(), false, '变异体：离底 119px 判成不在底了，正面断言应报');
  nodes.flow = null;
  // _hgHasHistory 按会话清单的 has_history 查
  const { _HG } = await web('harness/base.js');
  const old = _HG.sessions;
  _HG.sessions = [{ sid: 'a', has_history: true }, { sid: 'b' }];
  assert.deepEqual([STATE._hgHasHistory('a'), STATE._hgHasHistory('b'), STATE._hgHasHistory('zz')], [true, false, false]);
  _HG.sessions = old;
});

test('pageOn.node 分派：原生节点按名交给 bindNode；分屏的几个节点另挂拖动 / 滚轮 / 点击；交回 null 只清不挂', () => {
  const N0 = MAIN.indexOf('    node(key, el) {');
  const N1 = MAIN.indexOf('\n    },\n  };', N0);
  assert.ok(N0 > 0 && N1 > N0, 'main.js 里找不到 pageOn.node');
  const SEG = MAIN.slice(N0, N1 + 6);
  const build = (src) => {
    const binds = [], resizes = [];
    const click = () => {};
    const wheel = () => {};
    const api = new Function('bindNode', 'subBodyClick', '_subBindResize', 'subTabsWheel', 'return ({' + src + '\n});')(
      (k, el) => binds.push([k, el]), click, (el) => resizes.push(el), wheel);
    return { binds, resizes, click, wheel, api };
  };
  const r = build(SEG);
  const e = (name) => ({ name, added: [], addEventListener(t, fn, o) { this.added.push([t, fn, o]); } });
  for (const k of ['flow', 'flowSub', 'input', 'rail', 'file', 'subPane', 'inputCard']) {
    const el = e(k);
    r.api.node(k, el);
    assert.deepEqual(r.binds.at(-1), [k, el], k + ' 交给 bindNode');
  }
  const body = e('body');
  r.api.node('subBody', body);
  assert.deepEqual([r.binds.at(-1), body.onclick], [['subBody', body], r.click], '页体：节点交给表，点击挂上去');
  const res = e('res');
  r.api.node('subRes', res);
  assert.deepEqual(r.resizes, [res], '分隔条：交给拖动器（不入节点表）');
  assert.ok(!r.binds.some(([k]) => k === 'subRes'));
  const tabs = e('tabs');
  r.api.node('subTabs', tabs);
  assert.deepEqual([r.binds.at(-1), tabs.added], [['subTabs', tabs], [['wheel', r.wheel, { passive: false }]]]);
  // 交回 null：表清掉；拖动器 / 监听不挂空节点
  r.api.node('subRes', null);
  r.api.node('subTabs', null);
  r.api.node('subBody', null);
  assert.deepEqual([r.resizes.length, r.binds.at(-1)], [1, ['subBody', null]]);
  const nb = r.binds.length;
  r.api.node('unknown', e('u'));
  assert.equal(r.binds.length, nb, '不认识的键什么都不做');
  // 对照（变异）：分隔条那一支没了——拖宽条挂不上拖动
  const bad = build(mutant(SEG, "      else if (key === 'subRes') { if (el) _subBindResize(el); }\n", ''));
  bad.api.node('subRes', e('res'));
  assert.deepEqual(bad.resizes, [], '变异体：分隔条没交给拖动器，正面断言应报');
});

test('右键引用入口：ctxQuote 把菜单里的「谁、引什么」写进引用条并收起菜单；没菜单什么都不做；ctxClose 直接收起', () => {
  const C0 = MAIN.indexOf('    ctxClose: () => _UI.set({ ctxMenu: null }),');
  const C1 = MAIN.indexOf('\n    // 原生节点交回', C0);
  assert.ok(C0 > 0 && C1 > C0, 'main.js 里找不到 ctxClose / ctxQuote');
  const SEG = MAIN.slice(C0, C1);
  const build = (src, state) => {
    const got = [];
    const ui = { state, set(p) { Object.assign(this.state, p); }, get() { return this.state; } };
    const api = new Function('_UI', 'setQuote', 'return ({' + src + '\n});')(ui, (q) => got.push(q));
    return { got, ui, api };
  };
  const a = build(SEG, { ctxMenu: { x: 1, y: 2, who: '我', text: '原文' } });
  a.api.ctxQuote();
  assert.deepEqual(a.got, [{ who: '我', text: '原文' }], '点了「引用此消息」：只把谁与原文交给引用条');
  assert.equal(a.ui.state.ctxMenu, null, '菜单收起');
  const b = build(SEG, { ctxMenu: null });
  b.api.ctxQuote();
  assert.deepEqual([b.got, b.ui.state.ctxMenu], [[], null], '菜单已经没了：不写引用条');
  const c = build(SEG, { ctxMenu: { who: 'AI', text: 't' } });
  c.api.ctxClose();
  assert.deepEqual([c.got, c.ui.state.ctxMenu], [[], null]);
  // 对照（变异）：不清菜单——点了引用菜单还开着
  const bad = build(SEG.replace('      _UI.set({ ctxMenu: null });\n      if (m) setQuote', '      if (m) setQuote'),
    { ctxMenu: { who: '我', text: '原文' } });
  bad.api.ctxQuote();
  assert.notEqual(bad.ui.state.ctxMenu, null, '变异体：菜单没收起，正面断言应报');
});

test('欢迎页与系统卡的状态写入口：showWelcome 写「欢迎页在、卡清空」；renderSysCard 关掉欢迎页、追加一张卡（不自己回底，回底归 SysCards 的 cardsLanded）', () => {
  const ui = { state: { welcome: false, sysCards: [{ title: '旧卡', rows: [] }] },
    set(p) { Object.assign(this.state, p); }, get() { return this.state; } };
  const sw = cut(read('harness/sessions.js'), '  function showWelcome() {', '\n  }\n');
  const showWelcome = new Function('_UI', sw + '\nreturn showWelcome;')(ui);
  showWelcome();
  assert.deepEqual(ui.state, { welcome: true, sysCards: [] }, '欢迎页出来、上一批卡清掉');
  const rs = cut(read('harness/chatctl.js'), '  function renderSysCard(title, rows) {', '\n  }\n');
  let bottoms = 0;
  const toBottom = () => { bottoms++; };
  const renderSysCard = new Function('_UI', 'toBottom', rs + '\nreturn renderSysCard;')(ui, toBottom);
  ui.state = { welcome: true, sysCards: [] };
  const rows = [['/help', '看帮助']];
  renderSysCard('内建命令', rows);
  const first = ui.state.sysCards;
  assert.deepEqual([ui.state.welcome, first, bottoms], [false, [{ title: '内建命令', rows }], 0],
    '欢迎页让位、追一张卡；toBottom 不在这里调（那一拍卡还没落 DOM）');
  renderSysCard('第二张', [['a', 'b']]);
  assert.equal(ui.state.sysCards.length, 2, '再来一张：追加不是覆盖');
  assert.notEqual(ui.state.sysCards, first, '整份换引用（仓库才判得出变了）');
  assert.equal(ui.state.sysCards[0], first[0], '旧卡对象原样留着');
  assert.equal(bottoms, 0, '两次都不自己回底');
  // 对照（变异）：覆盖旧卡——第二张一来第一张没了
  const bad = new Function('_UI', 'toBottom', mutant(rs, '_UI.get().sysCards.concat([{ title, rows }])', '[{ title, rows }]') + '\nreturn renderSysCard;')(ui, toBottom);
  bad('第三张', [['c', 'd']]);
  assert.equal(ui.state.sysCards.length, 1, '变异体：覆盖了，正面断言应报');
});

test('SysCards：卡落进 DOM 之后经 on.cardsLanded 回底（layout effect 真跑）；空列表不调；变异要报', async () => {
  const syscardsStub = async (mut) => {
    let src = mut ? mutant(read('harness/page/syscards.js'), mut[0], mut[1]) : read('harness/page/syscards.js');
    src = src.replace('"react/jsx-runtime"', JSON.stringify(CTX_JSX)).replace('"react"', JSON.stringify(CTX_HOOKS));
    return (await loadSource(src + '\n// ' + Math.random() + '\n', 'harness/page/syscards.js')).SysCards;
  };
  const SysCards = await syscardsStub();
  const mk = (list) => { CTX_S.layouts.length = 0; const calls = []; SysCards({ list, on: { cardsLanded: () => calls.push(1) } }); return { calls, fn: CTX_S.layouts[0].fn, deps: CTX_S.layouts[0].deps }; };
  const a = mk([]);
  assert.equal(CTX_S.layouts.length, 1, '组件总登记一个 layout effect');
  a.fn();
  assert.deepEqual(a.calls, [], '空列表：不回底');
  const list1 = [{ title: 'T', rows: [] }];
  const b = mk(list1);
  b.fn();
  assert.deepEqual(b.calls, [1], '有卡：DOM 提交后调 cardsLanded（回底量得到卡的高度）');
  assert.equal(b.deps[0], list1, 'effect 依赖 list（新数组才重跑；deps 写成空只在挂载那一拍回底）');
  const c = mk(null); c.fn();
  assert.deepEqual(c.calls, [], 'list 为 null 也不调');
  // 对照（变异）：不调 cardsLanded / 不判空列表——正面断言必须报
  const dead = await syscardsStub(['if (list && list.length && on && on.cardsLanded) on.cardsLanded();', 'void 0;']);
  CTX_S.layouts.length = 0;
  const d = []; dead({ list: [{ title: 'T', rows: [] }], on: { cardsLanded: () => d.push(1) } }); CTX_S.layouts[0].fn();
  assert.deepEqual(d, [], '变异体：卡落了不回底');
  const always = await syscardsStub(['if (list && list.length && on && on.cardsLanded) on.cardsLanded();', 'if (on && on.cardsLanded) on.cardsLanded();']);
  CTX_S.layouts.length = 0;
  const e2 = []; always({ list: [], on: { cardsLanded: () => e2.push(1) } }); CTX_S.layouts[0].fn();
  assert.deepEqual(e2, [1], '变异体：空列表也回底（自检）');
});

test('切会话时欢迎页与系统卡的状态（源码钉）：没有会话 → 欢迎页出来；进了会话 → 两者清掉让位给会话流', () => {
  const V4 = read('harness/v4main.js');
  assert.ok(V4.includes('try { showWelcome(); } catch (e) {}       // 写状态：流容器里的欢迎页由 React 画'),
    '没有会话的分支写欢迎页状态');
  assert.ok(V4.includes('_UI.set({ welcome: false, sysCards: [] });   // 进了会话：欢迎页与本地结果卡让位给会话流'));
});

test('会话流挂宿主只摘自己上一次的 .fl-root（源码钉）：流容器里页面骨架画的欢迎页、系统卡不被清掉', () => {
  const CV = read('harness/flow/convhost.js');
  assert.ok(CV.includes("const prevRoot = host.querySelector('.fl-root');\n  if (prevRoot) prevRoot.remove();"),
    '挂根前只摘上一次的流根');
  assert.ok(!/host\.(replaceChildren|innerHTML|textContent|firstChild|lastChild|childNodes)/.test(CV),
    '不清空宿主（欢迎页与系统卡画在同一个容器里）：replaceChildren / innerHTML / textContent / childNodes 逐个删都不许');
  assert.ok(CV.includes('      try { root.unmount(); } finally { el.remove(); }'), '关流时卸根，并把那一个 .fl-root 摘掉（unmount 抛了也摘）');
});

test('关面板清场把界面状态里的右键菜单、欢迎页、系统卡与 Proxy 状态复位（重开面板是新的）', () => {
  const SH = read('harness/shell.js');
  const LINE = cut(SH, "  _UI.set({ ctxMenu: null, welcome: false, sysCards: [], proxy: { txt: '检测中…', cls: '' } });", '\n');
  assert.ok(!/_HG\.ctxMenu/.test(SH), '_HG 上没有 ctxMenu 这个字段');
  const run = (src) => {
    const got = [];
    new Function('_UI', src + '\n')({ set: (p) => got.push(p) });
    return got;
  };
  assert.deepEqual(run(LINE), [{ ctxMenu: null, welcome: false, sysCards: [], proxy: { txt: '检测中…', cls: '' } }],
    '清场把四个全局仓库字段一起复位（它们在全局仓库上，不随面板 DOM 消失）');
});

test('回归页的 _hgFlow / _hgInput（源码钉）：别名走 nodes（定义方 domrefs.js），生成器里也登记着别名', () => {
  const REG = read('regress.js');
  assert.ok(REG.includes("import { nodes } from './harness/domrefs.js';"));
  assert.ok(REG.includes("import { set__hgFlow, set__hgInput } from './harness/domrefs.js';"));
  assert.ok(REG.includes('  _hgFlow: () => nodes.flow,') && REG.includes('  _hgInput: () => nodes.input,'));
  assert.ok(REG.includes('  _hgFlow: set__hgFlow,') && REG.includes('  _hgInput: set__hgInput,'));
  const GEN = fs.readFileSync(path.join(projectRoot, 'tools/js-tooling/gen-regress.mjs'), 'utf8');
  assert.ok(GEN.includes("const NODE_ALIAS = { _hgFlow: 'flow', _hgInput: 'input' };"));
  assert.ok(GEN.includes("const NODE_FILE = 'js/harness/domrefs.js';"));
});
