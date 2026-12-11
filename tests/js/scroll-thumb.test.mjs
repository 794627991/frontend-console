// 自绘滚动条的拇指拖动（web/js/core/scroll-thumb.js）。
//
// 它不在模块顶层碰 document / window，直接按 ES 模块加载真的它来测（helpers/load-web.mjs），假宿主
// 装在全局上（helpers/fake-dom.mjs）——不剪源码、不改源码。拖动怎么收场（失焦、Esc、只收尾一次）
// 归 core/drag.js 管，那边有整套用例；这里钉的是它自己管的那部分：滚动量怎么换算、拖动开始 /
// 结束时通知条、每次拖动重新取滚动区、宿主销毁即解绑。每条关键行为带变异对照。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { ev, install, liveDragListeners, Target } from './helpers/fake-dom.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'core', 'scroll-thumb.js'), 'utf8');
const { bindThumbDrag } = await web('core/scroll-thumb.js');

/** 改坏一处源码再加载；没命中就说明测试自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad, 'core/scroll-thumb.js')).bindThumbDrag;
}

/** 假的滚动容器：scrollTop / scrollLeft 可写，尺寸固定。 */
const scroller = (o) => Object.assign({
  scrollTop: 0, scrollLeft: 0, clientWidth: 100, clientHeight: 100, scrollWidth: 100, scrollHeight: 100,
}, o);
/** 纵向能滚 900 的容器。 */
const TALL = () => scroller({ scrollHeight: 1000 });

/** 装上假宿主 + 给拇指绑一份：拇指 20、轨道 200（能走 180）；拖动的开始 / 结束记进 log。 */
function world(t, opts = {}, mod = bindThumbDrag) {
  const w = install();
  t.after(() => w.restore());
  const thumb = new Target();
  thumb.offsetWidth = 20; thumb.offsetHeight = 20;
  thumb.setPointerCapture = () => {};
  const track = { clientWidth: 200, clientHeight: 200 };
  const log = [];
  const unbind = mod(opts.host || TALL(), thumb, track, {
    horizontal: opts.horizontal, view: opts.view, signal: opts.signal,
    onDrag: () => { log.push('drag'); if (opts.onDrag) opts.onDrag(); },
    onEnd: (reason) => { log.push('end:' + reason); if (opts.onEnd) opts.onEnd(reason); },
  });
  return { ...w, thumb, track, log, unbind, host: opts.host || TALL() };
}
const down = (w, x = 100, y = 50) =>
  w.thumb.fire('pointerdown', ev({ clientX: x, clientY: y, button: 0, pointerId: 7 }));
/** 指针挪到某处，并让合帧的那一帧到。 */
const move = (w, x, y) => { w.doc.fire('pointermove', ev({ clientX: x, clientY: y })); w.flush(); };
const up = (w) => w.doc.fire('pointerup', ev({}));

test('纵向：拇指挪多远，内容按同样的比例滚——挪 90（能走 180）滚 450（能滚 900）', (t) => {
  const host = TALL();
  const w = world(t, { host });
  down(w);
  assert.deepEqual(w.log, ['drag'], '按下的那一刻就通知条：拖动开始了');
  move(w, 100, 140);
  assert.equal(host.scrollTop, 450);
  move(w, 100, 190);                                   // 同一次拖动里继续往下（离按下点 140）
  assert.equal(host.scrollTop, 700);
  assert.equal(host.scrollLeft, 0, '纵向条不动横向');
  up(w);
  assert.deepEqual(w.log, ['drag', 'end:up']);
});

test('横向：按 scrollLeft 换算，纵向不动', (t) => {
  const host = scroller({ scrollWidth: 1000 });
  const w = world(t, { host, horizontal: true });
  down(w);
  move(w, 145, 50);                                   // 离按下点 45
  assert.equal(host.scrollLeft, 225);
  assert.equal(host.scrollTop, 0);
  up(w);
});

test('从已经滚过的位置起拖：在它的基础上加，不跳回开头', (t) => {
  const host = scroller({ scrollHeight: 1000, scrollTop: 200 });
  const w = world(t, { host });
  down(w);
  move(w, 100, 68);
  assert.equal(host.scrollTop, 290);
  up(w);
});

test('拇指顶满轨道：内容没得滚，拖动照常开始、结束，滚动量不动', (t) => {
  const host = scroller({ scrollHeight: 1000 });
  const w = world(t, { host });
  w.thumb.offsetHeight = 200;
  down(w);
  move(w, 100, 150);
  assert.equal(host.scrollTop, 0, '除数为 0 的那一拍不许把滚动量写成无穷大');
  up(w);
  assert.deepEqual(w.log, ['drag', 'end:up']);
});

test('不留死区：只挪一像素也滚', (t) => {
  const host = TALL();
  const w = world(t, { host });
  down(w);
  move(w, 100, 51);
  assert.equal(host.scrollTop, 5, '挪 1（能走 180）滚 5（能滚 900）');
  up(w);
});

test('对照（变异）：拇指拖动留拖动器的默认死区——只挪一像素不算拖，不滚', async (t) => {
  const mod = await mutant('    movedPx: 0,\n', '');
  const host = TALL();
  const w = world(t, { host }, mod);
  down(w);
  move(w, 100, 51);
  assert.equal(host.scrollTop, 0, '变异体：挪 1 像素没滚');
  up(w);
});

test('拖到一半窗口失焦：收尾一次、通知条；之后再来的移动不动滚动', (t) => {
  const host = TALL();
  const w = world(t, { host });
  down(w);
  move(w, 100, 140);
  assert.equal(host.scrollTop, 450);
  w.win.fire('blur', ev({}));                          // Alt+Tab
  assert.deepEqual(w.log, ['drag', 'end:cancel'], '条收到的是「取消」');
  assert.equal(liveDragListeners(w, w.thumb), 0, '拖动监听都摘了');
  move(w, 100, 190);
  assert.equal(host.scrollTop, 450, '失焦之后指针再动，拇指不跟着走');
  up(w);
  assert.equal(w.log.filter((x) => x.startsWith('end')).length, 1, '只收尾一次');
});

test('每次拖动重新取滚动区：滚动区被重建之后，拖的是新的那一个', (t) => {
  const a = TALL(), b = TALL();
  let cur = a;
  const w = world(t, { host: null, view: () => cur });
  down(w);
  move(w, 100, 140);
  up(w);
  assert.equal(a.scrollTop, 450);
  cur = b;                                             // 终端把滚动区重建了
  down(w);
  move(w, 100, 140);
  up(w);
  assert.equal(b.scrollTop, 450, '新滚动区按自己的起点算');
  assert.equal(a.scrollTop, 450, '旧滚动区没再被动');
});

test('滚动区还没建：这次按下不发起拖动', (t) => {
  const w = world(t, { host: null, view: () => null });
  down(w);
  assert.deepEqual(w.log, []);
  assert.equal(liveDragListeners(w, w.thumb), 0, '没挂拖动监听');
  move(w, 100, 190);
  up(w);
  assert.deepEqual(w.log, []);
});

test('宿主销毁：拖到一半算取消；之后再按也不发起', (t) => {
  const host = TALL();
  const ac = new AbortController();
  const w = world(t, { host, signal: ac.signal });
  down(w);
  ac.abort();
  assert.deepEqual(w.log, ['drag', 'end:cancel']);
  assert.equal(liveDragListeners(w, w.thumb), 0);
  assert.equal(w.thumb.count('mousedown') + w.thumb.count('pointerdown'), 0, '把手上的按下也解绑了');
  down(w);
  assert.deepEqual(w.log, ['drag', 'end:cancel'], '销毁之后按了没反应');
});

test('解绑：条拆掉的时候调它，之后按了没反应', (t) => {
  const host = TALL();
  const w = world(t, { host });
  w.unbind();
  down(w);
  move(w, 100, 190);
  assert.equal(host.scrollTop, 0);
  assert.deepEqual(w.log, []);
});

test('对照（变异）：横向也拿纵向位移算——横向条拖不动', async (t) => {
  const bad = await mutant('v[pos] = drag.from + (x ? dx : dy) / drag.range * full;',
                           'v[pos] = drag.from + dy / drag.range * full;');
  const host = scroller({ scrollWidth: 1000 });
  const w = world(t, { host, horizontal: true }, bad);
  down(w);
  move(w, 145, 50);
  assert.equal(host.scrollLeft, 0, '变异体：横向拖了 45，一点没滚');
});

test('对照（变异）：不记按下的起点——从滚过的位置起拖会跳回开头', async (t) => {
  const bad = await mutant('drag = { v, from: v[pos], range:', 'drag = { v, from: 0, range:');
  const host = scroller({ scrollHeight: 1000, scrollTop: 200 });
  const w = world(t, { host }, bad);
  down(w);
  move(w, 100, 68);
  assert.equal(host.scrollTop, 90, '变异体：从 200 跳回了 90');
});

test('对照（变异）：不拦「拇指顶满轨道」——滚动量被写成无穷大', async (t) => {
  const bad = await mutant('if (!drag || drag.range <= 0) return;', 'if (!drag) return;');
  const host = scroller({ scrollHeight: 1000 });
  const w = world(t, { host }, bad);
  w.thumb.offsetHeight = 200;
  down(w);
  move(w, 100, 150);
  assert.equal(host.scrollTop, Infinity, '变异体：除数为 0 没拦');
});

test('对照（变异）：拖动不绑宿主的销毁信号——宿主没了监听还挂着', async (t) => {
  const bad = await mutant('    signal: o.signal,\n', '');
  const host = TALL();
  const ac = new AbortController();
  const w = world(t, { host, signal: ac.signal }, bad);
  down(w);
  ac.abort();
  assert.equal(liveDragListeners(w, w.thumb), 6, '变异体：宿主销毁了，拖动监听原样挂着');
  move(w, 100, 190);
  assert.equal(host.scrollTop, 700, '变异体：没了的宿主还在被滚');
});

test('接线：全站渐隐条与终端条都把拇指交给这个公共件，按在拇指上的那一下不再由轨道自己拖', () => {
  const UTIL = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'core', 'util.js'), 'utf8');
  const TERM = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'term', 'terminal-core.js'), 'utf8');
  assert.equal(UTIL.split('bindThumbDrag(el, th, sb, {').length - 1, 1, '渐隐条纵向');
  assert.equal(UTIL.split('bindThumbDrag(el, thh, sbh, {').length - 1, 1, '渐隐条横向');
  assert.ok(UTIL.includes('unbindThumb(); unbindThumbH();'), '条拆掉的时候解绑');
  assert.equal(UTIL.split('if (e.target === th) return;').length - 1, 1, '按在纵向拇指上：轨道不翻页');
  assert.equal(UTIL.split('if (e.target === thh) return;').length - 1, 1, '按在横向拇指上：轨道不翻页');
  assert.ok(TERM.includes('bindThumbDrag(null, th, sb, { view: vp, signal: tabSignal(conn) });'),
    '终端条：滚动区每次重新取、随标签页销毁');
  assert.equal(TERM.split('if (e.target === th) return;').length - 1, 1, '按在拇指上：轨道不翻页');
});
