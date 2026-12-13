// 子代理那一份投影翻成会话流的行形态：纯函数，不碰界面、不读全局。
//
// 子代理的投影与主会话的不同构：行上没有回合号（都是同一个）、没有回合头，状态只有 done / final / err，最终的结论不
// 进行流（只在 state.final 里，正文行还截到两千字）。旧画法靠「见到一条派发消息就另起一轮」和单独一块结论区自己拼出来；
// 这里把它翻成主投影的形态——每条派发消息开一个回合、回合开头补一条头、结论补成最后一条正文——展示模型与组件原样可用，
// 子窗格与会话流是同一套东西。
//
// 主窗还会告知「主代理给这个子代理发了一条消息」（派发时那一段话、续派）：子代理的转写里那一条要等它真的收到才写得出来，
// 窗格不能等——告知一到就合成一条派发消息排在最后、自己开一轮；投影里对应的那一条到了，合成的那条撤掉换成它。
// 消息本身记在主窗宿主的账上（notelog.js），视图重建时账上还没销的会再交一遍；这里只是它在这个视图里的那一份。
//
// 投影里只有最新那一份结论：续派一开始，上一轮的结论文本就被服务端清掉了。这一层把每一轮定稿时见到的结论记下来，
// 续派之后给那一轮补回去——没见过的（窗格是在续派之后才打开的）投影里确实没有，也就没有。
//
// 翻出来的行是投影里那一行的整行浅拷贝（字段都在译文自己身上），只改回合号（和剥掉包装的派发消息正文）。不拿投影行
// 当原型：那样的对象每行各不相同，读它的字段全走慢路径——超大会话（一万行）里每来一条增量，算展示单元贵八倍。
// 代价是投影行上就地追加的流式字段（逐字流出，对象不换）译文不会自己跟上：每趟翻的时候对没换对象的对一遍、变了就补；
// 只有逐字追加的那一帧仓库不重算，由它先调 sync。
// 同一行永远翻成同一个对象：展示模型靠行对象的引用认「这一帧没点名的回合」，每趟都换新对象的话记忆全失效、每帧都
// 全量重算。
//
// 这一层还管子窗格的几件小事（都是纯逻辑，界面由宿主与组件做）：行到达时主窗里这个子代理那一行写的实况、投影零行时
// 窗格里那句注记、连接不动了什么时候重对齐。
import { isContinued } from './model.js';
import { oneLine, toMs } from './text.js';
import { toolBrief } from './toolmeta.js';

const HEAD_OFF = 0.5;        // 合成的回合头排在回合第一行之前：行号取它减这么多
const FINAL_OFF = 0.25;      // 合成的结论行排在回合最后一行之后。与下一回合的头（它的首行减半个）错开
const TEXT_CAP = 2000;       // 子代理的正文行最多留这么多字：顶到这个长度的正文是结论被截断的那一截
const FOLD_PAD = 64;         // 缓存比行数多出这么多才清一趟没再见到的
const NOTE_OFF = 1.25;        // 来向消息合成的那一行排在末行之后这么远：上一轮的结论行在末行之后四分之一行，它那一轮的头在它
                             // 自己前面半行——三个行号错得开
const NOTE_HEAD = 60;         // 来向消息与投影里的派发消息对号：一边的开头这么多个字是另一边开头的开头，就算同一条
// 流式追加就地改的是行上这几个字段（与 v4proto.js 的流式路径是同一份，测试对拍）
export const STREAM_FIELDS = ['text', 'inputText', 'summary'];

export const NOTIFY_GRACE_MS = 2500;    // 主窗说这个子代理结束了之后，再等这么久让子投影自己的尾段到
export const WATCH_SILENT_MS = 15000;    // 运行中这么久没有新行，才去看连接还活着没有
export const WATCH_DEAD_MS = 12000;      // 这么久连心跳都没到，算连接死了
export const WATCH_EMPTY_MS = 20000;     // 空着的窗格这么久还是零行，重拿一份权威快照

// 续派消息在子代理的转写里带着 CLI 的包装（「The coordinator sent a message while you were working:」）：
// 窗格里只给人看原文
const COORD = /^The coordinator sent a message while you were working:\s*/;

const normWs = (s) => String(s || '').replace(/\s+/g, ' ').trim();

/** 两条来向消息是不是同一条（见 NOTE_HEAD）。空的不算。 */
function sameHead(a, b) {
  const ha = normWs(a).slice(0, NOTE_HEAD), hb = normWs(b).slice(0, NOTE_HEAD);
  return !!ha && !!hb && (ha.startsWith(hb) || hb.startsWith(ha));
}

/** 这一行是不是一个回合的开头：一条派发消息（或续派消息）。压缩续接的总结也是 user 消息，但它并进它所在的回合。 */
export function isOpening(row) {
  return row.kind === 'user_input' && !isContinued(row);
}

/** 派发消息在窗格里显示的正文。 */
function shownText(row) {
  return row.kind === 'user_input' ? String(row.text || '').replace(COORD, '') : undefined;
}

// 译文跟上投影行上就地追加的流式字段。只改值、不换对象：视图里正在流出的那几行读的就是这个对象
function syncStream(e) {
  const row = e.src;
  for (let i = 0; i < STREAM_FIELDS.length; i++) {
    const f = STREAM_FIELDS[i];
    if (e[f] === row[f]) continue;
    e[f] = row[f];
    const text = shownText(row);
    e.out[f] = f === 'text' && text !== undefined ? text : row[f];
  }
}

function shape(row, turn) {
  const out = Object.assign({}, row);
  out.turnId = turn;
  const text = shownText(row);
  if (text !== undefined) out.text = text;
  return out;
}

// 结论补成最后一轮的最后一条正文。正文已经就是它的不补；正文顶到上限、又是结论的开头，说明它是结论被截断的那一截
// ——那一条不画，只画结论。没有结论可补返回 null。finals 记着上一趟交出去的那一行：内容没变就还是同一个对象
function finalRow(finals, rd, final, done) {
  if (!done || !final) return null;
  const a = rd.text ? normWs(rd.text.text) : '';
  const b = normWs(final);
  if (a === b) return null;
  const drop = !!(a && b.startsWith(a) && String(rd.text.text || '').length >= TEXT_CAP);
  const base = rd.rows.length ? rd.rows[rd.rows.length - 1].rowId : 1;
  const at = Math.max(rd.last, rd.first);
  const key = base + '|' + at + '|' + final;
  let f = finals.get(rd.turn);
  if (!f || f.key !== key) {
    f = { key, row: { rowId: base + FINAL_OFF, turnId: rd.turn, kind: 'assistant_text', at, text: final, model: rd.model } };
    finals.set(rd.turn, f);
  }
  return { row: f.row, drop };
}

// 来向消息合成的那一行：排在投影末行之后（行号见 NOTE_OFF）。末行号、文本、时刻、排第几条，有一样变了才是新的一行
function noteRow(lastRowId, n, i, turn) {
  const key = [lastRowId, n.text, n.at, i].join('|');
  if (!n.row || n.key !== key) {
    n.key = key;
    n.row = { rowId: lastRowId + NOTE_OFF + i, turnId: turn, kind: 'user_input', at: n.at, text: n.text };
  }
  return n.row;
}

// 一轮前面的那一条头。heads 记着上一趟交出去的头：内容没变就还是同一个对象
function headRow(heads, rd, isLast, done, st) {
  const first = rd.rows.length ? rd.rows[0].rowId : 0;
  const running = isLast && !done;
  const at = rd.first || (rd.rows[0] ? toMs(rd.rows[0].at) : 0);
  // 中间几轮各自什么时候结束的，子投影没有记：按这一轮末行的时刻算；最后一轮有定稿时刻
  const endAt = (isLast && done) ? Math.max(toMs(st._doneAt), rd.last) : rd.last;
  const key = [first, at, endAt, rd.model, running, !!rd.err, !!rd.stopped].join('|');
  let h = heads.get(rd.turn);
  if (!h || h.key !== key) {
    h = { key, row: {
      rowId: first - HEAD_OFF, turnId: rd.turn, kind: 'turn_header', at,
      // 被叫停的那一轮头是已停止（与主投影同一个词），不算出错、也不算做完
      state: running ? 'running' : (rd.stopped ? 'cancelled' : (rd.err ? 'error' : 'success')),
      origin: 'userInput', startedAt: at, endedAt: running ? 0 : endAt,
      activeMs: running ? 0 : Math.max(0, endAt - at), model: rd.model,
    } };
    heads.set(rd.turn, h);
  }
  return h.row;
}

// 翻好的各轮 → 交出去的那一份：每轮前面一头，做完了的结论补成末行，清单是各轮的派发消息。o 是这一趟定下来的东西：
// done / err / stopped / final 终态，st 子投影的状态，kept / finals / heads 跨趟记着的，note 窗格里的注记
function render(rounds, o) {
  const lastR = rounds[rounds.length - 1];
  const want = lastR ? finalRow(o.finals, lastR, o.final, o.done) : null;
  const rows = [];
  const turns = [];
  for (let i = 0; i < rounds.length; i++) {
    const rd = rounds[i];
    const isLast = i === rounds.length - 1;
    // 最后一轮的结论照投影此刻的状态；前面的轮只有记着的才补得回来
    const fin = isLast ? want : (o.kept.has(rd.turn) ? finalRow(o.finals, rd, o.kept.get(rd.turn), true) : null);
    rows.push(headRow(o.heads, rd, isLast, o.done, o.st));
    for (const row of rd.rows) {
      if (fin && fin.drop && rd.text && row === rd.text) continue;       // 结论被截断的那一截：画结论，不画它
      rows.push(row);
    }
    if (fin) rows.push(fin.row);
    if (rd.rows.length && isOpening(rd.rows[0])) {
      turns.push({ t: rd.turn, f: rd.rows[0].rowId, u: rd.rows[0].rowId, x: oneLine(rd.rows[0].text, 160) });
    }
  }
  return {
    rows,
    turns,
    // 不给「当前回合号」：那只有没有头的回合用得上（见 model.js 的 turnState），这里每个回合都有头；给了的话每开
    // 一轮它就变，展示模型记的键跟着变，一轮新开口全部回合重算
    state: Object.assign({}, o.st, { busy: !o.done, done: o.done, err: o.err, stopped: o.stopped, final: o.final,
      model: lastR ? lastR.model : '', note: o.note }),
  };
}

/** 建一个。同一个子窗格一份，跟着视图走（视图关了就丢——所以来向消息的账不记在这儿，见文件头）。
 *  opt.onTaken(text)：一条来向消息被投影里对应的那一行换掉时调一次，记账的那一头据此销账。 */
export function createSubShape(opt) {
  const onTaken = (opt && opt.onTaken) || null;
  const cache = new Map();       // 行号 → { src 投影里的那一行, 流式字段上次见到的值, at 那一行的时刻（毫秒）,
                                 // out 翻好的那一行 }
  const heads = new Map();       // 回合号 → { key, row }：头的内容没变就还是同一个对象
  const finals = new Map();      // 回合号 → { key, row }：结论行同理
  const kept = new Map();        // 回合号 → 这一轮定稿时的结论（见文件头）
  let count = 0;                 // 到此刻开过几个回合
  let lastRowId = 0;             // 此刻的末行号
  let told = null;               // 主窗告知的终态 { err, stopped, final, at }：at 是告知时的末行号
  let note = '';                 // 投影零行时窗格里那句注记（宿主按档案给）
  const pend = [];               // 主窗告知、投影里还没到的来向消息（见文件头）：[{ text, at, key, row }]

  // 全量：照此刻的投影重翻一遍。行对象没换的沿用（先把就地追加的字段对一遍），换了的（整行更新、换了一份快照）重翻
  function build(s) {
    const src = (s && s.rows) || [];
    const st = (s && s.state) || {};
    count = 0;
    const rounds = [];
    const opens = [];            // 投影里开了轮的派发消息（去掉包装、压掉空白）：来向消息对得上其中一条的就是到了
    let r = null;
    for (let i = 0; i < src.length; i++) {
      const row = src[i];
      if (!r || isOpening(row)) {
        count++;
        r = { turn: 's' + count, rows: [], first: 0, last: 0, text: null, model: '', err: false, stopped: false };
        rounds.push(r);
      }
      let e = cache.get(row.rowId);
      if (e && e.src === row) syncStream(e);
      else {
        e = { src: row, at: toMs(row.at), out: shape(row, r.turn) };
        for (let k = 0; k < STREAM_FIELDS.length; k++) e[STREAM_FIELDS[k]] = row[STREAM_FIELDS[k]];
        cache.set(row.rowId, e);
      }
      const out = e.out;
      r.rows.push(out);
      if (out.kind === 'user_input') opens.push(normWs(out.text));
      const at = e.at;
      if (at) {
        if (!r.first) r.first = at;
        if (at > r.last) r.last = at;
      }
      if (row.kind === 'assistant_text') r.text = out;
      if (row.model) r.model = row.model;
    }
    lastRowId = src.length ? src[src.length - 1].rowId : 0;
    // 缓存比行数多出一截才清一趟：不在投影里的行号是走了的行（整份换掉、裁掉了）
    if (cache.size > src.length + FOLD_PAD) {
      const here = new Set();
      for (let i = 0; i < src.length; i++) here.add(src[i].rowId);
      for (const id of cache.keys()) if (!here.has(id)) cache.delete(id);
    }
    // 主窗说它结束了，而子投影自己给了终态、或者告知之后又有行到了：以子投影为准
    if (told && (st.done || lastRowId > told.at)) told = null;
    // 投影此刻是不是结束的：来向消息开的那一轮不算在内——上一轮定稿时的结论要趁它还是最后一轮的时候记下，续派之后才补得回来
    const settled = !!st.done || !!told;
    const err = !!st.err || !!(told && told.err);
    const final = String((st.final || (told ? told.final : '') || '')).trim();
    const own = rounds[rounds.length - 1];
    if (own && settled && final) kept.set(own.turn, final);
    const stopped = !!(told && told.stopped);
    // 出错、被叫停记在轮上，不记在「最后一轮」上：续派之后上一轮往后挪了一位，还是它的
    if (own && settled && err) own.err = true;
    if (own && settled && stopped) own.stopped = true;
    for (let i = pend.length - 1; i >= 0; i--) {
      if (!opens.some((text) => sameHead(text, pend[i].text))) continue;
      const taken = pend[i].text;
      pend.splice(i, 1);
      if (onTaken) onTaken(taken);
    }
    pend.forEach((n, i) => {
      count++;
      const turn = 's' + count;
      rounds.push({ turn, rows: [noteRow(lastRowId, n, i, turn)], first: n.at, last: n.at, text: null,
                    model: own ? own.model : '', err: !!(told && told.err), stopped: !!(told && told.stopped) });
    });
    // 还留着来向消息就是新一轮在跑；主窗说它结束了的，照它说的定
    const done = settled && !(pend.length && !told);
    if (!rounds.length && done && final) {
      // 过程一行都没有、只有结论：给它一个只装结论的回合
      const at = toMs(st._doneAt);
      count = 1;
      rounds.push({ turn: 's1', rows: [], first: at, last: at, text: null, model: '', err: !!err, stopped });
    }
    return render(rounds, { done, final, err, stopped, st, kept, finals, heads, note });
  }

  return {
    /** 投影的快照 → { rows, turns, state }：行形态与主投影一样，清单与状态同。 */
    snapshot: build,
    /** 主窗说这个子代理结束了（子投影自己还没给终态时用）。stopped：是被叫停的——不是做完，也不是出错。 */
    settle(err, final, stopped) {
      told = { err: !!err, stopped: !!stopped, final: String(final || ''), at: lastRowId };
    },
    /** 主窗告知：主代理给这个子代理发了一条消息。下一次翻的时候它排在最后、自己开一轮。同一条告知两次只算一次；
     *  返回这一回有没有多出来一条。at 是告知的时刻（毫秒）。 */
    incoming(text, at) {
      const t = String(text || '').trim();
      if (!t || pend.some((n) => n.text === t)) return false;
      pend.push({ text: t, at: at || 0, key: '', row: null });
      return true;
    },
    setNote(text) { note = text || ''; },
    /** 这一帧只有逐字追加、仓库不重算展示单元（见 convmodel.js）：投影行上的字段是就地追加的，译文上的拷贝先跟上。
     *  只改值、不换对象。 */
    sync(deltas) {
      for (const d of deltas || []) {
        const e = d && d.op === 'row.delta' ? cache.get(d.rowId) : null;
        if (e) syncStream(e);
      }
    },
  };
}

/** 行到达时主窗里这个子代理那一行写的实况（与旧画法同一口径）。没有可写的返回空串。 */
export function liveLine(row) {
  if (!row) return '';
  if (row.kind === 'reasoning') return '思考中…';
  if (row.kind === 'assistant_text') return '正文 · ' + oneLine(row.text, 60);
  if (row.kind !== 'tool_call') return '';
  const b = toolBrief(row);
  return (b.word || row.tool || '工具') + (b.text ? ' · ' + oneLine(b.text, 64) : '');
}

/** 窗格头上的状态词：在跑写「工作中」，结束了按被叫停、出错、做完写（用户拍板「已中断」一并改成「已停止」）；
 *  还没定下来什么都不写。 */
export function subStateWord(state, running) {
  if (running) return '工作中';
  if (!state || !state.done) return '';
  if (state.stopped) return '已停止';
  return state.err ? '执行失败' : '已完成';
}

/** 窗格头上的耗时：从第一轮起跑到最后一轮结束，还在跑的吃到此刻。没有可算的返回 0。 */
export function subSpanMs(units, running, now) {
  const first = units[0];
  const last = units[units.length - 1];
  const start = first ? first.startedAt : 0;
  if (!start || !last) return 0;
  const end = (running || !last.endedAt) ? now : last.endedAt;
  return Math.max(0, end - start);
}

/** 投影零行时窗格里写的那一句。agent 是这个子代理档案的概况 { running }（没有档案就是 null）：还在跑的等转写，
 *  其余的如实说没有。 */
export function emptyNote(state, agent) {
  if (state && state.final) return '行流不可用，已出示结论';
  if (agent && agent.running) return '转写尚未生成——实况跟随中';
  return '没有找到这个子代理的过程记录';
}

/** 子窗格的看门狗每秒问一次。st 是它的账 { lastRowAt, emptyAt }（毫秒；0 = 没有这一笔），w 是此刻的情况：
 *   rows      投影有没有行
 *   running   最后一轮是不是还在跑
 *   frameAt   连接最近一次有帧的时刻（心跳也算）
 *   now       此刻
 *  返回 'empty'（空窗格重拿权威快照）、'dead'（连接死了，重对齐）、''（不用管）。调用方按返回的把账记上。 */
export function watchStep(st, w) {
  if (st.emptyAt && w.now - st.emptyAt > WATCH_EMPTY_MS && !w.rows) return 'empty';
  if (w.running && st.lastRowAt && w.now - st.lastRowAt > WATCH_SILENT_MS) {
    // 行静默而帧还在流，是子代理在跑一个长工具：只把账记到此刻，不动连接
    return (w.now - w.frameAt > WATCH_DEAD_MS) ? 'dead' : 'count';
  }
  return '';
}
