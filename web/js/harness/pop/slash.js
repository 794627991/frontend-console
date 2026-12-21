// 转译产物：源是同目录的 slash.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useLayoutEffect, useRef } from "react";
import { useUi } from "../useui.js";
import { PopItem } from "./items.js";
function SlashPop({ store, on }) {
  const slash = useUi(store, "slash");
  useUi(store, "skillZh");
  const list = slash && slash.list || [];
  const sel = slash ? slash.sel : -1;
  const listRef = useRef(null);
  useLayoutEffect(() => {
    const el = listRef.current;
    const cur = el ? el.children[sel] : null;
    if (cur) cur.scrollIntoView({ block: "nearest" });
  }, [sel, list]);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("div", { className: "hg-pop-list", ref: listRef, children: list.map((x, i) => /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-i": i },
        on: i === sel,
        name: "/" + (x.slash || x.skill),
        subs: x.slash ? x.desc : on.skillDesc({ name: x.skill, desc: x.desc }, 70),
        pick: () => on.popPick("slash", i)
      },
      (x.slash || x.skill) + "#" + i
    )) }),
    /* @__PURE__ */ jsx("div", { className: "hg-pop-foot", children: "ⓘ 输入内容以搜索命令、技能" })
  ] });
}
export {
  SlashPop
};
