// 转译产物：源是同目录的 log-viewer.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ICO16 } from "../core/icons.js";
import { $, activePortId, connections, esc, fcDropZoneOf, tabs, termArea } from "../core/util.js";
import { _initTabDrag, extendTabKind, registerTabKind, switchTab, tabSignal, addTabDisposed } from "../core/tabs.js";
import { raf } from "../core/raf.js";
import { fileIconHtml } from "./file-icons.js";
import { _recentAdd, refreshSidebar } from "../term/sidebar.js";
import {
  initLogViewer,
  toggleLogSearchPane,
  renderLogSlice,
  renderLogResults,
  initLogSplitter,
  openLogInViewer,
  gotoLogLine,
  doLogSearch,
  onToolbarAction,
  onVlistScroll,
  onSearchEnter,
  onSearchInput,
  onCollapseClick,
  onJumpKeyDown,
  onResultClick,
  closeLogViewer,
  syncOpenLogs,
  focusSearchInput
} from "./log-viewer-ctl.js";
addTabDisposed((conn) => {
  if (conn && conn._lvRoot) {
    try {
      conn._lvRoot.unmount();
    } catch (_) {
    }
    conn._lvRoot = null;
  }
});
let _dragOverlay = null;
let _dragZone = "";
function _zoneOf(el) {
  try {
    return fcDropZoneOf && fcDropZoneOf(el) || "";
  } catch (_) {
    return "";
  }
}
function _dragOverlayText() {
  const z = _dragZone;
  const fileIco = '<span><svg width="20" height="20" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-3px"><path d="M4 2.5h4.5L12 6v7.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M8.5 2.5V6H12"/></svg>';
  if (z === "sidebar") {
    return '<span class="claude-ico"></span> 松开用工具打开（会展开左侧栏）';
  }
  if (z === "doc") {
    return fileIco + " 松开在文档面板中打开</span>";
  }
  const c = activePortId && connections[activePortId];
  const kind = c && c.meta && c.meta.kind;
  if (kind === "harness") return '<span class="claude-ico"></span> 松开添加为 Claude 对话附件';
  if (kind === "editor" && c.isNote && c.editor)
    return '<span><svg width="20" height="20" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-3px"><path d="M4 2.5h4.5L12 6v7.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M8.5 2.5V6H12"/><path d="M5.5 8.5h5M5.5 11h3.5"/></svg> 松开插入到笔记</span>';
  return fileIco + " 松开以打开文件</span>";
}
function _showDragOverlayRaw(show) {
  if (show && !_dragOverlay) {
    _dragOverlay = document.createElement("div");
    _dragOverlay.id = "dragOverlay";
    _dragOverlay.innerHTML = _dragOverlayText();
    document.body.appendChild(_dragOverlay);
  } else if (show && _dragOverlay) {
    _dragOverlay.innerHTML = _dragOverlayText();
  } else if (!show && _dragOverlay) {
    _dragOverlay.remove();
    _dragOverlay = null;
    return;
  }
}
function showDragOverlay(show) {
  const dm = $("diffPickModal");
  if (show && dm && dm.classList.contains("show")) return;
  _showDragOverlayRaw(show);
}
function _hasFiles(e) {
  return !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files"));
}
function _hideOverlay() {
  _dragZone = "";
  showDragOverlay(false);
}
window.addEventListener("dragover", (e) => {
  if (!_hasFiles(e)) return;
  const z = _zoneOf(e.target);
  if (!_dragOverlay || z !== _dragZone) {
    _dragZone = z;
    showDragOverlay(true);
  }
}, true);
window.addEventListener("drop", _hideOverlay, true);
window.addEventListener("dragend", _hideOverlay, true);
window.addEventListener("dragleave", (e) => {
  if (!e.relatedTarget) _hideOverlay();
}, true);
document.body.addEventListener("dragenter", (e) => {
  e.preventDefault();
});
document.body.addEventListener("dragover", (e) => {
  e.preventDefault();
});
document.body.addEventListener("drop", (e) => {
  e.preventDefault();
  _hideOverlay();
});
function ViewRow({ row, flashRow }) {
  const flashing = row.r === flashRow;
  return /* @__PURE__ */ jsx(
    "div",
    {
      className: "hline " + row.kc + (row.cur ? " cur" : "") + (flashing ? " lv-goto-flash" : ""),
      style: { top: row.top + "px" },
      "data-row": row.r,
      title: row.title,
      dangerouslySetInnerHTML: { __html: row.html }
    }
  );
}
function ResultRow({ row, conn, searchIdx }) {
  if (row.loading) {
    return /* @__PURE__ */ jsxs("div", { className: "hline res-loading", style: { position: "absolute", top: row.top + "px" }, children: [
      /* @__PURE__ */ jsx("span", { className: "spin", children: "✳" }),
      " 加载中…"
    ] });
  }
  return /* @__PURE__ */ jsx(
    "div",
    {
      className: "hline" + (row.i === searchIdx ? " active" : ""),
      "data-i": row.i,
      "data-row": row.row,
      style: { position: "absolute", top: row.top + "px" },
      title: row.title,
      onClick: () => onResultClick(conn, row.i, row.row),
      dangerouslySetInnerHTML: { __html: row.html }
    }
  );
}
function LogViewerApp({ conn }) {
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
  useLayoutEffect(() => {
    conn.vlist = vlistRef.current;
    conn.vlistInner = innerRef.current;
    conn.searchResults = resultsRef.current;
    conn.searchInput = inputRef.current;
    conn.searchExclude = excludeRef.current;
    conn.jumpInput = jumpRef.current;
    conn.searchPane = paneRef.current;
    return () => {
      conn.vlist = null;
      conn.vlistInner = null;
      conn.searchResults = null;
      conn.searchInput = null;
      conn.searchExclude = null;
      conn.jumpInput = null;
      conn.searchPane = null;
    };
  }, [conn]);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const spl = conn.wrap && conn.wrap.querySelector(".log-search-splitter");
    if (spl) initLogSplitter(conn);
    openLogInViewer(conn);
  }, [conn]);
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
  return /* @__PURE__ */ jsxs("div", { className: "log-viewer", children: [
    /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-lv-action": "search", onClick: () => onToolbarAction(conn, "search"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.search } }),
        " 搜索"
      ] }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-lv-action": "top", title: "跳到开头", onClick: () => onToolbarAction(conn, "top"), children: "⤒ 顶部" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-lv-action": "bottom", title: "跳到末尾", onClick: () => onToolbarAction(conn, "bottom"), children: "⤓ 底部" }),
      /* @__PURE__ */ jsx("span", { className: "lv-info", "data-lv-info": true })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "log-viewer-top", children: /* @__PURE__ */ jsx("div", { className: "vlist", ref: vlistRef, onScroll: () => onVlistScroll(conn), children: /* @__PURE__ */ jsx("div", { className: "vlist-inner", ref: innerRef, style: { height: state.innerH + "px" }, children: /* @__PURE__ */ jsx("div", { className: "vlist-viewport", style: { top: state.vpTop + "px" }, children: state.viewRows.map((row) => /* @__PURE__ */ jsx(ViewRow, { row, flashRow: state.flashRow }, row.r)) }) }) }) }),
    /* @__PURE__ */ jsx("div", { className: "log-search-splitter", style: { display: shown ? "block" : "none" } }),
    /* @__PURE__ */ jsxs("div", { className: "log-search-pane", ref: paneRef, style: { display: shown ? "flex" : "none" }, children: [
      /* @__PURE__ */ jsxs("div", { className: "log-search-head", children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "text",
            className: "log-search-input",
            placeholder: "查找关键字…（回车搜索，再按回车跳下一个）",
            autoComplete: "off",
            name: "log_search_input",
            ref: inputRef,
            onKeyDown: (e) => {
              if (e.key === "Enter" && !(e.nativeEvent && e.nativeEvent.isComposing)) onSearchEnter(conn);
            },
            onInput: (e) => onSearchInput(conn, e.target.value)
          }
        ),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "text",
            className: "log-search-exclude",
            placeholder: "排除（多个用 | 分隔，支持正则）",
            title: "命中行含任一排除模式则剔除。多个用 | 分隔，支持正则。例：bsp.err | timeout",
            autoComplete: "off",
            name: "log_search_exclude",
            ref: excludeRef,
            onKeyDown: (e) => {
              if (e.key === "Enter" && !(e.nativeEvent && e.nativeEvent.isComposing)) onSearchEnter(conn);
            }
          }
        ),
        /* @__PURE__ */ jsx("button", { className: "btn ghost log-search-btn", onClick: () => doLogSearch(conn), children: "查找全部" }),
        /* @__PURE__ */ jsx("span", { className: "log-search-count", dangerouslySetInnerHTML: { __html: state.searchCountHtml } }),
        /* @__PURE__ */ jsxs("span", { className: "log-jump-goto", children: [
          /* @__PURE__ */ jsx("span", { className: "log-jump-lbl", children: "跳到第" }),
          /* @__PURE__ */ jsx(
            "input",
            {
              type: "number",
              className: "log-jump-input",
              min: "1",
              step: "1",
              placeholder: "N",
              title: "跳到第 N 个匹配（回车）",
              name: "log_jump_input",
              ref: jumpRef,
              onKeyDown: (e) => onJumpKeyDown(conn, e)
            }
          ),
          /* @__PURE__ */ jsx("span", { className: "log-jump-lbl", children: "个" })
        ] }),
        /* @__PURE__ */ jsx(
          "button",
          {
            className: "btn ghost icon-btn log-search-collapse",
            title: "折叠分栏",
            onClick: () => onCollapseClick(conn),
            children: shown ? "▾" : "▴"
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "log-search-results", ref: resultsRef, onScroll: () => renderLogResults(conn), children: [
        /* @__PURE__ */ jsx("div", { className: "res-spacer", style: { height: state.resSpacerH + "px" } }),
        /* @__PURE__ */ jsx("div", { className: "res-viewport", style: { top: state.resTop + "px" }, children: state.resRows.map((row) => /* @__PURE__ */ jsx(ResultRow, { row, conn, searchIdx: state.searchIdx }, row.i)) })
      ] })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "log-viewer-status", children: state.status })
  ] });
}
function buildLogViewer(path, gotoLine) {
  const name = path.split(/[\\\/]/).pop();
  const portId = "log:" + name + ":" + Date.now();
  const isExt = /^[a-zA-Z]:[\\/]|\\\\/.test(path);
  _recentAdd({ type: "file", key: "file:" + name, label: name, data: { kind: "log", name, path, extPath: isExt ? path : "" } });
  const _gotoLine = typeof gotoLine === "number" && gotoLine > 0 ? Math.floor(gotoLine) : 0;
  const _np = (p) => String(p || "").replace(/\\/g, "/").toLowerCase();
  for (const pid in connections) {
    if (connections[pid].meta && connections[pid].meta.kind === "log" && _np(connections[pid].meta.path) === _np(path)) {
      switchTab(pid);
      if (_gotoLine > 0) gotoLogLine(connections[pid], _gotoLine);
      return;
    }
  }
  const tab = document.createElement("div");
  tab.className = "tab";
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${fileIconHtml(name, 14)}</span><span class="label">${esc(name)}</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => {
    if (e.target.classList.contains("close")) {
      e.stopPropagation();
      closeLogViewer(portId);
      return;
    }
    switchTab(portId);
  };
  const wrap = document.createElement("div");
  wrap.className = "term-area";
  wrap.dataset.portId = portId;
  wrap.style.display = "none";
  const es = termArea.querySelector(".empty-state");
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector(".tab-bar-actions"));
  _initTabDrag(tab);
  termArea.appendChild(wrap);
  const conn = {
    portId,
    // 用于 await 后校验当前 conn 是否仍存活（防止用户在索引期间关闭/切换日志 tab）
    gotoLine: _gotoLine,
    // 行定位（索引完成后滚动+闪烁）
    meta: { kind: "log", label: name, path },
    tab,
    wrap
  };
  connections[portId] = conn;
  initLogViewer(conn, path);
  const root = createRoot(wrap);
  conn._lvRoot = root;
  root.render(/* @__PURE__ */ jsx(LogViewerApp, { conn }));
  switchTab(portId);
  refreshSidebar();
  syncOpenLogs();
}
extendTabKind("log", "viewer", {
  build(path, gotoLine) {
    return buildLogViewer(path, gotoLine);
  }
});
registerTabKind("log", {
  // 日志 tab：重渲染虚拟列表（display:flex 后尺寸才正确）。标签页在这两帧里关了就不渲——
  // 那时量到的高是 0，渲的范围是错的，还会为这个范围去拉日志行
  onActivate(conn) {
    raf(() => renderLogSlice(conn), tabSignal(conn), 2);
  },
  closeForGroup(pid) {
    closeLogViewer(pid);
  },
  // 通用关闭入口（侧栏 ✕ 等处经 tabClose 走到这里）
  close(pid) {
    closeLogViewer(pid);
  },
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
    const ls = conn.logState;
    if (ls && ls.searchTotal) {
      ls.resRenderStart = -1;
      ls.resRenderEnd = -1;
      renderLogResults(conn);
    }
  },
  // 最小化 / 失焦后恢复（对应 terminal-core.js 的 _refitActiveTerminal 场景）
  onRestore(conn) {
    try {
      const ls = conn.logState;
      if (ls) {
        ls.renderedStart = -1;
        ls.renderedEnd = -1;
      }
      renderLogSlice(conn);
      if (ls && ls.searchTotal) {
        ls.resRenderStart = -1;
        ls.resRenderEnd = -1;
        renderLogResults(conn);
      }
    } catch (e) {
    }
  }
});
export {
  LogViewerApp,
  buildLogViewer,
  closeLogViewer
};
