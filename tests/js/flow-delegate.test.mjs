// 会话流的按钮与宿主之间的契约（harness/flow/items.jsx 的按钮事件 ↔ harness/main.js 的 flowAct）：
// 会话流画出来的复制 / 重新发送 / 编辑后重发 / 回滚 / 附件图片 / 正文链接与代码块复制 / 右键引用，
// 由组件直接调 hooks 上的入口（原来的流级点击委托 _hgFlowClick / _hgMsgAct 与 _hgFlow 上的右键菜单监听已退役）——
// 两边任何一处名字对不上都是静默失效（点了没反应）。
//
// 做法：React 组件渲染成 HTML 串（helpers/flow-rig.mjs）量按钮、类名、数据位；正文点击（items.js 的 mdClick）与
// 宿主（main.js 的 flowAct）从源码切出来真跑（替身记调用）；_hgQuoteOf 在原地真跑；两组名字双向对账。
// 每条带变异对照。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { install } from './helpers/minidom.mjs';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';
import { loadSource, projectRoot } from './helpers/load-web.mjs';
import { mutant } from './helpers/async-rig.mjs';

const ROOT = projectRoot;
const read = (rel) => fs.readFileSync(path.join(ROOT, 'web/js', rel), 'utf8').replace(/\r\n/g, '\n');
const MAIN = read('harness/main.js');
const ITEMS_JSX = read('harness/flow/items.jsx');
const dom = install();
const fx = await flowRig();
const { world, draw, turnHtml, items } = fx;

// ---- 宿主入口（main.js 的 flowAct）与正文点击（items.js 的 mdClick）从源码切出来 ----
const A0 = MAIN.indexOf('  const flowAct = {');
const A1 = MAIN.indexOf('\n  };\n', A0);
assert.ok(A0 >= 0 && A1 > A0, 'main.js 里找不到 flowAct');
const FLOW_ACT = MAIN.slice(A0, A1 + '\n  };'.length);

/** flowAct 的场地：复制 / 发送 / 输入框 / 弹层 / 界面状态仓库全给替身。 */
function actRig(opt = {}) {
  const log = { copy: [], lightbox: [], resend: [], queue: [], banners: [], doc: [], switched: [], overlays: [],
    toBottom: 0, inputFocus: 0, realigned: 0 };
  const timers = [];
  const input = { value: '', style: {}, scrollHeight: 80, focus() { log.inputFocus++; } };
  const HG = { busy: false, sid: 's1', sessions: [], atts: [],
    v4Cur: { sid: 's1', store: { _closed: false, realign() { log.realigned++; } } } };
  const ui = { state: {}, set(patch) { Object.assign(this.state, patch); } };
  const r = { log, input, HG, ui, timers, copyOk: true, refused: false, quote: null,
    reply: { ok: true, msg: '已回滚' }, fetchCalls: [] };
  const api = new Function(
    'copyText', 'ICO16', 'sendRefusedByTeam', '_HG', 'queuePush', 'dispatch', 'nodes', 'renderOverlay', 'teamOf',
    'showBanner', 'fetch', '_hgDocLinkOpen', 'openLightbox', '_hgQuoteOf', '_UI', 'switchTo', 'timeout', 'toBottom',
    (opt.src || FLOW_ACT) + '\nreturn flowAct;')(
    (t) => { log.copy.push(t); return Promise.resolve(r.copyOk); },
    { clipboard: '<ico:clip>' }, () => r.refused, HG,
    (q) => log.queue.push({ text: q.text, images: [...q.images], files: [...q.files] }),
    (text, images, files, again) => log.resend.push({ text, images: [...images], files: [...files], again }),
    { input }, (v, team) => log.overlays.push([v, team]), () => 'TEAM',
    (msg) => { log.banners.push(msg); },
    (url, o) => { r.fetchCalls.push([url, o]);
      return Promise.resolve({ json: () => Promise.resolve(typeof r.reply === 'function' ? r.reply() : r.reply) }); },
    (el) => log.doc.push(el), (u) => log.lightbox.push(u), (node) => (r.quote ? r.quote(node) : null), ui,
    (sid) => log.switched.push(sid), (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    () => { log.toBottom++; });
  return Object.assign(r, { api });
}
const tick = () => new Promise((res) => setImmediate(res));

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
/** 节点在不在：找得到是 true（find 找不到返回 undefined——不许拿 !== null 判）。 */
const hasClass = (box, cls) => byClass(box, cls) !== undefined;
/** 桩版组件画出来的对象树里按 title 找按钮（死类名退役后按可见的 title 认）。 */
const btnByTitle = (tree, tt) => findIn(tree, (n) => n.type === 'button' && n.props.title === tt)[0];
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

// ---- 组件画出来的按钮与数据位 ----

test('用户气泡与结论的按钮、数据位：组件画了复制 / 重发 / 编辑与复制 / 回滚 / 折叠；data-rtext 是发送原文，回滚按钮带被点回复的时刻', async (t) => {
  watchErrors(t);
  // 后面还有一个回合：回滚按钮只给还有下文的回复
  const w = world(withAtts().concat([DONE('t2'), SAY('t2', 3, '后续')]));
  const box = parse(turnHtml(w));
  const user = box.querySelector('.fl-user');
  const acts = user.querySelector(':scope > .fl-acts');
  assert.deepEqual(['复制', '重新发送', '编辑后重发'].map((tt) => acts.querySelector('button[title="' + tt + '"]') !== null),
    [true, true, true], '用户气泡的三颗按钮（按 title 认）');
  assert.equal(user.getAttribute('data-rtext'), '看看这张图\n第二行 **粗体**', '气泡带着发送原文（不是渲染后的样子）');
  const chips = [...user.querySelector(':scope > .fl-atts').children];
  // 图片片是缩略图卡片：版面里没有文件名文字（文件名只在 title 上），文件片仍是「图标 文件名」的 pill
  assert.deepEqual([chips.map((c) => c.classList.contains('hg-att-pic')),
    chips.map((c) => [c.hasAttribute('data-img'), c.querySelector('.hg-att-thumb') !== null])],
    [[true, false], [[true, true], [false, false]]],
    '图片片是带缩略图的卡片（点开看大图），文件片不带');
  // 结论行：点开「已工作」之后中间说明与结论才都在
  w.vm.mem.hist.set(w.units()[0].key, true);
  const box2 = parse(turnHtml(w));
  const [middle, last] = box2.querySelectorAll('.fl-text');
  assert.equal(middle.querySelector(':scope > .fl-acts'), null, '中间说明没有操作栏');
  const acts2 = last.querySelector(':scope > .fl-acts');
  assert.deepEqual([hasClass(acts2, '.h-acopy'), acts2.querySelector('[data-hg-rewind]') !== null,
    acts2.querySelector('[data-fl-collapse]') !== null], [true, true, true], '结论上有复制、回滚、折叠过程');
  assert.equal(last.hasAttribute('data-rwa'), false, '锚点不再挂在 DOM 上（点按钮时直接交进 msgRewind）');

  // 只发了图片的消息：不画空气泡，操作栏照旧可用
  const imgOnly = parse(turnHtml(world([DONE('t1'), R('t1', 'user_input', T0 + 10, { text: '', images: ['D:/docs/a.png'] })])));
  const u2 = imgOnly.querySelector('.fl-user');
  assert.deepEqual([u2.classList.contains('no-bubble'), u2.querySelector('.fl-bubble') === null, u2.textContent.trim(),
    ['复制', '重新发送', '编辑后重发'].map((tt) => u2.querySelector('button[title="' + tt + '"]') !== null),
    u2.getAttribute('data-rtext')],
    [true, true, '', [true, true, true], ''], '没有文字：不画气泡，三颗按钮仍在（按 title 认）');
  // 自检：按类名认的那套已退役（h-ucopy 删了），拿类名判会全假——所以这里按 title 找
  assert.equal(hasClass(u2.querySelector(':scope > .fl-acts'), '.h-ucopy'), false, '旧类名不在了（死类名已退役）');
  // 锚点是结论的前 60 字（用桩版组件点按钮：SSR 出来的节点没有事件处理器）
  const longRows = withAtts().concat([DONE('t2'), SAY('t2', 3, '后续')]).map((row) => (row.kind === 'assistant_text' && row.text === '最终结论。'
    ? Object.assign({}, row, { text: '长'.repeat(80) + '。' }) : row));
  const lw = world(longRows);
  const lu = lw.units()[0];
  const lmod = await itemsStub();
  const lc = compCtx();
  lc.ctx.model.get = () => ({ units: [lu, { key: 't2', loose: false }] });
  const lt = lmod.TextRow({ item: lu.final, unit: lu, isLast: true });
  const lbtn = findIn(lt, (n) => n.type === 'button' && n.props['data-hg-rewind'] !== undefined)[0];
  assert.ok(lbtn, '结论带回滚按钮');
  lbtn.props.onClick({ currentTarget: { tag: 'rw' } });
  assert.deepEqual(lc.log.at(-1), ['msgRewind', { tag: 'rw' }, '长'.repeat(60), T0 + 2002], '回滚交前 60 字与被点回复的时刻');
  // 对照（变异）：气泡不带发送原文
  const bad = await mutantOf('harness/flow/items.js', '"data-rtext": text,', '"data-rtext": "",');
  const bare = parse(draw(w.ctx, bad.UserBubble, { row: w.units()[0].user }));
  assert.equal(bare.querySelector('.fl-user').getAttribute('data-rtext'), '', '变异体：原文还在，这个查法报不出');
  // 对照（变异）：回滚按钮不交时刻
  const noTs = await itemsStub(['onClick: (e) => call(hooks, "msgRewind", e.currentTarget, rwa, (row.at || 0) + (Number(row.durMs) || 0)),',
    'onClick: (e) => call(hooks, "msgRewind", e.currentTarget, rwa),']);
  const nc = compCtx();
  nc.ctx.model.get = () => ({ units: [lu, { key: 't2', loose: false }] });
  const nt = noTs.TextRow({ item: lu.final, unit: lu, isLast: true });
  findIn(nt, (n) => n.type === 'button' && n.props['data-hg-rewind'] !== undefined)[0].props.onClick({ currentTarget: { tag: 'rw' } });
  assert.deepEqual(nc.log.at(-1), ['msgRewind', { tag: 'rw' }, '长'.repeat(60)], '变异体：没把时刻交出去');
});

// ---- 宿主入口真跑（flowAct） ----

test('用户气泡：宿主入口真跑——复制发送原文（空串不动、失败不亮勾）、重发带附件（忙时排队、被拒不动）、编辑回填输入框与附件', async () => {
  const r = actRig();
  const row = { text: '看看这张图\n第二行 **粗体**', images: ['D:/docs/a.png'], files: ['D:/docs/b.pdf'] };
  // 复制：去掉首尾空白再进剪贴板；成功后按钮亮 ✓，定时器到了换回图标
  const btn = { textContent: '', innerHTML: '' };
  r.api.msgCopy(btn, '  ' + row.text + '\n');
  await tick();
  assert.deepEqual([r.log.copy, btn.textContent, r.timers.map((x) => x.ms)], [[row.text], '✓', [900]]);
  r.timers[0].fn();
  assert.equal(btn.innerHTML, '<ico:clip>', '过 900ms 把图标换回来');
  // 只有空白：不进剪贴板、不动按钮
  const blank = { textContent: '原样', innerHTML: '' };
  r.api.msgCopy(blank, '   ');
  await tick();
  assert.deepEqual([r.log.copy.length, blank.textContent], [1, '原样'], '没有文字可复制：不调剪贴板、不亮勾');
  // 复制失败不亮勾
  r.copyOk = false;
  const badBtn = { textContent: '^', innerHTML: '' };
  r.api.msgCopy(badBtn, '失败');
  await tick();
  assert.equal(badBtn.textContent, '^', '剪贴板没写成：按钮不亮勾');
  r.copyOk = true;
  // 重发：闲时 dispatch(text, images, files, true)
  r.api.msgResend(row);
  assert.deepEqual(r.log.resend, [{ text: row.text, images: row.images, files: row.files, again: true }]);
  // 忙时进排队
  r.HG.busy = true;
  r.api.msgResend(row);
  assert.deepEqual(r.log.queue, [{ text: row.text, images: row.images, files: row.files }], '正忙着：进排队');
  r.HG.busy = false;
  // 成员会话被拒：什么都不做
  r.refused = true;
  r.api.msgResend(row);
  assert.deepEqual([r.log.resend.length, r.log.queue.length], [1, 1], '被拒答：不发也不排');
  r.refused = false;
  // 编辑：原文进输入框、按内容调高、附件挂回（图是图、文件是文件）、重画高亮层、聚焦、回底
  r.api.msgEdit(row);
  assert.deepEqual([r.input.value, [...r.HG.atts].map((x) => [x.path, x.isImg])],
    [row.text, [['D:/docs/a.png', true], ['D:/docs/b.pdf', false]]], '编辑：原文填回输入框，附件挂回');
  assert.deepEqual([r.input.style.height, r.log.overlays, r.log.inputFocus, r.log.toBottom],
    ['80px', [[row.text, 'TEAM']], 1, 1], '按内容调高、重画高亮层、聚焦、回底各一次');
  // 对照（变异）：复制不 trim——前后带空白的文本原样进了剪贴板
  const rawCopy = actRig({ src: mutant(FLOW_ACT, "const t = String(text || '').trim();", "const t = String(text || '');") });
  rawCopy.api.msgCopy({ textContent: '', innerHTML: '' }, '   ');
  await tick();
  assert.deepEqual(rawCopy.log.copy, ['   '], '变异体：不 trim 时空串也进了剪贴板');
  // 对照（变异）：编辑把图与文件顺序颠倒
  const swapped = actRig({ src: mutant(FLOW_ACT, 'images.map((p) => named(p, true)).concat(files.map((p) => named(p, false)))',
    'files.map((p) => named(p, false)).concat(images.map((p) => named(p, true)))') });
  swapped.api.msgEdit(row);
  assert.deepEqual(swapped.HG.atts.map((x) => x.isImg), [false, true], '变异体：附件顺序反了');
});

test('回滚：忙 / 无会话 / 无锚点各自拦下并提示；成功发 POST 并强制重对齐；失败如实提示且按钮复位', async () => {
  const r = actRig();
  const btn = { disabled: false };
  r.HG.busy = true;
  await r.api.msgRewind(btn, '锚点');
  assert.deepEqual([r.log.banners, r.fetchCalls.length], [['AI 正在回复，结束后再回滚'], 0], '正忙着：拦下并说明');
  r.HG.busy = false; r.HG.sid = '';
  await r.api.msgRewind(btn, '锚点');
  assert.deepEqual([r.log.banners.at(-1), r.fetchCalls.length], ['当前没有活动会话', 0]);
  r.HG.sid = 's1';
  await r.api.msgRewind(btn, '');
  assert.deepEqual([r.log.banners.at(-1), r.fetchCalls.length], ['这条消息没有回滚锚点', 0]);
  // 成功：POST 体带 sid 与锚点；提示后端的话；强制重对齐；按钮复位
  await r.api.msgRewind(btn, '最终结论。');
  assert.deepEqual(r.fetchCalls, [['/api/harness/rewind', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sid: 's1', anchor: '最终结论。' }) }]]);
  assert.deepEqual([r.log.banners.at(-1), r.log.realigned, btn.disabled], ['已回滚', 1, false]);
  // 带被点回复的时刻：一起发给后端（同前缀的重复回复就近匹配）
  await r.api.msgRewind(btn, '最终结论。', 1790000002000);
  assert.equal(r.fetchCalls.at(-1)[1].body, JSON.stringify({ sid: 's1', anchor: '最终结论。', anchor_ts: 1790000002000 }));
  // 失败：如实提示；不重对齐；按钮复位（失败之后还能再点）
  r.reply = { ok: false, err: '记录对不上' };
  const before = r.log.realigned;
  await r.api.msgRewind(btn, '锚点');
  assert.deepEqual([r.log.banners.at(-1), r.log.realigned, btn.disabled], ['回滚失败：记录对不上', before, false], '失败也复位按钮、不重对齐');
  // 失败后能再点一次：把 reply 改回成功，再调一次拿成功结果
  r.reply = { ok: true, msg: '已回滚' };
  await r.api.msgRewind(btn, '锚点');
  assert.deepEqual([r.log.banners.at(-1), btn.disabled], ['已回滚', false]);
  // 网络异常：如实提示，按钮复位
  r.reply = () => { throw new Error('断网了'); };
  await r.api.msgRewind(btn, '锚点');
  assert.deepEqual([r.log.banners.at(-1), btn.disabled], ['回滚失败：Error: 断网了', false]);
  r.reply = { ok: true, msg: '已回滚' };
  // 对照（变异）：不重对齐——后端换代了，界面还钉在旧时间线上
  const stale = actRig({ src: mutant(FLOW_ACT, 'if (_c && _c.sid === _HG.sid && !_c.store._closed) _c.store.realign();', '') });
  await stale.api.msgRewind(btn, '锚点');
  assert.equal(stale.log.realigned, 0, '变异体：没重对齐');
});

test('正文复制、文档路径链接、附件大图、右键引用菜单、团队成员直达：宿主入口真跑', async () => {
  const r = actRig();
  // 代码块复制：原样进剪贴板，按钮亮 ✓，定时器到了换回原字
  const cp = { textContent: '⧉', innerHTML: '' };
  r.api.copyCode(cp, 'const a = 1;');
  await tick();
  assert.deepEqual([r.log.copy, cp.textContent, r.timers.at(-1).ms], [['const a = 1;'], '✓', 1500]);
  r.timers.at(-1).fn();
  assert.equal(cp.textContent, '⧉', '过 1500ms 把原字换回来');
  // 文档路径链接转给查路径的入口
  const el = { getAttribute() { return null; } };
  r.api.openDocLink(el);
  assert.deepEqual(r.log.doc, [el]);
  // 附件大图：有地址才开
  r.api.openImg('/api/harness/file?path=D%3A%2Fdocs%2Fa.png');
  r.api.openImg('');
  assert.deepEqual(r.log.lightbox, ['/api/harness/file?path=D%3A%2Fdocs%2Fa.png']);
  // 右键引用：命中了才拦默认菜单，并把谁、引什么、鼠标位置写进界面状态
  r.quote = () => ({ who: '我', text: '原文' });
  const e = { target: {}, clientX: 12, clientY: 34, prevented: 0, preventDefault() { this.prevented++; } };
  r.api.quoteMenu(e);
  assert.deepEqual([r.ui.state.ctxMenu, e.prevented], [{ x: 12, y: 34, who: '我', text: '原文' }, 1]);
  // 右键空白 / 工具行：什么都不做（不拦默认菜单）
  r.quote = null;
  const e2 = { target: {}, clientX: 1, clientY: 2, prevented: 0, preventDefault() { this.prevented++; } };
  r.api.quoteMenu(e2);
  assert.deepEqual([r.ui.state.ctxMenu.text, e2.prevented], ['原文', 0], '没命中：不弹菜单、不拦默认菜单');
  // 对照（变异）：不判命中就拦默认菜单
  const bad = actRig({ src: mutant(FLOW_ACT, 'if (!q) return;\n      e.preventDefault();', 'e.preventDefault();\n      if (!q) return;') });
  const e3 = { target: {}, clientX: 1, clientY: 2, prevented: 0, preventDefault() { this.prevented++; } };
  bad.api.quoteMenu(e3);
  assert.equal(e3.prevented, 1, '变异体：右键空白也拦了默认菜单');
  // 团队成员直达：有会话号才切
  r.api.teamGo('m1');
  r.api.teamGo('');
  assert.deepEqual(r.log.switched, ['m1']);
});

// ---- 正文点击（items.js 的 mdClick）：文档路径优先于代码块复制 ----

const MD = read('harness/flow/items.js');
function mdRig(src = MD) {
  const log = [];
  const hooks = {
    openDocLink: (el) => log.push(['doc', el]),
    copyCode: (cp, text) => log.push(['code', cp, text]),
  };
  const a = src.indexOf('function call(hooks, name, ...args) {');
  const c = src.indexOf('function mdClick(hooks) {');
  assert.ok(a >= 0 && c >= 0, 'items.js 里找不到 call / mdClick');
  const code = src.slice(a, src.indexOf('\n}\n', a) + 3) + '\n' + src.slice(c, src.indexOf('\n}\n', c) + 3) + '\nreturn mdClick;';
  const mdClick = new Function(code)();
  const fire = (hits) => {
    const e = { prevented: 0, stopped: 0, preventDefault() { this.prevented++; }, stopPropagation() { this.stopped++; },
      target: { closest(sel) { return hits[sel] || null; } } };
    mdClick(hooks)(e);
    return e;
  };
  return { log, hooks, fire };
}

test('正文点击：文档路径链接先判、代码块复制钮后判，都拦住冒泡；都不是就什么都不做', () => {
  const r = mdRig();
  const doc = { tag: 'doc' };
  const a = r.fire({ '[data-doc-open]': doc });
  assert.deepEqual([r.log, a.prevented, a.stopped], [[['doc', doc]], 1, 1], '文档路径：拦默认跳转、不冒泡、转给宿主');
  const cp = { tag: 'cp', closest: (sel) => (sel === '.hg-code' ? { querySelector: (s) => (s === 'pre > code' ? { textContent: 'x = 1\n' } : null) } : null) };
  const b = r.fire({ '.hg-code-copy': cp });
  assert.deepEqual([r.log.at(-1), b.prevented, b.stopped], [['code', cp, 'x = 1'], 0, 1], '代码块复制：去掉尾换行交给宿主，不拦默认');
  const c = r.fire({});
  assert.deepEqual([r.log.length, c.prevented, c.stopped], [2, 0, 0], '都不是：什么都不做');
  // 两者都命中时文档路径优先
  const d = r.fire({ '[data-doc-open]': doc, '.hg-code-copy': cp });
  assert.deepEqual([r.log.at(-1), d.stopped], [['doc', doc], 1]);
  // 对照（变异）：文档路径分支整段拿掉——点了文档链接什么都不发生
  const bad = mdRig(mutant(MD, "if (doc) {\n      e.preventDefault();\n      e.stopPropagation();\n      call(hooks, \"openDocLink\", doc);\n      return;\n    }\n", ''));
  bad.fire({ '[data-doc-open]': doc });
  assert.deepEqual(bad.log, [], '变异体：文档链接点了没反应');
  // 事件挂在两个正文容器的根上（渲染出来的 HTML 串里的链接与代码块钮靠容器接住）
  assert.ok(ITEMS_JSX.includes('<div className="fl-md" ref={ref} onClick={mdClick(hooks)} dangerouslySetInnerHTML={{ __html: html }} />'),
    '稳定正文的根接住点击');
  assert.ok(ITEMS_JSX.includes('<div className="fl-md fl-md-stream" onClick={mdClick(hooks)}>'), '流出中的正文根也接住点击');
});

// ---- 组件事件真跑：jsx-runtime / react / bits 换成桩，把组件调成对象树，直接调它的 onClick / onContextMenu ----

const JSX_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
  + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
const REACT_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export function memo(f) { return f; }\n'
  + 'export function useContext() { return globalThis.__fl_ctx; }\n'
  + 'export function useEffect() {}\n'
  + 'export function useLayoutEffect() {}\n'
  + 'export function useMemo(fn) { return fn(); }\n'
  + 'export function useRef(v) { return { current: v }; }\n'
  + 'export function useState(v) { return [typeof v === "function" ? v() : v, () => {}]; }');
const BITS_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export const FlowCtx = {};\n'
  + 'export const STILL = { get: () => "", subscribe: () => () => {} };\n'
  + 'export const Html = () => null;\nexport const Icon = () => null;\nexport const MarkRow = () => null;\n'
  + 'export const useNow = () => 0;\nexport const usePress = () => () => {};\nexport const useSource = (v) => v;');
const ITEMS_PROD = read('harness/flow/items.js');
/** 桩版 items.js（可先改坏一处）；真实依赖照常解析，只是 react / jsx-runtime / bits 换了桩。
 *  SSR 渲染不出事件处理器，这里把组件调成对象树，直接调它的 props.onClick / onContextMenu 量 hooks 收到的实参。 */
async function itemsStub(mut) {
  let src = mut ? mutant(ITEMS_PROD, mut[0], mut[1]) : ITEMS_PROD;
  src = src.replace('"react/jsx-runtime"', JSON.stringify(JSX_STUB)).replace('"react"', JSON.stringify(REACT_STUB))
    .replace('"./bits.js"', JSON.stringify(BITS_STUB));
  return loadSource(src + '\n// ' + Math.random() + '\n', 'harness/flow/items.js');
}
const walkTree = (node, fn) => {
  if (node == null || typeof node === 'boolean') return;
  if (Array.isArray(node)) { node.forEach((x) => walkTree(x, fn)); return; }
  if (typeof node !== 'object') return;
  fn(node);
  if (node.props) walkTree(node.props.children, fn);
};
const findIn = (tree, pred) => { const out = []; walkTree(tree, (n) => { if (pred(n)) out.push(n); }); return out; };
const btnIn = (tree, cls) => findIn(tree, (n) => n.type === 'button' && String(n.props.className || '').split(' ').includes(cls))[0];
/** 组件场地：hooks 的九个入口全记录；上下文（useContext 桩读的那个）给最小形状。 */
function compCtx(over) {
  const log = [];
  const hooks = {};
  for (const name of ['msgCopy', 'msgResend', 'msgEdit', 'msgRewind', 'quoteMenu', 'openImg', 'teamGo', 'openDocLink', 'copyCode'])
    hooks[name] = (...a) => log.push([name, ...a]);
  const ctx = {
    vm: { version: 0, mem: { fold: new Set(), hist: new Map() }, flip() {}, toggle() {} },
    model: { dayAt: '今天', live: { get: () => '', subscribe: () => () => {} } },
    sub: null, signal: new AbortController().signal, hooks,
  };
  Object.assign(ctx, over || {});
  globalThis.__fl_ctx = ctx;
  return { log, hooks, ctx };
}

test('组件事件真跑（UserBubble）：复制 / 重发 / 编辑 / 右键 / 附件大图把名字与实参交给 hooks；断线变异要报', async () => {
  const mod = await itemsStub();
  const { log } = compCtx();
  const row = { rowId: 7, text: '看看这张图\n第二行 **粗体**', images: ['D:/docs/a.png'], files: ['D:/docs/b.pdf'] };
  const tree = mod.UserBubble({ row });
  const fakeBtn = { tag: 'ucopy' };
  btnByTitle(tree, '复制').props.onClick({ currentTarget: fakeBtn });
  assert.deepEqual(log.at(-1), ['msgCopy', fakeBtn, row.text], '复制：按钮本身与发送原文');
  btnByTitle(tree, '重新发送').props.onClick();
  assert.deepEqual(log.at(-1), ['msgResend', row], '重发：整行');
  btnByTitle(tree, '编辑后重发').props.onClick();
  assert.deepEqual(log.at(-1), ['msgEdit', row]);
  tree.props.onContextMenu('EV1');
  assert.deepEqual(log.at(-1), ['quoteMenu', 'EV1'], '右键：事件原样交上去（宿主自己判命中的是哪一行）');
  const atts = findIn(tree, (n) => n.props && n.props.className === 'fl-atts')[0];
  const img = { dataset: { img: '/api/harness/file?path=D%3A%2Fdocs%2Fa.png' } };
  atts.props.onClick({ target: { closest: (s) => (s === '[data-img]' ? img : null) } });
  assert.deepEqual(log.at(-1), ['openImg', '/api/harness/file?path=D%3A%2Fdocs%2Fa.png'], '点中图片片：把地址交上去');
  const n0 = log.length;
  atts.props.onClick({ target: { closest: () => null } });
  assert.equal(log.length, n0, '点到文件片（不是 [data-img]）：不交');
  // 子代理窗格（sub 非空）：用户消息是派给它的任务行，操作栏整块（复制 / 重发 / 编辑）都不画
  compCtx({ sub: { agent: 'a1' } });
  const st = (await itemsStub()).UserBubble({ row });
  assert.deepEqual(['复制', '重新发送', '编辑后重发'].map((tt) => btnByTitle(st, tt)), [undefined, undefined, undefined],
    '子窗格里不画用户消息的操作栏');
  // 对照（变异）：复制按钮不交 hooks / 用户气泡右键不交 hooks——同一动作必须报
  const dead = await itemsStub(['onClick: (e) => call(hooks, "msgCopy", e.currentTarget, text)', 'onClick: (e) => {}']);
  const d = compCtx();
  btnByTitle(dead.UserBubble({ row }), '复制').props.onClick({ currentTarget: fakeBtn });
  assert.deepEqual(d.log, [], '变异体：点了复制没交上去');
  const noCtx = await itemsStub(['      "data-rtext": text,\n      onContextMenu: (e) => call(hooks, "quoteMenu", e),',
    '      "data-rtext": text,']);
  assert.equal(noCtx.UserBubble({ row }).props.onContextMenu, undefined, '变异体：用户气泡右键不再交引用菜单');
});

test('组件事件真跑（TextRow / Markdown / TeamCard）：结论复制交渲染后的纯文本、回滚交锚点、右键交引用、正文根接文档链接、团队卡交会话号；变异要报', async () => {
  const mod = await itemsStub();
  const { log } = compCtx();
  const row = { rowId: 8, text: '最终结论。', model: 'm[1M]', at: 1790000000000 };
  const item = { row, streaming: false };
  // 后面还有一个回合（model.get().units 给）：回滚按钮只在还有下文的回复上出现
  const unit = { running: false, key: 'u1', items: [], histCount: 0 };
  globalThis.__fl_ctx.model.get = () => ({ units: [unit, { key: 'u2', loose: false }] });
  const tree = mod.TextRow({ item, unit, isLast: true });
  assert.equal(tree.props['data-rwa'], undefined, '锚点不挂在 DOM 上');
  const copy = btnIn(tree, 'h-acopy');
  const mdObj = { textContent: '渲染后的纯文本' };
  const fakeBtn = { tag: 'acopy' };
  copy.props.onClick({ currentTarget: Object.assign(fakeBtn, { closest: (s) => (s === '.fl-text' ? { querySelector: (q) => (q === '.fl-md' ? mdObj : null) } : null) }) });
  assert.deepEqual(log.at(-1), ['msgCopy', fakeBtn, '渲染后的纯文本'], '结论的复制交渲染后的纯文本（md.textContent）');
  const rw = findIn(tree, (n) => n.type === 'button' && n.props['data-hg-rewind'] !== undefined)[0];
  const fakeRw = { tag: 'rw' };
  rw.props.onClick({ currentTarget: fakeRw });
  assert.deepEqual(log.at(-1), ['msgRewind', fakeRw, '最终结论。', 1790000000000], '回滚交按钮、锚点（前 60 字）与时刻');
  tree.props.onContextMenu('EV2');
  assert.deepEqual(log.at(-1), ['quoteMenu', 'EV2']);
  // 正文的根接住文档路径链接：TextRow 里那一个 Markdown 节点 → 它的 onClick → mdClick → openDocLink
  const mdNode = findIn(tree, (n) => n.type && n.type.name === 'Markdown2')[0];
  assert.ok(mdNode, 'TextRow 画的正文是 Markdown 节点');
  const mdTree = mdNode.type(mdNode.props);
  const docEl = { tag: 'doc' };
  mdTree.props.onClick({ target: { closest: (s) => (s === '[data-doc-open]' ? docEl : null) }, preventDefault() {}, stopPropagation() {} });
  assert.deepEqual(log.at(-1), ['openDocLink', docEl], '正文里的文档路径经容器 onClick 交给宿主');
  // 团队回显卡：「查看完整过程」把成员的会话号交给 teamGo
  const tcRow = { rowId: 9, text: '答复正文', mkind: 'team_reply', member: '甲', msid: 'm-1' };
  const holder = mod.CardRow({ row: tcRow });
  const tcTree = holder.type(holder.props);
  btnIn(tcTree, 'fl-tcgo').props.onClick();
  assert.deepEqual(log.at(-1), ['teamGo', 'm-1'], '团队卡：把成员的会话号交上去');
  // 子窗格（sub 非空）：结论不画回滚、根上不带锚点
  compCtx({ sub: { agent: 'a1' } });
  globalThis.__fl_ctx.model.get = () => ({ units: [unit, { key: 'u2', loose: false }] });
  const st = (await itemsStub()).TextRow({ item, unit, isLast: true });
  assert.equal(findIn(st, (n) => n.type === 'button' && n.props['data-hg-rewind'] !== undefined)[0], undefined, '子窗格的结论不画回滚');
  assert.equal(st.props['data-rwa'], undefined);
  // 对照（变异）：复制改回行原文（md 置空）/ 回滚交 undefined 当锚点 / 团队卡按钮空——同一动作必须报
  const rawMd = await itemsStub(['const md = host && host.querySelector(".fl-md");', 'const md = null;']);
  const r1 = compCtx();
  const t1 = rawMd.TextRow({ item, unit, isLast: true });
  const fb1 = { closest: (s) => (s === '.fl-text' ? { querySelector: () => mdObj } : null) };
  btnIn(t1, 'h-acopy').props.onClick({ currentTarget: fb1 });
  assert.deepEqual(r1.log.at(-1), ['msgCopy', fb1, '最终结论。'], '变异体：没取渲染后的纯文本，退回行原文');
  const noAnchor = await itemsStub(['onClick: (e) => call(hooks, "msgRewind", e.currentTarget, rwa, (row.at || 0) + (Number(row.durMs) || 0)),',
    'onClick: (e) => call(hooks, "msgRewind", e.currentTarget, void 0, (row.at || 0) + (Number(row.durMs) || 0)),']);
  const r2 = compCtx();
  globalThis.__fl_ctx.model.get = () => ({ units: [unit, { key: 'u2', loose: false }] });
  const t2 = noAnchor.TextRow({ item, unit, isLast: true });
  findIn(t2, (n) => n.type === 'button' && n.props['data-hg-rewind'] !== undefined)[0].props.onClick({ currentTarget: fb1 });
  assert.deepEqual(r2.log.at(-1), ['msgRewind', fb1, undefined, 1790000000000], '变异体：锚点丢了（宿主会提示「没有回滚锚点」）');
  const deadTc = await itemsStub(['onClick: () => call(hooks, "teamGo", v.msid),', 'onClick: () => {},']);
  const r3 = compCtx();
  const h3 = deadTc.CardRow({ row: tcRow });
  btnIn(h3.type(h3.props), 'fl-tcgo').props.onClick();
  assert.deepEqual(r3.log, [], '变异体：点了「查看完整过程」没交上去');
});

test('组件事件真跑（call 兜错）：钩子抛错时组件事件不上抛、报到 console.error 并带上下文标签；钩子缺失静默跳过；去 try/catch 的变异要报', async () => {
  const { log } = compCtx();
  globalThis.__fl_ctx.hooks.msgCopy = () => { throw new Error('钩子炸了'); };
  const row = { rowId: 7, text: '文字', images: [], files: [] };
  const origErr = console.error;
  const errs = [];
  console.error = (...a) => errs.push(a);
  try {
    const mod = await itemsStub();
    const btn = btnByTitle(mod.UserBubble({ row }), '复制');
    assert.doesNotThrow(() => btn.props.onClick({ currentTarget: { tag: 'b' } }), '钩子抛错：组件事件处理器不上抛');
    assert.equal(errs.length, 1, '兜住的错报到 console.error');
    assert.equal(errs[0][0], '[flow] 钩子出错', '带上下文标签');
    // 钩子缺失：静默跳过，不抛也不报错
    delete globalThis.__fl_ctx.hooks.msgCopy;
    assert.doesNotThrow(() => btn.props.onClick({ currentTarget: { tag: 'b' } }), '钩子缺失：静默跳过');
    assert.equal(errs.length, 1);
    // 对照（变异）：call 不 try/catch——按钮的点击把钩子的异常直接抛出去
    const noCatch = await itemsStub(['  try {\n    fn(...args);\n  } catch (e) {\n    console.error("[flow] 钩子出错", e);\n  }', '  fn(...args);']);
    compCtx();
    globalThis.__fl_ctx.hooks.msgCopy = () => { throw new Error('钩子炸了'); };
    const btn2 = btnByTitle(noCatch.UserBubble({ row }), '复制');
    assert.throws(() => btn2.props.onClick({ currentTarget: { tag: 'b' } }), /钩子炸了/, '变异体：异常从组件事件处理器里冒出去');
  } finally { console.error = origErr; }
  assert.equal(log.length, 0);
});

// ---- 右键引用：_hgQuoteOf 认哪一行（原地真跑） ----

test('右键回复引用：右键用户气泡或 AI 正文行给得出「引用谁、引什么」——用户取发送原文、AI 取正文；右键工具行、思考行、待办、子代理、空白什么都不给', (t) => {
  watchErrors(t);
  const w = world(rich());
  openAll(w);
  const box = parse(w.units().map((u) => turnHtml(w, (x) => x === u)).join(''));
  const lineOf = (re) => { const m = MAIN.match(re); assert.ok(m, 'main.js 里找不到：' + re); return m[0]; };
  const HOST_USER = lineOf(/^const _MSG_USER = .*$/m);
  const HOST_ASST = lineOf(/^const _MSG_ASST = .*$/m);
  const ASST_BODY = lineOf(/^const _asstBody = .*$/m);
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
  // 旧画法的用户气泡（.h-msg.user）已无产出点：给它一条，右键也给不出引用（选择器只剩 .fl-user）
  const oldUser = parse('<div class="h-msg user" data-rtext="旧画法的用户气泡"></div>').firstChild;
  assert.equal(of(oldUser), null, '旧画法 .h-msg.user 不再是用户气泡的宿主');
  // 对照：认宿主的两行不再理会话流的类名——右键哪一行都给不出引用
  const lost = rig({ MSG_USER: '.h-msg.user', MSG_ASST: '.h-msg.asst' });
  assert.deepEqual([lost(user), lost(mdOf[0])], [null, null], '变异体：右键用户气泡、AI 正文都没反应');
});

// ---- 接线对账 ----

test('接线：组件调的 hooks 名与宿主 flowAct 的方法一一对上；旧流级委托零残留', () => {
  const called = new Set([...ITEMS_JSX.matchAll(/call\(hooks, '(\w+)'/g)].map((m) => m[1]));
  const defs = new Set([...FLOW_ACT.matchAll(/^    (?:async )?(\w+)\(/gm)].map((m) => m[1]));
  const MINE = ['msgCopy', 'msgResend', 'msgEdit', 'msgRewind', 'copyCode', 'openDocLink', 'openImg', 'quoteMenu', 'teamGo'];
  assert.deepEqual(MINE.filter((n) => defs.has(n)).sort(), MINE.slice().sort(), '宿主 flowAct 的九个入口都在');
  assert.deepEqual(MINE.filter((n) => called.has(n)).sort(), MINE.slice().sort(), '组件里九个入口都有按钮 / 容器在用');
  // 组件里调用的名字除 v4main 的 agentHooks（openAgent）外都在 flowAct 里——改名两边没同步就红
  assert.deepEqual([...called].filter((n) => !defs.has(n) && n !== 'openAgent'), [],
    '组件调了宿主没定义的 hooks 名');
  assert.ok(MAIN.includes('V4Main.setFlowHooks(flowAct);'), '宿主 flowAct 注册给会话流');
  assert.match(read('harness/v4main.js'), /function allHooks\(\) \{ return Object\.assign\(\{\}, agentHooks, _flowExtra \|\| \{\}\); \}/,
    '主窗与子窗格的 hooks 都并上 flowAct');
  for (const gone of ['_hgFlowClick', '_hgMsgAct', '_hgFlowClick2', "'contextmenu'", 'hg-ctx-quote']) {
    assert.ok(!MAIN.includes(gone), 'main.js 里还留着旧的流级点击委托：' + gone);
  }
  // 对照（变异）：把宿主入口改个名——两边对账必须报
  const renamed = FLOW_ACT.replace('msgResend(row) {', 'resendRow(row) {');
  assert.notEqual(renamed, FLOW_ACT, '变异没有命中');
  const badDefs = new Set([...renamed.matchAll(/^    (?:async )?(\w+)\(/gm)].map((m) => m[1]));
  assert.ok(!badDefs.has('msgResend'), '自检：改名之后宿主定义里查不到旧名，对账查得出');
});

test('旧类名只留在有意沿用的那几颗按钮上：整列里能被认出来的借用节点恰好三个', async (t) => {
  watchErrors(t);
  const BORROWED = ['.h-acopy', '[data-hg-rewind]', '[data-img]'];
  const w = world(rich());
  openAll(w);
  const box = parse(w.units().map((u) => turnHtml(w, (x) => x === u)).join(''));
  const found = [];
  const walk = (n) => {
    for (const c of n.childNodes || []) {
      if (c.nodeType !== 1) continue;
      for (const one of BORROWED) if (c.closest(one) === c) found.push({ node: c, sel: one });
      walk(c);
    }
  };
  walk(box);
  assert.deepEqual([...new Set(found.map((h) => h.sel))].sort(), BORROWED.slice().sort(),
    '每一类节点都在的这一列里：借用的类名恰好是这三个');
  assert.deepEqual([...new Set(found.map((h) => h.sel + ' @ ' + h.node.className.split(' ')[0]))].sort(),
    ['.h-acopy @ h-acopy', '[data-hg-rewind] @ ', '[data-img] @ hg-att-mini'].sort(), '对照没跑偏：三个都真的找到了节点');
  // 对照：会话流借用了一个旧类名——工具行的头上顶着 h-acopy，查法必须认出来
  const bad = await mutantOf('harness/flow/work.js', 'className: "fl-trow", "data-fl-tool": item.key,', 'className: "fl-trow h-acopy", "data-fl-tool": item.key,');
  const u = w.units()[0];
  const one = parse(draw(w.ctx, bad.ToolRow, { item: flatOf(u).find((x) => x.type === 'tool'), unit: u }));
  const got = [];
  const walk2 = (n) => {
    for (const c of n.childNodes || []) {
      if (c.nodeType !== 1) continue;
      for (const s of BORROWED) if (c.closest(s) === c) got.push(s);
      walk2(c);
    }
  };
  walk2(one);
  assert.ok(got.includes('.h-acopy'), '对照自己失效了：多出的旧类名没被认出来');
});
