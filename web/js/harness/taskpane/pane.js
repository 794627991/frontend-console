// 转译产物：源是同目录的 pane.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useMemo, useState } from "react";
import { interval } from "../../core/timers.js";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
import { foldView, todoMeta, todoRows } from "./model.js";
const Icon = ({ n }) => /* @__PURE__ */ jsx("i", { className: "hg-task-ico", dangerouslySetInnerHTML: { __html: ICO16[n] || "" } });
const UI_CLOSED = { subMore: false, todoMore: false, open: "" };
function errBox(msg) {
  return /* @__PURE__ */ jsx("div", { className: "hg-task-err", "data-hg-task-err": true, children: "[hg-task] 面板渲染异常 " + msg });
}
function SubRow({ r, on, k }) {
  const dot = r.st === "run" ? "run" : r.st === "err" ? "fail" : r.st === "stop" ? "stop" : "done";
  return /* @__PURE__ */ jsxs("div", { className: "hg-task-srow " + r.st, "data-hg-task-sub": r.tid, "data-hg-task-rpl": r.rpl ? "1" : void 0, children: [
    /* @__PURE__ */ jsxs(
      "button",
      {
        type: "button",
        className: "hg-task-hit",
        title: r.title,
        "aria-label": "打开子代理 " + r.name + (r.sub ? "：" + r.sub : ""),
        onClick: () => on.agentClick(r.tid, r.rpl),
        children: [
          /* @__PURE__ */ jsx("span", { className: "hg-task-dot " + dot, "aria-hidden": "true" }),
          /* @__PURE__ */ jsxs("span", { className: "hg-task-smain", children: [
            /* @__PURE__ */ jsxs("span", { className: "hg-task-l1", children: [
              /* @__PURE__ */ jsx("span", { className: "hg-task-name", children: r.name }),
              /* @__PURE__ */ jsx("span", { className: "hg-task-state " + r.st, children: r.state })
            ] }),
            r.sub ? /* @__PURE__ */ jsx("span", { className: "hg-task-sub", children: r.sub }) : null
          ] }),
          /* @__PURE__ */ jsx("span", { className: "hg-task-arrow", "aria-hidden": "true", children: "›" })
        ]
      }
    ),
    r.canStop ? /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "hg-task-stop",
        "data-hg-task-stop": r.tid,
        "aria-label": "停止子代理 " + r.name,
        onClick: (e) => {
          e.stopPropagation();
          on.stopAgent(r.tid);
        },
        children: "停止"
      }
    ) : null
  ] }, k);
}
function TodoRow({ t, open, on }) {
  return /* @__PURE__ */ jsxs("div", { className: "hg-task-todo " + t.status + (open ? " open" : ""), "data-hg-task-todo": t.position, children: [
    /* @__PURE__ */ jsxs(
      "button",
      {
        type: "button",
        className: "hg-task-trow",
        "aria-expanded": open ? "true" : "false",
        onClick: () => on.openTodo(t.content),
        children: [
          /* @__PURE__ */ jsx("span", { className: "hg-task-dot " + t.dot, role: "img", "aria-label": t.label }),
          /* @__PURE__ */ jsx("span", { className: "hg-task-tsubj" + (t.done ? " done" : ""), children: t.content }),
          t.pri ? /* @__PURE__ */ jsx("span", { className: "hg-task-prio " + t.priKey, children: t.pri }) : null,
          /* @__PURE__ */ jsx("span", { className: "hg-task-chev", "aria-hidden": "true", children: "›" })
        ]
      }
    ),
    open ? /* @__PURE__ */ jsxs("div", { className: "hg-task-tdetail", children: [
      t.content ? /* @__PURE__ */ jsx("p", { className: "hg-task-tfull", children: t.content }) : null,
      /* @__PURE__ */ jsx("p", { children: "优先级：" + t.priText + " · 状态：" + t.label })
    ] }) : null
  ] }, t.key);
}
function JobRow({ j, k, on }) {
  return /* @__PURE__ */ jsxs("div", { className: "hg-task-job", "data-hg-task-job": k, title: j.title, children: [
    /* @__PURE__ */ jsx("span", { className: "hg-task-dot run", "aria-hidden": "true" }),
    /* @__PURE__ */ jsx("span", { className: "hg-task-jobcmd", children: j.text }),
    j.dur ? /* @__PURE__ */ jsx("span", { className: "hg-task-jobmeta", children: "已运行 " + j.dur }) : null,
    j.canStop ? /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "hg-task-stop",
        "data-hg-task-stop": j.tid,
        "aria-label": "停止后台命令",
        onClick: () => on.stopBash(j.tid),
        children: "停止"
      }
    ) : null
  ] }, k);
}
function renderBody(view, todos, ui, on) {
  const sub = foldView(view.rows.length, ui.subMore);
  const list = todos && Array.isArray(todos.items) ? todos.items : null;
  const todoList = list ? todoRows(list) : [];
  const todo = foldView(todoList.length, ui.todoMore);
  return /* @__PURE__ */ jsxs("div", { className: "hg-task", "data-hg-taskpane": true, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-task-head", children: [
      /* @__PURE__ */ jsxs("button", { type: "button", className: "hg-task-add", "data-hg-task-add": true, onClick: on.addAgent, children: [
        /* @__PURE__ */ jsx(Icon, { n: "plus" }),
        "新增子代理"
      ] }),
      /* @__PURE__ */ jsxs("button", { type: "button", className: "hg-task-set", "data-hg-task-set": true, onClick: on.agentSettings, children: [
        /* @__PURE__ */ jsx(Icon, { n: "gear" }),
        "子代理设置"
      ] })
    ] }),
    /* @__PURE__ */ jsxs("section", { className: "hg-task-sec", "aria-label": "子智能体", "data-hg-task-sec": "subs", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-task-sec-head", children: [
        /* @__PURE__ */ jsx("span", { className: "hg-task-title", children: "子智能体" }),
        /* @__PURE__ */ jsx("span", { className: "hg-task-meta", "data-hg-task-submeta": true, children: view.meta })
      ] }),
      /* @__PURE__ */ jsx("div", { "data-hg-task-subs": true, children: view.rows.length ? view.rows.slice(0, sub.shown).map((r) => SubRow({ r, on, k: r.tid })) : /* @__PURE__ */ jsx("div", { className: "hg-task-empty", children: "还没有子智能体" }) }),
      sub.foldable ? /* @__PURE__ */ jsx("button", { type: "button", className: "hg-task-more", "data-hg-task-submore": true, onClick: () => on.toggle("sub"), children: ui.subMore ? "收起" : "显示其余 " + sub.hide + " 个" }) : null
    ] }),
    /* @__PURE__ */ jsxs("section", { className: "hg-task-sec", "aria-label": "待办任务", "data-hg-task-sec": "todos", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-task-sec-head", children: [
        /* @__PURE__ */ jsx("span", { className: "hg-task-title", children: "待办任务" }),
        /* @__PURE__ */ jsx("span", { className: "hg-task-meta", "data-hg-task-todometa": true, children: todoMeta(todoList) })
      ] }),
      /* @__PURE__ */ jsx("div", { "data-hg-task-todos": true, children: list === null ? todos && todos.err ? /* @__PURE__ */ jsx("div", { className: "hg-task-empty", "data-hg-task-todoerr": true, title: todos.err, children: "待办读取失败" }) : /* @__PURE__ */ jsx("div", { className: "hg-task-empty", "data-hg-task-todoload": true, children: "读取中…" }) : todoList.length ? todoList.slice(0, todo.shown).map((t) => TodoRow({ t, open: ui.open === t.content, on })) : /* @__PURE__ */ jsx("div", { className: "hg-task-empty", children: "暂无待办" }) }),
      list && todos.err ? /* @__PURE__ */ jsx("div", { className: "hg-task-errnote", title: todos.err, children: "刷新失败，显示的是上一次取到的" }) : null,
      todo.foldable ? /* @__PURE__ */ jsx("button", { type: "button", className: "hg-task-more", "data-hg-task-todomore": true, onClick: () => on.toggle("todo"), children: ui.todoMore ? "收起" : "显示其余 " + todo.hide + " 个" }) : null
    ] }),
    /* @__PURE__ */ jsxs("section", { className: "hg-task-sec", "aria-label": "后台任务", "data-hg-task-sec": "jobs", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-task-sec-head", children: [
        /* @__PURE__ */ jsx("span", { className: "hg-task-title", children: "后台任务" }),
        view.jobs.length ? /* @__PURE__ */ jsx("span", { className: "hg-task-meta", "data-hg-task-jobmeta": true, children: view.jobs.length + " 个在跑" }) : null
      ] }),
      /* @__PURE__ */ jsx("div", { "data-hg-task-jobs": true, children: view.jobs.length ? view.jobs.map((j) => JobRow({ j, k: j.key, on })) : /* @__PURE__ */ jsx("div", { className: "hg-task-empty", children: "没有在跑的后台任务" }) })
    ] })
  ] });
}
function TaskPane({ store, on }) {
  const rev = useUi(store, "capsuleRev");
  const active = useUi(store, "subActive") === on.tid;
  const subOpen = useUi(store, "subOpen");
  const sessions = useUi(store, "sessions");
  const todos = useUi(store, "taskTodos");
  const ui = useUi(store, "taskUi") || UI_CLOSED;
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => {
    if (!active) return null;
    try {
      return on.agentsView(now);
    } catch (e) {
      console.error("[hg-task] 视图模型异常", e);
      return { err: String(e && e.message || e), rows: [], meta: "", jobs: [], ticking: false };
    }
  }, [on, active, now, rev, sessions]);
  useEffect(() => {
    if (active && subOpen) setNow(Date.now());
  }, [active, subOpen]);
  const ticking = !!(view && view.ticking);
  useEffect(() => {
    if (!active || !ticking || !subOpen) return void 0;
    const id = interval(() => {
      if (typeof document === "undefined" || !document.hidden) setNow(Date.now());
    }, 1e3);
    return () => clearInterval(id);
  }, [active, ticking, subOpen]);
  if (!view) return null;
  if (view.err) return errBox(view.err);
  try {
    return renderBody(view, todos, ui, on);
  } catch (e) {
    console.error("[hg-task] 面板渲染异常", e);
    return errBox(String(e && e.message || e));
  }
}
export {
  TaskPane
};
