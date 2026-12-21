// 转译产物：源是同目录的 roster-row.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useState } from "react";
import { TRIGGERS, TRIGGER_TIP } from "../roster-model.js";
const selectCell = (list, attrs, cur, set) => /* @__PURE__ */ jsx("select", { ...attrs, value: cur, onChange: (e) => set(e.target.value), children: list.map(([v, t]) => /* @__PURE__ */ jsx("option", { value: v, children: t }, v)) });
function RosterRow({ p, row, set, onRemove, focusName, onFocused }) {
  const nameRef = useRef(null);
  const briefRef = useRef(null);
  const [briefOpen, setBriefOpen] = useState(!!p.brief);
  useEffect(() => {
    if (focusName && nameRef.current) {
      nameRef.current.focus();
      onFocused();
    }
  }, []);
  const toggleBrief = () => {
    const open = !briefOpen;
    setBriefOpen(open);
    if (open && briefRef.current) briefRef.current.focus();
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-roster-row" + (row.why ? " bad" : "") + (p.brief ? " has-brief" : ""), "data-roster-row": true, "data-id": row.id, children: [
    /* @__PURE__ */ jsx(
      "input",
      {
        "data-r": "name",
        value: p.name,
        maxLength: 40,
        placeholder: "岗位名",
        spellcheck: "false",
        ref: nameRef,
        title: "岗位名也是成员名：@ 它、把任务指派给它都用这个名字",
        onChange: (e) => set("name", e.target.value)
      }
    ),
    selectCell(row.archOptions, { "data-r": "archetype", title: "原型：成员的身份说明与工具限制" }, p.archetype, (v) => set("archetype", v)),
    selectCell(TRIGGERS, { "data-r": "trigger", title: TRIGGER_TIP }, p.trigger, (v) => set("trigger", v)),
    selectCell(row.schemeOpts, { "data-r": "scheme", title: "成员用的方案。跟负责人 = 用负责人当前那一家" }, p.scheme, (v) => set("scheme", v)),
    p.scheme ? /* @__PURE__ */ jsxs(
      "select",
      {
        "data-r": "model",
        value: p.model,
        title: "岗位成员用的模型；留「默认」= 这个方案的默认模型",
        onChange: (e) => set("model", e.target.value),
        children: [
          /* @__PURE__ */ jsx("option", { value: "", children: "方案的默认模型" }),
          row.modelOptions.map(([v, t]) => /* @__PURE__ */ jsx("option", { value: v, children: t }, v))
        ]
      }
    ) : /* @__PURE__ */ jsx("span", { className: "hg-roster-follow", title: "没配方案：成员跟负责人用同一个方案与模型", children: "跟负责人" }),
    /* @__PURE__ */ jsxs("span", { className: "hg-roster-ops", children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "hg-roster-op",
          "data-roster-brief": true,
          title: "常设交代：写给这个岗位的固定要求，每次就位都带上",
          onClick: toggleBrief,
          children: p.brief ? "交代 ✓" : "交代"
        }
      ),
      /* @__PURE__ */ jsx("button", { type: "button", className: "hg-roster-op", "data-roster-del": true, title: "删掉这个岗位（点保存才生效）", onClick: onRemove, children: "删" })
    ] }),
    row.why ? /* @__PURE__ */ jsxs("div", { className: "hg-roster-why", children: [
      row.why,
      "——改成别的，或选回「跟负责人」"
    ] }) : null,
    /* @__PURE__ */ jsx(
      "textarea",
      {
        className: "hg-roster-brief",
        "data-r": "brief",
        rows: 2,
        hidden: !briefOpen,
        ref: briefRef,
        placeholder: "常设交代（可选）：写给这个岗位的固定要求，每次就位都带上",
        value: p.brief,
        onChange: (e) => set("brief", e.target.value)
      }
    )
  ] });
}
export {
  RosterRow
};
