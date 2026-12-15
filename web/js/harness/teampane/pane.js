// 转译产物：源是同目录的 pane.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { memo, useCallback, useLayoutEffect, useMemo, useRef } from "react";
import { interval } from "../../core/timers.js";
import { ICO16 } from "../../core/icons.js";
import { _hDrawerName, _UI } from "../base.js";
import { rosterLabel } from "../teamroster.js";
import { useUi, useUiPart, useUiPick } from "../useui.js";
import {
  _archTitle,
  _hms,
  _logSig,
  _stamp,
  _tline,
  cardView,
  ctxClass,
  dayStart,
  eventLine,
  filterTasks,
  fmtClock,
  headText,
  ownerLabel,
  reviewMark,
  taskDetail,
  taskDot,
  TEAM_FILTERS
} from "./model.js";
const SecIco = ({ name }) => /* @__PURE__ */ jsx("span", { className: "hg-team-sec-ico", dangerouslySetInnerHTML: { __html: ICO16[name] || "" } });
const NONE = [], NO_WHO = {}, NO_BOARD = {};
function usePaneClock(clock) {
  useLayoutEffect(() => {
    const ac = new AbortController();
    clock.set({ now: Date.now() });
    interval(() => clock.set({ now: Date.now() }), 1e3, ac.signal);
    return () => ac.abort();
  }, [clock]);
}
function Elapsed({ clock, since }) {
  const now = useUi(clock, "now");
  return /* @__PURE__ */ jsx("span", { className: "hg-team-el", "data-team-el": true, "data-since": since, children: since && now ? fmtClock((now - since) / 1e3) : "" });
}
const Card = memo(function Card2({ clock, who, v, tag, isLead, on }) {
  const ctxCls = ctxClass(v.pct);
  const name = isLead ? who.title || "负责人" : who.name;
  const sid = who.sid || "";
  return /* @__PURE__ */ jsxs("div", { className: "hg-team-card " + v.state + (isLead ? " lead" : ""), "data-sid": sid, children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-team-role", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-team-ico", dangerouslySetInnerHTML: { __html: ICO16.robot } }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-tag", children: tag }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-name", title: name, children: name }),
      !isLead && who.post ? /* @__PURE__ */ jsx("span", { className: "hg-team-seat", title: "编队里的岗位成员：成员名就是岗位名", children: "岗位" }) : null,
      who.model ? /* @__PURE__ */ jsx("span", { className: "hg-team-model", title: "模型：" + who.model, children: who.model }) : null,
      v.state === "running" && !isLead ? /* @__PURE__ */ jsx(
        "button",
        {
          className: "hg-team-stop",
          "data-team-stop": sid,
          "data-team-name": who.name || "",
          title: "中断这个成员",
          onClick: () => on.stop(sid, who.name || ""),
          children: "停止"
        }
      ) : null
    ] }),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-team-hit",
        "data-team-open": sid,
        "aria-label": "切到这个会话",
        title: "切到这个会话",
        onClick: () => on.open(sid)
      }
    ),
    /* @__PURE__ */ jsx("div", { className: "hg-team-title", children: v.title || (isLead ? "负责人会话" : "还没有分到任务") }),
    /* @__PURE__ */ jsxs("div", { className: "hg-team-act" + (v.spin ? "" : " dim"), children: [
      v.spin ? /* @__PURE__ */ jsx("span", { className: "hg-team-spin" }) : null,
      /* @__PURE__ */ jsx("span", { className: "hg-team-acttxt", children: v.act }),
      v.since ? /* @__PURE__ */ jsx(Elapsed, { clock, since: v.since }) : null
    ] }),
    v.ctx ? /* @__PURE__ */ jsxs("div", { className: "hg-team-ctx " + ctxCls, children: [
      /* @__PURE__ */ jsx("span", { className: "hg-team-bar", children: /* @__PURE__ */ jsx("i", { style: { width: v.pct + "%" } }) }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-num", children: v.ctx }),
      ctxCls === "danger" ? /* @__PURE__ */ jsx("span", { className: "hg-team-advice", title: "上下文快满了：可以让负责人给它续一个新会话，或让它先压缩", children: "快满" }) : null
    ] }) : null
  ] });
});
const Tree = memo(function Tree2({ store, clock, view, on }) {
  const scale = useUi(view, "scale");
  const layout = useUi(view, "layout");
  const viewRef = useRef(null), treeRef = useRef(null);
  useLayoutEffect(() => {
    on.mount(viewRef.current, treeRef.current);
    return () => on.unmount();
  }, [on]);
  const lead = useUiPart(store, "data", "lead") || NO_WHO;
  const members = useUiPart(store, "data", "members") || NONE;
  const board = useUiPart(store, "data", "board");
  const tasks = board && board.tasks || NONE;
  const arches = useUiPart(store, "data", "archetypes") || NONE;
  useLayoutEffect(() => {
    on.treeChanged();
  }, [lead, members]);
  const leadWho = useMemo(() => Object.assign({}, lead, { name: "lead" }), [lead]);
  const leadView = useMemo(() => cardView(leadWho, tasks, true, _hDrawerName), [leadWho, tasks]);
  const views = useMemo(() => members.map((m) => cardView(m, tasks, false, _hDrawerName)), [members, tasks]);
  return /* @__PURE__ */ jsxs("div", { className: "hg-team-sec", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-team-sec-head", children: [
      /* @__PURE__ */ jsx(SecIco, { name: "robot" }),
      "成员",
      /* @__PURE__ */ jsx("span", { className: "hg-team-cnt", "data-team-mcount": true, children: members.length ? String(members.length) : "" }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-hint", title: "拖拽平移 · Ctrl+滚轮缩放", children: "拖拽平移 · Ctrl+滚轮缩放" }),
      /* @__PURE__ */ jsxs("span", { className: "hg-team-tools", children: [
        /* @__PURE__ */ jsx("button", { className: "hg-team-tb", "data-team": "zoom-out", title: "缩小", onClick: () => on.zoom(-0.15), children: "−" }),
        /* @__PURE__ */ jsx("span", { className: "hg-team-pct", "data-team-pct": true, children: Math.round(scale * 100) + "%" }),
        /* @__PURE__ */ jsx("button", { className: "hg-team-tb", "data-team": "zoom-in", title: "放大", onClick: () => on.zoom(0.15), children: "+" }),
        /* @__PURE__ */ jsx("button", { className: "hg-team-tb", "data-team": "zoom-reset", title: "复位", onClick: on.zoomReset, children: "⟲" }),
        /* @__PURE__ */ jsx("button", { className: "hg-team-tool", "data-team": "layout", title: "切换布局：树状图 / 平铺", onClick: on.layout, children: /* @__PURE__ */ jsx("span", { "data-team-layout": true, children: layout === "tree" ? "树状图" : "平铺" }) })
      ] })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-team-view", "data-team-view": true, ref: viewRef, children: /* @__PURE__ */ jsx("div", { className: "hg-team-tree" + (layout !== "tree" ? " flat" : ""), "data-team-tree": true, ref: treeRef, children: /* @__PURE__ */ jsx("ul", { className: "hg-team-node", children: /* @__PURE__ */ jsxs("li", { children: [
      /* @__PURE__ */ jsx(Card, { clock, who: leadWho, v: leadView, tag: "负责人", isLead: true, on }),
      members.length ? /* @__PURE__ */ jsx("ul", { className: "hg-team-kids", children: members.map((m, i) => /* @__PURE__ */ jsx("li", { children: /* @__PURE__ */ jsx(Card, { clock, who: m, v: views[i], tag: _archTitle(arches, m.archetype), on }) }, m.sid || m.name)) }) : null
    ] }) }) }) })
  ] });
});
const TaskRow = memo(function TaskRow2({ t, all, open, onToggle }) {
  const mark = reviewMark(t);
  const rows = taskDetail(t, all).map((r, i) => /* @__PURE__ */ jsxs("div", { className: "hg-team-kv" + (r.k === "结论" ? " result" : ""), children: [
    /* @__PURE__ */ jsxs("span", { className: "k", children: [
      r.k,
      r.by ? " · " + (r.by === "lead" ? "负责人" : r.by) : "",
      r.at ? " · " + _hms(r.at) : ""
    ] }),
    /* @__PURE__ */ jsx("span", { className: "v", children: r.v })
  ] }, i));
  return /* @__PURE__ */ jsxs("div", { className: "hg-team-task" + (open ? " open" : "") + (t.archetype === "reviewer" ? " review" : ""), "data-tid": t.id, children: [
    /* @__PURE__ */ jsxs("button", { className: "hg-team-trow", "data-team-ttgl": t.id, onClick: () => onToggle(t.id), children: [
      /* @__PURE__ */ jsx("span", { className: "hg-team-tdot " + taskDot(t) }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-tid", children: String(t.id).replace(/^task-/, "#") }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-tsubj", children: t.subject }),
      mark.text ? /* @__PURE__ */ jsx("span", { className: "hg-team-mark " + mark.cls, children: mark.text }) : null,
      /* @__PURE__ */ jsx("span", { className: "hg-team-owner" + (t.owner ? "" : " none"), children: ownerLabel(t) }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-chev", children: "▾" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-team-tdetail", children: [
      rows,
      /* @__PURE__ */ jsxs("div", { className: "hg-team-kv", children: [
        /* @__PURE__ */ jsx("span", { className: "k", children: "时间" }),
        /* @__PURE__ */ jsx("span", { className: "v", children: _tline(t) })
      ] })
    ] })
  ] });
});
const Board = memo(function Board2({ store }) {
  const board = useUiPart(store, "data", "board") || NO_BOARD;
  const flt = useUi(store, "flt");
  const open = useUi(store, "open");
  const all = board.tasks || NONE;
  const rows = useMemo(() => filterTasks(all, flt), [all, flt]);
  const unrev = board.summary && board.summary.unreviewed || 0;
  const counts = useMemo(() => TEAM_FILTERS.map(([k]) => k === "all" ? all.length : filterTasks(all, k).length), [all]);
  const toggle = useCallback((id) => store.set((s) => {
    const next = Object.assign({}, s.open);
    if (next[id]) delete next[id];
    else next[id] = true;
    return { open: next };
  }), [store]);
  return /* @__PURE__ */ jsxs("div", { className: "hg-team-sec", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-team-sec-head", children: [
      /* @__PURE__ */ jsx(SecIco, { name: "clipboard" }),
      "共享任务板",
      /* @__PURE__ */ jsx("span", { className: "hg-team-cnt", "data-team-tcount": true, children: all.length ? String(all.length) : "" }),
      /* @__PURE__ */ jsx(
        "span",
        {
          className: "hg-team-unrev" + (unrev > 0 ? " has" : ""),
          "data-team-unrev": true,
          title: unrev ? "这些任务已经完成，但还没有审核任务审过它们（或审核没做完）" : "",
          children: unrev ? unrev + " 个任务未审核" : ""
        }
      ),
      /* @__PURE__ */ jsx("span", { className: "hg-team-sp" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-team-filters", "data-team-filters": true, children: TEAM_FILTERS.map(([k, label], i) => {
      const n = counts[i];
      return /* @__PURE__ */ jsxs(
        "button",
        {
          className: "hg-team-chip" + (k === flt ? " on" : ""),
          "data-team-flt": k,
          onClick: () => store.set({ flt: k }),
          children: [
            label,
            /* @__PURE__ */ jsx("span", { className: "hg-team-chipn", children: n })
          ]
        },
        k
      );
    }) }),
    /* @__PURE__ */ jsx("div", { className: "hg-team-tasks", "data-team-tasks": true, children: !all.length ? /* @__PURE__ */ jsx("div", { className: "hg-team-empty", children: "还没有任务。让负责人在对话里拆任务、派成员；负责人与成员对任务板的每次改动都会出现在这里。" }) : !rows.length ? /* @__PURE__ */ jsx("div", { className: "hg-team-empty", children: "这个筛选下没有任务" }) : rows.map((t) => /* @__PURE__ */ jsx(TaskRow, { t, all, open: !!open[t.id], onToggle: toggle }, t.id)) })
  ] });
});
const Jobs = memo(function Jobs2({ store, clock }) {
  const list = useUiPart(store, "data", "bg_shells") || NONE;
  return /* @__PURE__ */ jsxs("div", { className: "hg-team-sec", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-team-sec-head", children: [
      /* @__PURE__ */ jsx(SecIco, { name: "terminal" }),
      "后台任务",
      /* @__PURE__ */ jsx("span", { className: "hg-team-cnt", "data-team-jcount": true, children: list.length ? String(list.length) : "" }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-sp" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-team-jobs", "data-team-jobs": true, children: !list.length ? /* @__PURE__ */ jsx("div", { className: "hg-team-empty", children: "没有在跑的后台命令" }) : list.map((x, i) => {
      const d = String(x.desc || "").replace(/\s+/g, " ").trim();
      const c = String(x.cmd || "").replace(/\s+/g, " ").trim();
      const t0 = +(x.t0 || 0) || 0;
      return /* @__PURE__ */ jsxs("div", { className: "hg-team-job", title: c, children: [
        /* @__PURE__ */ jsx("span", { className: "hg-team-jobwho", children: x.member || "负责人" }),
        /* @__PURE__ */ jsx("span", { className: "hg-team-jobtxt", children: d || c || "（无描述）" }),
        t0 ? /* @__PURE__ */ jsx(Elapsed, { clock, since: t0 }) : null,
        /* @__PURE__ */ jsx("span", { className: "hg-team-jobst", children: "运行中" })
      ] }, (x.member || "") + "#" + i);
    }) })
  ] });
});
const Activity = memo(function Activity2({ store, clock }) {
  const board = useUiPart(store, "data", "board") || NO_BOARD;
  const today = useUiPick(clock, (s) => dayStart(s.now));
  const evs = board.events || NONE;
  const lines = useMemo(
    () => evs.slice(-30).reverse().map((e) => ({ at: _stamp(e.at, today), text: eventLine(e) })),
    [evs, _logSig(board.seq, today)]
  );
  return /* @__PURE__ */ jsxs("div", { className: "hg-team-sec", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-team-sec-head", children: [
      /* @__PURE__ */ jsx(SecIco, { name: "clock" }),
      "最近动态",
      /* @__PURE__ */ jsx("span", { className: "hg-team-sp" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-team-log", "data-team-log": true, children: !evs.length ? /* @__PURE__ */ jsx("div", { className: "hg-team-empty", children: "还没有动态" }) : lines.map((x, i) => /* @__PURE__ */ jsxs("div", { className: "hg-team-ev", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-team-evat", children: x.at }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-evtxt", children: x.text })
    ] }, String(evs.length - i) + ":" + x.at)) })
  ] });
});
function TeamPane({ store, clock, view, on }) {
  const lead = useUiPart(store, "data", "lead");
  const members = useUiPart(store, "data", "members") || NONE;
  const limits = useUiPart(store, "data", "limits");
  const posts = useUiPart(store, "data", "posts");
  const has = useUiPick(store, (s) => !!s.data);
  const errAt = useUi(store, "errAt");
  const errText = useUi(store, "errText");
  const btn = useUi(_UI, "teamBtn");
  usePaneClock(clock);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-team-head", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-team-lead", "data-team-lead": true, children: lead ? "负责人「" + (lead.title || "新会话") + "」" : "" }),
      /* @__PURE__ */ jsx("span", { className: "hg-team-live" + (!has && errAt ? " err" : ""), "data-team-live": true, children: has ? headText(members, limits) : errAt ? "读不到任务板：" + (errText || "后端没响应") : "读取中…" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "hg-team-switch",
          "data-team-roster": true,
          title: "编队：团队有哪些岗位、各用什么方案与模型",
          onClick: on.roster,
          children: rosterLabel(has ? posts : null)
        }
      ),
      btn ? /* @__PURE__ */ jsx("button", { className: "hg-team-switch", "data-team-switch": true, title: btn.tip, onClick: on.switch, children: "团队：" + (btn.off ? "关" : "开") }) : null
    ] }),
    /* @__PURE__ */ jsx(Tree, { store, clock, view, on }),
    /* @__PURE__ */ jsx(Board, { store }),
    /* @__PURE__ */ jsx(Jobs, { store, clock }),
    /* @__PURE__ */ jsx(Activity, { store, clock })
  ] });
}
export {
  TeamPane
};
