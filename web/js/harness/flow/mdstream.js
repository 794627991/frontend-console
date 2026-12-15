// 流出中的正文按块稳定：每拍只解析「上一个稳定点之后」的那一段。末尾那个顶层块还在长、是活动的，每拍重画；它前面的块
// 并进稳定部分，画上去就不再动——一次并进来一个块时它就是一个容器，一拍里跨过几个块时这几个相邻的块合成一个容器（正文
// 越长，每拍要做的越不该跟着变多）。定稿之后整段重渲一次，与定格态
// 完全一样。不引新库：解析与渲染用页面那一份 Markdown 实例，由调用方给（ask-md.js 的 mdBlockStarts、items.jsx）。
// 纯函数，不碰界面。
//
// 什么时候切是稳的：只有当末尾那个块的后头又起了新的顶层块，才把它前面的切走——那一行到了一半也不会并回去（并进前一个块
// 的续行：惰性续行、表格的分隔行、空行后缩进的续段，都还是同一个块，不会被数成新块）。长在活动块里的引用定义供不到前面
// 已经稳定的块，那一处要等定稿整段重渲才成链接。

/** 顶层块各从第几行开始（行号相对被解析的那段文本，从 0 数）。解析器给的令牌是排平的：缩进层级 0 的才是顶层块（列表项、
 *  项里的段落、行内的都在更深层）；成对的只有开头那个带起止行，自闭合的（围栏代码、缩进代码块、分隔线）自己带；没有起止行
 *  的不算（闭标签、引用定义之类不占块的）。 */
export function blockStarts(tokens) {
  const out = [];
  for (const t of tokens) {
    if (t.level !== 0 || !t.map) continue;
    out.push(t.map[0]);
  }
  return out;
}

/** 第 n 行（从 0 数）在字符串里的起点；越界给字符串的长度。 */
export function offsetOfLine(s, n) {
  let i = 0;
  for (let k = 0; k < n; k++) {
    const j = s.indexOf('\n', i);
    if (j < 0) return s.length;
    i = j + 1;
  }
  return i;
}

/** 建一个逐拍的推进器。parse(text) 给 text 里顶层块各从第几行开始；render(text) 把一段 Markdown 渲染成 HTML。
 *  step(text) 给这一拍的全文，回 { done, live }：done 是到这一拍为止稳定下来的块 [{ key, html }]——没有新稳定的块时就是
 *  上一次那个数组（块对象也不换，画上去的不重画）；live 是还在长的那一块此刻的 HTML（没有可见的内容是空串）。
 *  行尾先归一成 \n：块起点按行号在文本里找，Markdown 实例也是按 \n 数行的。
 *  文本换了一份（不是原先那一份往后长——重连之后的快照、同一行换了别的内容）就从头来，稳定部分作废。
 *
 *  这套推进靠「同一份文本单调向前」成立：每拍给的全文，后面只往后添，已经给过的部分一个字不改（流出中的正文就是
 *  这样）。认得出「换了一份」的只有「全文不再以 head 开头」这一种——前面被改过、却恰好还以 head 开头的认不出来，
 *  稳定部分里留的就是旧文字，所以别拿同一个推进器去比两份不同的文本。done 只往后追加、不动已经交出去的块对象
 *  （React 可能正拿着它渲染）；last 以全文为键，同一拍里被问好几次、文本不同就各回各的。 */
export function createStreamMd(parse, render) {
  let cut = 0;                  // 稳定部分到全文第几个字符
  let head = '';                // 稳定部分的原文：之后每拍先核对全文还以它开头，不是就作废
  let done = [];                // 稳定下来的块
  let last = null;              // 上一次问的文本与回的结果（同一拍会被问好几回）
  const step = (raw) => {
    const text = String(raw || '');
    const src = text.indexOf('\r') < 0 ? text : text.replace(/\r\n?/g, '\n');
    if (last && last[0] === src) return last[1];
    if (done.length && !src.startsWith(head)) { cut = 0; head = ''; done = []; }
    const tail = src.slice(cut);
    const starts = parse(tail);
    if (starts.length >= 2) {
      const at = offsetOfLine(tail, starts[starts.length - 1]);
      const html = render(tail.slice(0, at));
      cut += at;
      head = src.slice(0, cut);
      done = done.concat([{ key: done.length, html }]);
    }
    const rest = src.slice(cut);
    const out = { done, live: rest.trim() ? render(rest) : '' };
    last = [src, out];
    return out;
  };
  return step;
}
