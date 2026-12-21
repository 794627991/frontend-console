// 日志查看器的控制器与行为（纯 JS，不拼界面结构）。React 组件（log-viewer.jsx）订阅这里的仓库按状态画，
// 单测直接加载这里的函数真跑。滚动映射、高亮等纯函数在 log-viewer-pure.js。
//
// 渲染相关的几份状态（行窗口、搜索结果窗口、状态条、搜索计数、分栏显隐）也不直接写 DOM：写进 logState 的
// 字段，再经 lvSync 落进仓库让组件重画。DOM 引用（vlist / searchResults / 输入框等）由组件挂载后挂到 conn 上。
import { activePortId, connections, esc, fmtTs, set_activePortId, showBanner, sortKeyFn, termArea } from '../core/util.js';
import { removeConn, runTabDisposed, switchTab, takeTabBack, tabSignal } from '../core/tabs.js';
import { guard } from '../core/guard.js';
import { raf } from '../core/raf.js';
import { vSplitter } from '../core/splitter.js';
import { interval, timeout } from '../core/timers.js';
import { createStore } from '../core/store.js';
import { refreshGlobalStatus, refreshSidebar } from '../term/sidebar.js';
import {
  HIST_ROW_H, HIST_BUF, HIST_PAGE, HIST_CACHE_MAX, MAX_SCROLL_H, RES_ROW_H, RES_MAX_H, RES_WIN,
  resScrollToHit, resHitToScroll, logScrollToRow, logRowToScroll, hlSearchText,
} from './log-viewer-pure.js';

export {
  HIST_ROW_H, HIST_BUF, HIST_PAGE, HIST_CACHE_MAX, MAX_SCROLL_H, RES_ROW_H, RES_MAX_H, RES_WIN,
  resScrollToHit, resHitToScroll, logScrollToRow, logRowToScroll, hlSearchText,
};

/** 状态条、行窗口、搜索结果窗口、计数、分栏的渲染快照。 */
function lvSnapshot(ls) {
  return {
    status: ls.status || '',
    innerH: ls.innerH || 0,
    vpTop: ls.vpTop || 0,
    viewRows: ls.viewRows || [],
    paneShown: !!ls.paneShown,
    searchCountText: ls.searchCountText || '',
    searchCountHtml: ls.searchCountHtml || '',
    searchIdx: ls.searchIdx || 0,
    flashRow: ls.flashRow == null ? -1 : ls.flashRow,
    resSpacerH: ls.resSpacerH || 0,
    resTop: ls.resTop || 0,
    resRows: ls.resRows || [],
    focusSeq: ls.focusSeq || 0,
    selectSeq: ls.selectSeq || 0,
  };
}

function lvSync(conn) {
  if (conn && conn._lvStore) conn._lvStore.set(lvSnapshot(conn.logState));
}

/** 建 conn.logState、两个过期凭据与渲染仓库（buildLogViewer 建连接时调一次）。 */
function initLogViewer(conn, path) {
  conn.logState = {
    name: path, total: 0, scaled: false, rows: new Map(),
    renderedStart: -1, renderedEnd: -1,
    searchQ: '', searchExcludeQ: '', searchIdx: 0, curRow: -1,
    // 搜索结果：稀疏窗口缓存（命中序号→行对象），只留浏览位置附近 RES_WIN 条；
    // 总数 searchTotal 撑满滚动条，缺口按序号向后端精准回载，无上限无损失
    resultData: {}, resWinStart: 0, resWinEnd: 0, searchTotal: 0,
    resRenderStart: -1, resRenderEnd: -1,
    status: '正在索引…', innerH: 0, vpTop: 0, viewRows: [], paneShown: false,
    searchCountText: '', searchCountHtml: '', resSpacerH: 0, resTop: 0, resRows: [], flashRow: -1,
  };
  // 哪一趟还作数：搜索、可视区渲染各一个。每个标签页只建这一个、引用不再换：在途的请求回来时
  // 认的是它，换了一个新的，旧请求手里的号就可能撞上新号的
  conn.logState.searchReq = guard(tabSignal(conn));
  conn.logState.renderReq = guard(tabSignal(conn));
  conn._lvStore = createStore(lvSnapshot(conn.logState));
}

function setSearchCount(conn, text) {
  conn.logState.searchCountText = text || '';
  conn.logState.searchCountHtml = text ? esc(text) : '';
  lvSync(conn);
}
function setSearchCountHtml(conn, html) {
  conn.logState.searchCountHtml = html;
  lvSync(conn);
}

/** 展开 / 折叠查找分栏；展开时等分栏真正显示出来（有了高度）再按新尺寸重算结果窗口，并把焦点交给关键字框。 */
function toggleLogSearchPane(conn, show) {
  const ls = conn.logState;
  ls.paneShown = !!show;
  if (show) {
    // 分栏还藏在 display:none 里时 clientHeight=0，此刻算出来的窗口只有十几行、底下空白。
    // 先让这拍提交上去，下一帧再量
    ls.resRenderStart = -1; ls.resRenderEnd = -1;
    ls.focusSeq = (ls.focusSeq || 0) + 1;
    lvSync(conn);
    if (ls.searchTotal) raf(() => renderLogResults(conn), tabSignal(conn));
    return;
  }
  lvSync(conn);
}

/** 把焦点交给关键字框（select 为真时全选）：交给组件在提交后执行，收起状态下的隐藏元素点不动。 */
function focusSearchInput(conn, select) {
  const ls = conn.logState;
  ls.focusSeq = (ls.focusSeq || 0) + 1;
  if (select) ls.selectSeq = ls.focusSeq;
  lvSync(conn);
}

/** 工具栏按钮（搜索 / 顶部 / 底部）。 */
function onToolbarAction(conn, act) {
  if (act === 'search') {
    toggleLogSearchPane(conn, true);
    focusSearchInput(conn, true);
  } else if (act === 'top') {
    if (conn.vlist) conn.vlist.scrollTop = 0;
  } else if (act === 'bottom') {
    if (conn.vlist && conn.vlistInner) conn.vlist.scrollTop = conn.vlistInner.offsetHeight;
  }
}

/** 主视图滚动：50ms 节流后重画可视区切片。 */
function onVlistScroll(conn) {
  if (conn._scrollTimer) return;
  conn._scrollTimer = timeout(() => {
    conn._scrollTimer = null;
    renderLogSlice(conn);
  }, 50, tabSignal(conn));
}

/** 关键字框回车。 */
function onSearchEnter(conn) { doLogSearch(conn); }
/** 关键字框内容变化：清空即复位整个搜索状态。 */
function onSearchInput(conn, value) {
  if (!String(value || '').trim() && conn.logState.searchQ) resetLogSearch(conn);
}
/** 折叠按钮。 */
function onCollapseClick(conn) {
  toggleLogSearchPane(conn, !conn.logState.paneShown);
}

/** 跳到第 N 个匹配（回车触发）。 */
function onJumpKeyDown(conn, e) {
  if (!e || e.key !== 'Enter' || (e.nativeEvent && e.nativeEvent.isComposing)) return;
  e.preventDefault();
  const ls = conn.logState;
  const n = parseInt(conn.jumpInput.value, 10);
  if (!ls.searchQ || !ls.searchTotal) { showBanner('请先搜索（查找全部）再跳转'); return; }
  if (ls.searching) { showBanner('搜索进行中，请稍候'); return; }
  if (!n || n < 1 || n > ls.searchTotal) {
    showBanner('请输入 1 - ' + ls.searchTotal.toLocaleString() + ' 之间的序号');
    return;
  }
  ls.searchIdx = n - 1;
  // 结果列表滚到该序号（缩放模式经 resHitToScroll 映射，超 Chrome 上限不失真）
  if (conn.searchResults) conn.searchResults.scrollTop = resHitToScroll(conn, n - 1);
  ls.resRenderStart = -1; ls.resRenderEnd = -1;
  renderLogResults(conn);
  highlightLogSearchResult(conn, ls.searchIdx);
  // 主视图同步跳转（窗口缓存命中则立即，否则回载后跳）
  const l = ls.resultData[ls.searchIdx];
  if (l) jumpToLogRow(conn, l.row, l.row);
  else {
    resEnsureRange(conn, ls.searchIdx);
    waitResHitThenJump(conn, ls.searchIdx);
  }
}

/** 点中一条搜索结果：高亮它并把主视图跳过去。 */
function onResultClick(conn, idx, row) {
  const ls = conn.logState;
  ls.searchIdx = idx;
  jumpToLogRow(conn, row, row);
  highlightLogSearchResult(conn, idx);
}

// 输入框清空：复位整个搜索状态（染色/列表/计数/高亮/跳转框）。先作废在途的那一趟——
// 清空取消不了请求，它的响应回来会把旧词的结果复活
function resetLogSearch(conn) {
  const ls = conn.logState;
  ls.searchReq.revoke();
  ls.searching = false;
  ls.searchQ = ''; ls.searchExcludeQ = ''; ls.searchIdx = 0; ls.searchTotal = 0;
  ls.resultData = {}; ls.resWinStart = 0; ls.resWinEnd = 0;
  if (ls.resPending) ls.resPending.clear();
  ls.curRow = -1;
  ls.flashRow = -1;
  ls.resRenderStart = -1; ls.resRenderEnd = -1;
  ls.resRows = []; ls.resSpacerH = 0; ls.resTop = 0; ls.searchCountText = ''; ls.searchCountHtml = '';
  ls.renderedStart = -1; ls.renderedEnd = -1;
  lvSync(conn);
  renderLogSlice(conn);
}

// 打开日志：建索引 + 初始化虚拟列表
async function openLogInViewer(conn) {
  const ls = conn.logState;
  ls.rows = new Map();
  ls.renderedStart = -1; ls.renderedEnd = -1;
  ls.searchQ = ''; ls.searchExcludeQ = ''; ls.resultData = {}; ls.searchIdx = 0;
  ls.searchTotal = 0; ls.resWinStart = 0; ls.resWinEnd = 0; ls.curRow = -1;
  ls.searchReq.revoke(); ls.searching = false;   // 作废在途搜索
  ls.resRenderStart = -1; ls.resRenderEnd = -1;
  ls.resRows = []; ls.resSpacerH = 0; ls.resTop = 0; ls.searchCountText = ''; ls.searchCountHtml = '';
  if (conn.searchInput) conn.searchInput.value = '';
  if (conn.vlist) conn.vlist.scrollTop = 0;
  ls.status = '正在索引…';
  lvSync(conn);
  try {
    const r = await fetch('/api/log_count?name=' + encodeURIComponent(ls.name));
    const j = await r.json();
    // 索引期间用户可能已关闭此日志 tab 或切到别的 tab，校验当前 conn 仍存活
    if (connections[conn.portId] !== conn) return;
    if (!j.ok) { ls.status = '错误：' + (j.err || ''); lvSync(conn); return; }
    ls.total = j.total;
    const naturalH = ls.total * HIST_ROW_H;
    ls.scaled = naturalH > MAX_SCROLL_H;
    ls.innerH = Math.min(naturalH, MAX_SCROLL_H);
    ls.viewRows = []; ls.vpTop = 0;
    ls.status = `共 ${ls.total.toLocaleString()} 行` + (ls.scaled ? ' · 缩放模式' : '');
    lvSync(conn);
    // 外部传入 gotoLine（大文件跳转降级到此）：与已打开去重分支走同一个 gotoLogLine。
    // 滚动区的内容高度是上面这一拍才交给组件的，提交之前滚动上限是 0，现在写 scrollTop
    // 会被钳掉、之后再没有人滚——推到下一帧。有行定位时这一拍也不画首屏：画了就是先
    // 闪一下文件开头再跳走
    const gotoLine = conn.gotoLine > 0 && conn.gotoLine <= ls.total ? conn.gotoLine : 0;
    if (gotoLine) conn.gotoLine = 0;
    else renderLogSlice(conn);
    if (gotoLine) raf(() => gotoLogLine(conn, gotoLine), tabSignal(conn));
    syncOpenLogs();  // 索引完成，带 total 再同步一次
  } catch(e) { if (connections[conn.portId] === conn) { ls.status = '加载失败：' + e; lvSync(conn); } }
}

// 行定位统一入口（索引完成消费 + 已打开去重分支复用）——滚动到
// 目标行、闪烁标记、状态条"已定位"提示存活 3.2s。索引未完成（total=0）
// 时挂 conn.gotoLine 等索引回调消费
function gotoLogLine(conn, line) {
  const ls = conn.logState;
  if (!ls || !ls.total) { conn.gotoLine = line; return; }   // 索引未完，挂起
  if (line <= 0 || line > ls.total) return;
  if (conn.vlist) conn.vlist.scrollTop = logRowToScroll(conn, line - 1);
  ls._pendingFlash = line - 1;   // flash 由 renderLogSlice 渲染落地拍消费
  renderLogSlice(conn);
  // 兜底：目标行本就在渲染区间（scrollTop 未变）时 renderLogSlice
  // 区间相同 early return，渲染拍不来——250ms 后补一拍（渲染拍先到则
  // _pendingFlash 已置空，这里自然跳过）
  timeout(() => {
    if (connections[conn.portId] !== conn || ls._pendingFlash == null) return;
    const f = ls._pendingFlash;
    if (f >= ls.renderedStart && f < ls.renderedEnd) {
      ls._pendingFlash = null;
      startFlash(conn, f);
    }
  }, 250, tabSignal(conn));
  // renderLogSlice 是 async：文案等首拍落地（80ms）再刷；跨区间 fetch 期间
  // 显示区间还是旧值，但 scroll→renderLogSlice 完成后会带 _locNote 重拼兜底
  conn._locNote = '已定位第 ' + line + ' 行';
  timeout(() => { if (connections[conn.portId] === conn) refreshLogStatus(conn); }, 80, tabSignal(conn));
  timeout(() => {
    if (connections[conn.portId] !== conn) return;
    conn._locNote = '';
    refreshLogStatus(conn);
  }, 3200, tabSignal(conn));
}

function startFlash(conn, row) {
  const ls = conn.logState;
  ls.flashRow = row;
  lvSync(conn);
  timeout(() => {
    if (ls.flashRow === row) { ls.flashRow = -1; lvSync(conn); }
  }, 2600, tabSignal(conn));
}

// 确保区间已加载
async function ensureLogRange(conn, start, end) {
  const ls = conn.logState;
  start = Math.max(0, start); end = Math.min(ls.total, end);
  const missing = [];
  let i = start;
  while (i < end) {
    if (ls.rows.has(i)) { i++; continue; }
    let j = i;
    while (j < end && !ls.rows.has(j)) j++;
    missing.push([i, j]); i = j;
  }
  const fetches = [];
  for (const [s, e] of missing) {
    for (let k = s; k < e; k += HIST_PAGE) {
      const off = k, lim = Math.min(HIST_PAGE, e - k);
      fetches.push(
        fetch('/api/log_page?name=' + encodeURIComponent(ls.name) + '&offset=' + off + '&limit=' + lim)
          .then(r => r.json()).then(j => {
            if (j.ok) (j.lines || []).forEach((l, idx) => ls.rows.set(off + idx, l));
          }).catch(() => {})
      );
    }
  }
  if (fetches.length) await Promise.all(fetches);
}

// 渲染可视区切片
async function renderLogSlice(conn) {
  const ls = conn.logState;
  if (!ls.name || !ls.total) return;
  const vlist = conn.vlist;
  if (!vlist) return;
  const scrollTop = vlist.scrollTop;
  const viewH = vlist.clientHeight;
  const startRow = Math.max(0, logScrollToRow(conn, scrollTop));
  const viewportRows = Math.ceil(viewH / HIST_ROW_H);
  const renderStart = startRow;
  const endRow = Math.min(ls.total, startRow + viewportRows + HIST_BUF);
  if (renderStart === ls.renderedStart && endRow === ls.renderedEnd) return;
  const mine = ls.renderReq.claim();
  await ensureLogRange(conn, renderStart, endRow);
  if (!ls.renderReq.live(mine)) return;
  const rows = [];
  for (let r = renderStart; r < endRow; r++) {
    const l = ls.rows.get(r);
    if (!l) continue;
    const top = (r - renderStart) * HIST_ROW_H;
    const kc = l.tag === 'error' ? 'kw-error' : l.tag === 'warning' ? 'kw-warning' : (l.tag === 'info' || l.tag === 'comment') ? 'kw-info' : '';
    // 搜索关键字染色（ls.searchQ 存在时命中词 <mark>）；当前选中命中行额外高亮（ls.curRow）
    const text = hlSearchText(l.text || '', ls.searchQ || '');
    // 工具日志自带时间戳（外部纯文本 ts=0 不显示）
    const tsHtml = l.ts ? `<span class="hts">${fmtTs(l.ts)}</span>` : '';
    const html = `<span class="hrow">${r}</span>${tsHtml}<span class="htag">${esc(l.tag || '')}</span>${text}`;
    rows.push({ r, top, kc, cur: r === ls.curRow, title: l.text || '', html });
  }
  ls.viewRows = rows;
  ls.vpTop = scrollTop;
  ls.renderedStart = renderStart; ls.renderedEnd = endRow;
  if (ls.rows.size > HIST_CACHE_MAX) {
    const keepFrom = renderStart - HIST_CACHE_MAX / 2, keepTo = endRow + HIST_CACHE_MAX / 2;
    for (const k of ls.rows.keys()) { if (k < keepFrom || k > keepTo) ls.rows.delete(k); }
  }
  // 行定位闪烁——渲染落地这拍消费（跨区间 fetch 耗时不可预估，
  // 固定延时去挂 flash 会扑空：那时画着的还是旧区间，目标行不在里面）
  if (ls._pendingFlash != null) {
    const f = ls._pendingFlash;
    if (f >= renderStart && f < endRow) {
      ls._pendingFlash = null;
      startFlash(conn, f);
    }
  }
  refreshLogStatus(conn);
}

// 状态条统一刷新（renderLogSlice / 行定位挂载与清除共用）——
// _locNote（行定位提示，存活 3.2s 与闪烁同步）在这里拼接，避免直接
// textContent += 被 scroll→renderLogSlice 异步重写覆盖
function refreshLogStatus(conn) {
  const ls = conn.logState;
  ls.status = `共 ${ls.total.toLocaleString()} 行 · 显示 ${ls.renderedStart}-${ls.renderedEnd-1}` + (ls.scaled ? ' · 缩放' : '') + (conn._locNote ? ' · ' + conn._locNote : '');
  lvSync(conn);
}

// 跳到日志某行（居中）。curRow 指定时同时高亮该行（搜索结果点击/跳转用）
function jumpToLogRow(conn, row, curRow) {
  const ls = conn.logState;
  const innerH = Math.min(ls.total * HIST_ROW_H, MAX_SCROLL_H);
  const viewH = conn.vlist ? conn.vlist.clientHeight : 0;
  const viewportRows = Math.ceil(viewH / HIST_ROW_H);
  const startRow = Math.max(0, Math.min(ls.total - viewportRows, row - Math.floor(viewportRows / 2)));
  if (conn.vlist) conn.vlist.scrollTop = Math.max(0, Math.min(innerH - viewH, logRowToScroll(conn, startRow)));
  ls.renderedStart = -1; ls.renderedEnd = -1;
  if (typeof curRow === 'number' && curRow >= 0) {
    ls.curRow = curRow;
  }
  renderLogSlice(conn);
}

// 查找全部 → 底部分栏列命中行。稀疏窗口缓存 + 虚拟列表：
// - 总数 searchTotal 撑满滚动条（真实全量计数，分毫不差，无上限）
// - resultData 是命中序号→行对象的窗口缓存，只保留浏览位置附近 RES_WIN 条，
//   滚出窗口即丢弃；可视区缺哪段就按命中序号向后端精准回载（O(1) seek 毫秒级）
// - 上下翻、滚到任意位置都顺滑，内存恒定 ~RES_WIN 条
async function doLogSearch(conn) {
  const q = conn.searchInput.value.trim();
  const ex = (conn.searchExclude ? conn.searchExclude.value.trim() : '');
  const ls = conn.logState;
  if (!q || !ls.name) return;
  // 已有结果且查询未变（关键字+排除串都一致）→ 跳转下一个（窗口缓存可能未含该序号：先回载再跳）
  if (ls.searchTotal && ls.searchQ === q && ls.searchExcludeQ === ex) {
    ls.searchIdx = (ls.searchIdx + 1) % ls.searchTotal;
    const l = ls.resultData[ls.searchIdx];
    if (l) {
      jumpToLogRow(conn, l.row, l.row);
    } else {
      // 数据在途：发起回载并轮询等待（上限 3s），到货即跳——不静默丢跳
      resEnsureRange(conn, ls.searchIdx);
      waitResHitThenJump(conn, ls.searchIdx);
    }
    highlightLogSearchResult(conn, ls.searchIdx);
    return;
  }
  // 新搜索进行中（首扫 G 级文件要数秒）：请求取消不了，响应无条件写回会复活旧词结果，
  // 所以在途的那一趟交给下面的取号作废——当前输入成为最新请求。
  if (ls.searching) {
    if (ls.searchQ !== q || ls.searchExcludeQ !== ex) {
      ls.searching = false;
    } else {
      return;  // 同词重复回车：忽略，防并发重发全量扫描
    }
  }
  ls.searching = true;
  const mine = ls.searchReq.claim();
  const myInput = conn.searchInput.value.trim();
  toggleLogSearchPane(conn, true);
  setSearchCountHtml(conn, '<span class="spin">✳</span> 搜索中…');
  try {
    const r = await fetch('/api/log_search?name=' + encodeURIComponent(ls.name) + '&q=' + encodeURIComponent(q) + '&exclude=' + encodeURIComponent(ex) + '&limit=500');
    const j = await r.json();
    // 过期：被换词重搜、清空输入复位、打开别的日志作废了——什么都不动。「搜索中」归现在
    // 在途的那一趟管，这里摘掉的话它再回车就会并发重发全量扫描。
    if (!ls.searchReq.live(mine)) return;
    // 输入框改了词、排除框改了串，但没回车：结果对不上输入，丢掉。没有别的在途，「搜索中」
    // 摘掉——不摘它就一直转着
    if (conn.searchInput.value.trim() !== myInput
        || (conn.searchExclude ? conn.searchExclude.value.trim() : '') !== ex) {
      ls.searching = false;
      setSearchCount(conn, '');
      return;
    }
    ls.searching = false;
    if (!j.ok) { setSearchCount(conn, '失败：' + (j.err || '')); return; }
    if (connections[conn.portId] !== conn) return;  // 索引期间 tab 已关
    ls.searchQ = q; ls.searchExcludeQ = ex; ls.searchIdx = 0;
    ls.curRow = -1;  // 换词重搜：清上一词的命中行高亮
    ls.searchTotal = (typeof j.total === 'number' && j.total >= 0) ? j.total : (j.lines || []).length;
    // 窗口缓存初始化：首批 500 条从命中序号 0 开始
    ls.resultData = {};
    if (ls.resPending) ls.resPending.clear();
    ls.resWinStart = 0; ls.resWinEnd = 0;
    (j.lines || []).forEach((l, i) => { ls.resultData[i] = Object.assign({ hi: i }, l); });
    if (conn.searchResults) conn.searchResults.scrollTop = 0;
    ls.resRenderStart = -1; ls.resRenderEnd = -1;
    resEnsureRange(conn, 0);
    renderLogResults(conn);
    setSearchCount(conn, '命中 ' + ls.searchTotal.toLocaleString() + ' 处');
    // 主视图从此带关键字染色：强制重渲染当前可视区
    ls.renderedStart = -1; ls.renderedEnd = -1;
    if (ls.resultData[0]) { jumpToLogRow(conn, ls.resultData[0].row, ls.resultData[0].row); highlightLogSearchResult(conn, 0); }
    else renderLogSlice(conn);
  } catch(e) {
    // 过期的失败同样什么都不动：复位之后、新搜索还在途时，都不该冒出一条「失败」
    if (!ls.searchReq.live(mine)) return;
    ls.searching = false; setSearchCount(conn, '失败：' + e);
  }
}
// 确保命中序号 [s, s+RES_WIN) 内可视区附近的数据在窗口缓存里；缺段精准回载，
// 窗口外丢弃（换窗）。scroll 驱动，异步回载后自动重渲染。
// 换窗带滞回：中心 = floor(hitIdx/RES_WIN)*RES_WIN，浏览点离当前窗口中心
// 超过 RES_WIN/4 才换窗，避免在窗口边界来回滚时反复丢弃/回载抖动。
function resEnsureRange(conn, hitIdx) {
  const ls = conn.logState;
  if (!ls.searchTotal) return;
  const center = Math.floor(hitIdx / RES_WIN) * RES_WIN;
  const wantStart = Math.max(0, center - RES_WIN);
  const wantEnd = Math.min(ls.searchTotal, wantStart + RES_WIN * 3);
  const curCenter = (ls.resWinStart + Math.min(ls.resWinEnd, ls.resWinStart + RES_WIN * 3)) / 2;
  if (ls.resWinStart !== wantStart || ls.resWinEnd !== wantEnd) {
    // 已有窗口且浏览点仍在窗口内且偏离中心 < 半窗（窗口宽 3×RES_WIN）→ 不换（滞回）
    // 先判强制条件：可视/预载需求已越出窗口边界 → 必须扩窗/换窗，否则
    // hitIdx 落在 [resWinEnd-5, resWinEnd) 滞回带时回载响应被窗口过滤丢弃，
    // 渲染再触发回载 → 无限循环，可视区永久「加载中」。
    const needStart0 = Math.max(0, hitIdx - 500);
    const needEnd0 = Math.min(ls.searchTotal, hitIdx + 2000);
    const outOfWin = needStart0 < ls.resWinStart || needEnd0 > ls.resWinEnd;
    const inWin = hitIdx >= ls.resWinStart && hitIdx < ls.resWinEnd;
    const devi = Math.abs(hitIdx - curCenter);
    if (outOfWin || !inWin || devi > RES_WIN * 3 / 2 || ls.resWinEnd === 0) {
      ls.resWinStart = wantStart; ls.resWinEnd = wantEnd;
      // 丢弃窗口外缓存
      for (const k of Object.keys(ls.resultData)) {
        if (+k < wantStart || +k >= wantEnd) delete ls.resultData[k];
      }
    }
  }
  // 可视区 ± 预载区段
  const needStart = Math.max(0, hitIdx - 500);
  const needEnd = Math.min(ls.searchTotal, hitIdx + 2000);
  const missing = [];
  let i = needStart;
  while (i < needEnd) {
    if (ls.resultData[i] !== undefined) { i++; continue; }
    let j = i;
    while (j < needEnd && ls.resultData[j] === undefined) j++;
    missing.push([i, j]); i = j;
  }
  for (const [s, e] of missing) {
    // 后端单次上限 500：宽缺口按 500 切片；在途去重（resPending 段集合）
    for (let k = s; k < e; k += 500) {
      const segStart = k, segEnd = Math.min(e, k + 500);
      if (ls.resPending && ls.resPending.has(segStart)) continue;
      resFetchRange(conn, segStart, segEnd - segStart);
    }
  }
}
// 从后端按命中序号回载 [start, start+count) 到窗口缓存（异步，不阻塞滚动）
async function resFetchRange(conn, start, count) {
  const ls = conn.logState;
  if (!ls.searchQ) return;
  const myQ = ls.searchQ;  // 代次快照：回写前比对，防在途旧词响应污染新搜索
  const myEx = ls.searchExcludeQ || '';  // 排除串同做代次快照
  if (!ls.resPending) ls.resPending = new Set();
  ls.resPending.add(start);  // 在途标记：resEnsureRange 不重复发同段
  try {
    const r = await fetch('/api/log_search_page?name=' + encodeURIComponent(ls.name) + '&q=' + encodeURIComponent(myQ) + '&exclude=' + encodeURIComponent(myEx) + '&hit_start=' + start + '&count=' + count);
    const j = await r.json();
    ls.resPending.delete(start);
    if (!j.ok) return;
    if (ls.searchQ !== myQ || (ls.searchExcludeQ || '') !== myEx) return;  // 期间已换词/排除：丢弃
    // fetch 期间可能已换窗：只收下仍在窗口内的行
    (j.lines || []).forEach((l, i) => {
      const hi = start + i;
      if (ls.resWinStart <= hi && hi < ls.resWinEnd) ls.resultData[hi] = Object.assign({ hi }, l);
    });
    ls.resRenderStart = -1; ls.resRenderEnd = -1;
    renderLogResults(conn);
  } catch(e) {
    ls.resPending.delete(start);
  }
}
// 轮询等待某命中序号回载到窗口缓存后跳主视图（上限 3s，60ms 间隔）。
// 代次校验 + 去重：轮询前撤销上一个轮询器（ls._jumpTimer），轮询体校验
// searchQ/searchIdx 未被改变——3s 窗口内再回车会双轮询，后到者覆盖落点。
// 定时器挂在标签页的销毁信号上：关 tab 即停。
function waitResHitThenJump(conn, hitIdx) {
  const ls = conn.logState;
  if (ls._jumpTimer) { clearInterval(ls._jumpTimer); ls._jumpTimer = null; }
  const myQ = ls.searchQ, myEx = ls.searchExcludeQ || '', myIdx = hitIdx;
  const t0 = Date.now();
  ls._jumpTimer = interval(() => {
    // 期间已换词/换序号：本次跳转作废（新调用会带自己的轮询器）
    if (ls.searchQ !== myQ || (ls.searchExcludeQ || '') !== myEx || ls.searchIdx !== myIdx) {
      clearInterval(ls._jumpTimer); ls._jumpTimer = null; return;
    }
    const d = ls.resultData[hitIdx];
    if (d) { clearInterval(ls._jumpTimer); ls._jumpTimer = null; jumpToLogRow(conn, d.row, d.row); }
    else if (Date.now() - t0 > 3000) { clearInterval(ls._jumpTimer); ls._jumpTimer = null; showBanner('跳转超时：数据回载未完成'); }
  }, 60, tabSignal(conn));
}
// 搜索结果虚拟渲染：只渲染可视区 ± 5 行（窗口缓存 ls.resultData{命中序号: 行}）
function renderLogResults(conn) {
  const ls = conn.logState;
  const el = conn.searchResults;
  const n = ls.searchTotal;
  // 占位撑滚动高度：命中×20px 超 RES_MAX_H 时钳制（浏览器 ~33.5M px 上限），
  // 滚动位置经 resScrollToHit 线性映射到命中序号，尾部仍可达、跳转不失真
  const naturalH = n * RES_ROW_H;
  const scaled = naturalH > RES_MAX_H;
  const spacerH = Math.min(naturalH, RES_MAX_H);
  ls.resSpacerH = spacerH;
  if (!el) { lvSync(conn); return; }
  const st = el.scrollTop, vh = el.clientHeight;
  const startHit = scaled ? resScrollToHit(conn, st) : Math.floor(st / RES_ROW_H);
  const start = Math.max(0, startHit - 5);
  const end = Math.min(n, startHit + Math.ceil(vh / RES_ROW_H) + 10);
  // 可视区有缺口 → 先触发回载，本次渲染已有数据，缺口行留空（回载到后自动补渲染）
  resEnsureRange(conn, start);
  if (start === ls.resRenderStart && end === ls.resRenderEnd) { lvSync(conn); return; }
  const q = ls.searchQ;
  const rows = [];
  for (let i = start; i < end; i++) {
    const l = ls.resultData[i];
    // 行相对 viewport 顶排布（viewport 平移到 scrollTop），缩放/非缩放均正确——
    // 缩放模式下序号↔scrollTop 非线性，不能用序号换算的内容坐标定位行
    const topPx = (i - start) * RES_ROW_H;
    if (!l) {
      // 回载在途：占位提示行（数据到了 resFetchRange 会重渲染），不留无解释的空白
      rows.push({ i, top: topPx, loading: true });
      continue;
    }
    const text = hlSearchText(l.text || '', q);
    const tsHtml = l.ts ? '<span class="hts">' + fmtTs(l.ts) + '</span>' : '';
    // 结果行不做等级染色（用户反馈颜色错开不好看）：统一外观，仅选中行 active 高亮
    const html = '<span class="hrow">' + l.row + '</span>' + tsHtml + '<span class="htag">' + esc(l.tag || '') + '</span>' + text;
    rows.push({ i, top: topPx, row: l.row, title: l.text || '', html });
  }
  // 可视区容器：平移到当前 scrollTop，行相对其顶排布（缩放/非缩放均正确——
  // 缩放时序号↔scrollTop 非线性，不能用序号换算的内容坐标定位行）
  ls.resRows = rows;
  ls.resTop = st;
  ls.resRenderStart = start; ls.resRenderEnd = end;
  lvSync(conn);
}
function highlightLogSearchResult(conn, idx) {
  // 虚拟列表：可视区行带 data-i，按序号高亮当前命中（不可见的行渲染时自带 active）
  conn.logState.searchIdx = idx;
  lvSync(conn);
}

// 拖分隔条调分栏高度
function initLogSplitter(conn) {
  const top = conn.wrap.querySelector('.log-viewer-top');
  const handle = conn.wrap.querySelector('.log-search-splitter');
  if (!handle) return;
  vSplitter(handle, conn.searchPane, conn.wrap, {
    signal: tabSignal(conn),
    onMove: () => { top.style.flex = '1'; },
    onEnd: () => {
      renderLogSlice(conn);
      // 分栏高度变化：搜索结果列表可视区变大，renderLogResults 的
      // 相等性短路（start===resRenderStart && end===resRenderEnd）会跳过
      // 重渲染 → 底部新增区域空白。复位渲染游标强制重算。
      const ls = conn.logState;
      if (ls && ls.searchTotal) { ls.resRenderStart = -1; ls.resRenderEnd = -1; renderLogResults(conn); }
    },
  });
}

// 同步已打开日志列表到后端（打开/关闭日志 tab 时调用，让 MCP/AI 能感知）
function syncOpenLogs() {
  const logs = [];
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'log') {
      logs.push({
        name: c.meta.label,
        path: c.meta.path,
        port_id: pid,
        total: c.logState ? c.logState.total : 0,
      });
    }
  }
  try { fetch('/api/ai/open_logs', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({logs})}); } catch(e) {}
}

// 关闭日志 tab
function closeLogViewer(portId) {
  const conn = connections[portId];
  if (conn) {
    // 各域登记的清理 + 作废这个标签页的销毁信号（挂在它上面的分隔条、定时器随之消失）；
    // 必须在移除 DOM 之前
    runTabDisposed(conn);
    conn.tab.remove(); conn.wrap.remove(); removeConn(conn);
  }
  const remaining = Object.keys(connections).sort((a, b) => {
    const ka = sortKeyFn(a), kb = sortKeyFn(b);
    if (ka[0] !== kb[0]) return ka[0] - kb[0];
    return ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0;
  });
  // 与 _edCloseNow/closeConnection 同一口径：关非活动 tab
  // 不动激活态；关活动 tab 优先回「来时的 tab」，无来路才回排序首位
  const back = takeTabBack();
  if (remaining.length) {
    // 自动回切不计 MRU（与 harness 关 tab 同约定）
    if (activePortId === portId) switchTab(back && connections[back] ? back : remaining[0], true);
  }
  else {
    set_activePortId(null);
    termArea.innerHTML = '<div class="empty-state"><div class="big-icon"><svg width="30" height="30" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 2.5v3M10.5 2.5v3"/><path d="M4 5.5h8v2a4 4 0 0 1-8 0z"/><path d="M8 11.5v2"/></svg></div><div class="title">暂无连接</div><div class="desc">点击顶部「新建连接」选择串口或 SSH，支持同时监控多个连接。每个连接独立标签页，互不干扰。</div></div>';
  }
  refreshSidebar();
  refreshGlobalStatus();
  syncOpenLogs();  // 通知后端此日志已关闭
}

export {
  initLogViewer, toggleLogSearchPane, onToolbarAction, onVlistScroll, onSearchEnter, onSearchInput,
  onCollapseClick, onJumpKeyDown, onResultClick, resetLogSearch, openLogInViewer, gotoLogLine,
  ensureLogRange, renderLogSlice, refreshLogStatus, jumpToLogRow, doLogSearch, resEnsureRange,
  resFetchRange, waitResHitThenJump, renderLogResults, highlightLogSearchResult, initLogSplitter,
  syncOpenLogs, closeLogViewer, focusSearchInput,
};
