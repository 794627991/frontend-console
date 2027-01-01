// 转译产物：源是同目录的 turn.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { memo, useContext, useRef } from "react";
import { durationText, elapsedMs } from "./text.js";
import { histFoldable, histOpen } from "./viewmem.js";
import { FlowCtx, Icon, MarkRow, usePress, useSource } from "./bits.js";
import { AgentRow, Loose, LiveRow, SourceHead, SteerRow, TextRow, TodoRow, UserBubble } from "./items.js";
import { ThinkRow, ToolRow, WorkSeg } from "./work.js";
import { PreviewCards } from "./cards.js";
const HIST_HEAVY = 12;
const GapBar = memo(function GapBar2({ unit }) {
  const { model } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const loading = !!(snap && snap.loading);
  return /* @__PURE__ */ jsx("div", { className: "fl-gap", "data-gap": unit.key, children: /* @__PURE__ */ jsx("button", { type: "button", className: "fl-gap-btn", disabled: loading, onClick: () => model.fillGap(unit.before), children: loading ? "正在加载更早的内容…" : "这里还有更早的内容没加载 · 加载" }) });
});
const Turn = memo(function Turn2({ unit, afterLoose }) {
  const { sub } = useContext(FlowCtx);
  if (unit.gap) return /* @__PURE__ */ jsx(GapBar, { unit });
  if (unit.loose) return /* @__PURE__ */ jsx(Loose, { unit });
  return /* @__PURE__ */ jsxs("section", { className: afterLoose ? "fl-turn after-loose" : "fl-turn", "data-turn": unit.key, children: [
    unit.woken ? /* @__PURE__ */ jsx(SourceHead, { unit }) : null,
    unit.user ? /* @__PURE__ */ jsx(UserBubble, { row: unit.user }) : null,
    placeItems(unit, sub),
    unit.cards ? /* @__PURE__ */ jsx(PreviewCards, { unit }) : null,
    unit.tail.map((row) => /* @__PURE__ */ jsx(MarkRow, { row }, "tail" + row.rowId)),
    unit.running ? /* @__PURE__ */ jsx(LiveRow, { unit }) : null
  ] });
});
function placeItems(unit, sub) {
  const out = [];
  const foldable = histFoldable(unit, sub);
  let first = true;
  for (let i = 0; i < unit.items.length; i++) {
    const it = unit.items[i];
    if (!it.hist) {
      out.push(/* @__PURE__ */ jsx(TurnItem, { it, unit, isLast: it === unit.final }, it.key));
      continue;
    }
    let j = i;
    while (j < unit.items.length && unit.items[j].hist) j++;
    out.push(/* @__PURE__ */ jsx(History, { unit, items: unit.items.slice(i, j), head: first }, "hist" + it.key));
    first = false;
    i = j - 1;
  }
  return out;
}
function History({ unit, items, head }) {
  const { vm, sub } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const foldable = histFoldable(unit, sub);
  const open = !foldable || histOpen(vm.mem, unit, sub);
  const ever = useRef(!foldable);
  if (open) ever.current = true;
  return /* @__PURE__ */ jsxs("div", { className: "fl-hist" + (foldable ? "" : " bare") + (open ? "" : " closed") + (foldable && unit.histCount > HIST_HEAVY ? " heavy" : ""), "data-fl-hist": head ? unit.key : void 0, children: [
    head && foldable ? /* @__PURE__ */ jsxs(
      "button",
      {
        type: "button",
        className: "fl-seghead fl-histhead",
        "data-fl-histhead": unit.key,
        onClick: (e) => {
          press(e);
          vm.toggle("hist", unit.key);
        },
        children: [
          /* @__PURE__ */ jsx("span", { className: "fl-segword", children: "已工作" }),
          /* @__PURE__ */ jsx("span", { className: "fl-segdetail", children: durationText(elapsedMs(unit, 0)) }),
          /* @__PURE__ */ jsx(Icon, { n: "chevD" })
        ]
      }
    ) : null,
    /* @__PURE__ */ jsx("div", { className: "fl-histbody", children: /* @__PURE__ */ jsx("div", { className: "fl-histin", children: ever.current ? items.map((it) => /* @__PURE__ */ jsx(TurnItem, { it, unit }, it.key)) : null }) })
  ] });
}
function TurnItem({ it, unit, isLast }) {
  if (it.type === "work") return /* @__PURE__ */ jsx(WorkSeg, { seg: it, unit });
  if (it.type === "text") {
    return /* @__PURE__ */ jsx(TextRow, { item: it, unit, isLast });
  }
  if (it.type === "user") return /* @__PURE__ */ jsx(UserBubble, { row: it.row });
  if (it.type === "steer") return /* @__PURE__ */ jsx(SteerRow, { row: it.row });
  if (it.type === "agent") return /* @__PURE__ */ jsx(AgentRow, { item: it });
  if (it.type === "todo") return /* @__PURE__ */ jsx(TodoRow, { item: it });
  if (it.type === "tool") return /* @__PURE__ */ jsx(ToolRow, { item: it, unit });
  if (it.type === "think") return /* @__PURE__ */ jsx(ThinkRow, { item: it, unit });
  if (it.type === "mark") return /* @__PURE__ */ jsx(MarkRow, { row: it.row });
  return null;
}
export {
  GapBar,
  Turn,
  TurnItem
};
