// 提问卡的宿主：投影帧来了建卡、定稿；用户在卡上的操作落成草稿；提交；会话中断、切会话、删会话时收场。
// 状态都在界面状态仓库（base.js 的 _UI）的两个受管字段里，画它的组件（ask/card.jsx）只订阅它们、把操作经 on 交回来：
//   askCards   当前会话的卡，按来的先后排。dock 是单件，切会话整个清空——别的会话的待答卡不许悬在这个会话上
//   askDrafts  按会话分桶的草稿，切会话不清：切回来时卡由投影帧重建（同一次提问的请求号不变），半选、翻到第几题、
//              自由输入都接得上
// 卡的形状：{ reqId, seq, questions, done, submitting, leaving, answer, sent }——seq 是建卡的序号，done 答完了，submitting
// 提交在途，leaving 被收走（中断、结束），answer 是答完那一帧带的作答，sent 是本窗提交时拼的那份。
// 改一律换新的再放进仓库（core/store.js 开头说的那条）。
import { _UI } from '../base.js';
import { showBanner } from '../../core/util.js';
import { timeout } from '../../core/timers.js';
import { isNearBottom } from '../state.js';
import { toBottom } from '../scrollbtm.js';
import { EMPTY_DRAFT, buildAnswer, setExtra, togglePick, turnPage } from './model.js';

// 收起过渡的时长，与样式表里 .h-ask.hg-out 的过渡一致。不用 transitionend：标签页在后台时它不触发
const LEAVE_MS = 240;
// 每建一张卡加一：组件拿它当 key 的一部分。同一次提问的旧卡收到一半又来一张新卡时，两张的请求号相同，
// 只按请求号认的话组件实例被沿用，上一张「正在收起」的状态就带到新卡上
let _seq = 0;

const _cards = () => _UI.get().askCards;
const _cardOf = (reqId) => _cards().find((c) => c.reqId === reqId) || null;

/** 换掉一张卡；fn 交回原来的那一张就是没改。卡已经收走了（这中间切了会话）就是没改。 */
function _patchCard(reqId, fn) {
  const cur = _cards(), i = cur.findIndex((c) => c.reqId === reqId);
  if (i < 0) return false;
  const next = fn(cur[i]);
  if (next === cur[i]) return false;
  _UI.set({ askCards: cur.slice(0, i).concat([next], cur.slice(i + 1)) });
  return true;
}

export function askDraftOf(sid, reqId) {
  return ((_UI.get().askDrafts || {})[sid] || {})[reqId] || EMPTY_DRAFT;
}

function _setDraft(sid, reqId, draft) {
  const all = _UI.get().askDrafts || {};
  _UI.set({ askDrafts: Object.assign({}, all, { [sid]: Object.assign({}, all[sid], { [reqId]: draft }) }) });
}

function _dropDraft(sid, reqId) {
  const all = _UI.get().askDrafts || {}, bucket = all[sid];
  if (!bucket || !(reqId in bucket)) return;
  const next = Object.assign({}, all);
  const rest = Object.assign({}, bucket);
  delete rest[reqId];
  if (Object.keys(rest).length) next[sid] = rest; else delete next[sid];
  _UI.set({ askDrafts: next });
}

/** 收走：组件那边加类播过渡，收完从名单里摘掉、草稿一并丢；用户贴着底的话跟到底（上面那几处回底全经 scrollbtm.js）。定时器不给销毁信号——它只活
 *  LEAVE_MS，面板关了之后节点表是空的：isNearBottom() 判没有会话流（false），回底不做；摘卡与丢草稿改的是界面状态照常。
 *  摘的时候只摘已经定稿或被收走的那一张：
 *  这几百毫秒里同一次提问又来了一张新卡的话，新卡留着（草稿也留着，新卡正要用）。 */
function _leave(reqId) {
  const sid = _UI.get().sid;
  timeout(() => {
    const cur = _cards();
    const gone = (c) => c.reqId === reqId && (c.done || c.leaving);
    if (cur.some(gone)) _UI.set({ askCards: cur.filter((c) => !gone(c)) });
    if (!cur.some((c) => c.reqId === reqId && !c.done && !c.leaving)) _dropDraft(sid, reqId);
    if (isNearBottom()) toBottom(true);
  }, LEAVE_MS);
}

/** 提问来了（投影状态帧的 ask）。同一次提问的卡还在场（没答完）就不动它：重放、重订阅会把同一帧再送一遍，
 *  重建会清掉用户的半选与草稿；答完了的那张（正在收起）删掉重建。题面空的（后端没给选项）不建卡。
 *  建完回一次底（会话流还跟着底部走才滚）：面板浮在输入卡上方、不随滚动走，回底只是带出回合尾部的语境，不剥夺翻历史的自由。 */
export function askLand(it) {
  if (!it || !it.req_id) return false;
  const cur = _cards();
  if (cur.some((c) => c.reqId === it.req_id && !c.done)) return false;
  const qs = Array.isArray(it.questions) ? it.questions : [];
  const rest = cur.filter((c) => c.reqId !== it.req_id);
  if (!qs.length) {
    if (rest.length !== cur.length) _UI.set({ askCards: rest });
    return false;
  }
  _UI.set({ askCards: rest.concat([{ reqId: it.req_id, seq: ++_seq, questions: qs, done: false, submitting: false,
                                     leaving: false, answer: null, sent: null }]) });
  toBottom();
  return true;
}

/** 答完了（投影状态帧的 ask_done）：卡定稿、随即收起。已经定稿的不动（那一帧重放时还会来）。 */
export function askFinish(it) {
  const rid = it && it.req_id;
  if (!rid) return false;
  const ok = _patchCard(rid, (c) => (c.done ? c : Object.assign({}, c, { done: true, submitting: false, answer: it.answer || null })));
  if (ok) _leave(rid);
  return ok;
}

/** 没答完的卡收走（会话被中断、结束时，与点「停止」的本地收尾同一套）：提问面板不空挂。 */
export function askSweep() {
  _cards().filter((c) => !c.done && !c.leaving).forEach((c) => {
    if (_patchCard(c.reqId, (x) => Object.assign({}, x, { leaving: true }))) _leave(c.reqId);
  });
}

/** 切会话、新建会话：当前会话的卡整个收走（草稿留着，见文件头）。 */
export function askClear() {
  if (_cards().length) _UI.set({ askCards: [] });
}

/** 会话被删：它的草稿一并回收。 */
export function askDropSession(sid) {
  const all = _UI.get().askDrafts || {};
  if (!sid || !(sid in all)) return;
  const next = Object.assign({}, all);
  delete next[sid];
  _UI.set({ askDrafts: next });
}

// ---- 卡上的操作（组件经 on 交进来）：只对当前会话、在场的卡生效 ----

export function askPick(reqId, qi, label) {
  const st = _UI.get(), card = _cardOf(reqId);
  if (!card || card.done || card.leaving) return;
  const d = askDraftOf(st.sid, reqId);
  _setDraft(st.sid, reqId, togglePick(d, qi, label, !!(card.questions[qi] && card.questions[qi].multiSelect)));
}

export function askPage(reqId, delta) {
  const st = _UI.get(), card = _cardOf(reqId);
  if (!card || card.done || card.leaving) return;
  _setDraft(st.sid, reqId, turnPage(askDraftOf(st.sid, reqId), delta, card.questions.length));
}

export function askExtra(reqId, qi, text) {
  const st = _UI.get(), card = _cardOf(reqId);
  if (!card || card.done || card.leaving) return;
  _setDraft(st.sid, reqId, setExtra(askDraftOf(st.sid, reqId), qi, text));
}

/** 提交（ignore = 点的是「忽略」）：作答按草稿拼，POST 给后端唤醒阻塞中的提问；在途时按钮锁住，失败放开
 *  （提示由这里发）。答完那一帧到了才定稿（askFinish）。 */
export function askSubmit(reqId, ignore) {
  const st = _UI.get(), card = _cardOf(reqId);
  if (!card || card.done || card.leaving || card.submitting) return;
  const built = buildAnswer(card.questions, askDraftOf(st.sid, reqId), ignore);
  if (!Object.keys(built.answer).length) return;
  _patchCard(reqId, (c) => Object.assign({}, c, { submitting: true, sent: built }));
  const giveUp = () => { _patchCard(reqId, (c) => Object.assign({}, c, { submitting: false, sent: null })); };
  fetch('/api/harness/ask/answer', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({sid: st.sid, req_id: reqId, answer: built.answer})
  }).then(r => r.json()).then(j => {
    if (j.ok) return;
    giveUp();
    showBanner('提交失败：' + (j.err || ''), 3000, true);
  }).catch(giveUp);
}
