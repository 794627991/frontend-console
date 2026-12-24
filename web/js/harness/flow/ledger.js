// 会话页的派生账：帧里的行到了，会话页别处要跟着记的那一笔——子智能体的回放档。这儿只算不写：账写在哪、
// 写完怎么重画归会话页。
//
// 这一笔原来记在旧的渲染函数里（画一行工具卡的时候顺手记一笔），画法一换就断了。所以挪出来，由会话流的宿主在
// 帧到达时调，与怎么画无关。
import { toMs } from './text.js';

const REPLAY_MAX = 50;     // 回放档留最近这么多条
const AID_IN_OUTPUT = /(?<![a-zA-Z])agentId[:"':\s]+([0-9a-zA-Z_-]{8,64})/i;
const RESUMED_IN_OUTPUT = /resumedAgentId["'\s:]+([0-9a-zA-Z_-]{8,64})/;

/** 一行工具调用进不进子智能体的回放档（转写里找得到派发、却没有运行档案的历史子代理，任务管理面板的
 *  「子智能体」分栏靠它列出、点开）：派出子代理的行与续派的行进，别的返回 null。peerDesc 给续派的条目起名字。 */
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
