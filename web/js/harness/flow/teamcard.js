// 团队两张卡的视图（纯函数，不碰 DOM）：用户 @ 岗位的直达卡（谁收、送到没有、说了什么、带了什么）与成员答复的回显卡
// （哪个成员、答了什么、切到它的会话看全程）。它们是用户与成员之间的一问一答，不属于负责人任何一个回合：并进前面最近
// 的那个回合、按原位单独成行（见 model.js）。外观在 items.jsx 的 CardRow 与 flow.css 的 .fl-tcard。
//
// 正文太长先收着、点「展开」看全：超过这么多字、或者超过这么多行。直达卡的正文是用户自己的话，按纯文本画、不走
// Markdown（用户拍板「忽略用户消息的一切特殊字符，不做显示变化和排版」）；成员的答复是模型写的 Markdown，照会话流
// 正文那一套画——照纯文本画会把 ** 和反引号原样露出来（用户标注「没有被md渲染」）。

export const FOLD_CHARS = 200;
export const FOLD_LINES = 6;

const STATE_WORD = { sent: '已送达', queued: '排队中', bad: '没送到' };

function stateOf(r) {
  if (r && r.err) return 'bad';
  if (r && r.queued) return 'queued';
  return r && r.sent ? 'sent' : 'bad';
}

function folds(body) {
  return body.length > FOLD_CHARS || body.split('\n').length > FOLD_LINES;
}

/** 附件的一句话：「附：2 张图、a.txt」。没有附件给空串。 */
export function attachText(n, files) {
  const names = (Array.isArray(files) ? files : [])
    .map((f) => String(f || '').split(/[\\/]/).pop()).filter(Boolean);
  const parts = [];
  const k = Math.max(0, Number(n) || 0);
  if (k) parts.push(k + ' 张图');
  if (names.length) parts.push(names.join('、'));
  return parts.length ? '附：' + parts.join('、') : '';
}

/** 直达卡。各岗位的送达状态一样就合写成一句（who 是全部岗位、word 是那一个状态）；不一样逐个写进 who、没有统一的状态词。
 *  bad 是没送到的岗位与原因；fold 为真是正文要先收着。 */
export function directCard(e) {
  const to = Array.isArray(e && e.to) ? e.to : [];
  const rs = (Array.isArray(e && e.results) ? e.results : []).filter(Boolean);
  const states = rs.map(stateOf);
  const same = states.length > 0 && states.every((s) => s === states[0]);
  const body = String((e && e.text) || '');
  return {
    who: same ? to.join('、')
      : (rs.length ? rs.map((r) => r.post + '（' + STATE_WORD[stateOf(r)] + '）').join('、') : to.join('、')),
    state: same ? states[0] : '',
    word: same ? (STATE_WORD[states[0]] || '') : '',
    bad: rs.filter((r) => r.err).map((r) => ({ post: String(r.post || ''), err: String(r.err) })),
    body,
    att: attachText(e && e.nImages, e && e.files),
    fold: folds(body),
  };
}

/** 回显卡。empty 为真是这一轮没有文字答复；fold 为真是正文要先收着。 */
export function replyCard(e) {
  const body = String((e && e.text) || '');
  return { member: String((e && e.member) || '成员'), msid: String((e && e.msid) || ''), body, empty: !body.trim(), fold: folds(body) };
}
