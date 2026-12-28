// 转译产物：源是同目录的 replay-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { replayStore, replayShellApi } from "./replay-state.js";
replayShellApi.flush = (fn) => flushSync(fn);
const INFO_STYLE = { color: "var(--muted)", fontSize: "11px" };
const TIME_STYLE = { color: "var(--muted)", fontSize: "11px", fontFamily: "var(--font-mono)" };
const SPEED_STYLE = { padding: "4px 24px 4px 8px" };
const PAUSE_SVG = /* @__PURE__ */ jsx(
  "svg",
  {
    width: "16",
    height: "16",
    viewBox: "0 0 16 16",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "1.5",
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true",
    children: /* @__PURE__ */ jsx("path", { d: "M6 3.5v9M10 3.5v9" })
  }
);
function ReplayPanel() {
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "replay-head", children: [
      /* @__PURE__ */ jsx("strong", { id: "replayTitle", children: "回放" }),
      /* @__PURE__ */ jsx("span", { className: "info", id: "replayInfo", style: INFO_STYLE }),
      /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "btnReplayPlay", children: "▶ 播放" }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "btnReplayPause", children: PAUSE_SVG }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "btnReplayClose", children: "✕ 关闭" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "replay-body", id: "replayBody" }),
    /* @__PURE__ */ jsxs("div", { className: "replay-foot", children: [
      /* @__PURE__ */ jsx("span", { className: "info", id: "replayTime", style: TIME_STYLE, children: "00:00" }),
      /* @__PURE__ */ jsx("input", { type: "range", id: "replaySeek", min: "0", max: "100", defaultValue: "0" }),
      /* @__PURE__ */ jsx("span", { className: "info", id: "replayTotal", style: TIME_STYLE, children: "00:00" }),
      /* @__PURE__ */ jsxs("select", { id: "replaySpeed", className: "btn ghost", style: SPEED_STYLE, defaultValue: "1", children: [
        /* @__PURE__ */ jsx("option", { value: "4", children: "4x" }),
        /* @__PURE__ */ jsx("option", { value: "2", children: "2x" }),
        /* @__PURE__ */ jsx("option", { value: "1", children: "1x" }),
        /* @__PURE__ */ jsx("option", { value: "0.5", children: "0.5x" })
      ] })
    ] })
  ] });
}
function syncReplayHost(host, open) {
  if (host && host.classList) host.classList.toggle("show", !!open);
}
function bindReplayHost(host, store) {
  syncReplayHost(host, store.get().open);
  return store.subscribe((st) => syncReplayHost(host, st.open));
}
function mountReplayPanel() {
  const host = document.getElementById("replayPanel");
  if (!host) return null;
  const prev = host.innerHTML;
  host.innerHTML = "";
  let unsub = null, root = null;
  try {
    unsub = bindReplayHost(host, replayStore);
    root = createRoot(host);
    replayShellApi.flush(() => root.render(/* @__PURE__ */ jsx(ReplayPanel, {})));
  } catch (e) {
    try {
      if (unsub) unsub();
    } catch (_) {
    }
    try {
      if (root) root.unmount();
    } catch (_) {
    }
    try {
      host.innerHTML = prev;
    } catch (_) {
    }
    throw e;
  }
  return { root, unmount() {
    if (unsub) unsub();
    try {
      replayShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
if (typeof document !== "undefined") {
  try {
    mountReplayPanel();
  } catch (e) {
    console.error("[term] 回放面板挂载失败", e);
  }
}
export {
  ReplayPanel,
  bindReplayHost,
  mountReplayPanel,
  syncReplayHost
};
