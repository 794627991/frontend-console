// ============================================================
// 内置网页面板的纯逻辑：地址规整、导航栈取值、收藏/会话净化、缩放键。
// 全部无 DOM、无副作用——控制器与 React 组件共用，也供单测直接调用。
// ============================================================

// 面板展示用的短地址：去掉协议与末尾斜杠，保留查询串。
// 解析失败（about:blank、空串等非 URL）原样返回，由调用方决定怎么显示。
export function webShortUrl(u) {
  try {
    const x = new URL(u);
    return (x.host + x.pathname).replace(/\/$/, '') + (x.search || '');
  } catch (_) { return u; }
}

// 地址栏输入 → 可导航地址。
// file:/javascript:/data:/vbscript: 显式拦截（返回 '' 由调用方给可见反馈）；
// 已知 scheme 原样放行；localhost:8080 这类「形似 scheme」的主机:端口
// 仍走补全。
export function webNormUrl(s) {
  s = String(s || '').trim();
  if (!s) return '';
  if (/^(file|javascript|data|vbscript):/i.test(s)) return '';
  if (/^(https?|about|mailto|ftp|ws|wss):/i.test(s)) return s;
  return 'http://' + s;    // 内部站点多为 http 裸主机名——缺省补 http
}

// 栈顶取值（跳过脏 about:blank——旧会话可能已把休眠产生的 about:blank
// 存进 web-session，唤醒/恢复不能落在它上面）。会顺带把游标压到有效项。
export function webNavTop(c) {
  while (c._nav.idx >= 0 && c._nav.stack[c._nav.idx] === 'about:blank')
    c._nav.idx--;
  return c._nav.idx >= 0 ? c._nav.stack[c._nav.idx] : '';
}

export function mkNav() { return { stack: [], idx: -1 }; }
export function mkUi() { return { reader: false, zoom: 1 }; }

export function webHostOf(url) {
  try { return new URL(url).host; } catch (_) { return ''; }
}

// 站点缩放按 host 记忆（key 随 host 变）
const ZOOM_KEY = 'web-zoom:';
export function zoomKey(host) { return ZOOM_KEY + host; }
export function clampZoom(z) {
  const n = Number(z);
  if (!isFinite(n)) return 1;
  return Math.min(2, Math.max(0.5, n));   // 与旧滚轮路径同一口径（乘出来多少都钳到 0.5–2）
}

// ---- 会话（导航栈）净化 ----
// 过滤脏 about:blank、钳制游标、限长 50；输入不是数组一律当空。
export function sanitizeSession(raw) {
  if (!raw || !Array.isArray(raw.stack)) return null;
  const stack = raw.stack.filter(x => typeof x === 'string'
    && x !== 'about:blank').slice(0, 50);
  const idx = stack.length
    ? Math.min(Math.max(0, raw.idx | 0), stack.length - 1) : -1;
  return { stack, idx };
}

export function emptySession() { return { stack: [], idx: -1 }; }

// ---- 收藏净化 ----
// 非数组/元素缺 url 的畸形历史值必须校验：原样返回会让上层 .map/.splice
// 抛错，收藏功能整体静默失效且永不自愈。
export function sanitizeFavs(raw) {
  if (!Array.isArray(raw)) return null;
  return raw.filter(x => x && typeof x === 'object' && typeof x.url === 'string');
}

export const FAVS_MAX = 100;
export const NOTE_MAX = 100;

export function isStarred(favs, url) {
  return !!(url && Array.isArray(favs) && favs.some(f => f.url === url));
}

// 写回备注：留空即清除该字段。返回是否命中（没命中不落盘）。
export function applyNote(favs, idx, val) {
  const f = favs && favs[idx];
  if (!f) return false;
  const note = String(val || '').trim().slice(0, NOTE_MAX);
  if (note) f.note = note; else delete f.note;
  return true;
}

// ---- 弹层定位（纯计算，不碰 DOM）----
// 锚点/菜单尺寸/视口经参数传入。工具条贴着窗口顶部，锚点上方永远放不下；首帧
// 菜单只有一行「读取中」，先试上方的判定会误判 → 默认向下，只有下方确实放
// 不下且上方放得下才向上；两边都放不下时钳在视口底边（与收藏/密码菜单一致）。
export function menuPos(a, menuH, vw, vh, gap, edge) {
  gap = gap == null ? 6 : gap;
  edge = edge == null ? 8 : edge;
  const below = a.bottom + gap;
  const fitsBelow = below + menuH <= vh - edge;
  const above = a.top - menuH - gap;
  const fitsAbove = above >= edge;
  let top;
  if (fitsBelow) top = below;
  else if (fitsAbove) top = above;
  else top = Math.max(edge, vh - menuH - edge);
  return { right: Math.max(8, vw - a.right - 4), top };
}

// 候选弹层（选择式填充）：锚在 webview 的视口矩形 wr 内，info.rect 是 guest 里的
// 相对矩形（相对 wr 左上角）；先放下方，放不下翻到上方（都不钳到视口外）。
export function sugPos(wr, r, pw, ph, vw, vh) {
  const rx = Number(r && r.left) || 0;
  const ry = Number(r && r.top) || 0;
  const rh = Number(r && r.height) || 0;
  let left = wr.left + rx;
  let top = wr.top + ry + rh + 6;
  left = Math.max(8, Math.min(left, vw - pw - 8));
  if (top + ph > vh - 8) {
    const above = wr.top + ry - ph - 6;
    top = Math.max(8, above);
  }
  return { left, top };
}

// 面板标题：空串回落「网页」，截断 24 字
export function panelLabel(text) {
  return (String(text || '').trim() || '网页').slice(0, 24);
}

// 收藏条目的展示名：备注 > 标题 > 短网址
export function favLabel(f) {
  return f.note || f.title || webShortUrl(f.url);
}

// 密码站点的展示串（去掉协议）
export function siteText(origin) {
  return String(origin || '').replace(/^https?:\/\//, '');
}
