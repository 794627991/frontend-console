// 转译产物：源是同目录的 tabs.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useUi } from "../useui.js";
function SubTabs({ store, on }) {
  const tabs = useUi(store, "subTabs");
  const active = useUi(store, "subActive");
  return /* @__PURE__ */ jsx(Fragment, { children: tabs.map((x) => /* @__PURE__ */ jsxs(
    "div",
    {
      className: x.cls + (x.tid === active ? " active" : ""),
      "data-hg-subtab": x.tid,
      title: x.tip,
      role: "tab",
      "aria-selected": x.tid === active,
      onClick: () => on.subTabPick(x.tid),
      children: [
        x.pseudo ? /* @__PURE__ */ jsx("span", { className: "hg-sub-dir-tabico", dangerouslySetInnerHTML: { __html: x.ico } }) : /* @__PURE__ */ jsx("span", { className: "hg-sub-dot" }),
        x.label,
        x.replay ? /* @__PURE__ */ jsx("span", { className: "hg-sub-rp", children: "回放" }) : null,
        /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "hg-sub-x2",
            "data-hg-subclose": x.tid,
            title: x.xTip,
            onClick: (e) => {
              e.stopPropagation();
              on.subTabClose(x.tid);
            },
            children: "✕"
          }
        )
      ]
    },
    x.tid
  )) });
}
export {
  SubTabs
};
