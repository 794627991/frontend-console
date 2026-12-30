// 转译产物：源是同目录的 conv.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useContext, useEffect, useRef } from "react";
import { FlowCtx, useSource } from "./bits.js";
import { Timeline } from "./timeline.js";
import { Rail } from "./rail.js";
import { SubFlow } from "./subflow.js";
import { Loading } from "./loading.js";
function FlowApp({ ctx }) {
  return /* @__PURE__ */ jsxs(FlowCtx.Provider, { value: ctx, children: [
    ctx.sub ? /* @__PURE__ */ jsx(SubFlow, {}) : /* @__PURE__ */ jsx(Conversation, {}),
    ctx.hooks.railEl ? /* @__PURE__ */ jsx(Rail, { el: ctx.hooks.railEl }) : null
  ] });
}
function Conversation() {
  const { model, vm, hooks } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const opened = useSource(vm.version);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    if (hooks.following()) hooks.scrollBottom(false);
  }, [opened]);
  if (!snap.hasSnap) return /* @__PURE__ */ jsx(Loading, {});
  if (!snap.units.length) return snap.loading ? /* @__PURE__ */ jsx(Loading, {}) : /* @__PURE__ */ jsx("div", { className: "fl-empty", children: "这个会话还没有消息" });
  return /* @__PURE__ */ jsx(Timeline, {});
}
export {
  Conversation,
  FlowApp
};
