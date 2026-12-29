// 转译产物：源是同目录的 agentdefs.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useState } from "react";
import { ICO16 } from "../../core/icons.js";
import { THINKS } from "../composer/model.js";
import { _hgModelName } from "../base.js";
const thinkOpts = () => [["", "跟随会话"]].concat(Object.keys(THINKS).map((k) => [k, THINKS[k]]));
const COLOR_OPTS = ["", "red", "blue", "green", "yellow", "purple", "orange", "pink", "cyan"];
const COLOR_ZH = { red: "红", blue: "蓝", green: "绿", yellow: "黄", purple: "紫", orange: "橙", pink: "粉", cyan: "青" };
const SCOPE_ZH = { user: "全局", project: "项目" };
const EMPTY_FORM = { scope: "user", name: "", color: "", model: "", thought: "", desc: "", tools: "", prompt: "", inject: false };
function errText(e) {
  return String(e && e.message || e || "操作失败");
}
function modelText(sel) {
  if (!sel.model) return "跟随会话";
  return _hgModelName(sel.model) + (sel.thought ? "（" + (THINKS[sel.thought] || sel.thought) + "）" : "");
}
function WarnBox({ text }) {
  return text ? /* @__PURE__ */ jsx("div", { className: "hg-adf-warn", "data-hg-adf-warn": true, children: text }) : null;
}
function BuiltinRow({ b, on }) {
  const [edit, setEdit] = useState(false);
  const [model, setModel] = useState("");
  const [thought, setThought] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    const r = await on.post("set_builtin", { name: b.name, model, thought: model ? thought || "" : "" });
    setBusy(false);
    if (r && r.ok) {
      setEdit(false);
      on.reload();
    } else on.fail(r && r.err);
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-adf-row builtin", "data-hg-adf-builtin": b.name, children: [
    /* @__PURE__ */ jsx("span", { className: "hg-adf-badge", title: "基座自带的子代理，不能删", children: "内置" }),
    /* @__PURE__ */ jsx("span", { className: "hg-adf-name", children: b.name }),
    /* @__PURE__ */ jsx("span", { className: "hg-adf-mmodel", "data-hg-adf-bmodel": b.name, children: modelText(b) }),
    /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "btn btn-sm",
        "data-hg-adf-bedit": b.name,
        onClick: () => {
          setModel(b.model ? b.provider ? b.provider + "/" + b.model : b.model : "");
          setThought(b.thought || "");
          setEdit(!edit);
        },
        children: "设置"
      }
    ),
    edit ? /* @__PURE__ */ jsxs("div", { className: "hg-adf-bedit", "data-hg-adf-beditbox": b.name, children: [
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "模型",
        /* @__PURE__ */ jsxs(
          "select",
          {
            value: model,
            "data-hg-adf-bmodel-sel": b.name,
            onChange: (e) => {
              setModel(e.target.value);
              if (!e.target.value) setThought("");
            },
            children: [
              /* @__PURE__ */ jsx("option", { value: "", children: "跟随会话" }),
              on.options().map((o) => /* @__PURE__ */ jsx("option", { value: o.value, children: o.text }, o.value))
            ]
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "思考档位",
        /* @__PURE__ */ jsx(
          "select",
          {
            value: thought,
            "data-hg-adf-bthink-sel": b.name,
            disabled: !model,
            onChange: (e) => setThought(e.target.value),
            title: !model ? "跟随会话时档位跟会话走" : "不选就是这一家模型的默认档",
            children: thinkOpts().filter(([v]) => v === "" || !!model).map(([v, t]) => /* @__PURE__ */ jsx("option", { value: v, children: t }, v))
          }
        )
      ] }),
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn btn-sm primary", disabled: busy, onClick: save, children: "保存" }),
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn btn-sm", onClick: () => setEdit(false), children: "取消" }),
      /* @__PURE__ */ jsx("span", { className: "hg-adf-note", children: b.name === "general-purpose" ? "方案的通用子代理模型优先；这里手设的值在方案没指定时持续生效。" : "写盘即生效；活着的会话要到下一条消息（换进程）才读。" })
    ] }) : null
  ] });
}
function CustomRow({ d, on }) {
  const [confirming, setConfirming] = useState(false);
  const toggle = async () => {
    const r = await on.post("set_state", { name: d.name, enabled: !d.disabled });
    if (r && r.ok) on.reload();
    else on.fail(r && r.err);
  };
  const del = async () => {
    if (!confirming) {
      setConfirming(true);
      return;
    }
    const r = await on.post("delete", { name: d.name, file: d.file, scope: d.scope });
    if (r && r.ok) on.reload();
    else on.fail(r && r.err);
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-adf-row custom" + (d.disabled ? " off" : ""), "data-hg-adf-custom": d.name, children: [
    /* @__PURE__ */ jsx("span", { className: "hg-adf-dot", style: { background: d.color || "#8a8f98" }, "aria-hidden": "true" }),
    /* @__PURE__ */ jsx("span", { className: "hg-adf-name", title: d.desc, children: d.name }),
    /* @__PURE__ */ jsx("span", { className: "hg-adf-badge scope", children: SCOPE_ZH[d.scope] || d.scope }),
    /* @__PURE__ */ jsx("span", { className: "hg-adf-desc", children: d.desc }),
    d.model_void && d.model ? /* @__PURE__ */ jsx("span", { className: "hg-adf-mmodel warn", title: "定义里写的是 " + _hgModelName(d.model) + "，基座不认这个写法，实际跟随主会话", children: "模型写法基座不认" }) : /* @__PURE__ */ jsx("span", { className: "hg-adf-mmodel", children: modelText(d) }),
    d.scope === "user" ? /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "btn btn-sm" + (d.disabled ? "" : " on"),
        "data-hg-adf-toggle": d.name,
        title: d.disabled ? "已停用（基座派任务时跳过它）；点这里启用" : "已启用；点这里停用",
        onClick: toggle,
        children: d.disabled ? "已停用" : "已启用"
      }
    ) : /* @__PURE__ */ jsx("span", { className: "hg-adf-note", children: "项目级" }),
    /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "btn btn-sm" + (confirming ? " danger" : ""),
        "data-hg-adf-del": d.name,
        title: "删除这个定义文件（不可恢复）",
        onClick: del,
        onMouseLeave: () => setConfirming(false),
        children: confirming ? "确认删除？" : "删除"
      }
    )
  ] });
}
function CreateForm({ sid, on }) {
  const [f, setF] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: k === "inject" ? e.target.checked : e.target.value });
  const canProject = !!sid;
  const submit = async () => {
    setBusy(true);
    const r = await on.post("create", { ...f, sid });
    setBusy(false);
    if (r && r.ok) {
      on.created();
    } else on.fail(r && r.err);
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-adf-form", "data-hg-adf-form": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-frow", children: [
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "作用域",
        /* @__PURE__ */ jsxs("select", { value: f.scope, "data-hg-adf-scope": true, onChange: set("scope"), children: [
          /* @__PURE__ */ jsx("option", { value: "user", children: "全局（所有会话可用）" }),
          /* @__PURE__ */ jsx(
            "option",
            {
              value: "project",
              disabled: !canProject,
              title: canProject ? "写在当前会话工作目录的 .zcode/agents 下" : "要有会话才知道写到哪（工作目录）",
              children: "本项目（跟着会话工作目录）"
            }
          )
        ] })
      ] }),
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "名称",
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "text",
            value: f.name,
            "data-hg-adf-name": true,
            maxLength: 64,
            placeholder: "如 code-reviewer",
            onChange: set("name")
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "颜色",
        /* @__PURE__ */ jsx("select", { value: f.color, "data-hg-adf-color": true, onChange: set("color"), children: COLOR_OPTS.map((c) => /* @__PURE__ */ jsx("option", { value: c, children: c ? COLOR_ZH[c] + "（" + c + "）" : "默认" }, c)) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-frow", children: [
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "模型",
        /* @__PURE__ */ jsxs("select", { value: f.model, "data-hg-adf-model": true, onChange: set("model"), children: [
          /* @__PURE__ */ jsx("option", { value: "", children: "不指定（跟随会话模型）" }),
          on.options().map((o) => /* @__PURE__ */ jsx("option", { value: o.value, children: o.text }, o.value))
        ] })
      ] }),
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "思考档位",
        /* @__PURE__ */ jsx("select", { value: f.thought, "data-hg-adf-think": true, onChange: set("thought"), disabled: !f.model, children: thinkOpts().filter(([v]) => v === "" || !!f.model).map(([v, t]) => /* @__PURE__ */ jsx("option", { value: v, children: t }, v)) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld wide", children: [
      "描述",
      /* @__PURE__ */ jsx(
        "input",
        {
          type: "text",
          value: f.desc,
          "data-hg-adf-desc": true,
          maxLength: 200,
          placeholder: "什么时候用这个子代理（必填，会话的 AI 按它挑人）",
          onChange: set("desc")
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld wide", children: [
      "可用工具",
      /* @__PURE__ */ jsx(
        "input",
        {
          type: "text",
          value: f.tools,
          "data-hg-adf-tools": true,
          placeholder: "逗号分隔，如 Read, Grep, Glob；留空 = 全部工具",
          onChange: set("tools")
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld wide check", children: [
      /* @__PURE__ */ jsx("input", { type: "checkbox", checked: f.inject, "data-hg-adf-inject": true, onChange: set("inject") }),
      "注入 AGENTS.md（把项目根 AGENTS.md 的内容喂给这个子代理）"
    ] }),
    /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld wide", children: [
      "系统提示词",
      /* @__PURE__ */ jsx(
        "textarea",
        {
          value: f.prompt,
          "data-hg-adf-prompt": true,
          rows: 6,
          placeholder: "这个子代理的做事方式与边界（正文；留空 = 只按描述干活）",
          onChange: set("prompt")
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-acts", children: [
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn", onClick: () => on.created(), children: "取消" }),
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn primary", "data-hg-adf-submit": true, disabled: busy, onClick: submit, children: "确认新增" })
    ] })
  ] });
}
function AgentDefs({ view, on, onClose }) {
  const [mode, setMode] = useState(view.mode || "list");
  const [err, setErr] = useState("");
  const [defs, setDefs] = useState(view.defs || {});
  const reload = async () => {
    const j = await on.refetch();
    if (j && j.ok) setDefs(j);
    else setErr(errText(j && (j.err || j.warn)));
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal hg-modal-cfg hg-adf", "data-hg-adf": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-title", children: [
      /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.users } }),
      mode === "create" ? "新增子代理" : "子代理设置"
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-body", children: [
      /* @__PURE__ */ jsx(WarnBox, { text: defs.warn }),
      /* @__PURE__ */ jsx(WarnBox, { text: err }),
      mode === "create" ? /* @__PURE__ */ jsx(CreateForm, { sid: view.sid, on: {
        options: () => defs.model_options || [],
        post: on.post,
        fail: setErr,
        created: () => {
          setMode("list");
          reload();
        }
      } }) : /* @__PURE__ */ jsxs("div", { className: "hg-adf-list", "data-hg-adf-list": true, children: [
        /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec", children: [
          /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec-head", children: [
            /* @__PURE__ */ jsx("span", { children: "内置" }),
            /* @__PURE__ */ jsxs(
              "button",
              {
                type: "button",
                className: "btn btn-sm",
                "data-hg-adf-add": true,
                onClick: () => {
                  setErr("");
                  setMode("create");
                },
                children: [
                  /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.plus } }),
                  " 新增子代理"
                ]
              }
            )
          ] }),
          (defs.builtin || []).map((b) => /* @__PURE__ */ jsx(BuiltinRow, { b, on: {
            options: () => defs.model_options || [],
            post: on.post,
            fail: setErr,
            reload
          } }, b.name))
        ] }),
        /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec", children: [
          /* @__PURE__ */ jsx("div", { className: "hg-adf-sec-head", children: /* @__PURE__ */ jsx("span", { children: "自定义" }) }),
          (defs.custom || []).length ? (defs.custom || []).map((d) => /* @__PURE__ */ jsx(CustomRow, { d, on: {
            post: on.post,
            fail: setErr,
            reload
          } }, d.scope + ":" + (d.file || d.name))) : /* @__PURE__ */ jsx("div", { className: "hg-adf-empty", children: "还没有自定义子代理——用上面的「新增子代理」建一个" })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "hg-adf-note foot", children: "定义文件与状态改动都是会话建运行时（新会话，或活着的会话下一条消息换进程）时才读；改完对活着的会话不立刻生效。" })
      ] })
    ] }),
    mode === "list" ? /* @__PURE__ */ jsx("div", { className: "hg-modal-acts", children: /* @__PURE__ */ jsx("button", { type: "button", className: "btn", onClick: () => {
      if (typeof onClose === "function") onClose(null);
    }, children: "关闭" }) }) : null
  ] });
}
export {
  AgentDefs,
  errText
};
