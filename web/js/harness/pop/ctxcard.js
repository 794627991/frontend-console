// 转译产物：源是同目录的 ctxcard.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { Fragment as Fragment2, useEffect, useLayoutEffect, useState } from "react";
import { interval } from "../../core/timers.js";
import { ctxCardView, ctxWaitKind } from "../composer/model.js";
import { useUi } from "../useui.js";
function CtxCard({ store, anchor, host }) {
  const ring = useUi(store, "ctxRing");
  const base = useUi(store, "compactBase");
  const busy = useUi(store, "busy");
  const tps = useUi(store, "tps");
  const hold = useUi(store, "hold");
  const asks = useUi(store, "askCards");
  const [, setTick] = useState(0);
  const live = !!(busy && tps && tps.live > 0 && tps.liveAt > 0);
  useEffect(() => {
    if (!live) return void 0;
    const ac = new AbortController();
    interval(() => setTick((n) => n + 1), 500, ac.signal);
    return () => ac.abort();
  }, [live]);
  const v = ctxCardView(ring, base, busy, tps, void 0, ctxWaitKind(hold, asks));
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
    /* @__PURE__ */ jsxs("div", { className: "hg-ctx-line", children: [
      "缓存命中率 ",
      v.hit,
      /* @__PURE__ */ jsx("span", { className: "hg-ctx-dim", children: "（本会话累计）" })
    ] }),
    v.bits ? /* @__PURE__ */ jsx("div", { className: "hg-ctx-line", children: v.bits }) : null,
    v.est ? /* @__PURE__ */ jsx("div", { className: "hg-ctx-dim", children: v.est }) : null
  ] });
}
export {
  CtxCard
};
