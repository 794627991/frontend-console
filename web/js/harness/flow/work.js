// 转译产物：源是同目录的 work.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { memo, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { raf } from "../../core/raf.js";
import { timeout } from "../../core/timers.js";
import { _hCfg, _hToolIcon } from "../base.js";
import { diffHtmlFor } from "./diff.js";
import { HEAVY_CHARS, icoSvg } from "./kit.js";
import { askAnswers, isAskTool, quietKey, quietSummary, segLive, summaryIcon, toolBrief, workSummary } from "./toolmeta.js";
import { durationText, rowElapsedMs, sameLineGrew, thinkDuration, thinkLine, thinkWord, toolStatusText } from "./text.js";
import { FlowCtx, Icon, MarkRow, STILL, useNow, usePress, useSource } from "./bits.js";
import { segOpen, toolOpen } from "./viewmem.js";
const ROLL_MS = 300;
const STICK_PX = 24;
const OUT_MAX = 8e3;
const clip = (s, n) => {
  const t = String(s || "");
  return t.length > n ? t.slice(0, n) + "…" : t;
};
const txt = (v) => String(v || "");
const runningRow = (row) => row.status === "running" || row.status === "streaming_input";
function ThinkSummary({ line, signal, still }) {
  const ref = useRef(null);
  const [roll, setRoll] = useState(null);
  const last = useRef({ line: "", at: -Infinity });
  useEffect(() => {
    if (line === last.current.line) return void 0;
    const prev = last.current;
    const at = performance.now();
    last.current = { line, at };
    const animated = prev.line !== "" && !still && at - prev.at >= ROLL_MS && !sameLineGrew(prev.line, line);
    setRoll(animated ? { old: prev.line, enter: false } : null);
    if (!animated) return void 0;
    const id = timeout(() => setRoll(null), ROLL_MS + 50, signal);
    return () => clearTimeout(id);
  }, [line]);
  useLayoutEffect(() => {
    if (!roll) return;
    raf(() => setRoll((r) => r ? { old: r.old, enter: true } : r), signal);
  }, [roll && roll.old]);
  useLayoutEffect(() => {
    const view = ref.current;
    if (!view) return;
    raf(() => {
      if (!view.isConnected) return;
      view.scrollLeft = view.scrollWidth;
      view.classList.toggle("over", view.scrollWidth > view.clientWidth + 1);
    }, signal);
  }, [line, roll]);
  if (!line) return null;
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    roll ? /* @__PURE__ */ jsx("span", { className: "fl-thsum out", children: roll.old }) : null,
    /* @__PURE__ */ jsx("span", { className: roll ? roll.enter ? "fl-thsum in" : "fl-thsum in0" : "fl-thsum", children: line })
  ] });
}
const ThinkRow = memo(function ThinkRow2({ item, unit }) {
  const { vm, model, signal, still } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const open = vm.mem.think.has(item.row.rowId);
  const on = item.streaming === true && !!(unit && unit.running);
  useSource(on ? model.live : STILL);
  const line = on && !open ? thinkLine(item.row.text) : "";
  return /* @__PURE__ */ jsxs("div", { className: open ? "fl-think open" : "fl-think", "data-row": item.key, children: [
    /* @__PURE__ */ jsxs(
      "button",
      {
        type: "button",
        className: "fl-thead",
        "data-fl-think": item.key,
        onClick: (e) => {
          press(e);
          vm.flip("think", item.row.rowId);
        },
        children: [
          /* @__PURE__ */ jsx(Icon, { n: "brain" }),
          /* @__PURE__ */ jsx("span", { className: on ? "fl-thword fl-flow" : "fl-thword", children: thinkWord(on) }),
          /* @__PURE__ */ jsx("span", { className: "fl-thdur", hidden: on, children: on ? "" : thinkDuration(item.ms) }),
          line ? /* @__PURE__ */ jsx("span", { className: "fl-thview", children: /* @__PURE__ */ jsx(ThinkSummary, { line, signal, still }) }) : null,
          /* @__PURE__ */ jsx(Icon, { n: "chevD" })
        ]
      }
    ),
    /* @__PURE__ */ jsx(ThinkBody, { open, text: txt(item.row.text) })
  ] });
});
function ThinkBody({ open, text }) {
  const ref = useRef(null);
  const stick = useRef(true);
  const atBottom = () => {
    const el = ref.current;
    return el.scrollHeight - el.scrollTop - el.clientHeight < STICK_PX;
  };
  useLayoutEffect(() => {
    const el = ref.current;
    if (el.hidden) return;
    if (stick.current) el.scrollTop = el.scrollHeight;
    stick.current = atBottom();
  });
  return /* @__PURE__ */ jsx(
    "div",
    {
      className: "fl-thbody",
      ref,
      hidden: !open,
      onScroll: () => {
        stick.current = atBottom();
      },
      children: open ? text : null
    }
  );
}
function headState(seg, unit) {
  const live = unit.running ? segLive(seg) : null;
  if (live && live.kind === "think") {
    return { kind: "think", icon: icoSvg("brain"), word: thinkWord(true), flow: true, line: thinkLine(live.item.row.text) };
  }
  if (live) {
    const b = toolBrief(live.item.row);
    return {
      kind: "tool",
      icon: _hToolIcon(live.item.row.tool),
      word: b.word,
      flow: false,
      text: b.text || "",
      title: b.title || "",
      plain: !!b.plain
    };
  }
  return { kind: "sum", icon: icoSvg(summaryIcon(seg)), word: workSummary(seg, unit), flow: false };
}
function segChars(seg) {
  let n = 0;
  for (const r of seg.rows) n += (r.text || "").length + (r.output || "").length + (r.summary || "").length;
  return n;
}
const WorkSeg = memo(function WorkSeg2({ seg, unit }) {
  const { vm, model, signal, still } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const open = segOpen(vm.mem, seg);
  useSource(!open && seg.items.some((it) => it.type === "think" && it.streaming) ? model.live : STILL);
  const h = headState(seg, unit);
  return /* @__PURE__ */ jsxs("div", { className: "fl-seg" + (open ? "" : " closed") + (segChars(seg) > HEAVY_CHARS ? " heavy" : ""), "data-seg": seg.key, children: [
    /* @__PURE__ */ jsxs("button", { type: "button", className: "fl-seghead", "data-fl-seg": seg.key, onClick: (e) => {
      press(e);
      vm.toggle("open", seg.key);
    }, children: [
      /* @__PURE__ */ jsx("i", { dangerouslySetInnerHTML: { __html: h.icon } }),
      /* @__PURE__ */ jsx("span", { className: h.flow ? "fl-segword fl-flow" : "fl-segword", children: h.word }),
      h.kind === "think" ? /* @__PURE__ */ jsx("span", { className: "fl-segdetail fl-thview", hidden: !h.line, children: h.line ? /* @__PURE__ */ jsx(ThinkSummary, { line: h.line, signal, still }) : null }) : h.kind === "tool" ? (
        // 写的是命令、路径用等宽小字；模型给这条命令写过描述时写的是描述——普通文字的样式（同工具行）
        /* @__PURE__ */ jsx("span", { className: "fl-segdetail " + (h.plain ? "fl-ttitle" : "fl-ttext"), hidden: !h.text, title: h.title || void 0, children: h.text })
      ) : /* @__PURE__ */ jsx("span", { className: "fl-segdetail", hidden: true }),
      /* @__PURE__ */ jsx(Icon, { n: "chevD" })
    ] }),
    /* @__PURE__ */ jsx(SegBody, { open, seg, unit })
  ] });
});
function SegBody({ open, seg, unit }) {
  const ever = useRef(open);
  if (open) ever.current = true;
  return /* @__PURE__ */ jsx("div", { className: "fl-segbody", children: /* @__PURE__ */ jsx("div", { className: "fl-segin", children: ever.current ? seg.items.map((it) => /* @__PURE__ */ jsx(WorkItem, { it, unit }, it.key)) : null }) });
}
function WorkItem({ it, unit }) {
  if (it.type === "think") return /* @__PURE__ */ jsx(ThinkRow, { item: it, unit });
  if (it.type === "group") return /* @__PURE__ */ jsx(GroupRow, { item: it, unit });
  if (it.type === "tool") return /* @__PURE__ */ jsx(ToolRow, { item: it, unit });
  if (it.type === "mark") return /* @__PURE__ */ jsx(MarkRow, { row: it.row });
  return null;
}
const GroupRow = memo(function GroupRow2({ item, unit }) {
  const { vm } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const open = vm.mem.groups.has(item.key);
  const running = item.rows.some((x) => runningRow(x.row));
  const uniq = [];
  const seen = /* @__PURE__ */ new Set();
  for (const x of item.rows) {
    const k = quietKey(x.row.tool, x.row.input);
    if (!seen.has(k)) {
      seen.add(k);
      uniq.push(x);
    }
  }
  return /* @__PURE__ */ jsxs("div", { className: "fl-qgroup", "data-row": item.key, children: [
    /* @__PURE__ */ jsxs("button", { type: "button", className: "fl-trow", "data-fl-group": item.key, onClick: (e) => {
      press(e);
      vm.flip("groups", item.key);
    }, children: [
      /* @__PURE__ */ jsx(Icon, { n: "search" }),
      /* @__PURE__ */ jsx("span", { className: "fl-tname", children: "查阅" }),
      /* @__PURE__ */ jsx("span", { className: "fl-ttext", children: quietSummary(item.rows) }),
      running ? /* @__PURE__ */ jsx("span", { className: "fl-tstate fl-flow", children: "执行中" }) : null,
      /* @__PURE__ */ jsx(Icon, { n: "chevD" })
    ] }),
    open ? /* @__PURE__ */ jsx("div", { className: "fl-qbody", children: uniq.map((x) => /* @__PURE__ */ jsx(ToolRow, { item: x, unit }, x.key)) }) : null
  ] });
});
const ToolRow = memo(function ToolRow2({ item, unit }) {
  const { vm, model, signal } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const row = item.row;
  const name = row.tool || "";
  const cfg = _hCfg(name);
  const running = runningRow(row);
  const fail = row.status === "error";
  const now = useNow(running, signal);
  useSource(running ? model.live : STILL);
  const open = toolOpen(vm.mem, row.rowId);
  const b = toolBrief(row);
  const state = toolStatusText(row, item.sub) + (running ? " · " + durationText(rowElapsedMs(row, now)) : "");
  return /* @__PURE__ */ jsxs("div", { className: "fl-tool" + (running ? " run" : "") + (fail ? " fail" : ""), "data-row": item.key, children: [
    /* @__PURE__ */ jsxs("button", { type: "button", className: "fl-trow", "data-fl-tool": item.key, onClick: (e) => {
      press(e);
      vm.toggle("tools", row.rowId);
    }, children: [
      /* @__PURE__ */ jsx("i", { dangerouslySetInnerHTML: { __html: _hToolIcon(name) } }),
      /* @__PURE__ */ jsx("span", { className: running ? "fl-tname fl-flow" : "fl-tname", children: b.word }),
      b.source ? /* @__PURE__ */ jsx("span", { className: "fl-tsrc", children: b.source }) : null,
      b.text ? (
        // 路径、命令用等宽小字；提问的「N 个问题」与 MCP 工具的标题是普通文字，与类别词同字号同字体
        // （照 ZCode），标题太长省略
        /* @__PURE__ */ jsx("span", { className: b.plain ? b.clip ? "fl-ttitle" : "fl-tsub" : "fl-ttext", title: b.title || void 0, children: b.text })
      ) : null,
      b.stat && (b.stat.add || b.stat.del) ? /* @__PURE__ */ jsxs("span", { className: "fl-stat", children: [
        /* @__PURE__ */ jsxs("i", { className: "add", children: [
          "+",
          b.stat.add
        ] }),
        /* @__PURE__ */ jsxs("i", { className: "del", children: [
          "-",
          b.stat.del
        ] })
      ] }) : null,
      state ? (
        // 行尾的状态词贴着前面的内容（不甩到最右），只写还在跑的和出了事的
        /* @__PURE__ */ jsx("span", { className: "fl-tstate", title: fail ? clip(row.output, 400) : void 0, children: state })
      ) : null
    ] }),
    open ? /* @__PURE__ */ jsx("div", { className: cfg.kind === "diff" ? "fl-tbody diff" : "fl-tbody", children: /* @__PURE__ */ jsx(ToolDetail, { row, cfg }) }) : null
  ] });
});
function ToolDetail({ row, cfg }) {
  const inp = row.input || {};
  const out = txt(row.output);
  const outCls = "fl-tout" + (row.status === "error" ? " err" : "");
  if (isAskTool(row.tool || "")) return /* @__PURE__ */ jsx(AskDetail, { row });
  if (cfg.kind === "bash") {
    return /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx("pre", { className: "fl-tout", children: txt(cfg.get(inp)) }),
      out ? /* @__PURE__ */ jsx("pre", { className: outCls, children: clip(out, OUT_MAX) }) : null
    ] });
  }
  if (cfg.kind === "diff") return /* @__PURE__ */ jsx("div", { className: "h-diff", dangerouslySetInnerHTML: { __html: diffHtmlFor(row) } });
  const v = cfg.get ? cfg.get(inp) : "";
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    v && typeof v === "object" ? /* @__PURE__ */ jsx("pre", { className: "fl-tin", children: JSON.stringify(v, null, 2) }) : null,
    v && typeof v !== "object" ? /* @__PURE__ */ jsx("pre", { className: "fl-tin", children: String(v) }) : null,
    out ? /* @__PURE__ */ jsx("pre", { className: outCls, children: clip(out, OUT_MAX) }) : null
  ] });
}
function AskDetail({ row }) {
  const a = askAnswers(row);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    a.list.map((x, i) => /* @__PURE__ */ jsxs("div", { className: "fl-ask-q", children: [
      /* @__PURE__ */ jsx("p", { className: "fl-ask-qtext", children: txt(x.q) }),
      /* @__PURE__ */ jsx("p", { className: "fl-ask-ans", children: x.a ? txt(x.a) : "未提供回答" })
    ] }, i)),
    a.raw ? /* @__PURE__ */ jsx("pre", { className: "fl-tout", children: clip(a.raw, OUT_MAX) }) : null
  ] });
}
export {
  GroupRow,
  ThinkRow,
  ThinkSummary,
  ToolRow,
  WorkItem,
  WorkSeg
};
