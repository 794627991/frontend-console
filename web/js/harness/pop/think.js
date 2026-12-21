// 转译产物：源是同目录的 think.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { THINKS, THINK_TOK } from "../composer/model.js";
import { useUi } from "../useui.js";
import { PopItem, PopTitle } from "./items.js";
function ThinkPop({ store, on }) {
  const thinkLv = useUi(store, "thinkLv");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "思考等级（对新会话生效）" }),
    /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-think": "" },
        on: !thinkLv,
        name: "默认",
        subs: "CLI 自主决定",
        pick: () => on.popPick("think", "")
      }
    ),
    Object.keys(THINKS).map((k) => /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-think": k },
        on: k === thinkLv,
        name: THINKS[k],
        subs: THINK_TOK[k] + " tokens",
        pick: () => on.popPick("think", k)
      },
      k
    ))
  ] });
}
export {
  ThinkPop
};
