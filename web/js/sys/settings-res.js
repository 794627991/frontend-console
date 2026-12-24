// 转译产物：源是同目录的 settings-res.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef } from "react";
import { ICO16 } from "../core/icons.js";
import { bindResourcesPane } from "./settings-res-ctl.js";
function ResIcon({ h }) {
  return /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: h } });
}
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
    /* @__PURE__ */ jsx("div", { className: "dd-label", children: "外部依赖安装" }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "正常情况下不用管：打开工具时会自动把缺少的组件装好，进度在下面的「运行环境自动准备」里。再往下是手动安装 / 重装与下载源的设置；已有的 AI 配置不受影响。" }),
    /* @__PURE__ */ jsx("div", { className: "dd-cur", id: "rsAuto", style: { marginTop: 12 } }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 12 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "资源包" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            autoComplete: "off",
            type: "text",
            id: "rsPkgPath",
            className: "dd-input",
            spellCheck: false,
            placeholder: "选择或粘贴 .fcpk 资源包路径",
            style: { flex: 1 }
          }
        ),
        /* @__PURE__ */ jsxs("button", { className: "btn ghost", id: "rsPkgPick", children: [
          /* @__PURE__ */ jsx(ResIcon, { h: ICO16.folderOpen }),
          " 选择…"
        ] }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "rsRefresh", title: "重新检测", children: "⟳" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsPkgInfo", style: { marginTop: 6 }, children: "未选择资源包" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 14 }, children: [
      /* @__PURE__ */ jsxs("div", { className: "dd-label", style: { display: "flex", justifyContent: "space-between", alignItems: "center" }, children: [
        /* @__PURE__ */ jsx("span", { children: "依赖清单（勾选 = 本次要安装/重装）" }),
        /* @__PURE__ */ jsxs("span", { style: { display: "flex", gap: 6 }, children: [
          /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsPickMiss", style: { padding: "2px 9px", fontSize: 11 }, children: "全选缺项" }),
          /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsPickNone", style: { padding: "2px 9px", fontSize: 11 }, children: "全不选" })
        ] })
      ] }),
      /* @__PURE__ */ jsx("div", { id: "rsList", style: { marginTop: 8, fontSize: "12.5px", lineHeight: 2 }, children: "检测中…" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 14 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "镜像加速（在线安装下载源）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: /* @__PURE__ */ jsx("select", { id: "rsMirror", className: "dd-input", style: { flex: 1 }, autoComplete: "off" }) }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsMirrorHint", style: { marginTop: 6 }, children: "读取镜像配置…" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 14 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "安装" }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", gap: 8, alignItems: "flex-start", marginTop: 8, fontSize: 12, cursor: "pointer" }, children: [
        /* @__PURE__ */ jsx("input", { type: "checkbox", id: "rsForce", style: { marginTop: 3 } }),
        /* @__PURE__ */ jsxs("span", { children: [
          "强制重装（覆盖现有安装）",
          /* @__PURE__ */ jsx("span", { className: "dd-sub", style: { display: "block", marginTop: 2 }, children: "Node/Git 重装可能弹管理员提示。" })
        ] })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-actions", style: { marginTop: 10, display: "flex", gap: 8, flexWrap: "wrap" }, children: [
        /* @__PURE__ */ jsxs("button", { className: "btn primary", id: "rsGo", disabled: true, children: [
          /* @__PURE__ */ jsx(ResIcon, { h: ICO16.wrench }),
          " 离线包安装所选"
        ] }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsOnlineGo", disabled: true, title: "", children: "在线安装所选" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "rsCancel", style: { display: "none" }, children: "■ 取消" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsNetInfo", style: { display: "none", marginTop: 6 }, children: "—" }),
      /* @__PURE__ */ jsxs("div", { id: "rsProg", style: { display: "none", marginTop: 10 }, children: [
        /* @__PURE__ */ jsx("div", { id: "rsProgWrap", style: { height: 6, background: "var(--border)", borderRadius: 3, overflow: "hidden", position: "relative" }, children: /* @__PURE__ */ jsx("div", { id: "rsProgBar", style: { height: "100%", width: 0, background: "var(--accent)", transition: "width .3s" } }) }),
        /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsProgTxt", style: { marginTop: 4 }, children: "—" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "rsErr", style: { display: "none", marginTop: 6, color: "var(--neon-red)" } }),
      /* @__PURE__ */ jsx("div", { className: "cs-log", id: "rsLog", style: { display: "none", maxHeight: 170, overflow: "auto", fontSize: 11, marginTop: 8 } })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dd-note", id: "rsNote" })
  ] });
}
export {
  ResourcesPane
};
