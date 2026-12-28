// 转译产物：源是同目录的 settings-res.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef } from "react";
import { ICO16 } from "../core/icons.js";
import { bindResourcesPane } from "./settings-res-ctl.js";
function ResIcon({ h }) {
  return /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: h } });
}
const MODE_BTN = { border: 0, padding: "5px 14px", fontSize: 12, cursor: "pointer", background: "transparent" };
const CARD = { border: "1px solid var(--border)", borderRadius: 10, background: "var(--bg)", padding: "12px 14px" };
function ResourcesPane() {
  const ref = useRef(null);
  useEffect(() => {
    const pane = ref.current;
    if (!pane) return;
    bindResourcesPane(pane);
    return () => {
      if (pane.__cleanup) {
        pane.__cleanup();
        pane.__cleanup = null;
      }
    };
  }, []);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsxs("div", { id: "rsMain", style: CARD, children: [
      /* @__PURE__ */ jsx("div", { id: "rsAuto" }),
      /* @__PURE__ */ jsxs("div", { id: "rsProg", style: { display: "none", marginTop: 8 }, children: [
        /* @__PURE__ */ jsx("div", { id: "rsProgWrap", style: { height: 6, background: "var(--border)", borderRadius: 3, overflow: "hidden", position: "relative" }, children: /* @__PURE__ */ jsx("div", { id: "rsProgBar", style: { height: "100%", width: 0, background: "var(--accent)", transition: "width .3s" } }) }),
        /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsProgTxt", style: { marginTop: 4 }, children: "—" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsErr", style: { display: "none", marginTop: 6, color: "var(--neon-red)" } }),
      /* @__PURE__ */ jsx("div", { id: "rsList", style: { marginTop: 10, fontSize: "12.5px", lineHeight: 1.7 }, children: "检测中…" }),
      /* @__PURE__ */ jsx("div", { id: "rsReadyRow", style: { display: "none", marginTop: 8 } }),
      /* @__PURE__ */ jsx("div", { id: "rsReadyMore", style: { display: "none", marginTop: 2, padding: "2px 10px", border: "1px solid var(--border)", borderRadius: 8, overflow: "hidden" } }),
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: 6, alignItems: "center", flexWrap: "nowrap", marginTop: 12 }, children: [
        /* @__PURE__ */ jsxs("label", { title: "Node/Git 可能弹管理员提示", style: { display: "flex", gap: 5, alignItems: "center", fontSize: 12, cursor: "pointer", flexShrink: 0 }, children: [
          /* @__PURE__ */ jsx("input", { type: "checkbox", id: "rsForce" }),
          /* @__PURE__ */ jsx("span", { children: "强制重装" })
        ] }),
        /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
        /* @__PURE__ */ jsxs("button", { className: "btn primary", id: "rsGo", disabled: true, style: { flexShrink: 0 }, children: [
          /* @__PURE__ */ jsx(ResIcon, { h: ICO16.wrench }),
          " 安装所选"
        ] }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsCancel", style: { display: "none" }, children: "■ 取消" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsPickMiss", title: "把缺的项全勾上", style: { padding: "2px 8px", fontSize: 11, flexShrink: 0 }, children: "全选缺项" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsRefresh", title: "刷新检测（跳过探测缓存）", style: { padding: "2px 8px", fontSize: 11, flexShrink: 0 }, children: "刷新检测" })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { id: "rsSrc", style: CARD, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "安装来源" }),
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: 10, marginTop: 8, alignItems: "center", flexWrap: "wrap" }, children: [
        /* @__PURE__ */ jsxs("div", { style: { display: "inline-flex", border: "1px solid var(--border)", borderRadius: 6, overflow: "hidden", flexShrink: 0 }, children: [
          /* @__PURE__ */ jsx("button", { type: "button", id: "rsModeOff", style: { ...MODE_BTN, borderRight: "1px solid var(--border)" }, children: "离线包" }),
          /* @__PURE__ */ jsx("button", { type: "button", id: "rsModeOn", style: MODE_BTN, children: "镜像下载" })
        ] }),
        /* @__PURE__ */ jsxs("div", { id: "rsPkgRow", style: { display: "flex", gap: 8, flex: 1, minWidth: 0 }, children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              autoComplete: "off",
              type: "text",
              id: "rsPkgPath",
              className: "dd-input",
              spellCheck: false,
              placeholder: "选择或粘贴 .fcpk 资源包路径",
              style: { flex: 1, minWidth: 0 }
            }
          ),
          /* @__PURE__ */ jsxs("button", { className: "btn ghost", id: "rsPkgPick", style: { flexShrink: 0 }, children: [
            /* @__PURE__ */ jsx(ResIcon, { h: ICO16.folderOpen }),
            " 选择…"
          ] })
        ] }),
        /* @__PURE__ */ jsx("select", { id: "rsMirror", className: "dd-input", style: { flex: 1, display: "none" }, autoComplete: "off" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsMirrorHint", style: { marginTop: 6, display: "none" } }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsPkgInfo", style: { marginTop: 6, display: "none" } }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsNetInfo", style: { display: "none", marginTop: 6 }, children: "—" })
    ] }),
    /* @__PURE__ */ jsxs("details", { id: "rsLogBox", style: { ...CARD, padding: "10px 14px" }, children: [
      /* @__PURE__ */ jsx("summary", { style: { cursor: "pointer", fontSize: 11, fontWeight: 600, color: "var(--fg-bright)", userSelect: "none" }, children: "安装日志" }),
      /* @__PURE__ */ jsx("div", { className: "cs-log", id: "rsLog", style: { maxHeight: 170, overflow: "auto", fontSize: 11, marginTop: 8 } })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dd-note", id: "rsNote" })
  ] });
}
export {
  ResourcesPane
};
