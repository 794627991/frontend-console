// 转译产物：源是同目录的 overlay.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx } from "react/jsx-runtime";
import { useEffect, useRef } from "react";
import { overlaySegs } from "./model.js";
import { useUi } from "../useui.js";
const SHADE = { file: "hg-mention-hl", agent: "hg-mention-agent" };
function InputOverlay({ store, on }) {
  const ov = useUi(store, "overlay");
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    on.overlayEl(el);
    return () => on.overlayEl(null);
  }, [on]);
  return /* @__PURE__ */ jsx("div", { className: "hg-input-overlay", "aria-hidden": "true", ref, children: ov ? overlaySegs(ov.text, ov.files, ov.agents).map((s, i) => s.k ? /* @__PURE__ */ jsx("span", { className: SHADE[s.k], children: s.t }, i) : s.t) : null });
}
export {
  InputOverlay
};
