// 转译产物：源是同目录的 roster.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useRef, useState } from "react";
import { ICO16 } from "../../core/icons.js";
import { newPost, rosterCollect, rosterRow, rosterSet, ROSTER_MAX, TRIGGER_TIP } from "../roster-model.js";
import { RosterRow } from "./roster-row.js";
function RosterEditor({ posts, defaults, groups, archetypes, onSave, onLimit, onClose }) {
  const [list, setList] = useState(posts);
  const [focusKey, setFocusKey] = useState(null);
  const nextKey = useRef(posts.length);
  const set = (i) => (k, v) => setList((old) => rosterSet(old, i, k, v));
  const remove = (i) => setList((old) => old.filter((_, at) => at !== i));
  const reset = () => setList(defaults.map((p) => Object.assign({}, p, { _k: nextKey.current++ })));
  const add = () => {
    if (list.length >= ROSTER_MAX) {
      onLimit();
      return;
    }
    const row = newPost(archetypes);
    row._k = nextKey.current++;
    setList((old) => old.concat([row]));
    setFocusKey(row._k);
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal hg-modal-cfg hg-roster", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-title", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-roster-tico", dangerouslySetInnerHTML: { __html: ICO16.users } }),
      "编队 · 团队岗位"
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-body", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-cfg-hint", children: [
        "岗位是团队的常设角色。团队一开工，这里的岗位全部就位；岗位配了方案 / 模型的，成员用那一家，没配的跟负责人。",
        /* @__PURE__ */ jsx("b", { children: "保存后，下一次拉起成员按新编队来" }),
        "；已经在跑的成员不变。"
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-roster-table", children: [
        /* @__PURE__ */ jsxs("div", { className: "hg-roster-head", children: [
          /* @__PURE__ */ jsx("span", { children: "岗位" }),
          /* @__PURE__ */ jsx("span", { children: "原型" }),
          /* @__PURE__ */ jsx("span", { children: "触发" }),
          /* @__PURE__ */ jsx("span", { children: "方案" }),
          /* @__PURE__ */ jsx("span", { children: "模型" }),
          /* @__PURE__ */ jsx("span", {})
        ] }),
        /* @__PURE__ */ jsx("div", { className: "hg-roster-rows", "data-roster-rows": true, children: list.length ? list.map((p, i) => /* @__PURE__ */ jsx(
          RosterRow,
          {
            p,
            row: rosterRow(p, groups, archetypes),
            set: set(i),
            onRemove: () => remove(i),
            focusName: focusKey === p._k,
            onFocused: () => setFocusKey(null)
          },
          p._k
        )) : /* @__PURE__ */ jsx("div", { className: "hg-roster-empty", children: "编队是空的：团队里没有常设岗位，成员都要负责人现拉。点「添加岗位」或「恢复默认」。" }) })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-roster-note", children: [
        TRIGGER_TIP,
        "。岗位成员各自用配的方案，所以把它们指派出去的代码会交给那一家。"
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-roster-foot", children: [
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn", onClick: add, children: "添加岗位" }),
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn", title: "把内置的四个岗位填回表格（点保存才生效）", onClick: reset, children: "恢复默认" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-acts", children: [
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn", onClick: () => onClose(null), children: "取消" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "btn primary",
          onClick: () => {
            const posts2 = rosterCollect(list);
            if (onSave(posts2)) onClose(posts2);
          },
          children: "保存"
        }
      )
    ] })
  ] });
}
export {
  RosterEditor
};
