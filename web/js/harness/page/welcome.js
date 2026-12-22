// 转译产物：源是同目录的 welcome.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { ICO16 } from "../../core/icons.js";
function Welcome() {
  return /* @__PURE__ */ jsxs("div", { className: "hg-welcome", children: [
    /* @__PURE__ */ jsx("div", { className: "hg-welcome-ico", children: /* @__PURE__ */ jsx("span", { className: "claude-ico big" }) }),
    /* @__PURE__ */ jsx("div", { className: "hg-welcome-title", children: "你好，我是 Claude" }),
    /* @__PURE__ */ jsxs("div", { className: "hg-welcome-desc", children: [
      "直接输入开始新对话，或从左侧选择历史会话继续。",
      /* @__PURE__ */ jsx("br", {}),
      "支持 ",
      /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.clip } }),
      " 附件、@ 文件引用、",
      /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.zap } }),
      " 技能、",
      /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.brain } }),
      " 模型切换。"
    ] })
  ] });
}
export {
  Welcome
};
