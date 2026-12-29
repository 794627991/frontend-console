// 转译产物：源是同目录的 think.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { thinkView } from "../composer/model.js";
import { useUi } from "../useui.js";
import { PopItem, PopTitle } from "./items.js";
function ThinkPop({ store, on }) {
  const thinkLv = useUi(store, "thinkLv");
  const model = useUi(store, "model");
  const models = useUi(store, "models");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "思考等级（当场生效）" }),
    /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-think": "" },
        on: !thinkLv,
        name: "默认",
        subs: "方案的默认档位，没设就是这个模型的最高档",
        pick: () => on.popPick("think", "")
      }
    ),
    thinkView(model, models).map((o) => /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-think": o.value },
        on: o.value === thinkLv,
        name: o.label,
        subs: o.sub,
        pick: () => on.popPick("think", o.value)
      },
      o.value
    ))
  ] });
}
export {
  ThinkPop
};
