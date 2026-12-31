// 会话流的一个回合画出来是什么样（web/js/harness/flow/ 的 turn.jsx、items.jsx、work.jsx 的思考行与段头、bits.jsx 的分割线、
// conv.jsx 的空会话、loading.jsx 的加载态）：运行指示、思考行、过程段的折叠头、回合整体的「已工作」、用户气泡、正文行与操作栏、待办、
// 子代理条目、被叫醒回合的标题头、分割线。工具行的详情体另见 flow-tools.test.mjs。
//
// 用 helpers/flow-rig.mjs 把投影行装成展示单元，再按 ES 模块加载真的组件渲染成 HTML 串（react-dom/server）。
// 每条带变异对照（改坏一处产物源码再加载，对应断言必须红）。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';
import { reactRig } from './helpers/react-rig.mjs';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const rig = await flowRig();
const { world, draw, turnHtml, items, work, bits, conv, turn } = rig;
const text = await web('harness/flow/text.js');
const T0 = 1790000000000;
let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const head = (state, extra) => R('t', 'turn_header', T0, Object.assign({ state, origin: 'userInput', startedAt: Date.now(),
  endedAt: state === 'running' ? undefined : T0 + 9000 }, extra));
const ask = (txt, extra) => R('t', 'user_input', T0 + 10, Object.assign({ text: txt, files: [], images: 0 }, extra));
const tool = (id, name, status, input, extra) => R('t', 'tool_call', T0 + 1000 + id * 100,
  Object.assign({ tool: name, status, input, startedAt: T0 + 1000 + id * 100, endedAt: status === 'running' ? undefined : T0 + 1090 + id * 100,
    tid: 'call_' + id }, extra));
const think = (id, txt, streaming, extra) => R('t', 'reasoning', T0 + 1000 + id * 100, Object.assign({ text: txt, streaming }, extra));
const said = (id, txt, extra) => R('t', 'assistant_text', T0 + 2000 + id * 100, Object.assign({ text: txt, model: 'm[1m]' }, extra));
const RUNNING = { busy: true, curTurn: 't' };
/** 把 svg 与图标槽去掉：断言只看结构与文字。 */
const strip = (html) => html.replace(/<i><svg[\s\S]*?<\/svg><\/i>/g, '').replace(/<svg[\s\S]*?<\/svg>/g, '');
const itemOf = (unit, type) => {
  const it = unit.items.find((x) => x.type === type);
  if (!it) throw new Error('这个回合里没有 ' + type + ' 条目：' + unit.items.map((x) => x.type).join(','));
  return it;
};
const segOf = (unit) => itemOf(unit, 'work');
/** 段壳的类名与折叠头里面的内容。 */
const segHead = (html) => (strip(html).match(/<div class="(fl-seg[^"]*)" data-seg="[^"]*"><button[^>]*>([\s\S]*?)<\/button>/) || []);
const words = (html) => [...html.matchAll(/<span class="(fl-segword[^"]*)">([^<]*)<\/span>/g)].map((m) => [m[1], m[2]]);
const thinkItem = (w) => w.units()[0].items.find((x) => x.type === 'think');
const SUB = { agent: 'agentabcd1234', type: 'reviewer', label: '审核', desc: '看看' };
const withSub = (ctx) => Object.assign({}, ctx, { sub: SUB });

// ---- 加载态 ----

/** 加载态的对照：改坏一处 loading.jsx 的源码，走产品用的那个转译器（与 tools/web-build/build.mjs 同一个取法、同一组参数）。 */
const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href)).loadEsbuild(projectRoot);
const badLoading = async (from, to) => {
  const src = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/loading.jsx'), 'utf8').replace(/\r\n/g, '\n');
  assert.ok(src.includes(from), '变异没有命中：' + from.slice(0, 60));
  const { code } = await esbuild.transform(src.replace(from, to),
    { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'loading.jsx' });
  return loadSource(code + '\n// ' + Math.random() + '\n', 'harness/flow/loading.js').then((m) => m.Loading);
};

test('加载态：一圈十二个小点加一行小字，角度与亮起的先后写在每个点上；快照没到时会话流的根画它；三处用的是同一个组件', async (t) => {
  watchErrors(t);
  const { Loading } = await web('harness/flow/loading.js');
  const html = draw(world([]).ctx, Loading);
  assert.ok(html.startsWith('<div class="fl-loading" role="status">'), html.slice(0, 80));
  assert.equal((html.match(/<i style="/g) || []).length, 12, '十二个小点');
  assert.ok(html.includes('--dot-turn:0deg') && html.includes('--dot-turn:330deg'), '首尾两个点的角度');
  assert.ok(html.includes('--dot-wait:0.000s') && html.includes('--dot-wait:0.917s'), '首尾两个点亮起的先后（十二分之一圈一拍）');
  assert.ok(html.includes('<span class="fl-loading-text">正在加载…</span>'), '默认的那一句');
  assert.equal(html.includes('<svg'), false, '没有图形：只有点与字');
  assert.ok(!/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(html), '没有彩色 emoji');
  assert.ok(draw(world([]).ctx, Loading, { text: '正在回到上次读到的地方…' }).includes('正在回到上次读到的地方…'), '文字可以换');
  // 会话流的根：快照没到时画的就是它
  const base = world([]).ctx;
  const pending = Object.assign({}, base, { model: Object.assign({}, base.model, {
    view: { get: () => ({ hasSnap: false, units: [] }), subscribe: () => () => {} } }) });
  assert.ok(draw(pending, conv.Conversation).includes('class="fl-loading" role="status"'), '会话流的根');
  // 对照：点数改了
  const eight = await badLoading('const DOTS = 12;', 'const DOTS = 8;');
  assert.equal((draw(base, eight).match(/<i style="/g) || []).length, 8, '对照：八个点');
  // 三处用的是同一个组件，不再手写；转圈的环退役；淡入晚 120 毫秒才开始；减少动画时点不转
  const src = (n) => fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow', n), 'utf8');
  for (const f of ['conv.jsx', 'subflow.jsx', 'timeline.jsx']) assert.equal((src(f).match(/className="fl-loading"/g) || []).length, 0, f + '：不再手写加载态');
  assert.ok(src('conv.jsx').includes('<Loading />') && src('subflow.jsx').includes('<Loading />') && src('timeline.jsx').includes('<Loading text='),
    '会话流的根、子代理窗格、「回到上次读到的地方」用的都是它');
  const css = fs.readFileSync(path.join(projectRoot, 'web/style/flow.css'), 'utf8');
  assert.ok(css.includes('animation: fl-fadein .22s ease-out .12s backwards;'), '淡入晚 120 毫秒才开始：快的加载不闪');
  assert.equal(css.includes('hg-spin-rot'), false, '转圈的环退役');
  assert.ok(/\.fl-dots i \{ animation: none; opacity: \.5; \}/.test(css), '减少动画时点不转、一律半亮');
});

// ---- 运行指示 ----

test('占位文案：八句轮换、每三秒半换一句、每条回合从自己的第一句起；没有彩色 emoji', () => {
  const P = text.PLACEHOLDERS;
  assert.equal(P.length, 8);
  assert.equal(new Set(P).size, 8, '八句各不相同');
  for (const s of P) assert.ok(s && !/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(s), '占位文案里有彩色 emoji：' + s);
  assert.equal(text.placeholderText(0, 0), P[0]);
  assert.equal(text.placeholderText(3499, 0), P[0], '没到三秒半不换');
  assert.equal(text.placeholderText(3500, 0), P[1]);
  assert.equal(text.placeholderText(7300, 0), P[2]);
  assert.equal(text.placeholderText(3500 * 8, 0), P[0], '转一圈回来');
  assert.equal(text.placeholderText(0, 3), P[3], '每条回合从自己的第一句起');
  assert.equal(text.placeholderText(0, 9), P[1], '超了八句绕回去');
});

test('回合在跑、一个字都还没说：尾上的运行指示轮换占位文案、不出计时', async (t) => {
  watchErrors(t);
  const w = world([head('running', { activeMs: 7300 }), ask('看看')], RUNNING);
  const u = w.units()[0];
  assert.equal(u.said, false);
  const html = strip(turnHtml(w));
  const at = html.indexOf('<div class="fl-live">');
  assert.ok(at > 0, '尾上有运行指示');
  assert.ok(html.endsWith('<div class="fl-live"><span class="fl-orbs"><i></i><i></i><i></i></span>'
    + '<span class="fl-flow fl-ph">' + text.placeholderText(7300, u.rows[0].rowId) + '</span><time hidden=""></time></div></section>'),
    '运行指示在回合的最后：小球、占位文案（按跑了多久与这是第几条回合轮换）、计时不显示');
  // 对照：一个字没说也写「工作中」
  const bad = await mutantOf('harness/flow/items.js', 'const fresh = !unit.said;', 'const fresh = false;');
  assert.ok(strip(draw(w.ctx, bad.LiveRow, { unit: u })).includes('<span class="fl-flow">工作中</span>'), '对照自己失效了：恒写工作中');
});

test('有了思考或工具就算「说了」：运行指示写「工作中」加计时；只来了一帧思考也算', async (t) => {
  watchErrors(t);
  for (const [label, rows] of [
    ['思考', [think(1, '先想想\n再想想', true)]],
    ['工具', [tool(1, 'Bash', 'running', { command: 'npm test' })]],
  ]) {
    const w = world([head('running', { activeMs: 7300 }), ask('看看'), ...rows], RUNNING);
    const html = strip(turnHtml(w));
    assert.ok(html.endsWith('<div class="fl-live"><span class="fl-orbs"><i></i><i></i><i></i></span><span class="fl-flow">工作中</span>'
      + '<time>7 秒</time></div></section>'), label + '：写了「工作中」加计时');
    assert.equal(html.includes('fl-ph'), false, label + '：不再轮换占位');
  }
  // 对照：只认正文算「说了」——只有思考的回合还在轮换占位
  const bad = await mutantOf('harness/flow/items.js', 'const fresh = !unit.said;', 'const fresh = !unit.hasText;');
  const w = world([head('running', { activeMs: 7300 }), ask('看看'), think(1, '先想想', true)], RUNNING);
  assert.ok(strip(draw(w.ctx, bad.LiveRow, { unit: w.units()[0] })).includes('fl-ph'), '对照自己失效了：只认正文时思考不算说了');
});

// ---- 思考行 ----

test('思考行：流出中写「正在思考」带扫光，头里跟着最后一个非空行；正文收着、不填', async (t) => {
  watchErrors(t);
  const w = world([head('running'), ask('看看'), think(1, '先想想\n再想想\n\n', true)], RUNNING);
  const item = thinkItem(w);
  const html = strip(draw(w.ctx, work.ThinkRow, { item, unit: w.units()[0] }));
  assert.equal(html, '<div class="fl-think" data-row="r' + item.row.rowId + '"><button type="button" class="fl-thead" data-fl-think="r'
    + item.row.rowId + '"><span class="fl-thword fl-flow">正在思考</span><span class="fl-thdur" hidden=""></span>'
    + '<span class="fl-thview"><span class="fl-thsum">再想想</span></span></button><div class="fl-thbody" hidden=""></div></div>');
  // 对照：流出中的也写成定稿
  const bad = await mutantOf('harness/flow/work.js', 'const on = item.streaming === true && !!(unit && unit.running);', 'const on = false;');
  assert.ok(strip(draw(w.ctx, bad.ThinkRow, { item, unit: w.units()[0] })).includes('<span class="fl-thword">思考</span>'),
    '对照自己失效了：流出中写成了定稿');
});

test('思考行：定稿写「思考」加「持续了 N 秒」，摘要不出；点开是全文', async (t) => {
  watchErrors(t);
  const w = world([head('success'), ask('看看'), think(1, '想完了\n第二行', false, { durMs: 4200 })]);
  const item = thinkItem(w);
  const shut = strip(draw(w.ctx, work.ThinkRow, { item }));
  assert.equal(shut, '<div class="fl-think" data-row="r' + item.row.rowId + '"><button type="button" class="fl-thead" data-fl-think="r'
    + item.row.rowId + '"><span class="fl-thword">思考</span><span class="fl-thdur">持续了 5 秒</span>'
    + '</button><div class="fl-thbody" hidden=""></div></div>');
  w.vm.mem.think.add(item.row.rowId);
  const open = strip(draw(w.ctx, work.ThinkRow, { item }));
  assert.ok(open.startsWith('<div class="fl-think open" '), '点开：行标成展开');
  assert.equal(open.includes('fl-thview'), false, '点开：头里不挂摘要（正文就在下面，再挂一截截断的半句像没显示全）');
  assert.ok(open.endsWith('<div class="fl-thbody">想完了\n第二行</div></div>'), '点开：正文是全文、一个文本节点');
  // 估不出来时长的写「持续了几秒」
  const none = world([head('success'), ask('看看'), think(1, '想', false, { at: 0 })]);
  assert.ok(strip(draw(none.ctx, work.ThinkRow, { item: thinkItem(none) })).includes('<span class="fl-thdur">持续了几秒</span>'));
  // 对照：展开之后头里还挂着摘要（看着像「展开了却没显示全」）。预览这件事只对收起的行有意义，
  // 而「收起」要有可收的内容：这里用一条**还在流出**的思考，点开它
  const live = world([head('running'), ask('看看'), think(1, '先想想\n再想想', true)], RUNNING);
  const liveItem = thinkItem(live);
  live.vm.mem.think.add(liveItem.row.rowId);
  const bad = await mutantOf('harness/flow/work.js', 'const line = on && !open ? thinkLine(item.row.text) : "";',
    'const line = on ? thinkLine(item.row.text) : "";');
  assert.ok(strip(draw(live.ctx, bad.ThinkRow, { item: liveItem, unit: live.units()[0] })).includes('fl-thview'),
    '对照自己失效了：展开的流出中思考，头里没挂摘要');
});

// ---- 过程段的折叠头 ----

test('进行中的段收成一行：工具在跑——头上「正在执行 + 命令」（写文件、读文件各用各的词）；类别词不扫光；段里不装条目', (t) => {
  watchErrors(t);
  const mk = (rows) => strip(turnHtml(world([head('running'), ask('看看'), ...rows], RUNNING)));
  const bash = mk([tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Bash', 'running', { command: 'npm test' })]);
  const [, cls, inner] = segHead(bash);
  assert.equal(cls, 'fl-seg closed', '进行中的段照旧收着');
  assert.deepEqual(words(inner), [['fl-segword', '正在执行']], '类别词是进行中的说法、不带扫光');
  assert.ok(inner.includes('<span class="fl-segdetail fl-ttext" title="npm test">npm test</span>'), '头里跟着命令');
  assert.ok(bash.includes('<div class="fl-segin"></div>'), '收着的段里一个条目都不装');
  const edit = mk([tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Edit', 'running', { file_path: '/p/b.py', old_string: 'a', new_string: 'b' })]);
  assert.deepEqual(words(segHead(edit)[2]), [['fl-segword', '正在编辑']], '写文件的词');
  const read = mk([tool(1, 'Bash', 'success', { command: 'npm test' }), tool(2, 'Read', 'running', { file_path: '/p/b.py' })]);
  assert.deepEqual(words(segHead(read)[2]), [['fl-segword', '正在读取']], '读文件的词');
  assert.ok(segHead(read)[2].includes('<span class="fl-segdetail fl-ttext" title="/p/b.py">b.py</span>'), '读文件的头里是文件名');
  // 这条命令模型写过描述：头里跟着的是描述，按普通文字的样式画（同工具行），悬停是命令
  const said = mk([tool(1, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(2, 'Bash', 'running', { command: 'npm test', description: '跑一遍测试' })]);
  assert.ok(said.includes('<span class="fl-segdetail fl-ttitle" title="npm test">跑一遍测试</span>'), '头里跟着描述，不按命令的等宽样式画');
});

test('对照：进行中的段头不认「这是普通文字」——描述又按命令的等宽样式画', async (t) => {
  watchErrors(t);
  const w = world([head('running'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(2, 'Bash', 'running', { command: 'npm test', description: '跑一遍测试' })], RUNNING);
  const su = w.units()[0];
  const seg = segOf(su);
  assert.ok(strip(draw(w.ctx, work.WorkSeg, { seg, unit: su })).includes('<span class="fl-segdetail fl-ttitle" title="npm test">跑一遍测试</span>'));
  const bad = await mutantOf('harness/flow/work.js', '"fl-ttitle" : "fl-ttext"', '"fl-ttext" : "fl-ttext"');
  assert.ok(strip(draw(w.ctx, bad.WorkSeg, { seg, unit: su })).includes('<span class="fl-segdetail fl-ttext" title="npm test">跑一遍测试</span>'),
    '对照自己失效了：样式没变回等宽');
});

test('进行中的段：思考正流出——头上「正在思考 + 此刻想到的那一行」，类别词扫光', (t) => {
  watchErrors(t);
  const w = world([head('running'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }),
    think(2, '读到啦\n正在想下一行', true)], RUNNING);
  const [, cls, inner] = segHead(turnHtml(w));
  assert.equal(cls, 'fl-seg closed');
  assert.deepEqual(words(inner), [['fl-segword fl-flow', '正在思考']]);
  assert.ok(inner.includes('<span class="fl-segdetail fl-thview"><span class="fl-thsum">正在想下一行</span></span>'), '头里跟着最后一个非空行');
});

test('做完的段头写这一段的汇总（只列不为零的；修改按去重后的文件数；只有思考写「思考」）；想完了、下一条还没到也写汇总', (t) => {
  watchErrors(t);
  // 做完的回合过程收在「已工作」里（见下面那几条用例）：先点开，才看得到里面过程段的头
  const mk = (state, rows, extra) => {
    const w = world([head(state, extra), ask('看看'), ...rows], state === 'running' ? RUNNING : undefined);
    w.vm.mem.hist.set('t', true);
    return strip(turnHtml(w));
  };
  const sum = (html) => words(segHead(html)[2])[0][1];
  assert.equal(sum(mk('success', [tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Bash', 'success', { command: 'npm test' }),
    tool(3, 'Edit', 'success', { file_path: '/p/a.py', old_string: 'a', new_string: 'b' }),
    tool(4, 'Edit', 'success', { file_path: '/p/c.py', old_string: 'a', new_string: 'b' }), said(5, '好')])),
  '已查阅 1 项，已执行 1 命令，已修改 2 文件');
  assert.equal(sum(mk('success', [tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Edit', 'success', { file_path: '/p/a.py', old_string: 'a', new_string: 'b' }),
    tool(3, 'Edit', 'success', { file_path: '/p/a.py', old_string: 'c', new_string: 'd' }), said(4, '好')])), '已查阅 1 项，已修改 1 文件', '同一个文件改两处算一个');
  assert.equal(sum(mk('success', [tool(1, 'Grep', 'success', { pattern: 'x' }), tool(2, 'Glob', 'success', { pattern: '*.py' }), said(3, '好')])),
    '已查阅 2 项', '只有查阅的段：按条数');
  assert.equal(sum(mk('success', [tool(1, 'Bash', 'success', { command: 'npm test' }), tool(2, 'Bash', 'success', { command: 'npm run build' }), said(3, '好')])), '已执行 2 命令');
  assert.equal(sum(mk('running', [tool(1, 'Read', 'success', { file_path: '/p/a.py' }), think(2, '想完了', false)])), '已查阅 1 项',
    '想完了、下一条还没到：写汇总（思考不计）');
  assert.equal(sum(mk('success', [think(1, '先想', false), think(2, '再想', false), said(3, '好')])), '思考');
});

test('被停的回合过程也收起（用户拍板「停止时，会话的全部执行过程都展开了，不要展开」）：收进「已工作」、点开之后头写「已停止」；出错的回合过程摊开给人看、头写「执行出错」；被停的回合里流到一半的思考不再写「正在思考」', async (t) => {
  watchErrors(t);
  const mk = (state, extra) => world([head(state, extra), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), think(2, '想了一半', true),
    R('t', 'marker', T0 + 3000, { mkind: 'interrupted', text: '已中断回复' })]);
  const stopped = mk('cancelled');
  const su = stopped.units()[0];
  const sh = strip(turnHtml(stopped));
  assert.ok(sh.includes('<div class="fl-hist closed" data-fl-hist="t"><button type="button" class="fl-seghead fl-histhead" data-fl-histhead="t">'
    + '<span class="fl-segword">已工作</span>'), '被停的回合：过程收进「已工作」，只有一行头');
  assert.equal((sh.match(/ class="fl-seg[ "]/g) || []).length, 0, '过程段一个都没摊在外面');
  assert.equal((sh.match(/正在思考/g) || []).length, 0, '流到一半的思考不写正在思考');
  // 点开「已工作」：过程段在里面、自己还收着，头上的状态词写明停在那儿
  stopped.vm.mem.hist.set('t', true);
  const opened = strip(turnHtml(stopped));
  const [, cls, inner] = segHead(opened);
  assert.equal(cls, 'fl-seg closed', '「已工作」摊开之后过程段自己还是收着的');
  assert.deepEqual(words(inner), [['fl-segword', '已停止 · 已查阅 1 项']]);
  // 摊开的过程里，流到一半的那一行写定稿的说法
  const flat = strip(draw(stopped.ctx, work.WorkSeg, { seg: segOf(su), unit: su }));
  assert.equal((flat.match(/正在思考/g) || []).length, 0, '流到一半的思考不写正在思考');
  assert.ok(flat.includes('<span class="fl-segword">已停止 · 已查阅 1 项</span>'),
    '过程段的头写「已停止」加这一段的汇总（回合不在跑了，就不写正在思考）、不带扫光');
  const tail = su.tail[0];
  assert.ok(opened.endsWith('<div class="fl-mark stop" data-row="r' + tail.rowId + '" title="已中断回复"><span>已停止</span></div></section>'),
    '回合尾上有痕迹行（原文留着给悬停看）——收着的时候也在');
  const failed = world([head('error'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Bash', 'error', { command: 'x' })]);
  const fh = strip(turnHtml(failed));
  assert.deepEqual(words(segHead(fh)[2]), [['fl-segword', '执行出错 · 已查阅 1 项，已执行 1 命令']]);
  assert.equal(segHead(fh)[1], 'fl-seg', '出错的回合：过程摊开');
  assert.equal((fh.match(/正在执行/g) || []).length, 0, '出错的行也不写进行中的说法');
  // 思考行自己也一样：摊开的过程里，流到一半的那一行写定稿的说法
  assert.equal((strip(draw(stopped.ctx, work.ThinkRow, { item: su.items[0].items.find((x) => x.type === "think"), unit: su })).match(/正在思考|fl-flow/g) || []).length, 0,
    '思考行不写正在思考、不带扫光');
  // 对照一：段头不看回合停没停——被停的回合里流到一半的思考还写「正在思考」
  const running = await mutantOf('harness/flow/work.js', 'const live = unit.running ? segLive(seg) : null;', 'const live = segLive(seg);');
  const seg = segOf(su);
  assert.deepEqual(words(strip(draw(stopped.ctx, running.WorkSeg, { seg, unit: su })))[0], ['fl-segword fl-flow', '正在思考'],
    '对照自己失效了：不看回合在不在跑时写成了正在思考');
  // 对照二：头里不写「已停止」的前缀
  const plain = await mutantOf('harness/flow/toolmeta.js',
    "const bad = !seg.tail ? '' : (unit.stopped ? '已停止 · ' : (unit.state === 'error' ? '执行出错 · ' : ''));", "const bad = '';");
  assert.equal(plain.workSummary(seg, su), '已查阅 1 项', '对照自己失效了：不写前缀时汇总函数只剩汇总');
  // 对照三：思考行不看回合在不在跑——被停的回合里它还写「正在思考」
  const live = await mutantOf('harness/flow/work.js', 'const on = item.streaming === true && !!(unit && unit.running);',
    'const on = item.streaming === true;');
  assert.ok(strip(draw(stopped.ctx, live.ThinkRow, { item: su.items[0].items.find((x) => x.type === "think"), unit: su })).includes('<span class="fl-thword fl-flow">正在思考</span>'),
    '对照自己失效了：不看回合在不在跑时写成了正在思考');
});

test('出错的回合在尾巴上留一条痕迹写明原因（原因记在回合头上，基座随后打出来的原始输出没有回合号、不画）：有原因才留、收着过程时也在；做完 / 在跑 / 被停的不留', async (t) => {
  watchErrors(t);
  const why = '上游回 403：密钥无效';
  const failed = world([head('error', { err: why }), ask('看看'), said(1, '说了一半')]);
  const u = failed.units()[0];
  const mark = u.tail[u.tail.length - 1];
  assert.deepEqual([mark.kind, mark.mkind, mark.text, mark.rowId], ['marker', 'error', why, u.header.rowId],
    '痕迹行贴着这一回合：行号借回合头的，原文是头上的原因');
  const html = strip(turnHtml(failed));
  assert.ok(html.endsWith('<div class="fl-mark err" data-row="r' + mark.rowId + '" title="' + why + '"><span>出错 · ' + why + '</span></div></section>'),
    '画在回合尾：图标行「出错 · 原因」，悬停是原文');
  // 原因很长：画出来的那行截短，悬停里是全文
  const long = '行'.repeat(260);
  const big = world([head('error', { err: long }), ask('看看')]);
  const bigHtml = strip(turnHtml(big));
  assert.ok(bigHtml.includes('<span>出错 · ' + '行'.repeat(200) + '…</span>'), '超长截到 200 字加省略号');
  assert.ok(bigHtml.includes('title="' + long + '"'), '悬停里是全文');
  // 没带原因的不留痕：子代理窗格的头行就没有原因字段（那里已经有「执行失败」的状态词，不再多一行兜底文案）。
  // 标记行自己 defensive：真给了一条没文字的出错标记，写兜底的那句
  const bare = world([head('error'), ask('看看')]);
  assert.deepEqual(bare.units()[0].tail, [], '没带原因：尾巴上什么都没有');
  const bareLine = strip(draw(world([]).ctx, bits.MarkRow, { row: { rowId: 1, kind: 'marker', mkind: 'error', text: '' } }));
  assert.equal(bareLine, '<div class="fl-mark err" data-row="r1" title=""><span>出错 · 回合没有正常结束</span></div>', '标记行给了没文字的：写兜底的那句');
  // 没出错的不留：做完的、在跑的都没有；被停的留的是中断痕迹，不写出错
  for (const state of ['success', 'running']) {
    assert.deepEqual(world([head(state), ask('看看'), said(1, '好')]).units()[0].tail, [], state + '：尾巴上什么都没有');
  }
  const stopped = world([head('cancelled'), ask('看看'), R('t', 'marker', T0 + 3000, { mkind: 'interrupted', text: '已中断回复' })]);
  assert.deepEqual(stopped.units()[0].tail.map((r) => r.mkind), ['interrupted'], '被停的回合：只有中断痕迹');
  // 对照（变异）：出错不留痕——这一轮看着只是没了下文
  const noMark = await mutantOf('harness/flow/model.js', "if (unit.state === 'error' && unit.header && unit.header.err) {", 'if (false) {');
  const gone = noMark.buildUnits([head('error', { err: why }), ask('看看'), said(1, '说了一半')], {}, T0)[0];
  assert.deepEqual(gone.tail, [], '变异体：尾巴上什么都没有');
  // 对照（变异）：标记行不认出错这一种——模型给了也不画
  const noDraw = await mutantOf('harness/flow/bits.js', '} else if (k === "error") {', '} else if (false) {');
  assert.equal(strip(draw(world([]).ctx, noDraw.MarkRow, { row: mark })), '', '变异体：出错这一行没画');
});

test('段点开才装条目；做完却一句正文都没有的回合过程默认摊开；文字太多的段标成重段（不做高度动画）', async (t) => {
  watchErrors(t);
  const w = world([head('success'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Bash', 'success', { command: 'npm test' }), said(3, '好')]);
  const u = w.units()[0];
  const seg = segOf(u);
  assert.ok(strip(turnHtml(w)).includes('<div class="fl-hist closed" data-fl-hist="t"><button'), '做完、有正文：过程收在「已工作」里');
  w.vm.mem.hist.set('t', true);
  assert.equal(strip(turnHtml(w)).includes('<div class="fl-segin"></div>'), true, '点开「已工作」：里面的过程段还收着、不装');
  w.vm.mem.open.set(seg.key, true);
  const open = strip(turnHtml(w));
  assert.equal((open.match(/ class="fl-tool" data-row="r\d+"/g) || []).length, 2, '再点开过程段：两条都在');
  assert.equal(open.includes('fl-seg closed'), false);
  const quiet = world([head('success'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Bash', 'success', { command: 'npm test' })]);
  assert.equal(segHead(turnHtml(quiet))[1], 'fl-seg', '做完却一句正文都没有：摊开');
  const heavy = world([head('success'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(2, 'Bash', 'success', { command: 'npm test' }, { output: 'x'.repeat(6100) }), said(3, '好')]);
  heavy.vm.mem.hist.set('t', true);
  assert.equal(segHead(turnHtml(heavy))[1], 'fl-seg closed heavy', '有正文的做完回合：点开「已工作」后过程段收着，并标成重段');
  // 对照一：收着的段也装条目。拿一个没收开的现场直接画过程段（它不经过「已工作」那一层），先证明没收开的确实不装
  const shutW = world([head('success'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(2, 'Bash', 'success', { command: 'npm test' }), said(3, '好')]);
  const su = shutW.units()[0];
  assert.equal(strip(draw(shutW.ctx, work.WorkSeg, { seg: segOf(su), unit: su })).includes('<div class="fl-segin"></div>'), true, '前提：没收开的过程段不装');
  const stuffed = await mutantOf('harness/flow/work.js',
    'children: ever.current ? seg.items.map((it) => /* @__PURE__ */ jsx(WorkItem, { it, unit }, it.key)) : null',
    'children: seg.items.map((it) => /* @__PURE__ */ jsx(WorkItem, { it, unit }, it.key))');
  assert.equal(strip(draw(shutW.ctx, stuffed.WorkSeg, { seg: segOf(su), unit: su })).includes('<div class="fl-segin"></div>'), false, '对照自己失效了：收着也装了');
  // 对照二：不标重段
  const lite = await mutantOf('harness/flow/work.js', 'segChars(seg) > HEAVY_CHARS ? " heavy" : ""', '""');
  const hu = heavy.units()[0];
  assert.equal(strip(draw(heavy.ctx, lite.WorkSeg, { seg: segOf(hu), unit: hu })).includes('fl-seg heavy'), false, '对照自己失效了：不标重段');
});

// ---- 回合整体的「已工作」 ----

test('回合整体的「已工作」：做完、有结论的回合默认收成一行头（已工作、时长，没有图标），中间说的话与过程都收在里面、只留结论在外面；点头展开，里面的过程段各收各的', async (t) => {
  watchErrors(t);
  const rows = () => [head('success', { activeMs: 65000 }), ask('看看'), said(1, '中间说明'), tool(2, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(3, 'Edit', 'success', { file_path: '/p/b.py', old_string: 'a', new_string: 'b' }), said(4, '结论')];
  const w = world(rows());
  const u = w.units()[0];
  const mid = u.items.find((x) => x.type === 'text' && x !== u.final);
  const shut = strip(turnHtml(w));
  assert.ok(shut.includes('<div class="fl-hist closed" data-fl-hist="t"><button type="button" class="fl-seghead fl-histhead" data-fl-histhead="t">'
    + '<span class="fl-segword">已工作</span><span class="fl-segdetail">1 分 5 秒</span></button>'
    + '<div class="fl-histbody"><div class="fl-histin"></div></div></div>'), '收着：只有一行头（已工作 + 回合用了多久），里面一个条目都不装');
  const headSvg = (turnHtml(w).match(/<button[^>]*data-fl-histhead="t">([\s\S]*?)<\/button>/) || [null, ''])[1].match(/<svg/g) || [];
  assert.equal(headSvg.length, 1, '头里只有一枚折叠箭头，没有图标（用户拍板「zcode的已工作，前面没有笔状svg图标」）');
  assert.deepEqual([shut.includes('中间说明'), shut.includes('已读取'), shut.includes('已编辑')], [false, false, false], '中间说的话与过程都不在外面');
  assert.ok(shut.includes('<div class="fl-row fl-text" data-row="r' + u.final.row.rowId + '"><div class="fl-md"><p>结论</p></div>'), '只留结论在外面');
  assert.equal(shut.includes('data-hg-rewind'), false, '最新一条回复（最后一回合的结论）之后没有可删的回合：不出回滚钮');
  // 点开：中间说的话与过程段都在里面；过程段自己还收着
  w.vm.mem.hist.set('t', true);
  const open = strip(turnHtml(w));
  assert.ok(open.includes('<div class="fl-hist" data-fl-hist="t"><button type="button" class="fl-seghead fl-histhead" data-fl-histhead="t">'), '点开：不带 closed');
  assert.ok(open.includes('<div class="fl-histin"><div class="fl-row fl-text" data-row="r' + mid.row.rowId + '"><div class="fl-md"><p>中间说明</p></div></div>'
    + '<div class="fl-seg closed"'), '中间说的话排在最前，后面是过程段');
  assert.equal((open.match(/ class="fl-seg closed"/g) || []).length, 1, '过程段各收各的：外层摊开了它还是收着的');
  // 里面条目超过一打的标成重的（不做高度动画，理由同过程段）；恰好一打不标
  const many = (n) => [head('success', { activeMs: 65000 }), ask('看看'),
    ...Array.from({ length: n }, ( _, i) => tool(i + 1, 'mcp__demo__ping', 'success', { n: i + 1 })), said(99, '结论')];
  assert.ok(strip(turnHtml(world(many(13)))).includes('<div class="fl-hist closed heavy" data-fl-hist="t">'), '十三条：重的');
  assert.ok(strip(turnHtml(world(many(12)))).includes('<div class="fl-hist closed" data-fl-hist="t">'), '恰好一打：不重');
  // 对照一：做完的也不收
  const flat = await mutantOf('harness/flow/turn.js', '  const open = !foldable || histOpen(vm.mem, unit, sub);\n', '  const open = true;\n');
  const shutW = world(rows());
  assert.equal(strip(draw(shutW.ctx, flat.Turn, { unit: shutW.units()[0] })).includes('fl-hist closed'), false, '对照自己失效了：做完的回合也摊着');
  // 对照二：收着的也装条目
  const stuffed = await mutantOf('harness/flow/turn.js',
    'children: ever.current ? items.map((it) => /* @__PURE__ */ jsx(TurnItem, { it, unit }, it.key)) : null',
    'children: items.map((it) => /* @__PURE__ */ jsx(TurnItem, { it, unit }, it.key))');
  assert.equal(strip(draw(shutW.ctx, stuffed.Turn, { unit: shutW.units()[0] })).includes('<div class="fl-histin"></div>'), false, '对照自己失效了：收着也装了');
  // 对照三：头里不写时长
  const noTime = await mutantOf('harness/flow/turn.js', 'children: durationText(elapsedMs(unit, 0))', 'children: null');
  assert.equal(strip(draw(shutW.ctx, noTime.Turn, { unit: shutW.units()[0] })).includes('<span class="fl-segdetail">1 分 5 秒</span>'), false,
    '对照自己失效了：头里没有时长');
  // 对照四：不标重
  const lite = await mutantOf('harness/flow/turn.js', '(foldable && unit.histCount > HIST_HEAVY ? " heavy" : "")', '""');
  const fat = world(many(13));
  assert.equal(strip(draw(fat.ctx, lite.Turn, { unit: fat.units()[0] })).includes('fl-hist closed heavy'), false, '对照自己失效了：不标重');
});

test('「已工作」收不起来的时候不带样式：在跑、出了事、没有结论的回合没有头，条目都还在；被续话的气泡隔成几段时头只有第一段有；子代理窗格里一律摊开', async (t) => {
  watchErrors(t);
  const bare = (rows, state) => strip(turnHtml(world(rows, state)));
  const open_ = '<div class="fl-hist bare" data-fl-hist="t"><div class="fl-histbody"><div class="fl-histin"><';
  const run = bare([head('running'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), said(2, '先说一句')], RUNNING);
  assert.ok(run.includes(open_ + 'div class="fl-tool" data-row="r'), '在跑：不收、没有头，条目都还在');
  assert.ok(run.includes('<p>先说一句</p>'), '说过的话各成一行');
  // 先说话、后干活的：活都在最后一条正文之后，本来就不进「已工作」，照旧直接摊在回合里
  const later = bare([head('running'), ask('看看'), said(1, '先说一句'), tool(2, 'Read', 'success', { file_path: '/p/a.py' })], RUNNING);
  assert.equal(later.includes('fl-hist'), false, '最后一条正文之后的过程不进「已工作」');
  const err = bare([head('error'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(2, 'Bash', 'error', { command: 'x' }), said(3, '说了一半')]);
  assert.ok(err.includes(open_), '出了事：不收');
  assert.ok(err.includes('<div class="fl-tool fail" data-row="r'), '出错的工具行照样摊在外面、标红');
  assert.ok(err.includes('<p>说了一半</p>'), '已有的正文各成一行');
  const quiet = bare([head('success'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), tool(2, 'Bash', 'success', { command: 'npm test' })]);
  assert.ok(quiet.includes('<div class="fl-hist bare"'), '没有结论：不收');
  assert.equal((run + err + quiet).includes('fl-histhead'), false, '三种都没有头');
  // 续话的气泡留在原位，把「已工作」隔成两段：头只在第一段；点头两段同开同合
  const w = world([head('success', { activeMs: 65000 }), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), ask('继续'),
    tool(2, 'Bash', 'success', { command: 'npm test' }), said(3, '结论')]);
  const again = w.units()[0].items.find((x) => x.type === 'user');
  const two = strip(turnHtml(w));
  assert.equal((two.match(/ class="fl-hist closed"/g) || []).length, 2, '两段都收着');
  assert.equal((two.match(/data-fl-histhead="/g) || []).length, 1, '头只有第一段有');
  assert.ok(two.includes('<div class="fl-row fl-user" data-row="r' + again.row.rowId + '" data-turn-hi="' + again.row.rowId + '" data-rtext="继续">'),
    '续话的气泡在两段之间、留在原位');
  w.vm.mem.hist.set('t', true);
  assert.equal((strip(turnHtml(w)).match(/ class="fl-hist closed"/g) || []).length, 0, '点头：两段同开');
  // 子代理窗格：那个窗格是点开来看它干了什么的，过程就是主体——一律摊开，结论上也没有「展开过程」那颗按钮
  const done = world([head('success', { activeMs: 65000 }), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), said(2, '结论')]);
  const sub = strip(draw(withSub(done.ctx), turn.Turn, { unit: done.units()[0] }));
  assert.ok(sub.includes('<div class="fl-hist bare"'), '窗格里不收');
  assert.ok(sub.includes('已读取'), '过程直接看得到');
  assert.equal(sub.includes('data-fl-collapse'), false, '结论上没有「展开过程」那颗按钮');
  // 对照一：收不起来的也收
  const force = await mutantOf('harness/flow/turn.js', '  const open = !foldable || histOpen(vm.mem, unit, sub);\n', '  const open = false;\n');
  const ru = world([head('running'), ask('看看'), tool(1, 'Read', 'success', { file_path: '/p/a.py' }), said(2, '先说一句')], RUNNING);
  assert.ok(strip(draw(ru.ctx, force.Turn, { unit: ru.units()[0] })).includes('<div class="fl-hist bare closed" data-fl-hist="t">'),
    '对照自己失效了：在跑的也收起来了');
  // 对照二：子代理窗格里也按会话流的规矩收
  const anyWhere = await mutantOf('harness/flow/turn.js',
    '  const foldable = histFoldable(unit, sub);\n  const open = !foldable || histOpen(vm.mem, unit, sub);\n',
    '  const foldable = histFoldable(unit);\n  const open = !foldable || histOpen(vm.mem, unit, sub);\n');
  assert.equal(strip(draw(withSub(done.ctx), anyWhere.Turn, { unit: done.units()[0] })).includes('fl-hist bare'), false,
    '对照自己失效了：窗格里也按会话流的规矩来了');
});

// ---- 用户气泡 ----

test('用户气泡是纯文字：消息里的标记不成标签；超过 300 字先折叠，点开换「收起」；恰好 300 字或只多空白的不折', async (t) => {
  watchErrors(t);
  const bubble = (w) => strip(draw(w.ctx, items.UserBubble, { row: w.units()[0].user }));
  const plain = world([head('success'), ask('<b>加粗</b> & <img src=x onerror=alert(1)>'), said(1, '好')]);
  assert.ok(bubble(plain).includes('<div class="fl-bubble">&lt;b&gt;加粗&lt;/b&gt; &amp; &lt;img src=x onerror=alert(1)&gt;</div>'), '标记原样成文字');
  assert.equal(bubble(plain).includes('<b>'), false, '没有成标签');
  assert.ok(bubble(plain).includes('data-rtext="&lt;b&gt;加粗&lt;/b&gt; &amp; &lt;img src=x onerror=alert(1)&gt;"'), '发送用的数据位记着原文');
  const long = world([head('success'), ask('字'.repeat(301))]);
  assert.match(bubble(long), /^<div class="fl-row fl-user longfold" /);
  assert.ok(bubble(long).includes('<button type="button" class="fl-fold" data-fl-fold="1">展开全文 ▾</button>'), '超了出展开全文');
  long.vm.mem.fold.add(long.units()[0].user.rowId);
  assert.match(bubble(long), /^<div class="fl-row fl-user longfold open" /);
  assert.ok(bubble(long).includes('>收起 ▴</button>'), '点开换收起');
  for (const [label, txt] of [['恰好 300 字', '字'.repeat(300)], ['301 个字符里只多出空白', '字'.repeat(300) + ' \n\n ']]) {
    const w = world([head('success'), ask(txt)]);
    assert.match(bubble(w), /^<div class="fl-row fl-user" /, label + '：不折');
    assert.equal(bubble(w).includes('fl-fold'), false);
  }
  // 对照：按原长度算、不去空白
  const bad = await mutantOf('harness/flow/items.js', 'const long = text.trim().length > FOLD_CHARS;', 'const long = text.length > FOLD_CHARS;');
  const w = world([head('success'), ask('字'.repeat(300) + ' \n\n ')]);
  assert.match(strip(draw(w.ctx, bad.UserBubble, { row: w.units()[0].user })), /^<div class="fl-row fl-user longfold" /,
    '对照自己失效了：不去空白时只多空白的也折了');
});

test('带附件的用户消息出附件片，重发用的数据位记着清单；复制、重发、编辑三颗只出现在会话流里，子代理窗格里没有', async (t) => {
  watchErrors(t);
  const w = world([head('success'), ask('带附件', { files: ['a.txt'], images: ['i.png'] })]);
  const html = strip(draw(w.ctx, items.UserBubble, { row: w.units()[0].user }));
  // 图片片是缩略图卡片（图直接铺出来，文件名走 title），文件片仍是带图标的 pill
  assert.equal(strip(html).includes('<div class="fl-atts">'
    + '<span class="hg-att-mini hg-att-pic" data-img="/api/harness/file?path=i.png" title="i.png">'
    + '<span class="hg-att-thumbw"><span class="hg-att-ico"></span>'
    + '<img class="hg-att-thumb" src="/api/harness/file?path=i.png" alt="" loading="lazy" data-name="i.png" title="i.png"></span>'
    + '</span>'
    + '<span class="hg-att-mini"> a.txt</span></div><div class="fl-bubble">带附件</div>'), true,
    '附件片在前、气泡在后；图片片是缩略图卡片，文件片不带看图地址');
  assert.ok(html.includes('data-rtext="带附件"'), '发送原文');
  assert.deepEqual([...html.matchAll(/<button type="button" title="([^"]+)"/g)].map((m) => m[1]).slice(-3), ['复制', '重新发送', '编辑后重发'],
    '三颗操作钮：复制 / 重发 / 编辑（按 title 认）');
  const bare = world([head('success'), ask('没有附件')]);
  const bh = strip(draw(bare.ctx, items.UserBubble, { row: bare.units()[0].user }));
  assert.equal(bh.includes('fl-atts'), false);
  // 只发图/文件、一个字都没打：没有空气泡（那会是一块空白），附件片就是这条的全部内容；
  // 行上仍标 fl-user（复制/重发/编辑三颗照旧可用），另标 no-bubble 收掉行距
  const only = world([head('success'), ask('', { images: ['i.png'] })]);
  const oh = strip(draw(only.ctx, items.UserBubble, { row: only.units()[0].user }));
  assert.equal(/^<div class="fl-row fl-user no-bubble" /.test(oh), true, '纯附件：行标 no-bubble');
  assert.equal(oh.includes('fl-bubble'), false, '纯附件：没有气泡');
  assert.equal(oh.includes('fl-atts'), true, '纯附件：附件片照出');
  assert.ok(oh.includes('fl-acts') && oh.includes('title="重新发送"'), '纯附件：操作栏还在');
  // 对照：没打字也画气泡，就是一块空白
  const air = await mutantOf('harness/flow/items.js', 'text.trim() ? /* @__PURE__ */ jsx("div", { className: "fl-bubble", children: text }) : null,', '/* @__PURE__ */ jsx("div", { className: "fl-bubble", children: text }),');
  assert.equal(strip(draw(only.ctx, air.UserBubble, { row: only.units()[0].user })).includes('fl-bubble'), true,
    '对照自己失效了：纯附件还是画了空气泡');
  const sub = strip(draw(withSub(w.ctx), items.UserBubble, { row: w.units()[0].user }));
  assert.equal(strip(sub).includes('fl-acts'), false, '子代理窗格里：派给它的任务，没有复制 / 重发 / 编辑');
  assert.ok(sub.includes('<div class="fl-atts">'), '附件片照出');
  // 对照：子窗格里也出操作钮
  const bad = await mutantOf('harness/flow/items.js', 'sub ? null : /* @__PURE__ */ jsxs("div", { className: "fl-acts", children: [',
    '/* @__PURE__ */ jsxs("div", { className: "fl-acts", children: [');
  assert.equal(strip(draw(withSub(w.ctx), bad.UserBubble, { row: w.units()[0].user })).includes('title="重新发送"'), true, '对照自己失效了：子窗格里也出了');
});

// ---- 正文行与操作栏 ----

test('实跑的模型只写模型名本身：行上带着供应方标识的写法（fc-<方案的标签>/模型名）不上行头', async (t) => {
  watchErrors(t);
  const rows = () => [head('success'), R('t', 'assistant_text', T0 + 2000, { text: '结论', model: 'fc-90fd8f044d/glm-5.3[1m]' })];
  const w = world(rows());
  const u = w.units()[0];
  const item = u.items.find((x) => x.type === 'text');
  const html = strip(draw(w.ctx, items.TextRow, { item, unit: u, isLast: true }));
  assert.ok(html.includes('<span class="fl-model">glm-5.3</span>'), html.slice(html.indexOf('fl-acts')));
  assert.equal(html.includes('fc-90fd8f044d'), false);
  // 对照（内存里改坏那一处、不落盘）：不还原的话供应方标识上了行头
  const bad = await mutantOf('harness/flow/items.js', 'const name = _hgModelName(txt(row.model)).split("[")[0];',
    'const name = txt(row.model).split("[")[0];');
  const w2 = world(rows());
  const u2 = w2.units()[0];
  const badHtml = strip(draw(w2.ctx, bad.TextRow, { item: u2.items.find((x) => x.type === 'text'), unit: u2, isLast: true }));
  assert.ok(badHtml.includes('<span class="fl-model">fc-90fd8f044d/glm-5.3</span>'), '变异体：供应方标识上了行头');
});

test('正文各成一行、不进过程段（做完后中间说的话随「已工作」收起）；只有结论带操作栏（复制、回滚到这里、展开 / 收起本回合的过程、实跑的模型、完成时刻），最新一条回复不出回滚', async (t) => {
  watchErrors(t);
  const w = world([head('success'), ask('看看'), said(1, '中间说明'), tool(2, 'Read', 'success', { file_path: '/p/a.py' }),
    tool(3, 'Grep', 'success', { pattern: 'x' }), said(4, '结论' + 'x'.repeat(80), { model: 'glm-5[1m]' }),
    R('t2', 'turn_header', T0 + 30000, { state: 'success', origin: 'userInput', startedAt: T0 + 30000, endedAt: T0 + 31000 }),
    R('t2', 'user_input', T0 + 30010, { text: '继续', files: [], images: 0 }),
    R('t2', 'assistant_text', T0 + 30500, { text: '后续结论', model: 'm' })]);
  const u = w.units()[0];
  const texts = u.items.filter((x) => x.type === 'text');
  const row = (item, isLast, mod, unit) => strip(draw(w.ctx, (mod || items).TextRow, { item, unit: unit || u, isLast }));
  assert.equal(row(texts[0], false), '<div class="fl-row fl-text" data-row="r' + texts[0].row.rowId + '"><div class="fl-md"><p>中间说明</p></div></div>',
    '中间说明：只有正文');
  const final = row(texts[1], true);
  const acts = '<div class="fl-acts"><button class="h-acopy" type="button" title="复制"></button>'
    + '<button type="button" data-hg-rewind="" title="回滚到这里"></button>'
    + '<button type="button" class="wide" data-fl-collapse="1" title="展开过程本回合的过程">展开过程</button>'
    + '<span class="fl-model">glm-5</span><time>\\d\\d:\\d\\d</time></div></div>';
  assert.match(final, new RegExp('^<div class="fl-row fl-text can-rewind" data-row="r' + texts[1].row.rowId
    + '"><div class="fl-md"><p>结论x{80}</p></div>' + acts + '$'),
    '结论：回滚资格、复制、回滚、展开过程、实跑的模型（去掉窗口后缀）、完成时刻');
  assert.equal(strip(turnHtml(w)).includes('中间说明'), false, '做完的回合：中间说明收在「已工作」里，留在外面的只有结论');
  w.vm.mem.hist.set('t', true);
  assert.ok(strip(turnHtml(w)).includes('<p>中间说明</p>'), '点开「已工作」：中间说明出来了');
  assert.ok(row(texts[1], true).includes('title="收起过程本回合的过程">收起过程</button>'), '本回合的过程摊开着：按钮换字');
  assert.equal(row(texts[0], false).includes('fl-acts'), false, '中间说明始终没有操作栏');
  // 纯说话的回合：结论没有「展开过程」那颗按钮；它后面还有回合时回滚按钮在
  const chat = world([head('success'), ask('你好'), said(1, '你好呀'),
    R('t2', 'turn_header', T0 + 30000, { state: 'success', origin: 'userInput', startedAt: T0 + 30000, endedAt: T0 + 31000 }),
    R('t2', 'user_input', T0 + 30010, { text: '继续', files: [], images: 0 })]);
  const cu = chat.units()[0];
  const chatHtml = strip(draw(chat.ctx, items.TextRow, { item: itemOf(cu, 'text'), unit: cu, isLast: true }));
  assert.equal(chatHtml.includes('data-fl-collapse'), false, '没有过程就没有那颗按钮');
  assert.ok(chatHtml.includes('data-hg-rewind'), '回滚还在');
  // 最新一条回复（最后一个回合的结论）不出回滚
  const only = world([head('success'), ask('你好'), said(1, '你好呀')]);
  const ou = only.units()[0];
  const onlyHtml = strip(draw(only.ctx, items.TextRow, { item: itemOf(ou, 'text'), unit: ou, isLast: true }));
  assert.equal(onlyHtml.includes('data-hg-rewind'), false, '最后一回合之后没有可删的：不出回滚');
  assert.equal(onlyHtml.includes('can-rewind'), false);
  assert.ok(onlyHtml.includes('h-acopy'), '复制还在');
  // 对照一条：不看是不是最后一回合——最新回复也出回滚（与「回滚到这里」语义不符）
  const badLast = await mutantOf('harness/flow/items.js', 'const rewind = done && !sub && !(lastTurn && lastTurn.key === unit.key);',
    'const rewind = done && !sub;');
  assert.ok(strip(draw(only.ctx, badLast.TextRow, { item: itemOf(only.units()[0], 'text'), unit: only.units()[0], isLast: true })).includes('data-hg-rewind'), '对照自己失效了：最新回复也出了回滚');
  const always = await mutantOf('harness/flow/items.js', 'const done = isLast && !unit.running;', 'const done = isLast;');
  const run = world([head('running'), ask('看看'), said(1, '在跑时说的话')], RUNNING);
  assert.equal(strip(draw(run.ctx, always.TextRow, { item: itemOf(run.units()[0], 'text'), unit: run.units()[0], isLast: true })).includes('fl-acts'), true,
    '对照自己失效了：在跑也出操作栏');
  const never = await mutantOf('harness/flow/items.js', 'const shown = histOpen(vm.mem, unit, sub);', 'const shown = false;');
  assert.equal(row(texts[1], true, never).includes('>收起过程</button>'), false, '对照自己失效了：不看开合时按钮不换字');
});

test('回合在跑：结论位置是运行指示、正文不带操作栏；逐字流出中的正文也画——按块稳定（稳定下来的与还在长的各一个容器），不会画成用户气泡', async (t) => {
  watchErrors(t);
  const FULL = '第一段\n\n第二段\n\n第三段\n\n第四段的一半';
  const w = world([head('running'), ask('看看'), said(1, '在跑时说的话'), said(2, FULL, { streaming: true })], RUNNING);
  const html = strip(turnHtml(w));
  assert.equal((html.match(/ class="fl-row fl-user"/g) || []).length, 1, '只有开口的那一个气泡');
  assert.equal((html.match(/ class="fl-row fl-text"/g) || []).length, 2, '在跑时说的那句与流出中的正文各是一行正文');
  assert.ok(html.includes('<div class="fl-row fl-text" data-row="r'), '在跑的正文没有操作栏的资格');
  // 流出中的那一行：外面是按块稳定的那个正文容器，里面装稳定部分的那个容器（这里一个块）、还在长的一个容器；没有操作栏，
  // 后面就是运行指示。这里一次给的是全文（静态渲染只有第一拍）：最后一块之前的三个段落一次并进稳定部分、合成一个块
  const at = html.indexOf('<div class="fl-md fl-md-stream">');
  assert.ok(at > 0, '流出中的正文外面是按块稳定的那个容器');
  const body = html.slice(at, html.indexOf('<div class="fl-live">', at));
  assert.equal(body, '<div class="fl-md fl-md-stream"><div class="fl-md-done"><div class="fl-md-part"><p>第一段\n\n第二段\n\n第三段\n\n</p></div></div>'
    + '<div class="fl-md-part"><p>第四段的一半</p></div></div></div>');
  assert.equal(html.includes('fl-acts"></div><div class="fl-live">'), false);
  assert.ok(/<\/div><\/div><\/div><div class="fl-live">/.test(html), '正文后面就是运行指示（没有操作栏）');
  // 定稿之后整段渲染一次，回到原来那一个容器里：与定格态一样
  const fin = strip(turnHtml(world([head('success'), ask('看看'), said(1, '在跑时说的话'), said(2, FULL)])));
  assert.ok(fin.includes('<div class="fl-md"><p>' + FULL + '</p></div>'), '定稿：整段在原来那一个容器里');
  assert.equal(fin.includes('fl-md-stream'), false, '定稿之后不再按块分容器');
  // 对照：流出中的不画
  const none = await mutantOf('harness/flow/turn.js', '    return /* @__PURE__ */ jsx(TextRow, { item: it, unit, isLast });\n  }\n  if (it.type === "user")',
    '    return it.streaming ? null : /* @__PURE__ */ jsx(TextRow, { item: it, unit, isLast });\n  }\n  if (it.type === "user")');
  assert.equal(strip(draw(w.ctx, none.Turn, { unit: w.units()[0] })).includes('第四段的一半'), false, '对照自己失效了：流出中也画了');
  // 对照：稳定下来的部分不画（整段都在还在长的那一个容器里）
  const flat = await mutantOf('harness/flow/items.js',
    'children: done.map((b) => /* @__PURE__ */ jsx(Html, { as: "div", className: "fl-md-part", html: b.html }, b.key))', 'children: null');
  const live = w.units()[0].items.find((x) => x.type === 'text' && x.streaming === true);
  const flatHtml = strip(draw(w.ctx, flat.TextRow, { item: live, unit: w.units()[0], isLast: true }));
  assert.equal((flatHtml.match(/ class="fl-md-part"/g) || []).length, 1, '对照自己失效了：稳定下来的部分也画成了自己的容器');
  assert.equal(flatHtml.includes('第一段'), false);
});

test('子代理窗格里的结论没有回滚、没有复制委托（复制在这里直接做）：回滚滚的是主会话', (t) => {
  watchErrors(t);
  const w = world([head('success'), ask('看看'), said(1, '结论')]);
  const u = w.units()[0];
  const html = strip(draw(withSub(w.ctx), items.TextRow, { item: itemOf(u, 'text'), unit: u, isLast: true }));
  assert.equal(html.includes('data-hg-rewind'), false, '没有回滚');
  assert.equal(html.includes('can-rewind'), false);
  assert.ok(html.includes('<button class="h-acopy" type="button" title="复制">'), '复制还在');
});

// ---- 待办、子代理、来源头、分割线、空会话 ----

test('待办条目：单独一行写「待办」、当前做到的那一条（进行中用「正在做某事」的说法）、做完了几条；点开是整张清单', async (t) => {
  watchErrors(t);
  const todo = () => tool(1, 'TodoWrite', 'success', { todos: [{ content: '做甲', activeForm: '正在做甲', status: 'in_progress' },
    { content: '做乙', status: 'completed' }, { content: '做丙', status: 'pending' }] });
  const w = world([head('success'), ask('看看'), todo(), said(2, '好')]);
  const it = itemOf(w.units()[0], 'todo');
  const shut = strip(draw(w.ctx, items.TodoRow, { item: it }));
  assert.ok(shut.startsWith('<div class="fl-tool fl-todoitem" data-row="r' + it.row.rowId + '"><button'), '单独成行');
  assert.ok(shut.includes('<span class="fl-tname">待办</span><span class="fl-ttext fl-todocur" title="正在做甲">正在做甲</span>'
    + '<span class="fl-stat fl-todocount">1/3</span>'), '行里三样');
  assert.equal(shut.includes('fl-tbody'), false, '收着');
  w.vm.mem.todo.add(it.key);
  const open = strip(draw(w.ctx, items.TodoRow, { item: it }));
  assert.ok(open.startsWith('<div class="fl-tool fl-todoitem open" '), '点开：行标成展开');
  assert.ok(open.endsWith('<div class="fl-tbody"><div class="fl-todo">'
    + '<div class="fl-todo-row in_progress"><span class="fl-todo-ico"></span><span class="fl-todo-txt">正在做甲</span></div>'
    + '<div class="fl-todo-row completed"><span class="fl-todo-ico"></span><span class="fl-todo-txt">做乙</span></div>'
    + '<div class="fl-todo-row pending"><span class="fl-todo-ico"></span><span class="fl-todo-txt">做丙</span></div>'
    + '</div></div></div>'), '整张清单：按状态各一行，进行中的用 activeForm');
  // 对照：进行中的那项不用 activeForm
  const bad = await mutantOf('harness/flow/items.js', 'children: txt(p.status === "in_progress" && p.active ? p.active : p.text)',
    'children: txt(p.text)');
  assert.equal(strip(draw(w.ctx, bad.TodoRow, { item: it })).includes('>做甲</span>'), true, '对照自己失效了：进行中的写回了 content');
});

test('子代理条目：单独一行——头像、名字（身份色）、这一趟在做什么；只有等待、失败、停止才写状态词；在跑的写实况', async (t) => {
  watchErrors(t);
  const AID = 'agentabcd1234';
  const mk = (sub) => {
    const w = world([head('success'), ask('看看'), tool(1, 'Task', 'success', { subagent_type: 'general-purpose', description: '去看看' }),
      ...(sub ? [R('t', 'subagent', T0 + 2000, Object.assign({ tid: 'call_1' }, sub))] : [])]);
    const it = itemOf(w.units()[0], 'agent');
    return { w, it };
  };
  const row = (x, mod) => strip(draw(x.w.ctx, (mod || items).AgentRow, { item: x.it }));
  const waiting = mk(null);
  assert.match(row(waiting), /^<div class="fl-agent" data-row="r\d+"><button/);
  assert.ok(row(waiting).includes('<span class="fl-facebox">'), '头像的壳');
  assert.ok(row(waiting).includes('<span class="fl-aname" style="color:#3C82F6">General Purpose</span>'), '名字按身份上色、照 ZCode 的写法');
  assert.ok(row(waiting).includes('<span class="fl-atext" title="去看看">去看看</span>'), '派它去做的事');
  assert.ok(row(waiting).includes('<span class="fl-tstate">等待中</span>'), '还没派出去：等待中');
  assert.ok(row(waiting).includes('data-fl-agent="call_1"'), '没有代理号：按调用号认');
  const run = mk({ status: 'running', childTopic: 'sub:' + AID, agentType: 'reviewer' });
  run.w.ctx.agents.put(AID, '正在读文件');
  assert.match(row(run), /^<div class="fl-agent run" /);
  assert.ok(row(run).includes('<span class="fl-aname" style="color:#EB4699">Reviewer</span>'), '名字换了颜色跟着换');
  assert.ok(row(run).includes('<span class="fl-atext" data-fl-alive="' + AID + '" title="正在读文件">正在读文件</span>'), '在跑：写它此刻在做什么');
  assert.ok(row(run).includes('<span class="fl-tstate"></span>'), '在跑不写状态词');
  const done = mk({ status: 'success', childTopic: 'sub:' + AID, agentType: 'reviewer' });
  assert.ok(row(done).includes('<span class="fl-tstate"></span>'), '做完不写状态词');
  assert.equal(row(done).includes(' fl-agent fail'), false);
  assert.ok(row(done).includes('<span class="fl-atext" title="去看看">去看看</span>'), '做完写回派它去做的事');
  const failed = mk({ status: 'failed', childTopic: 'sub:' + AID, agentType: 'reviewer', summary: '炸了' });
  assert.match(row(failed), /^<div class="fl-agent fail" /);
  assert.ok(row(failed).includes('<span class="fl-tstate" title="炸了">失败</span>'), '失败：写状态词，悬停是原因');
  const stopped = mk({ status: 'cancelled', childTopic: 'sub:' + AID, agentType: 'reviewer' });
  assert.ok(row(stopped).includes('<span class="fl-tstate">已停止</span>'));
  assert.ok(row(stopped).includes('data-fl-agent="' + AID + '"'), '有代理号：按代理号认');
  // 对照：做完也写状态词
  const loud = await mutantOf('harness/flow/items.js', 'children: agentStateWord(st)', 'children: "完成"');
  assert.ok(row(done, loud).includes('<span class="fl-tstate">完成</span>'), '对照自己失效了：做完也写了状态词');
});

test('子代理行的「停止」：停得了的运行中行才画，点了把代理号交给会话页的入口；停不了的不画（点了也停不了，不骗人）', async (t) => {
  watchErrors(t);
  const AID = 'agentabcd1234';
  const mk = (status) => {
    const w = world([head('success'), ask('看看'), tool(1, 'Task', 'success', { subagent_type: 'general-purpose', description: '去看看' }),
      R('t', 'subagent', T0 + 2000, { tid: 'call_1', status, childTopic: 'sub:' + AID, agentType: 'reviewer' })]);
    return { w, it: itemOf(w.units()[0], 'agent') };
  };
  const row = (x, mod) => strip(draw(x.w.ctx, (mod || items).AgentRow, { item: x.it }));
  const run = mk('running');
  assert.equal(row(run).includes('fl-astop'), false, '没在「停得了」的清单里：不画');
  run.w.ctx.agents.stopAll([AID]);
  assert.ok(row(run).includes('<button type="button" class="fl-astop" data-fl-stop="' + AID
    + '" title="停掉这个子代理" aria-label="停掉子代理 Reviewer">停止</button>'), '清单里有它：行尾画「停止」');
  const done = mk('success');
  done.w.ctx.agents.stopAll([AID]);
  assert.equal(row(done).includes('fl-astop'), false, '做完的行不画');
  const failed = mk('failed');
  failed.w.ctx.agents.stopAll([AID]);
  assert.equal(row(failed).includes('fl-astop'), false, '失败的行不画');
  // 真点：代理号交给会话页的入口（它去发停止命令；停成什么样由基座的终态事件画）
  const rr = await reactRig();
  const stops = [];
  try {
    bits.FlowCtx._currentValue = { ...run.w.ctx, hooks: { stopAgent: (aid) => stops.push(aid) } };   // 台架的 useContext 读的就是这一格
    const page = rr.mount(items.AgentRow, { item: run.it });
    await page.fire(() => page.click(page.one('data-fl-stop', AID)));
    assert.deepEqual(stops, [AID], '点了：代理号交给入口');
  } finally { rr.dispose(); bits.FlowCtx._currentValue = null; }
  // 对照：不看清单一律画
  const plain = mk('running');
  const anyRun = await mutantOf('harness/flow/items.js', 'st === "running" && canStop ?', 'st === "running" ?');
  assert.ok(row(plain, anyRun).includes('fl-astop'), '变异体：停不了的也画了');
});

test('被叫醒的回合：顶上一行来源头（纯文字、不带图标）；没有用户气泡；后台任务完成的那一回合写任务自己的标题', async (t) => {
  watchErrors(t);
  const w = world([head('success', { origin: 'renew' }), said(1, '好的')]);
  const html = strip(turnHtml(w));
  assert.ok(html.startsWith('<section class="fl-turn" data-turn="t"><div class="fl-src" data-row="src"><span>'), '顶上是来源头');
  assert.ok(html.includes('<span>上下文超窗，自动续接</span>'), '写来源自己的词');
  assert.equal(html.includes('<i>'), false, '来源头里没有图标槽');
  assert.equal((html.match(/ class="fl-row fl-user"/g) || []).length, 0, '没有用户气泡');
  const noted = world([head('success', { origin: 'backgroundResult' }), said(1, '好了')]);
  noted.units()[0].note = '<summary>跑完测试了</summary><result>x</result>';
  assert.ok(strip(turnHtml(noted)).includes('<div class="fl-src" data-row="src"><span>后台任务完成 · 跑完测试了</span></div>'), '写通知的状态词与任务名');
  // 对照：不画来源头
  const bad = await mutantOf('harness/flow/turn.js', 'unit.woken ? /* @__PURE__ */ jsx(SourceHead, { unit }) : null,', 'null,');
  assert.equal(strip(draw(w.ctx, bad.Turn, { unit: w.units()[0] })).includes('fl-src'), false, '对照自己失效了：不画来源头');
});

test('旧团队机制留下的回合不画：团队通知叫醒的那种（头上带 team_notice，或开口的消息是团队通知）在展示模型里就没有单元——来源头、回答、空回合骨架都不出现', async () => {
  const gone = world([head('success', { origin: 'team_notice' }), think(1, '看看'), said(2, '好的')]);
  assert.equal(gone.units().length, 0, '没有单元可画');
  const sameShape = world([head('success', { origin: 'real_user' }), ask('[团队] worker#1 完成了任务 task-1：登录模块改完了'),
    think(1, '看看'), said(2, '好的')]);
  assert.equal(sameShape.units().length, 0, '与真人消息同形状的也撤');
  // 用户手打的前缀、后面不是机器句式的，照常是一个回合、有气泡
  const kept = world([head('success', { origin: 'real_user' }), ask('[团队] 大家注意：明早十点评审'), said(2, '好的')]);
  assert.equal((strip(turnHtml(kept)).match(/ class="fl-row fl-user"/g) || []).length, 1, '用户气泡在');
  assert.ok(strip(turnHtml(kept)).includes('明早十点评审'));
  // 对照：不按来源撤 / 不按正文撤——通知回合又有单元了
  const rows = [head('success', { origin: 'team_notice' }), said(2, '好的')];
  const bad = await mutantOf('harness/flow/model.js', "row.kind === 'turn_header' && row.origin === TEAM_NOTICE", 'false');
  assert.equal(bad.buildUnits(rows, {}, T0).length, 1, '对照自己失效了：按来源不撤');
  const bad2 = await mutantOf('harness/flow/model.js', "row.kind === 'user_input' && isTeamNote(row.text)", 'false');
  assert.equal(bad2.buildUnits(sameShape.store.snap.rows, {}, T0).length, 1, '对照自己失效了：按正文不撤');
});

test('分割线：上下文压缩、用户叫停、切换模型各是一行「图标 + 文字」，压成一行、超长截断、悬停是原文；叫停只写状态词；名单之外的不画', async (t) => {
  watchErrors(t);
  const line = (row, mod) => strip(draw(world([]).ctx, (mod || bits).MarkRow, { row: R('', 'marker', T0, row) }));
  const raw = '上下文已压缩\n\n' + '长'.repeat(200);
  const renew = line({ mkind: 'renew', text: raw });
  assert.match(renew, /^<div class="fl-mark" data-row="r\d+" title="上下文已压缩\n\n长{200}"><span>上下文已压缩 长{153}…<\/span><\/div>$/,
    '压成一行、截到 160 字加省略号；悬停是原文');
  const stop = line({ mkind: 'interrupted', text: '已中断回复' });
  assert.match(stop, /^<div class="fl-mark stop" data-row="r\d+" title="已中断回复"><span>已停止<\/span><\/div>$/,
    '叫停只写状态词（用户拍板「点击停止后，状态头显示已停止，和zcode保持一致」），悬停仍是原文');
  assert.match(line({ mkind: 'model_switched', text: 'glm-5' }), /^<div class="fl-mark" data-row="r\d+" title="glm-5"><span>已切换模型 · glm-5<\/span><\/div>$/);
  assert.match(line({ mkind: 'model_switched', text: '' }), /<span>已切换模型<\/span>/);
  assert.match(line({ mkind: 'renew', text: '' }), /^<div class="fl-mark" data-row="r\d+" title=""><span>上下文压缩<\/span><\/div>$/,
    '压缩续接没带文字的也画一行');
  for (const mkind of ['exit', 'sysnote', 'warn', '以后新加的']) {
    assert.equal(line({ mkind, text: 'x' }), '', mkind + '：不画');
  }
  // 团队通知随团队机制退役：系统提示行（原先的团队通知那一种、别种 skind、没标 skind 的）一律不画
  for (const skind of ['team-note', 'skill-doc', undefined]) {
    assert.equal(line({ mkind: 'sysnote', skind, text: '[团队] x' }), '', '系统提示行不画（skind=' + skind + '）');
  }
  const BITS_SRC = fs.readFileSync(path.join(projectRoot, 'web/js', 'harness/flow/bits.jsx'), 'utf8');
  assert.ok(!BITS_SRC.includes('team-note'), '源码里没有团队通知的分支');
  assert.equal(BITS_SRC.split("icon = 'users'").length - 1, 0, '分割线上没有 users 图标');
  // 悬浮里的全文最多 8000 字：按字符截（clipChars），不按码元——边界正好落在一个占两个码元的字符中间时，按码元切会剩
  // 半个字符（悬空的高代理），悬浮尾部显示成替换符
  const { clipChars } = await web('harness/flow/text.js');
  const wide = '\u{1F600}';
  assert.equal(clipChars('a' + wide + 'b', 3), 'a' + wide + 'b', '字符数没超：原样');
  assert.equal(clipChars('a' + wide + 'b', 2), 'a' + wide, '截到第 2 个字符：那个占两个码元的整个留着');
  assert.equal(clipChars('a' + wide + 'b', 1), 'a', '截到第 1 个字符：不带上半个');
  assert.equal(clipChars(null, 5), '');
  assert.equal(clipChars('ab', 5), 'ab');
  const isHighSurrogate = (c) => { const u = c.charCodeAt(0); return u >= 0xD800 && u <= 0xDBFF; };
  const titleOf = (html) => /title="([^"]*)"/.exec(html)[1];
  // 拿压缩续接那一行验：它的悬浮全文取的是原文那一路（换模型那一行还要过一次模型名还原）
  const edgeRow = { mkind: 'renew', text: 'x'.repeat(7999) + wide + 'y' };    // 8001 个字符、8002 个码元
  const title = titleOf(line(edgeRow));
  assert.equal(Array.from(title).length, 8000, '悬浮全文是 8000 个字符');
  assert.equal(title.endsWith(wide) && !title.includes('y'), true, '第 8000 个字符是那个宽字符，整个留着');
  assert.equal(isHighSurrogate(title.charAt(title.length - 1)), false, '末尾不是悬空的高代理');
  assert.equal(title.includes('\uFFFD'), false, '没有替换符');
  // 对照：换回按码元截——同一个样本在第 8000 个码元处切出半个字符（产物里 esbuild 把 8000 写成 8e3）
  const unitCut = await mutantOf('harness/flow/bits.js',
    'title: clipChars(k === "model_switched" ? _hgModelArrow(raw) : raw, 8e3)',
    'title: (k === "model_switched" ? _hgModelArrow(raw) : raw).slice(0, 8e3)');
  const badTitle = titleOf(line(edgeRow, unitCut));
  assert.equal(badTitle.length, 8000, '变异体：按码元截出来 8000 个码元');
  const tail = badTitle.charAt(badTitle.length - 1);
  assert.equal(isHighSurrogate(tail) || tail === '\uFFFD', true,
    '对照自己失效了：按码元截也没有切出半个字符');
  // 对照：截断不看字符边界（直接按码元取）——clipChars 自己的行为用例
  const naive = await mutantOf('harness/flow/text.js', 'return chars.length <= n ? s : chars.slice(0, n).join(\'\');',
    'return s.slice(0, n);');
  assert.equal(naive.clipChars('a' + wide + 'b', 2), 'a' + wide.charAt(0), '变异体：切出了半个字符');
  const leak = await mutantOf('harness/flow/bits.js', 'text = "已停止";', 'text = "已停止 " + raw;');
  assert.ok(line({ mkind: 'interrupted', text: '已中断回复' }, leak).includes('<span>已停止 已中断回复</span>'), '对照自己失效了：拼了原文');
  const any = await mutantOf('harness/flow/bits.js', 'if (!icon) return null;', 'if (!icon) icon = "next";');
  assert.notEqual(line({ mkind: 'exit', text: 'x' }, any), '', '对照自己失效了：名单之外的也画了');
});

test('会话流的根：快照到了、一行都没有是「这个会话还没有消息」；有内容就画时间线', (t) => {
  watchErrors(t);
  const empty = world([]);
  assert.equal(draw(empty.ctx, conv.Conversation), '<div class="fl-empty">这个会话还没有消息</div>');
  const full = world([head('success'), ask('看看'), said(1, '好')]);
  const html = draw(full.ctx, conv.Conversation);
  assert.equal(html.includes('fl-empty'), false);
  assert.equal(html.includes('fl-loading'), false);
  assert.ok(html.includes('data-turn="t"'), '有内容：回合在');
  // 前头还有、手里一个单元都没有：仓库在往前补页的那一会儿画「正在加载」，不拿「还没有消息」这句终态去吓人
  const base2 = world([]).ctx;
  const filling = Object.assign({}, base2, { model: Object.assign({}, base2.model, {
    view: { get: () => ({ hasSnap: true, units: [], loading: true, older: true }), subscribe: () => () => {} } }) });
  assert.ok(draw(filling, conv.Conversation).includes('class="fl-loading" role="status"'), '补页在途：正在加载');
});
