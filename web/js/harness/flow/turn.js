// 转译产物：源是同目录的 turn.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { memo } from "react";
import { lastTextItem } from "./model.js";
import { MarkRow } from "./bits.js";
import { AgentRow, CardRow, Loose, LiveRow, SourceHead, TextRow, TodoRow, UserBubble } from "./items.js";
import { ThinkRow, ToolRow, WorkSeg } from "./work.js";
const Turn = memo(function Turn2({ unit, afterLoose }) {
  if (unit.loose) return /* @__PURE__ */ jsx(Loose, { unit });
  const last = lastTextItem(unit);
  return /* @__PURE__ */ jsxs("section", { className: afterLoose ? "fl-turn after-loose" : "fl-turn", "data-turn": unit.key, children: [
    unit.woken ? /* @__PURE__ */ jsx(SourceHead, { unit }) : null,
    unit.user ? /* @__PURE__ */ jsx(UserBubble, { row: unit.user }) : null,
    unit.items.map((it) => /* @__PURE__ */ jsx(TurnItem, { it, unit, isLast: it === last }, it.key)),
    unit.tail.map((row) => /* @__PURE__ */ jsx(MarkRow, { row }, "tail" + row.rowId)),
    unit.running ? /* @__PURE__ */ jsx(LiveRow, { unit }) : null
  ] });
});
function TurnItem({ it, unit, isLast }) {
  if (it.type === "work") return /* @__PURE__ */ jsx(WorkSeg, { seg: it, unit });
  if (it.type === "text") {
    return it.streaming ? null : /* @__PURE__ */ jsx(TextRow, { item: it, unit, isLast });
  }
  if (it.type === "user") return /* @__PURE__ */ jsx(UserBubble, { row: it.row });
  if (it.type === "agent") return /* @__PURE__ */ jsx(AgentRow, { item: it });
  if (it.type === "todo") return /* @__PURE__ */ jsx(TodoRow, { item: it });
  if (it.type === "tool") return /* @__PURE__ */ jsx(ToolRow, { item: it, unit });
  if (it.type === "think") return /* @__PURE__ */ jsx(ThinkRow, { item: it, unit });
  if (it.type === "mark") return /* @__PURE__ */ jsx(MarkRow, { row: it.row });
  if (it.type === "card") return /* @__PURE__ */ jsx(CardRow, { row: it.row });
  return null;
}
export {
  Turn,
  TurnItem
};
