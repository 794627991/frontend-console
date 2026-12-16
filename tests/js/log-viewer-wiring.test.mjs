// 日志查看器（web/js/editor/log-viewer-ctl.js）接入生命周期三件套的接线：分隔条走公共封装、
// 轮询器挂在标签页的销毁信号上、关闭走统一通知。
//
// 接线读源码钉住；两个函数从真实的源码里切出来真跑——分隔条用真的 core/splitter.js
// （helpers/load-web.mjs 加载，假宿主装在全局上），轮询器的定时器换成假的来观察。
// 每条关键行为带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { ev, install, Target } from './helpers/fake-dom.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/editor/log-viewer-ctl.js'), 'utf8');
const VIEWER = fs.readFileSync(path.join(projectRoot, 'web/js/editor/log-viewer.jsx'), 'utf8');
const { vSplitter } = await web('core/splitter.js');

function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
const JUMP = cutFn(SRC, 'function waitResHitThenJump(conn, hitIdx) {');
const SPLIT = cutFn(SRC, 'function initLogSplitter(conn) {');
const CLOSE = cutFn(SRC, 'function closeLogViewer(portId) {');

/** 真跑轮询器那一段：定时器、信号、跳转、提示都换成假的。 */
function jumpWorld(src = JUMP) {
  const made = [], cleared = [], jumped = [], banners = [];
  const sig = { tag: '信号' };
  const f = new Function('interval', 'tabSignal', 'jumpToLogRow', 'showBanner', 'clearInterval',
    src + '\nreturn waitResHitThenJump;')(
    (fn, ms, signal) => { made.push({ fn, ms, signal }); return 1000 + made.length; },
    () => sig,
    (conn, a, b) => { jumped.push([a, b]); },
    (msg) => { banners.push(msg); },
    (id) => { cleared.push(id); });
  const conn = { logState: { searchQ: 'q', searchExcludeQ: '', searchIdx: 3, resultData: {} } };
  return { f, conn, made, cleared, jumped, banners, sig, ls: conn.logState };
}

/** 真跑分隔条那一段：用的是真的 vSplitter（连带真的拖动器）。 */
function splitWorld(t, opts = {}) {
  const w = install();
  t.after(() => w.restore());
  const handle = new Target();
  handle.setPointerCapture = () => {};
  const top = { style: {} };
  const ac = new AbortController();
  const rendered = [];
  const pane = { style: {}, offsetHeight: 300 };
  const conn = { wrap: { clientHeight: 800, querySelector: (sel) => (sel === '.log-viewer-top' ? top : handle) },
                 searchPane: pane,
                 logState: { searchTotal: opts.searchTotal || 0, resRenderStart: 5, resRenderEnd: 40 } };
  new Function('vSplitter', 'tabSignal', 'renderLogSlice', 'renderLogResults',
    (opts.src || SPLIT) + '\nreturn initLogSplitter;')(
    vSplitter, () => ac.signal, () => { rendered.push('slice'); }, () => { rendered.push('results'); })(conn);
  const drag = (dy) => {
    handle.fire('pointerdown', ev({ clientX: 5, clientY: 500, button: 0, pointerId: 1 }));
    w.doc.fire('pointermove', ev({ clientX: 5, clientY: 500 + dy }));
    w.doc.fire('pointerup', ev({}));
  };
  return { ...w, handle, top, pane, conn, ac, rendered, drag };
}

test('接线：三样都从公共模块来；关闭走统一通知且在移除 DOM 之前，出册走 removeConn，不再手删监听和定时器', () => {
  // 关闭链「真的先通知、后拆 DOM」另在 tab-signal.test.mjs 里配真的销毁段跑；这里钉的是 import 的来处
  assert.match(SRC, /import \{ vSplitter \} from '\.\.\/core\/splitter\.js';/);
  assert.match(SRC, /import \{ interval, timeout \} from '\.\.\/core\/timers\.js';/);
  assert.match(SRC, /import \{ removeConn, runTabDisposed, switchTab, takeTabBack, tabSignal \} from '\.\.\/core\/tabs\.js';/);
  assert.match(VIEWER, /import \{ _initTabDrag, extendTabKind, registerTabKind, switchTab, tabSignal, addTabDisposed \} from '\.\.\/core\/tabs\.js';/);
  assert.ok(CLOSE.indexOf('runTabDisposed(conn)') > 0
    && CLOSE.indexOf('runTabDisposed(conn)') < CLOSE.indexOf('conn.wrap.remove()'),
    '先通知、后移除 DOM：各域的清理要在这个标签页的界面还在的时候做');
  assert.ok(CLOSE.includes('conn.wrap.remove(); removeConn(conn);'), '出册走 removeConn：出册之前一定通知过');
  assert.ok(!/delete connections\[/.test(SRC), '不再自己删连接表的项');
  assert.ok(!/_splitMove|_splitUp|_jumpTimer/.test(CLOSE), '分隔条与轮询器随销毁信号消失，不用在这里手删');
  assert.ok(!/document\.addEventListener\('(mousemove|pointermove)'/.test(SRC), '这个文件里不再手写拖动');
});

test('轮询器：定时器挂在标签页的销毁信号上，60 毫秒一次；号记在 ls._jumpTimer 上', () => {
  const w = jumpWorld();
  w.f(w.conn, 3);
  assert.equal(w.made.length, 1);
  assert.equal(w.made[0].ms, 60);
  assert.equal(w.made[0].signal, w.sig, '第三个参数是销毁信号：关标签页即停');
  assert.equal(w.ls._jumpTimer, 1001);
  assert.ok(!/connections\[conn\.portId\] !== conn/.test(JUMP), '不再自己判「标签页还在不在」——那是销毁信号的事');
});

test('轮询器：命中就跳、停表；期间换了词就作废；3 秒没等到就提示；再来一次先撤销上一个', () => {
  const hit = jumpWorld();
  hit.ls.resultData = { 3: { row: 88 } };
  hit.f(hit.conn, 3);
  hit.made[0].fn();
  assert.deepEqual(hit.jumped, [[88, 88]], '命中：跳到那一行');
  assert.deepEqual(hit.cleared, [1001], '跳完停表');
  assert.equal(hit.ls._jumpTimer, null);

  const stale = jumpWorld();
  stale.f(stale.conn, 3);
  stale.ls.searchQ = '别的词';
  stale.made[0].fn();
  assert.deepEqual(stale.jumped, []);
  assert.deepEqual(stale.cleared, [1001], '换了词：本次作废');
  assert.equal(stale.ls._jumpTimer, null);

  const slow = jumpWorld();
  slow.f(slow.conn, 3);
  const realNow = Date.now;
  Date.now = () => realNow.call(Date) + 4000;
  try { slow.made[0].fn(); } finally { Date.now = realNow; }
  assert.deepEqual(slow.banners, ['跳转超时：数据回载未完成'], '超时：提示并停表');
  assert.deepEqual(slow.cleared, [1001]);

  const again = jumpWorld();
  again.f(again.conn, 3);
  again.f(again.conn, 5);
  assert.deepEqual(again.cleared, [1001], '再来一次：先撤销上一个轮询器');
  assert.equal(again.ls._jumpTimer, 1002, '号换成新的');
});

test('对照（变异）：轮询器不挂销毁信号——关标签页后它照跑', () => {
  const bad = JUMP.replace('}, 60, tabSignal(conn));', '}, 60);');
  assert.notEqual(bad, JUMP, '变异没有命中');
  const w = jumpWorld(bad);
  w.f(w.conn, 3);
  assert.equal(w.made[0].signal, undefined, '变异体：定时器没拿到销毁信号');
});

test('分隔条：拖它改面板高度，顺带把上区撑满；松手后重画，有搜索结果时连结果一起重画', (t) => {
  const w = splitWorld(t, { searchTotal: 12 });
  w.drag(-100);
  assert.equal(w.pane.style.height, '400px');
  assert.equal(w.top.style.flex, '1');
  assert.deepEqual(w.rendered, ['slice', 'results'], '拖过之后的收尾：主视图重画，结果列表也重画');
  assert.equal(w.conn.logState.resRenderStart, -1, '渲染游标复位，结果列表不会留一块空白');
  w.restore();                                          // 假宿主全局只有一份：先还原再装下一份
  const none = splitWorld(t);
  none.drag(-100);
  assert.deepEqual(none.rendered, ['slice'], '没有搜索结果：只重画主视图');
  none.restore();
  const still = splitWorld(t, { searchTotal: 12 });
  still.drag(0);
  assert.deepEqual(still.rendered, [], '按住没动就松手：不重画');
});

test('分隔条：销毁信号一路传到拖动器上——关标签页，把手上的监听跟着摘', (t) => {
  const w = splitWorld(t);
  assert.equal(w.handle.count('pointerdown'), 1);
  w.ac.abort();
  assert.equal(w.handle.count('pointerdown') + w.handle.count('mousedown'), 0);
});

test('对照（变异）：分隔条不传销毁信号——关标签页时把手上的监听摘不掉', (t) => {
  const bad = SPLIT.replace('    signal: tabSignal(conn),\n', '');
  assert.notEqual(bad, SPLIT, '变异没有命中');
  const w = splitWorld(t, { src: bad });
  assert.equal(w.handle.count('pointerdown'), 1);
  w.ac.abort();
  assert.equal(w.handle.count('pointerdown'), 1, '变异体：信号作废了，把手上的监听还在');
});
