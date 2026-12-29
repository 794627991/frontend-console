// 转译产物：源是同目录的 model.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { Fragment as Fragment2 } from "react";
import { modelMenuView } from "../composer/model.js";
import { useUi } from "../useui.js";
import { PopEmpty, PopGroup, PopItem, PopTitle } from "./items.js";
function ModelPop({ store, on }) {
  const models = useUi(store, "models");
  const model = useUi(store, "model");
  const vendor = useUi(store, "vendor");
  const view = modelMenuView(models, model, vendor);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "模型（会话内切换即时生效，上下文保留）" }),
    view.groups.length ? view.groups.map((g, i) => /* @__PURE__ */ jsxs(Fragment2, { children: [
      view.multi ? /* @__PURE__ */ jsx(PopGroup, { name: g.name, tag: g.active ? "默认方案" : "" }) : null,
      g.models.map((m) => /* @__PURE__ */ jsx(
        PopItem,
        {
          attrs: { "data-model": m.id, "data-conn": g.name },
          on: m.on,
          name: m.id,
          badge: m.vision ? "视觉" : "",
          subs: [m.win ? m.win + " 窗口" : "", m.def ? "默认" : ""],
          pick: () => on.popPick("model", m.id, g.name)
        },
        m.id
      ))
    ] }, i)) : /* @__PURE__ */ jsx(PopEmpty, { children: "读取 settings.json 模型映射失败" })
  ] });
}
export {
  ModelPop
};
