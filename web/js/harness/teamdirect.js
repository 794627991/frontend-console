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
//   · 负责人会话流里的两张卡（用户直达、成员答复的回显）归会话流那一层画（flow/teamcard.js 的视图算法、
//     flow/items.jsx 的 CardRow）；这里只留卡片上「查看完整过程」那颗按钮在消息流点击委托里的那一段。
//     这两张卡用户点名要留着（用户拍板「这个红框内的回来的通知卡我很喜欢，务必保留」）：动会话流的
//     重建、重对齐、归一之前，先保证它们还在。
//
// 本模块顶层只声明、不调用。标记段 <team-direct> 里是纯函数，tests/js/team-direct.test.mjs 切出来直接测。

// <team-direct>
// 纯函数：@ 候选、发送之后的提示、会被送达的 @ 记号的切分。不碰 DOM、不碰模块状态。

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

/** 消息流点击委托里的那一段（main.js 调）：返回 true = 这一击是回显卡上「查看完整过程」那颗按钮，处理完了。
 *  go 是切会话的函数（sessions.js 的 switchTo），由调用方给。正文长了的展开由卡片自己管，不走委托。 */
function teamRowClick(e, go) {
  const btn = e.target.closest('[data-hg-team-go]');
  if (!btn) return false;
  e.stopPropagation();
  if (btn.dataset.hgTeamGo && typeof go === 'function') go(btn.dataset.hgTeamGo);
  return true;
}

export {
  applyPostMention, atMentionable, directOutcome, mayDirect, mentionList,
  mentionPosts, parseDirect, rosterForget, rosterNames, rosterPosts, teamRowClick };
