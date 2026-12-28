// 转译产物：源是同目录的 profile-models-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
function PmRow({ r, i, seq, ctl }) {
  return /* @__PURE__ */ jsxs("div", { className: "pm-row", "data-pm-i": i, style: { gridTemplateColumns: "minmax(0,1.5fr) minmax(0,0.9fr) 52px 34px 26px" }, children: [
    /* @__PURE__ */ jsx(
      "input",
      {
        autoComplete: "off",
        type: "text",
        className: "dd-input pm-id",
        "data-pm-id": true,
        value: r.id || "",
        list: "pm-models-" + seq,
        placeholder: "模型名（供应商给的 ID）",
        spellCheck: false,
        onChange: (e) => ctl.edit(i, "id", e.target.value)
      }
    ),
    /* @__PURE__ */ jsx(
      "input",
      {
        autoComplete: "off",
        type: "text",
        className: "dd-input pm-ctx",
        "data-pm-ctx": true,
        "data-orig": r.orig || "",
        value: r.ctx,
        placeholder: "未设置",
        spellCheck: false,
        title: "上下文窗口大小：tokens 整数，或 1M / 500K / 256K 这种（1M = 1000000，最大就是 1M）。留空 = 未设置（按保守值算，宁可早压缩）",
        onChange: (e) => ctl.edit(i, "ctx", e.target.value)
      }
    ),
    /* @__PURE__ */ jsxs(
      "label",
      {
        className: "pm-vis",
        title: "这个模型支持识图",
        style: { display: "flex", alignItems: "center", justifyContent: "flex-start", gap: 3, fontSize: 11, color: "var(--muted)", whiteSpace: "nowrap", cursor: "pointer", minWidth: 0 },
        children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              type: "checkbox",
              "data-pm-vis": true,
              checked: !!r.vision,
              style: { margin: 0, flexShrink: 0 },
              onChange: (e) => ctl.setVis(i, e.target.checked)
            }
          ),
          /* @__PURE__ */ jsx("span", { children: "支持" })
        ]
      }
    ),
    /* @__PURE__ */ jsxs("label", { className: "pm-dflt", title: "这个方案新建会话、没选模型时用它", children: [
      /* @__PURE__ */ jsx(
        "input",
        {
          type: "radio",
          name: "pm-dflt-" + seq,
          "data-pm-dflt": true,
          checked: !!r.dflt,
          onChange: () => ctl.setDflt(i)
        }
      ),
      /* @__PURE__ */ jsx("span", { children: "默认" })
    ] }),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "btn ghost icon-btn",
        "data-pm-del": true,
        title: "从模型表里移除这一行",
        style: { flexShrink: 0, width: 26, height: 26, padding: 0, justifyContent: "center" },
        onClick: () => ctl.del(i),
        children: "✕"
      }
    )
  ] });
}
function ProfileModels({ ctl }) {
  const st = useSyncExternalStore(ctl.store.subscribe, ctl.store.get, ctl.store.get);
  const rowsRef = useRef(null);
  const f = st.focus;
  useEffect(() => {
    if (!f || !rowsRef.current) return;
    const row = rowsRef.current.querySelector('[data-pm-i="' + f.idx + '"]');
    const inp = row && (row.querySelector("[data-pm-id]") || row);
    if (inp && inp.focus) inp.focus();
  }, [f && f.n]);
  const rows = st.rows;
  const list = st.probe && st.probe.list || [];
  const eyeSvg = st.showKey ? ICO16.eye : ICO16.eyeOff;
  return /* @__PURE__ */ jsxs("div", { className: "pm-table", "data-pm-host": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "pm-field dd-row", style: { alignItems: "center", marginBottom: 8, flexWrap: "nowrap" }, children: [
      /* @__PURE__ */ jsx("span", { className: "pm-label", style: { width: 66, flexShrink: 0, fontSize: 11, color: "var(--muted)" }, children: "BASE_URL" }),
      /* @__PURE__ */ jsx(
        "input",
        {
          autoComplete: "off",
          type: "text",
          className: "dd-input",
          "data-pm-base": true,
          value: st.base,
          placeholder: "http://…（网关地址）",
          spellCheck: false,
          style: { minWidth: 0 },
          onChange: (e) => ctl.setBase(e.target.value)
        }
      ),
      /* @__PURE__ */ jsxs(
        "button",
        {
          type: "button",
          className: "btn ghost",
          "data-pm-probe": true,
          disabled: !!(st.probe && st.probe.busy),
          title: "按上面的 BASE_URL + API Key 向网关拉取可用模型列表",
          style: { flexShrink: 0, whiteSpace: "nowrap", padding: "6px 8px", fontSize: 11 },
          onClick: () => ctl.probe(),
          children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.search } }),
            " 获取模型"
          ]
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "pm-field dd-row", style: { alignItems: "center", marginBottom: 8, flexWrap: "nowrap" }, children: [
      /* @__PURE__ */ jsx("span", { className: "pm-label", style: { width: 66, flexShrink: 0, fontSize: 11, color: "var(--muted)" }, children: "API Key" }),
      /* @__PURE__ */ jsx(
        "input",
        {
          autoComplete: "off",
          type: st.showKey ? "text" : "password",
          className: "dd-input",
          "data-pm-key": true,
          value: st.key,
          placeholder: "sk-…（API 密钥）",
          spellCheck: false,
          style: { minWidth: 0 },
          onChange: (e) => ctl.setKey(e.target.value)
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "pass-eye",
          "data-pm-eye": true,
          title: st.showKey ? "API Key 可见中，点击隐藏" : "API Key 已隐藏，点击显示",
          style: { width: 32, height: 32, flexShrink: 0 },
          onClick: () => ctl.toggleEye(),
          dangerouslySetInnerHTML: { __html: eyeSvg }
        }
      )
    ] }),
    /* @__PURE__ */ jsx("div", { className: "pm-probe-out", "data-pm-probe-out": true, style: { fontSize: 11, color: "var(--muted)", marginBottom: 6, minHeight: 16 }, children: st.probe && st.probe.msg || "" }),
    /* @__PURE__ */ jsx("datalist", { id: "pm-models-" + st.seq, children: list.map((m) => /* @__PURE__ */ jsx("option", { value: m }, m)) }),
    /* @__PURE__ */ jsxs("div", { className: "pm-head", style: { gridTemplateColumns: "minmax(0,1.5fr) minmax(0,0.9fr) 52px 34px 26px" }, children: [
      /* @__PURE__ */ jsx("span", { children: "模型" }),
      /* @__PURE__ */ jsx("span", { title: "上下文窗口大小（tokens），如 256K / 1M；留空按保守值算", children: "窗口" }),
      /* @__PURE__ */ jsx("span", { style: { textAlign: "left" }, children: "视觉" }),
      /* @__PURE__ */ jsx("span", { style: { textAlign: "center" }, children: "默认" }),
      /* @__PURE__ */ jsx("span", {})
    ] }),
    /* @__PURE__ */ jsx("div", { "data-pm-rows": true, ref: rowsRef, children: rows.map((r, i) => /* @__PURE__ */ jsx(PmRow, { r, i, seq: st.seq, ctl }, i)) }),
    /* @__PURE__ */ jsxs("div", { className: "pm-acts", children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-pm-add": true, onClick: () => ctl.add(), children: "＋ 添加模型" }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", "data-pm-save": true, disabled: !!st.saving, onClick: () => ctl.save(), children: "保存" }),
      /* @__PURE__ */ jsx("span", { className: "pm-tip", children: "窗口留空 = 未设置（按保守值，宁可早压缩）。保存后对新起的会话生效。" })
    ] })
  ] });
}
function mountProfileModelsPanel(host, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(/* @__PURE__ */ jsx(ProfileModels, { ctl })));
  return root;
}
export {
  ProfileModels,
  mountProfileModelsPanel
};
