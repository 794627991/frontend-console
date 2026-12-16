// 转译产物：源是同目录的 capsule.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { interval } from "../../core/timers.js";
import { useUi } from "../useui.js";
const CAPS_TITLE = "会话动态：点开分屏（动态/目录/打开文件）/ 动态页激活时再点收起（子代理运行中点按直达实况）";
function Capsule({ store, on }) {
  const busy = useUi(store, "busy"), alive = useUi(store, "alive"), sid = useUi(store, "sid"), sessions = useUi(store, "sessions");
  const ctxRing = useUi(store, "ctxRing"), compactBase = useUi(store, "compactBase");
  const subOpen = useUi(store, "subOpen"), subActive = useUi(store, "subActive");
  const rev = useUi(store, "capsuleRev");
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => on.capsuleView(now), [on, now, rev, busy, alive, sid, sessions, ctxRing, compactBase, subOpen, subActive]);
  useEffect(() => {
    if (!view.ticking) return void 0;
    const id = interval(() => setNow(Date.now()), 1e3);
    return () => clearInterval(id);
  }, [view.ticking]);
  const agEl = useRef(null);
  const [scrolling, setScrolling] = useState(false);
  useLayoutEffect(() => {
    const el = agEl.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    if (max > 2) {
      const ph = Math.floor(now / 40 % (max * 2));
      el.scrollLeft = ph <= max ? ph : max * 2 - ph;
    } else el.scrollLeft = 0;
    setScrolling(max > 2);
  }, [view.ag.text, now]);
  const cls = "hg-dyn-capsule" + (view.run ? " run" : "") + (view.open ? " open" : "") + (view.attn ? " attn" : "");
  return /* @__PURE__ */ jsxs("button", { type: "button", className: cls, "data-hg-dyncaps": true, title: CAPS_TITLE, onClick: () => on.capsuleClick(), children: [
    /* @__PURE__ */ jsx("span", { className: "hg-caps-dot" }),
    /* @__PURE__ */ jsx("span", { className: "hg-caps-st", "data-hg-caps-st": true, children: view.state }),
    /* @__PURE__ */ jsx("span", { className: "hg-caps-dur", "data-hg-caps-dur": true, children: view.dur }),
    /* @__PURE__ */ jsx("span", { className: "hg-caps-ag" + (scrolling ? " scroll" : ""), "data-hg-caps-ag": true, title: view.ag.title, ref: agEl, children: view.ag.text }),
    /* @__PURE__ */ jsx("span", { className: "hg-caps-ctx" + (view.ctx.warn ? " warn" : ""), "data-hg-caps-ctx": true, children: view.ctx.text })
  ] });
}
export {
  Capsule
};
