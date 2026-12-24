// 内置网页（net/web-panel 等）的测试：纯函数（web-pure.js）、WebPane 组件 SSR 结构与事件接线、
// 控制器在节点里的行为（快照、收藏自愈、owner 仲裁、地址提交）。真实 Electron webview 与拖拽留待用户验收。
// 只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {}, dataset: {},
  classList: { contains: () => false, add() {}, remove() {}, toggle() {} }, ...extra });

globalThis.window = globalThis.window || T();
try { if (!globalThis.navigator) globalThis.navigator = { sendBeacon() {} }; } catch (_) {}
globalThis.document = globalThis.document || {
  body: T(), createElement: () => T(), querySelectorAll: () => [], querySelector: () => null,
  getElementById: () => null, addEventListener() {}, removeEventListener() {}, activeElement: null,
};
globalThis.MutationObserver = globalThis.MutationObserver || class { observe() {} disconnect() {} };
globalThis.getComputedStyle = globalThis.getComputedStyle || (() => ({ visibility: 'visible' }));
globalThis.localStorage = (() => {
  const m = new Map();
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k), clear: () => m.clear() };
})();
globalThis.__webLog = { banners: [], fetches: [] };
globalThis.fetch = (url, o) => {
  globalThis.__webLog.fetches.push([String(url), o && o.body ? JSON.parse(o.body) : null]);
  return Promise.resolve({ json: async () => ({ ok: true, items: [], web_session: null, web_favs: [] }) });
};

stubWeb('core/shell.js', `
export const shell = {
  get available() { return !!globalThis.__webShell.available; },
  get raw() { return null; },
  has: (n) => !!(globalThis.__webShell.has && globalThis.__webShell.has[n]),
  onWebTabOpen() {}, onPwSavePrompt() {}, onPwSuggest() {}, onPwSuggestHide() {},
  pwSiteList: (...a) => globalThis.__webShell.pwSiteList(...a),
  pwSiteReveal: (...a) => globalThis.__webShell.pwSiteReveal(...a),
  pwSiteDelete: (...a) => globalThis.__webShell.pwSiteDelete(...a),
  pwSiteFill: (...a) => globalThis.__webShell.pwSiteFill(...a),
};`);
stubWeb('core/util.js', `
export const activePortId = null;
export const connections = (globalThis.__webConns = {});
export const tabs = { insertBefore() {}, querySelector: () => null };
export const termArea = { appendChild() {}, querySelector: () => null };
export const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
export const showBanner = (t) => { globalThis.__webLog.banners.push(String(t)); };
`);
stubWeb('core/tabs.js', `
export function _initTabDrag() {} export function addEditorCloseGuard() {} export function addSwitchFollow() {}
export function addSwitchGuard() {} export function addTabDisposed(fn) { (globalThis.__webDisposed = globalThis.__webDisposed || []).push(fn); } export function switchTab() {}
export function tabClose() {} export function tabSignal() { return new AbortController().signal; }`);
stubWeb('core/timers.js', `export function interval() { return 0; }
export function timeout(fn, ms) { if (ms === 0) fn(); return 0; }`);
stubWeb('core/raf.js', `export function raf() {}`);
stubWeb('term/sidebar.js', `export function refreshSidebar() {}`);
stubWeb('net/downloads.js', `export const DL = {};`);
globalThis.__webShell = { available: false };

const pure = await web('net/web-pure.js');
const ctl = await web('net/web-panel-ctl.js');
const { WebPane } = await web('net/web-panel.js');
const { createStore } = await web('core/store.js');
const { createElement } = await import('react');
const render = await serverRenderer();

// ---- 纯函数 ----

test('web-pure：短地址、规整（非法 scheme 拦成空，裸主机补 http）、宿主与缩放键', () => {
  assert.equal(pure.webShortUrl('https://example.com/a/b/'), 'example.com/a/b');
  assert.equal(pure.webShortUrl('https://example.com/a?x=1'), 'example.com/a?x=1');
  assert.equal(pure.webShortUrl('not a url'), 'not a url', '非 URL 原样返回');
  assert.equal(pure.webNormUrl('  '), '');
  for (const bad of ['file:///c:/a', 'javascript:alert(1)', 'data:text/html,x', 'vbscript:msgbox']) {
    assert.equal(pure.webNormUrl(bad), '', '非法 scheme 拦成空: ' + bad);
  }
  assert.equal(pure.webNormUrl('https://a.com'), 'https://a.com');
  assert.equal(pure.webNormUrl('about:blank'), 'about:blank');
  assert.equal(pure.webNormUrl('localhost:8080'), 'http://localhost:8080');
  assert.equal(pure.webNormUrl('  example.com  '), 'http://example.com');
  assert.equal(pure.webHostOf('https://a.com:8443/x'), 'a.com:8443');
  assert.equal(pure.webHostOf('not a url'), '');
  assert.equal(pure.zoomKey('a.com'), 'web-zoom:a.com');
  assert.equal(pure.clampZoom(0), 0.5);
  assert.equal(pure.clampZoom(9), 2);
  assert.equal(pure.clampZoom(0.1), 0.5);
  assert.equal(pure.clampZoom(NaN), 1);
});

test('web-pure：会话/收藏净化、备注、标题与站点文本', () => {
  const s = pure.sanitizeSession({ stack: ['https://a', 'about:blank', 'https://b'], idx: 99 });
  assert.deepEqual(s, { stack: ['https://a', 'https://b'], idx: 1 });
  assert.equal(pure.sanitizeSession({ stack: [] }).idx, -1);
  assert.equal(pure.sanitizeSession(null), null);
  assert.equal(pure.sanitizeSession({ stack: 'x' }), null);
  const long = Array.from({ length: 60 }, (_, i) => 'u' + i);
  assert.equal(pure.sanitizeSession({ stack: long, idx: 59 }).stack.length, 50);
  assert.equal(pure.sanitizeFavs('oops'), null);
  assert.deepEqual(pure.sanitizeFavs([{ url: 'https://a' }, null, { no: 1 }, { url: 2 }, { url: 'https://b', title: 'B' }]),
    [{ url: 'https://a' }, { url: 'https://b', title: 'B' }]);
  const favs = [{ url: 'https://a', title: 'A' }, { url: 'https://b' }];
  assert.equal(pure.isStarred(favs, 'https://a'), true);
  assert.equal(pure.isStarred(favs, 'https://c'), false);
  assert.equal(pure.applyNote(favs, 9, 'x'), false);
  assert.equal(pure.applyNote(favs, 1, '  备注  '), true);
  assert.equal(favs[1].note, '备注');
  assert.equal(pure.applyNote(favs, 1, '   '), true);
  assert.equal('note' in favs[1], false, '留空即清除');
  assert.equal(pure.applyNote(favs, 0, 'x'.repeat(300)), true);
  assert.equal(favs[0].note.length, pure.NOTE_MAX);
  assert.equal(pure.panelLabel(''), '网页');
  assert.equal(pure.panelLabel('  '), '网页');
  assert.equal(pure.panelLabel(' 标题 '), '标题');
  assert.equal(pure.panelLabel('a'.repeat(50)).length, 24);
  assert.equal(pure.favLabel({ url: 'https://x/y', title: 'T', note: 'N' }), 'N');
  assert.equal(pure.favLabel({ url: 'https://x/y', title: 'T' }), 'T');
  assert.equal(pure.favLabel({ url: 'https://x/y' }), 'x/y');
  assert.equal(pure.siteText('https://a.com/p'), 'a.com/p');
  // 栈顶取值：跳过脏 about:blank 并压游标
  assert.equal(pure.webNavTop({ _nav: { stack: ['https://a', 'https://b', 'about:blank'], idx: 2 } }), 'https://b');
  assert.equal(pure.webNavTop({ _nav: { stack: ['about:blank'], idx: 0 } }), '');
});

test('web-pure：弹层定位（下方放不下翻上方，都放不下钳底；候选弹层避让与翻上方）', () => {
  // 锚点贴顶，菜单放得下下方 → 在下方
  let p = pure.menuPos({ top: 2, bottom: 40, right: 320 }, 100, 1000, 700);
  assert.equal(p.top, 46);
  assert.equal(p.right, 1000 - 320 - 4);
  // 下方放不下、上方放得下 → 翻上方
  p = pure.menuPos({ top: 620, bottom: 660, right: 300 }, 200, 1000, 700);
  assert.equal(p.top, 620 - 200 - 6);
  // 上下都放不下 → 钳在底边内侧
  p = pure.menuPos({ top: 300, bottom: 340, right: 300 }, 600, 1000, 700);
  assert.equal(p.top, Math.max(8, 700 - 600 - 8));
  // 候选弹层：左缘越界钳进视口；下方越界翻到上方
  let s = pure.sugPos({ left: 100, top: 50 }, { left: 10, top: 10, height: 20 }, 200, 80, 1000, 700);
  assert.deepEqual(s, { left: 110, top: 86 });
  s = pure.sugPos({ left: 900, top: 50 }, { left: 10, top: 10, height: 20 }, 200, 80, 1000, 700);
  assert.equal(s.left, 1000 - 200 - 8);
  s = pure.sugPos({ left: 100, top: 50 }, { left: 10, top: 600, height: 20 }, 200, 80, 1000, 700);
  assert.equal(s.top, Math.max(8, 50 + 600 - 80 - 6));
});

// ---- WebPane 组件：SSR 结构与事件接线 ----

function loadPane(stubs = {}) {
  const mk = 'data:text/javascript,' + encodeURIComponent(
    'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
    + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
  const reactStub = 'data:text/javascript,' + encodeURIComponent(
    'export function useSyncExternalStore(sub, get) { return get(); }');
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { return { el, renders: [], render(n) { this.renders.push(n); }, unmount() { this.unmounted = true; } }; }');
  const flushMod = 'data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { globalThis.__webLog.flushed = (globalThis.__webLog.flushed || 0) + 1; fn(); }');
  const ctlStub = 'data:text/javascript,' + encodeURIComponent(
    'export const webApi = (globalThis.__webApi = {});\n'
    + 'export function _webAct(a, w) { globalThis.__webLog.acts.push([a, w]); }\n'
    + 'export const __webUiIsOwner = () => true, __fcDiag = () => "diag";\n'
    + 'export const __webTabUrl = 1, __webTabHist = 2, __webTabTitle = 3, __webTabLoad = 4, __webTabShot = 5, __webTabNew = 6, __newWindow = 7, __webTabDead = 8;');
  let src = read('net/web-panel.js')
    .replace('"react/jsx-runtime"', JSON.stringify(mk))
    .replace('"react"', JSON.stringify(reactStub))
    .replace('"react-dom/client"', JSON.stringify(rootMod))
    .replace('"react-dom"', JSON.stringify(flushMod))
    .replace('"./web-panel-ctl.js"', JSON.stringify(ctlStub));
  return loadSource(src + '\n// ' + Math.random(), 'net/web-panel.js').then((m) => ({ mod: m, ctlStub }));
}

function expand(node) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map(expand);
  if (typeof node.type === 'function') return expand(node.type(node.props));
  if (node.props && node.props.children !== undefined) {
    return { ...node, props: { ...node.props, children: expand(node.props.children) } };
  }
  return node;
}
function walk(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out;
  if (Array.isArray(node)) { node.forEach((n) => walk(n, pred, out)); return out; }
  if (node.type && node.props) {
    if (pred(node)) out.push(node);
    walk(node.props.children, pred, out);
  }
  return out;
}
const makeStore = (init) => ({ get: () => init, subscribe: () => () => {} });

test('WebPane · 结构：工具栏（pw → dl → read 顺序）、地址栏、宿主区/阅读区/错误层与按钮态', async () => {
  const conn = { wrap: { dataset: { portId: 'web:1' } }, _webStore: makeStore({ canBack: true, canFwd: false,
    starred: true, starBusy: false, claudeBusy: false }) };
  const html = render(createElement(WebPane, { conn }));
  assert.ok(html.includes('class="web-bar"'));
  const iBack = html.indexOf('data-web="back"'), iFwd = html.indexOf('data-web="fwd"'),
    iRe = html.indexOf('data-web="reload"'), iPos = html.indexOf('data-web-input'),
    iStar = html.indexOf('data-web="star"'), iPw = html.indexOf('data-web="pw"'),
    iDl = html.indexOf('data-web="dl"'), iRead = html.indexOf('data-web="read"'), iCl = html.indexOf('data-web="claude"');
  assert.ok(iBack < iFwd && iFwd < iRe && iRe < iPos && iPos < iStar && iStar < iPw && iPw < iDl && iDl < iRead && iRead < iCl,
    '按钮顺序：back/fwd/reload/地址栏/star/pw/dl/read/claude');
  assert.ok(html.includes('placeholder="输入网址，回车打开"'));
  assert.ok(/class="dl-badge" style="display:none"/.test(html), '角标节点在，初始隐藏');
  assert.ok(html.includes('data-web-body') && html.includes('class="web-frame web-host"'));
  assert.ok(/class="web-reader" data-web-reader="true" style="display:none"/.test(html));
  assert.ok(html.includes('data-web-err="read"') && html.includes('data-web-err="dismiss"') && html.includes('页面加载异常'));
  // 前进禁用（false），后退不禁用；星标高亮 + 取消收藏标题
  assert.ok(/data-web="back"[^>]*title="后退（基于本面板导航记录）"/.test(html));
  assert.ok(!/data-web="back"[^>]*disabled/.test(html));
  assert.ok(/data-web="fwd"[^>]*disabled/.test(html));
  assert.ok(/data-web="star"[^>]*title="取消收藏当前页"/.test(html));
  assert.ok(/data-web="star"[^>]*style="color:var\(--accent\)"/.test(html));
  // 初始状态（canBack/canFwd 未定）：两个钮都不禁用
  const html0 = render(createElement(WebPane, { conn: { wrap: conn.wrap, _webStore: makeStore({ canBack: undefined, canFwd: undefined,
    starred: false, starBusy: false, claudeBusy: true }) } }));
  assert.ok(!/data-web="back"[^>]*disabled/.test(html0) && !/data-web="fwd"[^>]*disabled/.test(html0));
  assert.ok(/data-web="star"[^>]*title="收藏当前页"/.test(html0));
  assert.ok(!/data-web="star"[^>]*style="color/.test(html0));
  assert.ok(html0.includes('>取页中…<'));
});

test('WebPane · 事件接线：各按钮把动作名与 wrap 交给控制器；挂载走 flushSync 且登记 mountPane', async () => {
  const { mod } = await loadPane();
  globalThis.__webLog.acts = [];
  const wrap = { dataset: { portId: 'web:9' } };
  const conn = { wrap, _webStore: makeStore({ canBack: true, canFwd: true,
    starred: false, starBusy: false, claudeBusy: false }) };
  const tree = expand(mod.WebPane({ conn }));
  for (const a of ['back', 'fwd', 'reload', 'star', 'pw', 'dl', 'read', 'claude']) {
    const btn = walk(tree, (n) => n.props['data-web'] === a)[0];
    assert.ok(btn && typeof btn.props.onClick === 'function', '有按钮 ' + a);
    btn.props.onClick();
    assert.deepEqual(globalThis.__webLog.acts.pop(), [a, wrap]);
  }
  assert.ok(tree.props.className === 'web-pane');
  // mountWebPane：flushSync 同步 render + 登记 webApi.mountPane
  const host = { el: true };
  const root = mod.mountWebPane({ wrap: host, _webStore: conn._webStore });
  assert.equal(root.el, host);
  assert.equal(root.renders.length, 1);
  assert.equal(globalThis.__webLog.flushed, 1);
  assert.equal(globalThis.__webApi.mountPane, mod.mountWebPane);
  // 关 tab 时经 addTabDisposed 卸载 React 根（每连接一次）
  const disposed = globalThis.__webDisposed || [];
  assert.ok(Array.isArray(disposed) && disposed.length >= 1, '登记了 tab 销毁钩子');
  const c2 = { _webRoot: root };
  disposed.forEach((fn) => fn(c2));
  assert.equal(root.unmounted, true, '关 tab 卸载 React 根');
  assert.equal(c2._webRoot, null);
});

// ---- 控制器：快照、收藏自愈、owner 仲裁、地址提交 ----

test('web-panel-ctl：_webSnap 快照字段（历史、收藏、忙碌）', () => {
  globalThis.localStorage.setItem('web-favs', JSON.stringify([{ url: 'https://a', title: 'A' }]));
  const c = { _nav: { stack: ['https://a'], idx: 0 }, _ui: { reader: false, zoom: 1 } };
  const s = ctl._webSnap(c);
  assert.deepEqual(s, { canBack: undefined, canFwd: undefined, starred: true, starBusy: false, claudeBusy: false });
  const c2 = { _nav: { stack: ['https://b'], idx: 0 }, _ui: { reader: true, zoom: 1 }, _canBack: true, _canFwd: false,
    _loading: true, _starBusy: 'https://b', _claudeBusy: true };
  const s2 = ctl._webSnap(c2);
  assert.equal(s2.canBack, true); assert.equal(s2.canFwd, false);
  assert.equal(s2.starred, false); assert.equal(s2.starBusy, true); assert.equal(s2.claudeBusy, true);
  // 收藏视图缓存：写盘后下一拍快照可见新值；畸形值经快照路径也触发回写自愈
  ctl._webFavsSave([{ url: 'https://b', title: 'B' }]);
  assert.equal(ctl._webSnap(c2).starred, true, '写盘后快照看到新收藏');
  assert.equal(ctl._webSnap(c).starred, false);
  globalThis.localStorage.setItem('web-favs', '{"bad":1}');
  assert.equal(ctl._webSnap(c).starred, false);
  assert.equal(globalThis.localStorage.getItem('web-favs'), '[]', '畸形值在快照路径下自愈');
});

test('web-panel-ctl：畸形收藏值自愈成合法数组', () => {
  globalThis.localStorage.setItem('web-favs', '{"not":"array"}');
  assert.deepEqual(ctl._webFavs(), []);
  assert.equal(globalThis.localStorage.getItem('web-favs'), '[]', '畸形值回写自愈');
  globalThis.localStorage.setItem('web-favs', JSON.stringify([{ url: 'https://a' }, { bad: 1 }]));
  assert.deepEqual(ctl._webFavs(), [{ url: 'https://a' }]);
  assert.deepEqual(JSON.parse(globalThis.localStorage.getItem('web-favs')), [{ url: 'https://a' }]);
});

test('web-panel-ctl：owner 仲裁——壳形态下 localStorage 里有别人的新鲜 token 也恒为 owner；非壳形态同样输入让位', async () => {
  // 仲裁在模块求值时跑一次：两种形态各起一份控制器，加载之前先把形态与别人的 token 摆好
  const src = read('net/web-panel-ctl.js') + '\n';
  const other = JSON.stringify({ token: 'other-window', ts: Date.now() });
  const ownerTok = () => { const v = JSON.parse(globalThis.localStorage.getItem('web-ui-owner') || 'null'); return v && v.token; };
  try {
    globalThis.localStorage.setItem('web-ui-owner', other);
    globalThis.__webShell = { available: true };
    const inShell = await loadSource(src + '// owner-shell', 'net/web-panel-ctl.js');
    assert.equal(inShell.__webUiIsOwner(), true, '壳形态：别人占着也不让');
    assert.notEqual(ownerTok(), 'other-window', '壳形态：token 换成本页的');
    globalThis.localStorage.setItem('web-ui-owner', other);
    globalThis.__webShell = { available: false };
    const inBrowser = await loadSource(src + '// owner-browser', 'net/web-panel-ctl.js');
    assert.equal(inBrowser.__webUiIsOwner(), false, '非壳形态：别人的 token 还新鲜 → 让位');
    assert.equal(ownerTok(), 'other-window', '非壳形态：没覆盖别人的 token');
  } finally {
    globalThis.localStorage.removeItem('web-ui-owner');
    globalThis.__webShell = { available: false };
  }
});

test('web-panel-ctl：壳形态判定运行时现问——同一份模块切到壳形态后，已知控件命令本地消化、不再发后端', async () => {
  const conn = { portId: 'web:s', _tabId: 'ctl-s', wrap: { querySelector: () => null } };
  const log = globalThis.__webLog.fetches;
  try {
    globalThis.__webShell = { available: false };
    log.length = 0;
    await ctl._webCtl(conn, { act: 'nav', url: 'https://a.example' });
    assert.ok(log.some((f) => f[0] === '/api/web/tabs' && f[1] && f[1].act === 'nav'), '非壳形态：命令发后端');
    log.length = 0;
    globalThis.__webShell = { available: true };
    assert.deepEqual(await ctl._webCtl(conn, { act: 'nav', url: 'https://a.example' }), { ok: true }, '壳形态：本地消化');
    assert.equal(log.length, 0, '壳形态：不发后端');
  } finally {
    globalThis.__webShell = { available: false };
  }
});

test('web-panel-ctl：地址提交（空串静默、非法协议提示、合法地址落栈并下发创建命令）', () => {
  globalThis.__webLog.banners.length = 0;
  globalThis.__webLog.fetches.length = 0;
  assert.equal(ctl._webSubmitUrl('', false, null), false);
  assert.equal(globalThis.__webLog.banners.length, 0, '空输入静默');
  assert.equal(ctl._webSubmitUrl('javascript:alert(1)', false, null), false);
  assert.match(globalThis.__webLog.banners.at(-1), /该协议不允许在内嵌浏览器打开/);
  const wrap = { dataset: { portId: 'web:x' }, className: '', style: {}, classList: { toggle() {}, add() {}, remove() {} },
    querySelector: () => null };
  const conn = { portId: 'web:x', meta: { kind: 'web', label: '网页' }, tab: { querySelector: () => null }, wrap,
    _nav: { stack: [], idx: -1 }, _ui: { reader: false, zoom: 1 }, _tabId: 't1' };
  conn._webStore = createStore(ctl._webSnap(conn));
  assert.equal(ctl._webSubmitUrl('example.com', false, conn), true);
  assert.deepEqual(conn._nav, { stack: ['http://example.com'], idx: 0 });
  assert.ok(globalThis.__webLog.fetches.some((f) => f[0] === '/api/web/tabs' && f[1]
    && f[1].act === 'create' && f[1].url === 'http://example.com'), '规整后的地址下发给控件');
});


test('web-panel-ctl：_pwSiteMenu 异步列表回来后点「显示/删除/填充」用的是当前 items，点外部关闭', async () => {
  assert.equal(ctl._webCur(), null, '空连接表安全');
  const docListeners = [];
  let menuSeq = 0;
  const mks = [];
  const mkEl = (tag) => {
    const el = { tag, id: '', className: '', style: {}, dataset: {}, children: [], html: '', removed: false,
      appendChild(c) { this.children.push(c); },
      remove() { this.removed = true; const i = mks.indexOf(this); if (i >= 0) mks.splice(i, 1); },
      contains(t) { return t === this || t === this.id || (t && t.__in === this); },
      addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; },
      getBoundingClientRect() { return { top: 2, bottom: 30, right: 200, left: 150 }; } };
    Object.defineProperty(el, 'innerHTML', { get() { return this.html; }, set(v) { this.html = String(v); } });
    return el;
  };
  const btn = mkEl('btn');
  const wv = { getURL: () => 'https://site.example/login', getWebContentsId: () => 42 };
  const wrap = { querySelector: (sel) => (sel === '.web-host webview' ? wv : sel === '[data-web="pw"]' ? btn : null) };
  globalThis.__webConns['web:t'] = { portId: 'web:t', meta: { kind: 'web', label: '网页' }, wrap, _tabId: 'ctl-1',
    _nav: { stack: ['https://site.example/login'], idx: 0 }, _ui: { reader: false, zoom: 1 } };
  const calls = [];
  let confirmAnswer = true;
  globalThis.__webShell = {
    available: true, has: {},
    pwSiteList: () => Promise.resolve({ ok: true, items: [{ user: 'alice' }, { user: 'bob' }] }),
    pwSiteReveal: (o, u) => { calls.push(['reveal', o, u]); return Promise.resolve({ ok: true, pw: 's3cr3t' }); },
    pwSiteDelete: (o, u) => { calls.push(['delete', o, u]); return Promise.resolve({ ok: true }); },
    pwSiteFill: (a) => { calls.push(['fill', a.wcId, a.origin, a.user]); return Promise.resolve({ ok: true }); },
  };
  const oldDoc = globalThis.document;
  const doc = {
    body: { appendChild() {} },
    createElement(tag) {
      const el = mkEl(tag === 'div' ? 'menu' + (++menuSeq) : tag);
      mks.push(el);
      return el;
    },
    getElementById: (id) => {
      if (id === 'webPwSiteMenu') return mks.find((m) => m.id === 'webPwSiteMenu') || null;
      if (id === 'pwConfirmModal') return confirmModal;
      return null;
    },
    addEventListener(type, fn, cap) { docListeners.push([type, fn, cap]); },
    removeEventListener(type, fn) { const i = docListeners.findIndex((x) => x[1] === fn); if (i >= 0) docListeners.splice(i, 1); },
    querySelectorAll: () => [],
  };
  // 自绘确认框的固定节点（_pwConfirm 复用它）
  const confirmModal = mkEl('confirm');
  confirmModal.classList = { add() {}, remove() {} };
  confirmModal._yes = mkEl('yes'); confirmModal._no = mkEl('no'); confirmModal._close = mkEl('close');
  confirmModal._msg = { textContent: '' };
  confirmModal.querySelector = (sel) => ({ '#pwConfirmMsg': confirmModal._msg, '[data-pwc-yes]': confirmModal._yes,
    '[data-pwc-no]': confirmModal._no, '[data-pwc-close]': confirmModal._close }[sel] || null);
  globalThis.document = doc;
  const flushM = async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setImmediate(r)); };
  const open = async () => {
    btn.contains = () => false;
    ctl._pwSiteMenu();
    const menu = mks.find((m) => m.id === 'webPwSiteMenu');
    assert.ok(menu, '建出菜单');
    await flushM();
    return menu;
  };
  const click = (menu, sel, attrs, extra) => {
    const target = { closest: (q) => (q === sel ? Object.assign({ dataset: attrs || {}, closest: extra || (() => null) },
      { closest: extra || (() => null) }) : null) };
    menu.onclick({ target, stopPropagation() {} });
  };
  try {
    // ---- 菜单 1：点外部关闭（在填充成功调 close 之前验证，断言不是恒真）----
    let menu = await open();
    assert.ok(menu.html.includes('alice') && menu.html.includes('bob'), '列表回来渲染两项');
    const clickLs = docListeners.filter((x) => x[0] === 'click' && x[2] === true);
    assert.equal(clickLs.length, 1, '点外部关闭监听已注册');
    btn.contains = (t) => t === 'btn-target';
    clickLs[0][1]({ target: { __in: menu } });   // 点菜单内：不关
    assert.equal(menu.removed, false, '点菜单内不关');
    clickLs[0][1]({ target: 'btn-target' });     // 点锚点：不关（由锚点自己的 onclick 关）
    assert.equal(menu.removed, false, '点锚点不关');
    clickLs[0][1]({ target: {} });               // 点外部：关闭并摘监听
    assert.equal(menu.removed, true, '点外部关闭菜单');
    assert.equal(docListeners.filter((x) => x[0] === 'click').length, 0, '监听摘掉');
    btn.contains = () => false;

    // ---- 菜单 2：显示密码用第 2 项（异步列表后的 items，不是绑定时的空数组）----
    menu = await open();
    const nm = { textContent: 'bob', dataset: {} };
    const row = { querySelector: () => nm };
    click(menu, '[data-sv]', { sv: '1' }, (q) => (q === '.web-fav-item' ? row : null));
    await flushM();
    assert.deepEqual(calls.pop(), ['reveal', 'https://site.example', 'bob']);
    assert.equal(nm.textContent, 'bob | s3cr3t');

    // ---- 菜单 2：删除第 1 项（确认框点「确定」→ pwSiteDelete(alice) → 列表重画不再含 alice）----
    confirmModal._yes.onclick = null;
    globalThis.__webConfirmAnswer = confirmAnswer;
    click(menu, '[data-sd]', { sd: '0' });
    await flushM();
    assert.ok(typeof confirmModal._yes.onclick === 'function', '删除走自绘确认框');
    confirmModal._yes.onclick();
    await flushM();
    assert.deepEqual(calls.pop(), ['delete', 'https://site.example', 'alice']);
    assert.ok(!menu.html.includes('alice') && menu.html.includes('bob'), '删除后重画只剩 bob');

    // ---- 菜单 2：填充用剩下的第 0 项（bob）；成功后 close 摘监听 ----
    click(menu, '[data-si]', { si: '0' });
    await flushM();
    assert.deepEqual(calls.pop(), ['fill', 42, 'https://site.example', 'bob']);
    assert.equal(menu.removed, true, '填充成功关菜单');
    assert.equal(docListeners.filter((x) => x[0] === 'click').length, 0, '监听摘掉');
  } finally {
    globalThis.document = oldDoc;
    delete globalThis.__webConns['web:t'];
    globalThis.__webShell = { available: false };
  }
});
