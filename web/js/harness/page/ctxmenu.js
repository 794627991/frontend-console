// 转译产物：源是同目录的 ctxmenu.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useUi } from "../useui.js";
import { timeout } from "../../core/timers.js";
function CtxMenu({ store, on }) {
  const m = useUi(store, "ctxMenu");
  const ref = useRef(null);
  const [pos, setPos] = useState({ x: 0, y: 0 });
  useLayoutEffect(() => {
    if (!m) return;
    let x = m.x, y = m.y;
    const el = ref.current;
    if (el) {
      if (x + el.offsetWidth > window.innerWidth - 8) x = window.innerWidth - el.offsetWidth - 8;
      if (y + el.offsetHeight > window.innerHeight - 8) y = window.innerHeight - el.offsetHeight - 8;
    }
    setPos({ x: Math.max(4, x), y: Math.max(4, y) });
  }, [m]);
  useEffect(() => {
    if (!m) return void 0;
    const close = (ev) => {
      const tgt = ev && ev.target;
      if (tgt && tgt.nodeType && ref.current && ref.current.contains(tgt)) return;
      on.ctxClose();
    };
    const onKey = (ev) => {
      if (ev.key === "Escape") {
        ev.stopPropagation();
        on.ctxClose();
      }
    };
    const t = timeout(() => {
      document.addEventListener("mousedown", close, true);
      window.addEventListener("resize", close, true);
      document.addEventListener("keydown", onKey, true);
    }, 0);
    return () => {
      clearTimeout(t);
      document.removeEventListener("mousedown", close, true);
      window.removeEventListener("resize", close, true);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [m, on]);
  if (!m) return null;
  return /* @__PURE__ */ jsx("div", { className: "hg-ctxmenu", ref, style: { position: "fixed", left: pos.x + "px", top: pos.y + "px" }, children: /* @__PURE__ */ jsx("button", { type: "button", className: "hg-ctx-item", "data-hg-ctx-quote": true, onClick: () => on.ctxQuote(), children: "❝ 引用此消息" }) });
}
export {
  CtxMenu
};
