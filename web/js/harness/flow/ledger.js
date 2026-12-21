// 会话页的派生账：帧里的行到了，会话页别处要跟着记的那几笔——动态页的「最近工具」与回合历史、待办区，
// 子智能体目录的回放档。这儿只算不写：账写在哪、写完怎么重画归会话页。
//
// 这几笔原来记在旧的渲染函数里（画一行工具卡的时候顺手记一笔），画法一换就断了：新画法不调那些函数，
// 动态页就一直空着。所以挪出来，由会话流的宿主在帧到达时调，与怎么画无关。
//
// 工具在界面上叫什么、预览取哪个字段，归会话页的工具配置表（base.js），这儿直接查那一表，不另留一份。
import { _hCfg, _hToolLabel } from '../base.js';
import { toMs } from './text.js';

const REPLAY_MAX = 50;     // 回放档留最近这么多条
const AID_IN_OUTPUT = /(?<![a-zA-Z])agentId[:"':\s]+([0-9a-zA-Z_-]{8,64})/i;
const RESUMED_IN_OUTPUT = /resumedAgentId["'\s:]+([0-9a-zA-Z_-]{8,64})/;
const WORK_KINDS = ['tool_call', 'reasoning', 'assistant_text', 'subagent'];

/** 一行刚起跑的工具调用在「最近工具」里长什么样。没有调用号的没法在收尾时对上号，不进，返回 null。
 *  预览：单行类工具（命令、读文件、搜索、抓网页）记它自己取的那个字段，其余记工具配置给的标题。带行号（rowId）：
 *  右侧面板点了这条要跳回会话流里的那一行。now 是此刻（毫秒）：活动流从这一刻给它计时。 */
export function actOf(row, now) {
  if (!row || !row.tid) return null;
  const name = String(row.tool || '');
  const cfg = _hCfg(name);
  const inp = row.input || {};
  const label = _hToolLabel(name);
  const preview = (cfg.mode === 'one-line' && cfg.get ? String(cfg.get(inp) || '')
    : (typeof cfg.title === 'function' ? cfg.title(inp) : label)) || '';
  return { tid: row.tid, rowId: row.rowId, name, label, preview, kind: cfg.kind, t0: now };
}

/** 一行工具调用收尾了，「最近工具」里记成哪一种：出错的记 error，被取消的记 stopped，其余 completed。 */
export function actState(row) {
  const st = row && row.status;
  return st === 'error' ? 'error' : (st === 'cancelled' ? 'stopped' : 'completed');
}

/** 一行工具调用进不进子智能体目录的回放档（转写里找得到派发、却没有运行档案的历史子代理，目录靠它列出、
 *  点开）：派出子代理的行与续派的行进，别的返回 null。peerDesc 给续派的条目起名字。 */
function replayOf(row, peerDesc) {
  if (!row || row.kind !== 'tool_call') return null;
  const input = row.input || {};
  const out = String(row.output || '');
  const base = { t0: 0, done: true, doneAt: toMs(row.at) || 0, replay: true };
  if ((row.tool === 'Task' || row.tool === 'Agent')
      && (input.description || input.subagent_type || input.agent_type)) {
    return Object.assign(base, {
      type: input.subagent_type || input.agent_type || 'Task',
      desc: input.description || '',
      agentId: (out.match(AID_IN_OUTPUT) || [])[1] || '',
    });
  }
  if (row.tool === 'SendMessage') {
    const aid = (out.match(RESUMED_IN_OUTPUT) || [])[1] || '';
    if (!aid) return null;
    return Object.assign(base, {
      type: 'SendMessage', agentId: aid,
      desc: peerDesc(input.to, String(input.message || '').trim().slice(0, 40)),
    });
  }
  return null;
}

/** 把一行并进回放档（原地改）。派出子代理的，同类型同描述的是同一条路——新的顶掉旧的；续派的按代理号只收一次。
 *  返回动没动。 */
export function addReplay(list, row, peerDesc) {
  const item = replayOf(row, peerDesc);
  if (!item) return false;
  if (row.tool === 'SendMessage') {
    if (list.some((x) => x.agentId === item.agentId)) return false;
  } else {
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i].type === item.type && list[i].desc === item.desc) list.splice(i, 1);
    }
  }
  list.push(item);
  if (list.length > REPLAY_MAX) list.shift();
  return true;
}

/** 最近一次任务清单那一行的行号（最后一条带有清单的 TodoWrite 行）；一条都没有返回 null。
 *  右侧面板点了待办要跳回会话流里的那一行，靠的就是它。 */
export function todoRowAt(rows) {
  let out = null;
  for (const r of rows || []) {
    if (r && r.kind === 'tool_call' && r.tool === 'TodoWrite' && r.input && Array.isArray(r.input.todos)) {
      out = r.rowId;
    }
  }
  return out;
}

/** 最近一次任务清单：最后一条 TodoWrite 带的那一份；一条都没有返回 null（待办区不画）。 */
export function todosOf(rows) {
  let out = null;
  for (const r of rows || []) {
    if (r && r.kind === 'tool_call' && r.tool === 'TodoWrite' && r.input && Array.isArray(r.input.todos)) {
      out = r.input.todos;
    }
  }
  return out;
}

/** 这个回合头之后、下一个回合头之前有没有某一类行。痕迹行（中断、切模型这些）没有回合号，按行序归给它前面
 *  的那个回合。找不到这个回合的头返回 false。 */
function inTurn(rows, turnId, hit) {
  const list = rows || [];
  let i = 0;
  while (i < list.length && !(list[i].kind === 'turn_header' && list[i].turnId === turnId)) i++;
  if (i >= list.length) return { found: false, hit: false };
  let yes = false;
  for (i++; i < list.length && list[i].kind !== 'turn_header'; i++) {
    if (hit(list[i])) yes = true;
  }
  return { found: true, hit: yes };
}

const STOP_WINDOW_MS = 15000;     // 本地停止与后端的终态对得上号的时间窗
const STOP_START_MS = 500;        // 被停的是开始得不晚于停止后这么久的那个回合

/** 回合收尾记成哪一种（回合历史的 ok / error / interrupt）、算了多长、是不是一行工作都没有的空回合。
 *  被停的认两路：回合头自己就是「被取消」，或者它后面跟着中断的痕迹——用户点停止时命令行常照常报成功，
 *  回合头已经定成成功，中断的痕迹才到。rows 是这一刻的全量行（首屏只有一窗，头不在窗里的只认得出前一路）。
 *  localStopAt 是这一刻之前用户点「停止」的时刻（毫秒，没有给 0）：点下去的那一刻本地已经记过一笔，后端的终态紧跟着到时
 *  不再记第二遍（skip）。只认停止那一刻正在跑的那个回合——它开始得不晚于停止后半秒；停止之后才开的回合在时间窗里收尾
 *  照记。头没带开始时刻的说不准，只看时间窗。 */
export function turnResult(row, rows, localStopAt) {
  const marks = inTurn(rows, row.turnId, (r) => r.kind === 'marker' && r.mkind === 'interrupted');
  const stopped = row.state === 'cancelled' || marks.hit;
  const work = inTurn(rows, row.turnId, (r) => WORK_KINDS.indexOf(r.kind) >= 0);
  const local = Number(localStopAt) || 0;
  return {
    st: stopped ? 'interrupt' : (row.state === 'error' ? 'error' : 'ok'),
    stopped,
    durMs: Number(row.activeMs) || 0,
    // 头找得到、其间一行工作都没有：空回合（找不到头的说不准，按有工作算）
    empty: work.found && !work.hit,
    skip: stopped && local > 0 && Math.abs((toMs(row.endedAt) || 0) - local) < STOP_WINDOW_MS
      && (!(toMs(row.startedAt) || 0) || toMs(row.startedAt) <= local + STOP_START_MS),
  };
}

/** 档案里已经结束的子代理，按它们在投影里的身份键列出来（{ 键: failed | stopped | done }）：行还说是运行中的
 *  照这张表停下来。files 是全部档案，keyOf 把一份档案归到它的键上。 */
export function settledOf(files, keyOf) {
  const out = {};
  for (const k in files || {}) {
    const a = files[k];
    if (!a || !a.done) continue;
    const key = keyOf(a, k);
    if (key) out[key] = a.stopped ? 'stopped' : (a.err ? 'failed' : 'done');
  }
  return out;
}
