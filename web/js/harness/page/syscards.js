// 转译产物：源是同目录的 syscards.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useLayoutEffect } from "react";
function SysCards({ list, on }) {
  useLayoutEffect(() => {
    if (list && list.length && on && on.cardsLanded) on.cardsLanded();
  }, [list]);
  if (!list || !list.length) return null;
  return /* @__PURE__ */ jsx(Fragment, { children: list.map((c, i) => /* @__PURE__ */ jsxs("div", { className: "h-syscard", children: [
    /* @__PURE__ */ jsx("div", { className: "h-syscard-t", children: c.title }),
    (c.rows || []).map((r, k) => /* @__PURE__ */ jsxs("div", { className: "h-syscard-r", children: [
      /* @__PURE__ */ jsx("b", { children: r[0] }),
      /* @__PURE__ */ jsx("span", { children: r[1] })
    ] }, k))
  ] }, i)) });
}
export {
  SysCards
};
