// 转译产物：源是同目录的 proj.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useUi } from "../useui.js";
import { PopEmpty, PopItem, PopTitle } from "./items.js";
const BROWSE = "__browse__";
function ProjPop({ store, on }) {
  const cwd = useUi(store, "cwd");
  const dirs = useUi(store, "cwdHist") || [];
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "项目目录（新会话打开在此）" }),
    dirs.length ? dirs.map((d) => /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-dir": d },
        on: d === cwd,
        name: String(d).split(/[\\/]/).pop() || d,
        subs: d,
        pick: () => on.popPick("proj", d)
      },
      d
    )) : /* @__PURE__ */ jsx(PopEmpty, { children: "还没有选择过项目目录" }),
    /* @__PURE__ */ jsx(PopItem, { attrs: { "data-dir": BROWSE }, name: "浏览其他目录…", pick: () => on.popPick("proj", BROWSE) })
  ] });
}
export {
  BROWSE,
  ProjPop
};
