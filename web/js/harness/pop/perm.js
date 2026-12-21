// 转译产物：源是同目录的 perm.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { PERMS, PERM_SUB } from "../composer/model.js";
import { useUi } from "../useui.js";
import { PopItem, PopTitle } from "./items.js";
function PermPop({ store, on }) {
  const perm = useUi(store, "perm");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "权限（对新会话生效）" }),
    Object.keys(PERMS).map((k) => /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-perm": k },
        on: k === perm,
        name: PERMS[k],
        subs: PERM_SUB[k],
        pick: () => on.popPick("perm", k)
      },
      k
    ))
  ] });
}
export {
  PermPop
};
