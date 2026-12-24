// 转译产物：源是同目录的 items.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { memo, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { timeout } from "../../core/timers.js";
import { ICO16 } from "../../core/icons.js";
import { _hgModelName } from "../base.js";
import { _codeLazyEnhance, attChipsHtml, codeBlockEnhance, copyText, mdBlockStarts, renderMd } from "../ask-md.js";
import { directCard, replyCard } from "./teamcard.js";
import { srcText } from "./model.js";
import { faceColor, FACE_HTML, paintFace, faceStop } from "./face.js";
import { agentBrief, agentDisplayName, agentKey, agentStateWord, agentStatus, agentText, todoBrief } from "./toolmeta.js";
import { durationText, elapsedMs, oneLine, placeholderText, timeLabel, toMs } from "./text.js";
import { FlowCtx, Html, Icon, MarkRow, STILL, useNow, usePress, useSource } from "./bits.js";
import { createStreamMd } from "./mdstream.js";
import { histFoldable, histOpen } from "./viewmem.js";
import { PreviewCards } from "./cards.js";
const FOLD_CHARS = 300;
const REWIND_ANCHOR = 60;
const txt = (v) => String(v || "");
const STILL_EMPTY = Object.freeze({ get: () => "", subscribe: () => () => {
} });
function copyHere(btn, text, signal) {
  copyText(text.trim()).then((ok) => {
    if (!ok) return;
    btn.textContent = "✓";
    timeout(() => {
      btn.innerHTML = ICO16.clipboard;
    }, 900, signal);
  });
}
const UserBubble = memo(function UserBubble2({ row }) {
  const { vm, sub, hooks } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const text = txt(row.text);
  const imgs = Array.isArray(row.images) ? row.images : [];
  const files = Array.isArray(row.files) ? row.files : [];
  const long = text.trim().length > FOLD_CHARS;
  const open = vm.mem.fold.has(row.rowId);
  const atts = imgs.length || files.length;
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: long ? open ? "fl-row fl-user longfold open" : "fl-row fl-user longfold" : text.trim() || !atts ? "fl-row fl-user" : "fl-row fl-user no-bubble",
      "data-row": "r" + row.rowId,
      "data-turn-hi": String(row.rowId),
      "data-rtext": text,
      onContextMenu: (e) => call(hooks, "quoteMenu", e),
      children: [
        atts ? /* @__PURE__ */ jsx(
          Html,
          {
            as: "div",
            className: "fl-atts",
            html: attChipsHtml(imgs, files),
            onClick: (e) => {
              const img = e.target.closest && e.target.closest("[data-img]");
              if (img) call(hooks, "openImg", img.dataset.img);
            }
          }
        ) : null,
        text.trim() ? /* @__PURE__ */ jsx("div", { className: "fl-bubble", children: text }) : null,
        long ? /* @__PURE__ */ jsx("button", { type: "button", className: "fl-fold", "data-fl-fold": "1", onClick: (e) => {
          press(e);
          vm.flip("fold", row.rowId);
        }, children: open ? "收起 ▴" : "展开全文 ▾" }) : null,
        sub ? null : /* @__PURE__ */ jsxs("div", { className: "fl-acts", children: [
          /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              title: "复制",
              dangerouslySetInnerHTML: { __html: ICO16.clipboard },
              onClick: (e) => call(hooks, "msgCopy", e.currentTarget, text)
            }
          ),
          /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              title: "重新发送",
              dangerouslySetInnerHTML: { __html: ICO16.refresh },
              onClick: () => call(hooks, "msgResend", row)
            }
          ),
          /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              title: "编辑后重发",
              dangerouslySetInnerHTML: { __html: ICO16.pencil },
              onClick: () => call(hooks, "msgEdit", row)
            }
          )
        ] })
      ]
    }
  );
});
function mdClick(hooks) {
  return (e) => {
    const doc = e.target.closest && e.target.closest("[data-doc-open]");
    if (doc) {
      e.preventDefault();
      e.stopPropagation();
      call(hooks, "openDocLink", doc);
      return;
    }
    const cp = e.target.closest && e.target.closest(".hg-code-copy");
    if (cp) {
      e.stopPropagation();
      const box = cp.closest(".hg-code");
      const code = box && box.querySelector("pre > code");
      if (code) call(hooks, "copyCode", cp, code.textContent.replace(/\n$/, ""));
    }
  };
}
const Markdown = memo(function Markdown2({ text, eager }) {
  const { hooks } = useContext(FlowCtx);
  const ref = useRef(null);
  const html = useMemo(() => renderMd(text), [text]);
  useLayoutEffect(() => {
    if (eager && ref.current) codeBlockEnhance(ref.current);
  }, [html, eager]);
  useEffect(() => {
    if (!eager && ref.current) _codeLazyEnhance(ref.current);
  }, [html, eager]);
  return /* @__PURE__ */ jsx("div", { className: "fl-md", ref, onClick: mdClick(hooks), dangerouslySetInnerHTML: { __html: html } });
});
const LiveBlock = memo(function LiveBlock2({ html }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    if (ref.current) codeBlockEnhance(ref.current, true);
  });
  return html ? /* @__PURE__ */ jsx("div", { className: "fl-md-part", ref, dangerouslySetInnerHTML: { __html: html } }) : null;
});
const MarkdownLive = memo(function MarkdownLive2({ text }) {
  const { hooks } = useContext(FlowCtx);
  const [step] = useState(() => createStreamMd(mdBlockStarts, renderMd));
  const { done, live } = step(text);
  const doneRef = useRef(null);
  useLayoutEffect(() => {
    if (doneRef.current) codeBlockEnhance(doneRef.current);
  });
  return (
    // 稳定下来的块装在自己那个容器里、只往里加：还在长的那一个排在它后面、位置才是固定的，每拍换内容的只是它
    /* @__PURE__ */ jsxs("div", { className: "fl-md fl-md-stream", onClick: mdClick(hooks), children: [
      /* @__PURE__ */ jsx("div", { className: "fl-md-done", ref: doneRef, children: done.map((b) => /* @__PURE__ */ jsx(Html, { as: "div", className: "fl-md-part", html: b.html }, b.key)) }),
      /* @__PURE__ */ jsx(LiveBlock, { html: live })
    ] })
  );
});
const TextRow = memo(function TextRow2({ item, unit, isLast }) {
  const { vm, model, sub, signal, hooks } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const dayAt = useSource(model.dayAt);
  const row = item.row;
  const streaming = item.streaming === true && !!unit.running;
  const [wasLive] = useState(streaming);
  useSource(streaming ? model.live : STILL);
  const done = isLast && !unit.running;
  const foldable = histFoldable(unit, sub);
  const shown = histOpen(vm.mem, unit, sub);
  const name = _hgModelName(txt(row.model)).split("[")[0];
  const units = model && typeof model.get === "function" ? (model.get() || {}).units || [] : null;
  let lastTurn = null;
  if (units) for (let i = units.length - 1; i >= 0; i--) {
    if (!units[i].loose) {
      lastTurn = units[i];
      break;
    }
  }
  const rewind = done && !sub && !(lastTurn && lastTurn.key === unit.key);
  const rwa = txt(row.text).trim().slice(0, REWIND_ANCHOR);
  const onCopy = sub ? (e) => copyHere(e.currentTarget, txt(row.text), signal) : (e) => {
    const host = e.currentTarget.closest(".fl-text");
    const md = host && host.querySelector(".fl-md");
    const t = (md && md.textContent || txt(row.text)).trim();
    if (t) call(hooks, "msgCopy", e.currentTarget, t);
  };
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: rewind ? "fl-row fl-text can-rewind" : "fl-row fl-text",
      "data-row": "r" + row.rowId,
      onContextMenu: (e) => call(hooks, "quoteMenu", e),
      children: [
        streaming ? /* @__PURE__ */ jsx(MarkdownLive, { text: txt(row.text) }) : /* @__PURE__ */ jsx(Markdown, { text: txt(row.text), eager: wasLive }),
        item.cards ? /* @__PURE__ */ jsx(PreviewCards, { unit }) : null,
        done ? /* @__PURE__ */ jsxs("div", { className: "fl-acts", children: [
          /* @__PURE__ */ jsx(
            "button",
            {
              className: "h-acopy",
              type: "button",
              title: "复制",
              dangerouslySetInnerHTML: { __html: ICO16.clipboard },
              onClick: onCopy
            }
          ),
          rewind ? /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              "data-hg-rewind": "",
              title: "回滚到这里",
              onClick: (e) => call(hooks, "msgRewind", e.currentTarget, rwa, (row.at || 0) + (Number(row.durMs) || 0)),
              dangerouslySetInnerHTML: { __html: ICO16.restore }
            }
          ) : null,
          foldable ? (
            // 与「已工作」那颗头是同一件事：摊开着就收起，收着就展开。收不起来的回合（出了事、没有结论）
            // 过程本来就摊着，没有这颗按钮
            /* @__PURE__ */ jsx(
              "button",
              {
                type: "button",
                className: "wide",
                "data-fl-collapse": "1",
                title: (shown ? "收起过程" : "展开过程") + "本回合的过程",
                onClick: (e) => {
                  press(e);
                  vm.toggle("hist", unit.key);
                },
                children: shown ? "收起过程" : "展开过程"
              }
            )
          ) : null,
          name ? /* @__PURE__ */ jsx("span", { className: "fl-model", children: name }) : null,
          /* @__PURE__ */ jsx("time", { children: timeLabel(toMs(row.at), dayAt) })
        ] }) : null
      ]
    }
  );
});
const FACE_HTML_OBJ = { __html: FACE_HTML };
function Face({ name, status }) {
  const { signal, still } = useContext(FlowCtx);
  const ref = useRef(null);
  const ctx = useMemo(() => ({ signal, still }), [signal, still]);
  useEffect(() => {
    paintFace(ref.current, name, status, ctx);
  }, [name, status, ctx]);
  useEffect(() => {
    const el = ref.current;
    return () => faceStop(el);
  }, []);
  return /* @__PURE__ */ jsx("span", { className: "fl-facebox", ref, dangerouslySetInnerHTML: FACE_HTML_OBJ });
}
const AgentRow = memo(function AgentRow2({ item }) {
  const { vm, agents, hooks } = useContext(FlowCtx);
  useSource(vm.version);
  const b = agentBrief(item);
  const aid = agentKey(item.row, item.sub);
  const src = useMemo(() => agents.of(aid), [agents, aid]);
  const end = useMemo(() => agents.state(aid), [agents, aid]);
  const settled = useSource(end);
  const st = agentStatus(item, settled);
  const latest = useSource(st === "running" ? src : STILL_EMPTY);
  const line = agentText(item, st === "running" ? latest : "", settled);
  return /* @__PURE__ */ jsx("div", { className: "fl-agent" + (st === "running" ? " run" : "") + (st === "failed" ? " fail" : ""), "data-row": item.key, children: /* @__PURE__ */ jsxs("button", { type: "button", className: "fl-arow", "data-fl-agent": aid, onClick: () => call(hooks, "openAgent", aid), children: [
    /* @__PURE__ */ jsx(Face, { name: b.name, status: st }),
    /* @__PURE__ */ jsx("span", { className: "fl-aname", style: { color: faceColor(b.name) }, children: agentDisplayName(b.name) }),
    /* @__PURE__ */ jsx("span", { className: "fl-atext", "data-fl-alive": st === "running" ? aid : void 0, title: line, children: line }),
    /* @__PURE__ */ jsx("span", { className: "fl-tstate", title: st === "failed" ? oneLine(txt(item.sub && item.sub.summary) || txt(item.row.output), 400) : void 0, children: agentStateWord(st) })
  ] }) });
});
const TodoRow = memo(function TodoRow2({ item }) {
  const { vm } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const b = todoBrief(item.row);
  const open = vm.mem.todo.has(item.key);
  const failed = item.row.status === "error";
  return /* @__PURE__ */ jsxs("div", { className: "fl-tool fl-todoitem" + (open ? " open" : "") + (failed ? " fail" : ""), "data-row": item.key, children: [
    /* @__PURE__ */ jsxs("button", { type: "button", className: "fl-trow", "data-fl-todo": item.key, onClick: (e) => {
      press(e);
      vm.flip("todo", item.key);
    }, children: [
      /* @__PURE__ */ jsx(Icon, { n: "todo" }),
      /* @__PURE__ */ jsx("span", { className: "fl-tname", children: "待办" }),
      /* @__PURE__ */ jsx("span", { className: "fl-ttext fl-todocur", title: b.current || void 0, children: b.current || "待办" }),
      /* @__PURE__ */ jsx("span", { className: "fl-stat fl-todocount", children: b.total ? b.done + "/" + b.total : "" }),
      /* @__PURE__ */ jsx(Icon, { n: "chevD" })
    ] }),
    open && !failed && b.plan.length ? /* @__PURE__ */ jsx("div", { className: "fl-tbody", children: /* @__PURE__ */ jsx("div", { className: "fl-todo", children: b.plan.map((p, i) => (
      // 进行中的那项用 activeForm（「正在做某事」的说法），其余用 content
      /* @__PURE__ */ jsxs("div", { className: "fl-todo-row " + p.status, children: [
        /* @__PURE__ */ jsx("span", { className: "fl-todo-ico", dangerouslySetInnerHTML: { __html: todoMark(p.status) } }),
        /* @__PURE__ */ jsx("span", { className: "fl-todo-txt", children: txt(p.status === "in_progress" && p.active ? p.active : p.text) })
      ] }, i)
    )) }) }) : null
  ] });
});
function todoMark(status) {
  return status === "completed" ? ICO16.checkCircle : status === "in_progress" ? ICO16.arrowRight : ICO16.dotOff;
}
const SourceHead = memo(function SourceHead2({ unit }) {
  return /* @__PURE__ */ jsx("div", { className: "fl-src", "data-row": "src", children: /* @__PURE__ */ jsx("span", { children: srcText(unit) }) });
});
function LiveRow({ unit }) {
  const { signal } = useContext(FlowCtx);
  const now = useNow(true, signal);
  const ms = elapsedMs(unit, now);
  const fresh = !unit.said;
  return /* @__PURE__ */ jsxs("div", { className: "fl-live", children: [
    /* @__PURE__ */ jsxs("span", { className: "fl-orbs", children: [
      /* @__PURE__ */ jsx("i", {}),
      /* @__PURE__ */ jsx("i", {}),
      /* @__PURE__ */ jsx("i", {})
    ] }),
    /* @__PURE__ */ jsx("span", { className: fresh ? "fl-flow fl-ph" : "fl-flow", children: fresh ? placeholderText(ms, unit.rows.length ? unit.rows[0].rowId : 0) : "工作中" }),
    /* @__PURE__ */ jsx("time", { hidden: fresh, children: fresh ? "" : durationText(ms) })
  ] });
}
const CardRow = memo(function CardRow2({ row }) {
  if (row.mkind === "team_direct") {
    const e = { text: txt(row.text), to: row.to || [], results: row.results || [], nImages: row.n_images || 0, files: row.files || [] };
    return /* @__PURE__ */ jsx(TeamCard, { kind: "direct", row, v: directCard(e) });
  }
  if (row.mkind === "team_reply") {
    const e = { text: txt(row.text), member: row.member || "", msid: row.msid || "" };
    return /* @__PURE__ */ jsx(TeamCard, { kind: "reply", row, v: replyCard(e) });
  }
  return /* @__PURE__ */ jsx(MarkRow, { row });
});
function TeamCard({ kind, row, v }) {
  const { vm, hooks } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const reply = kind === "reply";
  const open = vm.mem.fold.has(row.rowId);
  const html = useMemo(() => reply && !v.empty ? safeMd(v.body) : "", [reply, v.empty, v.body]);
  return /* @__PURE__ */ jsxs("div", { className: "fl-tcard " + kind + (v.fold ? open ? " longfold open" : " longfold" : ""), "data-row": "r" + row.rowId, children: [
    /* @__PURE__ */ jsxs("div", { className: "fl-tchead", children: [
      /* @__PURE__ */ jsx(Icon, { n: reply ? "users" : "send" }),
      /* @__PURE__ */ jsx("span", { className: "fl-tcwho", children: reply ? v.member : "→ " + v.who }),
      reply ? /* @__PURE__ */ jsxs(Fragment, { children: [
        /* @__PURE__ */ jsx("span", { className: "fl-tcstate", children: "答复了用户" }),
        /* @__PURE__ */ jsxs(
          "button",
          {
            type: "button",
            className: "fl-tcgo",
            title: "切到这个成员的会话",
            onClick: () => call(hooks, "teamGo", v.msid),
            children: [
              "查看完整过程",
              /* @__PURE__ */ jsx(Icon, { n: "arrowRight" })
            ]
          }
        )
      ] }) : /* @__PURE__ */ jsx("span", { className: "fl-tcstate " + v.state, children: v.word })
    ] }),
    html ? /* @__PURE__ */ jsx(Markdown, { text: v.body }) : null,
    !html && (reply || v.body.trim()) ? /* @__PURE__ */ jsx("div", { className: "fl-tcbody", children: reply && v.empty ? "（这一轮没有文字答复）" : v.body }) : null,
    v.att ? /* @__PURE__ */ jsx("div", { className: "fl-tcatt", children: v.att }) : null,
    (v.bad || []).map((b) => /* @__PURE__ */ jsx("div", { className: "fl-tcbad", children: "「" + b.post + "」没送到：" + b.err }, b.post)),
    v.fold ? /* @__PURE__ */ jsx("button", { type: "button", className: "fl-fold", "data-fl-fold": "1", onClick: (e) => {
      press(e);
      vm.flip("fold", row.rowId);
    }, children: open ? "收起 ▴" : "展开 ▾" }) : null
  ] });
}
function safeMd(body) {
  try {
    return String(renderMd(body) || "").trim();
  } catch (_) {
    return "";
  }
}
const Loose = memo(function Loose2({ unit }) {
  return /* @__PURE__ */ jsx("section", { className: "fl-loose", "data-turn": unit.key, children: unit.rows.map((row) => /* @__PURE__ */ jsx(CardRow, { row }, row.rowId)) });
});
function call(hooks, name, ...args) {
  const fn = hooks && hooks[name];
  if (!fn) return;
  try {
    fn(...args);
  } catch (e) {
    console.error("[flow] 钩子出错", e);
  }
}
export {
  AgentRow,
  CardRow,
  LiveRow,
  Loose,
  SourceHead,
  TextRow,
  TodoRow,
  UserBubble
};
