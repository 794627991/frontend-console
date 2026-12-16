// 提问卡的视图模型（纯函数）：模型问用户要选择（mcp__harness__ask_user）时画的那张卡，草稿怎么变、什么时候算答满、
// 提交给后端的作答怎么拼、答完之后怎么回显。画它的组件在 card.jsx，存草稿与提交在 host.js。
// 草稿的形状：{ sel: { 题号: [选中的选项文字] }, page: 翻到第几题, extra: { 题号: 自由输入 } }——改一律换新的，不就地改。

/** 没有草稿时各处共用的那一份（受控输入读它；给新的对象 React 会当成变了）。 */
export const EMPTY_DRAFT = Object.freeze({ sel: Object.freeze({}), page: 0, extra: Object.freeze({}) });

const qKey = (q, qi) => (q && q.question) || ('问题' + (qi + 1));
const optLabel = (o) => (typeof o === 'string' ? o : (o && o.label) || '');
const optDesc = (o) => (typeof o === 'string' ? '' : (o && o.description) || '');
const trimmed = (draft, qi) => String(((draft && draft.extra) || {})[qi] || '').trim();

/** 点了一个选项：多选的切换那一条，单选的换成这一条。 */
export function togglePick(draft, qi, label, multi) {
  const sel = Object.assign({}, (draft && draft.sel) || {});
  if (!multi) {
    sel[qi] = [label];
  } else {
    const cur = ((sel[qi] || []).slice());
    const at = cur.indexOf(label);
    if (at >= 0) cur.splice(at, 1); else cur.push(label);
    sel[qi] = cur;
  }
  return Object.assign({}, draft || EMPTY_DRAFT, { sel });
}

/** 翻题：delta 是 −1 / 1，夹在第一题到最后一题之间。 */
export function turnPage(draft, delta, pages) {
  const p0 = (draft && draft.page) || 0;
  return Object.assign({}, draft || EMPTY_DRAFT, { page: Math.max(0, Math.min(pages - 1, p0 + (delta || 0))) });
}

/** 某一题的自由输入改了。 */
export function setExtra(draft, qi, text) {
  const extra = Object.assign({}, (draft && draft.extra) || {});
  extra[qi] = text;
  return Object.assign({}, draft || EMPTY_DRAFT, { extra });
}

/** 答了几题：选了选项，或者自由输入有内容，都算答了这一题（用户定调「选项不够时要能自己打字」）。 */
export function answeredCount(questions, draft) {
  let ok = 0;
  questions.forEach((_q, qi) => {
    if ((((draft && draft.sel) || {})[qi] || []).length || trimmed(draft, qi)) ok++;
  });
  return ok;
}

/** 每题都答了才能提交。 */
export function askReady(questions, draft) {
  return answeredCount(questions, draft) >= questions.length;
}

/** 脚上的那句话：多题没答满时报进度（别的题在后面翻页里，不报看不出还差几题）；答满或者只有一题，回到引导语。 */
export function hintText(questions, draft) {
  const need = questions.length, ok = answeredCount(questions, draft);
  return need > 1 && ok < need ? '已答 ' + ok + '/' + need + ' 题' : '点击选择，可自由输入';
}

/** 拼提交给后端的作答。题面的 question 是键（后端原样交给阻塞中的提问）；选中的选项文字用「, 」连起来，
 *  自由输入接在后面写成「补充：…」；哪题都没答的那题不出现在作答里。忽略（用户令，对齐 ZCode）：每题都写
 *  「（用户已忽略此提问）」，后端原样回传给提问的那一方，协议不变。extras 是自由输入的存档（定稿回显用）。 */
export function buildAnswer(questions, draft, ignore) {
  const answer = {}, extras = {};
  questions.forEach((q, qi) => {
    const key = qKey(q, qi);
    if (ignore) { answer[key] = '（用户已忽略此提问）'; return; }
    const chosen = (((draft && draft.sel) || {})[qi] || []).slice();
    const extra = trimmed(draft, qi);
    if (!chosen.length && !extra) return;
    if (extra) extras[qi] = extra;
    answer[key] = chosen.concat(extra ? ['补充：' + extra] : []).join(', ');
  });
  return { answer, extras, ign: !!ignore };
}

/** 定稿之后每题回显什么（哪些选项亮着、自由输入写了什么）。作答以答完那一帧带的为准——这份可能是别的窗口答的
 *  （本窗没作答，卡却要在场收起）；帧里没带就退回本窗提交时拼的那一份。选项按「, 」拆开去认：作答串里对得上选项
 *  文字的是选中的，剩下的「补充：…」那一段是自由输入。忽略的那张什么都不亮。 */
export function doneView(questions, card) {
  const frame = card.answer || {};
  const sent = (card.sent && card.sent.answer) || {};
  const ans = Object.keys(frame).length ? frame : sent;
  const extras = (card.sent && card.sent.extras) || {};
  return questions.map((q, qi) => {
    const raw = String(ans[qKey(q, qi)] || '');
    const parts = raw ? raw.split(', ') : [];
    const labels = (q.options || []).map(optLabel);
    const chosen = parts.filter((p) => labels.indexOf(p) >= 0);
    let extra = extras[qi] || '';
    if (!extra) {
      const m = raw.match(/(?:^|, )补充：(.*)$/);
      if (m) extra = m[1];
    }
    return { chosen, extra };
  });
}

/** 选项上的两个字：写出来的和说明。 */
export function optionTexts(o) { return { label: optLabel(o), desc: optDesc(o) }; }
