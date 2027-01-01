// 转译产物：源是同目录的 ctxcard.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useState } from "react";
import { interval } from "../../core/timers.js";
import { ctxCardView, ctxWaitKind } from "../composer/model.js";
import { useUi } from "../useui.js";
const legBody = (p) => /* @__PURE__ */ jsxs(Fragment, { children: [
  /* @__PURE__ */ jsx("i", { className: "hg-ctx-dot", "data-k": p.id }),
  /* @__PURE__ */ jsx("span", { className: "hg-ctx-name", children: p.label }),
  /* @__PURE__ */ jsx("span", { className: "hg-ctx-num", children: p.pct })
] });
function CtxParts({ v }) {
  const [open, setOpen] = useState(null);
  return /* @__PURE__ */ jsxs("div", { className: "hg-ctx-parts", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-ctx-cap", children: [
      /* @__PURE__ */ jsx("b", { children: "估算占比" }),
      v.note ? /* @__PURE__ */ jsxs("span", { className: "hg-ctx-dim", children: [
        " · ",
        v.note
      ] }) : null
    ] }),
    v.parts ? /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx("div", { className: "hg-ctx-seg", children: v.parts.map((p) => /* @__PURE__ */ jsx("i", { "data-k": p.id, style: { width: p.pct } }, p.id)) }),
      /* @__PURE__ */ jsx("div", { className: "hg-ctx-legend", children: v.parts.map((p) => /* @__PURE__ */ jsxs("div", { className: "hg-ctx-leg", children: [
        p.items.length ? /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "hg-ctx-row hg-ctx-toggle",
            "data-ctx-part": p.id,
            "aria-expanded": open === p.id,
            onClick: () => setOpen(open === p.id ? null : p.id),
            children: legBody(p)
          }
        ) : /* @__PURE__ */ jsx("div", { className: "hg-ctx-row", "data-ctx-part": p.id, children: legBody(p) }),
        open === p.id ? /* @__PURE__ */ jsx("ul", { className: "hg-ctx-items", children: p.items.map((it, i) => /* @__PURE__ */ jsxs("li", { title: it.name, children: [
          /* @__PURE__ */ jsx("span", { className: "hg-ctx-item", children: it.name }),
          /* @__PURE__ */ jsx("span", { className: "hg-ctx-num", children: it.tokens })
        ] }, it.name + "#" + i)) }) : null
      ] }, p.id)) })
    ] }) : null
  ] });
}
function CtxRows({ title, rows }) {
  if (!rows.length) return null;
  return /* @__PURE__ */ jsxs("div", { className: "hg-ctx-group", children: [
    /* @__PURE__ */ jsx("div", { className: "hg-ctx-cap", children: /* @__PURE__ */ jsx("b", { children: title }) }),
    rows.map((r) => /* @__PURE__ */ jsxs("div", { className: "hg-ctx-kv", "data-ctx-k": r.k, children: [
      /* @__PURE__ */ jsxs("span", { className: "hg-ctx-k", children: [
        r.k === "live" ? /* @__PURE__ */ jsx("i", { className: "hg-ctx-live", "aria-hidden": "true" }) : null,
        r.label
      ] }),
      /* @__PURE__ */ jsx("span", { className: "hg-ctx-num", children: r.value })
    ] }, r.k))
  ] });
}
function CtxCard({ store, anchor, host }) {
  const ring = useUi(store, "ctxRing");
  const base = useUi(store, "compactBase");
  const busy = useUi(store, "busy");
  const tps = useUi(store, "tps");
  const asks = useUi(store, "askCards");
  const bd = useUi(store, "ctxBreakdown");
  const rs = useUi(store, "reqStats");
  const [, setTick] = useState(0);
  const live = !!(busy && tps && tps.live > 0 && tps.liveAt > 0);
  useEffect(() => {
    if (!live) return void 0;
    const ac = new AbortController();
    interval(() => setTick((n) => n + 1), 500, ac.signal);
    return () => ac.abort();
  }, [live]);
  const v = ctxCardView(ring, base, busy, tps, void 0, ctxWaitKind(asks), bd, rs);
  const place = () => {
    if (!host || !anchor) return;
    const rc = anchor.getBoundingClientRect();
    host.style.right = Math.max(8, Math.round(window.innerWidth - rc.right)) + "px";
    host.style.bottom = Math.round(window.innerHeight - rc.top + 10) + "px";
  };
  useLayoutEffect(place);
  useLayoutEffect(() => {
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [anchor, host]);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-ctx-head", children: [
      /* @__PURE__ */ jsx("b", { children: "上下文容量" }),
      /* @__PURE__ */ jsx("span", { children: v.head })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-ctx-bar", children: /* @__PURE__ */ jsx("i", { style: { width: v.pct + "%", background: v.barCol } }) }),
    v.parts ? /* @__PURE__ */ jsx(CtxParts, { v: v.parts }) : null,
    v.waiting ? /* @__PURE__ */ jsx("div", { className: "hg-ctx-dim hg-ctx-note", children: v.waiting }) : null,
    /* @__PURE__ */ jsx(CtxRows, { title: "速度", rows: v.speed }),
    /* @__PURE__ */ jsx(CtxRows, { title: "用量", rows: v.usage }),
    v.est ? /* @__PURE__ */ jsx("div", { className: "hg-ctx-dim hg-ctx-note", children: v.est }) : null
  ] });
}
export {
  CtxCard
};
