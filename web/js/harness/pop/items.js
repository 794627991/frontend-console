// 转译产物：源是同目录的 items.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
function PopTitle({ children }) {
  return /* @__PURE__ */ jsx("div", { className: "hg-pop-title", children });
}
function PopEmpty({ children }) {
  return /* @__PURE__ */ jsx("div", { className: "hg-pop-empty", children });
}
function PopGroup({ name, tag }) {
  return /* @__PURE__ */ jsxs("div", { className: "hg-pop-group", children: [
    name,
    tag ? /* @__PURE__ */ jsx("span", { children: tag }) : null
  ] });
}
function PopItem({ attrs, on, pick, name, badge, subs }) {
  const list = subs ? Array.isArray(subs) ? subs : [subs] : [];
  return /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "hg-pop-item" + (on ? " on" : ""),
      ...attrs,
      onMouseDown: (e) => e.preventDefault(),
      onClick: pick,
      children: [
        /* @__PURE__ */ jsx("b", { children: name }),
        badge ? /* @__PURE__ */ jsx("span", { className: "hg-pop-badge", children: badge }) : null,
        list.map((t, i) => t ? /* @__PURE__ */ jsx("span", { children: t }, i) : null)
      ]
    }
  );
}
export {
  PopEmpty,
  PopGroup,
  PopItem,
  PopTitle
};
