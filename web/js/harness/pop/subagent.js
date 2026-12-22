// 转译产物：源是同目录的 subagent.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useState } from "react";
import { ICO16 } from "../../core/icons.js";
function SubagentCfg({ view, onClose }) {
  const [model, setModel] = useState(view.cur);
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal hg-modal-cfg hg-subagent", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-title", children: [
      /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.robot } }),
      " 子代理模型",
      view.vendors.length ? /* @__PURE__ */ jsx(
        "select",
        {
          className: "hg-subagent-vendor",
          "data-hg-sa-vendor": true,
          value: view.viewing,
          title: "每个方案有自己的子代理模型——换一个方案就换一份",
          onChange: (e) => onClose({ __switch: e.target.value }),
          children: view.vendors.map((v) => /* @__PURE__ */ jsx("option", { value: v.id, children: v.text }, v.id))
        }
      ) : null
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-body", children: [
      view.scoped ? /* @__PURE__ */ jsxs("div", { className: "hg-subagent-note", "data-hg-sa-scope": true, children: [
        "这是方案「",
        view.scopeName,
        "」自己的子代理模型——用着它的会话按这里派的模型走。"
      ] }) : null,
      /* @__PURE__ */ jsxs("div", { className: "hg-cfg-hint", children: [
        "通用子代理 = 会话用 Task 派出去、定义里没写 model 的那一类（探查 / 搜索 / 并行小任务）。这里指定它用的模型，",
        /* @__PURE__ */ jsx("b", { children: "保存后活着的会话从下条消息起生效" }),
        "。团队里派出的成员会话不在这里配——按「任务管理 → 编队」里岗位配的方案与模型走，没配的跟负责人。"
      ] }),
      /* @__PURE__ */ jsxs("label", { className: "hg-cfg-label", children: [
        "通用子代理的模型",
        /* @__PURE__ */ jsx(
          "select",
          {
            name: "hg_sa_model",
            "data-hg-sa-model": true,
            className: "hg-subagent-model",
            value: model,
            title: "Task 派出去的通用子代理（探查 / 搜索 / 并行任务，定义里没写 model 的那一类）用的模型。留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型",
            onChange: (e) => setModel(e.target.value),
            children: view.options.map((o) => /* @__PURE__ */ jsx("option", { value: o.id, children: o.text }, o.id))
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-subagent-note", children: [
        "留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型。当前：",
        /* @__PURE__ */ jsx("b", { children: view.curTxt }),
        "；方案的默认模型：",
        view.defaultModel
      ] }),
      view.invalidDefs && view.invalidDefs.length ? /* @__PURE__ */ jsxs("div", { className: "hg-subagent-invalid", "data-hg-sa-invalid": true, children: [
        /* @__PURE__ */ jsx("div", { className: "hg-cfg-label", children: "定义文件里模型不可用的子代理" }),
        view.invalidDefs.map((d) => /* @__PURE__ */ jsxs("div", { className: "hg-sa-inv-row", "data-hg-sa-inv": d.type, children: [
          /* @__PURE__ */ jsx("b", { children: d.type }),
          /* @__PURE__ */ jsx("span", { className: "hg-sa-inv-model", children: d.label }),
          /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              className: "btn",
              "data-hg-sa-fix": d.type,
              onClick: () => onClose({ __fix: d.type }),
              children: "改成跟随当前模型"
            }
          )
        ] }, d.type)),
        /* @__PURE__ */ jsx("div", { className: "hg-subagent-note", children: "改为跟随当前模型会把这个子代理定义文件里的 model 改成 inherit（写前备份原文件）。" })
      ] }) : null
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-acts", children: [
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn", onClick: () => onClose(null), children: "取消" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "btn primary",
          onClick: () => onClose({ subagent_model: String(model || "").trim() }),
          children: "保存"
        }
      )
    ] })
  ] });
}
export {
  SubagentCfg
};
