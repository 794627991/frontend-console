// 拖分屏分隔条：分隔条自己的几何与接线（harness subpane.js 的 <sub-resize>），以及拖动期间
// PPT 宿主的宽度怎么冻住（doc office-engine.js 的 <pptx-freeze>）。
//
// 起因（用户报的「有 PPT 在旁边开着时，调整 PPT 和对话区的大小，巨卡」）：PPT 渲染库一见
// 宿主宽度变了就把整份文档从头重建；分隔条每个 mousemove 都直接写一次宽度，窗格宽度
// 还带着 .25s 过渡——拖动的每一帧宽度都在变，就是每一帧都在重建整个 PPT。
//
// 拖动本身（合帧、补最后一帧、指针捕获、失焦收场）在 core/drag.js，由 drag.test.mjs 守；
// 这里把标记段切出来、配上真的拖动器真跑，守的是分隔条自己的事：宽度按 25%~75% 钳制、
// 记忆只在松手时写、body 的样式类成对、前后各发一条信号、接线对得上。真界面上的帧率
// 另由真机验证，这里证明的是「拖动期间宿主宽度不变、松手后才变一次」。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { web } from './helpers/load-web.mjs';
import { ev, install, liveDragListeners, Target } from './helpers/fake-dom.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
/** 行尾统一成 LF：工作区里有的文件是 CRLF，跨行的 includes 不该看行尾的脸色。 */
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8').replace(/\r\n/g, '\n');
const SUB = read('web/js/harness/subpane.js');
const MAIN = read('web/js/harness/main.js');
const ENG = read('web/js/doc/office-engine.js');
const PPTX = read('web/js/doc/view/pptx.js');
const HCSS = read('web/style/harness.css');
const DCSS = read('web/style/docview.css');
const { dragable } = await web('core/drag.js');

function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}
/** 变异对照：把 from 换成 to 必须真的换到（没命中就是测试自己失效了）。 */
const mutateSrc = (src, from, to) => {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
};
const RESIZE = cutTag(SUB, 'sub-resize');
const FREEZE = cutTag(ENG, 'pptx-freeze');

const classList = () => { const o = { added: [], removed: [], _has: false }; return {
  added: o.added, removed: o.removed,
  add(c) { o.added.push(c); o._has = true; },
  remove(c) { o.removed.push(c); o._has = false; },
  has: () => o._has }; };
const noop = () => {};

/** 假的一套宿主 + 真跑 bindSubResize（用的是真的拖动器）。窗格右缘在 1200、聊天区总宽 1000。 */
function mkWorld(t, src = RESIZE) {
  const w = install();
  w.doc.body.classList = classList();
  t.after(() => w.restore());
  const store = [];
  globalThis.localStorage = { setItem: (k, v) => { store.push([k, v]); } };
  t.after(() => { delete globalThis.localStorage; });
  const el = new Target();
  el.captured = [];
  el.setPointerCapture = (id) => { el.captured.push(id); };
  const bind = new Function('dragable', src + '\nreturn bindSubResize;')(dragable);
  const applied = [];
  bind(el, { pane: { style: {}, getBoundingClientRect: () => ({ right: 1200 }) },
             region: () => 1000, apply: (p) => applied.push(p), key: () => 'hg-subpane-pct' });
  return { ...w, el, store, applied, cls: w.doc.body.classList,
           signals: () => w.doc.events.map((e) => [e.type, e.detail.on]) };
}
const down = (w, x = 700) => w.el.fire('pointerdown', ev({ clientX: x, pointerId: 1, button: 0, clientY: 0 }));

test('拖动：按住 → 拖 → 松手。宽度按帧写，记忆只在松手时写一次，前后各发一条信号', (t) => {
  const w = mkWorld(t);
  const md = ev({ button: 0 });
  w.el.fire('mousedown', md);
  assert.equal(md.prevented(), 1, 'mousedown 上拦掉默认动作（不夺焦点、不选中文字）');
  const pd = ev({ clientX: 700, pointerId: 127, button: 0, clientY: 0 });
  w.el.fire('pointerdown', pd);
  assert.equal(pd.prevented(), 0, 'pointerdown 上不拦：拦了会把后面的 mousedown 一起吞掉（ai-browser.js 的拖动保护挂在它上面）');
  assert.deepEqual(w.cls.added, ['fc-split-drag'], '拖动期间 body 带着类：样式据此关掉窗格宽度的过渡');
  assert.deepEqual(w.signals(), [['fc-split-drag', true]], '开始：通知文档视图把自己的宽度冻住');
  assert.deepEqual(w.el.captured, [127], '指针捕获在分隔条上：划进网页视图 / 移出窗口后照样收得到 move 与 up');
  for (const x of [650, 600, 550, 500]) w.doc.fire('pointermove', ev({ clientX: x, clientY: 0 }));
  assert.deepEqual(w.applied, [], '还没到下一帧：不写宽度');
  assert.equal(w.frames.size, 1, '四个 move 只排一帧');
  w.flush();
  assert.deepEqual(w.applied, [70], '(1200 − 500) / 1000');
  w.doc.fire('pointerup', ev({}));
  assert.equal(w.applied.length, 1, '松手前最后那一帧已经落过：不再落第二遍');
  assert.deepEqual(w.applied.slice(-1), [70]);
  assert.equal(w.cls.has(), false, '松手：类去掉，宽度过渡恢复');
  assert.deepEqual(w.signals(), [['fc-split-drag', true], ['fc-split-drag', false]], '结束：文档视图才按新宽度重建一次');
  assert.deepEqual(w.store, [['hg-subpane-pct', '70.00']], '记忆只在松手时写一次');
  assert.equal(liveDragListeners(w, w.el), 0, '松手后拖动监听全摘');
});

test('拖动：最后一下来不及等到那一帧就松手——取消那一帧，位置照样落准', (t) => {
  const w = mkWorld(t);
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 640, clientY: 0 }));
  w.doc.fire('pointermove', ev({ clientX: 610, clientY: 0 }));
  assert.equal(w.frames.size, 1);
  w.doc.fire('pointerup', ev({}));
  assert.equal(w.frames.size, 0, '排着的那一帧取消掉');
  assert.equal(w.cancelled.length, 1);
  assert.deepEqual(w.applied, [59]);
  assert.deepEqual(w.store, [['hg-subpane-pct', '59.00']]);
});

test('拖动：宽度夹在聊天区总宽的 25%~75% 之间', (t) => {
  const w = mkWorld(t);
  down(w);
  for (const x of [10, 2000]) { w.doc.fire('pointermove', ev({ clientX: x, clientY: 0 })); w.flush(); }
  w.doc.fire('pointerup', ev({}));
  // 两次移动各落一次；松手前最后那一帧已经落过，不再重复落一遍
  assert.deepEqual(w.applied, [75, 25]);
});

test('拖动：按住没动（或者只抖了两三像素）就松手，什么也不改', (t) => {
  const w = mkWorld(t);
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 701, clientY: 0, clientY: 0 }));
  assert.deepEqual(w.signals(), [['fc-split-drag', true]]);
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.applied, []);
  assert.deepEqual(w.store, [], '没动过不写记忆');
  assert.equal(w.cls.has(), false);
  assert.deepEqual(w.signals(), [['fc-split-drag', true], ['fc-split-drag', false]], '信号成对：冻了就一定放开');
  // 再按一次照样能拖（上一次的结束把状态清干净了）
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 500, clientY: 0 }));
  w.flush();
  assert.deepEqual(w.applied, [70]);
});

test('拖动：窗口失焦也算松手——类、监听、信号都要收干净', (t) => {
  const w = mkWorld(t);
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 500, clientY: 0 }));
  w.win.fire('blur', ev({}));
  assert.equal(w.cls.has(), false, '失焦了类还留着：窗格从此没有宽度过渡、PPT 一直冻着宽度');
  assert.deepEqual(w.signals(), [['fc-split-drag', true], ['fc-split-drag', false]]);
  assert.equal(liveDragListeners(w, w.el), 0, '失焦后拖动监听全摘');
  assert.deepEqual(w.applied, [70], '最后一下照样落下');
  assert.deepEqual(w.store, [['hg-subpane-pct', '70.00']], '拖过的位置照记');
});

test('拖动：指针捕获不了（旧环境 / 指针已经抬起）照样能拖', (t) => {
  const w = mkWorld(t);
  w.el.setPointerCapture = () => { throw new Error('NotFoundError'); };
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 500, clientY: 0 }));
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.applied, [70]);
});

test('拖动：拆掉一处，结果必须变（变异对照）', (t) => {
  // 假宿主全局只有一份：换下一份之前先把上一份还原掉
  let w = mkWorld(t, mutateSrc(RESIZE, "    event: 'fc-split-drag',\n", ''));        // 不发信号
  down(w);
  assert.deepEqual(w.signals(), [], '变异之后文档视图不知道拖动开始了');
  w.restore();
  w = mkWorld(t, mutateSrc(RESIZE, "      document.body.classList.add('fc-split-drag');\n", ''));   // 不加类
  down(w);
  assert.deepEqual(w.cls.added, [], '变异之后宽度过渡关不掉');
  w.restore();
  w = mkWorld(t, mutateSrc(RESIZE, "      document.body.classList.remove('fc-split-drag');\n", ''));   // 结束时不去类
  down(w);
  w.doc.fire('pointerup', ev({}));
  assert.equal(w.cls.has(), true, '变异之后松手了类还在');
  w.restore();
  w = mkWorld(t, mutateSrc(RESIZE, 'g.pct = Math.min(75, Math.max(25, (g.right - e.clientX) / g.region * 100));',
                           'g.pct = (g.right - e.clientX) / g.region * 100;'));                        // 钳制去掉
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 10, clientY: 0 }));
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.applied, [119], '变异之后拖出聊天区也不钳');
  w.restore();
  w = mkWorld(t, mutateSrc(RESIZE, 'if (moved) { try { localStorage.setItem(deps.key(), g.pct.toFixed(2)); } catch (_) {} }',
                           "try { localStorage.setItem(deps.key(), g.pct.toFixed(2)); } catch (_) {}"));   // 没动也写记忆
  down(w);
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.store, [['hg-subpane-pct', '0.00']], '变异之后没动过也把 0% 写进记忆');
  w.restore();
  w = mkWorld(t, mutateSrc(RESIZE, 'localStorage.setItem(deps.key(), g.pct.toFixed(2))',
                           "localStorage.setItem('x', g.pct.toFixed(2))"));                               // 记忆键写死
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 500, clientY: 0 }));
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.store, [['x', '70.00']], '变异之后写到了别的键上');
});

test('标记段不依赖模块状态：窗格、量宽、写宽度、记忆键都从 deps 来', () => {
  for (const name of ['_HG', '_subPaneEl', '_hgWrap', 'ICO16', 'fetch(']) {
    assert.ok(!new RegExp('(^|[^\\w.])' + name.replace(/[.(]/g, '\\$&') + '\\b').test(RESIZE), '标记段里不该出现 ' + name);
  }
  assert.ok(!/^\s*import\s/m.test(RESIZE) && !/\bexport\s/.test(RESIZE), '标记段里不该有 import / export');
  assert.ok(!/document\.addEventListener\('(pointermove|mousemove|mouseup|pointerup)'/.test(RESIZE),
    '分隔条自己不挂拖动监听——那是 core/drag.js 的事');
});

test('接线：主模块把分隔条交给窗格模块装拖动；拖动器从公共模块来；样式在拖动期间关过渡、保持调宽光标', () => {
  assert.ok(MAIN.includes("else if (key === 'subRes') { if (el) _subBindResize(el); }"), '主模块只负责把分隔条交出去（骨架的 ref 交回）');
  assert.ok(MAIN.includes("_subActivate, _subBindResize, _subDirEnsure"),
    '_subBindResize 得从 subpane.js import 进来');
  assert.ok(!MAIN.includes("document.addEventListener('mousemove', move)"), '旧的拖动实现（每个 move 直接写宽度）不许还在');
  assert.ok(SUB.includes("import { dragable } from '../core/drag.js';"), '拖动器是 core/drag.js 的那一个');
  const at = SUB.indexOf('function _subBindResize(el) {');
  assert.ok(at >= 0);
  const bind = SUB.slice(at, SUB.indexOf('\n  }\n', at));
  assert.ok(bind.includes('get pane() { return nodes.subPane; }, region: _hgSubRegion, apply: _hgSubPctApply, key: _subPanePctKey'),
    '拖动用的四样东西都是窗格模块自己的；窗格用的时候现取（分隔条的 ref 先于父节点到，绑定时窗格还是空）');
  assert.ok(/export \{[^}]*\b_subBindResize\b[^}]*\}/.test(SUB), '_subBindResize 要导出');
  assert.ok(HCSS.includes('body.fc-split-drag .hg-subpane { transition: none; }'), '拖动期间窗格宽度不过渡');
  assert.ok(HCSS.includes('body.fc-split-drag { cursor: col-resize; user-select: none; }'));
  assert.ok(HCSS.includes('transition: width .25s ease;'), '不拖的时候宽窄档切换的过渡还在');
  assert.ok(DCSS.includes('body.fc-split-drag .dv-body { overflow-x: hidden; }'),
    '宿主冻住的宽度可能比面板宽：那一段裁掉，别出横向滚动条');
});

/** 假的 PPT 宿主：rects 是每次 getBoundingClientRect 给的宽度（用完后重复最后一个）。 */
function mkHost(...rects) {
  const seen = [];
  return { style: {}, dataset: {}, seen,
    getBoundingClientRect: () => { const w0 = rects.length > 1 ? rects.shift() : rects[0]; seen.push(w0); return { width: w0 }; } };
}
function loadFreeze(src = FREEZE) {
  const ctx = {};
  vm.runInNewContext(src + '\nthis.freezePptxHosts = freezePptxHosts;', ctx);
  return ctx.freezePptxHosts;
}

test('冻结：拖动开始时把宿主宽度钉在拖动前的值，结束时放开——只动自己冻的', () => {
  const freeze = loadFreeze();
  const a = mkHost(612.5), b = mkHost(300), own = mkHost(9);
  own.style.width = '9px';                           // 本来就带着宽度（别处设的）
  freeze([a, null, b, own, undefined], true);
  assert.equal(a.style.width, '612.5px');
  assert.equal(a.dataset.fcFrozen, '1');
  assert.equal(b.style.width, '300px');
  assert.equal(own.style.width, '9px', '本来就带着宽度的：钉在原值上');
  freeze([a, b, own], true);                         // 连发两次开始（不该拿现在的宽度再钉一次）
  assert.deepEqual(a.seen, [612.5], '已经冻着的不重量');
  freeze([a, b, own], false);
  assert.equal(a.style.width, '', '放开：宿主回到自适应，渲染库这才按新宽度重建一次');
  assert.equal(a.dataset.fcFrozen, undefined);
  assert.equal(b.style.width, '');
  assert.equal(own.style.width, '9px', '别处设的宽度原样还回去');
  freeze([mkHost(50), {}], true);                     // 坏数据跳过
  freeze([null, 42], false);
});

test('冻结：拆掉一处，结果必须变（变异对照）', () => {
  // 重量：再冻一次时拿现在的宽度（拖动中窗格已经在变了）钉住
  const twice = loadFreeze(mutateSrc(FREEZE, 'if (host.dataset.fcFrozen) continue;', ''));
  const h = mkHost(612.5, 400);
  twice([h], true);
  twice([h], true);
  assert.deepEqual(h.seen, [612.5, 400], '变异之后第二次把宽度钉到了 400');
  // 连不是自己冻的也清
  const clearAll = loadFreeze(mutateSrc(FREEZE, '} else if (host.dataset.fcFrozen) {', '} else {'));
  const own = mkHost(9);
  own.style.width = '9px';
  clearAll([own], false);
  assert.equal(own.style.width, '', '变异之后把别人设的宽度清掉了');
  // 放开时不还原冻结前的宽度
  const noRestore = loadFreeze(mutateSrc(FREEZE, "host.style.width = host.dataset.fcFrozenWas || '';", "host.style.width = '';"));
  const had = mkHost(9);
  had.style.width = '9px';
  noRestore([had], true);
  noRestore([had], false);
  assert.equal(had.style.width, '', '变异之后别处设的宽度没了');
});

test('冻结的接线：开着 / 关掉的 PPT 宿主进出一本账，document 上的拖动信号驱动冻结', () => {
  assert.ok(ENG.includes("document.addEventListener('fc-split-drag', (e) => {"), '信号挂在 document 上：窗格模块不用认识文档模块');
  assert.ok(ENG.includes('freezePptxHosts(_pptxHosts, !!(e.detail && e.detail.on));'));
  const open = ENG.slice(ENG.indexOf('export async function openPptx('), ENG.indexOf('// <pptx-freeze>'));
  assert.ok(open.includes('container.__pptxViewer = viewer;\n  _pptxHosts.add(container);'), '打开一份：记账');
  assert.ok(open.includes("try { delete container.__pptxViewer; } catch (_) {}\n      _pptxHosts.delete(container);"),
    '关掉一份：销账（不然每次拖分屏都去动一个已经不存在的宿主）');
  // 两条使用路径（主界面标签页、AI 会话右侧面板）都经过 openPptx：冻结在接入点做，两处都受益
  assert.ok(read('web/js/doc/office-viewer.js').includes('eng.openDocument(host, kind, buf,'));
  assert.ok(PPTX.includes('viewer = await eng.openPptx(host, i.buf, {'));
});

// ---- 接线真跑：上面两条形态用例守不到的「传的东西对不对、信号到没到」在这里真跑 ----

/** 从函数头切到同一个缩进的右花括号。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
/** 真跑整条接线：窗格模块的 _subBindResize → 分隔条标记段 → 真的拖动器。四样东西用的是窗格
 *  模块自己的那四个函数（量宽、写宽度、记忆键都从 subpane.js 切出来）；窗格元素、会话页的外层、
 *  当前档位是假的。聊天区总宽 = 1280 − 侧栏 280 = 1000，窗格右缘在 1200。 */
function mkWired(t, src = SUB, active = null) {
  const w = install();
  w.doc.body.classList = classList();
  t.after(() => w.restore());
  const store = [];
  globalThis.localStorage = { setItem: (k, v) => { store.push([k, v]); } };
  t.after(() => { delete globalThis.localStorage; });
  const el = new Target();
  el.setPointerCapture = () => {};
  const pane = { style: { display: 'flex' }, getBoundingClientRect: () => ({ right: 1200 }) };
  const side = { offsetWidth: 280 };
  const hg = { clientWidth: 1280, querySelector: (sel) => (sel === '.hg-side' ? side : null) };
  const sub = { active };
  const body = [
    "const _SUB_AIBR = 'aibr', _SUB_DYN = 'dyn', _SUB_DIR = 'dir', _SUB_DOCOPEN = 'docopen',",
    "      _SUB_TEAM = 'team', _SUB_DOCA = 'doca', _SUB_DOCU_PREFIX = 'doc:';",
    cutFn(src, 'function _hgSubRegion() {'),
    cutFn(src, 'function _subPanePctKey(tid) {'),
    cutFn(src, 'function _hgSubPctApply(pct, keyOpt) {'),
    cutTag(src, 'sub-resize'),
    cutFn(src, 'function _subBindResize(el) {'),
  ].join('\n');
  const nodes = { subPane: null, wrap: { querySelector: (sel) => (sel === '.hg' ? hg : null) } };
  const bind = new Function('dragable', 'nodes', '_sub', body + '\nreturn _subBindResize;')(dragable, nodes, sub);
  bind(el);
  // 骨架挂载时 ref 回调子先于父：分隔条交回来时节点表里的窗格还是空的，绑定之后窗格才到位（与运行时同一个顺序）
  nodes.subPane = pane;
  return { ...w, el, pane, side, hg, sub, store, cls: w.doc.body.classList };
}
const WATCH_AT = ENG.indexOf("document.addEventListener('fc-split-drag', (e) => {");
/** 文档模块挂在 document 上的那一段监听（从真实源码里切）。 */
const WATCH = ENG.slice(WATCH_AT, ENG.indexOf('});', WATCH_AT) + 3);

test('接线真跑：窗格模块把分隔条交给标记段，四样东西是它自己的——宽度按量出来的聊天区总宽算，松手按当前档位的键记', (t) => {
  const wide = mkWired(t);                                // 宽档（实况 / 回放）
  down(wide);
  wide.doc.fire('pointermove', ev({ clientX: 800, clientY: 0 }));
  wide.flush();
  assert.equal(wide.pane.style.width, '400px', '(1200 − 800) / 1000 = 40%：总宽是量出来的那一个');
  assert.deepEqual(wide.store, [], '拖动中不写记忆');
  wide.doc.fire('pointerup', ev({}));
  assert.deepEqual(wide.store, [['hg-subpane-pct', '40.00']], '松手才记，键是宽档的');
  assert.equal(wide.cls.has(), false);
  wide.restore();                                         // 假宿主全局只有一份：换下一份之前先还原

  const narrow = mkWired(t, SUB, 'dir');                  // 窄档（目录 / 动态）
  down(narrow);
  narrow.doc.fire('pointermove', ev({ clientX: 600, clientY: 0 }));
  narrow.flush();
  assert.equal(narrow.pane.style.width, '360px', '60% 是 600 像素，窄档封顶 360');
  narrow.doc.fire('pointerup', ev({}));
  assert.deepEqual(narrow.store, [['hg-subpane-narrow-pct', '60.00']], '记忆写到窄档自己的键上，不碰宽档的');
});

test('接线真跑：拖动信号一路走到文档模块——按住时宿主宽度冻住，拖完才放开', (t) => {
  const w = mkWired(t);
  const ctx = { document: w.doc };                        // 文档模块的宿主账与冻结段是真的
  vm.runInNewContext('const _pptxHosts = new Set();\n' + FREEZE + '\n' + WATCH
    + '\nthis.hosts = _pptxHosts;', ctx);
  const host = mkHost(612.5);
  ctx.hosts.add(host);                                    // openPptx 打开一份时的记账
  w.doc.dispatchEvent = (e) => { w.doc.events.push(e); w.doc.fire(e.type, e); };   // 派发要把监听也叫起来
  assert.equal(host.style.width, undefined, '没拖的时候宿主不冻');
  down(w);
  assert.equal(host.style.width, '612.5px', '按住：宿主宽度钉在拖动前的值');
  assert.equal(host.dataset.fcFrozen, '1');
  w.doc.fire('pointermove', ev({ clientX: 800, clientY: 0 }));
  w.flush();
  assert.equal(w.pane.style.width, '400px', '拖动中窗格照常变宽窄');
  assert.equal(host.style.width, '612.5px', '宿主一直冻着：渲染库不会每一帧重建');
  w.doc.fire('pointerup', ev({}));
  assert.equal(host.style.width, '', '松手：放开，渲染库这才按新宽度重建一次');
});

test('对照（变异）：接线传错一样——结果必须变', (t) => {
  // 记忆键不看档位：窄档拖完写到了宽档的键上
  let w = mkWired(t, mutateSrc(SUB, 'key: _subPanePctKey }', "key: () => 'hg-subpane-pct' }"), 'dir');
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 600, clientY: 0 }));
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.store, [['hg-subpane-pct', '60.00']], '变异之后窄档的记忆写到了宽档的键上');
  w.restore();
  // 量宽不看真布局：宽度按另一个总宽算
  w = mkWired(t, mutateSrc(SUB, 'region: _hgSubRegion,', 'region: () => 800,'));
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 800, clientY: 0 }));
  w.flush();
  assert.equal(w.pane.style.width, '500px', '变异之后 (1200 − 800) / 800 = 50%：窗格比该有的宽了 100 像素');
  w.restore();
  // 文档模块不挂在拖动信号上：宿主不被冻住
  w = mkWired(t);
  const ctx = { document: w.doc };
  vm.runInNewContext('const _pptxHosts = new Set();\n' + FREEZE + '\n'
    + mutateSrc(WATCH, "document.addEventListener('fc-split-drag', (e) => {",
                "document.addEventListener('fc-split-drag-off', (e) => {")
    + '\nthis.hosts = _pptxHosts;', ctx);
  const host = mkHost(612.5);
  ctx.hosts.add(host);
  w.doc.dispatchEvent = (e) => { w.doc.events.push(e); w.doc.fire(e.type, e); };
  down(w);
  assert.equal(host.style.width, undefined, '变异之后按住分隔条，宿主宽度没冻住');
});
