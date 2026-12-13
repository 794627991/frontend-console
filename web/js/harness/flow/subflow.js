// 转译产物：源是同目录的 subflow.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { memo, useContext } from "react";
import { FlowCtx, useNow, useSource } from "./bits.js";
import { faceColor } from "./face.js";
import { durationText } from "./text.js";
import { subSpanMs, subStateWord } from "./subshape.js";
import { Timeline } from "./timeline.js";
function SubFlow() {
  const { model } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const state = snap.state || {};
  if (!snap.hasSnap) return /* @__PURE__ */ jsx("div", { className: "fl-loading", children: "正在加载…" });
  return /* @__PURE__ */ jsxs("div", { className: "fl-sub", children: [
    /* @__PURE__ */ jsx(SubHead, { state, units: snap.units }),
    state.note ? /* @__PURE__ */ jsx("div", { className: "fl-subnote", children: state.note }) : null,
    snap.units.length ? /* @__PURE__ */ jsx(Timeline, {}) : null
  ] });
}
const SubHead = memo(function SubHead2({ state, units }) {
  const { sub, signal } = useContext(FlowCtx);
  const last = units[units.length - 1];
  const running = !!(last && last.running);
  const now = useNow(running, signal);
  const ms = subSpanMs(units, running, now);
  const word = subStateWord(state, running);
  const label = sub.label || sub.type || "子代理";
  const model = String(state.model || "").split("[")[0].trim();
  return /* @__PURE__ */ jsxs("div", { className: "fl-subhead" + (running ? " run" : "") + (state.err ? " fail" : ""), children: [
    /* @__PURE__ */ jsx("span", { className: "fl-subava", style: { background: faceColor(label) }, children: [...label][0].toUpperCase() }),
    /* @__PURE__ */ jsx("span", { className: "fl-subty", children: label }),
    sub.desc ? /* @__PURE__ */ jsx("span", { className: "fl-subdesc", title: sub.desc, children: sub.desc }) : null,
    /* @__PURE__ */ jsxs("span", { className: running ? "fl-subst fl-flow" : "fl-subst", children: [
      word,
      word && ms ? " · " + durationText(ms) : ""
    ] }),
    model ? /* @__PURE__ */ jsx("span", { className: "fl-submodel", children: model }) : null
  ] });
});
export {
  SubFlow
};
