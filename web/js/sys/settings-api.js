// 转译产物：源是同目录的 settings-api.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { ICO16 } from "../core/icons.js";
import { bindApiPane, apiStore } from "./settings-api-ctl.js";
function ApiPane() {
  const st = useSyncExternalStore(apiStore.subscribe, apiStore.get, apiStore.get);
  return /* @__PURE__ */ jsx(ApiPaneBody, { NEW: st.newMode }, st.v);
}
function ApiPaneBody({ NEW }) {
  const ref = useRef(null);
  useEffect(() => {
    const pane = ref.current;
    if (!pane) return;
    bindApiPane(pane, { newMode: NEW });
    return () => {
      if (pane.__cleanup) {
        pane.__cleanup();
        pane.__cleanup = null;
      }
    };
  }, []);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, id: "apiPane", children: [
    /* @__PURE__ */ jsx("div", { className: "tk-card", id: "aiWizard" }),
    /* @__PURE__ */ jsxs("details", { className: "tk-card", id: "apiAdvanced", open: NEW, children: [
      /* @__PURE__ */ jsx("summary", { style: { cursor: "pointer", fontSize: 11, fontWeight: 600, color: "var(--fg-bright)", userSelect: "none", marginBottom: 12 }, children: "高级设置（每家一套：网关、密钥与它自己的模型表）" }),
      /* @__PURE__ */ jsxs("div", { style: { borderTop: "1px solid var(--border)", paddingTop: 10 }, children: [
        /* @__PURE__ */ jsxs("div", { className: "dd-label", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }, children: [
          /* @__PURE__ */ jsx("span", { children: "配置方案" }),
          /* @__PURE__ */ jsx(
            "button",
            {
              className: "btn ghost",
              id: "profNew",
              title: "新建一套配置：填个名字，展开新卡片后填 BASE_URL、API Key 与模型表",
              style: { padding: "3px 10px", fontSize: 11, flexShrink: 0, display: NEW ? "none" : void 0 },
              children: "＋ 新建配置"
            }
          )
        ] }),
        /* @__PURE__ */ jsx("div", { id: "profList", style: { marginTop: 10, marginBottom: 4, display: "flex", flexDirection: "column", gap: 8 } }),
        /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: NEW ? "flex" : "none", gap: 8, marginTop: 14 }, children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              autoComplete: "off",
              type: "text",
              id: "profName",
              className: "dd-input",
              spellCheck: false,
              placeholder: "必填——新方案的名称（如：配置1 / 智谱 / 中转站）",
              style: { flex: 1, borderColor: "var(--accent)" }
            }
          ),
          /* @__PURE__ */ jsxs(
            "button",
            {
              className: "btn primary",
              id: "profSaveCur",
              title: "新建一套空白配置方案，建好后在卡片里填网关、密钥与模型表",
              style: { flexShrink: 0, whiteSpace: "nowrap" },
              children: [
                /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.save } }),
                " 创建方案"
              ]
            }
          ),
          /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apiNewCancel", children: "取消新建" })
        ] })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-actions", style: { marginTop: 16 }, children: [
        /* @__PURE__ */ jsxs("button", { className: "btn ghost", id: "apiOpenSettings", title: "在工具内打开 settings.json（Monaco 编辑）", children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }),
          " 打开 settings.json"
        ] }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apiProvision", title: "恢复 Claude 默认配置（settings 缺省项补全 + statusline 重铺 + 自带 MCP 注册/授权；已有配置不动，statusline 强制覆盖）", children: "↺ 恢复 Claude 默认配置" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-note", id: "apiNote" })
    ] })
  ] });
}
export {
  ApiPane
};
