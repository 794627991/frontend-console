// 转译产物：源是同目录的 dir.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useMemo, useState } from "react";
import { interval } from "../../core/timers.js";
import { useUi } from "../useui.js";
function errSec(msg) {
  return /* @__PURE__ */ jsx("section", { className: "hg-dyn-sec", "data-hg-sec": "dir", children: /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sec-head", children: [
    "[hg-dyn] 分区渲染异常 目录 ",
    msg
  ] }) });
}
function DirRow({ r, on, k }) {
  return /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "hg-sub-dir-row " + r.st,
      "data-hg-dir": r.tid,
      "data-hg-dir-rpl": r.rpl,
      title: r.title,
      onClick: () => on.dirClick(r.tid, r.rpl === "1"),
      children: [
        /* @__PURE__ */ jsx("span", { className: "hg-sub-dir-ico", children: r.ico }),
        /* @__PURE__ */ jsxs("span", { className: "hg-sub-dir-main", children: [
          /* @__PURE__ */ jsxs("span", { className: "hg-sub-dir-t1", children: [
            /* @__PURE__ */ jsx("span", { className: "hg-sub-dir-title", children: r.title }),
            /* @__PURE__ */ jsx("span", { className: "hg-sub-dir-st", children: r.state })
          ] }),
          r.sum ? /* @__PURE__ */ jsx("span", { className: "hg-sub-dir-sum", children: r.sum }) : null
        ] }),
        r.time ? /* @__PURE__ */ jsx("span", { className: "hg-sub-dir-time", children: r.time }) : null
      ]
    },
    k
  );
}
function renderBody(view, on) {
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("div", { className: "hg-sub-dir-head", children: "子智能体目录" }),
    /* @__PURE__ */ jsxs("div", { className: "hg-sub-dir-sec", children: [
      "正在运行 · ",
      view.running.length
    ] }),
    view.running.length ? view.running.map((r) => DirRow({ r, on, k: r.tid })) : /* @__PURE__ */ jsx("div", { className: "hg-sub-dir-empty", children: "没有正在运行的子智能体" }),
    /* @__PURE__ */ jsxs("div", { className: "hg-sub-dir-sec", children: [
      "已结束 · ",
      view.endedN,
      view.folded ? `（显示前 ${view.max}）` : ""
    ] }),
    view.shown.length ? view.shown.map((r) => DirRow({ r, on, k: r.tid })) : /* @__PURE__ */ jsx("div", { className: "hg-sub-dir-empty", children: "还没有已结束的子智能体" }),
    view.endedN > view.max ? /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "hg-sub-dir-more",
        "data-hg-dir-toggle": view.folded ? "open" : "close",
        onClick: () => on.dirToggle(!view.folded),
        children: view.folded ? `▼ 展开全部（还有 ${view.endedN - view.max} 个）` : "▲ 收起"
      }
    ) : null
  ] });
}
function DirPage({ store, on, tid }) {
  const rev = useUi(store, "capsuleRev");
  const active = useUi(store, "subActive") === tid;
  const subOpen = useUi(store, "subOpen");
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => {
    if (!active) return null;
    try {
      return on.view(now);
    } catch (e) {
      console.error("[hg-sub-dir] 目录视图模型异常", e);
      return { err: String(e && e.message || e), ticking: false };
    }
  }, [on, active, now, rev]);
  useEffect(() => {
    if (active && subOpen) setNow(Date.now());
  }, [active, subOpen]);
  const ticking = !!(view && view.ticking);
  useEffect(() => {
    if (!active || !ticking || !subOpen) return void 0;
    const id = interval(() => {
      if (typeof document === "undefined" || !document.hidden) setNow(Date.now());
    }, 1e3);
    return () => clearInterval(id);
  }, [active, ticking, subOpen]);
  if (!view) return null;
  if (view.err) return errSec(view.err);
  try {
    return renderBody(view, on);
  } catch (e) {
    console.error("[hg-sub-dir] 分区渲染异常 目录", e);
    return errSec(String(e && e.message || e));
  }
}
export {
  DirPage
};
