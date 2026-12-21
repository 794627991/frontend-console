// 转译产物：源是同目录的 dyn.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { Fragment as Fragment2, useEffect, useMemo, useState } from "react";
import { interval } from "../../core/timers.js";
import { useUi } from "../useui.js";
function errSec(z, msg) {
  return /* @__PURE__ */ jsx("section", { className: "hg-dyn-sec", "data-hg-sec": z, children: /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sec-head", children: [
    "[hg-dyn] 分区渲染异常 ",
    z,
    " ",
    msg
  ] }) });
}
function ProcRow({ r, onJump, k }) {
  return /* @__PURE__ */ jsxs("button", { type: "button", className: r.cls, "data-hg-todo": true, title: r.title, onClick: onJump, children: [
    /* @__PURE__ */ jsx("span", { className: "hg-proc-ico", children: r.ico }),
    /* @__PURE__ */ jsx("span", { className: "hg-proc-tt", children: r.text })
  ] }, k);
}
function ProcGrp({ which, g, on, onJump, k }) {
  return /* @__PURE__ */ jsxs(Fragment2, { children: [
    /* @__PURE__ */ jsxs("button", { type: "button", className: "hg-proc-grp", "data-hg-proc-tgl": which, onClick: () => on.procToggle(which), children: [
      /* @__PURE__ */ jsx("span", { className: "h-chev" + (g.open ? " open" : ""), children: "‹" }),
      /* @__PURE__ */ jsxs("span", { className: "hg-proc-grp-name", children: [
        which === "done" ? "已完成" : "待处理",
        " ",
        g.count,
        " 项"
      ] })
    ] }),
    g.open ? g.rows.map((r, i) => ProcRow({ r, onJump, k: which + i })) : null
  ] }, k);
}
function StatSec({ s }) {
  if (!s) return null;
  if (s.err) return errSec("stat", s.err);
  return /* @__PURE__ */ jsxs("section", { className: "hg-dyn-sec" + (s.run ? " run" : ""), "data-hg-sec": "stat", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-strow", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-dot" }),
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-stlabel", "data-hg-d-st": true, children: s.state }),
      /* @__PURE__ */ jsx("b", { className: "hg-dyn-dur", "data-hg-d-stt": true, "data-t0": s.t0 || void 0, children: s.tt })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-kv", children: [
      /* @__PURE__ */ jsx("span", { className: "k", children: "模型" }),
      /* @__PURE__ */ jsx("span", { className: "v", "data-hg-d-model": true, title: s.modelTitle, children: s.model })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-kv", children: [
      /* @__PURE__ */ jsx("span", { className: "k", children: "思考" }),
      /* @__PURE__ */ jsx("span", { className: "v", "data-hg-d-think": true, children: s.think })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-kv", children: [
      /* @__PURE__ */ jsx("span", { className: "k", children: "权限" }),
      /* @__PURE__ */ jsx("span", { className: "v", "data-hg-d-perm": true, children: s.perm })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-kv", children: [
      /* @__PURE__ */ jsx("span", { className: "k", children: "目录" }),
      /* @__PURE__ */ jsx("span", { className: "v", "data-hg-d-cwd": true, title: s.cwdTitle, children: s.cwd })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-kv ctx" + (s.ctxWarn ? " warn" : ""), children: [
      /* @__PURE__ */ jsx("span", { className: "k", children: "上下文" }),
      /* @__PURE__ */ jsx("span", { className: "v", "data-hg-d-ctx": true, children: s.ctxText })
    ] })
  ] });
}
function TodosSec({ t, on }) {
  if (!t) return null;
  if (t.err) return errSec("todos", t.err);
  const onJump = () => {
    if (t.rowId) on.jumpRow(t.rowId);
  };
  return /* @__PURE__ */ jsxs("section", { className: "hg-dyn-sec", "data-hg-sec": "todos", hidden: !t.n, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sec-head", children: [
      "进程",
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-pill", "data-hg-d-tdone": true, children: t.n ? t.done + "/" + t.n : "" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-bar", children: /* @__PURE__ */ jsx("i", { "data-hg-d-tbar": true, style: { width: (t.n ? t.pct : 0) + "%" } }) }),
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-todos", "data-hg-d-tlist": true, children: [
      t.prog.map((r, i) => ProcRow({ r, onJump, k: "p" + i })),
      t.pend.count ? ProcGrp({ which: "pend", g: t.pend, on, onJump, k: "pend" }) : null,
      t.doneGrp.count ? ProcGrp({ which: "done", g: t.doneGrp, on, onJump, k: "done" }) : null
    ] })
  ] });
}
function ShellsSec({ list }) {
  if (!list) return null;
  if (list.err) return errSec("shells", list.err);
  return /* @__PURE__ */ jsxs("section", { className: "hg-dyn-sec", "data-hg-sec": "shells", hidden: !list.length, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sec-head", children: [
      "后台命令",
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-pill", "data-hg-d-shn": true, children: list.length })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-shells", "data-hg-d-shlist": true, children: list.map((x, i) => /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sh", title: x.title, children: [
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-adot" }),
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-shd", children: x.text }),
      /* @__PURE__ */ jsx("b", { className: "hg-dyn-el", "data-t0": x.t0 || void 0, children: x.dur })
    ] }, i)) })
  ] });
}
function ActsSec({ list, on }) {
  if (!list) return null;
  if (list.err) return errSec("acts", list.err);
  return /* @__PURE__ */ jsxs("section", { className: "hg-dyn-sec", "data-hg-sec": "acts", hidden: !list.length, children: [
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-sec-head", children: "最近工具" }),
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-acts", "data-hg-d-acts": true, children: list.map((a) => /* @__PURE__ */ jsxs("div", { className: "hg-dyn-act " + a.cls, "data-hg-act": a.rowId || void 0, title: a.title, children: [
      /* @__PURE__ */ jsxs("button", { type: "button", className: "hg-dyn-actb", onClick: () => {
        if (a.rowId) on.jumpRow(a.rowId);
      }, children: [
        /* @__PURE__ */ jsx("span", { className: "hg-dyn-adot" }),
        /* @__PURE__ */ jsx("span", { className: "hg-dyn-at", children: a.name }),
        /* @__PURE__ */ jsx("span", { className: "hg-dyn-desc", children: a.desc })
      ] }),
      a.cp ? /* @__PURE__ */ jsx("button", { type: "button", className: "hg-dyn-actcp", "data-hg-actcp": a.tid, title: "复制命令", onClick: () => on.copy(a.tid), children: "⧉" }) : null,
      /* @__PURE__ */ jsx("b", { className: "hg-dyn-el", "data-t0": a.t0 || void 0, children: a.dur })
    ] }, a.tid)) })
  ] });
}
function TurnsSec({ t }) {
  if (!t) return null;
  if (t.err) return errSec("turns", t.err);
  return /* @__PURE__ */ jsxs("section", { className: "hg-dyn-sec", "data-hg-sec": "turns", hidden: !t.rows.length, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sec-head", children: [
      "回合历史",
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-sub", "data-hg-d-tsum": true, children: t.sum })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-turns", "data-hg-d-tlist": true, children: t.rows.map((r) => /* @__PURE__ */ jsxs("div", { className: r.cls, children: [
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-tk", children: r.ico }),
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-tn", children: r.n }),
      /* @__PURE__ */ jsx("span", { className: "hg-dyn-td", children: r.dur })
    ] }, r.n)) })
  ] });
}
function FilesSec({ list }) {
  if (!list) return null;
  if (list.err) return errSec("files", list.err);
  return /* @__PURE__ */ jsxs("section", { className: "hg-dyn-sec", "data-hg-sec": "files", hidden: !list.length, children: [
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-sec-head", children: "当前文件" }),
    /* @__PURE__ */ jsx("div", { className: "hg-dyn-files", "data-hg-d-flist": true, children: list.map((f) => /* @__PURE__ */ jsx("div", { className: "hg-dyn-file", title: f.title, children: f.name }, f.title)) })
  ] });
}
function guard(z, fn) {
  try {
    return fn();
  } catch (e) {
    console.error("[hg-dyn] 分区渲染异常", z, e);
    return errSec(z, String(e && e.message || e));
  }
}
function DynPage({ store, on, tid }) {
  const rev = useUi(store, "capsuleRev");
  const active = useUi(store, "subActive") === tid;
  const subOpen = useUi(store, "subOpen");
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => {
    if (!active) return null;
    try {
      return on.view(now);
    } catch (e) {
      console.error("[hg-dyn] 视图模型异常", e);
      return { err: String(e && e.message || e), ticking: false };
    }
  }, [on, active, now, rev]);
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
  if (view.err) return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("div", { className: "hg-sub-dir-head", children: "会话动态" }),
    /* @__PURE__ */ jsx("section", { className: "hg-dyn-sec", "data-hg-sec": "stat", children: /* @__PURE__ */ jsxs("div", { className: "hg-dyn-sec-head", children: [
      "[hg-dyn] 分区渲染异常 动态页 ",
      view.err
    ] }) })
  ] });
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("div", { className: "hg-sub-dir-head", children: "会话动态" }),
    guard("stat", () => StatSec({ s: view.stat })),
    guard("todos", () => TodosSec({ t: view.todos, on })),
    guard("shells", () => ShellsSec({ list: view.shells })),
    guard("acts", () => ActsSec({ list: view.acts, on })),
    guard("turns", () => TurnsSec({ t: view.turns })),
    guard("files", () => FilesSec({ list: view.files }))
  ] });
}
export {
  DynPage
};
