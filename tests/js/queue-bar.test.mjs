// 排队条：React 组件画（composer/queue.jsx 的
// QueueBar），数据取自界面状态仓库（base.js 的 _UI：queues 按会话分桶、sid 是当前会话）；条目文案与拖动落点收成纯
// 函数（composer/model.js）；条目上的三个动作收成 main.js 的 queueAct；排序提交收成 sessions.js 的 queueReorder；
// 拖动换 core/drag.js 的公共拖动器；组件画完之后交宿主量高、补留白、按需回底（sessions.js 的 queuePadAfter）。
//
// 分四层测，每条带变异对照（把源码改坏一处再加载，对应断言必须红）：
//   · 纯函数：直接 import 真的 model.js，钉分桶键、文案、落点、松手下标
//   · 组件：对着样本渲染成 HTML 串（helpers/react-server.mjs，挂载之后的事一件不跑）；「画完交宿主量高」与按钮
//     点击的交接用源码钉住；改坏 .jsx 走产品用的转译器再加载，不落盘
//   · 会话页的接线逻辑（queuePadAfter / queueReorder / queueAct）：从源码切出函数体真跑（async-rig 的 run），
//     仓库、请求、输入框、banner 全给替身
//   · 拖动：queue.jsx 的 useQueueDrag 这一段没有 JSX，切出来配最小的 React 钩子替身、配真的 dragable 与真的
//     dropTarget 真跑——假把手上发 pointer 事件（同 drag.test.mjs 的做法），条目矩形由测试给
// 量法本身（harness/queuepad.js）在 queue-pad.test.mjs；「回到最新」钮与回底收口在 jump-btm.test.mjs。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { cut, readWeb, run, tick } from './helpers/async-rig.mjs';
import { ev, install, Target } from './helpers/fake-dom.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const QUEUE_JSX = readWeb('harness/composer/queue.jsx').replace(/\r\n/g, '\n');
const MAIN = readWeb('harness/main.js').replace(/\r\n/g, '\n');
const SESSIONS = readWeb('harness/sessions.js').replace(/\r\n/g, '\n');
const STATE = readWeb('harness/state.js').replace(/\r\n/g, '\n');
const FRAME = readWeb('harness/page/frame.jsx').replace(/\r\n/g, '\n');
const MODEL_SRC = readWeb('harness/composer/model.js').replace(/\r\n/g, '\n');

const MODEL = await web('harness/composer/model.js');
const DRAG = await web('core/drag.js');
const Q = await web('harness/composer/queue.js');
const { createStore } = await web('core/store.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 改坏一处源码；没命中就说明对照自己失效了。 */
const swap = (src, from, to) => {
  assert.ok(src.includes(from), '变异没有命中：' + String(from).slice(0, 70));
  return src.replace(from, to);
};
/** 纯函数的变异对照：model.js 改坏一处再加载（同样的源码落同一个 data: 地址会吃缓存，缀个尾注）。 */
const badModel = async (from, to) =>
  loadSource(swap(MODEL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/composer/model.js');
/** 组件的变异对照：.jsx 改坏一处，走产品用的转译器（与 build.mjs 同一个取法）再加载。 */
const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href))
  .loadEsbuild(projectRoot);
const badQueue = async (from, to) => {
  const { code } = await esbuild.transform(swap(QUEUE_JSX, from, to),
    { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'queue.jsx' });
  return loadSource(code + '\n// ' + Math.random() + '\n', 'harness/composer/queue.js');
};
/** 渲染到界面上的文本不许彩色 emoji（AGENTS.md「UI 禁 emoji」；⠿ 与 ↑ 是工程既有的单色字形，不在列）。 */
const COLOR_EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2705}\u{274C}\u{2757}\u{FE0F}]/u;

// ---------------------------------------------------------------- 纯函数（model.js）

test('queueKey：还没建会话（空会话号）落到 _new 这一桶', async () => {
  assert.deepEqual([MODEL.queueKey(null), MODEL.queueKey(''), MODEL.queueKey(undefined), MODEL.queueKey('sid-9')],
    ['_new', '_new', '_new', 'sid-9']);
  // 对照（变异）：空会话号不再落 _new
  const bad = (await badModel("sid || '_new'", "sid || ''")).queueKey;
  assert.equal(bad(null), '', '变异体：空会话号落了空串，桶找不到');
});

test('queueText：空白压成单个空格、附件计数「附件×N」、超过 60 字截断、没有字返回空串', async () => {
  assert.equal(MODEL.queueText({ text: '  好   的\t\n世界  ' }), '好 的 世界', '空白压成一个空格、首尾掐掉');
  assert.equal(MODEL.queueText({ text: '帮我看下', images: ['i'], files: ['f', 'g'] }), '帮我看下 附件×3',
    '完整数组按条数计（POST 乐观条目）');
  assert.equal(MODEL.queueText({ att: 2 }), '附件×2', '事件路径入列的条目只有 att 计数');
  assert.equal(MODEL.queueText({ text: '只有图', images: [] }), '只有图', '空数组不算附件');
  assert.equal(MODEL.queueText({ text: '', att: 0 }), '', '没有字返回空串——画的时候写「（空）」');
  assert.deepEqual([MODEL.queueText(null), MODEL.queueText({})], ['', '']);
  const long = '甲'.repeat(58);
  assert.equal(MODEL.queueText({ text: long, att: 3 }), '甲'.repeat(58) + ' ' + '…', '63 字截成 59 加省略号');
  assert.equal(MODEL.queueText({ text: '乙'.repeat(55), att: 4 }), '乙'.repeat(55) + ' 附件×4', '恰好 60 字不截');
  // 对照（变异）三处：附件计数丢了、恰好 60 也截、空白不压
  const noAtt = (await badModel(' || (it.att || 0);', ';')).queueText;
  assert.equal(noAtt({ att: 2 }), '', '变异体：只带 att 计数的条目没字了');
  const eager = (await badModel("t.length > 60 ? t.slice(0, 59) + '…' : t;", "t.slice(0, 59) + '…';")).queueText;
  assert.equal(eager({ text: '短' }), '短…', '变异体：短文案也截');
  const raw = (await badModel("let t = String((it && it.text) || '').replace(/\\s+/g, ' ').trim();",
    "let t = String((it && it.text) || '');")).queueText;
  assert.equal(raw({ text: '  好   的  ' }), '  好   的  ', '变异体：空白原样');
});

test('dropTarget：指针在某条中线之上插它前面、过了中线插下一条前面、全在下面就是末尾', async () => {
  // 三条各 10 高：中线在 5 / 15 / 25
  const rects = [{ top: 0, height: 10 }, { top: 10, height: 10 }, { top: 20, height: 10 }];
  assert.deepEqual(MODEL.dropTarget(rects, 4), { target: 0, after: false }, '第一条中线之上：插在它前面');
  assert.deepEqual(MODEL.dropTarget(rects, 6), { target: 1, after: false }, '过了第一条中线、没到第二条的：插第二条前');
  assert.deepEqual(MODEL.dropTarget(rects, 16), { target: 2, after: false }, '过了第二条中线：插第三条前');
  assert.deepEqual(MODEL.dropTarget(rects, 26), { target: 3, after: true }, '全在下面：末尾');
  assert.deepEqual(MODEL.dropTarget(rects, -5), { target: 0, after: false }, '全在上面：开头');
  assert.deepEqual(MODEL.dropTarget([], 10), { target: 0, after: false }, '没有条目：插在开头');
  // 对照（变异）：中线并给了上一条——恰好压在中线上的那一下落点错一位
  const bad = (await badModel('if (clientY < r.top + r.height / 2)', 'if (clientY <= r.top + r.height / 2)')).dropTarget;
  assert.deepEqual(bad(rects, 5), { target: 0, after: false }, '变异体：压着第一条中线也算它前面');
});

test('dropTo：拿走被拖的那条之后目标左移一位，夹在 0 到 n−1', async () => {
  assert.deepEqual([MODEL.dropTo(0, 2, 3), MODEL.dropTo(2, 0, 3), MODEL.dropTo(1, 3, 3), MODEL.dropTo(1, 0, 3),
    MODEL.dropTo(0, 0, 3), MODEL.dropTo(0, 5, 3)], [1, 0, 2, 0, 0, 2],
    '往后挪补一位；往前挪不补；夹在 0 到 n−1');
  // 对照（变异）两处
  const noClamp = (await badModel('return Math.max(0, Math.min(n - 1, to));', 'return to;')).dropTo;
  assert.equal(noClamp(0, 5, 3), 4, '变异体：没夹住，越到了 n 之外');
  const flipped = (await badModel('const to = target - (target > i ? 1 : 0);', 'const to = target - (target < i ? 1 : 0);')).dropTo;
  assert.equal(flipped(0, 2, 3), 2, '变异体：往后挪不补位，多退一格');
});

test('queueSig：这一桶此刻的样子——按 id 序列认，没有 id 的条目按文字认；同一份内容换个数组还是一个样', async () => {
  const A = { id: 'a', text: '甲' }, B = { id: 'b', text: '乙' };
  assert.equal(MODEL.queueSig([A, B]), 'a\u0001b\u0001');
  assert.equal(MODEL.queueSig([A, B]), MODEL.queueSig([{ id: 'a', text: '别的字' }, { id: 'b' }]),
    '内容相同、数组不同：一个样（状态帧带全量队列重发一遍，不算桶变了）');
  assert.notEqual(MODEL.queueSig([A, B]), MODEL.queueSig([B, A]), '顺序变了：不一样');
  assert.notEqual(MODEL.queueSig([{ id: 'a' }, { id: 'b' }]), MODEL.queueSig([{ id: 'a' }, { id: 'x' }]),
    '删一条又补回一条——条数复原、内容换了：不一样');
  assert.equal(MODEL.queueSig([{ text: '丙' }, B]), '~丙\u0001b\u0001', '没有 id 的条目：按文字认');
  assert.deepEqual([MODEL.queueSig([]), MODEL.queueSig(null), MODEL.queueSig([{ id: 'a' }, null])], ['', '', 'a\u0001~\u0001']);
  // 对照（变异）：每一条都算成一样——只剩条数的信息，顺序换了、内容换了都认不出来
  const flat = (await badModel("s += ((it && it.id) || ('~' + ((it && it.text) || ''))) + '\\u0001';", "s += '\\u0001';")).queueSig;
  assert.equal(flat([A, B]), flat([B, A]), '变异体：换了个顺序也认成同一个样');
});

// ---------------------------------------------------------------- 组件画法（queue.jsx）

const store = (state) => createStore(Object.assign({ queues: {}, sid: null }, state));
const draw = (mod, state) => render(createElement((mod || Q).QueueBar, { store: store(state), on: {} }));

test('没有排队的整条不画；没建会话时认 _new 那一桶；别的会话排着不画到当前会话头上', async () => {
  assert.equal(draw(Q, {}), '', '空队列不画');
  assert.equal(draw(Q, { queues: { s2: [{ id: 'a', text: '别家的' }] }, sid: 's1' }), '', '别的会话的桶不画');
  assert.notEqual(draw(Q, { queues: { _new: [{ id: 'a', text: '新会话里排的' }] } }), '', '没建会话：画 _new 桶');
  // 对照（变异）两处：空队列画空壳；分桶不认 queueKey
  const bare = await badQueue('if (!list.length) return null;', 'if (false) return null;');
  assert.notEqual(draw(bare, {}), '', '变异体：空队列画了空壳');
  const rawSid = await badQueue('queues[queueKey(sid)]', 'queues[sid]');
  assert.equal(draw(rawSid, { queues: { _new: [{ id: 'a', text: '新会话里排的' }] } }), '',
    '变异体：_new 桶取不到，新会话排的不画');
});

test('排队条画出来：容器与条目的类名、数据位、抓手、文案、三个动作、图标不是彩色 emoji', async () => {
  const html = draw(Q, { queues: { s1: [
    { id: 'a', text: '帮我看下报错' },
    { id: 'b', text: '  好   的  ', images: ['x'], files: ['y', 'z'] },
    { id: 'c', text: '' },
  ] }, sid: 's1' });
  assert.match(html, /^<div class="hg-queue" data-hg-queue="true">/, '容器：类名与数据位照旧（探针、样式、单测找它）');
  assert.deepEqual([...html.matchAll(/<div class="hg-q-item[^"]*" data-i="(\d)" title="([^"]*)">/g)]
    .map((m) => [m[1], m[2]]), [['0', '帮我看下报错'], ['1', '  好   的  '], ['2', '']],
    '条目带下标；悬浮提示是原文（不压空白）');
  assert.deepEqual([...html.matchAll(/<span class="hg-q-grip" data-i="(\d)" title="拖动排序（按住抓手上下拖）">⠿<\/span>/g)]
    .map((m) => +m[1]), [0, 1, 2], '抓手带下标');
  assert.deepEqual([...html.matchAll(/<span class="hg-q-text">([^<]*)<\/span>/g)].map((m) => m[1]),
    ['帮我看下报错', '好 的 附件×3', '（空）'], '条目文案：压空白、附件计数、没有字写（空）');
  assert.deepEqual([...html.matchAll(/<button class="hg-q-act" data-qact="([^"]*)" data-i="(\d)" title="[^"]*">/g)]
    .map((m) => m[1] + m[2]), ['now0', 'edit0', 'del0', 'now1', 'edit1', 'del1', 'now2', 'edit2', 'del2'],
    '三个动作各带下标');
  assert.ok(html.includes('>↑ 立即</button>'), '「立即」写的是文字');
  assert.ok(html.includes('M9.7 3.3l3 3'), '编辑是铅笔图标（ICO 的 SVG）');
  assert.ok(html.includes('M3 4.5h10'), '删除是垃圾桶图标（ICO 的 SVG）');
  assert.doesNotMatch(html, COLOR_EMOJI, '没有彩色 emoji');
  // 对照（变异）三处：空文案空着、删除换彩色 emoji、now 的动作位改名
  const bare = await badQueue("{t || '（空）'}", '{t}');
  assert.ok(draw(bare, { queues: { s1: [{ id: 'c', text: '' }] }, sid: 's1' })
    .includes('<span class="hg-q-text"></span>'), '变异体：空文案空着');
  const bin = await badQueue('TRASH = { __html: ICO.trash };', 'TRASH = { __html: "🗑️" };');
  assert.match(draw(bin, { queues: { s1: [{ id: 'a', text: 'x' }] }, sid: 's1' }), COLOR_EMOJI, '变异体：删除是彩色 emoji');
  const later = await badQueue('data-qact="now"', 'data-qact="later"');
  assert.ok(!draw(later, { queues: { s1: [{ id: 'a', text: 'x' }] }, sid: 's1' }).includes('data-qact="now"'),
    '变异体：now 的动作位没了');
});

test('组件把点击交回宿主、画完交宿主量高（effects 在 SSR 里不跑，这里钉源码；自检钉子报得出）', async () => {
  assert.match(QUEUE_JSX, /onAct=\{on\.queueAct\}/);
  for (const act of ['now', 'edit', 'del']) {
    assert.match(QUEUE_JSX, new RegExp("onClick=\\{\\(\\) => onAct\\('" + act + "', i\\)\\}"), act);
    assert.doesNotMatch(swap(QUEUE_JSX, "onAct('" + act + "', i)", "onAct('" + act + "')"),
      new RegExp("onAct\\('" + act + "', i\\)"), act + '：钉子报得出少传的下标');
  }
  assert.match(QUEUE_JSX, /on\.queuePad\(barRef\.current, changed\);/, '画完交宿主量一次高');
  assert.match(QUEUE_JSX, /sig\.current = queueSig\(list\);/, '这一桶换了，拖动松手时比对的那一份跟着换');
  assert.doesNotMatch(swap(QUEUE_JSX, 'on.queuePad(barRef.current, changed);', ''),
    /on\.queuePad\(barRef/, '钉子报得出：量高交接丢了');
});

// ---------------------------------------------------------------- 画完之后量高、补留白、回底（sessions.js 的 queuePadAfter）

// 从 sessions.js 切出「记容器 + 合帧的槽 + queuePadAfter」这一段真跑：rafSlot / _hgFlow / applyQueuePad /
// toBottom / isNearBottom 全给替身。量法本身（applyQueuePad）是 queuepad.js 的事，在 queue-pad.test.mjs。
const PAD_SEG = cut(SESSIONS, 'let _qBar = null;', '_qsRoll.ask(!!(lenChanged && isNearBottom()));') + '\n  }';
function padRig({ flow = { fake: 'flow' }, near = true, src = PAD_SEG } = {}) {
  const st = { applies: [], tos: [] };
  const frames = [];
  const rafSlot = (fn) => {
    let args = null, queued = false;
    const runFrame = () => { queued = false; const a = args; args = null; if (a) fn(...a); };
    return {
      ask: (...a) => { args = a; if (!queued) { queued = true; frames.push(runFrame); } },
      cancel: () => { queued = false; args = null; },
    };
  };
  const api = run(src, {
    rafSlot,
    nodes: { flow },
    applyQueuePad: (f, qh) => st.applies.push([f === flow, qh]),
    toBottom: (force) => st.tos.push(force),
    isNearBottom: () => near,
  }, 'return { queuePadAfter };');
  return { st, frames, api, flush: () => frames.splice(0).forEach((f) => f()), flow };
}
const bar = (connected = true) => ({ isConnected: connected, offsetHeight: 118 });

test('画完交一次：提交是同步排帧的，帧里量一次高；条数没变的拍不回底', () => {
  const r = padRig({ near: true });
  r.api.queuePadAfter(bar(), false);
  assert.deepEqual([r.st.applies, r.st.tos, r.frames.length], [[], [], 1],
    '提交只排帧不量高——量晚了浮层先盖住最后一条、下一拍才让出来，闪一下');
  r.flush();
  assert.deepEqual([r.st.applies, r.st.tos], [[[true, 118]], []], '帧里量一次；条数没变：不回底');
  r.flush();
  assert.equal(r.st.applies.length, 1, '没有新的一拍：不再量');
  // 组件拆掉的那一拍（面板关了、容器不在线）：量到的当 0
  const z = padRig({});
  z.api.queuePadAfter(bar(false), false);
  z.flush();
  assert.deepEqual(z.st.applies, [[true, 0]], '不在线的条目容器：当 0');
  // 对照（变异）：不认 isConnected——拆到一半量出来的高照样写
  const m = padRig({ src: swap(PAD_SEG, '(_qBar && _qBar.isConnected) ? _qBar.offsetHeight : 0',
    '_qBar ? _qBar.offsetHeight : 0') });
  m.api.queuePadAfter(bar(false), false);
  m.flush();
  assert.deepEqual(m.st.applies, [[true, 118]], '变异体：断开的容器也量了');
});

test('只有「条数变了且贴着底」的那一拍才回底：翻历史的不拽、条数没变的不动', () => {
  const r = padRig({ near: true });
  r.api.queuePadAfter(bar(), true);
  r.flush();
  assert.deepEqual(r.st.tos, [true], '条数变了且贴着底：回底');
  const away = padRig({ near: false });
  away.api.queuePadAfter(bar(), true);
  away.flush();
  assert.deepEqual([away.st.tos, away.st.applies.length], [[], 1], '翻着历史：只量高不拽底');
  const still = padRig({ near: true });
  still.api.queuePadAfter(bar(), false);
  still.flush();
  assert.deepEqual(still.st.tos, [], '条数没变（同一桶只改了内容）：不回底');
  // 对照（变异）两处
  const ignoreLen = padRig({ src: swap(PAD_SEG, '_qsRoll.ask(!!(lenChanged && isNearBottom()));', '_qsRoll.ask(!!isNearBottom());') });
  ignoreLen.api.queuePadAfter(bar(), false);
  ignoreLen.flush();
  assert.deepEqual(ignoreLen.st.tos, [true], '变异体：条数没变也回底');
  const awayAlways = padRig({ near: false, src: swap(PAD_SEG, 'if (roll) toBottom(true);', 'toBottom(true);') });
  awayAlways.api.queuePadAfter(bar(), false);
  awayAlways.flush();
  assert.deepEqual(awayAlways.st.tos, [true], '变异体：翻着历史也被拽回底');
});

test('队列空了交进去的是 null；同一帧里的多拍合成一次、最后一拍作数；会话流没建这一帧什么都不做', () => {
  const r = padRig({ near: true });
  r.api.queuePadAfter(null, true);
  r.flush();
  assert.deepEqual([r.st.applies, r.st.tos], [[[true, 0]], [true]], 'null：留白清零；条数变了且贴底照样回底');
  // 同一帧多拍：最后一拍的回底判据作数
  const c = padRig({ near: true });
  c.api.queuePadAfter(bar(), true);
  c.api.queuePadAfter(bar(), false);
  c.flush();
  assert.deepEqual([c.st.applies.length, c.st.tos], [1, []], '合成一帧只量一次；最后一拍不回底就不回底');
  const c2 = padRig({ near: true });
  c2.api.queuePadAfter(bar(), false);
  c2.api.queuePadAfter(bar(), true);
  c2.flush();
  assert.deepEqual([c2.st.applies.length, c2.st.tos], [1, [true]], '反过来：最后一拍要回底就回底');
  // 会话流没建（没切进会话页）：帧里什么都不做
  const nf = padRig({ flow: null, near: true });
  nf.api.queuePadAfter(bar(), true);
  nf.flush();
  assert.deepEqual([nf.st.applies, nf.st.tos], [[], []], '没有会话流：不量也不滚');
  // 对照（变异）：没会话流也照量
  const m = padRig({ flow: null, src: swap(PAD_SEG, 'if (!nodes.flow) return;', '') });
  m.api.queuePadAfter(bar(), true);
  m.flush();
  assert.deepEqual(m.st.applies, [[true, 118]], '变异体：没有会话流也量了（两边都是 null，量了才记得到）');
});

// ---------------------------------------------------------------- 条目上的三个动作（main.js 的 queueAct）

const ACT_SRC = cut(MAIN, 'function queueAct(act, i) {', '\n  }');
function actRig(items, opt = {}) {
  const st = { queues: { k1: items }, posts: [], banners: [], overlays: [], stops: 0,
    input: { value: '', focusN: 0, focus() { this.focusN++; } } };
  const queueAct = run(opt.src || ACT_SRC, {
    _hgQueueKey: () => 'k1',
    queueOf: (k) => st.queues[k] || [],
    setQueue: (k, list) => { st.queues[k] = list; },
    apiPost: (url, body) => { st.posts.push(Object.assign({ url }, body)); return Promise.resolve({ ok: true, j: {} }); },
    _HG: { sid: opt.sid || 's9', sessions: [] },
    nodes: { input: st.input },
    renderOverlay: (v) => st.overlays.push(v),
    teamOf: () => null,
    showBanner: (msg) => st.banners.push(msg),
    stopGen: () => { st.stops++; },
  }, 'return queueAct;');
  return { st, queueAct };
}

test('del：乐观删掉这一条，上报 sid / id / act=del；没有 id 的乐观条目只删本地不发', () => {
  const { st, queueAct } = actRig([{ id: 'a', text: '甲' }, { id: 'b', text: '乙' }]);
  queueAct('del', 1);
  assert.deepEqual(st.queues.k1, [{ id: 'a', text: '甲' }], '本地先删（乐观，界面立刻少一条）');
  assert.deepEqual(st.posts, [{ url: '/api/harness/queue_act', sid: 's9', id: 'b', act: 'del' }], '上报带 act');
  const noId = actRig([{ text: '丙' }]);
  noId.queueAct('del', 0);
  assert.deepEqual([noId.st.queues.k1, noId.st.posts], [[], []], 'POST 未回、还没有 id：只删本地，不发');
  // 对照（变异）：上报丢了 act——服务端不知道这是删除
  const noAct = actRig([{ id: 'a', text: '甲' }],
    { src: swap(ACT_SRC, 'Object.assign({ sid: _HG.sid, id: it.id, act: act === \'edit\' ? \'del\' : act })', 'Object.assign({ sid: _HG.sid, id: it.id })') });
  noAct.queueAct('del', 0);
  assert.equal(noAct.st.posts[0].act, undefined, '变异体：act 没上报');
});

test('edit：删本地、原文回填输入框、重画高亮层并聚焦；带附件时提示附件不随草稿返回', () => {
  const { st, queueAct } = actRig([{ id: 'a', text: '甲的话' }, { id: 'b', text: '乙的话', files: ['f'] }]);
  queueAct('edit', 0);
  assert.deepEqual([st.queues.k1.map((x) => x.id), st.input.value, st.overlays, st.input.focusN, st.banners],
    [['b'], '甲的话', ['甲的话'], 1, []], '回填的是原文、重画与聚焦各一次；没有附件不打扰');
  const att = actRig([{ id: 'a', text: '带图的', images: ['i1'] }]);
  att.queueAct('edit', 0);
  assert.deepEqual(att.st.banners, ['附件不随草稿返回，请重新添加'], '带附件：提示一句');
  // 对照（变异）两处：附件的提示丢了；回填的不是这一条的原文
  const quiet = actRig([{ id: 'a', text: '带图的', images: ['i1'] }],
    { src: swap(ACT_SRC, 'if ((it.images || []).length || (it.files || []).length)', 'if (false)') });
  quiet.queueAct('edit', 0);
  assert.deepEqual(quiet.st.banners, [], '变异体：带附件也不提示');
  const blank = actRig([{ id: 'a', text: '甲的话' }],
    { src: swap(ACT_SRC, "nodes.input.value = it.text || '';", "nodes.input.value = '';") });
  blank.queueAct('edit', 0);
  assert.equal(blank.st.input.value, '', '变异体：输入框没拿到原文');
});

test('now：提到队首并中断当前回复（后端回合终结的泵自然先发它）', () => {
  const { st, queueAct } = actRig([{ id: 'a', text: '甲' }, { id: 'b', text: '乙' }, { id: 'c', text: '丙' }]);
  queueAct('now', 2);
  assert.deepEqual([st.queues.k1.map((x) => x.id), st.posts, st.stops],
    [['c', 'a', 'b'], [{ url: '/api/harness/queue_act', sid: 's9', id: 'c', act: 'now' }], 1],
    '丙提到队首、上报 act=now、stopGen 一次');
  // 对照（变异）：顺序不动
  const frozen = actRig([{ id: 'a', text: '甲' }, { id: 'c', text: '丙' }],
    { src: swap(ACT_SRC, 'setQueue(key, [it].concat(arr.filter((_, k) => k !== i)));', 'setQueue(key, arr);') });
  frozen.queueAct('now', 1);
  assert.deepEqual(frozen.st.queues.k1.map((x) => x.id), ['a', 'c'], '变异体：没提到队首');
});

test('下标越界什么都不做', () => {
  const { st, queueAct } = actRig([{ id: 'a', text: '甲' }]);
  queueAct('del', 5);
  assert.deepEqual([st.queues.k1.length, st.posts, st.banners, st.stops], [1, [], [], 0], '越界：四样全没动');
  // 对照（变异）：门卫拆了——越界的 it 是 undefined，当场抛
  const eager = actRig([{ id: 'a', text: '甲' }], { src: swap(ACT_SRC, 'if (i >= arr.length) return;', 'if (false) return;') });
  assert.throws(() => eager.queueAct('del', 5), '变异体：越界直接抛');
});

test('条目对象显式传参、不按下标回读：发出去的是被操作那一条自己的 id（a773 的「编辑掉的条目复活又被发出」）', () => {
  const { st, queueAct } = actRig([{ id: 'a', text: '甲的话' }, { id: 'b', text: '乙的话' }]);
  queueAct('edit', 0);
  // 编辑回收在后端是消去（del）——服务端没有 edit 动作，上报 edit 会得到「未知操作」、
  // 账本里的条目还在，编辑后重发会再泵出原消息（待发送区出现未编辑与编辑过两条）
  assert.deepEqual(st.posts, [{ url: '/api/harness/queue_act', sid: 's9', id: 'a', act: 'del' }],
    '上报的是甲的 id 且 act 是 del（不是 edit），不是删掉之后顶上来的乙');
  assert.equal(st.input.value, '甲的话', '回填的也是甲的原文');
  // 对照（变异）：去掉 edit→del 的改写——服务端收到未知动作 edit
  const raw = actRig([{ id: 'a', text: '甲的话' }, { id: 'b', text: '乙的话' }],
    { src: swap(ACT_SRC, "act: act === 'edit' ? 'del' : act", 'act: act') });
  raw.queueAct('edit', 0);
  assert.equal(raw.st.posts[0].act, 'edit', '变异体：上报的还是未知动作 edit');
  // 对照（变异）：改回「先 splice 再按下标回读」的旧写法——误发下一条的 id、回填下一条的原文
  const reread = actRig([{ id: 'a', text: '甲的话' }, { id: 'b', text: '乙的话' }],
    { src: swap(ACT_SRC, 'const it = arr[i];', 'let it = arr[i]; arr.splice(i, 1); it = arr[i] || it;') });
  reread.queueAct('edit', 0);
  assert.deepEqual(reread.st.posts.map((p) => p.id), ['b'], '变异体：误发下一条的 id');
  assert.equal(reread.st.input.value, '乙的话', '变异体：回填的也是下一条的原文');
});

// ---------------------------------------------------------------- 排序提交（sessions.js 的 queueReorder）

const REORD_SRC = cut(SESSIONS, 'function queueReorder(i, target) {', '\n  }');
function reordRig(items, opt = {}) {
  const st = { queues: { k1: items }, posts: [] };
  const queueReorder = run(opt.src || REORD_SRC, {
    _hgQueueKey: () => 'k1',
    queueOf: (k) => st.queues[k] || [],
    setQueue: (k, list) => { st.queues.k1 = list; },
    dropTo: MODEL.dropTo,
    apiPost: (url, body) => {
      st.posts.push(Object.assign({ url }, body));
      return Promise.resolve(opt.reply === 'fail' ? { ok: false } : { ok: true, j: { queue: opt.authority || [] } });
    },
    _HG: { sid: 's9' },
  }, 'return queueReorder;');
  return { st, queueReorder };
}

test('拖动排序提交：挪到落点、上报权威 id 序、按响应里的权威序重建这一桶', async () => {
  const A = { id: 'a', text: '甲' }, B = { id: 'b', text: '乙' }, C = { id: 'c', text: '丙' };
  const { st, queueReorder } = reordRig([A, B, C], { authority: ['c', 'b', 'a'] });
  queueReorder(0, 2);                       // 甲拖到「插在丙之前」
  assert.deepEqual(st.queues.k1.map((x) => x.id), ['b', 'a', 'c'], '本地先挪（乐观）');
  assert.deepEqual(st.posts[0], { url: '/api/harness/queue_act', sid: 's9', act: 'order', ids: ['b', 'a', 'c'] },
    '上报的是提交后的顺序');
  await tick();
  assert.deepEqual(st.queues.k1.map((x) => x.id), ['c', 'b', 'a'], '响应带权威序：按它重建（写响应即对账）');
  // 往前挪：目标在原位之前，不补位
  const up = reordRig([A, B, C], { reply: 'fail' });
  up.queueReorder(2, 0);
  assert.deepEqual(up.st.queues.k1.map((x) => x.id), ['c', 'a', 'b'], '丙拖到最前');
  // 失败的响应：本地顺序保持、不清桶（banner 归 apiPost 发）
  await tick();
  assert.deepEqual(up.st.queues.k1.map((x) => x.id), ['c', 'a', 'b']);
  // 对照（变异）两处
  const raw = reordRig([A, B, C], { src: swap(REORD_SRC, 'list.splice(dropTo(i, target, n), 0, it);', 'list.splice(target, 0, it);') });
  raw.queueReorder(0, 2);
  assert.deepEqual(raw.st.queues.k1.map((x) => x.id), ['b', 'c', 'a'], '变异体：落点没补「拿走被拖那条」的左移，多退一格');
  const blind = reordRig([A, B, C], { authority: ['c', 'b', 'a'],
    src: swap(REORD_SRC, 'setQueue(key, res.j.queue.map(id => byId[id]).filter(Boolean));', 'setQueue(key, list);') });
  blind.queueReorder(0, 2);
  await tick();
  assert.deepEqual(blind.st.queues.k1.map((x) => x.id), ['b', 'a', 'c'], '变异体：权威序没落地');
});

test('少于两条不动；没有 id 的条目只挪不上报；越界与空落点不动', async () => {
  const one = reordRig([{ id: 'a', text: '甲' }]);
  one.queueReorder(0, 1);
  assert.deepEqual([one.st.queues.k1.length, one.st.posts], [1, []], '只有一条：没得挪');
  const noId = reordRig([{ text: '甲' }, { text: '乙' }]);
  noId.queueReorder(0, 2);                    // 甲拖到末尾
  assert.deepEqual([noId.st.queues.k1.map((x) => x.text), noId.st.posts], [['乙', '甲'], []],
    '没有 id（POST 未回的乐观条目）：本地照挪，等服务端对齐，先不上报');
  const oob = reordRig([{ id: 'a' }, { id: 'b' }]);
  oob.queueReorder(9, 0);
  assert.deepEqual([oob.st.queues.k1.map((x) => x.id), oob.st.posts], [['a', 'b'], []], '下标越界：不动');
  const nul = reordRig([{ id: 'a' }, { id: 'b' }]);
  nul.queueReorder(0, null);
  assert.deepEqual([nul.st.queues.k1.map((x) => x.id), nul.st.posts], [['a', 'b'], []], '落点没了（没拖过中线就松手）：不动');
  // 对照（变异）两处：门卫拆了——一条也上报；没有 id 也上报
  const eager = reordRig([{ id: 'a', text: '甲' }],
    { src: swap(REORD_SRC, 'if (target == null || list.length < 2 || i >= list.length) return;', 'if (false) return;') });
  eager.queueReorder(0, 1);
  assert.deepEqual(eager.st.posts, [{ url: '/api/harness/queue_act', sid: 's9', act: 'order', ids: ['a'] }],
    '变异体：一条也上报');
  const blind = reordRig([{ text: '甲' }, { text: '乙' }], { src: swap(REORD_SRC, 'if (!ids.length) return;', '') });
  blind.queueReorder(0, 1);
  assert.deepEqual(blind.st.posts[0].ids, [], '变异体：空 id 序也发了');
});

// ---------------------------------------------------------------- 拖动（queue.jsx 的 useQueueDrag + core/drag.js）

// useQueueDrag 没有 JSX：从 queue.jsx 切出来，React 的三个钩子给最小替身，dragable 与 dropTarget 用真的——
// 真按「按下 → 帧回调里按条目矩形算落点 → 松手 / 取消」的时序驱动。
function dragRig(t, { i = 0, tops = [0, 20, 40], src = QUEUE_JSX } = {}) {
  const w = install();
  t.after(() => w.restore());
  const useQueueDrag = run(cut(src, 'function useQueueDrag(on, barRef, sigRef) {', '\n}'), {
    useState: (v0) => { let s = v0; return [() => s, (d) => { s = typeof d === 'function' ? d(s) : d; }]; },
    useRef: (v) => ({ current: v }),
    useCallback: (fn) => fn,
    dragable: DRAG.dragable,
    dropTarget: MODEL.dropTarget,
  }, 'return useQueueDrag;');
  const rects = tops.map((top) => ({ getBoundingClientRect: () => ({ top, height: 18 }) }));   // 中线在 9 / 29 / 49
  const barRef = { current: { querySelectorAll: (sel) => (sel === '.hg-q-item' ? rects : []) } };
  const sigRef = { current: '按下时的样子' };   // 拖动松手时比对的那一份：桶被改过就换成了别的
  const calls = [];
  const { bind } = useQueueDrag({ queueReorder: (a, b) => calls.push([a, b]) }, barRef, sigRef);
  const grip = new Target();
  grip.dataset = { i: String(i) };
  bind(grip);
  return {
    w, calls, sigRef,
    down: () => grip.fire('pointerdown', ev({ clientX: 100, clientY: 10, button: 0, pointerId: 3 })),
    move: (y) => w.doc.fire('pointermove', ev({ clientX: 100, clientY: y })),
    up: () => w.doc.fire('pointerup', ev({ clientX: 100, clientY: 50 })),
    esc: () => w.doc.fire('keydown', { key: 'Escape' }),
  };
}

test('拖动排序：拖过中线松手才提交，提交的是（下标, 落点）', (t) => {
  const d = dragRig(t, { i: 0 });
  d.down();
  assert.deepEqual(d.calls, [], '按下不提交');
  d.move(35);                                // 指针过了乙的中线（29）、还没到丙的（49）
  assert.deepEqual(d.calls, [], '拖动中不提交');
  d.w.flush();                               // 帧到：按条目矩形算出落点
  d.up();
  assert.deepEqual(d.calls, [[0, 2]], '松手才提交：甲插到丙之前');
  // 没拖过中线就松手（落点没算出来）：不提交
  const idle = dragRig(t, { i: 0 });
  idle.down();
  idle.up();
  assert.deepEqual(idle.calls, []);
  // 对照（变异）：落点不算条目矩形、按指针的原始坐标猜——提交的落点错到 0
  const guess = dragRig(t, { i: 0,
    src: swap(QUEUE_JSX, 'getBoundingClientRect()), e.clientY);', 'getBoundingClientRect()), 0);') });
  guess.down();
  guess.move(45);
  guess.w.flush();
  guess.up();
  assert.deepEqual(guess.calls, [[0, 0]], '变异体：落点按 0 算');
});

test('Esc / 窗口失焦算取消：不提交，随后到来的松手也不补一刀', (t) => {
  const d = dragRig(t, { i: 1 });
  d.down();
  d.move(45);
  d.w.flush();
  d.esc();
  d.up();
  assert.deepEqual(d.calls, [], 'Esc：不提交');
  const blur = dragRig(t, { i: 1 });
  blur.down();
  blur.move(45);
  blur.w.flush();
  blur.w.win.fire('blur');
  blur.up();
  assert.deepEqual(blur.calls, [], '失焦：不提交');
  // 对照（变异）：取消也算提交——Esc 把没拖成的顺序发了出去
  const bad = dragRig(t, { i: 1, src: swap(QUEUE_JSX, "reason === 'up'", "reason !== 'up'") });
  bad.down();
  bad.move(45);
  bad.w.flush();
  bad.esc();
  assert.deepEqual(bad.calls, [[1, 2]], '变异体：Esc 也提交');
});

test('位移没超过死区（手抖两像素）：松手不算拖、不提交', (t) => {
  const d = dragRig(t, { i: 0 });
  d.down();
  d.move(12);                                // dy = 2：不超过死区，连帧都不排、落点也不会算
  assert.equal(d.w.frames.size, 0);
  d.up();
  assert.deepEqual(d.calls, []);
  // 对照（变异）：提交的门卫拆掉——手抖也提交，发出去的落点是 null
  const bad = dragRig(t, { i: 0,
    src: swap(QUEUE_JSX, "if (d && moved && reason === 'up' && d.target != null && d.sig === sigRef.current)",
      "if (d && reason === 'up')") });
  bad.down();
  bad.move(12);
  bad.up();
  assert.deepEqual(bad.calls, [[0, null]], '变异体：手抖也提交');
});

test('拖到一半这一桶变了（服务端的帧删了或补了一条、条数复原内容换了也算）：松手不提交（记着的下标已经对不上）', (t) => {
  const d = dragRig(t, { i: 0 });
  d.down();
  d.move(45);
  d.w.flush();
  d.sigRef.current = '别的样子';              // 这一拍里别的入口改了这一桶
  d.up();
  assert.deepEqual(d.calls, [], '桶的样子对不上：不提交');
  // 对照（变异）：不看这一桶的样子
  const bad = dragRig(t, { i: 0, src: swap(QUEUE_JSX, 'd.sig === sigRef.current', 'd.sig !== sigRef.current') });
  bad.down();
  bad.move(45);
  bad.w.flush();
  bad.sigRef.current = '别的样子';
  bad.up();
  assert.deepEqual(bad.calls, [[0, 2]], '变异体：桶变了照样提交');
});

// ---------------------------------------------------------------- 接线（源码钉）

const gone = (src, names) => names.filter((n) => new RegExp('\\b' + n + '\\b').test(src));

test('接线：两个槽在骨架（page/frame.jsx）里、入口表三个入口都在；旧画法与它的寄存处零残留', () => {
  assert.ok(FRAME.includes('<div data-hg-queuebar><QueueBar store={store} on={on} /></div>'), '排队条的槽在骨架里');
  assert.ok(FRAME.includes('<div data-hg-jumpslot>{flowEl && !focusSub ? <JumpBtm flow={flowEl} on={on} /> : null}</div>'),
    '「回到最新」的槽也在（排队条与回底钮共用这一处接线；焦点在子代理详情时不挂——它滚的是主会话流）');
  assert.match(MAIN, /queueAct,\n\s+queueReorder,\n\s+queuePad: queuePadAfter,/, '入口表：动作、排序、量高三口交进去');
  assert.match(SESSIONS, /function _hgQueueKey\(\) \{ return queueKey\(_HG\.sid\); \}/, '_hgQueueKey 走 model.js 的 queueKey');
  // 旧画法零残留（setQueue 本身就是状态写入，组件订阅仓库自己会重画）
  assert.deepEqual(gone(SESSIONS, ['renderQueue', 'queuePump', 'qEndDrag']), [], 'sessions.js 不再有旧画法与它的收尾');
  assert.deepEqual(gone(STATE, ['queueEl', 'qDrag', '_hgJumpBtm', '_hgScrollBottom']), [],
    'state.js 不再有节点引用与拖动状态的旧寄存处');
  assert.deepEqual(gone(SESSIONS + '\nfunction renderQueue() { var qEndDrag; }', ['renderQueue', 'qEndDrag']),
    ['renderQueue', 'qEndDrag'], '自检：这个查法报得出残留');
  // 对照（变异）三处：钉住的写法改坏，钉必须报
  assert.doesNotMatch(swap(FRAME, '<div data-hg-queuebar><QueueBar store={store} on={on} /></div>', ''),
    /data-hg-queuebar/, 'queuebar 槽没了：钉没报');
  assert.doesNotMatch(swap(MAIN, 'queuePad: queuePadAfter,', 'queuePad: null,'),
    /queuePad: queuePadAfter/, '量高没交进去：钉没报');
  assert.doesNotMatch(swap(SESSIONS, 'function _hgQueueKey() { return queueKey(_HG.sid); }',
    "function _hgQueueKey() { return _HG.sid || ''; }"), /return queueKey\(_HG\.sid\)/, '分桶不走 queueKey：钉没报');
});
