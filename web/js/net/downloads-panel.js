// 转译产物：源是同目录的 downloads-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ACT_LABEL, barClass, rowActs, rowPct, stateText } from "./downloads-pure.js";
function DownloadRow({ r, canCancel, onAct }) {
  const pct = rowPct(r);
  const sv = stateText(r);
  const acts = rowActs(r, canCancel);
  return /* @__PURE__ */ jsxs("div", { className: "dl-row", "data-id": r.id, children: [
    /* @__PURE__ */ jsxs("div", { className: "dl-r1", children: [
      /* @__PURE__ */ jsx("span", { className: "dl-name", title: r.path || r.filename, children: r.filename }),
      r.state === "in_progress" && r.total ? /* @__PURE__ */ jsxs("span", { className: "dl-size", children: [
        pct,
        "%"
      ] }) : null
    ] }),
    /* @__PURE__ */ jsx("div", { className: barClass(r), children: /* @__PURE__ */ jsx("i", { style: { width: pct + "%" } }) }),
    /* @__PURE__ */ jsxs("div", { className: "dl-r2", children: [
      /* @__PURE__ */ jsx("span", { className: "dl-state" + (r.state === "interrupted" ? " bad" : ""), title: sv, children: sv }),
      acts.map((a) => /* @__PURE__ */ jsx(
        "button",
        {
          className: "dl-btn" + (a === "cancel" ? " warn" : ""),
          "data-act": a,
          onClick: () => onAct(r.id, a),
          children: ACT_LABEL[a]
        },
        a
      ))
    ] })
  ] });
}
function DownloadPanel({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const dirTitle = "下载目录：" + st.dir + "（点击打开）。可在 设置 → 数据目录 里修改";
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "dl-head", children: [
      /* @__PURE__ */ jsx("span", { className: "dl-title", children: "下载" }),
      /* @__PURE__ */ jsx("span", { className: "dl-dir", "data-dl": "dir", title: dirTitle, onClick: () => ctl.onDirClick(), children: st.dir }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "dl-btn",
          "data-dl": "clear",
          title: "清掉已结束的记录（不删文件）",
          onClick: () => ctl.onClear(),
          children: "清空记录"
        }
      ),
      /* @__PURE__ */ jsx("button", { className: "dl-btn", "data-dl": "close", title: "关闭（Esc）", onClick: () => ctl.onClose(), children: "✕" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dl-body", children: st.rows.length ? st.rows.map((r) => /* @__PURE__ */ jsx(DownloadRow, { r, canCancel: ctl.canCancel(), onAct: ctl.onAct }, r.id)) : /* @__PURE__ */ jsx("div", { className: "dl-empty", children: "还没有下载记录" }) }),
    /* @__PURE__ */ jsx("div", { className: "dl-foot", children: "下载不弹保存窗口，文件直接存进下载目录。删除下载文件请到 设置 → 数据目录。" })
  ] });
}
function mountDownloadPanel(panel, store, ctl) {
  const root = createRoot(panel);
  root.render(/* @__PURE__ */ jsx(DownloadPanel, { store, ctl }));
  return root;
}
export {
  DownloadPanel,
  mountDownloadPanel
};
