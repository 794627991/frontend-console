// 代理面板与用量统计的纯逻辑：统计卡、上游地址行、请求历史行、压缩/重试文案、用量图表视图数据。
// 不碰 DOM、不依赖 core/util.js（它顶层碰界面）；控制器（proxy-panel-ctl.js）、React 组件
// （proxy-panel.jsx）与单测共用。数字与 token 缩写与 core/util.js 的 _pxFnum / _pxTok 同口径。

export const ST_CLS = {
  HEALTHY: 'px-healthy', RETRY: 'px-retry', FAILED: 'px-failed', STOPPED: 'px-stopped',
};

/** 状态徽章的类名：认识的状态给对应色，其余按 STOPPED。 */
export function statusClass(status) {
  return 'px-badge ' + (ST_CLS[status] || 'px-stopped');
}

/** 数字缩写（与 core/util.js 的 _pxFnum 同款）：12345 → 12.3k。 */
export function fnum(n) {
  n = Number(n) || 0;
  if (n >= 1e8) return Math.round(n).toString();
  if (n >= 1e4) return (n / 1e4).toFixed(1) + 'W';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return Number.isInteger(n) ? n.toString() : n.toFixed(1);
}

/** token 缩写（与 core/util.js 的 _pxTok 同款）：1234567 → 1.23M。 */
export function tok(n) {
  n = Number(n) || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(2) + 'k';
  return String(n);
}

/** 运行时长文案：1.5h / 12m / 45s。 */
export function upTxt(sec) {
  const up = sec || 0;
  return up >= 3600 ? `${(up / 3600).toFixed(1)}h` : up >= 60 ? `${(up / 60).toFixed(0)}m` : `${Math.floor(up)}s`;
}

/** 统计卡的 8 格（键、值）；未运行（snap 为空）回 null，由面板显示占位文案。 */
export function statsCards(snap) {
  if (!snap) return null;
  const total = snap.total_requests || 0;
  const succ = snap.total_success || 0;
  // 护栏拒掉的请求（total_body_refused）不计入失败（没消耗额度，会压缩重试）；成功率分母也剔除它，
  // 全被拒时没有有效请求，显示「—」而不是 100%
  const rate = total ? ((total - (snap.total_body_refused || 0)) > 0 ? (succ * 100 / (total - (snap.total_body_refused || 0))).toFixed(1) : '—') : '100.0';
  const fails = (snap.total_giveups || 0) + (snap.total_client_gone || 0);
  return [
    ['总请求', fnum(total)],
    ['成功率', rate === '—' ? rate : rate + '%'],
    ['429/5xx', fnum(snap.total_overloads)],
    ['重试', fnum(snap.total_retries)],
    ['失败', fnum(fails)],
    ['输入 tokens', tok(snap.total_input_tokens)],
    ['输出 tokens', tok(snap.total_output_tokens)],
    ['运行', upTxt(snap.uptime_seconds || 0)],
  ];
}

// 重试代理的入口写法（与后端 is_own_proxy_url 同口径：主机 + 端口）。后端各接口都已把入口
// 还原成真实上游，这里是界面上最后一道兜底：入口绝不上界面。
const ENTRY_RE = /^http:\/\/(127\.0\.0\.1|localhost):(37349|18788|8787)(\/|$)/i;
export function notEntry(u) {
  const s = String(u || '').trim();
  return (s && !ENTRY_RE.test(s)) ? s : '';
}

const ROUTES_NOTE_NAMED = '不带方案的请求（终端里的 claude、机器人）走默认方案的上游，不计入这里的次数。'
  + '改某家的密钥或模型表不用重启代理——每个请求都按最新的方案表转发。';
const ROUTES_NOTE_SINGLE = '终端里的 claude、机器人、没选过模型的会话都走它。';

/**
 * 上游地址一块的视图数据：routing = {ready, stopped_by_user, last, counts: [{tag, name, requests}]}。
 * profiles 是方案表 [{name, base_url, active}]（可为空）。
 * 返回 {state: {text, title}（无路由信息时为空串）, secHidden, title, named, counted, rows, note}。
 */
export function routesView(j, profiles) {
  const rt = (j && j.routing) || {};
  const counts = Array.isArray(rt.counts) ? rt.counts : [];
  // 用到按方案路由了才说入口状态（没有会话带标签走过时不提，免得与顶部的状态徽章对不上）
  let state = { text: '', title: '' };
  if (rt.ready || counts.length) {
    state = rt.ready
      ? { text: '入口可用', title: '会话的请求带方案标签进代理，代理按标签转到那一家；429/5xx 重试对所有方案生效' }
      : rt.stopped_by_user
        ? { text: '代理已手动停止——会话暂时直连，没有自动重试', title: '在上方启动代理后，会话下条消息起自动接回' }
        : { text: '代理未运行——会话暂时直连', title: '在上方启动代理后，会话下条消息起自动接回' };
  }
  // 状态接口给的那一个上游 = 不带方案的请求（终端里的 claude、机器人）实际转发去的地址，
  // 以代理为准；各家的地址取方案表（conn.profiles，由控制器拉的）
  const one = notEntry(j && j.base_url) || notEntry(j && j.direct_url);
  // 代理没跑 / 还没有会话带标签走过（counts 为空）时没有次数
  const reqOf = (name) => counts.length
    ? ((counts.find(c => name && c.name === name) || {}).requests || 0) : null;
  const rows = [];
  if (profiles && profiles.length) {
    for (const p of profiles) {
      const url = p.active && one ? one : notEntry(p.base_url);
      if (url) rows.push({ name: p.name, url, active: !!p.active, n: reqOf(p.name) });
    }
  } else if (one) {
    // 没有方案表：只有这一个上游（不带方案的请求走它，不按方案计数）
    rows.push({ name: '', url: one, active: false, n: null });
  }
  // 本次运行走过、但上面没排进去的（地址读不到 / 方案已改名或删除）：留名字与请求量
  for (const c of counts) {
    const name = c.name || c.tag || '';
    if (name && !rows.some(r => r.name === name)) rows.push({ name, url: '', active: false, n: c.requests || 0 });
  }
  const named = rows.some(r => r.name);
  const counted = rows.some(r => r.n !== null);   // 一行次数都没有就不摆这一列
  return {
    state,
    secHidden: !rows.length,
    title: rows.length > 1 ? '各方案的上游地址' : '上游地址',
    named,
    counted,
    rows,
    note: named ? ROUTES_NOTE_NAMED : ROUTES_NOTE_SINGLE,
  };
}

/** 请求历史一行（[ts, model, inTok, outTok, brief, elapsed]）的视图数据。 */
export function histRowView(entry) {
  const [ts, model, inTok, outTok, brief, elapsed] = entry;
  const isOverload = elapsed > 30 || (inTok === 0 && outTok === 0);
  return {
    t: new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour12: false }),
    model: String(model || '?').slice(0, 24),
    brief: String(brief || ''),
    inTxt: 'in ' + tok(inTok),
    outTxt: 'out ' + tok(outTok),
    elapsedTxt: elapsed.toFixed(1) + 's',
    bad: isOverload,
  };
}

/** 请求历史最多保留的行数（最新的在最上）。 */
export const HIST_MAX = 200;

/**
 * 请求历史增量推进：旧表（最新在最上）与游标 → 新表与新游标。
 * 轮询拿全量 snapshot，用 total（req_history_total）判新：total 比游标大就取 hist 末尾的
 * total-seen 条倒序插到顶部（表空时铺成整张倒序表）；total 小于游标说明代理重启过，清表归零。
 * 返回 {rows, seen}；snap 为空（未运行）回 null（调用方清表归零并显示未运行占位）。
 */
export function histAdvance(rows, seen, snap) {
  if (!snap) return null;
  const hist = snap.req_history || [];
  const total = snap.req_history_total || 0;
  let next = rows || [];
  if (total > seen && hist.length) {
    const take = Math.min(total - seen, hist.length);
    const add = hist.slice(-take).reverse().map(histRowView);
    next = add.concat(next).slice(0, HIST_MAX);
    return { rows: next, seen: total };
  }
  if (total < seen) return { rows: [], seen: 0 };
  return { rows: next, seen };
}

/** billion-context 安装行的视图：引擎在（bili_ready）或没数据回 null；否则给日志文本。 */
export function biliInstallView(j) {
  if (!j || j.bili_ready) return null;
  const inst = j.bili_install || {};
  const lines = (inst.log || []).slice();
  if (inst.running) lines.push('… 安装进行中（联网下载）');
  if (inst.err) lines.push('✗ ' + inst.err);
  return { log: lines.join('\n') };
}

/** bili 压缩统计条（/__bili/stats 的 sessions 维度聚合）。返回 {text, color}。 */
export function hrStatsView(j) {
  if (!j.bili_running) return { text: 'bili: 未运行（无压缩，仅重试代理）', color: 'var(--muted)' };
  const st = j.bili_stats;
  if (!st) return { text: 'bili: 在线 :18788（stats 拉取中/失败）', color: 'var(--accent)' };
  // reqs/saved 同源 /__bili/sessions 汇总（含历史会话），hit 为活会话 cached/input 全局比
  const tot = st.totals || {};
  const reqs = tot.requests || 0, saved = tot.tokensSaved || 0;
  const hit = typeof tot.cacheHitPct === 'number' ? tot.cacheHitPct : null;
  return {
    text: `bili :18788 | ${fnum(reqs)} 请求 | 压缩节省 ${tok(saved)} token`
      + (hit !== null ? ` | 缓存命中 ${hit}%` : ''),
    color: saved ? 'var(--accent)' : 'var(--muted)',
  };
}

/** 压缩模式按钮的文案与 title。 */
export function hrCfgButton(j) {
  const lab = { on: '开启压缩', off: '关闭' }[j && j.bili_mode] || '—';
  return {
    text: '压缩模式：' + lab,
    title: j && j.running ? '选择压缩策略（应用立即生效）'
      : '重试代理未启动：开启压缩需先启动代理（关闭可直接记住）',
  };
}

/** 重试配置按钮文案。 */
export function retryCfgFmt(c) {
  if (!c) return '重试配置：—';
  const n = c.max_attempts > 0 ? c.max_attempts + '次' : '无限';
  const t = c.max_retry_seconds > 0 ? c.max_retry_seconds + 's' : '无限';
  const b = c.backoff_enabled === false ? '关' : '开';
  return `重试配置：上限 ${n} ｜ 时长 ${t} ｜ 退避 ${b} ｜ 封顶 ${c.max_backoff_seconds}s`;
}

export const RETRY_CFG_TITLE = '编辑 429/5xx 重试策略（保存即热生效，无需重启代理）';

// bili 压缩配置弹窗的两张模式卡：[值, 标题, 副标, 说明]
export const HR_CARDS = [
  ['on', '开启压缩', '模型驱动分层压缩', '收益: tier-1/2/3 分层蒸馏（可逆，decompress 可恢复原文），子代理独立压缩命名空间，缓存友好设计（健康线 95-97% 命中）\n减益: 需 Node >=22 + npm install -g billion-context；压缩调用占少量 token（健康线 <=2%）'],
  ['off', '关闭压缩', '不启动 bili', '收益: 零额外内存、零冷启动等待\n减益: 无任何压缩收益，流量原样过重试代理'],
];
export const HR_NOTE = '注: 签名 thinking 块逐字节透传（签名校验要求），主会话该部分不可压缩；'
  + '收益主要来自子代理（独立压缩命名空间）与工具输出（95% 紧急截断）。';

// ---- 用量统计（/api/usage/summary）----

const U_COLORS = ['#4e8fd0', '#43a06e', '#c9873a', '#c75d68', '#7a68c9', '#4fa8b8', '#b0689e', '#8a9a3e'];

/** 模型名稳定排序后按序分配颜色（同一模型在所有视图同色）。返回 [[模型, 颜色], …]。 */
export function uColor(models) {
  return Object.keys(models || {}).sort().map((m, i) => [m, U_COLORS[i % U_COLORS.length]]);
}

// 柱子按用量高度取色（用户要求「越高越鲜艳，比如蓝->红」）：r∈[0,1]，0=蓝(220°) → 1=深红(0°)，
// 高度越高色相越暖、明度越深
export function heatColor(r) {
  r = Math.max(0, Math.min(1, r));
  const hue = 220 - 220 * r;
  const light = 58 - 14 * r;
  return `hsl(${hue.toFixed(0)},72%,${light.toFixed(0)}%)`;
}

/** 用量图的档位 → 标题与 x 轴刻度间隔。 */
export function usageMeta(range) {
  const title = range === 'hour' ? '当日 Token 用量（输入+输出，按小时）'
    : ('Token 用量（输入+输出，近 ' + (range === '7d' ? '7' : '30') + ' 日）');
  const labelEvery = range === 'hour' ? 2 : (range === '30d' ? 5 : 1);
  return { title, labelEvery };
}

/**
 * 用量统计视图数据：j = /api/usage/summary 的回包 {keep_days, total: {模型: [请求, 输入, 输出]}, items: [{key, label, models}]}。
 * 返回 {keep, totals: [[键, 值] ×3], legend: {hasData, gradient}, title, hasCols, cols: [{title, segs, empty}],
 *       xs: [{label}], table: {rows: [{m, color, req, inT, outT, tot}], hasRows}}。
 */
export function usageView(j, range) {
  const items = j.items || [];
  const tot = j.total || {};
  let tReq = 0, tIn = 0, tOut = 0;
  for (const v of Object.values(tot)) { tReq += v[0]; tIn += v[1]; tOut += v[2]; }
  const meta = usageMeta(range);
  const gradient = `linear-gradient(90deg,${heatColor(0)},${heatColor(.33)},${heatColor(.66)},${heatColor(1)})`;
  // 柱状图：堆叠柱，每柱=item（小时/日），段=模型 tokens(in+out)；段色按柱用量高度取热度色，
  // 模型区分在悬浮明细里给
  const tots = items.map((it) => {
    let n = 0;
    for (const v of Object.values(it.models)) n += v[1] + v[2];
    return n;
  });
  const max = tots.reduce((a, b) => (b > a ? b : a), 0);
  const cols = items.map((it, idx) => {
    const colC = heatColor(max ? tots[idx] / max : 0);
    const segs = [];
    for (const [m] of uColor(it.models)) {
      const v = it.models[m];
      const tk = v[1] + v[2];
      if (!tk) continue;
      segs.push({ h: max ? Math.max(2, Math.round(tk / max * 100)) : 0, bg: colC });
    }
    let title = '';
    if (tots[idx]) {
      let reqN = 0, tin = 0, tout = 0, tip = '';
      for (const [m, v] of Object.entries(it.models)) {
        if (!v[0] && !v[1] && !v[2]) continue;
        reqN += v[0]; tin += v[1]; tout += v[2];
        tip += `\n${m}：输入 ${tok(v[1])} / 输出 ${tok(v[2])}`;
      }
      title = `${it.key}　请求 ${reqN} 次　输入 ${tok(tin)}　输出 ${tok(tout)}${tip}`;
    }
    return { title, segs, empty: !tots[idx] };
  });
  const xs = items.map((it, idx) => ({ label: idx % meta.labelEvery === 0 ? it.label : '' }));
  const tableRows = uColor(tot).map(([m, color]) => {
    const v = tot[m];
    return { m, color, req: fnum(v[0]), inT: tok(v[1]), outT: tok(v[2]), tot: tok(v[1] + v[2]) };
  });
  return {
    keep: j.keep_days,
    totals: [['请求数', fnum(tReq)], ['输入 tokens', tok(tIn)], ['输出 tokens', tok(tOut)]],
    legend: { hasData: !!items.length, gradient },
    title: meta.title,
    hasCols: !!cols.length,
    cols,
    xs,
    table: { rows: tableRows, hasRows: !!tableRows.length },
  };
}
