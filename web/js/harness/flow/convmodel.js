// 会话流的展示模型仓库：订阅读影 store，把「投影行 + 会话状态」变成展示单元，给视图当外部数据源。
// 纯数据，不碰界面，也不依赖 React——视图用订阅接口拿快照（core 的公共件之外，这里就是视图唯一的数据源）。
//
// 快照、取页、不是逐字追加的增量都重算展示单元。展示模型自己记着定格回合的装配结果（见 model.js 的 buildUnits）：
// 这一帧没点名的回合直接复用，会话越长越只贵在动到的那一两处。
// 只有逐字追加的一帧不重算——思考一秒几十拍，每拍都重算的话会话越长越慢，而变的只是最后一轮里正在流出的那几行。
// 这一帧只把「逐字的拍数」加一：视图里跟着它重画的只有最后一轮里正在流出的行，其余的都不动（带了翻译层的，
// 先让它把译文上就地追加的字段跟上——译文是投影行的拷贝）。
//
// 空快照防御：这个会话已经有内容、快照却零行（投影重建失败、重连竞速）时保留现有的，等下一份权威快照来覆盖。
import { buildUnits, newMemo } from './model.js';
import { newAsk, railTicks, sameTicks, tickOf } from './railmodel.js';

/** 这一帧动到哪些回合：新增的、改了的行所在的回合。拿不准的返回 null——整趟重算（删了行、不认得的操作、
 *  没有回合号的行：它可能是自己换整块的散段，也可能是并进相邻回合的标记，这一层分不清）。 */
export function touchedTurns(deltas, rowUnit) {
  const out = new Set();
  for (const d of deltas || []) {
    if ((d.op === 'row.appended' || d.op === 'row.upserted') && d.row) {
      if (!d.row.turnId) return null;
      out.add(d.row.turnId);
    } else if (d.op === 'row.delta') {
      const key = rowUnit.get(d.rowId);
      if (!key) return null;
      out.add(key);
    } else if (d.op !== 'state.updated') {
      return null;
    }
  }
  return out;
}

/** 这一帧是不是只有最后一轮里的逐字追加（可以不重算展示单元，见文件头）。 */
export function streamingOnly(deltas, tail, rowUnit) {
  if (!tail || tail.loose) return false;
  for (const d of deltas) {
    if (d.op !== 'row.delta' || !d.append) return false;
    if (rowUnit.get(d.rowId) !== tail.key) return false;
  }
  return true;
}

/** 取页在途时排着的那一行：带「取到某一行为止」的那一趟落在在途的补页上，在途的那趟回来之后要为它取。排着两行
 *  只取更早的那一行——另一行不在同一页里的话不会顺带有；连点的排队在导轨自己那层，这里只会排到落地链重复要
 *  同一行的情形。换一份快照作废。 */
function pendingWant() {
  let row = 0;
  return {
    add(until) { if (until) row = row ? Math.min(row, until) : until; },
    /** 那一行还没在手里才要取（first 是此刻投影的第一行；落在某道缺口里的也不在手里）：取走并清掉，返回那一行；
     *  不用取返回 0。 */
    due(first, gaps) {
      const w = row;
      row = 0;
      if (!w) return 0;
      if (w < first) return w;                                             // 比投影第一行还早：不在手里
      return (gaps || []).some((g) => g.after < w && w < g.before) ? w : 0; // 在第一行之后：落在缺口里才不在手里
    },
    clear() { row = 0; },
  };
}

/** 此刻投影的第一行是第几行（没有行是 0）。 */
function firstRowOf(store) {
  const rows = (store.snap && store.snap.rows) || [];
  return rows[0] ? rows[0].rowId : 0;
}

/** 展示单元的开头在手里不完整（快照从回合中间截断、没有头；或者从一截分割线开头，它所属的回合还没到）：
 *  要不要再取一页把它补齐。缺口单元不算：它前面的行一个都画不出来时它会是第一个单元，为它补的该是缺口本身。 */
function leadingTurnCut(units, hasOlder) {
  const first = units[0];
  return !!(hasOlder && first && !first.gap && (first.loose || !first.header));
}

/** 补齐开头那个被截断的回合时每页取多少行（服务端的上限）。 */
export const FILL_PAGE_ROWS = 200;

/** 开头的展示单元不完整时往前补页：快照到达、每一页到达、取页收尾之后各判一回（仓库的 fillLeading）。进度记在这里——
 *  换了一份快照就 reset。out 是此刻的快照，loadOlder 是仓库的取页。 */
function leadingFill() {
  let fillFor = null;            // 开头被截断、正在补齐的那个回合：补到它的头为止
  let filledAt = 0;              // 补齐收工时投影的首行号：同一份开头不反复判（页到达与这一趟收尾各判一回）
  let retriedAt = 0;             // 没接上之后已经为它再试过一回的首行号：同一份开头不再试第二回
  // 快照从回合中间截断：开头那个回合在手里没有头，补到它的头为止。锁定的是最初被截断的那一个：这一页越过了它的头、
  // 顺带带回更早那个回合的尾巴（也没有头）就收工——定格的回合在窗口顶上缺个头只少一行来源，滚到顶预取时再补齐它。
  // 照「首行所在的回合有没有头」一路判下去是不行的：页按行数切，起点几乎总落在某个回合中间，会一直取到投影的
  // 第一行，长会话一打开就是全量。收工时记下那时的首行号：页到达与这一趟收尾各判一回，同一份开头只处理一次；
  // 之后再往前翻露出来新的截断，照样补。补齐用大页；取不到（没有更早的了、接口没给行）就停，下一次滚到顶照常再试
  function step(out, loadOlder) {
    // 手里有行、前面还有，却一个可画的单元都没有：首屏那一窗恰好全是不单独成单元的标记行（后面回合的
    // 附属行，比如基座在一回合收口之后才打出来的输出）。不往前取的话视图把它当成空会话、前头的历史再也翻不到。
    // 取到出现单元为止；没有更早的了、或者取不到，停下的那个空态才是真的没有。同一份开头只取一回
    if (out.older && !out.units.length) {
      if (out.firstRowId === filledAt) return;
      loadOlder(0, FILL_PAGE_ROWS);
      return;
    }
    if (!leadingTurnCut(out.units, out.older)) { fillFor = null; filledAt = 0; return; }
    if (out.firstRowId === filledAt) return;
    if (!fillFor) fillFor = out.units[0].turnId;
    if (out.units.some((u) => u.turnId === fillFor && u.header)) { fillFor = null; filledAt = out.firstRowId; return; }
    loadOlder(0, FILL_PAGE_ROWS);
  }
  return {
    step,
    reset() { fillFor = null; filledAt = 0; retriedAt = 0; },
    /** 一趟取页没接上之后，这份开头（此刻的首行号）要不要再试一回：试过一回就不试了。 */
    retry(firstRowId) {
      if (firstRowId === retriedAt) return false;
      retriedAt = firstRowId;
      return true;
    },
  };
}

/** 往前取页、导轨直达、填缺口：三者共用一张在途回执与一张排队单（同一时刻只有一趟，在途时谁要都是同一张回执）。
 *  在途的那一趟没带「取到哪一行」、这时来了带目标的，把目标记下，在途的收尾后为它取。o 是这一层要用的外面的事实：
 *  shape 有没有翻译层（有的话不往前取）、hasOut 有没有一份快照、publish 发状态、fill 取到了之后补开头的头、
 *  retry 没接上时这份开头要不要再试一回。 */
function paging(store, o) {
  let loading = null;               // 在途的那一趟
  const want = pendingWant();       // 在途时排着的那一行

  function finish(p, retryOnMiss) {
    loading = p;
    o.publish({ loading: true });
    // 这一页到了之后接着看开头还截不截断：页到达的通知先于这一趟收尾，「older」那一步里连锁是接不上的（在途的单飞挡着）
    const done = (got) => {
      if (loading !== p) return;
      loading = null;
      if (o.hasOut()) o.publish({ loading: false });
      // 排着的那一行还没在手里：先为它直达取页，这一趟回来再补开头的头
      const w = want.due(firstRowOf(store), (store.snap || {}).gaps);
      if (w) { jumpTo(w); return; }
      if (got) { o.fill(); return; }
      // 没接上：往前翻的那一趟多半是被随后到达的快照作废了（垫片先到、权威快照随后把它换掉），而新快照触发的
      // 补页刚才被这一趟在途挡了回去——不续的话这一份快照就停在它到达时的样子（首屏一个单元都没有时就是空会话，
      // 垫片也跟着停在那，之后每次切回来都这样）。接口失败同样是「没接上」，这里分不清：同一份开头只再试一回，不空转
      if (retryOnMiss && o.hasOut() && o.retry()) o.fill();
    };
    p.then(done, () => done(false));
    return p;
  }

  // until 给了行号就一路取到那一行在手里为止；page 是每页行数（不给用服务端的默认值）。
  // 在途的那一趟回来不一定够：带目标的那一趟拿到的是在途那张回执，不许并掉——导轨点了窗口之外的回合、恰好赶上
  // 开头补页在途的话，那一行就永远取不来，点下去停在别处
  function loadOlder(until, page) {
    if (loading) {
      if (until) want.add(until);
      return loading;
    }
    const snap = store.snap || {};
    // 带了翻译层的视图不往前取：子代理的投影一次全给，更早的页也没有接口（取回来的是主会话的行）
    if (o.shape || !snap.older || !(snap.rows || []).length) { want.clear(); return Promise.resolve(false); }
    return finish(store.loadOlder(until, page), true);
  }

  // 直达：把包含目标行的那一页直接取回来（仓库的 loadPage），任何距离一次往返；目标已经在手里仓库就不取。
  // 导轨点窗口外的回合、回到读过的老位置走这里，不再一页一页往前翻
  function jumpTo(at) {
    if (loading) { want.add(at); return loading; }
    const snap = store.snap || {};
    if (o.shape || !(snap.rows || []).length) { want.clear(); return Promise.resolve(false); }
    return finish(store.loadPage(at));
  }

  // 填一道缺口：取它靠右的那一页接上（仓库的 fillGap）。点缺口条、滚到它附近时调
  function fillGap(before) {
    if (loading) return loading;
    if (o.shape) return Promise.resolve(false);
    return finish(store.fillGap(before));
  }

  // clearWant：换了一份快照，排着的那一行作废
  return { loadOlder, jumpTo, fillGap, loading: () => loading, clearWant: want.clear };
}

/** 这一刻所在那一天的开头（毫秒）：同一天恒等，视图按它判断时刻写「今天」还是「昨天」。 */
const midnight = (now) => {
  const d = new Date(now);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
};
const dayStamp = (dayAt) => {
  const d = new Date(dayAt);
  return d.getFullYear() + '/' + d.getMonth() + '/' + d.getDate();
};

/** 仓库：convModel(store, opt)。opt.now 给了就由它报当前时刻（测试用）。opt.shape 是投影与展示单元之间的一层翻译
 *  （子窗格用，见 subshape.js）：每次重算之前，快照经它翻成主投影的行形态，之后再算展示单元。 */
export function convModel(store, opt) {
  const o = opt || {};
  const shape = o.shape || null;
  const memo = newMemo();
  const subs = new Set();
  const rowUnit = new Map();     // 行号 → 它所在的展示单元：逐字追加的那一行属于哪个回合
  let out = null;                // 当前这份快照：变了才换对象（订阅接口按引用比）
  let view = null;               // 上一次结构变化的快照：逐字帧只换 out、不换它（时间线订的是它）
  let live = 0;                  // 逐字的拍数
  let hasSnap = false;           // 收到过有内容的快照
  let compact = null;            // { active, t0 }：上下文正在压缩
  const lead = leadingFill();    // 开头不完整时往前补页（见 leadingFill）
  let disposed = false;
  let ticks = [];                 // 回合导航轨的刻度：快照带来的回合清单（服务端从全量投影里归的）加上之后新到的提问，见 syncTicks
  const fresh = [];               // 快照之后新到的提问：{ key 回合号, rowId 提问行, text 预览 }

  const now = () => (o.now ? o.now() : Date.now());
  const emit = () => {
    for (const fn of subs) {
      try { fn(); }
      catch (e) { if (!o.quiet) console.error('[conv] 订阅者出错', e); }
    }
  };
  const on = (fn) => { subs.add(fn); return () => subs.delete(fn); };

  function rebuild(stale) {
    const snap = store.snap || {};
    const at = now();
    const sh = shape ? shape.snapshot(snap) : null;
    // 没取回来的历史（主窗直达取页留下的缺口）在行序上画成缺口单元；带了翻译层的投影一次全给，没有缺口
    const units = buildUnits(sh ? sh.rows : (snap.rows || []), sh ? sh.state : snap.state, at, memo, stale || undefined,
      sh ? null : snap.gaps);
    const dayAt = midnight(at);
    // 索引每一趟都重建：对账之后不在了的行不再留着
    rowUnit.clear();
    for (const u of units) for (const r of u.rows || []) rowUnit.set(r.rowId, u.key);
    syncTicks(units, sh);
    out = {
      units, snap,
      state: sh ? sh.state : (snap.state || {}),   // 会话状态：经翻译的以翻译后的为准
      // 前头还有没有页。子代理的投影一次全给、更早的页也没有接口，翻译层在就不往前取
      older: shape ? false : !!snap.older,
      loading: !!pages.loading(),
      hasSnap,                                 // 头一份快照到没到：没到时视图画「正在加载」
      empty: hasSnap && !units.length,         // 这个会话还没有消息
      compact,
      live,
      day: dayStamp(dayAt),                    // 跨了天，做完的回合上的时刻要改写成「昨天」
      dayAt,
      epoch: snap.epoch || '',
      firstRowId: (snap.rows && snap.rows[0] && snap.rows[0].rowId) || 0,
      // 中间有缺口（直达留下的）：导轨点缺口里的刻度也取得到，不看「前头还有没有页」
      gaps: !sh && !!(snap.gaps && snap.gaps.length),
      // 这一份快照换掉的是带着缺口的直达页（重订阅只拿到尾窗）：要直达回原来那一页的首行，取到之后仓库清掉；
      // 取不回来时仓库也清掉并通知（最多再试一次），视图这一拍才不会再要
      jumpBack: (!sh && snap.jumpBack) || 0,
    };
    view = out;
  }

  // 导轨的刻度 = 快照带来的回合清单 + 之后新到的提问。补上的那一枚记那个回合在手里从哪一行起（它的头一到就认得出）；
  // 没变不换对象：订阅接口按引用比，每趟重算都换的话刻度没变也要重画导轨
  function syncTicks(units, sh) {
    const turns = sh ? sh.turns : ((store.snap && store.snap.turns) || []);
    const next = railTicks(turns).concat(fresh.map((a) => {
      const u = units.find((x) => x.key === a.key);
      return tickOf(a.key, (u && u.rows[0] && u.rows[0].rowId) || a.rowId, a.rowId, a.text);
    }));
    if (!sameTicks(ticks, next)) ticks = next;
  }

  // 结构变了：换快照、记成视图订的那一份、通知
  function publish(patch) {
    out = Object.assign({}, out, patch);
    view = out;
    emit();
  }

  function recompute(stale) {
    rebuild(stale);
    emit();
  }

  // 取页的三张口（往前翻、导轨直达、填缺口）在 paging 里：在途回执、排队与收尾都归它
  const pages = paging(store, {
    shape, hasOut: () => !!out, publish,
    fill: () => fillLeading(),
    retry: () => !disposed && !!out && lead.retry(out.firstRowId),
  });
  const loadOlder = pages.loadOlder;
  const jumpTo = pages.jumpTo;
  const fillGap = pages.fillGap;

  const onEv = (ev) => {
    if (disposed) return;                // 切走了这个视图的帧一概不理
    const kind = ev && ev.kind;
    if (kind === 'snapshot') {
      const rows = (ev.snap && ev.snap.rows) || [];
      if (!rows.length && out && out.units.length) return;      // 空快照防御，见文件头
      hasSnap = true;
      fresh.length = 0;            // 换了一份快照：清单以它带的为准
      pages.clearWant();           // 换了一份快照：排着的那一行作废
      // 压缩提示先清：重订阅之后的忙闲与压缩状态由调仓库的一方按快照里的会话状态经 setCompact 再给一遍
      compact = null;
      lead.reset();                // 换了一份快照：开头截没截断重新判
      recompute();
      return fillLeading();
    }
    if (kind === 'older') { recompute(); return fillLeading(); }
    if (kind !== 'deltas') return;
    const deltas = ev.deltas || [];
    if (!deltas.length) return;
    // 新到的提问（回合刚开口）补一枚刻度：服务端的清单只在快照里给。重算时一道同步。带了翻译层的清单是全量给的，
    // 不用补（行上的回合号是翻译层重算时才给的，这一处认不出）
    for (const d of shape ? [] : deltas) {
      if (newAsk(d) && !ticks.some((t) => t.key === d.row.turnId) && !fresh.some((t) => t.key === d.row.turnId))
        fresh.push({ key: d.row.turnId, rowId: d.row.rowId, text: d.row.text });
    }
    // 压缩提示怎么画是视图的事；压缩中的那几个公共状态照公共的做法置（由调仓库的一方经 setCompact 告诉这里）
    if (streamingOnly(deltas, out && out.units[out.units.length - 1], rowUnit)) {
      if (shape && shape.sync) shape.sync(deltas);
      live++;
      out = Object.assign({}, out, { live });
      emit();
      return;
    }
    recompute(touchedTurns(deltas, rowUnit) || undefined);
  };
  const fillLeading = () => lead.step(out, loadOlder);

  const unsub = store.subscribe(onEv);

  // 先按手里已有的投影出一版：冷连接的本地垫片在 connect() 里同步到达，也可能先于订阅
  rebuild();
  fillLeading();

  return {
    /** 订阅：快照变了调一次。 */
    subscribe: on,
    /** 当前快照（引用稳定，变了才换）。 */
    get: () => out,
    /** 结构（展示单元、取页状态、压缩提示、日期）：逐字帧不换，时间线订它。 */
    view: { get: () => view, subscribe: on },
    /** 逐字的拍数：单独一份数据源——视图里只有正在流出的那几行订它，每拍只重画它们。 */
    live: { get: () => live, subscribe: on },
    /** 回合导航轨的刻度（见 railmodel 的 railTicks）：按行序，一回合一枚。 */
    ticks: { get: () => ticks, subscribe: on },
    /** 今天是哪天（这一天的开头，毫秒）：结论上的完成时刻按它写「14:05」「昨天 14:05」。单独一个源——
     *  只在跨天时变，订它的行不跟着别的帧重画；定格的回合是复用的，视图不订它过了午夜时刻就不会改写。 */
    dayAt: { get: () => (out && out.dayAt) || 0, subscribe: on },
    /** 正在压缩上下文：active 为真从 t0 起计时，used 是压缩前的规模（提示里带一句）。 */
    setCompact(active, t0, used) {
      // 又来一次「开始」：给了起点就以它为准（重订阅后的快照给的是权威值），没给就沿用原来的
      const next = !active ? null : { active: true, t0: t0 || (compact ? compact.t0 : now()), used: used || 0 };
      if ((next === null) === (compact === null) && (!next || (next.t0 === compact.t0 && next.used === compact.used))) return;
      compact = next;
      if (out) publish({ compact });
    },
    loadOlder,
    /** 直达：取包含目标行的那一页，任何距离一次往返（见 loadPage）。 */
    jumpTo,
    /** 填一道缺口（展示单元里 gap 的 before）。 */
    fillGap,
    /** 翻译层给出的东西变了（主窗告知的终态、来向消息、窗格里的注记）而投影没动：照此刻的投影重算一遍。 */
    reshape() { if (out) recompute(); },
    /** 日期变了（过了午夜）就让视图重画一遍：做完的回合上的时刻要改写。 */
    tick() {
      const dayAt = midnight(now());
      if (!out || dayAt === out.dayAt) return;
      publish({ dayAt, day: dayStamp(dayAt) });
    },
    dispose() { disposed = true; unsub(); subs.clear(); },
  };
}
