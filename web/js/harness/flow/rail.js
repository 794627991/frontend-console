// 转译产物：源是同目录的 rail.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { raf, rafSlot } from "../../core/raf.js";
import { useFlow, useSource } from "./bits.js";
import { _UI } from "../base.js";
import { useUi } from "../useui.js";
import { RAIL_MIN_TICKS, railActive, railBring, railPeak, railTarget, waitStep } from "./railmodel.js";
function Rail({ el }) {
  const { model, nav, scrollEl, signal } = useFlow();
  const focusSub = useUi(_UI, "focusSub");
  const api = useSource(nav);
  const snap = useSource(model.view);
  const ticks = useSource(model.ticks);
  const count = ticks.length;
  const [at, setAt] = useState({ at: 0, bottom: true });
  const [wait, setWait] = useState(null);
  const scRef = useRef(null);
  const active = railActive(ticks, at.at, at.bottom);
  const look = () => {
    if (api) setAt(api.where());
  };
  const more = () => {
    const sc = scRef.current;
    if (!sc) return;
    el.classList.toggle("more-up", sc.scrollTop > 1);
    el.classList.toggle("more-dn", sc.scrollTop + sc.clientHeight < sc.scrollHeight - 1);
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
    const act = waitStep(wait.tries, { has: !t.need, older: snap.older, gaps: snap.gaps, loading: snap.loading });
    if (act === "jump") {
      setWait(null);
      api.jump(t);
    } else if (act === "fetch") {
      setWait({ key: wait.key, tries: wait.tries + 1 });
      model.jumpTo(ticks[k].at);
    } else if (act === "give") setWait(null);
    return void 0;
  }, [wait, snap, ticks, api, model]);
  useLayoutEffect(() => {
    el.classList.toggle("show", !focusSub && count >= RAIL_MIN_TICKS);
  }, [el, count, focusSub]);
  useEffect(() => () => el.classList.remove("show", "more-up", "more-dn"), [el]);
  useLayoutEffect(() => {
    const sc = scRef.current;
    const t = active >= 0 ? sc && sc.children[active] : null;
    if (!t) return;
    const to = railBring(t.offsetTop, t.offsetHeight, sc.scrollTop, sc.clientHeight);
    if (to !== null) sc.scrollTop = to;
  }, [active, count]);
  useEffect(() => {
    if (!api || count < RAIL_MIN_TICKS) return void 0;
    const slot = rafSlot(look, signal);
    scrollEl.addEventListener("scroll", () => slot.ask(), { signal, passive: true });
    look();
    return () => slot.cancel();
  }, [api, scrollEl, signal, count]);
  useLayoutEffect(() => {
    more();
    raf(more, signal);
    return void 0;
  });
  useEffect(() => {
    const sc = scRef.current;
    if (!sc) return void 0;
    const slot = rafSlot(more, signal);
    sc.addEventListener("scroll", () => slot.ask(), { signal, passive: true });
    return () => slot.cancel();
  }, [signal]);
  if (!el) return null;
  return createPortal(/* @__PURE__ */ jsx(RailTicks, { ticks, active, wait: wait ? wait.key : "", onPick: pick, scrollRef: scRef }), el);
}
function RailTicks({ ticks, active, wait, onPick, scrollRef }) {
  const [near, setNear] = useState(-1);
  const cls = (t, k) => {
    const p = railPeak(near, k);
    return "fl-rail-t" + (p ? " " + p : "") + (k === active ? " act" : t.key === wait ? " wait" : "");
  };
  return /* @__PURE__ */ jsx("div", { className: "fl-rail-scroll", ref: scrollRef, onPointerLeave: () => setNear(-1), children: ticks.map((t, k) => /* @__PURE__ */ jsx(
    "button",
    {
      type: "button",
      className: cls(t, k),
      "data-turn": t.key,
      title: t.text || "跳转",
      "aria-label": "跳转到第 " + (k + 1) + " 条提问",
      onPointerEnter: () => setNear(k),
      onPointerLeave: () => setNear(-1),
      onFocus: () => setNear(k),
      onBlur: () => setNear(-1),
      onClick: () => onPick(k),
      children: /* @__PURE__ */ jsx("i", {})
    },
    t.key
  )) });
}
export {
  Rail,
  RailTicks
};
