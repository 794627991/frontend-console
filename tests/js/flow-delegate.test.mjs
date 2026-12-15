// 会话流的按钮与公共点击委托之间的契约（harness/main.js 的消息动作、回滚那一段 ↔ harness/flow/ 的 React 组件与
// ask-md.js 的附件片）：会话流画出来的复制 / 重新发送 / 编辑后重发 / 回滚 / 附件图片，是沿用旧委托认的类名与数据位
// 接上的——委托靠选择器找宿主消息，再读宿主上的数据位。两边任何一处改名都是静默失效（点了没反应）。另一头：
// 会话流自己的按钮不许带着旧委托认的类名，否则一下点击两处都动手。
//
// 做法：把 React 组件渲染成 HTML 串（helpers/flow-rig.mjs；附件片取的是 ask-md.js 里真的那一段），解析成能查能点的
// 节点（helpers/minidom.mjs，属性里的实体照浏览器的方式解回来），把 main.js 里委托的源码原样切出来放进另一个上下文
// 跑；它认的选择器与数据位都从源码里读、不手抄；周边（复制、发送、输入框）换成记录调用的假实现。
// 每条带变异对照。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { install } from './helpers/minidom.mjs';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';
import { projectRoot } from './helpers/load-web.mjs';
import { mutant } from './helpers/async-rig.mjs';

const ROOT = projectRoot;
const MAIN = fs.readFileSync(path.join(ROOT, 'web/js/harness/main.js'), 'utf8').replace(/\r\n/g, '\n');
const dom = install();
const fx = await flowRig();
const { world, draw, turnHtml, items, work } = fx;

// ---- 从 main.js 源码里读出委托认的东西（整行原样取，不手抄）----
const lineOf = (re) => { const m = MAIN.match(re); assert.ok(m, 'main.js 里找不到：' + re); return m[0]; };
const HOST_USER = lineOf(/^const _MSG_USER = .*$/m);
const HOST_ASST = lineOf(/^const _MSG_ASST = .*$/m);
const ASST_BODY = lineOf(/^const _asstBody = .*$/m);
/** 函数源码：从定义那行到结尾那几行（tail 给结尾的写法——流级委托的里面还嵌着别的函数，不能按第一个右花括号截）。 */
function funSrc(name, tail) {
  const at = MAIN.indexOf('  function ' + name + '(e) {');
  const end = MAIN.indexOf(tail, at);
  assert.ok(at >= 0 && end > at, 'main.js 里找不到函数 ' + name);
  return MAIN.slice(at, end + tail.length - 1);
}
const ACT = funSrc('_hgMsgAct', '\n  }\n');
const CLICK = funSrc('_hgFlowClick', '\n    _hgMsgAct(e);\n  }\n');
const RW_AT = MAIN.indexOf("    const btn = e.target.closest('[data-hg-rewind]');");
const RW_END = MAIN.indexOf('    btn.disabled = true;', RW_AT);
assert.ok(RW_AT >= 0 && RW_END > RW_AT, 'main.js 里找不到回滚那一段');
const REWIND_SRC = MAIN.slice(RW_AT, RW_END);

/** 委托里每一处「点的东西最近的一个什么」：选择器原样列出（逗号不拆）。 */
const CLOSESTS = [...new Set((CLICK + '\n' + ACT + '\n' + REWIND_SRC).match(/e\.target\.closest\('[^']+'\)/g) || [])]
  .map((s) => s.slice("e.target.closest('".length, -2));
assert.ok(CLOSESTS.includes('.h-ucopy') && CLOSESTS.includes('[data-hg-rewind]'),
  '委托的写法变了，这份契约要重新对：' + CLOSESTS.join(' '));

// 会话流有意沿用的那几个：类名或属性与旧委托同一个写法。正文渲染链自己加的（代码块复制钮、文档路径链接）
// 不在这里——它们用的是旧源码，两边本来就同一份
const BORROWED = ['.h-ucopy', '.h-resend', '.h-edit', '.h-acopy', '[data-hg-rewind]', '[data-img]'];

/** 一列节点里「自己就命中委托某个分支」的元素，连同命中的选择器。 */
function borrowedIn(col) {
  const out = [];
  const ones = [...new Set(CLOSESTS.flatMap((sel) => sel.split(',').map((s) => s.trim())))];
  const walk = (n) => {
    for (const c of n.childNodes || []) {
      if (c.nodeType !== 1) continue;
      for (const one of ones) if (c.closest(one) === c) out.push({ node: c, sel: one });
      walk(c);
    }
  };
  walk(col);
  return out;
}

// ---- 渲染出来的 HTML 串 → 节点 ----

// React 把属性里的引号写成 &quot;，浏览器解析时会解回来；极简解析器只解文本节点里的（它解不到「&#x27;」，这里补上）
const ATTR_ENT = /&(#x27|#39|quot|amp|lt|gt);/g;
const ENT = { '#x27': "'", '#39': "'", quot: '"', amp: '&', lt: '<', gt: '>' };
const TXT_ENT = /&#x27;/g;
/** 把一段 HTML 解析成一列节点（挂在一个盒子下）。 */
function parse(html) {
  const box = dom.document.createElement('div');
  box.innerHTML = html;
  const walk = (n) => {
    for (const k in n.attrs) n.attrs[k] = n.attrs[k].replace(ATTR_ENT, (m, name) => ENT[name]);
    for (const c of n.childNodes) {
      if (c.nodeType === 3) c.data = c.data.replace(TXT_ENT, "'");
      else walk(c);
    }
  };
  walk(box);
  return box;
}
const byClass = (box, cls) => [...box.children].find((b) => b.classList.contains(cls.slice(1)));
const flatOf = (unit) => unit.items.flatMap((it) => (it.type === 'work' ? it.items : [it]));

// ---- 投影行 ----

const T0 = 1790000000000;
let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const DONE = (t) => R(t, 'turn_header', T0, { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 3000 });
const SAY = (t, id, text) => R(t, 'assistant_text', T0 + 2000 + id, { text, model: 'm' });
const bash = (t, f) => R(t, 'tool_call', T0 + 300, Object.assign({ tool: 'Bash', status: 'success', input: { command: 'npm test' },
  output: 'ok', startedAt: T0 + 300, endedAt: T0 + 400, tid: 'call_bash' }, f));

/** 做完的一回合：用户带着一张图一个文件开口，一段过程、一句说明、一句结论。 */
function withAtts() {
  return [DONE('t1'), R('t1', 'user_input', T0 + 10, { text: '看看这张图\n第二行 **粗体**', files: ['D:/docs/b.pdf'], images: ['D:/docs/a.png'] }),
    R('t1', 'reasoning', T0 + 100, { text: '先想', durMs: 400 }), bash('t1'), SAY('t1', 1, '中间说明。'), SAY('t1', 2, '最终结论。')];
}
/** 各类节点都有的一列：带附件的超长用户气泡、过程段（思考、查阅组、命令）、子代理、待办、提问、正文、在跑的回合。 */
function rich() {
  const ask = { question: '要不要提交？', options: [] };
  return [R('t1', 'turn_header', T0, { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 4000 }),
    R('t1', 'user_input', T0 + 10, { text: '看看这张图' + '字'.repeat(300), files: ['D:/docs/b.pdf'], images: ['D:/docs/a.png'] }),
    R('t1', 'reasoning', T0 + 100, { text: '先想', durMs: 400 }),
    R('t1', 'tool_call', T0 + 200, { tool: 'Read', status: 'success', input: { file_path: 'a.c' }, output: '内容', startedAt: T0 + 200, endedAt: T0 + 300, tid: 'call_read' }),
    R('t1', 'tool_call', T0 + 250, { tool: 'Grep', status: 'success', input: { pattern: 'x' }, output: '', startedAt: T0 + 250, endedAt: T0 + 300, tid: 'call_grep' }),
    bash('t1'),
    R('t1', 'tool_call', T0 + 500, { tool: 'Task', status: 'success', tid: 'call_task', input: { subagent_type: 'reviewer', description: '复核' }, startedAt: T0 + 500, endedAt: T0 + 600 }),
    R('t1', 'tool_call', T0 + 700, { tool: 'TodoWrite', status: 'success', tid: 'call_todo', startedAt: T0 + 700, endedAt: T0 + 800,
      input: { todos: [{ content: '甲', status: 'completed' }, { content: '乙', status: 'in_progress' }] } }),
    R('t1', 'tool_call', T0 + 900, { tool: 'mcp__harness__ask_user', status: 'success', tid: 'call_ask', startedAt: T0 + 900, endedAt: T0 + 1000,
      input: { questions: [ask] }, output: '回答：要不要提交？ → 提交' }),
    SAY('t1', 1, '中间说明。'), SAY('t1', 2, '最终结论。'),
    R('t2', 'turn_header', T0 + 5000, { state: 'running', origin: 'renew', startedAt: T0 + 5000 }),
    R('t2', 'tool_call', T0 + 5100, { tool: 'Bash', status: 'running', input: { command: 'npm run build' }, startedAt: Date.now() - 5000, tid: 'call_run' })];
}
/** 能点开的都点开：「已工作」、过程段、思考、工具详情、查阅组、待办——里面画的按钮才在。 */
function openAll(w) {
  const one = (x) => {
    if (x.type === 'think') w.vm.mem.think.add(x.row.rowId);
    else if (x.type === 'tool') w.vm.mem.tools.set(x.row.rowId, true);
    else if (x.type === 'todo') w.vm.mem.todo.add(x.key);
    else if (x.type === 'group') w.vm.mem.groups.add(x.key);
  };
  for (const u of w.units()) {
    w.vm.mem.hist.set(u.key, true);
    for (const it of u.items) {
      if (it.type !== 'work') { one(it); continue; }
      w.vm.mem.open.set(it.key, true);
      for (const x of it.items) one(x);
    }
  }
}

// ---- 把委托的源码放进另一个上下文 ----

/** 宿主选择器那两行与消息动作那段原样注入（可以在注入前换掉——变异对照用），周边换成记录调用的假实现。 */
function delegate(flowEl, over) {
  const log = { copy: [], lightbox: [], resend: [], queue: [], banners: [], called: [] };
  const input = { value: '', style: {}, scrollHeight: 40, focus() {} };
  const HG = { busy: false, sid: 's1', sessions: [], atts: [] };
  const spy = (name) => (...a) => { log.called.push([name, a]); };
  const ctx = vm.createContext({
    console, Promise, JSON, Math, String, parseInt,
    setTimeout: () => 0,                                   // 「复制成功后把勾换回图标」不在测的范围里
    requestAnimationFrame: () => 0,
    document: { dispatchEvent: spy('dispatchEvent') },
    CustomEvent: function (type) { this.type = type; },
    _hgFlow: flowEl, _HG: HG, ICO16: { clipboard: '' },
    copyText: (t) => { log.copy.push(t); return Promise.resolve(true); },
    openLightbox: (src) => { log.lightbox.push(src); },
    showBanner: (msg) => { log.banners.push(msg); },
    sendRefusedByTeam: () => false,
    queuePush: (q) => { log.queue.push({ text: q.text, images: [...q.images], files: [...q.files] }); },
    dispatch: (text, images, files, again) => { log.resend.push({ text, images: [...images], files: [...files], again }); },
    _hgInput: input,
    renderOverlay: spy('renderOverlay'), teamOf: () => null, _hgScrollBottom: spy('scrollBottom'),
    _hgDocLinkOpen: spy('docLinkOpen'), _subReopen: spy('subReopen'), _subReplay: spy('subReplay'), _peerDesc: spy('peerDesc'),
    askPage: spy('askPage'), askPick: spy('askPick'), askSubmit: spy('askSubmit'),
  });
  const userLine = over && over.MSG_USER ? "const _MSG_USER = '" + over.MSG_USER + "';" : HOST_USER;
  const asstLine = over && over.MSG_ASST ? "const _MSG_ASST = '" + over.MSG_ASST + "';" : HOST_ASST;
  vm.runInContext([userLine, asstLine, ASST_BODY, over && over.ACT ? over.ACT : ACT, CLICK,
    'async function rewindOf(e) {\n' + REWIND_SRC + '\n  return [host, anchor];\n}',
    'this.act = _hgMsgAct; this.click = _hgFlowClick; this.rewind = rewindOf;'].join('\n'), ctx);
  const ev = (n) => ({ target: n, stopPropagation() {}, preventDefault() {} });
  return {
    log, input, HG,
    act: (n) => ctx.act(ev(n)),
    click: (n) => ctx.click(ev(n)),
    // 回滚：走到锚点给 [宿主, 锚点]，半路拦下的给 null
    rewind: async (n) => { const r = await ctx.rewind(ev(n)); return r ? [r[0], r[1]] : null; },
  };
}
const tick = () => new Promise((r) => setImmediate(r));

test('用户消息上的复制 / 重新发送 / 编辑后重发、附件图片：委托从会话流的气泡上找得到宿主，读到的原文与附件是对的', async (t) => {
  watchErrors(t);
  const w = world(withAtts());
  const box = parse(turnHtml(w));
  const user = box.querySelector('.fl-user');
  const acts = user.querySelector(':scope > .fl-acts');
  const text = '看看这张图\n第二行 **粗体**';
  const atts = { images: ['D:/docs/a.png'], files: ['D:/docs/b.pdf'] };
  const a = delegate(box);
  a.act(byClass(acts, '.h-ucopy'));
  await tick();
  assert.deepEqual([a.log.copy, byClass(acts, '.h-ucopy').textContent], [[text], '✓'], '复制：拿到的是发送原文（不是渲染后的文字），成功后打勾');
  a.act(byClass(acts, '.h-resend'));
  assert.deepEqual(a.log.resend, [Object.assign({ text, again: true }, atts)], '重发：文本、图片、文件原样再走一遍发送');
  a.HG.busy = true;
  a.act(byClass(acts, '.h-resend'));
  assert.deepEqual(a.log.queue, [Object.assign({ text }, atts)], '正忙着：进排队');
  a.act(byClass(acts, '.h-edit'));
  assert.deepEqual([a.input.value, [...a.HG.atts].map((x) => [x.path, x.isImg])],
    [text, [['D:/docs/a.png', true], ['D:/docs/b.pdf', false]]], '编辑：原文填回输入框，附件挂回（图是图、文件是文件）');
  const chips = [...user.querySelector(':scope > .fl-atts').children];
  // 图片片是缩略图卡片：版面里没有文件名文字（文件名只在 title 上），文件片仍是「图标 文件名」的 pill
  assert.deepEqual([chips.map((c) => c.classList.contains('hg-att-pic')),
    chips.map((c) => [c.hasAttribute('data-img'), c.querySelector('.hg-att-thumb') !== null])],
    [[true, false], [[true, true], [false, false]]],
    '图片片是带缩略图的卡片（点开看大图），文件片不带');
  a.act(chips[0]);
  assert.deepEqual(a.log.lightbox, ['/api/harness/file?path=D%3A%2Fdocs%2Fa.png'], '点图片片：把它的地址交给大图预览');
  a.act(chips[1]);
  assert.equal(a.log.lightbox.length, 1, '文件片不开大图');
  // 对照：宿主选择器不再认会话流的用户气泡——复制拿到的是空的、重发发出去一句空话、附件全丢
  const userHosts = HOST_USER.match(/'([^']+)'/)[1];
  const dropped = userHosts.replace(/,\s*\.fl-user/, '');
  assert.notEqual(dropped, userHosts, '对照没命中：用户消息的宿主选择器里没有会话流那一项');
  const lost = delegate(box, { MSG_USER: dropped });
  lost.act(byClass(acts, '.h-ucopy'));
  await tick();
  lost.act(byClass(acts, '.h-resend'));
  assert.deepEqual([lost.log.copy, lost.log.resend], [[], [{ text: '', images: [], files: [], again: true }]],
    '变异体：找不到宿主，复制没有文字可复制（不动）、重发读不到原文与附件');
  // 对照：气泡不带发送原文——复制退化成拿渲染后的文字，重发把一句空话发出去
  const bad = await mutantOf('harness/flow/items.js', '"data-rtext": text,', '"data-rtext": "",');
  const bare = parse(draw(w.ctx, bad.UserBubble, { row: w.units()[0].user }));
  const b = delegate(bare);
  b.act(byClass(bare.querySelector('.fl-user').querySelector(':scope > .fl-acts'), '.h-resend'));
  assert.deepEqual(b.log.resend, [{ text: '', images: ['D:/docs/a.png'], files: ['D:/docs/b.pdf'], again: true }], '对照自己失效了：原文还在');
});

test('只发了图片的消息：点复制不动——剪贴板不清空，按钮不亮勾', async (t) => {
  watchErrors(t);
  const rows = [DONE('t1'), R('t1', 'user_input', T0 + 10, { text: '', images: ['D:/docs/a.png'] })];
  const box = parse(turnHtml(world(rows)));
  const user = box.querySelector('.fl-user');
  const copyBtn = byClass(user.querySelector(':scope > .fl-acts'), '.h-ucopy');
  assert.deepEqual([user.querySelector('.fl-bubble') === null, user.textContent.trim()], [true, ''],
    '前提：这一行没有气泡、也没有文字（图片片上只有缩略图，文件名在 title 上）');
  const a = delegate(box);
  a.act(copyBtn);
  await tick();
  assert.deepEqual([a.log.copy.length, copyBtn.textContent === '✓'], [0, false], '没有文字可复制：不调剪贴板、不亮勾');
  // 对照：判空拿掉，空串进了剪贴板、按钮亮了勾
  const bad = delegate(box, { ACT: mutant(ACT, '      if (!ut) return;\n', '') });
  bad.act(copyBtn);
  await tick();
  assert.deepEqual([bad.log.copy, copyBtn.textContent], [[''], '✓'], '变异体：复制了空串');
});

test('回复上的复制与回滚：委托从会话流的正文行上找到宿主；回滚只认带资格的结论，拿到的锚点是结论的前 60 字', async (t) => {
  watchErrors(t);
  const w = world(withAtts());
  w.vm.mem.hist.set(w.units()[0].key, true);      // 中间说明收在「已工作」里：点开它才在页面上
  const u = w.units()[0];
  const box = parse(turnHtml(w));
  const [middle, last] = box.querySelectorAll('.fl-text');
  const acts = last.querySelector(':scope > .fl-acts');
  assert.deepEqual([middle.querySelector(':scope > .fl-acts'), acts.querySelectorAll('button').length],
    [null, 3], '中间说明没有操作栏；结论有三颗按钮');
  const copy = byClass(acts, '.h-acopy');
  const a = delegate(box);
  a.act(copy);
  await tick();
  assert.deepEqual([a.log.copy, copy.textContent], [['最终结论。'], '✓'], '复制：拿到的是渲染后的文字');
  const rewindBtn = acts.querySelector('[data-hg-rewind]');
  assert.deepEqual(await a.rewind(rewindBtn), [last, '最终结论。'], '回滚：宿主是结论那一行，锚点是它的开头');
  const busy = delegate(box);
  busy.HG.busy = true;
  assert.deepEqual([await busy.rewind(rewindBtn), busy.log.banners], [null, ['AI 正在回复，结束后再回滚']], '正忙着：拦下并说明');
  // 中间说明没有回滚资格：往它里面塞一颗回滚按钮也回滚不了，也不多说什么
  const stray = middle.appendChild(rewindBtn.cloneNode(true));
  assert.deepEqual([await a.rewind(stray), a.log.banners], [null, []], '宿主没有 can-rewind：不动');
  // 对照：结论行不带资格（点了不动）/ 不写锚点（被拦下并提示）
  const lastItem = u.items[u.items.length - 1];
  const NoRight = await mutantOf('harness/flow/items.js', 'className: rewind ? "fl-row fl-text can-rewind" : "fl-row fl-text",', 'className: "fl-row fl-text",');
  const NoAnchor = await mutantOf('harness/flow/items.js', '"data-rwa": rewind ? txt(row.text).trim().slice(0, REWIND_ANCHOR) : void 0,', '"data-rwa": void 0,');
  const probe = async (mod) => {
    const n = parse(draw(w.ctx, mod.TextRow, { item: lastItem, unit: u, isLast: true })).querySelector('.fl-text');
    const r = delegate(n);
    const hit = await r.rewind(n.querySelector('[data-hg-rewind]'));
    return [hit ? [hit[0] === n, hit[1]] : null, r.log.banners];
  };
  assert.deepEqual(await Promise.all([probe(items), probe(NoRight), probe(NoAnchor)]),
    [[[true, '最终结论。'], []], [null, []], [null, ['这条消息没有回滚锚点']]],
    '正版走到锚点；没有资格的不动；没有锚点的被拦下');
  // 锚点是结论的前 60 字
  w.store.snap.rows = w.store.snap.rows.map((row) => (row.kind === 'assistant_text' && row.rowId === lastItem.row.rowId
    ? Object.assign({}, row, { text: '长'.repeat(80) + '。' }) : row));
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  const long = parse(turnHtml(w, (x) => x === w.units()[0])).querySelectorAll('.fl-text')[1];
  assert.deepEqual(await delegate(long).rewind(long.querySelector('[data-hg-rewind]')), [long, '长'.repeat(60)], '锚点截到 60 字');
  // 对照：回复的宿主选择器不再认会话流的正文行——复制什么都不做
  const asstHosts = HOST_ASST.match(/'([^']+)'/)[1];
  const dropped = asstHosts.replace(/,\s*\.fl-text/, '');
  assert.notEqual(dropped, asstHosts, '对照没命中：回复的宿主选择器里没有会话流那一项');
  const lost = delegate(box, { MSG_ASST: dropped });
  lost.act(copy);
  await tick();
  assert.deepEqual(lost.log.copy, [], '变异体：找不到宿主，没有可复制的正文');
});

test('右键回复引用：右键用户气泡或 AI 正文行给得出「引用谁、引什么」——用户取发送原文、AI 取正文；右键工具行、思考行、待办、子代理、空白什么都不给', (t) => {
  watchErrors(t);
  const w = world(rich());
  openAll(w);
  const box = parse(w.units().map((u) => turnHtml(w, (x) => x === u)).join(''));
  const qa = MAIN.indexOf('  function _hgQuoteOf(node) {');
  assert.ok(qa >= 0, 'main.js 里找不到函数 _hgQuoteOf');
  const QUOTE = MAIN.slice(qa, MAIN.indexOf('\n  }\n', qa) + '\n  }'.length);
  const rig = (over) => {
    const ctx = vm.createContext({ console });
    const userLine = over && over.MSG_USER ? "const _MSG_USER = '" + over.MSG_USER + "';" : HOST_USER;
    const asstLine = over && over.MSG_ASST ? "const _MSG_ASST = '" + over.MSG_ASST + "';" : HOST_ASST;
    vm.runInContext([userLine, asstLine, ASST_BODY, QUOTE, 'this.quoteOf = _hgQuoteOf;'].join('\n'), ctx);
    return (n) => { const q = ctx.quoteOf(n); return q && { who: q.who, text: q.text }; };
  };
  const of = rig();
  const user = box.querySelector('.fl-user');
  const text = '看看这张图' + '字'.repeat(300);
  assert.deepEqual(of(user), { who: '我', text }, '用户气泡：引用的是发送原文（不是折叠后的样子）');
  assert.deepEqual(of(user.querySelector('.fl-bubble')), { who: '我', text }, '右键点在气泡里也算这一行');
  const mdOf = [...box.querySelectorAll('.fl-text')].map((n) => n.querySelector('.fl-md'));
  const says = mdOf.map(of);
  assert.deepEqual(says, [{ who: 'AI', text: '中间说明。' }, { who: 'AI', text: '最终结论。' }], 'AI 正文：引的是渲染出来的文字');
  for (const sel of ['[data-fl-tool]', '[data-fl-think]', '.fl-todoitem', '.fl-arow'])
    assert.equal(of(box.querySelector(sel)), null, '右键 ' + sel + ' 不给引用');
  assert.equal(of(box), null, '右键空白不给');
  // 对照：认宿主的两行不再理会话流的类名——右键哪一行都给不出引用
  const lost = rig({ MSG_USER: '.h-msg.user', MSG_ASST: '.h-msg.asst' });
  assert.deepEqual([lost(user), lost(mdOf[0])], [null, null], '变异体：右键用户气泡、AI 正文都没反应');
});

test('会话流自己的按钮不带旧委托认的类名：整列里能被公共委托接住的只有有意沿用的那几个；点「已工作」的头、段头、工具行、待办行，公共委托一处都不动手', async (t) => {
  watchErrors(t);
  const w = world(rich());
  openAll(w);
  const box = parse(w.units().map((u) => turnHtml(w, (x) => x === u)).join(''));
  const found = borrowedIn(box);
  assert.deepEqual([...new Set(found.map((h) => h.sel))].sort(), BORROWED.slice().sort(),
    '每一类节点都在的这一列里：能被接住的恰好是有意沿用的六个');
  // 回滚按钮没有类名（委托只认它的标记）
  assert.deepEqual([...new Set(found.map((h) => h.sel + ' @ ' + h.node.className.split(' ')[0]))].sort(),
    ['.h-acopy @ h-acopy', '.h-edit @ h-edit', '.h-resend @ h-resend', '.h-ucopy @ h-ucopy', '[data-hg-rewind] @ ',
      '[data-img] @ hg-att-mini'].sort(), '对照没跑偏：六个都真的找到了节点');
  // 会话流自己处理的那些：公共委托一路走到末尾也不动手
  const a = delegate(box);
  const targets = [];
  for (const sel of ['[data-fl-histhead]', '[data-fl-seg]', '[data-fl-group]', '[data-fl-tool]', '[data-fl-fold]', '[data-fl-todo]', '[data-fl-think]', '[data-fl-collapse]']) {
    for (const n of box.querySelectorAll(sel)) targets.push([sel, n]);
  }
  assert.equal(targets.length >= 8, true, '前提：这些按钮都在（' + targets.length + ' 个）');
  assert.deepEqual([...new Set(targets.map((x) => x[0]))].length, 8, '八种自己处理的按钮都画了出来');
  for (const [, n] of targets) a.click(n);
  assert.deepEqual(a.log.called, [], '公共委托一处都没动');
  // 对照：会话流借用了一个旧类名——工具行的头上顶着旧委托认的类名，一下点击公共委托也动手
  const bad = await mutantOf('harness/flow/work.js', 'className: "fl-trow", "data-fl-tool": item.key,', 'className: "fl-trow h-acopy", "data-fl-tool": item.key,');
  const u = w.units()[0];
  const one = parse(draw(w.ctx, bad.ToolRow, { item: flatOf(u).find((x) => x.type === 'tool'), unit: u }));
  assert.deepEqual(borrowedIn(one).map((h) => h.sel), ['.h-acopy'], '对照自己失效了：多出的旧类名没被认出来');
});
