// 转译产物：源是同目录的 settings-api.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { ICO16 } from "../core/icons.js";
import { API_MODEL_SLOTS } from "./settings-pure.js";
import { bindApiPane, apiStore, EYE_OPEN_SVG } from "./settings-api-ctl.js";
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
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsx("div", { className: "dd-cur", id: "aiWizard" }),
    /* @__PURE__ */ jsxs("details", { className: "dd-cur", id: "apiAdvanced", open: NEW, children: [
      /* @__PURE__ */ jsx("summary", { style: { cursor: "pointer", fontSize: 11, fontWeight: 600, color: "var(--fg-bright)", userSelect: "none", marginBottom: 12 }, children: "高级设置（手动填网关地址与模型）" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-cur", children: [
        /* @__PURE__ */ jsxs("div", { className: "dd-label", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }, children: [
          /* @__PURE__ */ jsx("span", { children: "配置方案（每家一套：网关、密钥与它自己的模型表）" }),
          /* @__PURE__ */ jsx(
            "button",
            {
              className: "btn ghost",
              id: "profNew",
              title: "新建一套配置：下方表单清空，填好保存即成新方案",
              style: { padding: "3px 10px", fontSize: 11, flexShrink: 0, display: NEW ? "none" : void 0 },
              children: "＋ 新建配置"
            }
          )
        ] }),
        /* @__PURE__ */ jsx("div", { id: "profList", style: { marginTop: 10, marginBottom: 4, display: "flex", flexDirection: "column", gap: 8 } }),
        /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 14 }, children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              autoComplete: "off",
              type: "text",
              id: "profName",
              className: "dd-input",
              spellCheck: false,
              placeholder: NEW ? "必填——新配置将保存为这个方案名" : "方案名，如：配置1 / 智谱 / 中转站",
              style: { flex: 1, borderColor: NEW ? "var(--accent)" : void 0 }
            }
          ),
          /* @__PURE__ */ jsxs(
            "button",
            {
              className: "btn ghost",
              id: "profSaveCur",
              title: "把当前 settings.json 整份（含 Token、网关、模型映射等）存为方案",
              style: { display: NEW ? "none" : void 0 },
              children: [
                /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.save } }),
                " 存当前为方案"
              ]
            }
          )
        ] }),
        /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 8 }, children: "每个方案是一家人工智能服务商（网关、密钥、它自己的模型表）。「设为默认」只影响终端里的 claude、机器人与没选过模型的新会话；已有会话用哪一家的哪个模型，在会话的模型菜单里选，互不影响。" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { paddingTop: 14, borderTop: "1px solid var(--border)" }, children: [
        /* @__PURE__ */ jsxs("div", { className: "dd-label", children: [
          "Claude API 配置",
          NEW ? /* @__PURE__ */ jsx("span", { style: { color: "var(--accent)" }, children: "（新建中——下方已清空，填好后点「保存为新方案」）" }) : null
        ] }),
        /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "写入 ~/.claude/settings.json 的 env——留空的项不改动。改动对新开的 Claude 会话生效。" }),
        /* @__PURE__ */ jsx("div", { className: "dd-label", style: { marginTop: 12 }, children: "API Token（ANTHROPIC_AUTH_TOKEN）" }),
        /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 6, marginTop: 6 }, children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              type: "text",
              id: "apiTokenInput",
              className: "dd-input",
              spellCheck: false,
              autoComplete: "off",
              placeholder: NEW ? "sk-…（新方案的 Token）" : "sk-…（留空保持不变）",
              style: { flex: 1 }
            }
          ),
          /* @__PURE__ */ jsx(
            "button",
            {
              className: "pass-eye",
              id: "apiTokenEye",
              type: "button",
              title: "显示/隐藏完整 Token",
              style: { width: 32, height: 32, flexShrink: 0 },
              dangerouslySetInnerHTML: { __html: EYE_OPEN_SVG }
            }
          )
        ] }),
        /* @__PURE__ */ jsx("div", { className: "dd-label", style: { marginTop: 12 }, children: "BASE_URL（网关地址，随方案切换）" }),
        /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6 }, children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              autoComplete: "off",
              type: "text",
              id: "apiBaseUrl",
              className: "dd-input",
              spellCheck: false,
              placeholder: "http://…（留空保持不变）",
              style: { flex: 1 }
            }
          ),
          /* @__PURE__ */ jsxs(
            "button",
            {
              className: "btn ghost",
              id: "apiProbe",
              title: "按上面的 BASE_URL + Token 向网关拉取可用模型列表",
              style: { flexShrink: 0, whiteSpace: "nowrap" },
              children: [
                /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.search } }),
                " 获取模型"
              ]
            }
          )
        ] }),
        /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "apiProbeOut", style: { marginTop: 6 }, children: "获取模型后，模型映射框可直接下拉选择" }),
        /* @__PURE__ */ jsx("div", { className: "dd-label", style: { marginTop: 12 }, children: "模型映射（MODEL 与 _NAME 成对写入，留空不改）" }),
        /* @__PURE__ */ jsx("div", { style: { display: "grid", gridTemplateColumns: "1fr", gap: 8, marginTop: 8 }, children: API_MODEL_SLOTS.map(([k, n, tip]) => /* @__PURE__ */ jsxs("label", { title: tip, style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0, cursor: "help" }, children: [
          /* @__PURE__ */ jsx("span", { style: { flexShrink: 0, width: 50, fontSize: 11, color: "var(--muted)" }, children: n }),
          /* @__PURE__ */ jsx(
            "input",
            {
              autoComplete: "off",
              type: "text",
              name: "dd_mk_" + k,
              className: "dd-input",
              "data-mk": k,
              spellCheck: false,
              placeholder: "不改",
              style: { flex: 1, minWidth: 0 }
            }
          ),
          /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              className: "btn ghost",
              "data-mk1m": k,
              title: k === "main" ? "声明支持 1M：给模型名加/去 [1M] 后缀" : "声明支持 1M：给模型名加/去 [1M] 后缀（网关按此后缀提供百万级上下文）",
              style: { flexShrink: 0, padding: "2px 7px", fontSize: 10 },
              children: "1M"
            }
          )
        ] }, k)) }),
        /* @__PURE__ */ jsxs("div", { className: "dd-sub", style: { marginTop: 8 }, children: [
          "档位是「模型别名」：名字不代表型号（网关没有 Opus，就把最强模型填进 Opus 档）。鼠标悬停每档看它什么时候被用到。",
          /* @__PURE__ */ jsx("b", { children: "1M" }),
          " 按钮 = 声明该档用百万级上下文版本（模型名加/去 ",
          /* @__PURE__ */ jsx("b", { children: "[1M]" }),
          " 后缀）。"
        ] }),
        /* @__PURE__ */ jsx("div", { className: "dd-label", style: { marginTop: 14 }, children: "上下文窗口与自动压缩" }),
        /* @__PURE__ */ jsxs("div", { style: { display: "grid", gridTemplateColumns: "1fr", gap: 8, marginTop: 8 }, children: [
          /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0 }, children: [
            /* @__PURE__ */ jsx("span", { style: { flexShrink: 0, width: 64, fontSize: 11, color: "var(--muted)" }, children: "压缩窗口" }),
            /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "apiCtxWindow", className: "dd-input", spellCheck: false, placeholder: "不改", style: { flex: 1, minWidth: 0 } })
          ] }),
          /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0 }, children: [
            /* @__PURE__ */ jsx("span", { style: { flexShrink: 0, width: 64, fontSize: 11, color: "var(--muted)" }, children: "最大上下文" }),
            /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "apiMaxCtx", className: "dd-input", spellCheck: false, placeholder: "不改", style: { flex: 1, minWidth: 0 } })
          ] }),
          /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0 }, children: [
            /* @__PURE__ */ jsx("span", { style: { flexShrink: 0, width: 64, fontSize: 11, color: "var(--muted)" }, children: "压缩阈值%" }),
            /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "apiCompactPct", className: "dd-input", spellCheck: false, placeholder: "不改", style: { flex: 1, minWidth: 0 } })
          ] })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 6 }, children: "压缩窗口 / 最大上下文 = tokens（如 200000），一般不用填：工具里的会话按每个模型的模型表定窗口，这两项只对终端里直接运行的 claude 起作用。压缩阈值 = 用到窗口的百分之几时自动压缩（如 85），留空 = 90%；终端里的 claude 由它自己换算，会略早一点。" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", alignItems: "center", gap: 10, marginTop: 14 }, children: [
        /* @__PURE__ */ jsx("button", { className: "btn primary", id: "apiSaveAll", children: NEW ? /* @__PURE__ */ jsxs(Fragment, { children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.save } }),
          " 保存为新方案"
        ] }) : /* @__PURE__ */ jsxs(Fragment, { children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.save } }),
          " 保存配置"
        ] }) }),
        NEW ? /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apiNewCancel", children: "取消新建" }) : null,
        /* @__PURE__ */ jsx("span", { className: "dd-sub", style: { margin: 0 }, children: "保存后新开的 Claude 会话生效（运行中的会话不变）。" })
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
