// Agent Teams：用户在负责人输入框里 @ 岗位——@ 候选、发送分流，与负责人消息流里那两张卡上的「查看完整过程」在
// 点击委托里的那一段（用户拍板「@ 就是给该角色发消息」「负责人流里回显一行，点一下切到成员页签看全程」）。
// 两张卡本身（谁收、送到没有、答了什么、正文长了先收着）归会话流那一层：视图算法在 flow/teamcard.js、组件在
// flow/items.jsx 的 TeamCard，由 flow-teamcard.test.mjs 测。
//
// 做法同 team-panel.test.mjs：按标记从真实的 teamdirect.js 里切出纯函数段放进 vm 直接测
// 行为，每条带变异对照（把源码改回「修好之前的写法」，断言必须红）。接线（投影行 →
// 会话流的卡片、@ 下拉、发送分流、点击委托）读源码钉住——
// 真界面上的表现另由浏览器验证。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
/** 行尾统一成 LF：工作区里有的文件是 CRLF，跨行的 includes 不该看行尾的脸色。 */
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8').replace(/\r\n/g, '\n');
const TD = read('web/js/harness/teamdirect.js');
const CARD = read('web/js/harness/flow/items.jsx');
const TEAMCARD = read('web/js/harness/flow/teamcard.js');
const MODEL = read('web/js/harness/flow/model.js');
const INPUT = read('web/js/harness/input-fx.js');
// 下拉的五个函数认「这一次查询」的凭据（顶层就调 guard()）：把公共件本身带进脚本，不另写替身
const GUARD = read('web/js/core/guard.js').replace(/^export /m, '');
const CHAT = read('web/js/harness/chatctl.js');
const MAIN = read('web/js/harness/main.js');
const ROSTER = read('web/js/harness/teamroster.js');
const HARNESS_CSS = read('web/style/harness.css');
const CSS = read('web/style/flow.css');

function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}
/** 变异对照：把 from 换成 to 必须真的换到（没命中就是测试自己失效了）。 */
const mutateSrc = (src, from, to) => {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
};
const PURE = cutTag(TD, 'team-direct');

const NAMES = ['mayDirect', 'atMentionable', 'mentionList', 'mentionPosts', 'applyPostMention',
  'directOutcome', 'parseDirect'];
/** esc 由调用方给：这里给一个够用的（与 core/util.js 的 esc 同样的五个字符）。 */
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
// 下拉与衬底的视图模型（真模块）；文案跟着视图模型走了
const CMODEL = await web('harness/composer/model.js');
const CMODEL_SRC = read('web/js/harness/composer/model.js');
const load = (src) => {
  const ctx = {};
  vm.runInNewContext(src + '\nthis.M = {' + NAMES.join(', ') + '};', ctx);
  return ctx.M;
};
const M = load(PURE);
/** vm 那边造出来的对象原型跟这边不一样：化成本 realm 的普通值再比。 */
const plain = (v) => JSON.parse(JSON.stringify(v));

// ---- 样板：编队四个岗位（审核、设计已就位）----
const POSTS = [{ id: 'reviewer', name: '审核' }, { id: 'designer', name: '设计' },
  { id: 'worker', name: '执行' }, { id: 'explorer', name: '探查' }];
const SEATED = new Set(['审核', '设计']);

test('纯函数段是纯的：不 import、不 export、不碰 DOM、不碰模块状态', () => {
  assert.ok(!/^\s*import\s/m.test(PURE) && !/\bexport\s/.test(PURE), '标记段里不该有 import / export');
  for (const name of ['document', 'window', '_HG', 'localStorage', 'fetch(', 'ICO16']) {
    assert.ok(!new RegExp('(^|[^\\w.])' + name.replace(/[.(]/g, '\\$&') + '\\b').test(PURE), '标记段里不该出现 ' + name);
  }
});

test('teamdirect.js 只 import core：两张卡归会话流那一层之后它什么都不 import；以后要 import 也只认 core', () => {
  const imports = [...TD.matchAll(/^import\s[^;]*from\s+'([^']+)'/gm)].map(m => m[1]);
  for (const spec of imports) assert.ok(spec.startsWith('../core/'), '不该 import 域内模块：' + spec);
  assert.equal(imports.length, 0, '这里只剩 @ 候选、发送之后的提示与岗位表，不 import 任何东西');
});

test('mayDirect：去掉首尾空白后以 @ 开头才去问后端，别的一律照常发给负责人', () => {
  assert.equal(M.mayDirect('@审核 看一下'), true);
  assert.equal(M.mayDirect('   @审核 前面有空白'), true);
  assert.equal(M.mayDirect('@'), true, '只打了一个 @ 也问：是不是直达由后端判');
  assert.equal(M.mayDirect('帮我 @审核 说得对'), false);
  assert.equal(M.mayDirect('叫审核 看一下'), false);
  assert.equal(M.mayDirect(''), false);
  assert.equal(M.mayDirect(null), false);
  assert.equal(M.mayDirect('\u001c@审核 看一下'), true, '后端算空白的那几个控制字符开头：也是 @ 开头，不能漏问');
  assert.equal(M.mayDirect('\ufeff@审核 看一下'), false, 'BOM 开头：后端不去它，这句话不以 @ 开头');
  const mid = load(mutateSrc(PURE, "return pyStrip(String(text || '')).charAt(0) === '@';",
    "return /@/.test(String(text || ''));"));
  assert.equal(mid.mayDirect('帮我 @审核 说得对'), true, '变异之后行中间的 @ 也会去问');
  const jsSpace = load(mutateSrc(PURE, "return pyStrip(String(text || '')).charAt(0) === '@';",
    "return /^\\s*@/.test(String(text || ''));"));
  assert.equal(jsSpace.mayDirect('\u001c@审核 看一下'), false,
    '变异之后拿 JS 顺手的空白去认：这几个开头的句子就不问了，照常发给负责人');
});

test('atMentionable：@ 在行首或空白后面才带岗位候选', () => {
  assert.equal(M.atMentionable('@审', 0), true);
  assert.equal(M.atMentionable('你好 @审', 3), true);
  assert.equal(M.atMentionable('你好\n@审', 3), true, '换行也算空白');
  assert.equal(M.atMentionable('a@b', 1), false, '邮箱里的 @ 不算');
  assert.equal(M.atMentionable('路径@文件', 2), false);
  assert.equal(M.atMentionable('@审', -1), false);
  const bad = load(mutateSrc(PURE, 'return at >= 0 && (at === 0 || /\\s/.test(before.charAt(at - 1)));',
    'return at >= 0;'));
  assert.equal(bad.atMentionable('a@b', 1), true, '变异之后邮箱里的 @ 也会带出岗位');
});

test('mentionPosts：按已打的字筛，已就位的在前、其余按编队顺序', () => {
  assert.deepEqual(plain(M.mentionPosts(POSTS, '', SEATED)).map(p => p.name), ['审核', '设计', '执行', '探查']);
  assert.deepEqual(plain(M.mentionPosts(POSTS, '', SEATED)).map(p => p.seated), [true, true, false, false]);
  assert.deepEqual(plain(M.mentionPosts(POSTS, '审', SEATED)).map(p => p.name), ['审核']);
  assert.deepEqual(plain(M.mentionPosts(POSTS, '查', SEATED)).map(p => p.name), ['探查']);
  assert.deepEqual(plain(M.mentionPosts(POSTS, '没有这个岗位', SEATED)), [], '对不上就没有候选');
  assert.deepEqual(plain(M.mentionPosts(POSTS, '', null)).map(p => p.seated), [false, false, false, false],
    '不知道谁就位：都算没就位');
  assert.deepEqual(plain(M.mentionPosts(null, '', SEATED)), []);
  assert.deepEqual(plain(M.mentionPosts([{ id: 'x' }, null, { name: '审核' }], '', SEATED)).map(p => p.name), ['审核'],
    '坏数据跳过');
  const bad = load(mutateSrc(PURE, '.sort((a, b) => (b.seated ? 1 : 0) - (a.seated ? 1 : 0));', ''));
  const order = bad.mentionPosts([{ name: '执行' }, { name: '审核' }], '', new Set(['审核']));
  assert.deepEqual(plain(order).map(p => p.name), ['执行', '审核'], '变异之后已就位的不再排前面');
});

test('mentionList：岗位一组在前、文件一组在后，上下键按这个顺序走', () => {
  const posts = [{ kind: 'post', name: '审核' }], files = [{ path: 'D:/a.js', name: 'a.js' }];
  assert.deepEqual(plain(M.mentionList({ posts, files })), [{ kind: 'post', name: '审核' }, { path: 'D:/a.js', name: 'a.js' }]);
  assert.deepEqual(plain(M.mentionList({ files })), files, '没有岗位候选时就是文件');
  assert.deepEqual(plain(M.mentionList({ posts: null, files: null })), []);
  assert.deepEqual(plain(M.mentionList(null)), []);
});

test('applyPostMention：「@已打的字」换成「@岗位名 」，记号到下一个空白为止', () => {
  assert.deepEqual(plain(M.applyPostMention('@审 看一下', 0, '审核')), { value: '@审核 看一下', caret: 4 });
  assert.deepEqual(plain(M.applyPostMention('@审核', 0, '审核')), { value: '@审核 ', caret: 4 });
  assert.deepEqual(plain(M.applyPostMention('你好 @审核\n帮我看看', 3, '审核')),
    { value: '你好 @审核 帮我看看', caret: 7 }, '记号后面的空白收成一个空格');
  assert.deepEqual(plain(M.applyPostMention('帮我看下 @设 这个接口', 5, '设计')),
    { value: '帮我看下 @设计 这个接口', caret: 9 });
  const bad = load(mutateSrc(PURE, "const after = sp === -1 ? '' : rest.slice(sp + 1);",
    "const after = sp === -1 ? '' : rest.slice(sp);"));
  assert.equal(bad.applyPostMention('@审 看一下', 0, '审核').value, '@审核  看一下', '变异之后多出一个空格');
});

test('directOutcome：全都送到不提示；在排队说一声；没送到逐个说原因', () => {
  assert.equal(M.directOutcome([{ post: '审核', sent: true }]), '');
  assert.equal(M.directOutcome([{ post: '审核', sent: true }, { post: '设计', queued: true }]), '',
    '一部分在排队：那一行上逐个写着，不用再弹');
  assert.deepEqual(plain(M.directOutcome([{ post: '审核', queued: true }])),
    { text: '成员在忙，这句话排进了它的队列', warn: false });
  assert.deepEqual(plain(M.directOutcome([{ post: '审核', err: '成员会话没起来：端口被占' },
    { post: '设计', err: '发给 设计 没发出去' }])),
  { text: '「审核」没送到：成员会话没起来：端口被占；「设计」没送到：发给 设计 没发出去', warn: true });
  assert.equal(M.directOutcome([]), '');
  assert.equal(M.directOutcome(null), '');
  const bad = load(mutateSrc(PURE, 'if (rs.length && rs.every(r => r.queued))', 'if (rs.length)'));
  assert.ok(bad.directOutcome([{ post: '审核', sent: true }]).text, '变异之后全都送到也弹提示');
});

test('两张卡的视图算法与画法归会话流那一层：这里不再拼 HTML，也不再带画卡要的东西', () => {
  // 视图算法在 flow/teamcard.js，组件在 flow/items.jsx 的 TeamCard（画出来什么样由 flow-teamcard.test.mjs 测）
  assert.ok(!/function (teamRowHtml|renderTeamDirect|renderTeamReply|directView|replyView|attachText|directState|replyMd)\b/.test(TD),
    'teamdirect.js 里不再有拼卡的函数');
  assert.ok(!/TEAM_STATE_TXT|TEAM_BODY_FOLD|TEAM_BODY_LINES|data-hg-team-fold/.test(TD), '折叠的门槛与「展开」的数据位也跟着卡走了');
  for (const needle of ['export function directCard(e) {', 'export function replyCard(e) {', 'export function attachText(n, files) {',
    'export const FOLD_CHARS = 200;', 'export const FOLD_LINES = 6;']) assert.ok(TEAMCARD.includes(needle), 'teamcard.js：' + needle);
  // 对照：拼卡的函数回来了，判据就报
  const back = mutateSrc(TD, 'function teamRowClick(e, go) {', 'function teamRowHtml() {}\nfunction teamRowClick(e, go) {');
  assert.ok(/function (teamRowHtml)/.test(back));
});

test('界面文本里没有彩色 emoji（铁律：图标只用 ICO16，其余纯文字与单色字形）', () => {
  const emoji = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}]/u;
  for (const needle of ['团队角色', '已就位', '还没就位，@ 它的时候自动拉起']) {
    assert.ok(CMODEL_SRC.includes(needle), '候选下拉的文案：' + needle);
    assert.ok(!emoji.test(needle), needle);
  }
  // 卡上的文案在会话流那一层：展开 ▾ / 收起 ▴ / → 是单色文本字形，工程既有风格
  for (const [where, name, needles] of [
    [TD, 'teamdirect.js', ['成员在忙，这句话排进了它的队列']],
    [CARD, 'items.jsx', ['查看完整过程', '展开 ▾', '收起 ▴', '答复了用户', '（这一轮没有文字答复）']],
    [TEAMCARD, 'teamcard.js', ['已送达', '排队中', '没送到', '附：', '张图']],
  ]) {
    for (const needle of needles) {
      assert.ok(where.includes(needle), name + ' 界面上的原话：' + needle);
      assert.ok(!emoji.test(needle), needle);
    }
  }
  // 画卡的那两段源码里带中文的字符串字面量一个都不许带彩色 emoji（渲染结果由 flow-teamcard.test.mjs 查）
  for (const [where, name] of [[CARD, 'items.jsx'], [TEAMCARD, 'teamcard.js']]) {
    const said = [...where.matchAll(/['"`]([^'"`\n]*)['"`]/g)].map((m) => m[1]).filter((s) => /[\u4e00-\u9fff]/.test(s));
    assert.ok(said.length >= 5, name + '：总得扫到几句界面文案');
    assert.deepEqual(said.filter((s) => emoji.test(s)), [], name + ' 的界面文案里带了彩色 emoji');
  }
});

// ---- 接线（读源码钉住）----

test('投影行 → 会话流的卡片：两种标记行的字段原样交给团队那边的两个渲染函数', () => {
  const card = CARD.slice(CARD.indexOf('export const CardRow = memo(function CardRow({ row }) {'),
                           CARD.indexOf('export const Loose = memo('));
  // 投影行是后端写的，键名跟后端走：图片张数在行上是 n_images（交给渲染函数的视图上才叫
  // nImages）——读错名字不会有报错，只是那一行上永远不出「N 张图」；两头对不对得上由后端
  // 的 tests/test_v4feed.py 拿真投影出来的行对着这里的源码比
  for (const f of ['text: txt(row.text), to: row.to || []', 'results: row.results || []', 'nImages: row.n_images || 0', 'files: row.files || []'])
    assert.ok(card.includes(f), f);
  assert.ok(!/row\.nImages/.test(card), '投影行上没有 nImages 这个键');
  assert.ok(card.includes("if (row.mkind === 'team_direct') {") && card.includes("if (row.mkind === 'team_reply') {"));
  assert.ok(card.includes("member: row.member || '', msid: row.msid || ''"));
  assert.ok(!/msid: row\.sid/.test(card), '成员的会话号不叫 sid：信封自带的 sid 是负责人的，同名会被盖掉');
  assert.ok(card.includes('<TeamCard kind="direct" row={row} v={directCard(e)} />')
    && card.includes('<TeamCard kind="reply" row={row} v={replyCard(e)} />'), '两种卡交给会话流自己的组件，视图由 teamcard.js 算');
  assert.ok(MODEL.includes("const isCard = (row) => row.mkind === 'team_direct' || row.mkind === 'team_reply';"),
    '展示模型按这两个标记认卡：并进前面最近的那个回合、按原位单独成行');
});

test('卡是会话流 React 树里的节点：不再外包一层外来节点；宽度与气泡同列，旧画法的样式不留', () => {
  const bits = read('web/js/harness/flow/bits.jsx');
  assert.ok(CARD.includes("import { directCard, replyCard } from './teamcard.js';"), '视图算法从 teamcard 来');
  assert.ok(!/\bForeign\b|mountForeign/.test(CARD) && !/\bForeign\b|mountForeign/.test(bits), '外包外来节点的那个小件没有调用点了');
  const gone = (css) => /\.h-team-(?:row|body|who|state|att|bad|fold|go)\b|\.fl-card\b/.test(css.replace(/\/\*[\s\S]*?\*\//g, ''));
  assert.deepEqual([gone(HARNESS_CSS), gone(CSS)], [false, false], '旧画法的样式退役');
  assert.ok(CSS.includes('html:root .fl-tcard {\n  width: min(820px, 100%);'), '卡的宽度与气泡同列');
  // 对照：把旧画法的一条规则加回去
  assert.equal(gone(HARNESS_CSS + '\n.h-team-row { width: min(820px, 100%); }\n'), true);
  // 「查看完整过程」仍是公共点击委托认的数据位（切会话那条管线在委托里，卡不另接）
  assert.ok(CARD.includes('data-hg-team-go={v.msid}'), '按钮上带成员的会话号');
});

test('回显卡画正文用的是会话流的那一个 Markdown 组件：与 AI 气泡同一个渲染器，渲染器不认原始 HTML', () => {
  const BASE = read('web/js/harness/base.js');
  const ASK = read('web/js/harness/ask-md.js');
  const team = CARD.slice(CARD.indexOf('function TeamCard({ kind, row, v }) {'), CARD.indexOf('/** 正文经 Markdown 画出来的 HTML'));
  const uses = (card, base = BASE, ask = ASK) =>
    card.includes("{html ? <Markdown text={v.body} /> : null}") &&
    card.includes("const html = useMemo(() => (reply && !v.empty ? safeMd(v.body) : ''), [reply, v.empty, v.body]);") &&
    // AI 气泡走的也是它——两处是同一套画法，不是各写一份
    ask.includes('function mdBubble(text) {') && ask.includes('b.innerHTML = renderMd(text);') &&
    // renderMd 只经那一个渲染器实例；实例关着原始 HTML（成员的答复是模型写的，不许它带标签进来）
    ask.includes("function renderMd(text) {\n    const md = _harnessMdInstance();") &&
    ask.includes("const html = md.render(_hgNormalizeFences(text || ''));") &&
    /window\.markdownit \? window\.markdownit\(\{ html: false, linkify: false, typographer: false, breaks: false \}\)/.test(base) &&
    // 没有渲染器可用时的兜底也得转义
    ask.includes("return '<p>' + esc(text).replace(/\\n/g, '<br>') + '</p>';");
  assert.equal(uses(team), true, '现状');
  assert.equal(uses(team, mutateSrc(BASE, 'html: false', 'html: true'), ASK), false, '对照自己有效：渲染器开了原始 HTML 就报');
  const noMd = mutateSrc(team, '{html ? <Markdown text={v.body} /> : null}', '{html ? <div className="fl-tcbody">{v.body}</div> : null}');
  const allMd = mutateSrc(team, 'reply && !v.empty ? safeMd(v.body)', '!v.empty ? safeMd(v.body)');
  for (const [what, card, base, ask] of [
    ['回显卡的正文不走 Markdown 了（星号与反引号原样露着）', noMd, BASE, ASK],
    ['用户直达的那一行也交给 Markdown（行首 # 会被排成大标题）', allMd, BASE, ASK],
    ['渲染器打开原始 HTML', team, mutateSrc(BASE, 'html: false', 'html: true'), ASK],
    ['renderMd 绕开那个实例、自己另开一个', team, BASE,
      mutateSrc(ASK, 'const md = _harnessMdInstance();', 'const md = window.markdownit({ html: true });')],
    ['没有渲染器时的兜底不转义', team, BASE,
      mutateSrc(ASK, "return '<p>' + esc(text).replace(/\\n/g, '<br>') + '</p>';", "return '<p>' + text + '</p>';")],
    ['气泡另走一份画法（回显卡与气泡不是同一套）', team, BASE,
      mutateSrc(ASK, 'b.innerHTML = renderMd(text);', 'b.innerHTML = esc(text);')],
  ]) assert.equal(uses(card, base, ask), false, what + '：判据没报');
  // 渲染器抛了、画出一片空白：卡片退回纯文本，不许因为画不出来就没了
  const safe = (card) => card.includes("function safeMd(body) {\n  try {\n    return String(renderMd(body) || '').trim();\n  } catch (_) {\n    return '';\n  }\n}");
  assert.equal(safe(CARD), true, '现状');
  assert.equal(safe(mutateSrc(CARD, "  } catch (_) {\n    return '';\n  }\n}", "  } catch (_) {\n    throw _;\n  }\n}")), false, '变异（吞不住了）：判据没报');
});

test('卡的正文：用户的话照原样换行；Markdown 那一种不写死换行（与会话流正文同一个组件、同一套排法）', () => {
  const bare = (css) => css.replace(/\/\*[\s\S]*?\*\//g, '');
  const body = (css, sel) => {
    const m = bare(css).match(new RegExp('(?:^|\\n)' + sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' \\{([^}]*)\\}'));
    return m ? m[1] : '';
  };
  // 容器不写 pre-wrap：Markdown 产物里标签之间的换行会变成空行。按原样换行只给纯文本那一种（用户自己的话）
  const wraps = (css) => /white-space: pre-wrap;/.test(body(css, 'html:root .fl-tcbody')) && !/white-space: pre-wrap/.test(body(css, 'html:root .fl-tcard > .fl-md'));
  assert.equal(wraps(CSS), true, '现状：纯文本那一种才写死换行');
  assert.equal(wraps(mutateSrc(CSS, '  color: var(--fl-fg);\n  white-space: pre-wrap;\n  overflow-wrap: anywhere;\n}\nhtml:root .fl-tcard > .fl-md',
    '  color: var(--fl-fg);\n  overflow-wrap: anywhere;\n}\nhtml:root .fl-tcard > .fl-md')), false, '变异（用户的话不按原样换行了）：判据没报');
  assert.equal(wraps(mutateSrc(CSS, 'html:root .fl-tcard > .fl-md { margin-top: 6px; }',
    'html:root .fl-tcard > .fl-md { margin-top: 6px; white-space: pre-wrap; }')), false, '变异（Markdown 容器又写死了换行）：判据没报');
  // 长了的先收着：底部渐隐、点开才看全
  const fade = (css) => /\.fl-tcard\.longfold > :is\(\.fl-tcbody, \.fl-md\) \{[^}]*mask-image: linear-gradient\(to bottom, #000 70%, transparent 100%\)/.test(bare(css))
    && /\.fl-tcard\.longfold\.open > :is\(\.fl-tcbody, \.fl-md\) \{[^}]*mask-image: none/.test(bare(css));
  assert.equal(fade(CSS), true, '现状');
  assert.equal(fade(mutateSrc(CSS, 'html:root .fl-tcard.longfold.open > :is(.fl-tcbody, .fl-md) {\n  max-height: none;\n  -webkit-mask-image: none;\n          mask-image: none;\n}',
    'html:root .fl-tcard.longfold.open > :is(.fl-tcbody, .fl-md) {\n  max-height: none;\n}')), false, '变异（点开之后还蒙着一层）：判据没报');
});

test('@ 下拉：只有「团队开着的负责人」才带岗位候选，岗位排在文件前面', () => {
  assert.ok(INPUT.includes("import { applyPostMention, atMentionable, mayDirect, mentionList, mentionPosts, parseDirect,\n  rosterNames, rosterPosts } from './teamdirect.js';"));
  assert.ok(INPUT.includes("if (team && team.role === 'lead' && atMentionable(before, at)) {"), '成员 / 关了团队的会话不带');
  assert.ok(INPUT.includes("mentionPosts(posts, query, new Set(team.members.map(m => m.team_name)))"), '谁已就位看成员会话');
  assert.ok(INPUT.includes('if (!_HG.mention || !_mentionReq.live(mine)) return;\n        _HG.mention = { ..._HG.mention, posts'),
    '已经作废的那一次查询，迟到响应丢掉；补结果是整个换一份（就地改了仓库判它没变，下拉不重画）');
  // 下拉怎么排（视图模型）：两组都在时各带组名、角色在前；文件的序号接在岗位后面；谁已就位写在项上
  const rows = CMODEL.mentionItems({ posts: [{ name: '审核', seated: true }], files: [{ name: 'a.js', path: 'D:/w/a.js' }] });
  const head = (t) => rows.findIndex((r) => r.head === t);
  assert.ok(head('团队角色') === 0 && head('团队角色') < head('文件'), '两组都在时各带组名，角色在最前');
  assert.deepEqual(rows.filter((r) => !r.head).map((r) => [r.mi, r.name, r.sub]),
    [[0, '@审核', '已就位'], [1, 'a.js', 'D:/w/a.js']], '文件的序号接在岗位后面');
  assert.equal(CMODEL.mentionItems({ posts: [{ name: '执行', seated: false }], files: [] })[0].sub, '还没就位，@ 它的时候自动拉起');
  assert.equal(CMODEL.mentionItems({ posts: [{ name: '审核' }], files: [] }).some((r) => r.head), false, '只有一组时不带组名');
  assert.ok(INPUT.includes('const all = m ? mentionList(m) : [];') && INPUT.includes('selectMention(all[m.sel >= 0 ? m.sel : 0]);'),
    '上下键走合并后的那张表');
  assert.ok(INPUT.includes("if (it.kind === 'post') {") && INPUT.includes('const got = applyPostMention(_hgInput.value, m.at, it.name);'));
  assert.ok(MAIN.includes('const team = teamOf(_HG.sessions, _HG.sid);\n    updateMention(team);'), '当前会话在团队里的位置由调用方给');
  assert.ok(MAIN.includes('mentionPick: (i) => { if (_HG.mention) selectMention(mentionList(_HG.mention)[i]); }'),
    '鼠标点也走合并后的那张表（组件交回下标）');
  assert.ok(!MAIN.includes('selectMention(_HG.mention.files['), '只认 files 的话点岗位会点出 undefined');
});

test('点击委托：「查看完整过程」切会话——在消息流的委托里，不直绑 onclick；卡的展开归组件自己管', () => {
  assert.ok(MAIN.includes("import { mentionList, teamRowClick } from './teamdirect.js';"));
  const fn = MAIN.slice(MAIN.indexOf('async function _hgFlowClick2(e) {'), MAIN.indexOf('async function _hgFlowClick2(e) {') + 300);
  assert.ok(fn.indexOf('if (teamRowClick(e, switchTo)) return;') > 0 && fn.indexOf('if (teamRowClick(e, switchTo)) return;') < 200);
  assert.ok(!/\.onclick\s*=/.test(TD), 'innerHTML 随快照恢复时直绑的 onclick 会丢');
  assert.ok(TD.includes("const btn = e.target.closest('[data-hg-team-go]');"), '委托只认「查看完整过程」那颗按钮');
  assert.ok(!TD.includes('data-hg-team-fold'), '正文长了的展开记在视图记忆里，由卡片组件管，不走委托');
  assert.ok(TD.includes('go(btn.dataset.hgTeamGo);'), '切到成员的会话');
  assert.ok(CARD.includes("onClick={(e) => { press(e); vm.flip('fold', row.rowId); }}"), '卡上的「展开」走视图记忆（与用户气泡的「展开全文」同一个记法）');
});

test('发送分流：排在拼引用与忙时排队之前；是不是直达由后端说了算', () => {
  const send = CHAT.slice(CHAT.indexOf('  async function send() {'), CHAT.indexOf('  async function stopGen() {'));
  const at = (s) => { const i = send.indexOf(s); assert.ok(i > 0, 'send() 里找不到：' + s); return i; };
  const DIRECT_ASK = "if (mayDirect(text) && teamOf(_HG.sessions, _HG.sid).role === 'lead') {";
  assert.ok(at('if (sendRefusedByTeam()) return;') < at(DIRECT_ASK), '成员会话先被拦下');
  assert.ok(at('try { direct = await sendDirect(text); }') < at('text = quoteHead(_HG.quote) + text;'), '排在拼引用之前');
  assert.ok(at('if (direct) return;') < at('if (_HG.busy) {'), '排在忙时排队之前：直达不等负责人');
  // 等后端判定的这会儿输入框还没取走：再按回车不许把同一句再判一次
  assert.ok(at('if (_hgDirectAsking) return;') < at('try { direct = await sendDirect(text); }'), '进去之前先问有没有一次在判');
  assert.ok(send.includes('finally { _hgDirectAsking = false; }'), '判定完了（成了、抛了都算）才放下');
  const dir = CHAT.slice(CHAT.indexOf('  async function sendDirect(text) {'), CHAT.indexOf('  async function send() {'));
  assert.ok(dir.includes("fetch('/api/harness/team/direct',"));
  assert.ok(dir.includes('body: JSON.stringify({sid, text, prefix: quote, images, files})'), '引用走 prefix、附件跟着走');
  assert.ok(dir.includes('} catch (_) { return false; }'), '网络异常：不确定就按普通消息再发一次');
  assert.ok(dir.includes("j.ok === false && j.code !== 'TEAM_DISABLED' && j.code !== 'TEAM_CALLER_UNKNOWN') {"),
    '这个会话此刻用不了团队：照常发');
  assert.ok(dir.includes('return false;') && dir.includes('if (!j.direct) {'), '后端说不是直达：照常发');
  assert.ok(dir.includes("_hgInput.value = ''; _hgInput.style.height = 'auto'; renderOverlay('');"), '送到了才清输入框');
  assert.ok(dir.includes('if (quote) setQuote(null);') && dir.includes('_hgHistAppend(sid, text);'));
  assert.ok(dir.includes('const out = directOutcome(j.results);'), '没送到 / 在排队要提示');
  assert.ok(dir.includes('refreshSessions();'), '可能有岗位是刚被 @ 起来的');
  assert.ok(CHAT.includes("import { directOutcome, mayDirect } from './teamdirect.js';"));
  // 普通发送的引用拼法与 prefix 是同一个函数：两条路给成员 / 负责人看的引用一个样
  assert.ok(CHAT.includes('text = quoteHead(_HG.quote) + text;') && CHAT.includes("return `[引用 ${q.who} 的消息]\\n${qt}\\n\\n[我的问题]\\n`;"));
});

test('编队弹窗保存之后作废 @ 候选的岗位表缓存', () => {
  assert.ok(ROSTER.includes("import { rosterForget } from './teamdirect.js';"));
  const save = ROSTER.slice(ROSTER.indexOf('const jr = await r.json();'), ROSTER.indexOf('export { openTeamRoster'));
  assert.ok(save.indexOf('if (!jr.ok) {') < save.indexOf('rosterForget();'), '没保存上不作废');
  assert.ok(TD.includes("fetch('/api/harness/team/roster')") &&
    TD.includes('function rosterForget() { _roster = { at: 0, posts: null, pending: null, failedAt: 0 }; }'));
  assert.ok(TD.includes('.catch(() => { _roster.pending = null; _roster.failedAt = Date.now(); return []; });'),
    '取不到岗位表：没有候选而已，不挡发送；记下失败的时刻，这一阵不重取');
});

// ---- 接线函数体配假 DOM 真跑（这一批没有条件在真界面上看，DOM 这几步至少真执行一遍）----

function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const b = src.indexOf('\n  }\n', a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + '\n  }\n'.length);
}
const tick = () => new Promise((r) => setImmediate(r));
/** input-fx.js 的高亮层真跑时要的最小文档：建出来的元素接得住 innerHTML。 */
const mkDoc = () => ({
  createElement: () => ({ html: '',
    set innerHTML(v) { this.html = v; },
    get innerHTML() { return this.html; } }),
});
/** 整个 teamdirect.js（去掉 import / export）放进 vm：fetch 用假的，时钟可拨（岗位表的缓存过期用）。 */
function loadTd(fx) {
  const src = TD.replace(/^import[^\n]*\n/gm, '').replace(/^export \{[\s\S]*?\};\n/m, '');
  const ctx = { fetch: fx.fetch };
  if (fx.clock) ctx.Date = { now: () => fx.clock.at };       // 拨时钟：缓存过期用
  vm.runInNewContext(src + '\nthis.M = { teamRowClick, rosterPosts, rosterForget, rosterNames };', ctx);
  return ctx.M;
}
const mkBtn = (attrs) => ({ dataset: {}, _attrs: attrs, hasAttribute(n) { return n in this._attrs; } });
/** 一次点击：target.closest 只认「查看完整过程」那颗按钮的数据位（别的元素上问什么都给 null，与真的 closest 一样）。 */
const mkEv = (btn) => ({ stopped: false, stopPropagation() { this.stopped = true; },
  target: { closest: (sel) => (sel === '[data-hg-team-go]' && btn && btn._attrs['data-hg-team-go'] ? btn : null) } });

test('真跑：岗位表取一次用一分钟；编队改了作废它；取不到给空表、过一阵才重取', async () => {
  const urls = [];
  const okFetch = (url) => { urls.push(url); return Promise.resolve({ json: () => Promise.resolve({ ok: true, posts: [{ name: '审核' }] }) }); };
  const T = loadTd({ banners: [], fetch: okFetch });
  assert.deepEqual(plain(await T.rosterPosts()), [{ name: '审核' }]);
  assert.deepEqual(plain(await T.rosterPosts()), [{ name: '审核' }]);
  assert.equal(urls.length, 1, '一分钟内不重复取');
  T.rosterForget();
  await T.rosterPosts();
  assert.equal(urls.length, 2, '编队保存之后重新取');
  // 过了一分钟就过期，重新取；没到一分钟不取
  const clock = { at: 1000000 };
  const aged = loadTd({ banners: [], fetch: okFetch, clock });
  await aged.rosterPosts();
  assert.equal(urls.length, 3);
  clock.at += 59000;
  await aged.rosterPosts();
  assert.equal(urls.length, 3, '没到一分钟：还用缓存');
  clock.at += 2000;
  await aged.rosterPosts();
  assert.equal(urls.length, 4, '过了一分钟：重新取');
  assert.equal(urls[0], '/api/harness/team/roster');
  // 取不到：给空表；紧接着的几次不再发请求（高亮层每敲一个字都会来问），过一阵才重取
  let tries = 0;
  const badClock = { at: 5000000 };
  const bad = loadTd({ banners: [], clock: badClock, fetch: () => { tries++; return Promise.reject(new Error('断网')); } });
  assert.deepEqual(plain(await bad.rosterPosts()), []);
  assert.deepEqual(plain(await bad.rosterPosts()), []);
  assert.deepEqual(plain(await bad.rosterNames()), [], '刚取失败：岗位名给空数组，不是 null');
  badClock.at += 4900;
  await bad.rosterPosts();
  assert.equal(tries, 1, '还没过 5 秒：不重取');
  badClock.at += 200;
  assert.equal(bad.rosterNames(), null, '过了这一阵：又回到「没取到过」，下一次会重取');
  await bad.rosterPosts();
  assert.equal(tries, 2, '过一阵照常再取');
});

test('真跑：点「查看完整过程」切到成员的会话；别的点击不接；卡上的「展开」不归它管', () => {
  const T = loadTd({ banners: [], fetch: () => Promise.reject(new Error('不发请求')) });
  const went = [];
  const go = mkBtn({ 'data-hg-team-go': 1 });
  go.dataset.hgTeamGo = 'member-1';
  const hit = mkEv(go);
  assert.equal(T.teamRowClick(hit, (sid) => went.push(sid)), true);
  assert.deepEqual(went, ['member-1']);
  assert.equal(hit.stopped, true, '不让这一击再冒泡到消息流的别的委托');
  const none = mkEv(null);
  assert.equal(T.teamRowClick(none, () => went.push('x')), false, '不是卡上那颗按钮的点击');
  assert.equal(none.stopped, false);
  const fold = mkBtn({ 'data-hg-team-fold': 1 });
  assert.equal(T.teamRowClick(mkEv(fold), () => went.push('不该来')), false,
    '「展开」是卡片组件自己的按钮，委托里没有这一支了');
  const lost = mkEv(mkBtn({ 'data-hg-team-go': 1 }));
  lost.target.closest('[data-hg-team-go]').dataset.hgTeamGo = '';
  assert.equal(T.teamRowClick(lost, () => went.push('不该来')), true);
  assert.deepEqual(went, ['member-1'], '没有会话号的按钮点了也不切');
  assert.equal(T.teamRowClick(mkEv(go), null), true, '没给切会话的函数也不崩');
});

/** input-fx.js 的候选下拉五个函数 + teamdirect 的纯函数段，配假输入框真跑。 */
function loadMention(fx) {
  const ctx = { _hgInput: fx.input, _hgConn: { meta: { cwd: 'D:/w' } }, _hgMentionEl: fx.el,
    _HG: fx.hg, fetch: (...a) => fx.fetch(...a), rosterPosts: (...a) => fx.rosterPosts(...a), esc,
    renderOverlay: (t) => fx.calls.push(['overlay', t]), nextFrame: (fn) => fn(),
    _HG_MENTION_FILES: [] };
  const fns = ['function closeMention() {', 'function updateMention(team) {', 'function renderMention() {',
    'function handleMentionKey(e) {', 'function selectMention(it) {'].map((h) => cutFn(INPUT, h)).join('\n');
  vm.runInNewContext('let _hgTeam = null;\n' + GUARD + '\nconst _mentionReq = guard();\n' + PURE + '\n' + fns +
    '\nthis.M = { updateMention, renderMention, handleMentionKey, selectMention, closeMention };', ctx);
  return ctx.M;
}
/** 把界面状态里的 @ 下拉、输入框衬底画成 HTML 串：直接渲染真的组件（pop/mention.jsx、composer/overlay.jsx），
 *  去掉最外层那个容器——这里要的是「状态长什么样」，不照组件的画法另拼一份（拼的两处与组件不一致过）。 */
const { createElement: h } = await import('react');
const renderUi = await serverRenderer();
const { MentionDrop } = await web('harness/pop/mention.js');
const { InputOverlay } = await web('harness/composer/overlay.js');
const { createStore } = await web('core/store.js');
const UI_ON = { mentionPick() {}, overlayEl() {} };
const DROP_OPEN = '<div class="hg-mention-drop">';
const OVERLAY_OPEN = '<div class="hg-input-overlay" aria-hidden="true">';
const dropHtml = (fx) => {
  const html = renderUi(h(MentionDrop, { store: createStore({ mention: fx.hg.mention }), on: UI_ON }));
  return html ? html.slice(DROP_OPEN.length, -6) : '';
};
const overlayHtml = (fx) =>
  renderUi(h(InputOverlay, { store: createStore({ overlay: fx.hg.overlay }), on: UI_ON })).slice(OVERLAY_OPEN.length, -6);
const mkInput = (value, caret) => ({ value, style: {}, sel: null,
  selectionStart: caret == null ? value.length : caret,
  focus() { this.focused = true; }, setSelectionRange(a, b) { this.sel = [a, b]; } });
const LEAD = { role: 'lead', members: [{ team_name: '审核' }, { team_name: 'worker#1' }] };
const POSTS4 = [{ name: '审核' }, { name: '设计' }, { name: '执行' }];
const FILES1 = [{ name: 'a.js', path: 'D:/w/a.js' }];
function mkFx(value, team, posts) {
  const fx = { input: mkInput(value), el: { style: { display: 'none' }, innerHTML: '' }, hg: { mention: null },
    calls: [], team, posts: posts === undefined ? POSTS4 : posts,
    fetch: () => Promise.resolve({ json: () => Promise.resolve({ ok: true, files: FILES1 }) }),
    rosterPosts: () => Promise.resolve(fx.posts) };
  fx.M = loadMention(fx);
  return fx;
}

test('真跑 @ 下拉：团队负责人的输入框里，岗位一组排在文件前面，标出谁已就位', async () => {
  const fx = mkFx('@审', LEAD);
  fx.input.selectionStart = 2;
  fx.M.updateMention(fx.team);
  assert.notEqual(fx.hg.mention, null, '下拉开着');
  assert.equal(dropHtml(fx), '<div class="hg-pop-empty">搜索文件…</div>', '先画 loading');
  await tick(); await tick();
  assert.equal(fx.hg.mention.posts.length, 1);
  const html = dropHtml(fx);
  const a = html.indexOf('>团队角色<'), b = html.indexOf('@审核'), c = html.indexOf('>文件<'), d = html.indexOf('<b>a.js</b>');
  assert.ok(0 <= a && a < b && b < c && c < d, [a, b, c, d].join(','));
  assert.ok(html.includes('<span>已就位</span>'));
  assert.ok(html.includes('data-mi="0"') && html.includes('data-mi="1"'), '岗位 0、文件 1：上下键按这个序号走');
  assert.ok(!html.includes('无匹配文件'));

  // 换一个岗位没就位的负责人：写「还没就位」
  const g = mkFx('@执', { role: 'lead', members: [] });
  g.M.updateMention(g.team);
  await tick(); await tick();
  assert.ok(dropHtml(g).includes('<b>@执行</b><span>还没就位，@ 它的时候自动拉起</span>'));
  assert.ok(!dropHtml(g).includes('@审核'), '只列对得上已打的字的');
});

test('真跑 @ 下拉：不是团队负责人、或者 @ 不在行首 / 空白后面，就没有岗位这一组', async () => {
  for (const team of [{ role: 'member', members: [] }, { role: 'none', off: true, members: [] }, null]) {
    const fx = mkFx('@审', team);
    fx.M.updateMention(team);
    await tick(); await tick();
    assert.ok(dropHtml(fx).includes('<b>a.js</b>') && !dropHtml(fx).includes('团队角色'), '只列文件');
    assert.equal(fx.hg.mention.posts, null);
  }
  const mail = mkFx('x@审', LEAD);
  mail.input.selectionStart = 3;
  mail.M.updateMention(mail.team);
  await tick(); await tick();
  assert.ok(!dropHtml(mail).includes('团队角色'), '紧跟在字后面的 @ 不带岗位——哪怕后面打的字对得上岗位名');
  assert.notEqual(mail.hg.mention, null, '文件那一组照常：对不上的 @ 还是文件引用');
  // 负责人打了一个对不上任何岗位的 @：岗位那一组是空的、先回来——不能因此把下拉关掉，
  // 晚到的文件那一组还要画出来
  const miss = mkFx('@zz', LEAD);
  miss.M.updateMention(miss.team);
  await tick(); await tick();
  assert.notEqual(miss.hg.mention, null, '下拉没关');
  assert.ok(dropHtml(miss).includes('<b>a.js</b>') && !dropHtml(miss).includes('团队角色'));
  // 岗位、文件都对不上：关掉
  const none2 = mkFx('@zz', LEAD);
  none2.fetch = () => Promise.resolve({ json: () => Promise.resolve({ ok: true, files: [] }) });
  none2.M.updateMention(none2.team);
  await tick(); await tick();
  assert.equal(none2.hg.mention, null);
  const mid = mkFx('看下 @审 这个', LEAD);
  mid.input.selectionStart = 5;
  mid.M.updateMention(mid.team);
  await tick(); await tick();
  assert.ok(dropHtml(mid).includes('团队角色'), '空白后面的 @ 带');
  // 对照（变异）：门拿掉，成员会话也带岗位
  const ungated = INPUT.replace("if (team && team.role === 'lead' && atMentionable(before, at)) {", 'if (true) {');
  assert.notEqual(ungated, INPUT);
  const bad = mkFx('x@审', { role: 'member', members: [] });
  const src2 = GUARD + '\nconst _mentionReq = guard();\n' + PURE + '\n' + ['function updateMention(team) {', 'function renderMention() {', 'function closeMention() {']
    .map((h) => cutFn(ungated, h)).join('\n') + '\nthis.M = { updateMention };';
  const c2 = { _hgInput: bad.input, _hgConn: { meta: { cwd: 'D:/w' } }, _hgMentionEl: bad.el,
    _HG: bad.hg, fetch: (...a) => bad.fetch(...a), rosterPosts: (...a) => bad.rosterPosts(...a), esc };
  vm.runInNewContext(src2, c2);
  bad.input.selectionStart = 3;
  c2.M.updateMention({ role: 'member', members: [] });
  await tick(); await tick();
  assert.ok(dropHtml(bad).includes('团队角色'), '变异之后成员会话、字后面的 @ 也带岗位');
});

test('真跑 @ 下拉：上下键跨着两组走；选中岗位插入「@岗位名 」，选中文件还是老样子', async () => {
  const fx = mkFx('@', LEAD);
  fx.M.updateMention(fx.team);
  await tick(); await tick();
  assert.equal(fx.hg.mention.posts.length, 3);
  const key = (k) => fx.M.handleMentionKey({ key: k, preventDefault() { fx.calls.push(['pd', k]); } });
  assert.equal(key('ArrowDown'), true);
  assert.equal(fx.hg.mention.sel, 0);
  assert.ok(dropHtml(fx).includes('<button type="button" class="hg-mention-item sel" data-mi="0"><b>@审核</b>'));
  key('ArrowDown'); key('ArrowDown'); key('ArrowDown');
  assert.equal(fx.hg.mention.sel, 3, '走到文件那一项');
  assert.ok(dropHtml(fx).includes('<button type="button" class="hg-mention-item sel" data-mi="3"><b>a.js</b>'));
  key('ArrowDown');
  assert.equal(fx.hg.mention.sel, 0, '到底回头');
  key('ArrowUp');
  assert.equal(fx.hg.mention.sel, 3);
  key('ArrowDown');
  assert.equal(fx.M.selectMention(fx.hg.mention.posts[0]), undefined);
  assert.equal(fx.input.value, '@审核 ');
  assert.deepEqual(fx.input.sel, [4, 4]);
  assert.equal(fx.input.focused, true);
  assert.equal(fx.hg.mention, null, '选完就关');
  assert.equal(fx.hg.mention, null);
  assert.deepEqual(fx.calls.slice(0, 7), [['pd', 'ArrowDown'], ['pd', 'ArrowDown'], ['pd', 'ArrowDown'], ['pd', 'ArrowDown'],
    ['pd', 'ArrowDown'], ['pd', 'ArrowUp'], ['pd', 'ArrowDown']]);
  assert.deepEqual(fx.calls.slice(7), [['overlay', '@审核 ']], '选中岗位不走文件高亮，但高亮层当场重画一次：这个名字标出来');
  // 选文件：插入路径、登记高亮
  const fy = mkFx('看 @a', LEAD, []);
  fy.input.selectionStart = 4;
  fy.M.updateMention(fy.team);
  await tick(); await tick();
  fy.M.handleMentionKey({ key: 'Tab', preventDefault() {} });
  assert.equal(fy.input.value, '看 D:/w/a.js ');
  assert.deepEqual(fy.calls, [['overlay', '看 D:/w/a.js ']], '文件才走高亮');
  // 这一来 @ 已经关了 / 挪了位：迟到的岗位表响应丢掉
  const late = mkFx('@审', LEAD);
  let give;
  late.rosterPosts = () => new Promise((r) => { give = r; });
  late.M.updateMention(late.team);
  late.M.closeMention();
  give(POSTS4);
  await tick(); await tick();
  assert.equal(late.hg.mention, null);
  assert.equal(late.hg.mention, null);
});

/** chatctl.js 的发送分流那一段（quoteHead + sendDirect），配假的输入框、附件、请求真跑。 */
function mkSend(reply) {
  const calls = [];
  const fx = { calls, hg: { sid: 'L', attsBy: { L: [1] }, histNav: { i: 1 },
    quote: { who: '负责人', text: '上一条回复' },
    atts: [{ isImg: true, path: 'D:/a.png' }, { isImg: false, path: 'D:/b.txt' }] },
    input: mkInput('  @审核 看一下  '), sent: [] };
  fx.fetch = (url, opt) => { fx.sent.push([url, JSON.parse(opt.body)]); return reply(opt); };
  const ctx = { _HG: fx.hg, _hgInput: fx.input, directOutcome: M.directOutcome,
    clearAtts: () => calls.push(['clearAtts']), renderOverlay: (t) => calls.push(['overlay', t]),
    setQuote: (q) => calls.push(['setQuote', q]), _hgHistAppend: (sid, text) => calls.push(['hist', sid, text]),
    showBanner: (t, ms, warn) => calls.push(['banner', t, ms, warn]), refreshSessions: () => calls.push(['refresh']),
    fetch: (url, opt) => fx.fetch(url, opt) };
  vm.runInNewContext(cutFn(CHAT, 'function quoteHead(q) {') + '\n' + cutFn(CHAT, 'async function sendDirect(text) {') +
    '\nthis.M = { sendDirect, quoteHead };', ctx);
  fx.M = ctx.M;
  return fx;
}
const json = (data) => () => Promise.resolve({ json: () => Promise.resolve(data) });
const TEXT = '@审核 看一下';

test('真跑发送分流：请求带着原文、引用（另走 prefix）与附件；送到了才清输入框', async () => {
  const fx = mkSend(json({ ok: true, direct: true, results: [{ post: '审核', sent: true }] }));
  assert.equal(await fx.M.sendDirect(TEXT), true);
  assert.deepEqual(fx.sent, [['/api/harness/team/direct', { sid: 'L', text: TEXT,
    prefix: '[引用 负责人 的消息]\n上一条回复\n\n[我的问题]\n', images: ['D:/a.png'], files: ['D:/b.txt'] }]]);
  assert.equal(fx.input.value, '');
  assert.equal(fx.input.style.height, 'auto');
  assert.deepEqual(fx.calls, [['overlay', ''], ['clearAtts'], ['setQuote', null], ['hist', 'L', TEXT], ['refresh']],
    '全送到了不弹提示（那一行上写着呢）');
  assert.deepEqual(fx.hg.attsBy, {}, '附件的暂存一并带走');
  assert.equal(fx.hg.histNav, null);
  // 引用太长照旧截断；没有引用就没有 prefix
  assert.equal(fx.M.quoteHead({ who: 'a', text: 'x'.repeat(2001) }), '[引用 a 的消息]\n' + 'x'.repeat(2000) + '…（引用已截断）\n\n[我的问题]\n');
  const noq = mkSend(json({ ok: true, direct: true, results: [{ post: '审核', queued: true }] }));
  noq.hg.quote = null;
  assert.equal(await noq.M.sendDirect(TEXT), true);
  assert.equal(noq.sent[0][1].prefix, '');
  assert.deepEqual(noq.calls.filter((c) => c[0] !== 'overlay' && c[0] !== 'clearAtts' && c[0] !== 'hist' && c[0] !== 'refresh'),
    [['banner', '成员在忙，这句话排进了它的队列', 2600, false]]);
});

test('真跑发送分流：不是直达、被拒、网络异常各自怎么办——话不许无声消失', async () => {
  const untouched = (fx) => { assert.equal(fx.input.value, '  @审核 看一下  '); assert.deepEqual(fx.calls, []); };
  const notDirect = mkSend(json({ ok: true, direct: false }));
  assert.equal(await notDirect.M.sendDirect(TEXT), false, '后端说不是直达：照常往下发');
  untouched(notDirect);
  assert.equal(notDirect.hg.quote.text, '上一条回复', '引用留给普通发送去拼');
  const off = mkSend(json({ ok: false, code: 'TEAM_DISABLED', err: '这个会话没有开启团队' }));
  assert.equal(await off.M.sendDirect(TEXT), false, '会话列表慢半拍：照常往下发');
  untouched(off);
  const gone = mkSend(json({ ok: false, code: 'TEAM_CALLER_UNKNOWN', err: '认不出调用者' }));
  assert.equal(await gone.M.sendDirect(TEXT), false);
  const net = mkSend(() => Promise.reject(new Error('断网')));
  assert.equal(await net.M.sendDirect(TEXT), false, '网络异常：按普通消息再试一次');
  untouched(net);
  const void0 = mkSend(() => Promise.resolve({ json: () => Promise.resolve(null) }));
  assert.equal(await void0.M.sendDirect(TEXT), false, '后端没给出话：也按普通消息发');
  for (const code of ['TEAM_POST_LAUNCH_INVALID', 'TEAM_INVALID_ARGUMENT', 'TEAM_LEAD_REQUIRED']) {
    const refused = mkSend(json({ ok: false, code, err: '「审核」岗配的方案已经不存在' }));
    assert.equal(await refused.M.sendDirect(TEXT), true, '被后端拒了：这一条到此为止');
    assert.equal(refused.input.value, '  @审核 看一下  ', '原文留在输入框里');
    assert.deepEqual(refused.calls, [['banner', '「审核」岗配的方案已经不存在', 4200, true]], code);
    assert.equal(refused.hg.quote.text, '上一条回复', '引用也没被吃掉');
  }
  const part = mkSend(json({ ok: true, direct: true,
    results: [{ post: '审核', err: '成员会话没起来：端口被占' }, { post: '设计', sent: true }] }));
  assert.equal(await part.M.sendDirect(TEXT), true);
  assert.equal(part.input.value, '', '另一个送到了：输入框照清');
  assert.ok(part.calls.some((c) => c[0] === 'banner' && c[1] === '「审核」没送到：成员会话没起来：端口被占' && c[3] === true));
});

// ---- 着色：输入框里只有会被送达的 @ 记号标色 ----
// （用户拍板「一个@接一个成员，并且不支持@加空格这种，@之后，只有满足条件的，要标记不同颜色，
//   让用户知道，我真的@成功了」）。规则在后端；这里是与后端同一段切分的另一份实现，
// 两边逐句对拍在 tests/test_team_direct_parity.py。
const NAMES4 = ['审核', '设计', '执行', 'ui-review'];

test('parseDirect：会被送达的 @ 记号（原文里的位置）与正文', () => {
  const run = (t, m = M) => plain(m.parseDirect(t, NAMES4));
  assert.deepEqual(run('@审核 看一下'), { targets: [{ name: '审核', start: 0, end: 3 }], body: '看一下' });
  assert.deepEqual(run('  @设计 @执行 接口按 v2 来'), { targets: [
    { name: '设计', start: 2, end: 5 }, { name: '执行', start: 6, end: 9 }], body: '接口按 v2 来' },
    '位置是原文里的：行首空白算在内');
  assert.deepEqual(run('@审核，帮我看下'), { targets: [{ name: '审核', start: 0, end: 3 }], body: '帮我看下' },
    '名字后面直接跟标点也算；标点不进正文、也不进标色的区间');
  assert.deepEqual(run('@设计、执行 接口按 v2 来'),
    { targets: [{ name: '设计', start: 0, end: 3 }], body: '执行 接口按 v2 来' }, '顿号连写不支持：第二个名字不带 @，是正文');
  for (const t of ['@ 审核 看一下', '你好 @审核', '@张三 看一下', '@审核2 看看', '', '   ']) {
    assert.deepEqual(run(t).targets, [], JSON.stringify(t) + '：没有会被送达的记号');
    assert.equal(run(t).body, t.trim(), '原样交给负责人');
  }
  assert.deepEqual(run('@设计 @ 执行 看看'), { targets: [{ name: '设计', start: 0, end: 3 }], body: '@ 执行 看看' },
    '第二个 @ 后面加空格：从它开始全是正文，第一个照送');
  assert.deepEqual(run('@审核 @审核 看一下').targets.map((m) => m.name), ['审核', '审核'], '重复点名各占一条（后端发的时候去重）');
  assert.deepEqual(run('@ui-review，看一下').targets.map((m) => m.name), ['ui-review'], '连字符是岗位名能有的字符');
  // 非 BMP 的字符（CJK 扩展区的汉字）在 JS 字符串里是两个码元：名字字符得按码点问
  const ext = '\u{20000}';
  assert.deepEqual(run('@审核' + ext + '看一下').targets, [], '名字后面的汉字算进记号：记号不再是岗位，整句不给它标色');
  assert.deepEqual(plain(M.parseDirect('@' + ext + '号 看一下', [ext + '号'])),
    { targets: [{ name: ext + '号', start: 0, end: 4 }], body: '看一下' }, '岗位名里有这样的汉字：位置是码元的下标');
  assert.deepEqual(plain(M.parseDirect('@' + ext + ' 看一下', [ext + '号'])).targets, [], '只打到名字的一半不算');
  // 变异对照：三处「照后端写」的认定各拆一处，结果必须变
  const byUnit = load(mutateSrc(PURE, 'if (!NAME_CHAR.test(c)) break;', 'if (!NAME_CHAR.test(s[j])) break;'));
  assert.equal(plain(byUnit.parseDirect('@审核' + ext + '看一下', NAMES4)).targets.length, 1,
    '变异之后按码元问：半个代理对不是字母，记号短一截，把送不到的标成送得到');
  const asciiWord = load(mutateSrc(PURE, String.raw`const NAME_CHAR = /[\p{L}\p{N}_-]/u;`, String.raw`const NAME_CHAR = /[\w-]/u;`));
  assert.equal(plain(asciiWord.parseDirect('@审核 看一下', NAMES4)).targets.length, 0, 'JS 的 \w 不认中文');
  const noDigit = load(mutateSrc(PURE, String.raw`const NAME_CHAR = /[\p{L}\p{N}_-]/u;`, String.raw`const NAME_CHAR = /[\p{L}_-]/u;`));
  assert.equal(plain(noDigit.parseDirect('@审核2，看一下', ['审核2'])).targets.length, 0,
    '数字也是名字字符：不然「审核2」被切成「审核」');
  const noDash = load(mutateSrc(PURE, String.raw`const NAME_CHAR = /[\p{L}\p{N}_-]/u;`, String.raw`const NAME_CHAR = /[\p{L}\p{N}]/u;`));
  assert.equal(plain(noDash.parseDirect('@ui-review，看一下', NAMES4)).targets.length, 0);
  const noSep = load(mutateSrc(PURE, "const SEPARATORS = '，、；：';", "const SEPARATORS = '';"));
  assert.equal(plain(noSep.parseDirect('@审核，帮我看下', NAMES4)).body, '，帮我看下', '分隔标点进了正文');
  const bomIsSpace = load(mutateSrc(PURE, String.raw`const isSpace = (c) => c !== '\uFEFF' && `, 'const isSpace = (c) => '));
  assert.equal(plain(bomIsSpace.parseDirect('\ufeff@审核 看一下', NAMES4)).targets.length, 1, 'BOM 被当成空白');
  const jsSpace = load(mutateSrc(PURE, String.raw`const isSpace = (c) => c !== '\uFEFF' && /[\s\u001c-\u001f\u0085]/u.test(c);`,
    'const isSpace = (c) => /\s/.test(c);'));
  assert.equal(plain(jsSpace.parseDirect('\u001c@审核 看一下', NAMES4)).targets.length, 0, '后端算空白的那几个控制字符');
});

test('parseDirect：空白照后端认——BOM 不是空白，几个控制字符是', () => {
  const names = ['审核'];
  assert.deepEqual(plain(M.parseDirect('\ufeff@审核 看一下', names)).targets, [], 'BOM 开头：后端不去它，这句话不以 @ 开头');
  assert.equal(plain(M.parseDirect('\u001c@审核 看一下', names)).targets.length, 1, '后端把这几个控制字符当空白');
  assert.equal(plain(M.parseDirect('\u0085@审核 看一下', names)).targets.length, 1);
  assert.equal(plain(M.parseDirect('@审核\ufeff看一下', names)).body, '\ufeff看一下', '记号后面的 BOM 不当分隔');
});

/** 整个 teamdirect.js（岗位表缓存、rosterNames 都是真的）+ input-fx.js 的高亮层两个函数，配假的
 *  输入框、镜像层与请求真跑。 */
function loadOverlay(fx) {
  const src = TD.replace(/^import[^\n]*\n/gm, '').replace(/^export \{[\s\S]*?\};\n/m, '');
  const ctx = { ICO16: {}, esc, showBanner: () => {}, document: mkDoc(), fetch: (...a) => fx.fetch(...a),
    _hgInput: fx.input, _hgOverlayEl: fx.overlay, _HG_MENTION_FILES: fx.files, _HG: fx.hg };
  if (fx.clock) ctx.Date = { now: () => fx.clock.at };       // 拨时钟：失败之后多久才重取
  fx.ctx = ctx;
  // 上一次输入事件带来的团队位置：用例要能改它（换了会话 → 空的）
  Object.defineProperty(ctx, '_hgTeam', { get: () => fx.team, set: (v) => { fx.team = v; }, configurable: true });
  const fns = ['function _hgMentionReset() {', 'function directMarks(text, team) {', 'function renderOverlay(text, team) {']
    .map((h) => cutFn(INPUT, h)).join('\n');
  vm.runInNewContext(src + '\n' + fns +
    '\nthis.M = { renderOverlay, directMarks, rosterPosts, rosterForget, rosterNames, _hgMentionReset };', ctx);
  return ctx.M;
}
const LEAD2 = { role: 'lead', members: [] };
const POSTS2 = [{ name: '审核' }, { name: '设计' }];
function mkOv(value, team, opts = {}) {
  const fx = { input: mkInput(value), overlay: { innerHTML: '' }, hg: {}, files: opts.files || [], team, fetched: 0, urls: [],
    posts: opts.posts === undefined ? POSTS2 : opts.posts,
    fetch: (url) => {
      fx.fetched++; fx.urls.push(url);
      return Promise.resolve({ json: () => Promise.resolve({ ok: true, posts: fx.posts }) });
    } };
  fx.M = loadOverlay(fx);
  return fx;
}
const marked = (html) => html.match(/<span class="hg-mention-post">[^<]*<\/span>/g) || [];
const linked = (html) => html.match(/<span class="hg-mention-hl">[^<]*<\/span>/g) || [];
const POST3 = '<span class="hg-mention-post">@审核</span>';

test('真跑高亮层：只有会被送达的 @ 记号标色——正文里的、不是岗位的、@ 后加空格的都不标', async () => {
  const ov = mkOv('@审核 看一下 @设计', LEAD2);
  await ov.M.rosterPosts();                      // 岗位表已在缓存里：每敲一个字都能当场算
  ov.M.renderOverlay(ov.input.value, ov.team);
  assert.equal(overlayHtml(ov), POST3 + ' 看一下 @设计', '正文原样；正文里的 @设计 不标');
  ov.M.renderOverlay('@设计 @审核，接口按 v2 来', ov.team);
  assert.equal(overlayHtml(ov), '<span class="hg-mention-post">@设计</span> <span class="hg-mention-post">@审核</span>，接口按 v2 来',
    '两个目标各标一段，分隔标点不进标色的区间');
  ov.M.renderOverlay('@审核 @审核 看一下', ov.team);
  assert.deepEqual(marked(overlayHtml(ov)), [POST3, POST3], '重复点名两处都标');
  for (const text of ['@ 审核 看一下', '你好 @审核', '@张三 看一下', '@审核2 看看', '看 @src/a.js', '']) {
    ov.M.renderOverlay(text, ov.team);
    assert.equal(marked(overlayHtml(ov)).length, 0, JSON.stringify(text));
    assert.equal(overlayHtml(ov), '', JSON.stringify(text) + '：没有文件引用时镜像层是空的');
  }
  ov.M.renderOverlay('@设计 @ 执行 看看', ov.team);
  assert.equal(overlayHtml(ov), '<span class="hg-mention-post">@设计</span> @ 执行 看看',
    '@ 后面加空格的不是点名：不标，也不打断正文');
  assert.equal(ov.fetched, 1, '算标色不再取岗位表');
  // 省略 team：用上一次输入事件带来的那个；换了会话之后是空的，就不标
  ov.team = null;
  ov.M.renderOverlay('@审核 看一下');
  assert.equal(overlayHtml(ov), '');
  ov.team = LEAD2;
  ov.M.renderOverlay('@审核 看一下');
  assert.equal(overlayHtml(ov), POST3 + ' 看一下', '上一次输入事件带来的是负责人：照标');
  ov.M._hgMentionReset();                     // 换了会话：团队位置只能靠它来清，用例不替它清
  ov.M.renderOverlay('@审核 看一下');
  assert.equal(overlayHtml(ov), '', '换了会话：上个会话的团队位置不带过来');
  for (const team of [{ role: 'member', members: [] }, { role: 'none', off: true, members: [] }]) {
    ov.M.renderOverlay('@审核 看一下', team);
    assert.equal(overlayHtml(ov), '', '成员 / 关了团队的会话：那里的 @ 不会送达，不标');
  }
});

test('真跑高亮层：岗位表没取到先不标，取回来输入框还是这一句才补画；用户接着打了就不画', async () => {
  const ov = mkOv('@审核 看一下', LEAD2);
  ov.M.renderOverlay(ov.input.value, ov.team);
  assert.equal(overlayHtml(ov), '', '没取到岗位表：不猜');
  assert.deepEqual(ov.urls, ['/api/harness/team/roster'], '去取');
  await tick(); await tick();
  assert.equal(overlayHtml(ov), POST3 + ' 看一下', '取回来了：同一句补画');
  assert.deepEqual(plain(ov.M.rosterNames()), ['审核', '设计']);
  // 取到之前用户接着打了：过期的那一次丢掉
  const late = mkOv('@审', LEAD2);
  let give;
  late.fetch = () => new Promise((r) => { give = r; });
  late.M.renderOverlay(late.input.value, late.team);
  late.input.value = '@审核 看一下登录页';
  give({ json: () => Promise.resolve({ ok: true, posts: POSTS2 }) });
  await tick(); await tick();
  assert.equal(overlayHtml(late), '', '文本变了：这一次不画（下一次输入会重算）');
  late.M.renderOverlay(late.input.value, late.team);
  assert.equal(overlayHtml(late), POST3 + ' 看一下登录页', '下一次重画按新的文本算');
  // 编队改了（弹窗保存之后作废缓存）：名字跟着作废，标色按新编队来
  ov.M.rosterForget();
  assert.equal(ov.M.rosterNames(), null);
  ov.posts = [{ name: '探查' }];
  ov.M.renderOverlay('@审核 看一下', ov.team);
  await tick(); await tick();
  assert.equal(overlayHtml(ov), '', '审核不在编队里了：不再标');
  ov.M.renderOverlay('@探查 看一下', ov.team);
  assert.equal(overlayHtml(ov), '<span class="hg-mention-post">@探查</span> 看一下');
});

test('真跑高亮层：岗位表取不到时不会「失败 → 重画 → 再请求」地转下去', async () => {
  const clock = { at: 9000000 };
  const ov = mkOv('@审核 看一下', LEAD2);
  ov.clock = clock;
  ov.M = loadOverlay(ov);                         // 带时钟的那一份
  let tries = 0;
  ov.fetch = () => { tries++; return Promise.reject(new Error('后端正在重启')); };
  for (let i = 0; i < 5; i++) ov.M.renderOverlay(ov.input.value, ov.team);   // 用户还在敲
  await tick(); await tick(); await tick();
  for (let i = 0; i < 5; i++) ov.M.renderOverlay(ov.input.value, ov.team);
  await tick(); await tick(); await tick();
  assert.equal(tries, 1, '取失败之后的重画不再引出请求');
  assert.equal(overlayHtml(ov), '', '取不到岗位表：不标色（不猜）');
  ov.input.value = '@设计 看一下';
  for (let i = 0; i < 3; i++) ov.M.renderOverlay(ov.input.value, ov.team);
  await tick(); await tick();
  assert.equal(tries, 1, '没到 5 秒：换了一句、接着敲都不重取');
  clock.at += 5000;
  ov.M.renderOverlay(ov.input.value, ov.team);
  await tick(); await tick();
  assert.equal(tries, 2, '过了一阵：下一次重画再取');
  // 后端回来了：取到就标
  ov.fetch = () => Promise.resolve({ json: () => Promise.resolve({ ok: true, posts: POSTS2 }) });
  clock.at += 5000;
  ov.M.renderOverlay(ov.input.value, ov.team);
  await tick(); await tick();
  assert.equal(overlayHtml(ov), '<span class="hg-mention-post">@设计</span> 看一下');
});

test('真跑高亮层：取回来了、名字却读不到（缓存被改坏的那种情况）——不补画，也不再取', async () => {
  const ov = mkOv('@审核 看一下', LEAD2);
  // 人为：岗位名的同步读法永远说没取到。重画超过 20 次就让这一条当场报错——不然它会把
  // 整个测试进程带进一圈停不下来的微任务里，表现是「卡死」而不是「变红」
  vm.runInNewContext('const real = renderOverlay; let paints = 0; this.paints = () => paints;\n'
    + 'renderOverlay = function (a, b) { if (++paints > 20) throw new Error("补画停不下来"); return real(a, b); };'
    + '\nrosterNames = () => null;', ov.ctx);
  ov.ctx.renderOverlay(ov.input.value, ov.team);      // 经 vm 里那个带计数的入口
  await tick(); await tick(); await tick();
  assert.equal(ov.fetched, 1, '只取这一次');
  assert.equal(ov.ctx.paints(), 1, '名字读不到：补画那一下不做（做了也只会再去取）');
  assert.equal(overlayHtml(ov), '');
});

test('不变量：取岗位表的请求一旦了结，岗位名的同步读法就不再说「没取到」', async () => {
  // 高亮层靠这一条不会「失败 → 重画 → 再请求」：取回来之后的重画读得到名字（或读得到
  // 「空」，知道不用再问），只有从没取过才是 null
  const ok = loadTd({ banners: [], fetch: () => Promise.resolve({ json: () => Promise.resolve({ ok: true, posts: POSTS4 }) }) });
  await ok.rosterPosts();
  assert.deepEqual(plain(ok.rosterNames()), ['审核', '设计', '执行']);
  const empty = loadTd({ banners: [], fetch: () => Promise.resolve({ json: () => Promise.resolve({ ok: true, posts: [] }) }) });
  await empty.rosterPosts();
  assert.deepEqual(plain(empty.rosterNames()), [], '空编队是「有岗位表、里面没有岗位」，不是「没取到」');
  const nope = loadTd({ banners: [], fetch: () => Promise.resolve({ json: () => Promise.resolve({ ok: false }) }) });
  await nope.rosterPosts();
  assert.deepEqual(plain(nope.rosterNames()), []);
  const bad = loadTd({ banners: [], fetch: () => Promise.reject(new Error('断网')) });
  await bad.rosterPosts();
  assert.deepEqual(plain(bad.rosterNames()), [], '刚取失败的那一阵也不说「没取到」');
  assert.equal(loadTd({ banners: [], fetch: () => Promise.reject(new Error('不发')) }).rosterNames(), null, '从没取过才是 null');
});

test('真跑高亮层：与文件引用的底色同在一层，各标各的；正文照转义', async () => {
  const ov = mkOv('@审核 看 D:/w/a.js <b>', LEAD2, { files: ['D:/w/a.js'] });
  await ov.M.rosterPosts();
  ov.M.renderOverlay(ov.input.value, ov.team);
  assert.equal(overlayHtml(ov), POST3 + ' 看 <span class="hg-mention-hl">D:/w/a.js</span> &lt;b&gt;');
  assert.equal(marked(overlayHtml(ov)).length, 1);
  assert.equal(linked(overlayHtml(ov)).length, 1);
  ov.M.renderOverlay('', ov.team);
  assert.equal(overlayHtml(ov), '', '输入框清空：镜像层清空');
});

test('着色的接线：条件、过期响应、每次重画都带着团队位置、与文件引用是两种颜色', () => {
  const marks = cutFn(INPUT, 'function directMarks(text, team) {');
  assert.ok(marks.includes("if (!(team && team.role === 'lead') || !mayDirect(text)) return [];"), '成员 / 关了团队的会话不标');
  assert.ok(marks.includes('if (!names) {') &&
    marks.includes('if (_hgInput.value === text && rosterNames()) renderOverlay(text, team);'),
    '岗位表没取到过就去取一次；取回来名字读得到了、输入框里还是这一句才补画（两个条件各防着一圈停不下来的重画）');
  assert.ok(marks.includes('return parseDirect(text, names).targets;'), '哪些记号会被送达由 parseDirect 说了算');
  const overlay = cutFn(INPUT, 'function renderOverlay(text, team) {');
  assert.ok(overlay.includes('const marks = directMarks(text, team === undefined ? _hgTeam : team);'));
  // 记号是组件的文本节点（React 转义）：切片归 overlaySegs，组件只按它输出 span 与文本；
  // 底色的两个类名查表给（样式表里只有 .hg-mention-hl 与 .hg-mention-post）
  const OVSRC = read('web/js/harness/composer/overlay.jsx');
  assert.ok(OVSRC.includes("const SHADE = { file: 'hg-mention-hl', post: 'hg-mention-post' };"), '底色类名查表');
  assert.ok(OVSRC.includes('className={SHADE[s.k]}>{s.t}</span>'), '记号照转义');
  assert.ok(HARNESS_CSS.includes('.hg-input-overlay .hg-mention-hl {') && HARNESS_CSS.includes('.hg-input-overlay .hg-mention-post {'),
    '两个类名样式表里都有');
  assert.deepEqual(CMODEL.overlaySegs('@审核 看 <b>', [], [{ start: 0, end: 3 }]),
    [{ t: '@审核', k: 'post' }, { t: ' 看 <b>', k: '' }]);
  assert.ok(INPUT.includes('_hgTeam = team || null;'), '输入事件带来的团队位置记下来');
  const reset = cutFn(INPUT, 'function _hgMentionReset() {');
  assert.ok(reset.includes('_hgTeam = null;'), '换了会话：上个会话的团队位置不带过来（钉的是这个函数里的那一句，模块顶部的声明不算）');
  assert.ok(TD.includes('function rosterNames() {') &&
    TD.includes("if (_roster.failedAt && Date.now() - _roster.failedAt < ROSTER_RETRY) return [];\n  return null;"),
    '岗位名的同步读法：刚取失败的那一阵给空数组，没取到过才给 null');
  // 按输入框当前文本重画高亮的调用点都带着当前会话的团队位置；不带的那一处（选中文件后）用上一次输入事件带来的
  const all = MAIN + '\n' + CHAT + '\n' + INPUT;
  assert.equal((all.match(/renderOverlay\(_hgInput\.value\)/g) || []).length, 1, '不带 team 的调用多了：那里就不标了');
  assert.equal((all.match(/renderOverlay\(_hgInput\.value, /g) || []).length, 9, 'main.js 四处、chatctl.js 五处');
  assert.ok(INPUT.includes("renderOverlay(got.value);        // 选中就是点名成功：当场标出来，不等下一次击键"));
  const onInput = MAIN.slice(MAIN.indexOf("_hgInput.addEventListener('input', () => {"), MAIN.indexOf("_hgInput.addEventListener('input', () => {") + 420);
  assert.ok(onInput.indexOf('const team = teamOf(_HG.sessions, _HG.sid);\n    updateMention(team);') > 0 &&
    onInput.indexOf('updateMention(team);') < onInput.indexOf('renderOverlay(_hgInput.value, team);'), '先记住团队位置，再重画');
  // 两种颜色（用户拍板「要标记不同颜色」）：标色用强调色，文件引用用天空色；镜像层文字保持透明
  const post = HARNESS_CSS.slice(HARNESS_CSS.indexOf('.hg-input-overlay .hg-mention-post {'), HARNESS_CSS.indexOf('.hg-input-overlay .hg-mention-post {') + 300);
  const hl = HARNESS_CSS.slice(HARNESS_CSS.indexOf('.hg-input-overlay .hg-mention-hl {'), HARNESS_CSS.indexOf('.hg-input-overlay .hg-mention-hl {') + 140);
  assert.ok(post.includes('var(--accent)') && !post.includes('var(--h-sky)'), post);
  assert.ok(hl.includes('var(--h-sky)') && !hl.includes('var(--accent)'), hl);
  assert.ok(post.includes('color: transparent;'), '标的是底色：textarea 里的文字在上面照常显示');
});
