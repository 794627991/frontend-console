// 日志查看器（React 渲染层）：工具栏、主虚拟列表、查找分栏（搜索结果虚拟列表）、状态条、拖拽遮罩。
// 状态与行为在 log-viewer-ctl.js（控制器）与 log-viewer-pure.js（纯函数）；这里只负责按仓库快照画出来、
// 把事件交给控制器。对外入口是 buildLogViewer / closeLogViewer（tab 骨架、connections 表照旧），
// 另导出 LogViewerApp 供组件测试；内容区挂在 wrap 里的 React 根上，关 tab 时经 addTabDisposed
// 卸载这个根。
import { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { ICO16 } from '../core/icons.js';
import { $, activePortId, connections, esc, fcDropZoneOf, tabs, termArea } from '../core/util.js';
import { _initTabDrag, extendTabKind, registerTabKind, switchTab, tabSignal, addTabDisposed } from '../core/tabs.js';
import { raf } from '../core/raf.js';
import { fileIconHtml } from './file-icons.js';
import { _recentAdd, refreshSidebar } from '../term/sidebar.js';
import {
  initLogViewer, toggleLogSearchPane, renderLogSlice, renderLogResults, initLogSplitter,
  openLogInViewer, gotoLogLine, doLogSearch, onToolbarAction, onVlistScroll, onSearchEnter,
  onSearchInput, onCollapseClick, onJumpKeyDown, onResultClick, closeLogViewer, syncOpenLogs,
  focusSearchInput,
} from './log-viewer-ctl.js';

export { closeLogViewer };

// 关 tab 时卸载 React 根（先于 closeLogViewer 拆 DOM：runTabDisposed 里通知）
addTabDisposed((conn) => {
  if (conn && conn._lvRoot) {
    try { conn._lvRoot.unmount(); } catch (_) {}
    conn._lvRoot = null;
  }
});

// 拖拽日志文件到窗口任意位置打开（含超大文件，走 G 级虚拟列表）
// 遮罩文案按当前活跃 tab 分发：claude/note 有各自的落点行为，不该说"打开日志"
let _dragOverlay = null;
/** 最近一次 dragover 的落点类型（'sidebar' / 'doc' / ''）。
 *  遮罩铺满全屏盖住一切，用户只能靠这行字判断「松开会发生什么」——所以必须
 *  跟着落点走，不能只看活跃 tab（用户实测：拖到右侧「打开文件」
 *  面板上仍显示「松开添加为 Claude 对话附件」，实际也真被当成了附件）。
 *  判据统一走 core/util.js 的 fcDropZoneOf。 */
let _dragZone = '';
/** 落点判据经 import 取 core/util.js 的 fcDropZoneOf（即 `_dropZoneOf`，别名导出；
 *  避免两份漂移）。 */
function _zoneOf(el) {
  try { return (fcDropZoneOf && fcDropZoneOf(el)) || ''; } catch (_) { return ''; }
}
function _dragOverlayText() {
  const z = _dragZone;
  const fileIco = '<span><svg width="20" height="20" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-3px"><path d="M4 2.5h4.5L12 6v7.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M8.5 2.5V6H12"/></svg>';
  // 落点优先于活跃 tab：拖到侧栏 / 文档面板 = 工具打开，与附件无关
  if (z === 'sidebar') {
    return '<span class="claude-ico"></span> 松开用工具打开（会展开左侧栏）';
  }
  if (z === 'doc') {
    return fileIco + ' 松开在文档面板中打开</span>';
  }
  const c = activePortId && connections[activePortId];
  const kind = c && c.meta && c.meta.kind;
  // 对话 tab 拖入 → 加为对话附件（与 openDroppedFile 分发同步）
  if (kind === 'harness') return '<span class="claude-ico"></span> 松开添加为 Claude 对话附件';
  // 水印图标 SVG 化（引 icons.js note/file 字形，20px 配 22px 文案）；
  // 图标+文案包一层 span 保住内部空格（遮罩是 flex，裸 svg 会成独立 flex 项贴死文字）
  if (kind === 'editor' && c.isNote && c.editor)
    return '<span><svg width="20" height="20" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-3px"><path d="M4 2.5h4.5L12 6v7.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M8.5 2.5V6H12"/><path d="M5.5 8.5h5M5.5 11h3.5"/></svg> 松开插入到笔记</span>';
  return fileIco + ' 松开以打开文件</span>';
}
function _showDragOverlayRaw(show) {
  if (show && !_dragOverlay) {
    _dragOverlay = document.createElement('div');
    _dragOverlay.id = 'dragOverlay';
    _dragOverlay.innerHTML = _dragOverlayText();
    document.body.appendChild(_dragOverlay);
  } else if (show && _dragOverlay) {
    _dragOverlay.innerHTML = _dragOverlayText();   // 拖着悬停时切了 tab，文案同步
  } else if (!show && _dragOverlay) {
    _dragOverlay.remove(); _dragOverlay = null;
    return;
  }
}

// 对比弹窗开着时拖拽不显示全屏遮罩：A/B 栏位自身 dragover 高亮已是
// 落点提示（用户反馈：全屏大字水印横跨两栏压内容,还和栏位高亮叠出双框感）。
function showDragOverlay(show) {
  const dm = $('diffPickModal');
  if (show && dm && dm.classList.contains('show')) return;   // 弹窗场景：不出遮罩
  _showDragOverlayRaw(show);
}
// **显示与清除都挂在 window 的 capture 阶段**（用户实测「屏蔽罩
// 不消失了」的修复）。别用 body 上的 dragenter/dragleave 计数器：文档面板的
// drop 处理里加 `stopPropagation()` 之后，事件不再冒泡到 body，`_dragCounter`
// 归零那一行永远不执行，遮罩就永远挂在屏幕上；计数器本身也不平衡（从 body
// 拖进内部元素会多计一次 enter）。
// capture 阶段在目标元素之前跑，任何元素上的 stopPropagation 都拦不住；
// 清除走三个独立的终止信号（drop / dragend / 真正离开窗口的 dragleave）。
function _hasFiles(e) {
  return !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files'));
}
function _hideOverlay() {
  _dragZone = '';
  showDragOverlay(false);
}
window.addEventListener('dragover', (e) => {
  if (!_hasFiles(e)) return;
  const z = _zoneOf(e.target);
  // 没遮罩时也要建（第一次拖进来）；落点变了就换字
  if (!_dragOverlay || z !== _dragZone) { _dragZone = z; showDragOverlay(true); }
}, true);
window.addEventListener('drop', _hideOverlay, true);
window.addEventListener('dragend', _hideOverlay, true);
// relatedTarget 为空 = 真的离开了窗口（内部元素间移动会带 relatedTarget）
window.addEventListener('dragleave', (e) => {
  if (!e.relatedTarget) _hideOverlay();
}, true);

document.body.addEventListener('dragenter', e => {
  e.preventDefault();
});
document.body.addEventListener('dragover', e => { e.preventDefault(); });
// drop 事件由 pywebview 原生处理（main.py 注册，能拿到 File.pywebviewFullPath 绝对路径），
// 回调里 evaluate_js 调 openDroppedFile。这里仅 preventDefault（阻止 WebView2 导航到文件）
// 并隐藏遮罩——preventDefault 不影响 pywebview 的 drop_handler 触发。
// 别改成前端读文件再经 fetch / pywebview.api 传给后端：都试过，无效或更糟——开着 Claude 会话时
// WebView2 的出站 IPC 有 10 秒级延迟（拖放卡顿；fetch、pywebview.api、长轮询、Chromium 开关都试过）。
// 原生链路的延迟稳定在 12 秒上下、弹窗必出，等 WebView2 Runtime 层解决。
document.body.addEventListener('drop', e => {
  e.preventDefault();
  _hideOverlay();          // capture 阶段已清过，这里兜底（幂等）
});

function ViewRow({ row, flashRow }) {
  const flashing = row.r === flashRow;
  return (
    <div className={'hline ' + row.kc + (row.cur ? ' cur' : '') + (flashing ? ' lv-goto-flash' : '')}
         style={{ top: row.top + 'px' }} data-row={row.r} title={row.title}
         dangerouslySetInnerHTML={{ __html: row.html }} />
  );
}

function ResultRow({ row, conn, searchIdx }) {
  if (row.loading) {
    return (
      <div className="hline res-loading" style={{ position: 'absolute', top: row.top + 'px' }}>
        <span className="spin">✳</span> 加载中…
      </div>
    );
  }
  return (
    <div className={'hline' + (row.i === searchIdx ? ' active' : '')} data-i={row.i} data-row={row.row}
         style={{ position: 'absolute', top: row.top + 'px' }} title={row.title}
         onClick={() => onResultClick(conn, row.i, row.row)}
         dangerouslySetInnerHTML={{ __html: row.html }} />
  );
}

/** 日志查看器主体：按仓库快照画工具栏、虚拟列表、查找分栏、状态条，事件交给控制器。 */
export function LogViewerApp({ conn }) {
  const state = useSyncExternalStore(conn._lvStore.subscribe, conn._lvStore.get, conn._lvStore.get);
  const vlistRef = useRef(null);
  const innerRef = useRef(null);
  const resultsRef = useRef(null);
  const inputRef = useRef(null);
  const excludeRef = useRef(null);
  const jumpRef = useRef(null);
  const paneRef = useRef(null);
  const seenFocus = useRef(0);
  const started = useRef(false);

  // 组件挂载：DOM 引用挂到 conn 上（控制器按 conn.vlist / searchInput 等取用）
  useLayoutEffect(() => {
    conn.vlist = vlistRef.current;
    conn.vlistInner = innerRef.current;
    conn.searchResults = resultsRef.current;
    conn.searchInput = inputRef.current;
    conn.searchExclude = excludeRef.current;
    conn.jumpInput = jumpRef.current;
    conn.searchPane = paneRef.current;
    return () => {
      conn.vlist = null; conn.vlistInner = null; conn.searchResults = null;
      conn.searchInput = null; conn.searchExclude = null; conn.jumpInput = null; conn.searchPane = null;
    };
  }, [conn]);

  // 首次挂载后：装分隔条、开始加载日志（索引 + 首次渲染）
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const spl = conn.wrap && conn.wrap.querySelector('.log-search-splitter');
    if (spl) initLogSplitter(conn);
    openLogInViewer(conn);
  }, [conn]);

  // 焦点与选中：控制器在需要时推进 focusSeq / selectSeq
  useEffect(() => {
    const seq = state.focusSeq || 0;
    if (seq && seq !== seenFocus.current) {
      seenFocus.current = seq;
      const inp = conn.searchInput;
      if (inp) {
        inp.focus();
        if (state.selectSeq === seq) inp.select();
      }
    }
  }, [state.focusSeq, state.selectSeq, conn]);

  const shown = state.paneShown;
  return (
    <div className="log-viewer">
      <div className="log-viewer-toolbar">
        <button className="lv-btn" data-lv-action="search" onClick={() => onToolbarAction(conn, 'search')}>
          <span dangerouslySetInnerHTML={{ __html: ICO16.search }} /> 搜索
        </button>
        <button className="lv-btn" data-lv-action="top" title="跳到开头" onClick={() => onToolbarAction(conn, 'top')}>⤒ 顶部</button>
        <button className="lv-btn" data-lv-action="bottom" title="跳到末尾" onClick={() => onToolbarAction(conn, 'bottom')}>⤓ 底部</button>
        <span className="lv-info" data-lv-info></span>
      </div>
      <div className="log-viewer-top">
        <div className="vlist" ref={vlistRef} onScroll={() => onVlistScroll(conn)}>
          <div className="vlist-inner" ref={innerRef} style={{ height: state.innerH + 'px' }}>
            <div className="vlist-viewport" style={{ top: state.vpTop + 'px' }}>
              {state.viewRows.map((row) => <ViewRow row={row} flashRow={state.flashRow} key={row.r} />)}
            </div>
          </div>
        </div>
      </div>
      <div className="log-search-splitter" style={{ display: shown ? 'block' : 'none' }}></div>
      <div className="log-search-pane" ref={paneRef} style={{ display: shown ? 'flex' : 'none' }}>
        <div className="log-search-head">
          <input type="text" className="log-search-input" placeholder="查找关键字…（回车搜索，再按回车跳下一个）"
                 autoComplete="off" name="log_search_input" ref={inputRef}
                 onKeyDown={(e) => { if (e.key === 'Enter' && !(e.nativeEvent && e.nativeEvent.isComposing)) onSearchEnter(conn); }}
                 onInput={(e) => onSearchInput(conn, e.target.value)} />
          <input type="text" className="log-search-exclude" placeholder="排除（多个用 | 分隔，支持正则）"
                 title="命中行含任一排除模式则剔除。多个用 | 分隔，支持正则。例：bsp.err | timeout"
                 autoComplete="off" name="log_search_exclude" ref={excludeRef}
                 onKeyDown={(e) => { if (e.key === 'Enter' && !(e.nativeEvent && e.nativeEvent.isComposing)) onSearchEnter(conn); }} />
          <button className="btn ghost log-search-btn" onClick={() => doLogSearch(conn)}>查找全部</button>
          <span className="log-search-count" dangerouslySetInnerHTML={{ __html: state.searchCountHtml }}></span>
          <span className="log-jump-goto">
            <span className="log-jump-lbl">跳到第</span>
            <input type="number" className="log-jump-input" min="1" step="1" placeholder="N"
                   title="跳到第 N 个匹配（回车）" name="log_jump_input" ref={jumpRef}
                   onKeyDown={(e) => onJumpKeyDown(conn, e)} />
            <span className="log-jump-lbl">个</span>
          </span>
          <button className="btn ghost icon-btn log-search-collapse" title="折叠分栏"
                  onClick={() => onCollapseClick(conn)}>{shown ? '▾' : '▴'}</button>
        </div>
        <div className="log-search-results" ref={resultsRef} onScroll={() => renderLogResults(conn)}>
          <div className="res-spacer" style={{ height: state.resSpacerH + 'px' }}></div>
          <div className="res-viewport" style={{ top: state.resTop + 'px' }}>
            {state.resRows.map((row) => <ResultRow row={row} conn={conn} searchIdx={state.searchIdx} key={row.i} />)}
          </div>
        </div>
      </div>
      <div className="log-viewer-status">{state.status}</div>
    </div>
  );
}

// 构建日志查看 tab（类似 buildTerminal，但用虚拟列表替代 xterm）
function buildLogViewer(path, gotoLine) {   // gotoLine 行定位（大文件跳转）
  const name = path.split(/[\\\/]/).pop();
  const portId = 'log:' + name + ':' + Date.now();
  // 记入最近打开（文件类型，快捷重开走日志查看器；key 用文件名归一——
  // 日志库打开传 name、其他入口可能传完整路径，同文件只记一条。
  // 带 extPath：外部路径时「最近」重开可智能分发到编辑器）
  const isExt = /^[a-zA-Z]:[\\/]|\\\\/.test(path);
  _recentAdd({type:'file', key:'file:'+name, label:name, data:{kind:'log', name:name, path:path, extPath: isExt ? path : ''}});
  // 若已打开同名日志，切过去（gotoLine 一并透传，否则
  // 跳转已打开的大文件时定位静默失效）
  // 路径归一化比较——正/反斜杠形态差异会击穿去重偷开双胞胎 tab
  const _gotoLine = (typeof gotoLine === 'number' && gotoLine > 0) ? Math.floor(gotoLine) : 0;
  const _np = p => String(p || '').replace(/\\/g, '/').toLowerCase();
  for (const pid in connections) {
    if (connections[pid].meta && connections[pid].meta.kind === 'log' && _np(connections[pid].meta.path) === _np(path)) {
      switchTab(pid);
      if (_gotoLine > 0) gotoLogLine(connections[pid], _gotoLine);
      return;
    }
  }
  // 建 tab
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${fileIconHtml(name, 14)}</span><span class="label">${esc(name)}</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => { if (e.target.classList.contains('close')) { e.stopPropagation(); closeLogViewer(portId); return; } switchTab(portId); };
  // 建 wrap（.term-area，内含日志查看器）
  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  // 移除 empty-state，插 tab + wrap
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  // tab 插到 .tab-bar-actions 之前（按钮组左侧）——appendChild 会跑到按钮右边
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);   // 拖拽排序（core/tabs.js）
  termArea.appendChild(wrap);
  const conn = {
    portId,  // 用于 await 后校验当前 conn 是否仍存活（防止用户在索引期间关闭/切换日志 tab）
    gotoLine: _gotoLine,   // 行定位（索引完成后滚动+闪烁）
    meta: { kind: 'log', label: name, path },
    tab, wrap,
  };
  connections[portId] = conn;
  initLogViewer(conn, path);
  const root = createRoot(wrap);
  conn._lvRoot = root;
  root.render(<LogViewerApp conn={conn} />);
  switchTab(portId);
  refreshSidebar();
  syncOpenLogs();  // 通知后端已打开此日志（total 索引完后再同步一次）
}

// 构建入口挂到本类型的扩展点：编辑器与日志查看器互相取用（openFileSmart
// 阅读器分流到这里；本文件的拖放遮罩文案又要取编辑器的落点判据）。
// renderLogSlice / renderLogResults / toggleLogSearchPane 不对外导出，
// 由下面 tab 注册表的钩子调它们
extendTabKind('log', 'viewer', {
  build(path, gotoLine) { return buildLogViewer(path, gotoLine); },
});

// 本类型在 tab 注册表上登记自己的联动（终端核心 / 底层枢纽不反向依赖本文件）
registerTabKind('log', {
  // 日志 tab：重渲染虚拟列表（display:flex 后尺寸才正确）。标签页在这两帧里关了就不渲——
  // 那时量到的高是 0，渲的范围是错的，还会为这个范围去拉日志行
  onActivate(conn) {
    raf(() => renderLogSlice(conn), tabSignal(conn), 2);
  },
  closeForGroup(pid) { closeLogViewer(pid); },
  // 通用关闭入口（侧栏 ✕ 等处经 tabClose 走到这里）
  close(pid) { closeLogViewer(pid); },

  // ---- 以下三条：宿主枢纽按 kind 分派到本文件的联动入口 ----
  // 「文档内搜索」快捷键落到日志 tab：激活底部查找分栏
  docSearch(conn) {
    const had = conn.searchInput && conn.searchInput.value;
    toggleLogSearchPane(conn, true);
    if (had) focusSearchInput(conn, true);
  },
  // 窗口尺寸变化：重渲染虚拟列表
  onResize(conn) {
    renderLogSlice(conn);
    // 搜索结果列表同渲染：容器变高不触发 scroll，renderLogResults 的
    // 相等性短路继续成立 → 底部新增区域空白。复位渲染游标强制重算。
    const ls = conn.logState;
    if (ls && ls.searchTotal) { ls.resRenderStart = -1; ls.resRenderEnd = -1; renderLogResults(conn); }
  },
  // 最小化 / 失焦后恢复（对应 terminal-core.js 的 _refitActiveTerminal 场景）
  onRestore(conn) {
    // 最小化期间 clientHeight 被压到极小，渲染范围也随之缩成几行；恢复后
    // 范围变大但 renderLogSlice 的相等性短路可能因旧值比较而漏渲染。
    // 复位渲染游标强制重算（与 resize 分支同一手法）。
    try {
      const ls = conn.logState;
      if (ls) { ls.renderedStart = -1; ls.renderedEnd = -1; }
      renderLogSlice(conn);
      if (ls && ls.searchTotal) { ls.resRenderStart = -1; ls.resRenderEnd = -1; renderLogResults(conn); }
    } catch (e) {}
  },
});

// 对外表面改为 ES module 导出
export { buildLogViewer };
