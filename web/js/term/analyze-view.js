// 转译产物：源是同目录的 analyze-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { analyzeStore } from "./term-assist-state.js";
const CARDS = [
  { kw: "error", cls: "err", label: "ERROR", title: "点击查看最近 ERROR 条目" },
  { kw: "warning", cls: "warn", label: "WARNING", title: "点击查看最近 WARNING 条目" },
  { kw: "info", cls: "info", label: "INFO", title: "点击查看最近 INFO 条目" },
  { kw: "success", cls: "ok", label: "SUCCESS", title: "点击查看最近 SUCCESS 条目" }
];
const analyzeApi = {
  showList: null,
  // (kw) => void
  jump: null,
  // (item) => void
  flush: (fn) => flushSync(fn)
};
function StatCards() {
  const st = useSyncExternalStore(analyzeStore.subscribe, analyzeStore.get, analyzeStore.get);
  if (!st.cards) {
    return /* @__PURE__ */ jsx("div", { className: "cmd-empty", children: "无活动连接" });
  }
  return CARDS.map((c) => /* @__PURE__ */ jsxs(
    "div",
    {
      className: "stat-card " + c.cls,
      "data-kw": c.kw,
      style: { cursor: "pointer" },
      title: c.title,
      onClick: () => analyzeApi.showList && analyzeApi.showList(c.kw),
      children: [
        /* @__PURE__ */ jsx("div", { className: "label", children: c.label }),
        /* @__PURE__ */ jsx("div", { className: "value", children: st.cards[c.kw] })
      ]
    },
    c.kw
  ));
}
function AnalyzeList() {
  const st = useSyncExternalStore(analyzeStore.subscribe, analyzeStore.get, analyzeStore.get);
  if (!st.listKw) {
    return /* @__PURE__ */ jsx("div", { className: "cmd-empty", children: "点击 ERROR/WARNING/INFO/SUCCESS 卡片查看最近条目" });
  }
  if (!st.items.length) {
    const label = st.listKw.toUpperCase();
    return /* @__PURE__ */ jsxs("div", { className: "cmd-empty", children: [
      "无 ",
      label,
      " 条目"
    ] });
  }
  return st.items.map((it, i) => /* @__PURE__ */ jsx(
    "div",
    {
      className: "cluster-item",
      "data-idx": i,
      title: it.text,
      onClick: () => analyzeApi.jump && analyzeApi.jump(it),
      children: it.text
    },
    i
  ));
}
function mountAnalyze() {
  const cards = document.getElementById("statCards");
  const list = document.getElementById("clusterList");
  const title = document.getElementById("analyzeListTitle");
  if (!cards && !list) return null;
  const roots = [];
  if (cards) {
    const r = createRoot(cards);
    analyzeApi.flush(() => r.render(/* @__PURE__ */ jsx(StatCards, {})));
    roots.push(r);
  }
  if (list) {
    const r = createRoot(list);
    analyzeApi.flush(() => r.render(/* @__PURE__ */ jsx(AnalyzeList, {})));
    roots.push(r);
  }
  void title;
  return { roots, unmount() {
    for (const r of roots) {
      try {
        analyzeApi.flush(() => r.unmount());
      } catch (_) {
        try {
          r.unmount();
        } catch (_2) {
        }
      }
    }
  } };
}
if (typeof document !== "undefined") {
  try {
    mountAnalyze();
  } catch (e) {
    console.error("[term] 面板挂载失败", e);
  }
}
export {
  AnalyzeList,
  StatCards,
  analyzeApi,
  mountAnalyze
};
