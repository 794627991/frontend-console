// 转译产物：源是同目录的 skill.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useUi } from "../useui.js";
import { PopEmpty, PopItem, PopTitle } from "./items.js";
function SkillPop({ store, on }) {
  const skills = useUi(store, "skills");
  useUi(store, "skillZh");
  const list = skills || [];
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "技能" }),
    list.length ? list.map((s) => /* @__PURE__ */ jsx(
      PopItem,
      {
        attrs: { "data-skill": s.name },
        name: "/" + s.name,
        subs: on.skillDesc(s, 60),
        pick: () => on.popPick("skill", s.name)
      },
      s.name
    )) : /* @__PURE__ */ jsx(PopEmpty, { children: "未发现技能（~/.claude/skills 或项目 .claude/skills）" })
  ] });
}
export {
  SkillPop
};
