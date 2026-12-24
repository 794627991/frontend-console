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
        "通用子代理 = 会话用 Task / Agent 派出去、没有专门定义的那一个（探查 / 搜索 / 并行小任务）。这里指定它用的模型，",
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
            title: "用 Task / Agent 派出去的通用子代理（探查 / 搜索 / 并行任务，没有专门定义的那一个）用的模型。留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型",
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
        /* @__PURE__ */ jsx("div", { className: "hg-cfg-label", children: "定义文件里这个方案用不了其模型的子代理" }),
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
        /* @__PURE__ */ jsx("div", { className: "hg-subagent-note", children: "改为跟随当前模型会把这个子代理定义文件里的 model 改成 inherit（写前备份原文件）；会话进程重开后生效。" })
      ] }) : null,
      view.followingDefs && view.followingDefs.length ? /* @__PURE__ */ jsxs("div", { className: "hg-subagent-following", "data-hg-sa-following": true, children: [
        /* @__PURE__ */ jsx("div", { className: "hg-cfg-label", children: "定义文件里写了模型、基座却不认这个写法的子代理（实际跟随主会话）" }),
        view.followingDefs.map((d) => /* @__PURE__ */ jsxs("div", { className: "hg-sa-fol-row", "data-hg-sa-fol": d.type, children: [
          /* @__PURE__ */ jsx("b", { children: d.type }),
          /* @__PURE__ */ jsxs("span", { className: "hg-sa-fol-model", children: [
            "定义里写的是 ",
            d.model
          ] })
        ] }, d.type)),
        /* @__PURE__ */ jsx("div", { className: "hg-subagent-note", children: "基座只认「供应方标识/模型名」的完整写法，光一个模型名、大小写写错的别名都当没写。这一行不起作用，可以改成 inherit 或删掉。" })
      ] }) : null,
      view.legacy && view.legacy.rows.length ? /* @__PURE__ */ jsxs("div", { className: "hg-subagent-following", "data-hg-sa-legacy": true, children: [
        /* @__PURE__ */ jsx("div", { className: "hg-cfg-label", children: "从 Claude 时代迁过来的子代理定义" }),
        view.legacy.rows.map((d) => /* @__PURE__ */ jsxs("div", { className: "hg-sa-fol-row", "data-hg-sa-leg": d.file, children: [
          /* @__PURE__ */ jsx("b", { children: d.type }),
          /* @__PURE__ */ jsx("span", { className: "hg-sa-fol-model", children: d.text })
        ] }, d.file)),
        /* @__PURE__ */ jsx("div", { className: "hg-subagent-note", children: "迁进来的定义在每条会话启动时校正成这条会话自己方案的同一个模型；你改过它的 model 行之后就不再跟着方案走。" })
      ] }) : null,
      view.legacy && !view.legacy.ok ? /* @__PURE__ */ jsx("div", { className: "hg-subagent-note", "data-hg-sa-legacy-bad": true, children: "子代理定义的迁移记录读不出来（ZCode 存储目录下的 agents-migration.json 坏了）：Claude 时代的旧定义这会儿导不进来，面板也说不清它们迁没迁成。把那个文件改名挪走，下一条会话启动会重新对账——已经导进来的定义还在，只是不再跟着会话的方案校正。" }) : null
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
