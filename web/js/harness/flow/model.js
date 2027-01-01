// 会话流的展示模型：投影行 → 回合单元。纯函数，不碰 DOM、不读全局。
//
// 回合是行上的标签：turn_header 给出边界、来源、状态与工时，其余行按 turnId 归进各自的回合。这里只做
// 装配，不补任何投影没写的事实——头说这个回合是什么状态它就是什么状态；被叫醒的回合没有用户气泡，
// 是因为它本来就没有 user_input 行。快照从回合中间截断时那个回合没有头：进行中与否看会话状态，别的
// 字段留空。
//
// 回合号是空的行：分割线只画三种（用户拍板「分割只有，上下文压缩，或者手动中断」，另加模型切换）。它们说的
// 都是行序上前面那一段的事，一律并进前面最近的那个回合（用户定调「中断/退出散行全部整合进回合」）：中断是
// 回合尾上的痕迹；模型切换与压缩续接按原位单独成行、不随过程折叠，把前后的过程切成
// 两段——回合跑到一半压缩续接是常态，不并进的话同一个回合会被分割线隔成前后两段，画出来行序就乱了，正在跑
// 的那一段也不在最后。快照从这样的行开头（手里还没有回合可并）才自成一截散段。其余标记行
// （警示、原始提示、进程退出）不画。后台任务完成的通知不画成行：它叫醒的那个回合另起一个标题头，标题
// 就是它（用户拍板「后台任务完成后，另起一个标题头，然后AI接着这个标题头进行会话」）。
// 投影里别的种类（通知行之类）一律不进展示模型：通道是冗余的，画面上只认会话流自己画的那几种行。
//
// 退役了的旧团队机制留下的回合整回合不出现——头不画、空回合骨架也不画条目（用户裁定「旧团队形态全退役不留」：
// 旧数据不动，只滤显示）。它是团队通知叫醒的那种回合，在库里有两种形状：回合头的来源写着 team_notice；或者在
// 基座的库与转写里和真人消息同形状、认得出它的只有正文（见 isTeamNote）。判定只在本模块这一处，别的层不做。
//
// 压缩续接的总结不是回合：上下文压缩之后客户端往会话里注入一条很长的消息（以固定的一句英文开头），它在
// 投影里自带一个回合号、下面只有头和这一条消息——那时前面的回合还没跑完，用户后来说的话、AI 后面的输出
// 都还在原来的回合号下。照回合画，一个长回合中间就夹着一个只有气泡的空回合，气泡里还是一大段系统文字；
// 所以并进前面那个回合、画成一条「上下文压缩」的分割线，原文不上画面。
//
// 结论之前的条目归进过程段：连续的思考与归了类的工具（查阅、执行命令、改文件）是一段，一段一个折叠头
// （照 ZCode 的归组：思考与工具同为一组的成员，夹在执行之间的思考折叠进去）；段里只有一条的不套头、直接画
// 这一条——单独的思考不折叠（用户拍板「单独的思考不折叠，但是执行+思考+执行，思考是折叠进去的」）。
// 子代理、待办、没归到这三类里的工具和正文单独成行、不折叠，并把前后的过程切成两段（用户令「zcode的
// 子代理是单独出来的」「zcode的代办是独立的一个」；正文是 AI 说给人听的实际输出，用户拍板「这是实际输出，
// 不应该被折叠」——不折进过程段；回合做完后随「已工作」收起是外面那一层，见下）。每次写待办各是一行、
// 各在它被写下的位置、显示那一次的清单，一个回合里写几次就有几行
// （用户拍板「待办是随时可以出现在消息流中更新的」）。做完了、没出事的回合，最后一条正文是结论，与前后的
// 正文一样各成一行；还在跑、出了事或被停的回合没有结论，已有的正文照原位各成一行。进行中续话的气泡留在原位，
// 它是前后两段过程的界。
// 过程段无论进行中还是做完了都收成一行（照 ZCode，用户拍板「无论是正在进行态，还是定格态，都是一样」
// 「点开正在思考，才是展开状态」）：进行中的那一行头上写它此刻在干什么——正在思考、正在执行——并跟着变
// （用户拍板「正在运行态，是能动态看到正在运行的状态的」）；做完了写这一段的汇总。
//
// 过程段的外面、回合整体还有一层「已工作」：最后一条正文之前的一切——过程段、单独成行的子代理与待办、中间说
// 过的话——都在它里面。回合在跑的时候它不收、也没有头，过程全部摊开给人看；回合一结束自动收成一行「已工作 N」，
// 留在外面的只有结论（用户拍板「zcode在AI回复最后一个消息时，会将中间所有执行过程全部收起，只保留已工作和最后
// 的结论」）。出了事（失败、被停）与没有结论的回合不收：过程摊开给人看。用户在回合里续的话不收，
// 留在原位，它可能把「已工作」隔成几段——几段同开同合。

import { isWokenTurn, turnSourceText } from '../turnsource.js';
import { wroteRow } from './cardrefs.js';
import { isAgentTool, isQuietTool, isTodoTool, summaryCategory } from './toolmeta.js';
import { oneLine, toMs } from './text.js';

// 画成分割线的标记，就这三种
const isDivider = (row) => row.kind === 'marker'
  && (row.mkind === 'renew' || row.mkind === 'interrupted' || row.mkind === 'model_switched');
const isTaskNote = (row) => row.kind === 'marker' && row.mkind === 'sysnote' && row.skind === 'task-notification';
// 会话流画的行就这几种：投影里别的种类（通知行之类）不进展示模型。加一种新行要在这里登记，否则它连回合都归不进
const DRAWN_KINDS = new Set(['turn_header', 'user_input', 'assistant_text', 'reasoning', 'tool_call', 'subagent', 'steer_input', 'marker']);
/** 压缩续接的总结消息的开头（与后端回放认的是同一句）。 */
const CONTINUED = /^This session is being continued from a previous conversation/i;
/** 回合头的来源：这一回合是旧团队机制的团队通知叫醒的。 */
const TEAM_NOTICE = 'team_notice';
// 团队通知当用户消息发进来时的前缀（精确到那个空格），与当年后端拼的是同一个
const TEAM_NOTE = '[团队] ';
// 几条通知并成一条时，开头那一行说明更早的省略过
const TEAM_NOTE_OMITTED = '（更早的团队动态已省略）';
// 当年后端拼团队通知用的句式，就这三族：成员改了任务（新建 / 认领 / 完成 / 重新打开 / 删除 / 改、放回待认领、
// 审核结论）、成员汇报、成员对用户答复的回显（后面跟着固定的一句说明）。冒号前的名字与任务号不限字，只设上限
const TEAM_NOTE_SHAPE = [
  /^[^\n：:]{1,40}(?:新建了|认领了|完成了|重新打开了|删除了|改了)任务\s*[^\s：:]{1,24}(?:\s*的依赖)?\s*[：:]/,
  /^[^\n：:]{1,40}(?:把任务\s*[^\s：:]{1,24}\s*放回了待认领|对[^\n：:]{1,40}的审核结论)\s*[：:]/,
  /^[^\n：:]{1,40}\s汇报\s[^\n：:]{1,60}[：:]/,
  /^「[^」\n]{1,40}」答复了用户：[\s\S]{0,400}（这是回显给你知情的/,
];
/** 这一条用户消息是不是旧团队机制的团队通知：前缀对、后面是上面那几句之一才算。用户手打的前缀、后面不是这几句
 *  的照常显示（用户裁定「真人消息以『[团队] 』开头但不像机器模板的照常显示」）。 */
function isTeamNote(text) {
  const t = String(text || '');
  if (!t.startsWith(TEAM_NOTE)) return false;
  const body = t.slice(TEAM_NOTE.length);
  return body.split('\n')[0].trim() === TEAM_NOTE_OMITTED || TEAM_NOTE_SHAPE.some((re) => re.test(body));
}
export function isContinued(row) {
  return row.kind === 'user_input' && CONTINUED.test(String(row.text || '').trim());
}

/** 回合号里哪些是压缩续接的总结：头之后恰好一条消息、就是那一段总结（见文件头）。只有头、还没消息的
 *  回合不算——那是刚起跑。 */
function continuedTurns(rows) {
  const pure = new Map();          // 回合号 → 'head'（到此刻只有头）/ true（头之后来了那一段总结）/ false（不是）
  for (const row of rows || []) {
    const tid = row.turnId || '';
    if (!tid || pure.get(tid) === false) continue;
    if (row.kind === 'turn_header') { if (!pure.has(tid)) pure.set(tid, 'head'); continue; }
    pure.set(tid, pure.get(tid) === 'head' && isContinued(row));
  }
  return new Set([...pure].filter(([, v]) => v === true).map(([tid]) => tid));
}

/** 回合的状态：头在就以头为准；没有头（快照截断）时只有「会话正忙且当前回合就是它」能说明它在跑。 */
export function turnState(header, turnId, state) {
  if (header) return header.state || 'success';
  if (state && state.busy && state.curTurn === turnId) return 'running';
  return '';
}

function newUnit(turnId) {
  return { key: turnId, loose: false, turnId, rows: [], header: null, origin: 'userInput',
    woken: false, state: '', running: false, abnormal: false, stopped: false,
    startedAt: 0, endedAt: 0, activeMs: 0, user: null, note: '', items: [], tail: [],
    hasText: false, said: false, final: null, histCount: 0, cards: false };
}

/** 这一行此刻算不算还在跑：工具与子代理看自己的状态，思考看它是不是进行中回合里这个过程的最后一行
 *  （逐字流出要好几拍，那几拍里它都是这一段的最后一条）。 */
function rowRunning(row, unit, isLast) {
  if (row.kind === 'tool_call') return row.status === 'running' || row.status === 'streaming_input';
  if (row.kind === 'subagent') return row.status === 'running';
  if (row.kind === 'reasoning') return unit.running && isLast;
  return false;
}

// 这一行单独成行、不进过程段吗：子代理、待办、没归到三类里的工具都是。它们还把前后的过程切成两段。
// 待办显式点名：它单独成行是产品行为，不靠配置表恰好没把它归到某一类里
function standsAlone(row) {
  if (row.kind === 'subagent') return true;
  if (row.kind !== 'tool_call') return false;
  return isAgentTool(row.tool) || isTodoTool(row.tool) || !summaryCategory(row.tool, row.input);
}

// 一条工具行成了什么条目：子代理与待办自成一类，其余是工具行。子代理行按调用号并进对应的工具行
function toolItem(row, subs) {
  const key = 'r' + row.rowId;
  if (isAgentTool(row.tool)) return { type: 'agent', key, row, sub: subs.get(row.tid) || null };
  if (isTodoTool(row.tool)) return { type: 'todo', key, row };
  return { type: 'tool', key, row, sub: subs.get(row.tid) || null };
}

// 过程段里的行细分成条目：思考、工具行、标记各一项；连续的查阅类工具压成一个统计组（展开才见各行）。
// 出过错的工具行不进组——失败必须留在面上，不能藏进折叠里。正文、子代理与待办不在这里（切段时各自
// 单独成行了）
function buildWork(seg, unit, subs, nextAt, now) {
  const rows = seg.rows;
  const items = [];
  let group = null;
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    const isLast = i === rows.length - 1;
    seg.running = seg.running || rowRunning(row, unit, isLast);
    if (row.kind === 'tool_call') {
      const item = toolItem(row, subs);
      if (isQuietTool(row.tool, row.input) && row.status !== 'error') {
        if (!group) {
          group = { type: 'group', key: 'g' + row.rowId, rows: [] };
          items.push(group);
        }
        group.rows.push(item);
      } else {
        group = null;
        items.push(item);
      }
      continue;
    }
    group = null;
    if (row.kind === 'reasoning') items.push(thinkItem(row, unit, nextAt, now));
    else if (row.kind !== 'subagent') {
      items.push({ type: 'mark', key: 'r' + row.rowId, row });
    }
  }
  // 只有一条不成组：压成「查阅 1 命令」反而要多点一下才看得见是哪条
  seg.items = items.flatMap((it) => (it.type === 'group' && it.rows.length < 2 ? it.rows : it));
}

// 思考行成了什么条目：逐字流出中是行上带的记号。进行中回合末尾的思考多半是「想完了、下一条还没到」，不算
function thinkItem(row, unit, nextAt, now) {
  return { type: 'think', key: 'r' + row.rowId, row, streaming: row.streaming === true,
    // 持续了多久：行上记着的（实时看到的起止）优先，没有再按回合里下一条行什么时候到的估
    ms: (Number(row.durMs) || 0) || thinkMs([row], 0, unit, nextAt.get(row.rowId), now) };
}

// 思考持续了多久：到过程区里的下一行为止，它是这个过程区的最后一行就到回合里的下一条行为止。这是
// 「后面那条行什么时候到的」估出来的，不是记下来的时长——隔得太久（后面那条行属于很久以后的一批）
// 就不报，宁可只写「思考」。
const THINK_MS_CAP = 10 * 60 * 1000;

function thinkMs(rows, i, unit, afterSeg, now) {
  const at = toMs(rows[i].at);
  if (!at) return 0;
  let end = 0;
  for (let j = i + 1; j < rows.length; j++) {
    end = toMs(rows[j].at);
    if (end) break;
  }
  if (!end) end = afterSeg || (unit.running ? now : unit.endedAt);
  const ms = end - at;
  return (ms > 0 && ms <= THINK_MS_CAP) ? ms : 0;
}

// 回合里的子代理行：调用号对得上一条工具行的那些已经并进工具行（merged），不再单独成项
function subagentsByTid(rows) {
  const byTid = new Map();
  const tools = new Set();
  for (const row of rows) {
    if (row.kind === 'tool_call' && row.tid) tools.add(row.tid);
  }
  const merged = new Set();
  for (const row of rows) {
    if (row.kind !== 'subagent' || !row.tid) continue;
    if (!tools.has(row.tid)) continue;
    merged.add(row);
    // 同一个调用号的子代理行留最后一个：它可能是后来补绑了代理号或终态的那一份
    if (!byTid.has(row.tid) || row.status !== 'running') byTid.set(row.tid, row);
  }
  return { get: (tid) => byTid.get(tid), merged };
}

/** 每条行之后回合里的下一条行什么时候到的（思考时长要用到它）。 */
function nextAtByRow(rows) {
  const out = new Map();
  let next = 0;
  for (let i = rows.length - 1; i >= 0; i--) {
    const row = rows[i];
    if (row.kind === 'turn_header') continue;
    out.set(row.rowId, next);
    next = toMs(row.at) || next;
  }
  return out;
}

// 做完了、没出事的回合才有结论：它的最后一条正文
function hasFinal(unit) {
  return !unit.running && !unit.abnormal && unit.hasText;
}

// 过程归进过程段，单独成行的那些（正文、子代理、待办、没归类的工具）把段切开；结论前后一视同仁——结论之后
// 还有过程是有的（回合头不在手里的截断回合、迟来的行），那一段照同样规则切，单独成行的才不会被折进段里；
// 回合做完前后同一段的归法也一样，不会在结论落定那一刻重排。过程里一条过程行都没有（纯说话的回合）时正文
// 直接平铺——否则回合一做完、结论落定，正文要从过程区里挪出来，闪一下
function fold(flow, unit, subs, nextAt, now) {
  if (!flow.some((it) => it.type === 'work')) return flow.slice();
  const out = [];
  let seg = null;
  for (const it of flow) {
    if (it.type === 'user' || it.solo) {
      seg = null;
      out.push(it);
      continue;
    }
    if (it.type === 'text') {
      // 正文是 AI 说给人听的话：单独成行、不折叠，前后的过程各成一段
      seg = null;
      out.push(it);
      continue;
    }
    for (const row of it.rows) {
      if (row.kind === 'subagent' && subs.merged.has(row)) continue;      // 并进了它那一行工具条目，不单独画
      if (standsAlone(row)) {
        seg = null;
        out.push(row.kind === 'tool_call' ? toolItem(row, subs) : { type: 'agent', key: 'r' + row.rowId, row, sub: null });
        continue;
      }
      if (!seg) {
        seg = { type: 'work', key: 'w' + row.rowId, rows: [], items: [], running: false };
        out.push(seg);
      }
      seg.rows.push(row);
    }
  }
  // 段里只有一条的不套汇总头，照 ZCode 直接画这一条：单独的思考不折叠；单独的一条工具也不必多点一下才看得见
  return out.map((it) => {
    if (it.type !== 'work' || it.rows.length !== 1) return it;
    const row = it.rows[0];
    if (row.kind === 'reasoning') return thinkItem(row, unit, nextAt, now);
    return row.kind === 'tool_call' ? toolItem(row, subs) : { type: 'mark', key: 'r' + row.rowId, row };
  });
}

function assemble(unit, state, now) {
  const rows = unit.rows;
  const subs = subagentsByTid(rows);
  const nextAt = nextAtByRow(rows);
  for (const row of rows) {
    if (row.kind === 'turn_header') unit.header = row;
  }
  unit.state = turnState(unit.header, unit.turnId, state);
  unit.running = unit.state === 'running';
  unit.origin = unit.header ? (unit.header.origin || 'userInput') : 'userInput';
  unit.woken = isWokenTurn(unit.origin);
  unit.startedAt = unit.header ? toMs(unit.header.startedAt) : 0;
  unit.endedAt = unit.header ? toMs(unit.header.endedAt) : 0;
  unit.activeMs = unit.header ? (Number(unit.header.activeMs) || 0) : 0;
  const flow = [];
  let seenUser = false;
  // 中断先记着：后面还有原位行（切模型等）就留在原位，否则留到回合尾（收着过程也要看得出停在那儿）
  const pending = [];
  for (const row of rows) {
    const k = row.kind;
    if (k === 'turn_header') continue;
    if (k === 'user_input') {
      // 压缩续接的总结并进来的是消息行：画成一条分割线，原文不上画面
      if (isContinued(row)) {
        flow.push({ type: 'mark', key: 'r' + row.rowId, row: { rowId: row.rowId, at: row.at, kind: 'marker', mkind: 'renew', text: '' }, solo: true });
        continue;
      }
      // 回合里的第一条用户消息是回合的开口；之后再有（进行中续话）按原位画成气泡
      if (!seenUser) { unit.user = row; seenUser = true; } else flow.push({ type: 'user', key: 'r' + row.rowId, row });
      continue;
    }
    // 回合中的插话：留在它发出的位置上单独成行（不进过程折叠）——位置本身就说明「回合内此刻插入」，
    // 它不是新回合的开口，也不是回合边界的分割线
    if (k === 'steer_input') {
      flow.push({ type: 'steer', key: 'r' + row.rowId, row, solo: true });
      continue;
    }
    if (k === 'assistant_text') {
      // 逐字流出中的记号跟着行走：结论位置上的正文（纯说话的回合、做完的回合）同样看它
      flow.push({ type: 'text', key: 'r' + row.rowId, row, streaming: row.streaming === true });
      unit.hasText = true;
      continue;
    }
    // 压缩续接、模型切换按原位单独成行，不随过程折叠，把前后的过程切成两段（模型切换不进
    // 过程区、也不随「已工作」收起，常显在外层——用户拍板「切模型必须要在外面的」）
    if (row.kind === 'marker' && (row.mkind === 'renew' || row.mkind === 'model_switched')) {
      // 先中断后切模型（停止之后紧接着切模型）：中断痕迹留在原位，不挪到回合尾盖在切模型行下面
      while (pending.length) {
        const r = pending.shift();
        flow.push({ type: 'mark', key: 'r' + r.rowId, row: r, solo: true });
      }
      flow.push({ type: 'mark', key: 'r' + row.rowId, row, solo: true });
      continue;
    }
    // 中断留到回合尾（收着过程也要看得出这一回合停在那儿）
    if (row.kind === 'marker' && row.mkind === 'interrupted') { pending.push(row); continue; }
    if (row.kind === 'marker') continue;
    let seg = flow.length ? flow[flow.length - 1] : null;
    if (!seg || seg.type !== 'work') {
      seg = { type: 'work', key: 'w' + row.rowId, rows: [], items: [], running: false };
      flow.push(seg);
    }
    seg.rows.push(row);
  }
  for (const r of pending) unit.tail.push(r);
  // 出错的回合在尾巴上留一条痕迹写明原因：原因在回合头上，不留痕的话这一轮看着只是没了下文（基座随后打出来的
  // 原始输出没有回合号，不画）。行号借用回合头的——痕迹就贴着这一回合，导轨点过来落在它上面。有原因才留：子代理
  // 窗格的头行不带原因文本，那里已经有「执行失败」的状态词，不再多一行只有兜底文案的
  if (unit.state === 'error' && unit.header && unit.header.err) {
    unit.tail.push({ rowId: unit.header.rowId, at: unit.endedAt, kind: 'marker', mkind: 'error', text: unit.header.err });
  }
  unit.stopped = unit.state === 'cancelled' || rows.some((r) => r.kind === 'marker' && r.mkind === 'interrupted');
  unit.abnormal = unit.state === 'error' || unit.stopped || unit.tail.length > 0;
  unit.items = fold(flow, unit, subs, nextAt, now);
  const segs = unit.items.filter((it) => it.type === 'work');
  for (let i = 0; i < segs.length; i++) {
    const it = segs[i];
    buildWork(it, unit, subs, nextAt, now);
    // 默认开合照 ZCode：过程无论进行中还是做完了都收成一行（用户拍板「无论是正在进行态，还是定格态，
    // 都是一样」），进行中的那一行头上写它此刻在干什么；失败的回合过程摊开给人看；做完了、没出事也没有
    // 任何正文的回合也摊开——收起之后这个回合就什么都看不到了。被停的回合不摊开（用户拍板「停止时，会话
    // 的全部执行过程都展开了，不要展开」）：停在那儿写在过程段头的状态词里，中断的痕迹留在回合尾
    it.open = unit.state === 'error' || (!unit.stopped && !unit.running && !unit.hasText);
    // 回合停在这一段上（它是最后一段）：头的文字里说明
    it.tail = i === segs.length - 1;
  }
  for (const it of unit.items) {
    if (it.type === 'agent' || it.type === 'tool' || it.type === 'todo') it.running = rowRunning(it.row, unit, true);
  }
  // 回合里 AI 有没有任何输出：正文、思考、工具都算。运行指示的占位文案只在一个字都还没有时轮换，有了
  // 任何一样就写「工作中」
  unit.said = unit.hasText || unit.items.some((it) => it.type !== 'user');
  markHistory(unit);
}

// 回合的「已工作」里装什么（见文件头）：最后一条正文之前的一切，用户续的话除外；一条正文都还没有
// 的时候是全部（照 ZCode）。压缩的分割线也收在里面（用户拍板「收拢，展开时才看得见」）。记号按位置打、不看回合
// 在不在跑——这一层从回合一开始就在，条目一出来就归进去，回合一结束只是收拢，不用挪窝
// 模型切换常显在外层（用户拍板「切模型必须要在外面的」）；中断留到回合尾（收着过程也要看得出停在那儿）
const staysOut = (it) => it.type === 'mark' && it.row
  && (it.row.mkind === 'model_switched' || it.row.mkind === 'interrupted');
// 这个回合有没有「本回合改过」的证据：回合头的变更集里有路径（后端从 CLI 结果里记下的 turn_header.changedFiles），
// 或者行里有写成功的写文件类工具行（判据见 cardrefs.wroteRow，只认成功终态的写调用）。
function changedInTurn(unit) {
  const rec = (unit.header && unit.header.changedFiles) || [];
  if (Array.isArray(rec) && rec.some((p) => typeof p === 'string' && p.trim())) return true;
  return unit.rows.some(wroteRow);
}
function markHistory(unit) {
  const items = unit.items;
  let last = -1;
  for (let i = items.length - 1; i >= 0; i--) {
    if (items[i].type === 'text') { last = i; break; }
  }
  // 结论：做完了、没出事的回合的最后一条正文，带操作栏的就是它。还在跑、出了事或被停的回合没有结论——
  // 它们的正文照原位各成一行，不带操作栏
  unit.final = last >= 0 && hasFinal(unit) ? items[last] : null;
  // 附件卡片挂在每回合最后一条正文下（用户拍板「每个回合的最后一个 assistant text row 都能出卡片」）：
  // 回合终态（正常完成或被停；出错不出）时的那一条标上 cards——出什么卡由 cards.jsx 按正文现算
  for (let i = 0; i < items.length; i++) {
    if (items[i].type === 'text') delete items[i].cards;
  }
  if (last >= 0 && !unit.running && unit.state !== 'error') items[last].cards = true;
  // 一条正文都没有的回合（只干活没说话）没有正文行可挂：到了同样的终态、并且有「本回合改过」的证据时，卡片挂在回合
  // 自己的末尾（用户拍板「只要本轮会话改过，是主要成果物的，都要做成附件」）。有证据才置——只读文件、只跑命令的
  // 回合不留挂点；出什么卡照旧由 cards.jsx 现算，算不出卡时这个挂点什么都不画
  unit.cards = last < 0 && !unit.running && unit.state !== 'error' && changedInTurn(unit);
  unit.histCount = 0;
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    it.hist = (last < 0 || i < last) && it.type !== 'user' && !staysOut(it);
    if (it.hist) unit.histCount++;
  }
}

/** 展示模型的记忆：视图持有一份，交给 buildUnits。 */
export function newMemo() {
  return { turns: new Map() };
}

const sameRows = (a, b) => {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
};

/** 行序上相邻的两行是不是一道缺口的两侧（仓库登记的还没取回来的那一段历史）。 */
function hasGap(gaps, after, before) {
  for (let i = 0; i < gaps.length; i++) if (gaps[i].after === after && gaps[i].before === before) return true;
  return false;
}

/** 投影行 → 展示单元（回合与散段，按行序）。同一份行与状态永远给出同一份结果。
 *
 *  memo 给了就按回合记着上一次装配好的单元，这一帧没点名的定格回合直接复用、不重新装配。每一帧都要重算
 *  一遍展示模型，而动的只有一两处——会话越长，这一遍越贵。复用是稳的：在跑的、出过事的回合和 stale 里
 *  的回合每一遍都重新装配（运行指示、思考的计时跟着时间走；点名到的回合它的行可能就地改过）；剩下的是
 *  做完、没出事、这一帧没有它的行的回合，它们的行还是上次那批对象，会话的忙闲也没变。这一遍没出现的回合
 *  不再记着。记的键是单元的键：被缺口切开的回合两截各有各的键，互不冒领。
 *  stale：这一帧点名的回合（视图按增量算的），给了就一律重新装配
 *  gaps：还没取回来的历史（[{ after, before }]，仓库直达取页时留下的）。行序上相邻的两行正好是一道缺口的两侧时
 *  在这里插一个缺口单元、并封段：后面的行重新起单元——同一个回合被缺口切开的两截各是各的单元，不悄悄并成
 *  一个（并成一个就是静默丢内容）；新起的单元与前面某单元同回合号时键加后缀。不给与原来完全一样 */
export function buildUnits(rows, state, now, memo, stale, gaps) {
  const st = state || {};
  const t0 = typeof now === 'number' ? now : 0;
  const byTurnOf = () => new Map();
  let byTurn = byTurnOf();
  let used = new Set();      // 这一遍里已经用过的单元键（跨缺口累积：被切开的后半截靠它拿到不同的键）
  let prev = 0;              // 行序上的上一行（不画的也算）
  const units = [];
  let loose = null;
  let last = null;        // 行序上最近的一个回合：没有回合号的标记行并进它
  let note = '';          // 后台任务完成的通知：它叫醒的那个回合还没到，标题先拿着
  const cont = continuedTurns(rows);
  // 撤掉的回合：已成的组从行序里摘掉，后面再来的同回合行一律不收。它拿着的后台任务通知退回去，等真正的新回合
  // 来挂；行序上「最近的回合」重新找——没有回合号的标记行要并进它
  const retired = new Set();
  const dropTurn = (unit, tid) => {
    retired.add(tid);
    if (!unit) return;
    units.splice(units.indexOf(unit), 1);
    if (unit.note) note = unit.note;
    last = null;
    for (let j = units.length - 1; j >= 0 && !last; j--) if (!units[j].loose) last = units[j];
  };
  for (const row of rows || []) {
    if (gaps && gaps.length && prev && hasGap(gaps, prev, row.rowId)) {
      units.push({ key: 'gap:' + row.rowId, gap: true, loose: true, turnId: '', rows: [],
        after: prev, before: row.rowId });
      byTurn = byTurnOf();
      last = null;
      loose = null;
    }
    prev = row.rowId;
    if (!DRAWN_KINDS.has(row.kind)) continue;
    const tid = row.turnId || '';
    if (tid && cont.has(tid)) {
      // 压缩续接的总结不是回合：头不画，那条消息并进前面正在进行的那个回合
      if (last && row.kind === 'user_input') { last.rows.push(row); loose = null; }
      continue;
    }
    if (!tid) {
      if (row.kind === 'marker') {
        if (isTaskNote(row)) { note = row.text || ''; continue; }
        if (!isDivider(row)) continue;
        if (last) {
          last.rows.push(row);
          loose = null;
          continue;
        }
      }
      if (!loose) {
        loose = { key: '@' + row.rowId, loose: true, rows: [] };
        units.push(loose);
      }
      loose.rows.push(row);
      continue;
    }
    let unit = byTurn.get(tid);
    if (retired.has(tid)) continue;
    if (row.kind === 'turn_header' && row.origin === TEAM_NOTICE) { dropTurn(unit, tid); continue; }
    if (row.kind === 'user_input' && isTeamNote(row.text)) {
      // 开口就是团队通知的回合是通知叫醒的那一个：整回合撤。跑着的回合里夹进来的一条只不画这一条——
      // 那个回合是用户自己的话开的，不能连它一起撤
      if (!unit || !unit.rows.some((r) => r.kind === 'user_input')) { dropTurn(unit, tid); continue; }
      continue;
    }
    const fresh = !unit;
    if (fresh) {
      unit = newUnit(tid);
      if (used.has(unit.key)) unit.key = tid + '@' + row.rowId;   // 被缺口切开的后半截：键与前半截分开
      used.add(unit.key);
      byTurn.set(tid, unit);
      units.push(unit);
    }
    // 通知只喂给新起的回合（被叫醒的那一个）：夹在还没跑完的回合中间时（busy 期 CLI
    // 排队注入是常态）不消费——挂给旧回合它 origin 不是唤醒来源、标题头显示不出来，
    // note 就白白丢了，等真正的新回合来再挂（用户实锤「分割头光秃秃没有任务名」）
    if (note && fresh) { unit.note = note; note = ''; }
    unit.rows.push(row);
    last = unit;
    loose = null;
  }
  if (!memo) {
    for (const unit of units) if (!unit.loose) assemble(unit, st, t0);
    return units;
  }
  // 没有回合头的回合在不在跑看会话忙闲，所以忙闲进了记的键；now 只用在在跑的回合上，而它们不复用
  const busy = st.busy ? 1 : 0;
  const cur = st.curTurn || '';
  const seen = new Set();                 // 这一遍出现的回合：没出现的（被挤出窗口、换了会话）不再记着
  for (let i = 0; i < units.length; i++) {
    const unit = units[i];
    if (unit.loose) continue;
    seen.add(unit.key);
    const prev = memo.turns.get(unit.key);
    if (prev && !prev.unit.running && !prev.unit.abnormal && !(stale && stale.has(unit.key))
        && prev.busy === busy && prev.cur === cur && prev.note === unit.note
        && sameRows(prev.rows, unit.rows)) {
      units[i] = prev.unit;
      continue;
    }
    assemble(unit, st, t0);
    memo.turns.set(unit.key, { rows: unit.rows, busy, cur, note: unit.note, unit });
  }
  memo.turns.forEach((entry, key) => { if (!seen.has(key)) memo.turns.delete(key); });
  return units;
}

/** 通知里 <tag> 的内容：完整开闭标签对才认，HTML 实体还原（照宿主的读法，&amp; 最后还原防二次解转义）。 */
function tagText(t, tag) {
  const m = t.match(new RegExp('<' + tag + '>([\\s\\S]*?)</' + tag + '>', 'i'));
  if (!m) return '';
  return m[1].trim().replace(/&quot;/g, '"').replace(/&apos;/g, "'")
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
}

// 后台任务通知的状态三态（照宿主的归一）：被停一族算「被终止」，failed/lost 算「失败」，其余一律完成
const BG_STOPPED = ['stopped', 'cancelled', 'canceled', 'interrupted', 'killed'];
const BG_FAILED = ['failed', 'lost', 'error'];

/** 后台任务通知 → 标题文案（用户拍板「zcode的后台任务完成分割都是有任务名的」）。CLI 通知形态：
 *  …<status>killed</status><summary>Background command "任务名" was stopped after reaching its
 *  background time limit</summary>…——任务名取 summary 引号里的（没有引号壳的子代理通知用全文），
 *  被终止的带上原因（达到后台时限 / 系统内存吃紧），不区分状态一律写「完成」是撒谎（用户实锤
 *  「后台任务被回收了，没完成」的分割也写着完成）。摘要都没有时回空串，调用方走兜底文案。 */
export function bgNoteTitle(text) {
  const t = String(text || '');
  const st = tagText(t, 'status').toLowerCase();
  let s = tagText(t, 'summary');
  if (!s) s = tagText(t, 'result') || tagText(t, 'error');
  const m = s.match(/"([^"]{1,120})"/);
  const name = m ? m[1] : oneLine(s, 60);
  let word = '';
  let why = '';
  if (BG_STOPPED.includes(st)) {
    word = '后台任务被终止';
    if (/time limit/i.test(s)) why = '达到后台时限';
    else if (/low on memory/i.test(s)) why = '系统内存吃紧';
  } else if (BG_FAILED.includes(st)) {
    word = '后台任务失败';
  } else {
    word = '后台任务完成';
  }
  return word + (name ? ' · ' + name : '') + (why ? '（' + why + '）' : '');
}

/** 被叫醒的回合的标题头写什么（用户拍板「后台任务完成后，另起一个标题头，然后AI接着这个标题头进行
 *  会话」）：按通知的状态与任务名写（见 bgNoteTitle）；note 没挂上时（极少见：用户消息恰好插在
 *  通知与唤醒回合之间）写中性的「后台任务结束」——不知道是完成还是被杀，不写完成那个词。
 *  自动续接的回合写明来源。 */
export function srcText(unit) {
  if (unit.origin === 'backgroundResult') return (unit.note && bgNoteTitle(unit.note)) || '后台任务结束';
  return turnSourceText(unit.origin);
}
