// 转译产物：源是同目录的 layer.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useUi } from "../useui.js";
import { McpPop } from "./mcp.js";
import { ModelPop } from "./model.js";
import { PermPop } from "./perm.js";
import { ProjPop } from "./proj.js";
import { SkillPop } from "./skill.js";
import { SlashPop } from "./slash.js";
import { ThinkPop } from "./think.js";
import { popPos } from "./pos.js";
const CONTENT = { perm: PermPop, think: ThinkPop, model: ModelPop, skill: SkillPop, mcp: McpPop, proj: ProjPop, slash: SlashPop };
const samePos = (a, b) => !!a && !!b && a.left === b.left && a.bottom === b.bottom && a.width === b.width;
function placePop(el, anchor, kind) {
  const box = el.offsetParent;
  if (!box) return null;
  const stack = kind === "slash" && anchor ? anchor.parentElement : null;
  return popPos(
    kind,
    box.getBoundingClientRect(),
    anchor && anchor.isConnected ? anchor.getBoundingClientRect() : null,
    stack ? stack.getBoundingClientRect() : null,
    el.offsetWidth,
    { w: window.innerWidth }
  );
}
function PopLayer({ store, on }) {
  const pop = useUi(store, "pop");
  const anchor = useUi(store, "popAnchor");
  const ref = useRef(null);
  const [pos, setPos] = useState(null);
  const Content = pop ? CONTENT[pop] : null;
  const kind = Content ? pop : null;
  useLayoutEffect(() => {
    const el = ref.current;
    if (!kind || !el) return void 0;
    const place = () => setPos((prev) => {
      const next = placePop(el, anchor, kind);
      return samePos(prev, next) ? prev : next;
    });
    place();
    if (typeof ResizeObserver === "undefined") return void 0;
    const ro = new ResizeObserver(place);
    ro.observe(el);
    if (el.offsetParent) ro.observe(el.offsetParent);
    return () => ro.disconnect();
  }, [kind, anchor]);
  useEffect(() => {
    if (!kind) return void 0;
    const outside = (e) => {
      if (!on.popKeep(e.target)) on.popClose();
    };
    document.addEventListener("click", outside);
    return () => document.removeEventListener("click", outside);
  }, [kind, on]);
  if (!Content) return null;
  const style = pos ? { left: pos.left + "px", bottom: pos.bottom + "px" } : void 0;
  return /* @__PURE__ */ jsx(
    "div",
    {
      className: "hg-pop " + kind,
      ref,
      style: pos && pos.width ? Object.assign({}, style, { width: pos.width + "px" }) : style,
      children: /* @__PURE__ */ jsx(Content, { store, on })
    }
  );
}
export {
  PopLayer
};
