// 转译产物：源是同目录的 profile-models-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
function PmRow({ r, i, seq, ctl }) {
  return /* @__PURE__ */ jsxs("div", { className: "pm-row", "data-pm-i": i, children: [
    /* @__PURE__ */ jsx(
      "input",
      {
        autoComplete: "off",
        type: "text",
        className: "dd-input pm-id",
        "data-pm-id": true,
        value: r.id || "",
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
        style: { flexShrink: 0 },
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
  return /* @__PURE__ */ jsxs("div", { className: "pm-table", "data-pm-host": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "pm-head", children: [
      /* @__PURE__ */ jsx("span", { children: "模型" }),
      /* @__PURE__ */ jsx("span", { children: "窗口（tokens）" }),
      /* @__PURE__ */ jsx("span", { children: "默认" }),
      /* @__PURE__ */ jsx("span", {})
    ] }),
    /* @__PURE__ */ jsx("div", { "data-pm-rows": true, ref: rowsRef, children: rows.map((r, i) => /* @__PURE__ */ jsx(PmRow, { r, i, seq: st.seq, ctl }, i)) }),
    /* @__PURE__ */ jsxs("div", { className: "pm-acts", children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-pm-add": true, onClick: () => ctl.add(), children: "＋ 添加模型" }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", "data-pm-save": true, disabled: !!st.saving, onClick: () => ctl.save(), children: "保存模型表" }),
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
