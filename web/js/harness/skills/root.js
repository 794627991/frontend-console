// 转译产物：源是同目录的 root.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useUi } from "../useui.js";
import { SkTop } from "./top.js";
import { SkHome } from "./home.js";
import { SkDetail } from "./detail.js";
import { SkPackModal } from "./pack.js";
function SkRepo({ store, on }) {
  const view = useUi(store, "view");
  const pack = useUi(store, "pack");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(SkTop, { store, on }),
    /* @__PURE__ */ jsx("div", { className: "sk-body", id: "skBody", children: view === "detail" ? /* @__PURE__ */ jsx(SkDetail, { store, on }) : /* @__PURE__ */ jsx(SkHome, { store, on }) }),
    pack ? /* @__PURE__ */ jsx(SkPackModal, { store, on }, pack.token) : null
  ] });
}
export {
  SkRepo
};
