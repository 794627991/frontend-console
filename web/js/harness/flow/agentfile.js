// 子代理的档案：主窗收到帧的时候，把这个子代理的起跑与终态落进档案。纯数据——档案表、键桥、画界面的入口都由调用方
// 交进来（env），这一层不读全局、不碰界面。
//
// 档案是胶囊（运行中有几个子代理）、目录、窗格 tab 上的运行点、点开窗格这几条链共同的来源。帧到了不落档，派出去的
// 子代理在胶囊和 tab 上永远是「运行中」或者干脆不出现。
//
// 只能落定、不能翻案：主投影里子代理那一行可能还是运行中（完成通知的镜像丢了），而档案已经被更早的帧或子窗格落成了
// 已结束——这时任何重连快照、整行更新都不许把「已结束」翻回「运行中」。所以起跑的那一支不写 done / doneAt。
import { toMs } from './text.js';

const AID = /^[0-9a-zA-Z_-]{8,64}$/;      // 真身的代理号长这样；别的不认（包装的调用号、解析不出来的）
const TO = /^[0-9a-zA-Z_-]{4,128}$/;       // 续派的收件方：比真身的宽（包装过的也认），再短的不当代理号
const RESULT_MAX = 400;                    // 结论摘要留在档案里的字数
const HEAD_MAX = 60;                       // 档案上名字的长度上限

/** 会话页交进来的入口一共这些。真实页面交的是 panel.js 的 agentHost()，单测里的替身是各用例自己写的——两边
 *  对不对得上得有人比：少一个，真实页面一帧就抛（终态那一支头一句就要此刻的时刻），而单测照样全绿。 */
export const AGENT_ENV = ['file', 'resolve', 'byAid', 'bridge', 'bindRow', 'open', 'tabDone', 'chain', 'userQueue', 'now'];

/** env 是调用方交进来的：
 *   file(tid)        取这个调用号的档案，没有就建一个空的
 *   resolve(key)     按任意键找档案（调用号、代理号、桥过的都行），没有返回 null
 *   byAid(aid)       按代理号找档案，没有返回 null
 *   bridge(tid, aid) 记下调用号 ↔ 代理号
 *   bindRow(tid)     把代理号写回主窗里它的那一行（没有这一行就什么都不做）
 *   open(tid)        这个子代理的窗格该开就开（幂等）
 *   tabDone(f, err)  它的 tab 不再是运行中
 *   chain(aid, tid)  这条链的档案：按代理号找，找不到按档案里记着的调用号找（续派的包装号每轮都是新的）
 *   userQueue(aid, text)  主代理发给它的消息进它的窗格
 *   now()            此刻（毫秒） */

/** 增量帧里哪些是子代理的终态：[{ tid, aid, err, stopped, summary }]。 */
export function finalAgents(deltas) {
  const out = [];
  for (const d of deltas || []) {
    const row = (d.op === 'row.upserted' || d.op === 'row.appended') && d.row;
    if (!row || row.kind !== 'subagent' || !row.tid) continue;
    if (!row.status || row.status === 'running') continue;
    out.push({
      tid: row.tid,
      aid: String(row.childTopic || '').replace(/^sub:/, ''),
      err: row.status === 'failed',
      stopped: !!row.stopped || row.status === 'cancelled',
      summary: String(row.summary || ''),
    });
  }
  return out;
}

/** 子代理起跑（主投影里它的那一行是运行中）：建档、补字段、记键桥。返回档案动没动——动了要重画胶囊与侧栏。 */
export function fileRunning(row, env) {
  const tid = row && row.tid;
  if (!tid) return false;
  const aid = String(row.childTopic || '').replace(/^sub:/, '');
  const a = env.file(tid);
  a.type = row.agentType || a.type || 'Task';
  if (row.summary) a.desc = row.summary;
  // 行上的时刻可能是毫秒数也可能是时间串：读不出来的话起跑时刻只能是此刻
  a.t0 = a.t0 || toMs(row.at) || env.now();
  if (aid && AID.test(aid)) {
    a.taskId = aid;
    env.bridge(tid, aid);
    env.bindRow(tid);
    // 代理号到手就开实况窗格：派出去之后窗格自己亮起来，不等用户点胶囊
    env.open(tid);
  }
  return true;
}

/** 子代理终态：档案落定。返回这一回有没有落定（档案早就落定了、或者找不到也建不出档案的，返回 false）。档案早就
 *  落定了的（注册表先说的），这一回只把它的 tab 停下——那一回落定的是注册表，没有人停它。 */
export function closeAgent(f, env) {
  let a = env.resolve(f.tid);
  if (!a && f.aid) a = env.byAid(f.aid);
  // 完成得太快，运行中的帧没来得及建档：终态帧带着代理号，就地建一份
  const born = !a && !!f.aid;
  if (born) a = env.file(f.tid);
  if (!a) return false;
  if (a.done) { env.tabDone(f, !!a.err); return false; }
  a.done = true;
  a.doneAt = env.now();
  a.err = !!f.err;
  // 停止是一等事实（用户主动停的）：失联只留给「联系不上」那种
  a.stopped = !!f.stopped;
  a.interrupted = !!f.stopped;
  a.result = f.summary.trim().slice(0, RESULT_MAX);
  if (AID.test(f.aid)) {
    a.taskId = a.taskId || f.aid;
    env.bridge(f.tid, f.aid);
    env.bindRow(f.tid);
  } else if (born) {
    // 建了档却拿不到真身（带来的不是合法的代理号）：标成没解析出来，点开的时候走解析漏斗去找
    a.unresolved = true;
  }
  env.tabDone(f, a.err);
  return true;
}

/** 主代理给一个子代理续派（工具行是 SendMessage，收件方是它的代理号）。这是明确的新一轮，所以档案要复活——
 *  与起跑那一支「只能落定」正相反：有原档的并入原档（一链一档），没有的建一份协作档；包装的调用号记进键桥，
 *  消息交给它的窗格。收件方不是代理号的（短于 4 位、空）不算续派，返回 false。 */
export function resumeAgent(row, env) {
  const input = (row && row.input) || {};
  const tid = String(row.tid || '');
  const to = String(input.to || '');
  if (!tid || !TO.test(to)) return false;
  const message = String(input.message || '');
  // （用户定调「就应该是原封不动的子代理名」）：续派不改名，消息的首行只在原档无名时兜底
  const head = message.trim().split('\n')[0].replace(/\s+/g, ' ').slice(0, HEAD_MAX);
  const now = env.now();
  let a = env.chain(to, tid);
  if (a) {
    a.rounds = (a.rounds || 1) + 1;
    a.done = false; a.doneAt = 0; a.err = false;
    a.interrupted = false; a.lost = false; a.deadEvi = false;
    // 本轮发出的时刻：注册表随后报的终态如果早于它，拿到的是上一轮的，不得据此落定
    a.sendAt = now;
    if (!a.desc && head) a.desc = head;
    a.tids = a.tids || [];
    if (a.tids.indexOf(tid) < 0) a.tids.push(tid);
  } else {
    a = env.file(tid);
    a.type = 'SendMessage'; a.desc = head; a.t0 = now;
    a.done = false; a.doneAt = 0; a.collab = true; a.bg = true; a.taskId = to;
  }
  env.bridge(tid, to);
  env.userQueue(to, message);
  return true;
}
