// 转译产物：源是同目录的 term-shell-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { termShellApi } from "./term-shell-state.js";
termShellApi.flush = (fn) => flushSync(fn);
const HIDE = { display: "none" };
const SHOW_FLEX = { display: "flex" };
const SHOW_BLOCK = { display: "block" };
const _icoObj = /* @__PURE__ */ new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) {
    o = { __html: h };
    _icoObj.set(h, o);
  }
  return o;
}
function Toolbar({ st, ctl }) {
  return /* @__PURE__ */ jsxs("div", { className: "term-toolbar", children: [
    /* @__PURE__ */ jsxs("button", { className: "lv-btn term-tb-pause" + (st.paused ? " active" : ""), title: "暂停/恢复滚屏", onClick: () => ctl.action("pause"), children: [
      /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(st.paused ? ICO16.play : ICO16.pause) }),
      " ",
      st.paused ? "继续" : "暂停"
    ] }),
    /* @__PURE__ */ jsx("button", { className: "lv-btn term-tb-clear", title: "清屏（只清显示，缓冲历史不丢）", onClick: () => ctl.action("clear"), children: "⊘ 清屏" }),
    /* @__PURE__ */ jsxs("button", { className: "lv-btn term-tb-newlog", title: "从此刻起记录到新日志文件", onClick: () => ctl.action("newlog"), children: [
      "＋",
      /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.clipboard) }),
      " 新日志"
    ] }),
    /* @__PURE__ */ jsx("button", { className: "lv-btn term-tb-ctrlc", title: "发送 Ctrl-C 中断", onClick: () => ctl.action("ctrlc"), children: "^C" }),
    /* @__PURE__ */ jsx("button", { className: "lv-btn term-tb-ctrld", title: "发送 Ctrl-D (EOF)", onClick: () => ctl.action("ctrld"), children: "^D" }),
    /* @__PURE__ */ jsx("button", { className: "lv-btn term-tb-break", title: "发送 BREAK 信号（魔法键 / U-Boot 中断；快捷键 Ctrl+Break / Ctrl+Shift+Pause）", onClick: () => ctl.action("brk"), children: "BREAK" }),
    /* @__PURE__ */ jsx("button", { className: "lv-btn term-tb-jump", title: "跳到底部跟随实时 (Ctrl+End)", onClick: () => ctl.action("jump"), children: "⤓ 跳底" }),
    /* @__PURE__ */ jsxs("button", { className: "lv-btn term-tb-ts" + (st.ts ? " active" : ""), title: "时间戳注入：新输出行首加 [HH:MM:SS.mmm]，排障定位用", onClick: () => ctl.action("ts"), children: [
      /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.clock) }),
      " 时间戳"
    ] })
  ] });
}
function SearchResults({ st, ctl }) {
  return /* @__PURE__ */ jsxs("div", { className: "term-search-results", children: [
    st.searchHits.map((l, i) => {
      const text = String(l.text || "").replace(/\r/g, "");
      return /* @__PURE__ */ jsxs(
        "div",
        {
          className: "hline" + (i === st.searchActive ? " active" : ""),
          "data-idx": i,
          title: text,
          onClick: () => ctl.hitClick(i),
          children: [
            /* @__PURE__ */ jsx("span", { className: "hrow", children: l.row }),
            " ",
            text
          ]
        },
        i
      );
    }),
    st.searchDone && !st.searchHits.length ? /* @__PURE__ */ jsx("div", { style: { padding: "10px", color: "var(--muted)" }, children: "无命中" }) : null
  ] });
}
function TermShell({ portId, withToolbar, store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    withToolbar !== false ? /* @__PURE__ */ jsx(Toolbar, { st, ctl }) : null,
    /* @__PURE__ */ jsxs("div", { className: "output-wrap", children: [
      /* @__PURE__ */ jsx("div", { className: "xterm-wrap", "data-xterm": portId }),
      /* @__PURE__ */ jsx("div", { className: "xterm-bottom-pad" }),
      /* @__PURE__ */ jsx("div", { className: "term-search-splitter", style: st.searchOpen ? SHOW_BLOCK : HIDE }),
      /* @__PURE__ */ jsxs("div", { className: "term-search-pane", style: st.searchOpen ? SHOW_FLEX : HIDE, children: [
        /* @__PURE__ */ jsxs("div", { className: "term-search-head", children: [
          /* @__PURE__ */ jsx("input", { type: "text", name: "term_search_q", className: "term-search-input", placeholder: "查找关键字…（回车搜索全部，Shift+回车跳下一个）", autoComplete: "off" }),
          /* @__PURE__ */ jsx("input", { type: "text", name: "term_search_ex", className: "term-search-exclude", placeholder: "排除（多个用 | 分隔，支持正则）", title: "命中行含任一排除模式则剔除。多个用 | 分隔，支持正则。例：bsp.err | timeout", autoComplete: "off" }),
          /* @__PURE__ */ jsx("span", { className: "term-search-count", children: st.searchCount === "busy" ? /* @__PURE__ */ jsxs(Fragment, { children: [
            /* @__PURE__ */ jsx("span", { className: "spin", children: "✳" }),
            " 搜索中…"
          ] }) : st.searchCount }),
          /* @__PURE__ */ jsx("button", { className: "btn ghost term-search-collapse", title: "折叠分栏", onClick: () => ctl.toggleSearch(), children: st.searchOpen ? "▾" : "▴" })
        ] }),
        /* @__PURE__ */ jsx(SearchResults, { st, ctl })
      ] })
    ] })
  ] });
}
function mountTermShell(host, store, ctl, opts) {
  const root = createRoot(host);
  const portId = opts && opts.portId;
  const withToolbar = !opts || opts.withToolbar !== false;
  try {
    termShellApi.flush(() => root.render(/* @__PURE__ */ jsx(TermShell, { portId, withToolbar, store, ctl })));
  } catch (e) {
    try {
      root.unmount();
    } catch (_) {
    }
    throw e;
  }
  return { root, unmount() {
    try {
      termShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
termShellApi.mount = mountTermShell;
export {
  TermShell,
  mountTermShell
};
