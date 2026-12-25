// 转译产物：源是同目录的 mention.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { mentionItems } from "../composer/model.js";
import { useUi } from "../useui.js";
import { PopEmpty } from "./items.js";
function MentionDrop({ store, on }) {
  const m = useUi(store, "mention");
  if (!m) return null;
  const rows = mentionItems(m);
  if (!rows.length) {
    return m.files === null ? /* @__PURE__ */ jsx("div", { className: "hg-mention-drop", children: /* @__PURE__ */ jsx(PopEmpty, { children: "搜索文件…" }) }) : null;
  }
  return /* @__PURE__ */ jsx("div", { className: "hg-mention-drop", children: rows.map((r) => /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "hg-mention-item" + (r.kind === "agent" ? " agent" : "") + (r.mi === m.sel ? " sel" : ""),
      "data-mi": r.mi,
      onMouseDown: (e) => {
        e.preventDefault();
        on.mentionPick(r.mi);
      },
      children: [
        r.kind === "agent" ? /* @__PURE__ */ jsx("span", { className: "hg-mention-kind", children: "子代理" }) : null,
        /* @__PURE__ */ jsx("b", { children: r.name }),
        /* @__PURE__ */ jsx("span", { children: r.sub })
      ]
    },
    r.mi
  )) });
}
export {
  MentionDrop
};
