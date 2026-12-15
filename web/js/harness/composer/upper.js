// 转译产物：源是同目录的 upper.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
import { attUrl, escText, projText, quoteView } from "./model.js";
function Head({ store, on }) {
  const cwd = useUi(store, "cwd");
  const tag = useUi(store, "memberTag");
  return /* @__PURE__ */ jsxs("div", { className: "hg-card-head", children: [
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-proj",
        "data-hg-proj": true,
        title: "选择项目目录（新会话直接在该目录下打开）",
        onClick: (e) => on.projPop(e.currentTarget),
        dangerouslySetInnerHTML: { __html: ICO16.folder + " <span data-hg-projname>" + escText(projText(cwd)) + "</span> ▾" }
      }
    ),
    /* @__PURE__ */ jsx("span", { className: "hg-flex1" }),
    tag ? /* @__PURE__ */ jsxs("span", { className: "hg-member-tag", "data-hg-membertag": true, onClick: on.memberBack, children: [
      /* @__PURE__ */ jsx("span", { className: "hg-member-ico", dangerouslySetInnerHTML: { __html: ICO16.robot } }),
      /* @__PURE__ */ jsx("span", { children: "团队成员会话 · " + tag.name + (tag.archetype ? "（" + tag.archetype + "）" : "") + (tag.lead ? " · 负责人「" + tag.lead + "」" : "") }),
      /* @__PURE__ */ jsx("button", { className: "hg-member-back", "data-hg-member-back": true, children: "回负责人" })
    ] }) : null
  ] });
}
function AttBar({ store, on }) {
  const atts = useUi(store, "atts");
  if (!atts || !atts.length) return null;
  return /* @__PURE__ */ jsx("div", { className: "hg-atts", "data-hg-atts": true, children: atts.map((a, i) => /* @__PURE__ */ jsxs("span", { className: "hg-att-chip", children: [
    a.isImg ? /* @__PURE__ */ jsx(
      "img",
      {
        className: "hg-att-thumb",
        src: attUrl(a),
        alt: "",
        title: a.name,
        onError: (e) => {
          e.currentTarget.style.display = "none";
        },
        onClick: () => on.attPreview(attUrl(a))
      }
    ) : /* @__PURE__ */ jsx("span", { className: "hg-att-ico", dangerouslySetInnerHTML: { __html: ICO16.file } }),
    /* @__PURE__ */ jsx("span", { className: "hg-att-name", title: a.name, children: a.name }),
    /* @__PURE__ */ jsx("button", { className: "hg-att-x", "data-i": i, title: "移除", onClick: () => on.attRemove(i), children: "✕" })
  ] }, (a && a.path) + "#" + i)) });
}
function QuoteBar({ store, on }) {
  const q = quoteView(useUi(store, "quote"));
  if (!q) return null;
  return /* @__PURE__ */ jsxs("div", { className: "hg-quote", "data-hg-quote": true, children: [
    /* @__PURE__ */ jsx("span", { className: "hg-quote-tag", children: "引用" }),
    /* @__PURE__ */ jsx("span", { className: "hg-quote-body", "data-hg-quote-body": true, title: q.text, children: q.label }),
    /* @__PURE__ */ jsx("button", { className: "hg-quote-x", "data-hg-quote-x": true, title: "取消引用", onClick: on.quoteClear, children: "✕" })
  ] });
}
export {
  AttBar,
  Head,
  QuoteBar
};
