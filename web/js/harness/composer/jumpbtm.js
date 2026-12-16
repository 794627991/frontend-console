// 转译产物：源是同目录的 jumpbtm.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useState } from "react";
import { rafSlot } from "../../core/raf.js";
function JumpBtm({ flow, on }) {
  const [show, setShow] = useState(false);
  useEffect(() => {
    if (!flow) return void 0;
    const slot = rafSlot(() => setShow(flow.scrollHeight - flow.scrollTop - flow.clientHeight > 350));
    const onScroll = () => slot.ask();
    flow.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      flow.removeEventListener("scroll", onScroll);
      slot.cancel();
    };
  }, [flow]);
  return /* @__PURE__ */ jsx(
    "button",
    {
      type: "button",
      className: "hg-jumpbtm" + (show ? " show" : ""),
      "data-hg-jumpbtm": true,
      title: "跳到最新消息",
      "aria-label": "跳到最新消息",
      onClick: () => on.toBottom(true),
      children: /* @__PURE__ */ jsxs(
        "svg",
        {
          width: "18",
          height: "18",
          viewBox: "0 0 24 24",
          fill: "none",
          stroke: "currentColor",
          strokeWidth: "2.6",
          strokeLinecap: "round",
          strokeLinejoin: "round",
          "aria-hidden": "true",
          children: [
            /* @__PURE__ */ jsx("path", { d: "M12 4v14" }),
            /* @__PURE__ */ jsx("path", { d: "M5 12l7 7 7-7" })
          ]
        }
      )
    }
  );
}
export {
  JumpBtm
};
