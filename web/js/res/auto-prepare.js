// 转译产物：源是同目录的 auto-prepare.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { apApi, mountAutoPrepare } from "./auto-prepare-ctl.js";
import { explainError, fmtSize, autoModel, TONE, BTN } from "./auto-prepare-pure.js";
function Row({ r, onAct: onAct2 }) {
  return /* @__PURE__ */ jsxs("div", { className: "ap-row", children: [
    /* @__PURE__ */ jsx("span", { className: "ap-name", title: r.effect || void 0, children: r.name }),
    /* @__PURE__ */ jsx("span", { className: "ap-state", style: { color: TONE[r.tone] }, children: r.state }),
    r.why ? /* @__PURE__ */ jsx("span", { className: "ap-why dd-sub", children: r.why }) : null,
    r.progress ? /* @__PURE__ */ jsx("span", { className: "ap-why dd-sub ap-num", children: fmtSize(r.progress.got) + " / " + fmtSize(r.progress.total) }) : !r.why && r.size && r.state !== "已跳过" ? /* @__PURE__ */ jsxs("span", { className: "ap-why dd-sub", children: [
      "约 ",
      fmtSize(r.size * 1048576)
    ] }) : null,
    /* @__PURE__ */ jsx("span", { className: "ap-btns", children: r.actions.map((a) => /* @__PURE__ */ jsx(
      "button",
      {
        className: "btn ghost",
        type: "button",
        title: BTN[a][1],
        "data-act": a,
        "data-kind": r.kind,
        onClick: () => onAct2(a, r.kind),
        children: BTN[a][0]
      },
      a
    )) })
  ] });
}
function AutoPrepare({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const m = autoModel(st.snap, st.poll);
  const cur = m.rows.find((r) => r.progress);
  const pct = cur && cur.progress.total ? Math.min(100, Math.round(cur.progress.got * 100 / cur.progress.total)) : 0;
  const detail = cur && cur.progress.total ? fmtSize(cur.progress.got) + " / " + fmtSize(cur.progress.total) : "";
  const compact = !!(ctl && ctl.compact);
  const headText = !st.loaded && !st.headErr ? "读取中…" : st.headErr || m.head.text;
  const headColor = st.headErr ? TONE.bad : !st.loaded ? TONE.muted : TONE[m.head.tone] || "";
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "dd-label", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }, children: [
      /* @__PURE__ */ jsx("span", { children: "运行环境（打开工具时自动准备缺少的组件）" }),
      /* @__PURE__ */ jsxs(
        "label",
        {
          title: "关掉后打开工具不再自动下载安装；勾选依赖后仍可手动安装",
          style: { display: "flex", alignItems: "center", gap: 6, fontWeight: 400, fontSize: 11, cursor: "pointer" },
          children: [
            /* @__PURE__ */ jsx(
              "input",
              {
                type: "checkbox",
                checked: m.enabled,
                disabled: !!st.swDisabled,
                onChange: (e) => ctl.toggle(e.target.checked)
              }
            ),
            /* @__PURE__ */ jsx("span", { children: "打开工具时自动准备" })
          ]
        }
      )
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "缺什么装什么；没网就等下次打开再试，不影响工具使用。" }),
    /* @__PURE__ */ jsxs("div", { className: "ap-head", style: { marginTop: 8, color: headColor }, children: [
      /* @__PURE__ */ jsx("span", { children: headText }),
      detail && !compact ? /* @__PURE__ */ jsxs("span", { className: "ap-num", style: { color: "var(--muted)", fontWeight: 400 }, children: [
        " （",
        detail,
        "）"
      ] }) : null
    ] }),
    /* @__PURE__ */ jsx("div", { className: "ap-bar", style: { display: !compact && cur && cur.progress.total ? void 0 : "none" }, children: /* @__PURE__ */ jsx("i", { style: { display: "block", width: pct + "%" } }) }),
    /* @__PURE__ */ jsx("div", { className: "ap-btns", style: { display: (compact ? m.buttons.filter((b) => b !== "start") : m.buttons).length ? void 0 : "none", margin: "4px 0 0" }, children: (compact ? m.buttons.filter((b) => b !== "start") : m.buttons).map((b) => /* @__PURE__ */ jsx(
      "button",
      {
        className: "btn ghost",
        type: "button",
        title: BTN[b][1],
        "data-act": b,
        onClick: () => ctl.act(b),
        children: BTN[b][0]
      },
      b
    )) }),
    !compact ? /* @__PURE__ */ jsx("div", { style: { marginTop: 2 }, children: m.rows.map((r) => /* @__PURE__ */ jsxs("div", { className: "ap-row", style: { display: "flex", alignItems: "center", gap: 8, padding: "4px 0" }, children: [
      /* @__PURE__ */ jsx("span", { className: "ap-name", style: { fontWeight: 600, color: "var(--fg-bright)" }, title: r.effect || void 0, children: r.name }),
      /* @__PURE__ */ jsx("span", { className: "ap-state", style: { color: TONE[r.tone], fontSize: 11 }, children: r.state }),
      r.why ? /* @__PURE__ */ jsx("span", { className: "ap-why dd-sub", style: { flex: 1, minWidth: 0 }, children: r.why }) : /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
      r.progress ? /* @__PURE__ */ jsx("span", { className: "ap-why dd-sub ap-num", children: fmtSize(r.progress.got) + " / " + fmtSize(r.progress.total) }) : r.size && r.state !== "已跳过" ? /* @__PURE__ */ jsxs("span", { className: "ap-why dd-sub", children: [
        "约 ",
        fmtSize(r.size * 1048576)
      ] }) : null,
      /* @__PURE__ */ jsx("span", { className: "ap-btns", children: r.actions.map((a) => /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost",
          type: "button",
          title: BTN[a][1],
          "data-act": a,
          "data-kind": r.kind,
          onClick: () => onAct(a, r.kind),
          style: { padding: "2px 8px", fontSize: 11 },
          children: BTN[a][0]
        },
        a
      )) })
    ] }, r.kind)) }) : null,
    !compact ? /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 4 }, children: m.readyNames.length ? "✓ 已就绪：" + m.readyNames.join("、") : "" }) : null,
    /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { display: st.say ? void 0 : "none", color: "var(--neon-red)" }, children: st.say })
  ] });
}
function mountAutoPreparePanel(host, store, ctl) {
  host.innerHTML = "";
  const root = createRoot(host);
  flushSync(() => root.render(/* @__PURE__ */ jsx(AutoPrepare, { store, ctl })));
  return root;
}
apApi.mountPane = mountAutoPreparePanel;
export {
  AutoPrepare,
  autoModel,
  explainError,
  fmtSize,
  mountAutoPrepare,
  mountAutoPreparePanel
};
