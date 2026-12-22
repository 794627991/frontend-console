// 团队的两张卡：用户 @ 岗位的直达卡（谁收、送到没有、说了什么、带了什么）与成员答复的回显卡（哪个成员、答了什么、
// 切到它的会话看全程）。它们是用户与成员之间的一问一答，并进前面最近的那个回合、按原位单独成行、不随过程折叠
// （用户拍板「这个红框内的回来的通知卡我很喜欢，务必保留」）；外观与回合里的条目同一套（用户批注「风格严重不符修改一下
// 风格？现在格格不入！」）。
//
// 视图算法（web/js/harness/flow/teamcard.js）是纯函数，按 ES 模块加载真的它来测；画出来的样子（flow/items.jsx 的
// CardRow / TeamCard）经 helpers/flow-rig.mjs 把投影行装成展示单元，渲染成 HTML 串（react-dom/server）。渲染层的对照只
// 改坏 items.jsx（teamcard.js 的对照在纯函数那几条里）。
// 每条带变异对照（改坏一处产物源码再加载，对应断言必须红）。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { loadSource, web, projectRoot } from './helpers/load-web.mjs';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';

const rig = await flowRig();
const { world, draw, turnHtml, items } = rig;
const C = await web('harness/flow/teamcard.js');
const T0 = 1790000000000;
let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const SENT = { post: '审核', sent: true };
const directRow = (f) => R('t1', 'marker', T0 + 5000, Object.assign(
  { mkind: 'team_direct', text: '看一下', to: ['审核'], results: [SENT], n_images: 0, files: [] }, f));
const replyRow = (f) => R('t1', 'marker', T0 + 5000, Object.assign(
  { mkind: 'team_reply', text: '好的', member: '审核', msid: 'member-1' }, f));
/** 一个做完的回合：用户问、一张卡、一句结论。 */
const turn = (card) => [R('t1', 'turn_header', T0, { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 9000 }),
  R('t1', 'user_input', T0, { text: '看看', files: [], images: 0 }), card,
  R('t1', 'assistant_text', T0 + 8000, { text: '好了', model: 'm' })];
const cardOf = (w, mkind) => {
  const it = w.units()[0].items.find((x) => x.type === 'card' && x.row.mkind === mkind);
  assert.ok(it, '这个回合里没有 ' + mkind + ' 的卡');
  return it;
};
const html = (w, mkind, mod) => draw(w.ctx, (mod || items).CardRow, { row: cardOf(w, mkind).row });
const has = (s, needle) => assert.ok(s.includes(needle), '画出来的卡里没有：' + needle + '\n' + s.slice(0, 600));
const hasNot = (s, needle) => assert.ok(!s.includes(needle), '画出来的卡里不该有：' + needle);
const between = (s, a, b) => { const i = s.indexOf(a), j = s.indexOf(b); assert.ok(i >= 0 && j > i, a + ' 排在 ' + b + ' 之前'); };
/** 渲染层的对照：改坏一处 items.jsx 的源码，走产品用的那个转译器（与 tools/web-build/build.mjs 同一个取法、同一组参数）。 */
const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href)).loadEsbuild(projectRoot);
const transpileItems = async (src) => {
  const { code } = await esbuild.transform(src,
    { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'items.jsx' });
  return loadSource(code + '\n// ' + Math.random() + '\n', 'harness/flow/items.js');
};
const badItems = async (from, to) => {
  const src = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/items.jsx'), 'utf8').replace(/\r\n/g, '\n');
  assert.ok(src.includes(from), '变异没有命中：' + from.slice(0, 60));
  return transpileItems(src.replace(from, to));
};
/** 一次叠多处变异（「有答复但 Markdown 画不出来」在真源码上现形不了，要拿渲染失败与判据写法一起摆）。 */
const badItemsAll = async (pairs) => {
  let src = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/items.jsx'), 'utf8').replace(/\r\n/g, '\n');
  for (const [from, to] of pairs) {
    assert.ok(src.includes(from), '变异没有命中：' + from.slice(0, 60));
    src = src.replace(from, to);
  }
  return transpileItems(src);
};

// ---------------------------------------------------------------- 视图算法

test('视图算法是纯函数：不 import、不碰界面', () => {
  const src = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/teamcard.js'), 'utf8').replace(/\r\n/g, '\n');
  assert.ok(!/^\s*import\s/m.test(src) && !/\bdocument\b|\bwindow\b|\bfetch\(/.test(src), '不 import、不碰界面');
  for (const name of ['FOLD_CHARS', 'FOLD_LINES', 'attachText', 'directCard', 'replyCard']) assert.equal(typeof C[name], name.startsWith('FOLD') ? 'number' : 'function', name);
});

test('attachText：附件的一句话，路径只留文件名', async () => {
  assert.equal(C.attachText(2, ['D:/docs/b.txt', 'c.md']), '附：2 张图、b.txt、c.md');
  assert.equal(C.attachText(0, ['x.py']), '附：x.py');
  assert.equal(C.attachText(1, []), '附：1 张图');
  assert.equal(C.attachText(0, []), '');
  assert.equal(C.attachText(undefined, undefined), '');
  assert.equal(C.attachText('3', null), '附：3 张图');
  assert.equal(C.attachText(2, ['D:\\docs\\b.txt']), '附：2 张图、b.txt', 'Windows 的反斜杠路径也只留文件名');
  const bad = await mutantOf('harness/flow/teamcard.js', "String(f || '').split(/[\\\\/]/).pop()", 'String(f || "")');
  assert.equal(bad.attachText(0, ['D:/docs/b.txt']), '附：D:/docs/b.txt', '变异之后整条路径都上了卡');
});

test('directCard：各岗位状态一样就合写，不一样逐个写；坏数据不崩', async () => {
  const one = C.directCard({ text: '看一下登录页', to: ['审核'], results: [SENT], nImages: 1, files: ['D:/a.png'] });
  assert.deepEqual(one, { who: '审核', state: 'sent', word: '已送达', bad: [], body: '看一下登录页', att: '附：1 张图、a.png', fold: false });
  const two = C.directCard({ text: '看一下', to: ['审核', '设计'], results: [SENT, { post: '设计', sent: true }] });
  assert.deepEqual([two.state, two.who, two.word], ['sent', '审核、设计', '已送达']);
  const queued = C.directCard({ text: 'x', to: ['审核'], results: [{ post: '审核', queued: true }] });
  assert.deepEqual([queued.state, queued.word], ['queued', '排队中']);
  const mixed = C.directCard({ text: '看一下', to: ['审核', '设计'],
    results: [{ post: '审核', err: '端口被占' }, { post: '设计', queued: true }] });
  assert.equal(mixed.state, '', '状态不一样：不合写');
  assert.equal(mixed.who, '审核（没送到）、设计（排队中）');
  assert.deepEqual(mixed.bad, [{ post: '审核', err: '端口被占' }]);
  assert.deepEqual(C.directCard(null), { who: '', state: '', word: '', bad: [], body: '', att: '', fold: false }, '坏数据不崩');
  // 既没送到也没出错也没排队的：按没送到算（不许写成已送达）
  const odd = C.directCard({ text: 'x', to: ['审核'], results: [{ post: '审核' }] });
  assert.deepEqual([odd.state, odd.word], ['bad', '没送到']);
  const same = await mutantOf('harness/flow/teamcard.js', 'const same = states.length > 0 && states.every((s) => s === states[0]);', 'const same = states.length > 0;');
  assert.equal(same.directCard({ to: ['审核', '设计'], results: [SENT, { post: '设计', err: 'x' }] }).state, 'sent', '变异之后有没送到的也写成「已送达」');
  const soft = await mutantOf('harness/flow/teamcard.js', "  if (r && r.err) return 'bad';\n", '');
  assert.deepEqual([soft.directCard({ to: ['审核'], results: [{ post: '审核', err: 'x', queued: true }] }).state,
    C.directCard({ to: ['审核'], results: [{ post: '审核', err: 'x', queued: true }] }).state], ['queued', 'bad'],
    '变异之后「既排了队又出了错」的那一笔认成在排队：出错要优先');
});

test('replyCard：哪个成员、答了什么；没有文字如实说；正文长了先收着', async () => {
  assert.deepEqual(C.replyCard({ member: '审核', msid: 'm1', text: '没有越权' }), { member: '审核', msid: 'm1', body: '没有越权', empty: false, fold: false });
  assert.equal(C.replyCard({ member: '审核', text: '  \n ' }).empty, true);
  assert.deepEqual(C.replyCard({}), { member: '成员', msid: '', body: '', empty: true, fold: false });
  assert.deepEqual(C.replyCard(null), { member: '成员', msid: '', body: '', empty: true, fold: false });
  assert.deepEqual([C.FOLD_CHARS, C.FOLD_LINES], [200, 6]);
  assert.equal(C.replyCard({ text: 'x'.repeat(200) }).fold, false, '正好到线不折叠');
  assert.equal(C.replyCard({ text: 'x'.repeat(201) }).fold, true, '过了一个字就折叠');
  assert.equal(C.replyCard({ text: '一\n二\n三\n四\n五\n六' }).fold, false, '六行不折叠');
  assert.equal(C.replyCard({ text: '一\n二\n三\n四\n五\n六\n七' }).fold, true, '七行折叠');
  assert.equal(C.directCard({ text: 'x'.repeat(201), to: ['a'], results: [] }).fold, true, '用户直达的那一句长了也折叠');
  const lines = await mutantOf('harness/flow/teamcard.js', "return body.length > FOLD_CHARS || body.split('\\n').length > FOLD_LINES;", 'return false;');
  assert.equal(lines.replyCard({ member: 'a', text: 'x'.repeat(201) }).fold, false, '变异之后长正文不再先收着');
});

// ---------------------------------------------------------------- 画出来的样子

test('直达卡：头是一行小字（图标、「→ 岗位」、状态词带颜色类），正文是用户的话、按原样换行，附件一句，没送到的原因逐条', async (t) => {
  watchErrors(t);
  // 图片张数在投影行上的键名是 n_images（交给视图算法之后才叫 nImages）：读错名字不会有报错，只是那一行上永远不出「N 张图」
  const w = world(turn(directRow({ text: '看一下登录页 <b>越权</b>\n第二行', n_images: 2, files: ['D:/docs/b.txt'] })));
  assert.deepEqual([cardOf(w, 'team_direct').row.n_images, 'nImages' in cardOf(w, 'team_direct').row], [2, false], '前提：行上只有 n_images');
  const s = html(w, 'team_direct');
  assert.ok(/^<div class="fl-tcard direct" data-row="r\d+">/.test(s), s.slice(0, 80));
  between(s, 'class="fl-tchead"', 'class="fl-tcbody"');
  between(s, 'class="fl-tcbody"', 'class="fl-tcatt"');
  assert.equal((s.match(/<svg/g) || []).length, 1, '头上一枚图标');
  has(s, '<span class="fl-tcwho">→ 审核</span>');
  has(s, '<span class="fl-tcstate sent">已送达</span>');
  has(s, '<div class="fl-tcbody">看一下登录页 &lt;b&gt;越权&lt;/b&gt;\n第二行</div>', '正文按纯文本转义、换行原样留着（不走 Markdown）');
  has(s, '<div class="fl-tcatt">附：2 张图、b.txt</div>');
  hasNot(s, 'fl-tcbad');
  hasNot(s, 'data-hg-team-go');
  hasNot(s, 'fl-tcgo');
  hasNot(s, 'fl-md');
  hasNot(s, 'longfold');
  // 各岗位状态不一样：逐个写进「谁」，状态那一格留空；没送到的原因逐条
  const mixed = html(world(turn(directRow({ text: '', to: ['审核', '设计'], results: [{ post: '审核', err: '端口被占' }, { post: '设计', queued: true }] }))), 'team_direct');
  has(mixed, '<span class="fl-tcwho">→ 审核（没送到）、设计（排队中）</span>');
  has(mixed, '<span class="fl-tcstate "></span>');
  has(mixed, '<div class="fl-tcbad">「审核」没送到：端口被占</div>');
  hasNot(mixed, 'fl-tcbody');
  const queued = html(world(turn(directRow({ results: [{ post: '审核', queued: true }] }))), 'team_direct');
  has(queued, '<span class="fl-tcstate queued">排队中</span>');
  has(queued, '<span class="fl-tcwho">→ 审核</span>');
  const failed = html(world(turn(directRow({ results: [{ post: '审核' }] }))), 'team_direct');
  has(failed, '<span class="fl-tcstate bad">没送到</span>');
  // 对照：状态词不带颜色类
  const noTone = await badItems("<span className={'fl-tcstate ' + v.state}>{v.word}</span>", '<span className="fl-tcstate">{v.word}</span>');
  hasNot(html(w, 'team_direct', noTone), 'fl-tcstate sent');
  // 对照：头上的图标没了
  const noIcon = await badItems("<Icon n={reply ? 'users' : 'send'} />", '');
  assert.equal((html(w, 'team_direct', noIcon).match(/<svg/g) || []).length, 0);
});

test('回显卡：成员名、「答复了用户」、正文经 Markdown（与会话流正文同一个组件）、「查看完整过程」带着成员的会话号；没有箭头', async (t) => {
  watchErrors(t);
  const w = world(turn(replyRow({ text: '**PASS**' })));
  const s = html(w, 'team_reply');
  assert.ok(/^<div class="fl-tcard reply" data-row="r\d+">/.test(s), s.slice(0, 80));
  has(s, '<span class="fl-tcwho">审核</span>');
  has(s, '<span class="fl-tcstate">答复了用户</span>');
  has(s, '<div class="fl-md"><p>**PASS**</p></div>', '正文交给 Markdown 组件（这里的渲染器是替身：整段包一个段落）');
  hasNot(s, 'fl-tcbody');
  hasNot(s, '→ ');
  has(s, '<button type="button" class="fl-tcgo" title="切到这个成员的会话">查看完整过程<i><svg');
  between(s, '答复了用户', '查看完整过程');
  // 这一轮没有文字答复：如实说一句，不交给 Markdown；不知道是哪个会话也不崩
  const none = html(world(turn(replyRow({ text: '  ', member: '', msid: '' }))), 'team_reply');
  has(none, '<span class="fl-tcwho">成员</span>');
  has(none, '<div class="fl-tcbody">（这一轮没有文字答复）</div>');
  hasNot(none, 'fl-md');
  has(none, '<button type="button" class="fl-tcgo" title="切到这个成员的会话">查看完整过程<i><svg', '会话号空着：按钮照画（点了 teamGo 带空串，宿主不动）');
  // 对照：回显卡的正文改成纯文本
  const noMd = await badItems('{html ? <Markdown text={v.body} /> : null}', '{html ? <div className="fl-tcbody">{v.body}</div> : null}');
  const bad = html(w, 'team_reply', noMd);
  hasNot(bad, 'fl-md');
  has(bad, '<div class="fl-tcbody">**PASS**</div>');
});

test('Markdown 画不出来：有答复的照纯文本画答复原文，不误报「没有文字答复」；真没有的才写那句', async (t) => {
  watchErrors(t);
  const w = world(turn(replyRow({ text: '**PASS** 有答复' })));
  // 「有答复但渲染失败」在真源码上现形不了（替身渲染器永远画得出来）：变异让 safeMd 空手而回——
  // 渲染器抛错与画出一片空白都归到它给空串这一个口
  const fail = await badItemsAll([["return String(renderMd(body) || '').trim();", 'throw 0;']]);
  const s = html(w, 'team_reply', fail);
  has(s, '<div class="fl-tcbody">**PASS** 有答复</div>', '画不出来照纯文本画成员的答复原文');
  hasNot(s, '这一轮没有文字答复');
  hasNot(s, 'fl-md');
  // 「真没有答复」的（答复是空白）仍然写那一句：渲染失败不动这个判据
  const none = html(world(turn(replyRow({ text: '  ', member: '', msid: '' }))), 'team_reply', fail);
  has(none, '<div class="fl-tcbody">（这一轮没有文字答复）</div>');
  // 对照：判据改回缺陷写法（没画出 Markdown 就算没有答复），渲染失败时有答复的成员被写成固定文案、原文丢了
  const blind = await badItemsAll([
    ["return String(renderMd(body) || '').trim();", 'throw 0;'],
    ["{reply && v.empty ? '（这一轮没有文字答复）' : v.body}", "{!html ? '（这一轮没有文字答复）' : v.body}"],
  ]);
  const wrong = html(w, 'team_reply', blind);
  hasNot(wrong, '**PASS** 有答复');
  has(wrong, '<div class="fl-tcbody">（这一轮没有文字答复）</div>', '变异体：有答复也被误报成没有');
});

test('名字、原因、正文、会话号里的标记都成文字：卡上不许带进标签', async (t) => {
  watchErrors(t);
  const d = html(world(turn(directRow({ text: '<img src=x onerror=1>', to: ['<b>岗位</b>'], results: [{ post: '<b>岗位</b>', err: '"引号" & <标签>' }] }))), 'team_direct');
  hasNot(d, '<img');
  hasNot(d, '<b>岗位');
  has(d, '&lt;img src=x onerror=1&gt;');
  has(d, '「&lt;b&gt;岗位&lt;/b&gt;」没送到：&quot;引号&quot; &amp; &lt;标签&gt;');
  const r = html(world(turn(replyRow({ member: '<script>', msid: '"><script>', text: '<iframe>' }))), 'team_reply');
  hasNot(r, '<script');
  hasNot(r, '<iframe');
  has(r, '<span class="fl-tcwho">&lt;script&gt;</span>');
  hasNot(r, '<script');
  // Markdown 的产物是渲染器给的：这里的替身自己转义了正文，所以标签成文字
  has(r, '<p>&lt;iframe></p>');
});

test('正文长了先收着：带 longfold、出「展开」；视图记忆里点开过就摊开、写「收起」——记法与用户气泡的「展开全文」同一份', async (t) => {
  watchErrors(t);
  const long = '长'.repeat(C.FOLD_CHARS + 1);
  const w = world(turn(directRow({ text: long })));
  const it = cardOf(w, 'team_direct');
  const shut = html(w, 'team_direct');
  has(shut, 'class="fl-tcard direct longfold"');
  has(shut, '<button type="button" class="fl-fold" data-fl-fold="1">展开 ▾</button>');
  hasNot(shut, ' longfold open');
  w.vm.mem.fold.add(it.row.rowId);
  const open = html(w, 'team_direct');
  has(open, 'class="fl-tcard direct longfold open"');
  has(open, '<button type="button" class="fl-fold" data-fl-fold="1">收起 ▴</button>');
  const edge = html(world(turn(replyRow({ text: 'x'.repeat(C.FOLD_CHARS) }))), 'team_reply');
  hasNot(edge, 'longfold');
  hasNot(edge, 'fl-fold');
  // 对照：折叠的那一层不认了
  const flat = await badItems("(v.fold ? (open ? ' longfold open' : ' longfold') : '')", "''");
  assert.ok(!html(w, 'team_direct', flat).includes('longfold'));
  // 对照：点开的记法不读视图记忆了
  const deaf = await badItems("const open = vm.mem.fold.has(row.rowId);\n  // 成员的答复", "const open = false;\n  // 成员的答复");
  hasNot(html(w, 'team_direct', deaf), ' longfold open');
});

test('卡并进回合、按原位单独成行、不随过程折叠：做完的回合默认只剩「已工作」与结论，卡还在', async (t) => {
  watchErrors(t);
  const w = world([R('t1', 'turn_header', T0, { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 9000 }),
    R('t1', 'user_input', T0, { text: '看看', files: [], images: 0 }),
    R('t1', 'tool_call', T0 + 1000, { tool: 'Read', status: 'success', input: { file_path: '/p/a.py' }, output: 'x', tid: 'c1', startedAt: T0 + 1000, endedAt: T0 + 1100 }),
    directRow({ text: '顺手看一下这个' }),
    replyRow(),
    R('t1', 'assistant_text', T0 + 8000, { text: '好了', model: 'm' })]);
  const u = w.units()[0];
  assert.equal(u.histCount, 1, '前提：这一回合里有要收进「已工作」的条目（那条工具行）');
  assert.deepEqual(u.items.filter((x) => x.type === 'card').map((x) => x.hist), [false, false], '两张卡不打「收进已工作」的记号');
  const s = turnHtml(w);
  between(s, 'class="fl-hist closed"', 'class="fl-tcard direct"');
  between(s, 'class="fl-tcard direct"', 'class="fl-tcard reply"');
  between(s, 'class="fl-tcard reply"', '好了');
  hasNot(s, 'fl-tool');
  // 快照从一张卡开头（手里没有回合可并的）：各成一截，卡照画
  const loose = world([directRow(), replyRow()]);
  const rows = loose.units().flatMap((x) => x.rows || []);
  assert.equal(rows.length, 2);
  has(draw(loose.ctx, items.CardRow, { row: rows[0] }), 'fl-tcard direct');
  has(draw(loose.ctx, items.CardRow, { row: rows[1] }), 'fl-tcard reply');
});

test('画出来的两张卡里没有彩色 emoji（铁律：图标只用 ICO16，其余纯文字与单色字形）', async (t) => {
  watchErrors(t);
  const emoji = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}]/u;
  const w = world(turn(directRow({ text: '长'.repeat(C.FOLD_CHARS + 1), nImages: 1, results: [{ post: '审核', err: 'x' }] })));
  const r = world(turn(replyRow({ text: '长'.repeat(C.FOLD_CHARS + 1) })));
  const all = [html(w, 'team_direct'), html(r, 'team_reply')].join('\n');
  assert.ok(all.includes('展开 ▾'), '前提：这一份里带着单色字形');
  assert.ok(!emoji.test(all), all.slice(0, 400));
  // 对照：这几个字形确实在判定的范围外；绿勾在范围里
  assert.deepEqual(['▸', '▾', '▴', '→'].map((c) => emoji.test(c)), [false, false, false, false]);
  assert.equal(emoji.test('\u2705'), true);
  assert.equal(emoji.test(all + '\u2705'), true, '判定对这份渲染结果也报');
});
