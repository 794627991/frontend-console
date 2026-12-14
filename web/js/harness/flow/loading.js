// 转译产物：源是同目录的 loading.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
const DOTS = 12;
function Loading({ text = "正在加载…" }) {
  const dots = [];
  for (let i = 0; i < DOTS; i++) {
    dots.push(/* @__PURE__ */ jsx("i", { style: { "--dot-turn": Math.round(i * 360 / DOTS) + "deg", "--dot-wait": (i / DOTS).toFixed(3) + "s" } }, i));
  }
  return /* @__PURE__ */ jsxs("div", { className: "fl-loading", role: "status", children: [
    /* @__PURE__ */ jsx("span", { className: "fl-dots", "aria-hidden": "true", children: dots }),
    /* @__PURE__ */ jsx("span", { className: "fl-loading-text", children: text })
  ] });
}
export {
  Loading
};
