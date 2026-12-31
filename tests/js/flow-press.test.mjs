// 用户点开的按钮按在原位（web/js/harness/flow/press.js）：判挪不挪、跟不跟的纯函数；落到页面上的那一层（滚动容器与按钮换成
// 假的）；各处接线（源码串）。每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const { EventTarget } = globalThis;
const REL = 'harness/flow/press.js';
const SRC = fs.readFileSync(path.join(projectRoot, 'web/js', REL), 'utf8');
const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const { KEEP_MS, createPress, followAfterPress, pressStep, startPress } = await web(REL);

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', REL);
}

/** 假的滚动容器：内容高可改、视口高固定、位置一写就被夹回能滚到的范围；它在页面上离页面顶 50 像素。 */
function scroller(o = {}) {
  const el = new EventTarget();
  el.clientHeight = o.clientHeight ?? 400;
  el.clientTop = 0;
  el.content = o.scrollHeight ?? 1000;
  Object.defineProperty(el, 'scrollHeight', { get: () => el.content });
  let top = o.scrollTop ?? 0;
  Object.defineProperty(el, 'scrollTop', {
    get: () => top,
    set: (v) => { top = Math.max(0, Math.min(v, el.content - el.clientHeight)); },
    configurable: true,      // 「面板藏着」的用例要临时换掉它的读写
  });
  el.getBoundingClientRect = () => ({ top: 50 });
  return el;
}

/** 假的按钮：只知道自己在页面上离页面顶多远。 */
function button(top) {
  return { isConnected: true, top, getBoundingClientRect() { return { top: this.top }; } };
}

/** 一场：假滚动容器（贴着底起步：内容 1000、视口 400、位置 600）+ 记下外面收到的跟随状态 + 可拨的时钟。
 *  Ctor 给了就用它建（变异对照）。 */
function world(t, Ctor) {
  const el = scroller();
  el.scrollTop = el.content;
  const seen = [];
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  const api = (Ctor || createPress)(el, (on) => seen.push(on), 4);
  return { el, seen, api, at: (ms) => { now = ms; }, top: () => el.scrollTop };
}

// 容器在页面上离页面顶 50、贴着底时滚动位置 600：视口顶在页面上的 650，离视口顶 200 的按钮在页面上的 850
const AT = 850;

test('按下那一刻就记下按钮离视口顶多远、滚动位置是多少，期限从这一刻起算', () => {
  const p = startPress(120.5, 900, 1000);
  assert.deepEqual(p, { top: 120.5, until: 1000 + KEEP_MS, at: 900 });
});

test('按钮没被推：不挪；期限没到不算完，过了期限才撒手；不到一像素的偏不算', async () => {
  const p = startPress(100, 500, 0);
  assert.deepEqual(pressStep(p, 100, 500, 100), { move: 0, drop: false });
  assert.deepEqual(pressStep(p, 100.6, 500, KEEP_MS - 1), { move: 0, drop: false });
  assert.deepEqual(pressStep(p, 99.4, 500, KEEP_MS + 1), { move: 0, drop: true });
  const bad = await mutant('if (Math.abs(shift) < 1) return { move: 0, drop: now > p.until };',
                           'if (Math.abs(shift) <= 0) return { move: 0, drop: now > p.until };');
  const q = bad.startPress(100, 500, 0);
  const sub = bad.pressStep(q, 100.6, 500, 1);
  assert.ok(sub.drop === false && Math.abs(sub.move - 0.6) < 1e-9, '对照自己失效了：亚像素的偏也被当成推走了');
});

test('按钮被上方长出来的内容推走多少就挪回去多少，期限跟着续上；之后不偏了也要等续上的期限过了才撒手；收回去的也是挪回去', async () => {
  const p = startPress(100, 500, 0);
  assert.deepEqual(pressStep(p, 380, 500, 100), { move: 280, drop: false });
  assert.equal(p.until, 100 + KEEP_MS);
  assert.deepEqual(pressStep(p, 100, 500, 100 + KEEP_MS - 1), { move: 0, drop: false }, '还在按：期限续过了');
  assert.deepEqual(pressStep(p, 100, 500, 100 + KEEP_MS + 1), { move: 0, drop: true });
  assert.deepEqual(pressStep(p, -180, 500, 2 * KEEP_MS), { move: -280, drop: false }, '上方收回去：往回落');
  const bad = await mutant('  p.until = now + KEEP_MS;\n  return { move: shift, drop: false };', '  return { move: shift, drop: false };');
  const q = bad.startPress(100, 500, 0);
  bad.pressStep(q, 380, 500, 100);
  assert.equal(bad.pressStep(q, 100, 500, 100 + KEEP_MS - 1).drop, true, '对照自己失效了：期限没续上，一不偏就撒手');
});

test('滚动位置不是按下那一刻 / 上一次问完留下的：有人动过，不替他按（move 是 null）、这一颗撒手', async () => {
  const p = startPress(100, 500, 0);
  assert.deepEqual(pressStep(p, 380, 520, 10), { move: null, drop: true });
  assert.deepEqual(pressStep(p, 100, 499.5, 10), { move: 0, drop: false }, '不到一像素的抖动不算动过');
  // 对照：按下时不记基准（头一次问没有可比的）——别人动过的被当成按钮被推走了
  const old = SRC.replace('return { top, until: now + KEEP_MS, at: scrollTop };', 'return { top, until: now + KEEP_MS, at: null };')
                 .replace('  const moved = Math.abs(scrollTop - p.at) > 1;\n',
                          '  const moved = p.at != null && Math.abs(scrollTop - p.at) > 1;\n');
  assert.ok(old !== SRC && old.includes('at: null };') && old.includes('p.at != null &&'), '对照的两处都要改到');
  const back = await loadSource(old + '\n// ' + Math.random() + '\n', REL);
  const q = back.startPress(100, 500, 0);
  assert.deepEqual(back.pressStep(q, 380, 520, 10), { move: 280, drop: false }, '对照自己失效了');
});

test('上方的内容收回去、滚动位置被夹到了底：不算有人动过，按钮被夹下来多少就按回去多少；真滚到底的照旧撒手', async () => {
  // 不贴底时点开：位置 5931 → 10998（按钮上方长出 5067）。收起：下面的内容只够滚到 6523，位置被夹到 6523；
  // 按钮被夹下来 592（上方收回去 5067，位置只落了 4475）
  const p = startPress(147.5, 5931, 0);
  p.at = 10998;
  assert.deepEqual(pressStep(p, 147.5 - 592, 6523, 100, 6523), { move: -592, drop: false }, '被夹到底：接着按回去');
  assert.equal(p.until, 100 + KEEP_MS, '期限续上');
  const q = startPress(100, 500, 0);
  assert.deepEqual(pressStep(q, 0, 600, 10, 600), { move: null, drop: true }, '用户自己滚到底（上一次留下的不比最大值大）：撒手');
  assert.deepEqual(pressStep(q, 100, 520, 10), { move: null, drop: true }, '不给上限：位置变了就是有人动过');
  // 对照：不认被夹
  const bad = await mutant('  const clamped = moved && scrollTop >= max - 0.5 && p.at > max + 1;\n', '  const clamped = false;\n');
  const r = bad.startPress(147.5, 5931, 0);
  r.at = 10998;
  assert.deepEqual(bad.pressStep(r, 147.5 - 592, 6523, 100, 6523), { move: null, drop: true }, '对照自己失效了：被夹的也撒手了');
});

test('这一下之后跟不跟着底部：底部还在视口里（离底不超过容差）才跟', () => {
  assert.equal(followAfterPress(0, 4), true);
  assert.equal(followAfterPress(4, 4), true);
  assert.equal(followAfterPress(4.5, 4), false);
});

test('落到页面上：贴着底点开、长出来的在按钮上方——滚动位置跟着挪，按钮留在原处，底部还在视口里就还跟着', async (t) => {
  const w = world(t);
  const b = button(AT);
  w.api.press(b);
  b.top = AT + 200; w.el.content = 1200;     // 按钮上方长出 200，内容也多了 200
  assert.equal(w.api.pressed(), true);
  assert.equal(w.top(), 800, '滚动位置挪了 200');
  assert.equal(b.top - 50 - w.top(), 200, '按钮离视口顶还是 200');
  assert.deepEqual(w.seen, [true], '挪完离底是 0：还跟着');
  const bad = await mutant('      if (d.move) scrollEl.scrollTop += d.move;\n', '');
  const el = scroller();
  el.scrollTop = el.content;
  const k = bad.createPress(el, () => {}, 4);
  const c = button(AT);
  k.press(c);
  c.top = AT + 200; el.content = 1200;
  k.pressed();
  assert.equal(el.scrollTop, 600, '对照自己失效了：不挪了');
});

test('落到页面上：贴着底点开、长在按钮自己身上或它下方——一格都不挪，底部被推出视口就不跟着了；收回去之后又跟着', async (t) => {
  const w = world(t);
  const b = button(AT);
  w.api.press(b);
  w.el.content = 1252;                       // 思考体展开 252，长在按钮下方
  assert.equal(w.api.pressed(), true);
  assert.equal(w.top(), 600, '滚动位置不动');
  assert.deepEqual(w.seen, [false], '离底 252：不跟着');
  w.el.content = 1000;                       // 收回去
  w.api.pressed();
  assert.deepEqual(w.seen, [false, true], '底部回到视口里：重新跟着');
  const bad = await mutant('      setFollow(followAfterPress(scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight, atBottomPx));\n      if (d.drop) p = null;', '      if (d.drop) p = null;');
  const el = scroller();
  el.scrollTop = el.content;
  const seen = [];
  const k = bad.createPress(el, (on) => seen.push(on), 4);
  const c = button(AT);
  k.press(c);
  el.content = 1252;
  k.pressed();
  assert.deepEqual(seen, [], '对照自己失效了：贴着底的被拽回底部之后没人说撒手');
});

test('落到页面上：按住期间有人动了滚动位置——不替他按、这一颗撒手，但在不在底上按现在的位置说', async (t) => {
  const w = world(t);
  const b = button(AT);
  w.api.press(b);
  w.el.scrollTop = 300; w.el.content = 1300; // 用户往上翻走了，内容还在长
  assert.equal(w.api.pressed(), false, '撒手');
  assert.equal(w.top(), 300, '没被按回去');
  assert.deepEqual(w.seen, [false], '按现在的位置：离底 600，不跟着');
  const v = world(t);
  const c = button(AT);
  v.api.press(c);
  v.el.content = 1300; v.el.scrollTop = 900; // 别的程序贴了底（新的最底下）
  v.api.pressed();
  assert.deepEqual(v.seen, [true], '按现在的位置：在底上，跟着');
  const bad = await mutant('        setFollow(followAfterPress(scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight, atBottomPx));\n        p = null;', '        p = null;');
  const el = scroller();
  el.scrollTop = el.content;
  const seen = [];
  const k = bad.createPress(el, (on) => seen.push(on), 4);
  const d = button(AT);
  k.press(d);
  el.scrollTop = 300; el.content = 1300;
  k.pressed();
  assert.deepEqual(seen, [], '对照自己失效了：撒手时没按现在的位置说');
});

test('落到页面上：收起一个比它下面的内容还高的展开体——位置被夹到底，不算有人动过，按回原处、按钮留在原处、不跟着底部', async (t) => {
  const w = world(t);
  // 不贴底：内容 1600、位置 300；按钮在页面上离顶 150（离视口顶 100）
  w.el.content = 1600; w.el.scrollTop = 300;
  const b = button(150);
  w.api.press(b);
  b.top = 2150; w.el.content = 3600;             // 点开：按钮上方长出 2000
  w.api.pressed();
  assert.equal(w.top(), 2300, '点开：位置跟着挪');
  w.el.content = 1600; w.el.scrollTop = w.top();  // 收起：下面的内容只够滚到 1200，位置被夹到底
  assert.equal(w.top(), 1200, '前提：被夹到了底');
  b.top = -750;                                  // 按钮被夹下来 900（上方收回去 2000，位置只落了 1100）
  w.api.pressed();
  assert.equal(w.top(), 300, '按回原处');
  assert.deepEqual(w.seen.slice(-1), [false], '离底 900：不跟着底部');
  // 对照：不认被夹
  const bad = await mutant('  const clamped = moved && scrollTop >= max - 0.5 && p.at > max + 1;\n', '  const clamped = false;\n');
  const el = scroller();
  el.content = 1600; el.scrollTop = 300;
  const seen = [];
  const k = bad.createPress(el, (on) => seen.push(on), 4);
  const c = button(150);
  k.press(c);
  c.top = 2150; el.content = 3600;
  k.pressed();
  el.content = 1600; el.scrollTop = el.scrollTop;
  k.pressed();
  assert.deepEqual([el.scrollTop, seen.slice(-1)[0]], [1200, true], '对照自己失效了：留在底上、被当成贴底');
});

test('落到页面上：按钮已经不在页面上了就撒手；没按过时问也不出声', (t) => {
  const w = world(t);
  assert.equal(w.api.pressed(), false);
  assert.deepEqual(w.seen, []);
  const b = button(AT);
  w.api.press(b);
  b.isConnected = false;
  assert.equal(w.api.pressed(), false);
  assert.deepEqual(w.seen, []);
});

test('落到页面上：按住至少到期限，过了期限、按钮也不偏了才撒手；撒手之后别人怎么长都不管', (t) => {
  const w = world(t);
  const b = button(AT);
  w.api.press(b);
  w.at(100);
  assert.equal(w.api.pressed(), true, '期限没到：还按着');
  w.at(KEEP_MS - 1);
  assert.equal(w.api.pressed(), true);
  w.at(KEEP_MS + 1);
  assert.equal(w.api.pressed(), false, '过期且不偏：撒手');
  w.at(KEEP_MS + 50);
  b.top = AT + 200; w.el.content = 1200;
  w.api.pressed();
  assert.equal(w.top(), 600, '撒手之后不动滚动位置');
});

test('落到页面上：面板藏着的时候（切到别的标签页）问它——位置尺寸都是零，不动这一颗、不改跟随；露面后这一颗撒手，跟不跟着照切走前那样', async (t) => {
  const run = async (Ctor) => {
    const w = world(t, Ctor);
    const b = button(AT);                   // 贴着底点开：按钮在视口顶下 150
    w.api.press(b);
    assert.equal(w.api.pressed(), true, '露着的时候问：没偏、期限没到，还按着');
    // 藏起来：量的都是零、写的都不算（浏览器对没有布局盒的元素不滚）
    const desc = Object.getOwnPropertyDescriptor(w.el, 'scrollTop');
    const box = w.el.getBoundingClientRect;
    w.el.clientHeight = 0; w.el.content = 0;
    w.el.getBoundingClientRect = () => ({ top: 0 });
    Object.defineProperty(w.el, 'scrollTop', { get: () => 0, set: () => {}, configurable: true });
    b.top = 0;
    const heldHidden = w.api.pressed();
    const seenHidden = w.seen.slice();
    // 露面：藏着的时候流式输出长了 500；滚动位置还是切走时的那个（浏览器自己还原）
    w.el.clientHeight = 400; w.el.content = 1500;
    w.el.getBoundingClientRect = box;
    Object.defineProperty(w.el, 'scrollTop', desc);
    b.top = AT;
    w.at(KEEP_MS + 1000);
    const heldBack = w.api.pressed();
    return { w, b, heldHidden, seenHidden, heldBack, seenAfter: w.seen.slice() };
  };
  const a = await run();
  assert.deepEqual([a.heldHidden, a.seenHidden, a.heldBack], [false, [true], false], '藏着的那一问什么都不做；露面后这一颗撒手');
  assert.deepEqual(a.seenAfter, [true], '跟不跟着没被改：照切走前那样（流式输出长出来的那一截不算用户翻上去了）');
  // 露面之后新按的一颗照常
  a.w.api.press(a.b);
  assert.equal(a.w.api.pressed(), true, '新的一颗：还按着');
  // 对照（变异）：面板藏着也照问——照零去判，露面后当成有人动过滚动位置、按此刻离底多远把跟随关了
  const m1 = await run((await mutant('      if (!(scrollEl.clientHeight > 0)) { away = true; return false; }\n', '')).createPress);
  assert.deepEqual([m1.heldHidden, m1.seenAfter], [true, [true, true, false]], '变异体：露面后跟随被关');
  // 对照（变异）：露面后照常问到底——隔着藏着的那一段去按此刻离底多远判，跟随同样被关
  const m2 = await run((await mutant('      if (away) { away = false; p = null; return false; }\n', '')).createPress);
  assert.deepEqual(m2.seenAfter, [true, false], '变异体：露面后跟随被关');
});

test('接线：会话页建视图时交给流级能力；九处会改高度的按钮都在改开合之前报一声', () => {
  const host = read('harness/flow/convhost.js');
  assert.match(host, /const press = createPress\(host, follow\.set, AT_BOTTOM_PX\);/);
  assert.match(host, /press: press\.press, pressed: press\.pressed,/);
  const bits = read('harness/flow/bits.jsx');
  assert.match(bits, /export function usePress\(\) \{[\s\S]*?useCallback\(\(e\) => hooks\.press\(e\.currentTarget\), \[hooks\]\)/);
  const work = read('harness/flow/work.jsx'), items = read('harness/flow/items.jsx'), turn = read('harness/flow/turn.jsx');
  const count = (s) => (s.match(/press\(e\); vm\.(flip|toggle)\(/g) || []).length;
  assert.equal(count(work), 4, '思考行、过程段的头、查阅组、工具行');
  assert.equal(count(items), 4, '超长消息的展开全文、展开 / 收起过程、待办（团队卡那颗随团队机制退役）、超长插话的展开全文');
  assert.equal(count(turn), 1, '回合整体「已工作」的头');
  // 九颗各带自己的记号，记号之后的那次点击先报一声（中间可能隔着别的属性）；「展开全文」用户气泡与超长插话各一颗
  const both = work + items + turn;
  /** 这个记号一共几处、其中几处改开合之前没报一声。 */
  const quiet = (src, mark) => {
    let i = -1, n = 0, missed = 0;
    while ((i = src.indexOf(mark, i + 1)) >= 0) {
      n++;
      if (!src.slice(i, i + 220).includes('press(e); vm.')) missed++;
    }
    return [n, missed];
  };
  for (const m of ['data-fl-think=', 'data-fl-seg=', 'data-fl-group=', 'data-fl-tool=', 'data-fl-collapse=', 'data-fl-todo=', 'data-fl-histhead=']) {
    assert.deepEqual(quiet(both, m), [1, 0], m + ' 那一颗');
  }
  assert.deepEqual(quiet(both, 'data-fl-fold='), [2, 0], '展开全文那两颗（用户气泡、超长插话）');
  // 对照：用户气泡那颗「展开」不报了，查得出来（插话那颗照报）
  const mute = "data-fl-fold=\"1\" onClick={(e) => { press(e); vm.flip('fold', row.rowId); }}>";
  assert.ok(items.includes(mute), '对照自己失效了：没找到用户气泡那颗');
  const gone = items.replace(mute, mute.replace('{ press(e); vm.flip', '{ vm.flip'));
  assert.deepEqual(quiet(work + gone + turn, 'data-fl-fold='), [2, 1], '对照：用户气泡那颗不报了');
  assert.equal((work + items + turn).match(/onClick=\{\(\) => vm\.(flip|toggle)\(/g), null, '还有改开合之前不报的');
});

test('接线：时间线——视图记忆一变就在提交之后按一回（先重量）、逐帧量完再按一回、最后一轮长高的回调里它优先于贴底', () => {
  const tl = read('harness/flow/timeline.jsx');
  assert.match(tl, /const resized = useResize\(\{ colRef, virtualizer, heights, hooks, vlistRef \}\);/);
  assert.match(tl, /<PressKeeper poked=\{resized\} \/>/);
  assert.match(tl, /function PressKeeper\(\{ poked \}\) \{[\s\S]*?useSource\(vm\.version\);\s*useLayoutEffect\(\(\) => \{ poked\(\); hooks\.pressed\(\); \}\);/);
  assert.match(tl, /flushSync\(\(\) => \{ changed = measure\(\); if \(changed\) force\(\); \}\);\n\s*\/\/[^\n]*\n\s*o\.hooks\.pressed\(\);/);
  const tail = tl.slice(tl.indexOf('function useTail(o)'), tl.indexOf('function useStick(o)'));
  assert.match(tail, /if \(o\.hooks\.pressed\(\)\) return;\s*if \(o\.hooks\.following\(\)\) o\.hooks\.scrollBottom\(false\);/);
});

test('公共粘底标志只有三处写入：建面板时的初值、切会话时的复位、会话流的跟随状态——没有别处按「离底多远」另判一套', () => {
  // 两个写入者口径不一的话，跟随撒了手（用户点开一行）、公共标志却还写着贴着底：回底按钮不出来
  const re = /_HG\.stickBtm\s*=[^=]/g;
  assert.equal(('_HG.stickBtm = 1;_HG.stickBtm==1;_HG.stickBtm !== false'.match(re) || []).length, 1, '对照自己失效了：只认赋值，不认比较');
  const files = fs.readFileSync(path.join(projectRoot, 'tests/js/modules.txt'), 'utf8').split('\n')
    .map((s) => s.trim()).filter((s) => s.endsWith('.js'));
  assert.ok(files.includes('js/harness/main.js') && files.includes('js/harness/flow/convhost.js'), '模块清单里该有这两个');
  const hits = files.filter((rel) => read(rel.replace(/^js\//, '')).match(re)).sort();
  assert.deepEqual(hits, ['js/harness/flow/convhost.js', 'js/harness/main.js', 'js/harness/sessions.js']);
});
