// 转译产物：源是同目录的 rail.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { raf, rafSlot } from "../../core/raf.js";
import { useFlow, useSource } from "./bits.js";
import { RAIL_MIN_TICKS, railActive, railTarget, waitStep } from "./railmodel.js";
const PAGE = 0.8;
const EDGE = 8;
function Rail({ el }) {
  const { model, nav, scrollEl, signal } = useFlow();
  const api = useSource(nav);
  const snap = useSource(model.view);
  const ticks = useSource(model.ticks);
  const count = ticks.length;
  const [at, setAt] = useState({ at: 0, bottom: true });
  const [flip, setFlip] = useState({ up: false, dn: false });
  const [wait, setWait] = useState(null);
  const scRef = useRef(null);
  const active = railActive(ticks, at.at, at.bottom);
  const look = () => {
    if (api) setAt(api.where());
  };
  const pager = () => {
    const sc = scRef.current;
    if (!sc) return;
    const over = sc.scrollHeight - sc.clientHeight > EDGE;
    setFlip((old) => {
      const next = { up: over && sc.scrollTop > EDGE, dn: over && sc.scrollTop + sc.clientHeight < sc.scrollHeight - EDGE };
      return old.up === next.up && old.dn === next.dn ? old : next;
    });
  };
  const pick = (k) => {
    const t = railTarget(ticks, snap.units, k);
    if (!t || !api) return;
    if (t.need) {
      api.stay();
      setWait({ key: t.key, tries: 0 });
      return;
    }
    setWait(null);
    api.jump(t);
  };
  useEffect(() => {
    if (!wait || !api) return void 0;
    const k = ticks.findIndex((t2) => t2.key === wait.key);
    if (k < 0) {
      setWait(null);
      return void 0;
    }
    const t = railTarget(ticks, snap.units, k);
    const act = waitStep(wait.tries, { has: !t.need, older: snap.older, loading: snap.loading });
    if (act === "jump") {
      setWait(null);
      api.jump(t);
    } else if (act === "fetch") {
      setWait({ key: wait.key, tries: wait.tries + 1 });
      model.loadOlder(ticks[k].at);
    } else if (act === "give") setWait(null);
    return void 0;
  }, [wait, snap, ticks, api, model]);
  useLayoutEffect(() => {
    el.classList.toggle("show", count >= RAIL_MIN_TICKS);
  }, [el, count]);
  useEffect(() => () => el.classList.remove("show"), [el]);
  useEffect(() => {
    if (!api || count < RAIL_MIN_TICKS) return void 0;
    const slot = rafSlot(look, signal);
    scrollEl.addEventListener("scroll", () => slot.ask(), { signal, passive: true });
    look();
    return () => slot.cancel();
  }, [api, scrollEl, signal, count]);
  useLayoutEffect(() => {
    const sc = scRef.current;
    if (!sc) return void 0;
    pager();
    const t = active >= 0 ? sc.children[active] : null;
    if (t) {
      const want = t.offsetTop - sc.clientHeight / 2;
      if (Math.abs(want - sc.scrollTop) > 40) sc.scrollTop = want;
    }
    raf(pager, signal);
    return void 0;
  });
  if (!el) return null;
  return createPortal(
    /* @__PURE__ */ jsx(RailTicks, { ticks, active, wait: wait ? wait.key : "", flip, onPick: pick, onScroll: pager, scrollRef: scRef }),
    el
  );
}
function RailTicks({ ticks, active, wait, flip, onPick, onScroll, scrollRef }) {
  const page = (dir) => {
    const sc = scrollRef.current;
    if (sc) sc.scrollTop += dir * sc.clientHeight * PAGE;
  };
  const cls = (t, k) => {
    if (k === active) return "fl-rail-t act";
    return t.key === wait ? "fl-rail-t wait" : "fl-rail-t";
  };
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("button", { type: "button", className: "fl-rail-pg up", title: "更早", hidden: !flip.up, onClick: () => page(-1), children: "▲" }),
    /* @__PURE__ */ jsx("div", { className: "fl-rail-scroll", ref: scrollRef, onScroll, children: ticks.map((t, k) => /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: cls(t, k),
        "data-turn": t.key,
        title: t.text || "跳转",
        "aria-label": "跳转到第 " + (k + 1) + " 条提问",
        onClick: () => onPick(k),
        children: /* @__PURE__ */ jsx("i", {})
      },
      t.key
    )) }),
    /* @__PURE__ */ jsx("button", { type: "button", className: "fl-rail-pg dn", title: "更近", hidden: !flip.dn, onClick: () => page(1), children: "▼" })
  ] });
}
export {
  Rail,
  RailTicks
};
