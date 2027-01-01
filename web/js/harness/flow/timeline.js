// 转译产物：源是同目录的 timeline.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useCallback, useContext, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { elementScroll, useVirtualizer } from "@tanstack/react-virtual";
import { raf, rafSlot } from "../../core/raf.js";
import { applySizes, measureItem, remember, seekTo, sizeEstimate, sizeFor, startOffset } from "./measure.js";
import { durationText } from "./text.js";
import { FlowCtx, Icon, useNow, useSource } from "./bits.js";
import { back, turnNode } from "./reading.js";
import { AT_BOTTOM_PX } from "./follow.js";
import { RAIL_ACTIVE_PX, jumpStep, startJump } from "./railmodel.js";
import { Loading } from "./loading.js";
import { landingStep, startLanding } from "./landing.js";
import { gapFillDue, holdForResize, nearGap, olderWanted, prependShift } from "./scrolling.js";
import { Turn } from "./turn.js";
const OVERSCAN = 2;
const ACTIVE_MS = 420;
const QUIET_FRAMES = 6;
const MIN_HEIGHT = 72;
function Timeline() {
  const { model, vm, hooks, signal, nav, scrollEl } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const units = snap.units;
  const last = units[units.length - 1];
  const hist = units.slice(0, -1);
  const heights = vm.mem.heights;
  const colRef = useRef(null);
  const vlistRef = useRef(null);
  const tailRef = useRef(null);
  const histRef = useRef(hist);
  const snapRef = useRef(snap);
  useLayoutEffect(() => {
    histRef.current = hist;
    snapRef.current = snap;
  });
  const minH = scrollEl.clientHeight || MIN_HEIGHT;
  const sizeOf = sizeEstimate(heights, units, minH, vm.mem.est);
  const [start] = useState(() => startOffset(units, heights, vm.mem.read, sizeOf));
  const getScrollElement = useCallback(() => scrollEl, [scrollEl]);
  const getItemKey = useCallback((i) => {
    const u = hist[i];
    return u ? u.key : i;
  }, [hist]);
  const estimateSize = useCallback((i) => hist[i] ? sizeOf(hist[i]) : minH, [hist, sizeOf, minH]);
  const measureElement = useCallback((el, _entry, inst) => sizeFor(el, measureItem(el, heights), inst ? inst.getMeasurements() : null), [heights]);
  const adj = useRef(null);
  const scrollToFn = useCallback((offset, opts, instance) => {
    if (adj.current === null || !opts || opts.adjustments === void 0) return elementScroll(offset, opts, instance);
    scrollEl.scrollTop += adj.current;
    adj.current = null;
  }, [scrollEl]);
  const virtualizer = useVirtualizer({
    count: hist.length,
    getScrollElement,
    estimateSize,
    overscan: OVERSCAN,
    getItemKey,
    measureElement,
    initialOffset: start,
    scrollToFn
  });
  virtualizer.shouldAdjustScrollPositionOnItemSizeChange = (item, delta) => {
    const el = colRef.current ? itemOf(colRef.current, item.key) : null;
    const end = el ? el.getBoundingClientRect().bottom - delta : item.end;
    const viewTop = el ? scrollEl.getBoundingClientRect().top + scrollEl.clientTop : virtualizer.scrollOffset ?? scrollEl.scrollTop;
    adj.current = holdForResize(end, viewTop, hooks.following()) ? delta : null;
    return adj.current !== null;
  };
  const land = useLand({ snap, units, model, vm, hooks, virtualizer, scrollEl, histRef, colRef, signal });
  useOlder({ scrollEl, snapRef, model, signal, snap, virtualizer, histRef });
  const resized = useResize({ colRef, virtualizer, heights, hooks, vlistRef });
  useAnchor({ snap, virtualizer, scrollEl, landed: land.landed, hooks, histRef });
  useTail({ el: tailRef, last, heights, hooks, signal });
  useStick({ snap, landed: land.landed, hooks });
  useNav({ nav, virtualizer, scrollEl, hooks, histRef, snapRef, colRef, signal, heights });
  const rows = virtualizer.getVirtualItems();
  const total = virtualizer.getTotalSize();
  const olderBar = snap.older && snap.loading && !land.seeking;
  return /* @__PURE__ */ jsxs("div", { className: land.seeking ? "fl-col fl-waiting" : "fl-col", ref: colRef, children: [
    olderBar ? /* @__PURE__ */ jsx("div", { className: "fl-more loading fl-older", children: "正在加载更早的内容…" }) : null,
    land.seeking ? /* @__PURE__ */ jsx(Loading, { text: "正在回到上次读到的地方…" }) : null,
    /* @__PURE__ */ jsx("div", { className: "fl-vlist", ref: vlistRef, style: { height: total }, children: rows.map((v) => {
      const u = hist[v.index];
      if (!u) return null;
      return /* @__PURE__ */ jsx(
        "div",
        {
          "data-index": v.index,
          "data-key": u.key,
          ref: virtualizer.measureElement,
          className: "fl-vitem",
          style: { transform: `translateY(${v.start}px)` },
          children: /* @__PURE__ */ jsx(Turn, { unit: u, afterLoose: v.index > 0 && hist[v.index - 1].loose })
        },
        u.key + ":" + snap.epoch
      );
    }) }),
    last ? /* @__PURE__ */ jsx("div", { className: "fl-vtail", ref: tailRef, children: /* @__PURE__ */ jsx(
      Turn,
      {
        unit: last,
        afterLoose: hist.length > 0 && hist[hist.length - 1].loose
      },
      last.key + ":" + snap.epoch
    ) }) : null,
    snap.compact ? /* @__PURE__ */ jsx(CompactRow, { compact: snap.compact }) : null,
    /* @__PURE__ */ jsx(PressKeeper, { poked: resized }),
    /* @__PURE__ */ jsx(TailStick, {})
  ] });
}
function TailStick() {
  const { model, hooks } = useContext(FlowCtx);
  useSource(model.live);
  useLayoutEffect(() => {
    if (hooks.following()) hooks.scrollBottom(false);
  });
  return null;
}
function PressKeeper({ poked }) {
  const { vm, hooks } = useContext(FlowCtx);
  useSource(vm.version);
  useLayoutEffect(() => {
    poked();
    hooks.pressed();
  });
  return null;
}
function useLand(o) {
  const landed = useRef(false);
  const back_ = useRef(null);
  const queued = useRef(false);
  const [seeking, setSeeking] = useState(false);
  const [landing, setLanding] = useState(false);
  const finish = () => {
    back_.current = null;
    setLanding(false);
    setSeeking(false);
  };
  const step = () => {
    const st = back_.current;
    if (!st) return;
    const col = o.colRef.current;
    const key = st.pos.key;
    const mounted = !!col && !!turnNode(col, key);
    const rest = mounted ? back(o.scrollEl, col, st.pos) : 0;
    const d = landingStep(st, {
      has: o.units.some((u) => u.key === key),
      older: o.snap.older,
      loading: o.snap.loading,
      mounted,
      rest,
      firstRowId: o.snap.firstRowId,
      now: performance.now()
    });
    if (d.act === "bottom") o.hooks.scrollBottom(true);
    else if (d.act === "older") {
      const ts = o.model.ticks && o.model.ticks.get ? o.model.ticks.get() : [];
      const t = ts.find((x) => x.key === key);
      if (t && o.model.jumpTo) o.model.jumpTo(t.at);
      else o.model.loadOlder();
    } else if (d.act === "scroll") {
      const i = o.histRef.current.findIndex((u) => u.key === key);
      const at = i >= 0 ? o.virtualizer.getOffsetForIndex(i, "start") : null;
      if (at) o.virtualizer.scrollToOffset(at[0] - st.pos.off);
    }
    if (d.done) {
      finish();
      return;
    }
    setLanding(true);
    setSeeking(!st.placed);
  };
  const kick = () => {
    if (!back_.current || queued.current) return;
    queued.current = true;
    raf(() => {
      queued.current = false;
      if (!back_.current) return;
      step();
      kick();
    }, o.signal);
  };
  useLayoutEffect(() => {
    if (o.snap.jumpBack && !o.snap.loading && o.model.jumpTo) o.model.jumpTo(o.snap.jumpBack);
    if (o.snap.hasSnap && !landed.current) {
      landed.current = true;
      const pos = o.vm.mem.read;
      o.vm.mem.read = null;
      if (!pos) {
        o.hooks.scrollBottom(true);
        return;
      }
      back_.current = startLanding(pos);
      o.hooks.follow(false);
    }
    if (!back_.current) return;
    step();
    kick();
  }, [o.snap.hasSnap, o.snap.units, o.snap.loading, o.snap.jumpBack, o.model]);
  useEffect(() => {
    if (!landing) return void 0;
    const ac = new AbortController();
    const giveUp = () => finish();
    for (const t of ["wheel", "touchmove", "pointerdown", "keydown"]) {
      o.scrollEl.addEventListener(t, giveUp, { signal: ac.signal, passive: true });
    }
    return () => ac.abort();
  }, [landing, o.scrollEl]);
  return { landed, seeking };
}
function itemOf(col, key) {
  for (const n of col.querySelectorAll(".fl-vitem")) if (n.dataset.key === key) return n;
  return null;
}
function seekStep(hist, virtualizer, heights, key, col, edge) {
  const i = hist.findIndex((u) => u.key === key);
  if (i < 0) return 0;
  let near = null;
  for (const v of virtualizer.getVirtualItems()) {
    if (!near || Math.abs(v.index - i) < Math.abs(near.index - i)) near = v;
  }
  const el = near ? itemOf(col, near.key) : null;
  if (!el) return 0;
  return seekTo(hist, heights, near.index, i, el.getBoundingClientRect().top - edge);
}
function useNav(o) {
  const [jumpKey, setJumpKey] = useState(null);
  const jump = useCallback((t) => {
    if (!t) return false;
    const units = o.snapRef.current.units;
    const last = units.length - 1;
    if (t.bottom || last >= 0 && t.key === units[last].key) {
      setJumpKey(null);
      o.hooks.scrollBottom();
      return true;
    }
    const i = units.findIndex((u) => u.key === t.key);
    if (i < 0) return false;
    o.hooks.follow(false);
    o.virtualizer.scrollToIndex(i, { align: "start" });
    setJumpKey(t.key);
    return true;
  }, [o.snapRef, o.hooks, o.virtualizer]);
  const stay = useCallback(() => o.hooks.follow(false), [o.hooks]);
  const where = useCallback(() => {
    const units = o.snapRef.current.units;
    const firstOf = (u) => u && u.rows && u.rows[0] ? u.rows[0].rowId : 0;
    const last = units[units.length - 1];
    const flow = o.scrollEl;
    if (!(flow.scrollHeight - flow.scrollTop - flow.clientHeight > AT_BOTTOM_PX)) return { at: firstOf(last), bottom: true };
    const top = flow.getBoundingClientRect().top + flow.clientTop + RAIL_ACTIVE_PX;
    const col = o.colRef.current;
    if (col) {
      for (const n of col.querySelectorAll("[data-turn]")) {
        if (n.getBoundingClientRect().bottom <= top) continue;
        const u = units.find((x) => x.key === n.dataset.turn);
        return { at: firstOf(u || last), bottom: false };
      }
    }
    return { at: firstOf(last), bottom: false };
  }, [o.snapRef, o.scrollEl, o.colRef]);
  useLayoutEffect(() => {
    o.nav.set({ jump, where, stay });
    return () => o.nav.set(null);
  }, [o.nav, jump, where, stay]);
  useEffect(() => {
    if (!jumpKey) return void 0;
    const flow = o.scrollEl;
    const col = o.colRef.current;
    const types = ["wheel", "touchmove", "pointerdown", "keydown"];
    let live = true;
    const giveUp = () => {
      live = false;
      setJumpKey(null);
    };
    for (const t of types) flow.addEventListener(t, giveUp, { passive: true });
    const st = startJump(jumpKey);
    raf(function step() {
      if (!live) return;
      const edge = flow.getBoundingClientRect().top + flow.clientTop;
      const node = col ? turnNode(col, jumpKey) : null;
      const rest = node ? node.getBoundingClientRect().top - edge : 0;
      const seek = node || !col ? 0 : seekStep(o.histRef.current, o.virtualizer, o.heights, jumpKey, col, edge);
      const d = jumpStep(st, { mounted: !!node, rest, seek, loading: o.snapRef.current.loading, now: performance.now() });
      if (d.act === "place") flow.scrollTop += rest;
      else if (d.act === "seek") flow.scrollTop += seek;
      if (d.done) {
        giveUp();
        return;
      }
      raf(step, o.signal);
    }, o.signal);
    return () => {
      live = false;
      for (const t of types) flow.removeEventListener(t, giveUp);
    };
  }, [jumpKey]);
  return jumpKey;
}
function useOlder(o) {
  const filled = useRef({ after: 0, scrolled: true });
  const maybe = useCallback(() => {
    const s = o.snapRef.current;
    if (s.loading) return;
    if (olderWanted(o.scrollEl.scrollTop, o.scrollEl.clientHeight, s.older, s.loading)) {
      o.model.loadOlder();
      return;
    }
    const atOf = (i) => o.virtualizer.getOffsetForIndex(i, "start");
    const gap = nearGap(o.histRef.current, atOf, o.scrollEl.scrollTop, o.scrollEl.clientHeight);
    if (!gapFillDue(gap, filled.current)) return;
    filled.current = { after: gap.after, scrolled: false };
    o.model.fillGap(gap.before);
  }, [o.scrollEl, o.model, o.histRef, o.virtualizer]);
  useEffect(() => {
    const slot = rafSlot(maybe, o.signal);
    const onScroll = () => {
      filled.current.scrolled = true;
      slot.ask();
    };
    o.scrollEl.addEventListener("scroll", onScroll, { signal: o.signal, passive: true });
    return () => slot.cancel();
  }, [o.scrollEl, maybe, o.signal]);
  useEffect(() => {
    maybe();
  }, [maybe, o.snap.units, o.snap.loading]);
}
function useResize(o) {
  const [, force] = useReducer((n) => n + 1, 0);
  const measure = useCallback(() => {
    const col = o.colRef.current;
    return col && col.isConnected ? applySizes(col.querySelectorAll(".fl-vitem"), o.heights, (i, h) => o.virtualizer.resizeItem(i, h)) : 0;
  }, [o.colRef, o.heights, o.virtualizer]);
  const wakeRef = useRef(() => {
  });
  useLayoutEffect(() => {
    const col = o.colRef.current;
    if (!col) return void 0;
    const seen = /* @__PURE__ */ new Set();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => wake());
    let until = 0;
    let quiet = QUIET_FRAMES;
    let busy = false;
    const watch = () => {
      if (!ro) return;
      for (const el of seen) if (!el.isConnected) {
        ro.unobserve(el);
        seen.delete(el);
      }
      for (const el of col.querySelectorAll(".fl-vitem")) {
        if (!seen.has(el)) {
          seen.add(el);
          ro.observe(el);
        }
      }
    };
    const tick = () => {
      busy = false;
      watch();
      let changed = 0;
      flushSync(() => {
        changed = measure();
        if (changed) force();
      });
      o.hooks.pressed();
      quiet = changed ? 0 : quiet + 1;
      if (quiet < QUIET_FRAMES && performance.now() < until) {
        busy = true;
        raf(tick, o.signal);
      }
    };
    const wake = () => {
      until = Math.max(until, performance.now() + ACTIVE_MS);
      quiet = 0;
      if (busy) return;
      busy = true;
      raf(tick, o.signal);
    };
    wakeRef.current = wake;
    return () => {
      if (ro) ro.disconnect();
      wakeRef.current = () => {
      };
    };
  }, [o.colRef, o.signal]);
  useLayoutEffect(() => {
    measure();
    wakeRef.current();
  });
  const poked = () => {
    if (!measure()) return;
    const box = o.vlistRef.current;
    if (box) box.style.height = o.virtualizer.getTotalSize() + "px";
    wakeRef.current();
  };
  return poked;
}
function useAnchor(o) {
  const prev = useRef(null);
  const atOf = useCallback((key) => {
    const i = o.histRef.current.findIndex((u) => u.key === key);
    const m = i >= 0 ? o.virtualizer.getMeasurements()[i] : null;
    return m ? m.start : null;
  }, [o.virtualizer]);
  useLayoutEffect(() => {
    const total = o.virtualizer.getTotalSize();
    const last = prev.current;
    prev.current = { first: o.snap.units[0] ? o.snap.units[0].key : null, total };
    if (!last || !o.landed.current) return;
    const moved = total !== last.total;
    if (o.hooks.following()) {
      if (moved) o.hooks.scrollBottom(false);
      return;
    }
    const shift = prependShift(last.first, o.snap.units, atOf);
    if (shift > 0) o.scrollEl.scrollTop += shift;
  });
}
function useTail(o) {
  const key = o.last && o.last.key;
  useEffect(() => {
    const el = o.el.current;
    if (!el || typeof ResizeObserver === "undefined") return void 0;
    const ro = new ResizeObserver((entries) => {
      const box = entries[0] && entries[0].borderBoxSize && entries[0].borderBoxSize[0];
      const h = Math.round(box ? box.blockSize : el.getBoundingClientRect().height);
      if (key && h > 0) remember(o.heights, key, h);
      if (o.hooks.pressed()) return;
      if (o.hooks.following()) o.hooks.scrollBottom(false);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [key]);
}
function useStick(o) {
  const first = useRef(true);
  useLayoutEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    if (o.landed.current && o.hooks.following()) o.hooks.scrollBottom(false);
  }, [o.snap.units]);
}
function CompactRow({ compact }) {
  const { signal } = useContext(FlowCtx);
  const now = useNow(true, signal);
  const scale = compact.used ? " · 压缩前约 " + (compact.used / 1e3).toFixed(0) + "K tokens" : "";
  return /* @__PURE__ */ jsxs("div", { className: "fl-mark warn fl-compact", children: [
    /* @__PURE__ */ jsx(Icon, { n: "warn" }),
    /* @__PURE__ */ jsx("span", { children: "正在压缩上下文 · 已 " + durationText(now - compact.t0) + scale })
  ] });
}
export {
  Timeline
};
