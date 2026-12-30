// 会话流的跟随状态（web/js/harness/flow/follow.js）：什么时候算用户翻上去了、什么时候算回到底部、贴底。
// 滚动容器与窗口换成假的（Node 的 EventTarget；滚动位置一写就派发滚动事件）。每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const { AbortController, Event, EventTarget } = globalThis;      // Node 自带，不另引模块

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/follow.js'), 'utf8');
const { createFollow } = await web('harness/flow/follow.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/follow.js')).createFollow;
}

/** 假的滚动容器：内容高 scrollHeight、视口高 clientHeight、位置 scrollTop，一写就（同步）派发滚动事件；
 *  超出能滚到的范围被夹回去（同浏览器）。 */
function scroller(o = {}) {
  const el = new EventTarget();
  el.scrollHeight = o.scrollHeight ?? 1000;
  el.clientHeight = o.clientHeight ?? 100;
  let top = 0;
  Object.defineProperty(el, 'scrollTop', {
    get: () => top,
    set: (v) => {
      const next = Math.max(0, Math.min(v, el.scrollHeight - el.clientHeight));
      if (next === top) return;
      top = next;
      if (!o.silent) el.dispatchEvent(new Event('scroll'));   // silent：先不派发（复现滚动事件异步到达的那段窗口）
    },
  });
  return el;
}

/** 一场：假滚动容器 + 假窗口 + 记下外面收到的跟随状态。 */
function world(t, o, Ctor) {
  const el = scroller(o);
  const win = new EventTarget();
  const ac = new AbortController();
  const seen = [];
  const f = (Ctor || createFollow)(el, (on) => seen.push(on), ac.signal, win);
  t.after(() => ac.abort());
  const ev = (type, props) => {
    const e = new Event(type);
    for (const k in props) Object.defineProperty(e, k, { value: props[k] });
    return e;
  };
  const grow = (by) => { el.scrollHeight += by; el.dispatchEvent(new Event('scroll')); };   // 内容变高、位置没动
  return { el, win, ac, seen, f, ev, grow };
}

test('刚建出来跟着底部；贴底落到内容的最底下，贴完还算跟着；状态没变不往外面报', (t) => {
  const w = world(t);
  assert.equal(w.f.is(), true);
  w.f.toBottom();
  assert.equal(w.el.scrollTop, 900);
  assert.equal(w.f.is(), true);
  assert.deepEqual(w.seen, [], '一直是跟着：没往外面报过');
});

test('用户往上翻：不跟随，往外面报一声；翻回底部：重新跟随', (t) => {
  const w = world(t);
  w.f.toBottom();
  w.el.scrollTop = 500;
  assert.equal(w.f.is(), false);
  assert.deepEqual(w.seen, [false]);
  w.el.scrollTop = 850;
  assert.equal(w.f.is(), false, '还没到底：不跟着');
  w.el.scrollTop = 900;
  assert.equal(w.f.is(), true);
  assert.deepEqual(w.seen, [false, true]);
  // 紧挨着底的几个像素算在底上（滚动位置的最后一点常有零头）
  w.el.scrollTop = 400;
  w.el.scrollTop = 897;
  assert.equal(w.f.is(), true, '离底 3 像素：算到底了');
});

test('跟着的时候内容变高（虚拟列表新挂上的回合量出真高）：位置没挪就不算翻上去，仍然跟着', (t) => {
  const w = world(t);
  w.f.toBottom();
  w.grow(13000);
  assert.equal(w.el.scrollTop, 900, '位置没动（离底一下子远了一万多像素）');
  assert.equal(w.f.is(), true, '不算翻上去');
  assert.deepEqual(w.seen, []);
  w.f.toBottom();                       // 跟随中的那一层随后贴底
  assert.equal(w.el.scrollTop, 13900);
  w.grow(500);                         // 再长高一回
  assert.equal(w.f.is(), true);
  assert.deepEqual(w.seen, []);
});

test('对照（变异）：按「离底多远」判翻没翻上去——内容变高的那一拍就被当成用户翻上去了', async (t) => {
  const Bad = await mutant('else if (top < self - 1) set(false);', 'else if (scrollEl.scrollHeight - top - scrollEl.clientHeight > 150) set(false);');
  const w = world(t, {}, Bad);
  w.f.toBottom();
  w.grow(13000);
  assert.equal(w.f.is(), false, '变异体：跟随丢了');
});

test('贴底记下的位置是能到的最大值：写位置的那一拍还没派发滚动事件、内容就已长高，也不会被当成翻上去', async (t) => {
  // 真实浏览器里滚动事件是异步派发的：贴底写位置与事件到达之间内容可能又长高了一截。假容器用 silent
  // 复现这段窗口（写位置不立刻派发事件，随后 grow 自己派发）。
  const ok = world(t, { silent: true });
  ok.f.toBottom();
  ok.grow(500);                          // 贴底之后内容又长高：位置没挪（滚动事件这时才到）
  assert.equal(ok.f.is(), true, '贴底记的是能到的最大位置（不是 scrollHeight）：离底变大不算翻上去');
  // 对照（变异）：记成 scrollHeight——被夹回来的那几个像素被当成了翻上去
  const Bad = await mutant('self = scrollEl.scrollHeight - scrollEl.clientHeight;', 'self = scrollEl.scrollHeight;');
  const w = world(t, { silent: true }, Bad);
  w.f.toBottom();
  w.grow(500);
  assert.equal(w.f.is(), false, '变异体：自己贴底时被夹回来的那几个像素被当成了翻上去');
});

test('滚轮往上：滚动还没发生就不跟随了（新内容正好到达时不会被抢先拽回底部）；滚轮往下不改状态', (t) => {
  const w = world(t);
  w.f.toBottom();
  w.el.dispatchEvent(w.ev('wheel', { deltaY: 120 }));
  assert.equal(w.f.is(), true);
  w.el.dispatchEvent(w.ev('wheel', { deltaY: -3 }));
  assert.equal(w.f.is(), false, '滚轮刚往上就撒手');
  assert.equal(w.el.scrollTop, 900, '位置还没动');
});

test('对照（变异）：不等滚轮、只看滚动事件——用户刚往上滚、位置还没挪的时候新内容到了就被拽回去', async (t) => {
  const Bad = await mutant("const onWheel = (e) => { if (e.deltaY < 0) set(false); };", 'const onWheel = () => {};');
  const w = world(t, {}, Bad);
  w.f.toBottom();
  w.el.dispatchEvent(w.ev('wheel', { deltaY: -3 }));
  assert.equal(w.f.is(), true, '变异体：滚轮往上没撒手');
});

test('翻页键往上不跟随；输入框里的按键不算；往下翻的键不改状态；带着修饰键的不算', (t) => {
  const w = world(t);
  const key = (k, where, extra) => (where || w.win).dispatchEvent(w.ev('keydown', Object.assign({ key: k }, extra)));
  for (const k of ['PageUp', 'ArrowUp', 'Home']) {
    w.f.toBottom();
    key(k);
    assert.equal(w.f.is(), false, k);
  }
  w.f.toBottom();
  for (const k of ['PageDown', 'ArrowDown', 'End', 'a']) { key(k); assert.equal(w.f.is(), true, k); }
  const input = new EventTarget();
  input.tagName = 'INPUT';
  key('PageUp', input);
  assert.equal(w.f.is(), true, '输入框里按翻页键：不算');
  key('PageUp', w.win, { ctrlKey: true });
  assert.equal(w.f.is(), true, '带着修饰键：不算');
});

test('面板藏着的时候（切到别的标签页）别处按了往上翻的键：不是对这个会话流说的，不关跟随', async (t) => {
  const run = async (Ctor) => {
    const w = world(t, {}, Ctor);
    w.f.toBottom();
    w.el.clientHeight = 0;                 // 藏起来了（比如切到版本控制，在它的文件列表里按上箭头）
    for (const k of ['PageUp', 'ArrowUp', 'Home']) w.win.dispatchEvent(w.ev('keydown', { key: k }));
    return w.f.is();
  };
  assert.equal(await run(), true, '藏着的会话流照常跟着');
  // 对照（变异）：不认面板藏没藏——别处按上箭头就把藏着的会话流的跟随关了，切回来停在旧位置
  const Bad = await mutant('    if (!(scrollEl.clientHeight > 0)) return;\n    if (e.defaultPrevented',
    '    if (e.defaultPrevented');
  assert.equal(await run(Bad), false, '变异体：跟随被别处的按键关了');
});

test('触摸往上滑：不跟随；往下抹不改状态', (t) => {
  const w = world(t);
  w.f.toBottom();
  w.el.dispatchEvent(w.ev('touchstart', { touches: [{ clientY: 300 }] }));
  w.el.dispatchEvent(w.ev('touchmove', { touches: [{ clientY: 260 }] }));
  assert.equal(w.f.is(), true, '手指往下抹（内容往上走）：不改');
  w.el.dispatchEvent(w.ev('touchmove', { touches: [{ clientY: 320 }] }));
  assert.equal(w.f.is(), false, '手指往上抹：翻历史');
});

test('不跟随时贴底：照样贴到底，之后重新跟着', (t) => {
  const w = world(t);
  w.f.toBottom();
  w.el.scrollTop = 300;
  assert.equal(w.f.is(), false);
  w.f.toBottom();
  assert.equal(w.el.scrollTop, 900);
  assert.equal(w.f.is(), true);
  assert.deepEqual(w.seen, [false, true]);
});

test('别处把位置滚到了底（会话页公共的贴底）：读到了就重新算跟着', (t) => {
  const w = world(t);
  w.el.scrollTop = 300;
  w.el.scrollTop = 900;
  assert.equal(w.f.is(), true);
});

test('不跟随期间内容长高过、用户自己滚回底部：锚点跟上——再往上挪少量也判出离开了底部', async (t) => {
  const w = world(t);
  w.f.toBottom();                        // 贴底：锚点记成 900
  w.el.scrollTop = 400;                  // 用户往上翻：不跟随
  assert.equal(w.f.is(), false);
  w.el.scrollHeight += 400;              // 不跟随的这段时间内容长高了 400（锚点还是 900）
  w.el.scrollTop = 1300;                 // 用户自己滚回底部（离底 0）：重新跟随
  assert.equal(w.f.is(), true);
  w.el.scrollTop = 1200;                 // 再往上挪 100（比长高的 400 小）
  assert.equal(w.f.is(), false, '滚回底部时锚点已跟上：往上挪一点就算离开底部');
  // 对照（变异）：贴底分支不补锚点——挪得比长高的量小时跟底关不掉（下一拍新内容把视口拽回底部）
  const Bad = await mutant('      self = top;\n      set(true);\n', '      set(true);\n');
  const b = world(t, {}, Bad);
  b.f.toBottom();
  b.el.scrollTop = 400;
  b.el.scrollHeight += 400;
  b.el.scrollTop = 1300;
  assert.equal(b.f.is(), true, '前提：用户滚回底部重新跟着');
  b.el.scrollTop = 1200;
  assert.equal(b.f.is(), true, '变异体：跟底没关掉（锚点过期）');
});

test('内容变矮把位置夹回去：贴在底上的不算翻上去', (t) => {
  const w = world(t, { scrollHeight: 2000 });
  w.f.toBottom();
  assert.equal(w.el.scrollTop, 1900);
  w.el.scrollHeight = 1200;              // 上面的一个回合收起来了
  w.el.scrollTop = 1900;                 // 位置被夹到 1100，浏览器派发滚动事件
  assert.equal(w.el.scrollTop, 1100);
  assert.equal(w.f.is(), true, '夹回去不算用户');
});

test('面板藏着的时候（切到别的标签页）被叫去贴底：滚不动，也不把锚点写成零——露面后往上挪一点照常判出离开了底部', async (t) => {
  const run = async (Ctor) => {
    const w = world(t, {}, Ctor);
    w.f.toBottom();                          // 贴着底：锚点记成 900
    // 藏起来：尺寸、位置量出来都是零；这一段里流式输出在长，跟着的那一层照常被叫去贴底
    const sh = w.el.scrollHeight, ch = w.el.clientHeight;
    w.el.clientHeight = 0; w.el.scrollHeight = 0;
    w.f.toBottom();
    const stick = w.f.is();
    // 露面：内容长了 500，滚动位置还是切走时的那个（浏览器自己还原）
    w.el.clientHeight = ch; w.el.scrollHeight = sh + 500;
    return { w, stick };
  };
  const a = await run();
  assert.equal(a.stick, true, '跟着的状态照常置');
  a.w.el.scrollTop = 800;                    // 露面后往上挪 100（比如拖着滚动条）
  assert.equal(a.w.f.is(), false, '锚点还是切走前记下的 900：往上挪一点就算离开底部');
  // 对照（变异）：面板藏着也照写——锚点成了零，之后怎么往上挪都判不出离开底部，下一拍新内容又把视口拽回底部
  const Bad = await mutant('if (scrollEl.clientHeight > 0) {', 'if (true) {');
  const b = await run(Bad);
  b.w.el.scrollTop = 800;
  assert.equal(b.w.f.is(), true, '变异体：往上挪了还跟着');
});

test('等一帧再贴：调用处刚改完内容', async (t) => {
  const w = world(t);
  const queued = [];
  const raf0 = globalThis.requestAnimationFrame;
  globalThis.requestAnimationFrame = (fn) => { queued.push(fn); return queued.length; };
  t.after(() => { globalThis.requestAnimationFrame = raf0; });
  w.el.scrollTop = 200;
  w.el.scrollHeight = 5000;
  w.f.toBottomSoon();
  assert.equal(w.el.scrollTop, 200, '还没贴');
  assert.equal(queued.length, 1, '排了一帧');
  queued.shift()();
  assert.equal(w.el.scrollTop, 4900);
  assert.equal(w.f.is(), true);
});

test('销毁之后：监听都摘了，再怎么滚也不往外面报', (t) => {
  const w = world(t);
  w.f.toBottom();
  w.ac.abort();
  w.seen.length = 0;
  w.el.scrollTop = 100;
  w.el.dispatchEvent(w.ev('wheel', { deltaY: -3 }));
  w.win.dispatchEvent(w.ev('keydown', { key: 'PageUp' }));
  assert.deepEqual(w.seen, [], '销毁之后一概不理');
  assert.equal(w.f.is(), true, '状态停在销毁那一刻');
});
