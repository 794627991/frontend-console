// 日志查看器的纯逻辑：虚拟列表滚动映射、行文本高亮。组件与控制器（logviewer-ctl.js）与单测共用。
// 不碰 DOM 结构（只读传入对象的属性）；不依赖 core/util.js（它顶层碰界面）。

export const HIST_ROW_H = 18;
export const HIST_BUF = 10;
export const HIST_PAGE = 200;
export const HIST_CACHE_MAX = 5000;
export const MAX_SCROLL_H = 10000000;
export const RES_ROW_H = 20;   // 搜索结果列表虚拟行高（单行省略，title 看全文）
// 结果列表滚动高度上限：命中 × 20px 超 Chrome ~33.5M px 时浏览器会钳制滚动条，
// 尾部命中滚不到、跳转落错位。超限时改用线性缩放映射（同主视图 MAX_SCROLL_H 方案），
// 滚动条始终可达任意命中，无失真。
export const RES_MAX_H = 10000000;
export const RES_WIN = 100000;   // 窗口缓存条数（约 10-18MB，滚 1/20 个列表才换窗）

/** 与 core/util.js 的 esc 同一套转义（纯函数版，避免顶层碰界面）。 */
export function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// scrollTop → 命中序号（超限缩放：末页可达映射，同 logScrollToRow 语义）
export function resScrollToHit(conn, scrollTop) {
  const ls = conn.logState;
  const naturalH = ls.searchTotal * RES_ROW_H;
  if (naturalH <= RES_MAX_H) return Math.floor(scrollTop / RES_ROW_H);
  const innerH = RES_MAX_H;
  const viewH = conn.searchResults.clientHeight;
  const maxScroll = innerH - viewH;
  const maxHit = Math.max(0, ls.searchTotal - Math.ceil(viewH / RES_ROW_H));
  if (maxScroll <= 0) return 0;
  return Math.min(maxHit, Math.floor(scrollTop / maxScroll * maxHit));
}
// 命中序号 → scrollTop（缩放模式末尾 1 屏共享底部：序号钳到 maxHit 再映射，防越界）
export function resHitToScroll(conn, hit) {
  const ls = conn.logState;
  const naturalH = ls.searchTotal * RES_ROW_H;
  if (naturalH <= RES_MAX_H) return hit * RES_ROW_H;
  const viewH = conn.searchResults.clientHeight;
  const maxScroll = RES_MAX_H - viewH;
  const maxHit = Math.max(0, ls.searchTotal - Math.ceil(viewH / RES_ROW_H));
  const h = Math.min(hit, maxHit);
  if (maxHit <= 0) return 0;
  return Math.floor(h / maxHit * maxScroll);
}

// scrollTop → 行号（缩放末页可达映射）
export function logScrollToRow(conn, scrollTop) {
  const ls = conn.logState;
  if (!ls.scaled) return Math.floor(scrollTop / HIST_ROW_H);
  const innerH = Math.min(ls.total * HIST_ROW_H, MAX_SCROLL_H);
  const viewH = conn.vlist.clientHeight;
  const maxScroll = innerH - viewH;
  const maxRow = Math.max(0, ls.total - Math.ceil(viewH / HIST_ROW_H));
  if (maxScroll <= 0) return 0;
  return Math.min(maxRow, Math.floor(scrollTop / maxScroll * maxRow));
}
// 行号 → scrollTop
export function logRowToScroll(conn, row) {
  const ls = conn.logState;
  if (!ls.scaled) return row * HIST_ROW_H;
  const innerH = Math.min(ls.total * HIST_ROW_H, MAX_SCROLL_H);
  const viewH = conn.vlist.clientHeight;
  const maxScroll = innerH - viewH;
  const maxRow = Math.max(0, ls.total - Math.ceil(viewH / HIST_ROW_H));
  if (maxRow <= 0) return 0;
  return Math.floor(row / maxRow * maxScroll);
}

// 行文本转 HTML：先在原始文本上找命中区间（大小写不敏感），逐段 esc 后拼 mark——
// 不在 esc 后的文本上匹配，避免用户搜实体片段（如 "lt;"、"amp;"）错切 HTML 实体
export function hlSearchText(text, q) {
  if (!q) return esc(text);
  const lowText = (text || '').toLowerCase(), lowQ = q.toLowerCase();
  if (!lowQ) return esc(text);
  const ranges = [];
  let pos = 0, i;
  while ((i = lowText.indexOf(lowQ, pos)) !== -1) {
    ranges.push([i, i + q.length]);
    pos = i + q.length;
  }
  if (!ranges.length) return esc(text);
  let out = '', last = 0;
  for (const [s, e] of ranges) {
    out += esc(text.slice(last, s)) + '<mark class="hl-hit">' + esc(text.slice(s, e)) + '</mark>';
    last = e;
  }
  return out + esc(text.slice(last));
}
