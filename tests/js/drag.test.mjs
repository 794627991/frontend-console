// 指针拖动器（web/js/core/drag.js）。
//
// 它不在模块顶层碰 document / window，所以直接按 ES 模块加载真的它来测（helpers/load-web.mjs），
// 假宿主装在全局上（helpers/fake-dom.mjs）——不剪源码、不改源码。每条关键行为带变异对照：
// 把源码改坏的那一份用 data: 地址加载，断言必须跟着变。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { ev, install, liveDragListeners, Target } from './helpers/fake-dom.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'core', 'drag.js'), 'utf8');
const { dragable } = await web('core/drag.js');

/** 改坏一处源码再加载；没命中就说明测试自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad)).dragable;
}

/** 装上假宿主 + 给把手 dragable 一份；三个回调都记进 log。 */
function world(t, opts = {}, mod = dragable) {
  const w = install();
  t.after(() => w.restore());
  const el = new Target();
  el.captured = [];
  el.setPointerCapture = (id) => { el.captured.push(id); };
  const log = [];
  const unbind = mod(el, {
    ...opts,
    start: (e) => { log.push(['start', e.clientX, e.clientY]); if (opts.start) opts.start(e); },
    move: (e, dx, dy) => { log.push(['move', dx, dy]); if (opts.move) opts.move(e, dx, dy); },
    end: (e, moved, reason) => { log.push(['end', moved, reason]); if (opts.end) opts.end(e, moved, reason); },
  });
  return { ...w, el, log, unbind };
}
/** 同一条用例里换一份配置：先把上一套假宿主还原掉再装（全局只有一份，后来的盖住先来的）。 */
function swap(t, prev, opts = {}, mod = dragable) {
  if (prev) prev.restore();
  return world(t, opts, mod);
}
const down = (w, x = 100, y = 50, more = {}) => w.el.fire('pointerdown', ev({ clientX: x, clientY: y, button: 0, pointerId: 7, ...more }));
const move = (w, x, y) => w.doc.fire('pointermove', ev({ clientX: x, clientY: y }));
const STYLE = () => globalThis.document.body.style;

test('按住 → 拖 → 松手：监听只在拖动期间存在，移动按帧合并，松手补上最后一下', (t) => {
  const w = world(t);
  assert.equal(liveDragListeners(w, w.el), 0, '没拖的时候 document / window 上一个拖动监听都没有');
  assert.equal(w.el.count('mousedown') + w.el.count('pointerdown'), 2, '把手上只有按下');
  down(w);
  assert.deepEqual(w.log, [['start', 100, 50]]);
  assert.deepEqual(w.el.captured, [7], '指针捕获在把手上');
  assert.equal(liveDragListeners(w, w.el), 6, '拖动期间：document 上四个、window 一个、把手一个');
  move(w, 103, 50); move(w, 106, 50); move(w, 110, 50);
  assert.deepEqual(w.log, [['start', 100, 50]], '还没到下一帧：不调 move');
  assert.equal(w.frames.size, 1, '三个 move 只排一帧');
  w.flush();
  assert.deepEqual(w.log.at(-1), ['move', 10, 0], '一帧只调一次，给的是最后一次的位置');
  move(w, 116, 50);
  assert.equal(w.frames.size, 1);
  w.doc.fire('pointerup', ev({ clientX: 116, clientY: 50 }));
  assert.equal(w.frames.size, 0, '排着的那一帧取消掉');
  assert.equal(w.cancelled.length, 1);
  assert.deepEqual(w.log.slice(-2), [['move', 16, 0], ['end', true, 'up']], '松手：先补上最后一下，再收尾');
  assert.equal(liveDragListeners(w, w.el), 0, '松手后拖动监听全摘');
});

test('对照（变异）：去掉合帧——一帧内的三次移动各调一次', async (t) => {
  const bad = await mutant("if (!st.frame) st.frame = requestAnimationFrame(() => { st.frame = 0; flush(st); });", 'flush(st);');
  const w = world(t, {}, bad);
  down(w);
  move(w, 103, 50); move(w, 106, 50); move(w, 110, 50);
  assert.equal(w.log.filter((x) => x[0] === 'move').length, 3, '变异体每来一个 move 就调一次');
});

test('松手前最后那一帧已经跑过了——同一个位置不再调第二遍（move 一帧只调一次）', (t) => {
  const w = world(t);
  down(w);
  move(w, 110, 50);
  w.flush();                                  // 这一帧已经跑过了
  w.doc.fire('pointerup', ev({ clientX: 110, clientY: 50 }));
  assert.deepEqual(w.log, [['start', 100, 50], ['move', 10, 0], ['end', true, 'up']], '松手：没有第二个 move(10)');
  // 连着两帧都跑过了再松手：同样只收尾、不补
  const y = swap(t, w);
  down(y);
  move(y, 110, 50); y.flush();
  move(y, 130, 50); y.flush();
  y.doc.fire('pointerup', ev({}));
  assert.deepEqual(y.log.filter((x) => x[0] === 'move'), [['move', 10, 0], ['move', 30, 0]]);
});

test('对照（变异）：松手无条件补一遍——同一个位置连着调两回', async (t) => {
  const bad = await mutant("      if (st.moved) { try { flush(st); } catch (_) {} }\n    }\n",
    "      if (st.moved) { try { flush(st); } catch (_) {} }\n    }\n    if (st.moved) { try { flush(st); } catch (_) {} }\n");
  const w = world(t, {}, bad);
  down(w);
  move(w, 110, 50);
  w.flush();
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.log.map((x) => x[0]), ['start', 'move', 'move', 'end'], '变异体：同一下调了两回');
  // 排着没跑的那一帧照样补：这条不能被上面的改动带坏
  const still = swap(t, w, {}, bad);
  down(still);
  move(still, 110, 50);
  still.doc.fire('pointerup', ev({}));
  assert.deepEqual(still.log.filter((x) => x[0] === 'move'), [['move', 10, 0], ['move', 10, 0]], '变异体补了两回');
});

test('对照（变异）：松手不补最后一下——最终位置停在上一帧', async (t) => {
  const bad = await mutant("if (st.moved) { try { flush(st); } catch (_) {} }", '');
  const w = world(t, {}, bad);
  down(w);
  move(w, 110, 50);
  w.flush();
  move(w, 140, 50);
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.log.filter((x) => x[0] === 'move').at(-1), ['move', 10, 0], '变异体丢了最后那一下');
});

test('死区与方向：抖两像素不算拖；只看一个方向的把手，另一个方向拖多远都不算', (t) => {
  let prev = null;
  const x = swap(t, prev, { axis: 'x' });
  prev = x;
  down(x, 100, 100);
  move(x, 101, 100); move(x, 102, 100);
  assert.equal(x.frames.size, 0, '两像素以内是手抖，不排帧');
  move(x, 100, 300);
  assert.equal(x.frames.size, 0, '只看 x 的把手：竖着拖不算');
  move(x, 103, 100);
  assert.equal(x.frames.size, 1, '过线的那一下才排帧');
  const y = swap(t, prev, { axis: 'y' });
  prev = y;
  down(y, 100, 100);
  move(y, 500, 100);
  assert.equal(y.frames.size, 0, '只看 y 的把手：横着拖不算');
  move(y, 100, 97);
  assert.equal(y.frames.size, 1);
  const both = swap(t, prev);
  prev = both;
  down(both, 100, 100);
  move(both, 100, 103);
  assert.equal(both.frames.size, 1, '没给方向：哪个方向过线都算');
  const nan = swap(t, prev);
  prev = nan;
  down(nan, 100, 100);
  nan.doc.fire('pointermove', ev({}));
  assert.equal(nan.frames.size, 0, '拿不到坐标（位移不是数值）：不算拖，宁可不拖');
  const still = swap(t, prev);
  down(still, 100, 100);
  move(still, 102, 100);
  still.doc.fire('pointerup', ev({}));
  assert.deepEqual(still.log, [['start', 100, 100], ['end', false, 'up']], '没出死区就松手：不算拖过，move 一次都不调');
});

test('只认主键；按在把手里的按钮上（skip）不发起拖动，也不拦它的默认动作', (t) => {
  const w = world(t, { skip: (e) => e.target === 'btn' });
  const right = ev({ clientX: 1, clientY: 1, button: 2, pointerId: 1 });
  w.el.fire('pointerdown', right);
  assert.equal(right.prevented(), 0);
  w.el.fire('mousedown', right);
  assert.equal(right.prevented(), 0, '右键不拦');
  assert.deepEqual(w.log, [], '右键不发起拖动');
  w.el.fire('pointerdown', ev({ clientX: 1, clientY: 1, button: 0, pointerId: 1, target: 'btn' }));
  const onBtn = ev({ button: 0, target: 'btn' });
  w.el.fire('mousedown', onBtn);
  assert.equal(onBtn.prevented(), 0, '按在按钮上不拦：按钮要能点');
  assert.deepEqual(w.log, [], '按在按钮上不拖');
  const plain = ev({ button: 0 });
  w.el.fire('mousedown', plain);
  assert.equal(plain.prevented(), 1, '默认动作拦在 mousedown 上（不夺焦点、不选中文字）');
});

test('对照（变异）：默认动作改拦在 pointerdown 上——会把后面的 mousedown 一起吞掉', async (t) => {
  const bad = await mutant("if (e.button !== 0 || cur || (o.skip && o.skip(e))) return;\n    if (o.start) o.start(e);",
    "if (e.button !== 0 || cur || (o.skip && o.skip(e))) return;\n    e.preventDefault();\n    if (o.start) o.start(e);");
  const w = world(t, {}, bad);
  const e = ev({ clientX: 1, clientY: 1, button: 0, pointerId: 1 });
  w.el.fire('pointerdown', e);
  assert.equal(e.prevented(), 1, '变异体在 pointerdown 上拦了');
  const ok = swap(t, w);
  const e2 = ev({ clientX: 1, clientY: 1, button: 0, pointerId: 1 });
  ok.el.fire('pointerdown', e2);
  assert.equal(e2.prevented(), 0, '原版不在 pointerdown 上拦');
});

test('收尾的四条路——窗口失焦、Esc、pointercancel、指针捕获丢失：都算取消，只收一次，监听全摘', (t) => {
  const ways = [
    ['窗口失焦', (w) => w.win.fire('blur')],
    ['Esc', (w) => w.doc.fire('keydown', { key: 'Escape' })],
    ['pointercancel', (w) => w.doc.fire('pointercancel', ev({}))],
    ['指针捕获丢失', (w) => w.el.fire('lostpointercapture')],
  ];
  let prev = null;
  for (const [name, trigger] of ways) {
    const w = swap(t, prev);
    prev = w;
    down(w);
    move(w, 130, 50);
    w.flush();
    trigger(w);
    assert.deepEqual(w.log.at(-1), ['end', true, 'cancel'], name);
    assert.equal(liveDragListeners(w, w.el), 0, name + '：监听全摘');
    assert.equal(STYLE().userSelect, '', name + '：文字选择还原');
    w.doc.fire('pointerup', ev({}));               // 随后到来的松手 / 捕获放开
    w.el.fire('lostpointercapture');
    trigger(w);
    assert.equal(w.log.filter((x) => x[0] === 'end').length, 1, name + '：只收尾一次');
  }
});

test('别的键不收尾', (t) => {
  const w = world(t);
  down(w);
  w.doc.fire('keydown', { key: 'a' });
  assert.equal(w.log.filter((x) => x[0] === 'end').length, 0);
  assert.equal(liveDragListeners(w, w.el), 6, '还在拖动中');
});

test('对照（变异）：去掉失焦兜底——Alt+Tab 之后一直卡在拖动中，文字选择锁死', async (t) => {
  const bad = await mutant("window.addEventListener('blur', onCancel);", '');
  const w = world(t, {}, bad);
  down(w);
  move(w, 130, 50);
  w.win.fire('blur');
  assert.equal(w.log.filter((x) => x[0] === 'end').length, 0, '变异体失焦后没收尾');
  assert.equal(STYLE().userSelect, 'none', '变异体把文字选择锁死了');
});

test('拖动期间 body 不选中文字；给了 cursor 就换上，结束还原成原来的', (t) => {
  const withCursor = world(t, { cursor: 'row-resize' });
  STYLE().cursor = 'pointer';
  down(withCursor);
  assert.equal(STYLE().userSelect, 'none');
  assert.equal(STYLE().cursor, 'row-resize');
  withCursor.doc.fire('pointerup', ev({}));
  assert.equal(STYLE().cursor, 'pointer', '还原成拖动前的，不是写死清空');
  const plain = swap(t, withCursor);
  STYLE().cursor = 'pointer';
  down(plain);
  assert.equal(STYLE().cursor, 'pointer', '没给 cursor 就不改');
  plain.doc.fire('pointerup', ev({}));
});

test('指针捕获不了（旧环境 / 指针已经抬起）照样能拖', (t) => {
  const w = world(t);
  w.el.setPointerCapture = () => { throw new Error('capture failed'); };
  down(w);
  move(w, 150, 50);
  w.flush();
  assert.deepEqual(w.log.at(-1), ['move', 50, 0]);
});

test('event：开始发在 start 之后，结束发在 end 之后——收到「结束」时最终位置已落下、收尾已做完', (t) => {
  const w = world(t, {
    event: 'fc-drag',
    end: () => { assert.deepEqual(w.log.map((x) => x[0]), ['start', 'move', 'end'], '收尾时最后一下已经补上'); },
  });
  down(w);
  assert.deepEqual(w.doc.events.map((e) => [e.type, e.detail.on]), [['fc-drag', true]]);
  move(w, 150, 50);
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.doc.events.map((e) => [e.type, e.detail.on]), [['fc-drag', true], ['fc-drag', false]], '成对：开始了就一定结束');
});

test('销毁信号：作废即解绑；拖到一半作废算一次取消；宿主已经没了就什么都不挂', (t) => {
  const ac = new AbortController();
  let prev = world(t, { signal: ac.signal });
  down(prev);
  move(prev, 130, 50);
  ac.abort();
  assert.deepEqual(prev.log.at(-1), ['end', true, 'cancel']);
  assert.equal(liveDragListeners(prev, prev.el), 0);
  assert.equal(prev.el.count('pointerdown') + prev.el.count('mousedown'), 0, '把手上的监听也摘了');
  down(prev, 100, 100);
  assert.equal(prev.log.filter((x) => x[0] === 'start').length, 1, '作废之后再按不响应');

  const gone = new AbortController();
  gone.abort();
  prev = swap(t, prev, { signal: gone.signal });
  assert.equal(prev.el.count('pointerdown') + prev.el.count('mousedown'), 0, '宿主已经没了：什么都不挂');

  prev = swap(t, prev, { signal: new AbortController().signal });
  down(prev);
  prev.doc.fire('pointerup', ev({}));
  assert.equal(prev.log.filter((x) => x[0] === 'end').length, 1, '没作废的信号不影响正常松手');
});

test('对照（变异）：作废时不收进行中的拖动——监听留在 document 上', async (t) => {
  const bad = await mutant("if (cur) finish({}, 'cancel');       // 拖到一半宿主没了：先收干净", '');
  const ac = new AbortController();
  const w = world(t, { signal: ac.signal }, bad);
  down(w);
  ac.abort();
  assert.equal(liveDragListeners(w, w.el), 6, '变异体把拖动监听留在了 document 上');
});

test('unbind：摘掉把手上的监听；拖到一半先收干净', (t) => {
  const w = world(t);
  w.unbind();
  assert.equal(w.el.count('pointerdown') + w.el.count('mousedown'), 0);
  down(w);
  assert.deepEqual(w.log, []);
  const mid = swap(t, w);
  down(mid);
  move(mid, 130, 50);
  mid.unbind();
  assert.deepEqual(mid.log.at(-1), ['end', true, 'cancel']);
  assert.equal(liveDragListeners(mid, mid.el), 0);
  mid.unbind();                                    // 重复解绑不抛
});

test('capture: false——把手里有可点的东西时不捕获指针（捕获会把点击的目标改成把手）', (t) => {
  const w = world(t, { capture: false });
  down(w);
  assert.deepEqual(w.el.captured, [], '没有调 setPointerCapture');
  assert.equal(w.el.count('lostpointercapture'), 0, '没捕获就没有「捕获丢失」这一路，不挂那个监听');
  move(w, 150, 50);
  w.flush();
  assert.deepEqual(w.log.at(-1), ['move', 50, 0], '不捕获照样能拖');
  w.doc.fire('pointerup', ev({}));
  assert.deepEqual(w.log.at(-1), ['end', true, 'up']);
});

test('对照（变异）：capture: false 照样捕获——把手里的东西就点不到了', async (t) => {
  const bad = await mutant('    if (o.capture !== false) {', '    if (true) {');
  const w = world(t, { capture: false }, bad);
  down(w);
  assert.deepEqual(w.el.captured, [7], '变异体无视 capture: false');
  assert.equal(w.el.count('lostpointercapture'), 1);
});

test('movedPx：死区按把手定（任务板要挪过 5 像素才算拖，没挪过松开算点击）', (t) => {
  let prev = world(t, { movedPx: 5 });
  down(prev, 100, 100);
  move(prev, 104, 104);
  assert.equal(prev.frames.size, 0, '没挪过 5 像素：不排帧');
  prev.doc.fire('pointerup', ev({}));
  assert.deepEqual(prev.log, [['start', 100, 100], ['end', false, 'up']], '算点击：没拖过');
  prev = swap(t, prev, { movedPx: 5 });
  down(prev, 100, 100);
  move(prev, 106, 100);
  assert.equal(prev.frames.size, 1, '挪过 5 像素才排帧');
  prev.doc.fire('pointerup', ev({}));
  assert.deepEqual(prev.log.at(-1), ['end', true, 'up']);
});

test('对照（变异）：movedPx 不生效——死区退回 2 像素，任务板上手一抖就被当成拖动', async (t) => {
  const bad = await mutant("const movedPx = o.movedPx == null ? MOVED_PX : o.movedPx;", "const movedPx = MOVED_PX;");
  const w = world(t, { movedPx: 5 }, bad);
  down(w, 100, 100);
  move(w, 104, 100);
  assert.equal(w.frames.size, 1, '变异体挪 4 像素就排帧了');
});

test('start 抛错：当没按——不留进行中的状态，下一次照常', (t) => {
  let boom = true;
  const w = world(t, { start: () => { if (boom) throw new Error('量不到尺寸'); } });
  assert.throws(() => down(w), /量不到尺寸/);
  assert.equal(liveDragListeners(w, w.el), 0, '没留下拖动监听');
  assert.equal(STYLE().userSelect, '', '没改样式');
  boom = false;
  down(w);
  move(w, 130, 50);
  w.flush();
  assert.deepEqual(w.log.at(-1), ['move', 30, 0], '下一次照常能拖');
});
