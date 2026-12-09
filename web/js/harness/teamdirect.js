// harness teamdirect.js —— Agent Teams：用户在负责人输入框里 @ 岗位
//
// 三件事，都在负责人的会话上（用户拍板「@ 就是给该角色发消息」「负责人流里回显一行，
// 点一下切到成员页签看全程」「要知情」）：
//   · 输入框的 @ 候选里多一组「团队角色」：编队里的岗位，已就位的在前；
//   · 发送分流：行首「@岗位名 …」先问后端是不是直达——是就由后端直接投给成员，不经
//     负责人的模型转达；不是（第一个记号不是岗位）照常发给负责人。写法规则只有后端那
//     一份（roster.parse_direct），这里只做「以 @ 开头才问」和候选提示；
//   · 负责人会话流里的两行：用户直达的那一行（谁收、送到没有）、成员答复的回显那一行
//     （「查看完整过程」切到成员的页签）。
//
// 只 import core：域内模块互相 import 成网会撞上模块求值顺序，渲染要的 addRow、切会话
// 要的函数都由调用方传进来。本模块顶层只声明、不调用。
// 标记段 <team-direct> 里是纯函数，tests/js/team-direct.test.mjs 切出来直接测。
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';

// <team-direct>
// 纯函数：@ 候选、发送之后的提示、两行的视图与 HTML。不碰 DOM、不碰模块状态。

/** 这条消息要不要先问后端「是不是 @ 岗位的直达」：以 @ 开头才问。是不是岗位、后面
 *  还有没有别的岗位，由后端定——写法规则只有后端那一份。 */
function mayDirect(text) { return /^\s*@/.test(String(text || '')); }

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

/** 两行的 HTML。kind 是 direct / reply；esc 由调用方给（纯函数段不 import）。 */
function teamRowHtml(kind, v, esc, ico) {
  const E = esc;
  const body = kind === 'reply' && v.empty ? '（这一轮没有文字答复）' : v.body;
  const fold = body.length > TEAM_BODY_FOLD || body.split('\n').length > TEAM_BODY_LINES;
  const state = kind === 'direct'
    ? '<span class="h-team-state ' + v.state + '">' + E(TEAM_STATE_TXT[v.state] || '') + '</span>'
    : '<span class="h-team-state reply">答复了用户</span>'
      + '<button class="h-team-go" data-hg-team-go="' + E(v.msid) + '" title="切到这个成员的会话">查看完整过程 ▸</button>';
  const bad = (v.bad || []).map(b =>
    '<div class="h-team-bad">「' + E(b.post) + '」没送到：' + E(b.err) + '</div>').join('');
  return '<div class="h-team-row h-team-' + kind + (fold ? ' longfold' : '') + '" data-hg-team="' + kind + '">'
    + '<div class="h-team-head"><span class="h-team-ico">' + ico + '</span>'
    + '<b class="h-team-who">' + (kind === 'direct' ? '→ ' : '') + E(v.who || v.member) + '</b>' + state + '</div>'
    + (body.trim() ? '<div class="h-team-body">' + E(body) + '</div>' : '')
    + (v.att ? '<div class="h-team-att">' + E(v.att) + '</div>' : '')
    + bad
    + (fold ? '<button class="h-team-fold" data-hg-team-fold="1">展开 ▾</button>' : '')
    + '</div>';
}
// </team-direct>

// 编队的缓存：@ 候选要用的岗位表。编队全局一份、很少变，取一次用一分钟；编队弹窗保存
// 之后调 rosterForget 作废它。取不到给空表——没有候选而已，不影响发送（是不是直达由后端判）
const ROSTER_TTL = 60000;
let _roster = { at: 0, posts: null, pending: null };

function rosterPosts() {
  const now = Date.now();
  if (_roster.posts && now - _roster.at < ROSTER_TTL) return Promise.resolve(_roster.posts);
  if (_roster.pending) return _roster.pending;
  _roster.pending = fetch('/api/harness/team/roster')
    .then(r => r.json())
    .then(j => {
      const posts = (j && j.ok && Array.isArray(j.posts)) ? j.posts : [];
      _roster = { at: Date.now(), posts, pending: null };
      return posts;
    })
    .catch(() => { _roster.pending = null; return []; });
  return _roster.pending;
}

function rosterForget() { _roster = { at: 0, posts: null, pending: null }; }

/** 画进负责人的消息流（根区，和用户气泡同级——它是用户自己的那一行，不折进回合里）。
 *  addRow 由调用方给（groups.js）。行上的按钮走消息流的点击委托（teamRowClick）：
 *  innerHTML 随快照恢复时直绑的 onclick 会丢。 */
function renderTeamDirect(e, addRow) {
  const d = document.createElement('div');
  d.innerHTML = teamRowHtml('direct', directView(e), esc, ICO16.send);
  if (d.firstElementChild) addRow(d.firstElementChild);
}

function renderTeamReply(e, addRow) {
  const d = document.createElement('div');
  d.innerHTML = teamRowHtml('reply', replyView(e), esc, ICO16.users);
  if (d.firstElementChild) addRow(d.firstElementChild);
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
  mentionPosts, renderTeamDirect, renderTeamReply, replyView, rosterForget, rosterPosts,
  teamRowClick, teamRowHtml };
