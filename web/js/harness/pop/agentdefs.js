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
function GeneralSection({ sm, on }) {
  const [vendor, setVendor] = useState(sm && sm.viewing ? sm.viewing : "");
  const [cur, setCur] = useState(sm || {});
  const [model, setModel] = useState(sm && sm.chosen || "");
  const [busy, setBusy] = useState(false);
  if (!sm) return null;
  const switchVendor = async (name) => {
    setVendor(name);
    const j = await on.subModel(name);
    if (j && j.ok) {
      setCur(j);
      setModel(j.chosen || "");
    }
  };
  const save = async () => {
    setBusy(true);
    const r = await on.saveSubModel(vendor, model);
    setBusy(false);
    if (r && r.ok) {
      setCur(Object.assign({}, cur, { chosen: model }));
      on.done("通用子代理模型已保存" + (r.name ? "（方案「" + r.name + "」）" : "") + "——活着的会话从下条消息起生效");
    } else on.fail(r && r.err);
  };
  const vendors = sm.vendors || [];
  const opts = cur.options || [];
  return /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec hg-adf-general", "data-hg-adf-general": true, children: [
    /* @__PURE__ */ jsx("div", { className: "hg-adf-sec-head", children: /* @__PURE__ */ jsx("span", { children: "通用子代理模型" }) }),
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-card", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-adf-row inline", children: [
        vendors.length ? /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
          "方案",
          /* @__PURE__ */ jsx("select", { value: vendor, "data-hg-adf-sa-vendor": true, onChange: (e) => switchVendor(e.target.value), children: vendors.map((v) => /* @__PURE__ */ jsx("option", { value: v.id, children: v.text }, v.id)) })
        ] }) : null,
        /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld grow", children: [
          "模型",
          /* @__PURE__ */ jsx("select", { value: model, "data-hg-adf-sa-model": true, onChange: (e) => setModel(e.target.value), children: opts.length ? opts.map((o) => /* @__PURE__ */ jsx("option", { value: o.id, children: o.text }, o.id)) : /* @__PURE__ */ jsx("option", { value: "", children: "跟随主会话模型" }) })
        ] }),
        /* @__PURE__ */ jsx("button", { type: "button", className: "btn btn-sm primary", disabled: busy, "data-hg-adf-sa-save": true, onClick: save, children: "保存" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-adf-note", children: [
        "会话用 Task / Agent 派出去、没有专门定义的那类通用子代理用的模型。当前：",
        /* @__PURE__ */ jsx("b", { children: cur.curTxt || "跟随主会话模型" }),
        "（方案的默认模型：",
        cur.defaultModel || "未设置",
        "）"
      ] })
    ] })
  ] });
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
  return /* @__PURE__ */ jsxs("div", { className: "hg-adf-card", "data-hg-adf-builtin": b.name, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-row builtin", children: [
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
          children: edit ? "收起" : "设置"
        }
      )
    ] }),
    edit ? /* @__PURE__ */ jsxs("div", { className: "hg-adf-bedit", "data-hg-adf-beditbox": b.name, children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-adf-frow", children: [
        /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld grow", children: [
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
        /* @__PURE__ */ jsxs("div", { className: "hg-adf-bacts", children: [
          /* @__PURE__ */ jsx("button", { type: "button", className: "btn btn-sm", onClick: () => setEdit(false), children: "取消" }),
          /* @__PURE__ */ jsx("button", { type: "button", className: "btn btn-sm primary", disabled: busy, onClick: save, children: "保存" })
        ] })
      ] }),
      /* @__PURE__ */ jsx("span", { className: "hg-adf-note", children: b.name === "general-purpose" ? "方案的通用子代理模型优先；这里手设的值在方案没指定时持续生效。" : "写盘即生效；活着的会话要到下一条消息（换进程）才读。" })
    ] }) : null
  ] });
}
function CustomRow({ d, onEdit }) {
  const [confirming, setConfirming] = useState(false);
  const on = onEdit.on;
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
  return /* @__PURE__ */ jsx("div", { className: "hg-adf-card" + (d.disabled ? " off" : ""), "data-hg-adf-custom": d.name, children: /* @__PURE__ */ jsxs("div", { className: "hg-adf-row custom", children: [
    /* @__PURE__ */ jsx("span", { className: "hg-adf-dot", style: { background: d.color || "#8a8f98" }, "aria-hidden": "true" }),
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-cmain", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-adf-l1", children: [
        /* @__PURE__ */ jsx("span", { className: "hg-adf-name", title: d.desc, children: d.name }),
        /* @__PURE__ */ jsx("span", { className: "hg-adf-badge scope", children: SCOPE_ZH[d.scope] || d.scope }),
        d.model_void && d.model ? /* @__PURE__ */ jsx("span", { className: "hg-adf-mmodel warn", title: "定义里写的是 " + _hgModelName(d.model) + "，基座不认这个写法，实际跟随主会话", children: "模型写法基座不认" }) : /* @__PURE__ */ jsx("span", { className: "hg-adf-mmodel", children: modelText(d) })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "hg-adf-desc", title: d.desc, children: d.desc })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-cacts", children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "btn btn-sm",
          "data-hg-adf-edit": d.name,
          title: "修改这个子代理定义",
          onClick: () => onEdit.edit(d),
          children: "修改"
        }
      ),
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
    ] })
  ] }) });
}
function DefForm({ sid, on, editing }) {
  const [f, setF] = useState(() => {
    if (!editing) return EMPTY_FORM;
    const d = editing;
    return {
      scope: d.scope || "user",
      name: d.name || "",
      color: d.color || "",
      model: d.model || "",
      thought: d.thought || "",
      desc: d.desc || "",
      tools: (d.tools || []).join(", "),
      prompt: d.prompt || "",
      inject: !!d.inject
    };
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: k === "inject" ? e.target.checked : e.target.value });
  const canProject = !!sid;
  const submit = async () => {
    setBusy(true);
    const fields = {
      scope: f.scope,
      file: editing && editing.file,
      name: f.name,
      desc: f.desc,
      color: f.color,
      model: f.model,
      thought: f.thought,
      tools: f.tools,
      prompt: f.prompt,
      inject: f.inject
    };
    const r = editing ? await on.post("update", fields) : await on.post("create", { ...f, sid });
    setBusy(false);
    if (r && r.ok) {
      on.created();
    } else on.fail(r && r.err);
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-adf-form", "data-hg-adf-form": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-adf-frow", children: [
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld", children: [
        "作用域",
        /* @__PURE__ */ jsxs("select", { value: f.scope, "data-hg-adf-scope": true, disabled: !!editing, onChange: set("scope"), children: [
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
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld grow", children: [
        "名称",
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "text",
            value: f.name,
            "data-hg-adf-name": true,
            maxLength: 64,
            placeholder: "如 code-reviewer",
            disabled: !!editing,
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
      /* @__PURE__ */ jsxs("label", { className: "hg-adf-fld grow", children: [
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
      /* @__PURE__ */ jsx("button", { type: "button", className: "btn primary", "data-hg-adf-submit": true, disabled: busy, onClick: submit, children: editing ? "保存修改" : "确认新增" })
    ] })
  ] });
}
function AgentDefs({ view, on, onClose }) {
  const [mode, setMode] = useState(view.mode || "list");
  const [editing, setEditing] = useState(view.edit || null);
  const [err, setErr] = useState("");
  const [defs, setDefs] = useState(view.defs || {});
  const reload = async () => {
    const j = await on.refetch();
    if (j && j.ok) setDefs(j);
    else setErr(errText(j && (j.err || j.warn)));
  };
  const editOn = {
    post: on.post,
    fail: setErr,
    reload,
    edit: (d) => {
      setErr("");
      setEditing(d);
      setMode("create");
    }
  };
  const formOn = {
    options: () => defs.model_options || [],
    post: on.post,
    fail: setErr,
    created: () => {
      setMode("list");
      setEditing(null);
      reload();
    }
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal hg-modal-cfg hg-adf", "data-hg-adf": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-title", children: [
      /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.users } }),
      mode === "create" ? editing ? "修改子代理 · " + editing.name : "新增子代理" : "子代理设置"
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-body", children: [
      /* @__PURE__ */ jsx(WarnBox, { text: defs.warn }),
      /* @__PURE__ */ jsx(WarnBox, { text: err }),
      mode === "create" ? /* @__PURE__ */ jsx(DefForm, { sid: view.sid, on: formOn, editing }) : /* @__PURE__ */ jsxs("div", { className: "hg-adf-list", "data-hg-adf-list": true, children: [
        on.subModel ? /* @__PURE__ */ jsx(GeneralSection, { sm: defs.sub_model, on: {
          subModel: on.subModel,
          saveSubModel: on.saveSubModel,
          fail: setErr,
          done: (t) => on.notice && on.notice(t)
        } }) : null,
        /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec", children: [
          /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec-head", children: [
            /* @__PURE__ */ jsx("span", { children: "内置子代理" }),
            /* @__PURE__ */ jsxs(
              "button",
              {
                type: "button",
                className: "btn btn-sm primary",
                "data-hg-adf-add": true,
                onClick: () => {
                  setErr("");
                  setEditing(null);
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
          /* @__PURE__ */ jsxs("div", { className: "hg-adf-sec-head", children: [
            /* @__PURE__ */ jsx("span", { children: "自定义子代理" }),
            /* @__PURE__ */ jsxs("span", { className: "hg-adf-count", children: [
              (defs.custom || []).length,
              " 个"
            ] })
          ] }),
          (defs.custom || []).length ? (defs.custom || []).map((d) => /* @__PURE__ */ jsx(CustomRow, { d, onEdit: editOn }, d.scope + ":" + (d.file || d.name))) : /* @__PURE__ */ jsx("div", { className: "hg-adf-empty", children: "还没有自定义子代理——点右上角「新增子代理」建一个" })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "hg-adf-note foot", children: "定义文件与状态改动都是会话建运行时（新会话，或活着的会话下一条消息换进程）时才读；改完对活着的会话不立刻生效。" })
      ] })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-modal-acts", children: mode === "create" ? null : /* @__PURE__ */ jsx("button", { type: "button", className: "btn", onClick: () => {
      if (typeof onClose === "function") onClose(null);
    }, children: "关闭" }) })
  ] });
}
export {
  AgentDefs,
  errText
};
