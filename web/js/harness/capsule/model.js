// 会话动态胶囊的视图模型（纯函数）：消息流右上角那颗胶囊此刻写什么——状态词、计时、子代理或后台命令的摘要、上下文百分比，
// 以及四个样子类（运行中 / 展开态 / 提醒脉冲）。数从哪里来归宿主（panel.js 的 capsuleView：界面状态仓库、localStorage 里
// 这个会话的上下文记忆）；这里只管算。画它的组件在 capsule.jsx。
//
// 「等待协作回传」那一种状态这里没有：它原先靠查会话流里的协作转交线（.h-switch[data-peer]）判定，而会话流换成 React 之后
// 没有谁再产出那种节点，这个状态一直显示不出来。转交线在会话流里重新呈现的时候，在这里按视图模型加回来。
import { _hgWarnPct } from '../base.js';
import { _hgFmtDur } from '../duration.js';

// 多个子代理并发时摘要轮换一条停留多久
const AG_TURN_MS = 4000;

/** 运行中的子代理，一链一档。
 *  （用户实锤「胶囊又显示 8 个」）：同一代理的派发键与续派键（SendMessage 包装 tid）是两份档案，直数会翻倍。按 taskId /
 *  agentId 的链键去重（与目录页同一口径）。
 *  （用户实锤「子代理明明结束了，胶囊还显示」）：同链多档时按**最新的生命周期事件**定运行态，不能先到先占——残留档
 *  （done:false、47 小时前建的）先被遍历到就会占住链键，把带着终态的那一份挡在外面。每条记录的「最近事件时刻」取
 *  max(doneAt, t0, sendAt)：必须含 sendAt——续派是就地复活原档（done=false、doneAt=0，不改 t0，只写 sendAt），只取
 *  max(doneAt, t0) 的话，先前被收成 done 的那一档（doneAt 晚于 t0）会赢过刚复活的同一条，链被误判成已结束。
 *  平局时 done 优先（终态档的 doneAt 可能是 0，不靠键序碰运气）。 */
export function runChains(agents) {
  const best = new Map();
  for (const k in (agents || {})) {
    const a = agents[k];
    if (!a) continue;
    const cid = a.taskId || a.agentId || k;
    const at = Math.max(a.doneAt || 0, a.t0 || 0, a.sendAt || 0);
    const prev = best.get(cid);
    if (!prev || at > prev.at || (at === prev.at && !!a.done && !prev.a.done)) best.set(cid, { a, at });
  }
  const out = [];
  best.forEach((v) => { if (!v.a.done) out.push(v.a); });
  return out;
}

/** 当前会话在飞的后台命令：最早那条的起点、条数、整份清单；没有返回 null。
 *  （用户需求「有后台在执行，但是前端看不到。至少得知道有几个后台在执行、运行多久了」）真源是后端的后台命令表，随会话列表
 *  轮询下发到 sessions 里这一项的 bg_shells。不走事件投影：那要给数据流加一种新行，而这里只是胶囊上的几个数。 */
export function bgShellsLive(sessions, sid, now) {
  const s = (sessions || []).find((x) => x.sid === sid);
  const list = (s && Array.isArray(s.bg_shells)) ? s.bg_shells : [];
  if (!list.length) return null;
  let t0 = Infinity;
  for (const x of list) {
    const t = +(x.t0 || 0) || 0;
    if (t > 0 && t < t0) t0 = t;
  }
  if (!isFinite(t0)) t0 = now;
  return { n: list.length, t0, list };
}

const oneLine = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const secs = (ms) => _hgFmtDur(Math.max(1, Math.round(ms / 1000)));

/** 胶囊此刻的样子。inp 的字段：
 *  busy / alive / sid / actStart / agents / sessions / compacting / compactSid / compactBase   会话页的公共状态
 *  ctxLive       忙时圆环上的数 { used, max }（实时链每一拍写）：有数时只认它——只读记忆会与圆环对不上；
 *                忙而圆环还没有数的那一拍（回合刚开始）退回记忆
 *  ctxMemOk / ctxMemUsed / ctxMemMax   这个会话记在 localStorage 里的上下文读数，ctxMemOk = 它的分母可溯源
 *  paneOpen      右侧分屏开着
 *  dynActive     分屏里激活的是动态页
 *  labels        子代理类型的显示名表（类型 → 中文名）
 *  返回 { run, state, dur, ag: { text, title }, ctx: { text, warn }, open, attn, ticking }；ticking = 有计时在走，
 *  组件据此每秒来要一次。 */
export function capsuleView(inp, now) {
  const running = runChains(inp.agents);
  const agRun = running.length > 0;
  const bgSh = bgShellsLive(inp.sessions, inp.sid, now);
  const run = !!inp.busy || agRun || !!bgSh;
  let state;
  // 压缩只认本会话的
  if (inp.compacting && inp.compactSid === inp.sid) state = '压缩中';
  else if (inp.busy && agRun) state = '子代理执行中';
  else if (inp.busy) state = '回复中';
  else if (agRun) state = '子代理后台执行中';
  else if (bgSh) state = bgSh.n + ' 个后台命令';
  else if (!inp.sid) state = '新会话';
  else if (inp.alive) state = '就绪';
  else state = '待命';
  // 计时与活动条同源：都取回合的起点；子代理取最早起跑的那一个（在全部未完成的档案里取，不去重——同一链的派发档起得早）；
  // 后台命令取最早那条
  let dur = '';
  if (inp.busy) {
    if (inp.actStart) dur = secs(now - inp.actStart);
  } else if (agRun) {
    let t0 = Infinity;
    for (const k in (inp.agents || {})) {
      const a = inp.agents[k];
      if (a && !a.done) { const t = a.t0 || now; if (t < t0) t0 = t; }
    }
    dur = secs(now - (isFinite(t0) ? t0 : now));
  } else if (bgSh) {
    dur = secs(now - bgSh.t0);
  }
  // 摘要：有子代理时写运行数加一条动作摘要（多个时按时长轮换，悬浮提示列全量）；没有子代理、有后台命令时让给最新一条命令
  let ag = { text: '', title: '' };
  const label = (a) => inp.labels[a.type] || a.type || '';
  if (agRun) {
    const list = running.slice().sort((x, y) => (x.t0 || 0) - (y.t0 || 0));
    const last = list[Math.floor(now / AG_TURN_MS) % list.length] || {};
    const act = oneLine(last.desc).slice(0, 30) || label(last);
    ag.text = '✦' + list.length + (act ? ' ' + act : '');   // 星符是中性符号（用户定调：界面不用机器人 emoji）
    ag.title = list.map((a) => '· ' + (label(a) || '子代理') + (a.desc ? '：' + oneLine(a.desc).slice(0, 60) : ''))
      .join('\n') + '\n点击打开实况分屏';
  } else if (bgSh) {
    const one = bgSh.list[bgSh.list.length - 1] || {};
    const nm = oneLine(one.desc || one.cmd);
    ag.text = nm ? '· ' + nm.slice(0, 26) : '';
    ag.title = bgSh.list.map((x) => '· ' + (oneLine(x.desc || x.cmd).slice(0, 60) || '（无描述）')
      + '（已运行 ' + secs(now - (+x.t0 || 0)) + '）').join('\n');
  }
  // 上下文百分比。忙时用圆环上的数（实时链每一拍写真值，记忆最多落后一个轮询周期，只读记忆会与圆环「环 18% / 胶囊 10%」
  // 对不上）；不忙时读记忆，但分母必须可溯源——旧版本按模型名猜的 256K 没有依据，画出来就是错的百分比，而圆环此时是
  // 空的，两处不能一个不画一个硬画。分母未知就不出百分比（回落 256K 会把 500K 会话的 400K 显示成 100%）
  let ctx = { text: '', warn: false };
  if (inp.sid) {
    const live = inp.busy ? (inp.ctxLive || null) : null;
    const ok = !!live || !!inp.ctxMemOk;
    const used = live ? live.used : (ok ? +inp.ctxMemUsed || 0 : 0);
    const max = live ? live.max : (ok ? +inp.ctxMemMax || 0 : 0);
    if (used > 0 && max > 0) {
      // （用户定调）胶囊只按真值算，不叠生成中的估值——口径与圆环、容量卡统一。显示用 floor、判色用 round，与圆环
      // 完全同档：显示先取整会出现「胶囊橙 80%、圆环蓝 80%」，floor 也避免 99.5% 看起来满格
      const p = Math.min(100, used / max * 100);
      ctx.text = Math.floor(p) + '%';
      ctx.warn = Math.round(p) >= _hgWarnPct(max, inp.compactBase);
    }
  }
  const paneOpen = !!inp.paneOpen;
  return {
    run, state, dur, ag, ctx,
    // 分屏开着且激活的是动态页：胶囊染边，提示「再点收起」；别的页激活时不染
    open: paneOpen && !!inp.dynActive,
    // 子代理或后台命令在跑、分屏却没开：提醒脉冲——绝不静默在后台跑（用户原话「有后台在执行，但是前端看不到」）
    attn: (agRun || !!bgSh) && !paneOpen,
    ticking: run,
  };
}
