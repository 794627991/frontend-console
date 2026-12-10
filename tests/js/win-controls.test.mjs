// 窗口控制（web/js/core/win-controls.js）：壳里顶栏右上角的三个窗口按钮 + 最大化状态回推。
//
// 它是纯副作用模块（import 即执行），只依赖壳桥一个模块；直接按 ES 模块加载真的它
// （helpers/load-web.mjs），配上假宿主（helpers/fake-dom.mjs）和假的壳桥（window.fcShell）。
// 钉的是：有壳时三钮走壳桥、壳推来的窗态与初态怎么落到界面；没有壳的页面（AI 浏览器、
// 网页标签里打开的工具界面）没有窗口可控——什么都不绑、不发请求、三钮不显示；页面与样式里
// 不许回潮旧形态的窗缘热区与最大化越界补偿。断言只用可观察的行为，不读模块内部。
// 每条关键行为带变异对照（先验前提：模块确实重新执行过）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot } from './helpers/load-web.mjs';
import { Target, install } from './helpers/fake-dom.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/core/win-controls.js'), 'utf8');
let seq = 0;                        // 每次加载的尾注编号

/** 类名集合：记下加了哪些类。 */
function classList() {
  const set = new Set();
  return {
    add: (...cs) => { cs.forEach((c) => set.add(c)); },
    remove: (...cs) => { cs.forEach((c) => set.delete(c)); },
    contains: (c) => set.has(c),
    toggle: (c, on) => {
      const to = on === undefined ? !set.has(c) : !!on;
      if (to) set.add(c); else set.delete(c);
      return to;
    },
  };
}

/** 假按钮：能挂监听、能点、记下属性。 */
function button(id) {
  const b = new Target();
  b.id = id;
  b.dataset = {};
  b.attrs = {};
  b.title = '';
  b.setAttribute = (k, v) => { b.attrs[k] = v; };
  b.click = () => b.fire('click');
  return b;
}

/** 假的壳桥：记下被调了什么；窗态推送的回调留着，测试想什么时候推就什么时候推。 */
function fakeShell(calls, o) {
  let cb = null;
  return {
    winCtl: (act) => { calls.push(['winCtl', act]); },
    onState: (fn) => { cb = fn; },
    getState: () => { calls.push(['getState']); return Promise.resolve(o.state || { max: false }); },
    push: (st) => cb(st),
  };
}

/** 让出一拍：等 Promise 的回调落地。 */
const tick = () => new Promise((r) => setImmediate(r));

/** 装上一套：假宿主 + 三钮 + 顶栏 +（可选）壳桥，然后加载模块。返回可观察的东西。 */
async function rig(t, o = {}) {
  const w = install();
  const g = globalThis;
  const saved = new Map();
  const put = (k, v) => { saved.set(k, g[k]); g[k] = v; };
  t.after(() => {
    for (const [k, v] of saved) { if (v === undefined) delete g[k]; else g[k] = v; }
    w.restore();
  });

  const calls = [];                 // 壳桥被调了什么
  const fetches = [];               // 发出的请求
  const body = w.doc.body;
  body.classList = classList();
  body.style = { setProperty() {} };
  const btns = { wcMin: button('wcMin'), wcMax: button('wcMax'), wcClose: button('wcClose') };
  const topbar = new Target();
  const hot = o.hot || [];          // 页面上的窗缘热区（有的话）
  w.doc.getElementById = (id) => btns[id] || null;
  w.doc.querySelector = () => topbar;
  w.doc.querySelectorAll = () => hot;
  w.doc.readyState = 'complete';    // 模块求值时直接初始化
  put('fetch', (url) => { fetches.push(String(url)); return Promise.resolve({ ok: true, json: async () => ({}) }); });
  put('getComputedStyle', () => ({ backgroundColor: 'rgb(1, 2, 3)' }));
  put('MutationObserver', class { observe() {} });

  let shell = null;
  if (o.shell !== null) { shell = fakeShell(calls, o); w.win.fcShell = shell; }
  // 同样的源码落在同一个地址上，第二次起拿到的是缓存、模块不会重新执行：每次缀一个
  // 不同的尾注，保证每一套都从头求值
  await loadSource((o.src || SRC) + '\n//' + (++seq), 'core/win-controls.js');
  await tick();
  return { w, calls, fetches, body, btns, topbar, hot, shell };
}

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
const mutant = (from, to) => {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
};

// ---- 有壳：三钮与窗态 ----

test('有壳：页面标成壳形态，三钮各走壳桥', async (t) => {
  const r = await rig(t);
  assert.ok(r.body.classList.contains('hg-shell'), '壳形态的样式钩子');
  r.btns.wcMin.click();
  r.btns.wcMax.click();
  r.btns.wcClose.click();
  assert.deepEqual(r.calls.filter((c) => c[0] === 'winCtl'),
                   [['winCtl', 'min'], ['winCtl', 'max'], ['winCtl', 'close']]);
  assert.deepEqual(r.fetches, [], '窗口控制全走壳桥，不发请求');
});

test('有壳：壳推来窗态——最大化时按钮变「向下还原」、页面标成最大化；还原时变回去', async (t) => {
  const r = await rig(t);
  assert.equal(r.btns.wcMax.dataset.max, 'false');
  assert.equal(r.btns.wcMax.title, '最大化');
  assert.equal(r.btns.wcMax.attrs['aria-label'], '最大化');
  assert.equal(r.body.classList.contains('is-max'), false);

  r.shell.push({ max: true });
  assert.equal(r.btns.wcMax.dataset.max, 'true', '按钮记下最大化态（字形跟着切）');
  assert.equal(r.btns.wcMax.title, '向下还原');
  assert.equal(r.btns.wcMax.attrs['aria-label'], '向下还原');
  assert.equal(r.body.classList.contains('is-max'), true, '页面标成最大化');

  r.shell.push({ max: false });
  assert.equal(r.body.classList.contains('is-max'), false);
  assert.equal(r.btns.wcMax.title, '最大化');
});

test('有壳：启动时向壳要一次窗态，拿到的最大化状态落到了界面', async (t) => {
  const r = await rig(t, { state: { max: true } });
  assert.ok(r.calls.some((c) => c[0] === 'getState'), '向壳要了一次初态');
  assert.equal(r.body.classList.contains('is-max'), true);
  assert.equal(r.btns.wcMax.dataset.max, 'true');
});

// ---- 对照（变异）：拆掉一处，对应断言必须红 ----
// 每条先验「前提」：这一套模块确实重新执行过。不验的话，「什么都没发生」也会让断言通过。

test('对照（变异）：不标壳形态', async (t) => {
  const bad = mutant("if (fcShell) document.body.classList.add('hg-shell');", '');
  const r = await rig(t, { src: bad });
  assert.equal(r.btns.wcMin.count('click'), 1, '前提：模块执行过了（最小化按钮绑上了）');
  assert.equal(r.body.classList.contains('hg-shell'), false, '变异体：页面没标成壳形态');
});

test('对照（变异）：最小化按钮不绑', async (t) => {
  const bad = mutant("bMin.addEventListener('click', function () { fcShell.winCtl('min'); });", '');
  const r = await rig(t, { src: bad });
  assert.ok(r.body.classList.contains('hg-shell'), '前提：模块执行过了');
  r.btns.wcMin.click();
  assert.equal(r.calls.filter((c) => c[0] === 'winCtl').length, 0, '变异体：点了最小化壳收不到');
});

test('对照（变异）：窗态不落到页面（不标最大化）', async (t) => {
  const bad = mutant("document.body.classList.toggle('is-max', !!max);", '');
  const r = await rig(t, { src: bad });
  r.shell.push({ max: true });
  assert.equal(r.btns.wcMax.dataset.max, 'true', '前提：窗态到了（按钮切了），只是页面没标');
  assert.equal(r.body.classList.contains('is-max'), false, '变异体：页面没有标成最大化');
});

test('对照（变异）：启动时不要初态', async (t) => {
  const bad = mutant("fcShell.getState().then(function (st) { if (st) _apply(st.max); })\n" +
                     "        .catch(function () {});", '');
  const r = await rig(t, { src: bad, state: { max: true } });
  assert.ok(r.body.classList.contains('hg-shell'), '前提：模块执行过了');
  assert.equal(r.calls.filter((c) => c[0] === 'getState').length, 0, '变异体：没有向壳要初态');
  assert.equal(r.body.classList.contains('is-max'), false);
});

// ---- 没有壳：AI 浏览器、网页标签里打开的工具界面、浏览器直接开 ----

const HOT = () => Array.from({ length: 8 }, () => new Target());

test('没有壳：页面不标壳形态；三钮不绑，顶栏不劫持按下，窗缘上没有东西可拖', async (t) => {
  const hot = HOT();
  const r = await rig(t, { shell: null, hot });
  assert.equal(r.body.classList.contains('hg-shell'), false);
  r.btns.wcMin.click();
  r.btns.wcMax.click();
  r.btns.wcClose.click();
  assert.deepEqual(r.fetches, [], '点了三钮不发任何请求');
  assert.equal(r.topbar.count('mousedown'), 0, '顶栏不挂按下监听');
  assert.equal(r.topbar.count('dblclick'), 0, '顶栏不挂双击监听');
  assert.ok(hot.every((h) => h.count('mousedown') === 0), '窗缘热区不绑');
  assert.equal(r.w.win.count('resize') + r.w.win.count('focus'), 0, '窗口上不挂调整大小与聚焦监听');
});

test('对照（变异）：没有壳时三钮也绑上并发请求——「不发任何请求」的断言看得见', async (t) => {
  const bad = mutant('    if (!fcShell) return;',
    "    if (!fcShell) {\n" +
    "      document.getElementById('wcMin').addEventListener('click', function () {\n" +
    "        fetch('/api/window/minimize', { method: 'POST' });\n" +
    "      });\n" +
    "      return;\n" +
    "    }");
  const r = await rig(t, { src: bad, shell: null });
  r.btns.wcMin.click();
  assert.deepEqual(r.fetches, ['/api/window/minimize'], '变异体：点了最小化就发了请求');
});

test('对照（变异）：没有壳时顶栏也被挂上按下监听', async (t) => {
  const bad = mutant('    if (!fcShell) return;',
    "    if (!fcShell) { document.querySelector('.topbar').addEventListener('mousedown', function () {}); return; }");
  const r = await rig(t, { src: bad, shell: null });
  assert.equal(r.topbar.count('mousedown'), 1, '变异体：顶栏被劫持了按下');
});

test('对照（变异）：没有壳时窗缘热区也被绑上', async (t) => {
  const bad = mutant('    if (!fcShell) return;',
    "    if (!fcShell) {\n" +
    "      document.querySelectorAll('.edge-hot').forEach(function (el) {\n" +
    "        el.addEventListener('mousedown', function () {});\n" +
    "      });\n" +
    "      return;\n" +
    "    }");
  const hot = HOT();
  const r = await rig(t, { src: bad, shell: null, hot });
  assert.equal(hot.filter((h) => h.count('mousedown') > 0).length, 8, '变异体：八个热区都绑上了');
});

// ---- 页面与样式：旧形态的窗缘热区、最大化越界补偿不许回潮 ----

const INDEX = fs.readFileSync(path.join(projectRoot, 'web/index.html'), 'utf8');
const CSS = [
  ['style/base.css', fs.readFileSync(path.join(projectRoot, 'web/style/base.css'), 'utf8')],
  ['style/harness.css', fs.readFileSync(path.join(projectRoot, 'web/style/harness.css'), 'utf8')],
];

/** 旧窗控形态在页面与样式里的残留（空列表 = 干净）。 */
function legacyLeft(indexHtml, cssList) {
  const out = [];
  if (indexHtml.includes('edge-hot')) out.push('index.html：窗缘热区元素');
  for (const [name, css] of cssList) {
    if (css.includes('.edge-hot')) out.push(name + '：窗缘热区规则');
    if (css.includes('hg-overhang') || css.includes('wv-overhang')) out.push(name + '：最大化越界补偿');
  }
  return out;
}

test('页面与样式里没有旧窗控形态的残留（窗缘热区、最大化越界补偿）', () => {
  assert.deepEqual(legacyLeft(INDEX, CSS), []);
});

test('对照：把热区与越界补偿放回去，检查必须报出来', () => {
  assert.deepEqual(legacyLeft(INDEX + '<div class="edge-hot" data-edge="n"></div>', CSS),
                   ['index.html：窗缘热区元素']);
  assert.deepEqual(legacyLeft(INDEX, [['x.css', '.edge-hot { position: fixed; }']]), ['x.css：窗缘热区规则']);
  assert.deepEqual(legacyLeft(INDEX, [['x.css', 'body.hg-overhang { padding: 0; }']]), ['x.css：最大化越界补偿']);
  assert.deepEqual(legacyLeft(INDEX, [['x.css', 'body { --wv-overhang: 0; }']]), ['x.css：最大化越界补偿']);
});

/** 样式表里的拖拽区声明（规则形态：花括号后紧跟的那一句；注释里的说明文字不算）。 */
const DRAG_RULE = /\{\s*-webkit-app-region:\s*drag/g;
/** 把壳形态那条顶栏拖拽区规则挖掉之后剩下的样式表：里面不许再有拖拽区声明。 */
const withoutShellDrag = (css) => css
  .replace(/body\.hg-shell \.topbar\s*\{\s*-webkit-app-region:\s*drag;\s*\}/, '');

test('样式：窗口三钮没有壳不显示，壳形态下才显示；顶栏拖拽区也只在壳形态下交给原生', () => {
  const base = CSS[0][1];
  assert.match(base, /\.win-controls\s*\{[^}]*\bdisplay:\s*none/, '三钮默认不显示');
  assert.match(base, /body\.hg-shell \.win-controls\s*\{[^}]*\bdisplay:\s*flex/, '壳形态下显示');
  assert.equal((base.match(DRAG_RULE) || []).length, 1, '拖拽区声明只有一条');
  assert.match(base, /body\.hg-shell \.topbar\s*\{\s*-webkit-app-region:\s*drag;/, '而且挂在壳形态上');
  // 顶栏一旦成了拖拽区，上面的按钮就点不了：除了壳形态那一条，不许再有拖拽区声明
  assert.equal(withoutShellDrag(base).match(DRAG_RULE), null);
});

test('对照：三钮改成任何页面都显示、顶栏在任何页面都是拖拽区——上一条的断言看得见', () => {
  assert.doesNotMatch('.win-controls { display: flex; }', /\.win-controls\s*\{[^}]*\bdisplay:\s*none/);
  assert.doesNotMatch('body.other .win-controls { display: flex; }', /body\.hg-shell \.win-controls\s*\{[^}]*\bdisplay:\s*flex/);
  const two = 'body.hg-shell .topbar { -webkit-app-region: drag; }\n.topbar { -webkit-app-region: drag; }';
  assert.equal((two.match(DRAG_RULE) || []).length, 2, '多出来一条不带前缀的：数得出来');
  assert.notEqual(withoutShellDrag(two).match(DRAG_RULE), null);
  assert.notEqual(withoutShellDrag('.topbar { -webkit-app-region: drag; }').match(DRAG_RULE), null);
  // 注释里的说明文字不算规则
  assert.equal(('/* 顶栏交给 -webkit-app-region: drag（原生） */').match(DRAG_RULE), null);
});
