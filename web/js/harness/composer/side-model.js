// 会话列表的分组与折叠：纯函数，不碰 DOM。列表怎么画在 side.jsx。
const CLOSED_PREFIX = 'hg-grp:';
const CLOSED_SUFFIX = ':closed';

/** 列出哪些会话、按什么分组。团队成员的会话不列（它们在标题行的成员 tab 条上）；kw 是搜索词，按标题与目录筛
 *  （不分大小写）。按项目目录的最后一段分组；当前会话（cur）永远置顶——所在组排在最前、它在组内排第一；
 *  其余按活跃度排：在跑的会话排在前面、按本轮起跑时刻（见 keyOf——busy 时 last_active 随每行输出变，
 *  拿它排会来回跳），空闲的按最近活跃。
 *  返回 [[组名, { items, latest, cwd }], …]；不改传进来的列表与其中每一项。假值的条目跳过。
 *  prev 是上一次分组的结果：某个组留得下的会话（同一批、同一个顺序）和目录都没变，那一条 [组名, 组] 原样交回去
 *  ——盯它的组件按引用认「没变」就不重画（搜索词改了、这个组里留下的会话没变时就是这样）。 */
export function sideGroups(list, kw, prev, cur) {
  const k = String(kw || '').trim().toLowerCase();
  const items = (Array.isArray(list) ? list : []).filter((s) => !!s && !s.team_root && (!k ||
    String(s.title || '').toLowerCase().includes(k) || String(s.cwd || '').toLowerCase().includes(k)));
  const isCur = (s) => !!cur && s.sid === cur;
  const curGrp = (g) => g.items.some(isCur);
  const groups = new Map();
  for (const s of items) {
    // 末尾的目录分隔符不算一段（盘符根目录「D:\」、补在结尾的斜杠）：归到有名字的那个组，不是「没有目录」
    const proj = String(s.cwd || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop() || '~';
    let g = groups.get(proj);
    if (!g) { g = { items: [], latest: 0, cwd: s.cwd || '' }; groups.set(proj, g); }
    g.items.push(s);
    if ((s.last_active || 0) > g.latest) g.latest = s.last_active;
  }
  for (const g of groups.values()) g.items.sort((a, b) => (isCur(b) ? 1 : 0) - (isCur(a) ? 1 : 0) || keyOf(b) - keyOf(a));
  const was = new Map();
  if (Array.isArray(prev)) for (const it of prev) if (it && it[0]) was.set(it[0], it);
  return [...groups.entries()].sort((a, b) => ((curGrp(b[1]) ? 1 : 0) - (curGrp(a[1]) ? 1 : 0)) ||
    (keyOf(b[1].items[0]) - keyOf(a[1].items[0]))).map(([proj, g]) => {
    const old = was.get(proj);
    return old && sameGrp(old[1], g) ? old : [proj, g];
  });
}

/** 排序键：在跑的会话排在空闲的之前，彼此按本轮起跑时刻（busy_since）；空闲的按 last_active。
 *  busy 时后端每读到一行输出就刷 last_active，拿它排几个在跑的会话来会换位——改用起跑时刻，整轮不变。 */
function keyOf(s) {
  return (s.busy ? 1e15 : 0) + (s.busy ? (s.busy_since || s.last_active || 0) : (s.last_active || 0));
}

/** 上一次的组和这一次的组是不是同一批会话（同一个顺序）、同一个目录。latest 由会话决定，不用比。 */
function sameGrp(a, g) {
  const ai = a && a.items;
  return !!ai && a.cwd === g.cwd && ai.length === g.items.length && ai.every((x, i) => x === g.items[i]);
}

/** 折叠着的组（记在 localStorage，页面重开还在）。单会话的组同样可折。 */
export function closedGrps() {
  const out = new Set();
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.startsWith(CLOSED_PREFIX) && key.endsWith(CLOSED_SUFFIX) && localStorage.getItem(key) === '1')
        out.add(key.slice(CLOSED_PREFIX.length, key.length - CLOSED_SUFFIX.length));
    }
  } catch (_) {}
  return out;
}

export function setGrpClosed(proj, closed) {
  const key = CLOSED_PREFIX + proj + CLOSED_SUFFIX;
  try { closed ? localStorage.setItem(key, '1') : localStorage.removeItem(key); } catch (_) {}
}
