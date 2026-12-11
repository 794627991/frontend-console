// harness teamdirect.js —— Agent Teams：用户在负责人输入框里 @ 岗位
//
// 四件事，都在负责人的会话上（用户拍板「@ 就是给该角色发消息」「负责人流里回显一行，
// 点一下切到成员页签看全程」「要知情」）：
//   · 输入框的 @ 候选里多一组「团队角色」：编队里的岗位，已就位的在前；
//   · 输入框里把会被送达的「@岗位名」记号标出颜色（用户拍板「只有满足条件的，要标记不同
//     颜色，让用户知道，我真的@成功了」）：哪些记号会被送达由 parseDirect 算，画高亮层
//     在 input-fx.js；岗位表带缓存，这里给同步读的名字（rosterNames）；
//   · 发送分流：行首「@岗位名 …」先问后端是不是直达——是就由后端直接投给成员，不经
//     负责人的模型转达；不是（第一个记号不是岗位）照常发给负责人。写法规则只有后端那
//     一份（roster.parse_direct），这里只做「以 @ 开头才问」；为了着色把那段切分照着写了
//     一份，两份由 tests/test_team_direct_parity.py 对拍；
//   · 负责人会话流里的两行：用户直达的那一行（谁收、送到没有）、成员答复的回显那一行
//     （「查看完整过程」切到成员的页签）。这两行用户点名要留着（用户拍板「这个红框内的
//     回来的通知卡我很喜欢，务必保留」）：动会话流的重建、重对齐、归一之前，先保证它们还在。
//
// 只 import core：域内模块互相 import 成网会撞上模块求值顺序，渲染要的 addRow、画正文的
// md、切会话要的函数都由调用方传进来。本模块顶层只声明、不调用。
// 标记段 <team-direct> 里是纯函数，tests/js/team-direct.test.mjs 切出来直接测。
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';

// <team-direct>
// 纯函数：@ 候选、发送之后的提示、两行的视图与 HTML。不碰 DOM、不碰模块状态。

/** 这条消息要不要先问后端「是不是 @ 岗位的直达」：去掉首尾空白后以 @ 开头才问（空白按
 *  后端的认法——JS 顺手的 \s 少认几个控制字符，拿着它们开头的句子就会漏问）。是不是岗位、
 *  后面还有没有别的岗位，由后端定——写法规则只有后端那一份。 */
function mayDirect(text) { return pyStrip(String(text || '')).charAt(0) === '@'; }

/** 输入框里的这个 @ 能不能带出岗位候选：在行首或空白后面（邮箱、文件引用里的 @ 不算）。 */
function atMentionable(before, at) {
  return at >= 0 && (at === 0 || /\s/.test(before.charAt(at - 1)));
}

/** 候选下拉里岗位和文件合成一张表：岗位一组在前、文件一组在后，上下键按这个顺序走。 */
function mentionList(m) {
  return ((m && m.posts) || []).concat((m && m.files) || []);
}

/** 岗位候选：名字里带着已打的字的；已就位的在前，其余按编队顺序（sort 是稳定的）。 */
function mentionPosts(posts, query, seated) {
  const q = String(query || '').toLowerCase();
  return (Array.isArray(posts) ? posts : [])
    .filter(p => p && p.name && (!q || String(p.name).toLowerCase().includes(q)))
    .map(p => ({ kind: 'post', name: String(p.name),
                 seated: !!(seated && seated.has(p.name)) }))
    .sort((a, b) => (b.seated ? 1 : 0) - (a.seated ? 1 : 0));
}

/** 选中一个岗位之后输入框的样子：「@已打的字」换成「@岗位名 」，记号到下一个空白为止。 */
function applyPostMention(value, at, name) {
  const rest = String(value || '').slice(at);
  const sp = rest.search(/\s/);
  const after = sp === -1 ? '' : rest.slice(sp + 1);
  const head = String(value || '').slice(0, at) + '@' + name + ' ';
  return { value: head + after, caret: head.length };
}

/** 直达送完之后要不要提示一句。全都送到的不提示（那一行上写着呢）；有人在排队、
 *  有人没送到才说。 */
function directOutcome(results) {
  const rs = (Array.isArray(results) ? results : []).filter(Boolean);
  const bad = rs.filter(r => r.err);
  if (bad.length)
    return { text: bad.map(r => '「' + r.post + '」没送到：' + r.err).join('；'), warn: true };
  if (rs.length && rs.every(r => r.queued))
    return { text: '成员在忙，这句话排进了它的队列', warn: false };
  return '';
}

const TEAM_STATE_TXT = { sent: '已送达', queued: '排队中', bad: '没送到' };
function directState(r) {
  if (r && r.err) return 'bad';
  if (r && r.queued) return 'queued';
  return r && r.sent ? 'sent' : 'bad';
}

/** 附件的一句话：「附：2 张图、a.txt」。 */
function attachText(n, files) {
  const names = (Array.isArray(files) ? files : [])
    .map(f => String(f || '').split(/[\\/]/).pop()).filter(Boolean);
  const parts = [];
  const k = Math.max(0, Number(n) || 0);
  if (k) parts.push(k + ' 张图');
  if (names.length) parts.push(names.join('、'));
  return parts.length ? '附：' + parts.join('、') : '';
}

/** 直达那一行：谁收、送到没有。各岗位状态一样就合写成一句，不一样逐个写。 */
function directView(e) {
  const to = Array.isArray(e && e.to) ? e.to : [];
  const rs = (Array.isArray(e && e.results) ? e.results : []).filter(Boolean);
  const states = rs.map(directState);
  const same = states.length > 0 && states.every(s => s === states[0]);
  return {
    to,
    state: same ? states[0] : '',
    who: same ? to.join('、')
      : (rs.length ? rs.map(r => r.post + '（' + TEAM_STATE_TXT[directState(r)] + '）').join('、')
         : to.join('、')),
    bad: rs.filter(r => r.err).map(r => ({ post: String(r.post || ''), err: String(r.err) })),
    body: String((e && e.text) || ''),
    att: attachText(e && e.nImages, e && e.files),
  };
}

/** 回显那一行：哪个成员、答了什么。 */
function replyView(e) {
  const body = String((e && e.text) || '');
  return { member: String((e && e.member) || '成员'), msid: String((e && e.msid) || ''),
           body, empty: !body.trim() };
}

const TEAM_BODY_FOLD = 200;        // 正文超过这个字数、或超过这么多行，先收着
const TEAM_BODY_LINES = 6;

/** 成员答复经 md 画出来的正文。md 抛了、或者画出一片空白，给空串——调用方照纯文本画，
 *  卡片不能因为画不出来就没了。 */
function replyMd(body, md) {
  try {
    return String(md(body) || '').trim();
  } catch (_) { return ''; }
}

/** 两行的 HTML。kind 是 direct / reply；esc、ico 由调用方给（纯函数段不 import）。md 是会话流
 *  画 Markdown 正文的那一个（ask-md 的 renderMd）：成员的答复是模型写的 Markdown，照纯文本
 *  画会把 ** 和反引号原样露出来（用户标注「没有被md渲染」）；没给、画不出来，就还按纯文本画。
 *  用户直达的那一行是用户自己的话，不走 md（用户拍板「忽略用户消息的一切特殊字符，不做
 *  显示变化和排版」）。 */
function teamRowHtml(kind, v, esc, ico, md) {
  const E = esc;
  const body = kind === 'reply' && v.empty ? '（这一轮没有文字答复）' : v.body;
  const fold = body.length > TEAM_BODY_FOLD || body.split('\n').length > TEAM_BODY_LINES;
  const rich = kind === 'reply' && !v.empty && typeof md === 'function' ? replyMd(body, md) : '';
  const state = kind === 'direct'
    ? '<span class="h-team-state ' + v.state + '">' + E(TEAM_STATE_TXT[v.state] || '') + '</span>'
    : '<span class="h-team-state reply">答复了用户</span>'
      + '<button class="h-team-go" data-hg-team-go="' + E(v.msid) + '" title="切到这个成员的会话">查看完整过程 ▸</button>';
  const bad = (v.bad || []).map(b =>
    '<div class="h-team-bad">「' + E(b.post) + '」没送到：' + E(b.err) + '</div>').join('');
  return '<div class="h-team-row h-team-' + kind + (fold ? ' longfold' : '') + '" data-hg-team="' + kind + '">'
    + '<div class="h-team-head"><span class="h-team-ico">' + ico + '</span>'
    + '<b class="h-team-who">' + (kind === 'direct' ? '→ ' : '') + E(v.who || v.member) + '</b>' + state + '</div>'
    + (body.trim() ? '<div class="h-team-body ' + (rich ? 'md' : 'plain') + '">' + (rich || E(body)) + '</div>' : '')
    + (v.att ? '<div class="h-team-att">' + E(v.att) + '</div>' : '')
    + bad
    + (fold ? '<button class="h-team-fold" data-hg-team-fold="1">展开 ▾</button>' : '')
    + '</div>';
}

// 与后端 roster.parse_direct 是同一段规则的两份实现：后端裁决，这里只管把「会被送达的
// @ 记号」在输入框里标出来。两边对不对得上由 tests/test_team_direct_parity.py 拿同一批
// 句子对拍。
// 三处认定逐条照后端写，不能用 JS 顺手的写法：
//   · 名字字符：后端是 [\w-]（Python 的 \w 认 Unicode 的字母数字）；JS 的 \w 只认 ASCII。
//     要按码点问（String.codePointAt），不能拿单个码元问——非 BMP 的字符在 JS 字符串里
//     是两个码元，半个代理对永远不是字母，后端却认它（CJK 扩展区的汉字就在这一带）：
//     记号会在前端短一截，把送不到的标成送得到
//   · 空白：Python 的 str.isspace() 比 JS 的 \s 多几个控制字符、少一个 BOM
//   · 记号怎么吃、分隔标点有哪几个、正文从哪起，都照后端
// 前端的名字字符只会比后端多认、不许少认：JS 的 \p{L} 连没分配的码点也认，那些用户打
// 不出来，多认只会漏标；少认一个就是错标。所以不许为了「对齐」去排除没分配的码点——
// 后端那边 Unicode 库一更新，同一个字符就轮到前端少认了
const NAME_CHAR = /[\p{L}\p{N}_-]/u;
const SEPARATORS = '，、；：';
const isSpace = (c) => c !== '\uFEFF' && /[\s\u001c-\u001f\u0085]/u.test(c);
const isSeparator = (c) => isSpace(c) || SEPARATORS.includes(c);
/** 后端 strip() 的等价写法：去掉首尾的空白（按后端认的空白）。 */
function pyStrip(s) {
  let a = 0, b = s.length;
  while (a < b && isSpace(s[a])) a++;
  while (b > a && isSpace(s[b - 1])) b--;
  return s.slice(a, b);
}

/** 「@岗位 正文」→ {targets: [{name, start, end}], body}。targets 是会被送达的记号在原文
 *  里的位置（含 @；重复点名的岗位各占一条，后端发的时候去重）；body 是去掉记号、分隔
 *  标点与首尾空白之后的正文。第一个记号就不是岗位 → targets 空、body 是去掉首尾空白的
 *  原文（后端照常把它发给负责人）。写法：trim 后以 @ 开头才算；一个 @ 接一个岗位名，
 *  名字到第一个不能出现在岗位名里的字符为止；紧跟名字的全角逗号 / 顿号 / 分号 / 冒号
 *  当分隔；@ 后面加空格、顿号连写的第二个名字都不算点名。 */
function parseDirect(text, names) {
  const s = String(text || '');
  const known = names instanceof Set ? names : new Set(Array.isArray(names) ? names : []);
  const out = [];
  let i = 0;
  while (i < s.length && isSpace(s[i])) i++;
  while (s[i] === '@') {
    let j = i + 1;
    while (j < s.length) {
      const c = String.fromCodePoint(s.codePointAt(j));
      if (!NAME_CHAR.test(c)) break;
      j += c.length;                     // 非 BMP 的字符占两个码元
    }
    const name = s.slice(i + 1, j);
    if (!known.has(name)) break;          // 从这个对不上的记号开始全是正文
    out.push({ name, start: i, end: j });
    i = j;
    while (i < s.length && isSeparator(s[i])) i++;
  }
  return { targets: out, body: pyStrip(s.slice(i)) };
}
// </team-direct>

// 编队的缓存：@ 候选要用的岗位表。编队全局一份、很少变，取一次用一分钟；编队弹窗保存
// 之后调 rosterForget 作废它。取不到给空表——没有候选而已，不影响发送（是不是直达由后端判）。
// 取失败之后一小阵不再重取：高亮层每敲一个字都会来问岗位名，失败要是立刻重来，
// 「请求 → 失败 → 重画 → 再请求」会一直打下去
const ROSTER_TTL = 60000;
const ROSTER_RETRY = 5000;
let _roster = { at: 0, posts: null, pending: null, failedAt: 0 };

function rosterPosts() {
  const now = Date.now();
  if (_roster.posts && now - _roster.at < ROSTER_TTL) return Promise.resolve(_roster.posts);
  if (_roster.pending) return _roster.pending;
  if (_roster.failedAt && now - _roster.failedAt < ROSTER_RETRY) return Promise.resolve([]);
  _roster.pending = fetch('/api/harness/team/roster')
    .then(r => r.json())
    .then(j => {
      const posts = (j && j.ok && Array.isArray(j.posts)) ? j.posts : [];
      _roster = { at: Date.now(), posts, pending: null, failedAt: 0 };
      return posts;
    })
    .catch(() => { _roster.pending = null; _roster.failedAt = Date.now(); return []; });
  return _roster.pending;
}

function rosterForget() { _roster = { at: 0, posts: null, pending: null, failedAt: 0 }; }

/** 岗位名的同步读法：输入框里标「会被送达的 @ 记号」要每敲一个字就算一次，等不了请求。
 *  岗位表取到过就给名字数组；刚取失败的那一阵给空数组（不标色，也不重取）；没取到过给
 *  null——调用方看到 null 再去 rosterPosts()。 */
function rosterNames() {
  if (_roster.posts) return _roster.posts.map(p => String((p && p.name) || '')).filter(Boolean);
  if (_roster.failedAt && Date.now() - _roster.failedAt < ROSTER_RETRY) return [];
  return null;
}

/** 画进负责人的消息流（根区，和用户气泡同级——它是用户自己的那一行，不折进回合里）。
 *  addRow 由调用方给（groups.js）。行上的按钮走消息流的点击委托（teamRowClick）：
 *  innerHTML 随快照恢复时直绑的 onclick 会丢。 */
function renderTeamDirect(e, addRow) {
  const d = document.createElement('div');
  d.innerHTML = teamRowHtml('direct', directView(e), esc, ICO16.send);
  if (d.firstElementChild) addRow(d.firstElementChild);
}

/** md 与 enhance 是会话流画 AI 气泡的那两个（ask-md 的 renderMd、codeBlockEnhance），由调用方
 *  给：回显卡的正文与气泡同一套画法——代码块加外壳与复制钮。 */
function renderTeamReply(e, addRow, md, enhance) {
  const d = document.createElement('div');
  d.innerHTML = teamRowHtml('reply', replyView(e), esc, ICO16.users, md);
  const row = d.firstElementChild;
  if (!row) return;
  // 增强没成只是代码块没有外壳，卡片照出
  if (typeof enhance === 'function') { try { enhance(row); } catch (_) {} }
  addRow(row);
}

/** 消息流点击委托里的那一段（main.js 调）：返回 true = 这一击是两行上的按钮，处理完了。
 *  go 是切会话的函数（sessions.js 的 switchTo），由调用方给。 */
function teamRowClick(e, go) {
  const btn = e.target.closest('[data-hg-team-go],[data-hg-team-fold]');
  if (!btn) return false;
  e.stopPropagation();
  if (btn.hasAttribute('data-hg-team-fold')) {
    const row = btn.closest('.h-team-row');
    if (row) {
      row.classList.toggle('open');
      btn.innerHTML = row.classList.contains('open') ? '收起 ▴' : '展开 ▾';
    }
    return true;
  }
  if (!btn.dataset.hgTeamGo) return true;
  if (typeof go !== 'function') return true;
  go(btn.dataset.hgTeamGo);
  return true;
}

export {
  applyPostMention, atMentionable, attachText, directOutcome, directView, mayDirect, mentionList,
  mentionPosts, parseDirect, renderTeamDirect, renderTeamReply, replyView, rosterForget, rosterNames,
  rosterPosts, teamRowClick, teamRowHtml };
