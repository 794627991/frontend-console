// 转译产物：源是同目录的 top.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useRef } from "react";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
function SkTop({ store, on }) {
  const status = useUi(store, "status");
  const srcOpts = useUi(store, "srcOpts");
  const srcMode = useUi(store, "srcMode");
  const fileRef = useRef(null);
  return /* @__PURE__ */ jsxs("div", { className: "sk-top", children: [
    /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "sk-back",
        "data-sk-back": true,
        title: "返回会话",
        onClick: () => on.back(),
        children: "←"
      }
    ),
    /* @__PURE__ */ jsxs("div", { className: "sk-title", children: [
      /* @__PURE__ */ jsx("b", { children: "技能仓库" }),
      /* @__PURE__ */ jsx("span", { id: "skSub", children: "发现 · 安装 · 管理 Claude 技能" })
    ] }),
    /* @__PURE__ */ jsx("span", { className: "sk-status", id: "skStatus", children: status ? /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx("i", { className: "dot " + status.dot }),
      status.text
    ] }) : null }),
    /* @__PURE__ */ jsx(
      "select",
      {
        autoComplete: "off",
        id: "skSource",
        title: "技能下载源：失败自动换下一源；源间内容不一致默认拒装",
        style: {
          background: "var(--bg-input)",
          border: "1px solid var(--border)",
          color: "var(--fg)",
          borderRadius: "6px",
          padding: "6px 8px",
          fontSize: "12px",
          maxWidth: "150px"
        },
        value: srcMode,
        onChange: (e) => on.sourceChange(e.target.value),
        children: srcOpts.length ? srcOpts.map((o) => /* @__PURE__ */ jsx("option", { value: o.id, children: o.name }, o.id)) : /* @__PURE__ */ jsx("option", { value: "", children: "源…" })
      }
    ),
    /* @__PURE__ */ jsx(
      "input",
      {
        autoComplete: "off",
        className: "sk-search",
        id: "skSearch",
        placeholder: "搜索技能（支持中文，自动英译）…",
        onKeyDown: (e) => {
          if (e.key === "Enter") on.search(e.target.value.trim());
        }
      }
    ),
    /* @__PURE__ */ jsxs(
      "button",
      {
        type: "button",
        className: "sk-btn",
        "data-sk-import": true,
        title: "导入离线包（离线安装）",
        onClick: () => {
          const f = fileRef.current;
          f.value = "";
          f.click();
        },
        children: [
          /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.package } }),
          " 导入离线包"
        ]
      }
    ),
    /* @__PURE__ */ jsx(
      "input",
      {
        type: "file",
        id: "skFile",
        accept: ".zip",
        style: { display: "none" },
        ref: fileRef,
        onChange: (e) => {
          const f = e.target.files[0];
          if (f) on.packFile(f);
        }
      }
    )
  ] });
}
export {
  SkTop
};
