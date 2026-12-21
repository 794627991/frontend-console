// 转译产物：源是同目录的 ico.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx } from "react/jsx-runtime";
function SkIco({ v }) {
  return /* @__PURE__ */ jsx("span", { className: "sk-ico", style: {
    background: "hsl(" + v.hsl + ",55%,42%)",
    width: v.size + "px",
    height: v.size + "px",
    fontSize: v.fs + "px"
  }, children: v.ch });
}
export {
  SkIco
};
