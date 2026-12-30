// 转译产物：源是同目录的 side.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { memo, useCallback, useMemo, useRef, useState } from "react";
import { ICO } from "../../core/icons.js";
import { _harnessRelTime, _HG } from "../base.js";
import { schemeBadge, switchTo } from "../sessions.js";
import { sessionDelete, sessionRename } from "../sidelist.js";
import { useUi } from "../useui.js";
import { closedGrps, setGrpClosed, sideGroups } from "./side-model.js";
let searchEl = null;
const NONE = [];
function focusSideSearch() {
  if (searchEl) searchEl.focus();
}
function SideSearch({ store }) {
  const kw = useUi(store, "sideKw");
  return /* @__PURE__ */ jsx(
    "input",
    {
      autocomplete: "off",
      className: "hg-search",
      "data-hg-search": true,
      placeholder: "搜索会话",
      spellCheck: "false",
      name: "hg_search",
      ref: (el) => {
        searchEl = el;
      },
      value: kw,
      onChange: (e) => {
        _HG.sideKw = e.currentTarget.value;
      }
    }
  );
}
function SideList({ store }) {
  const sessions = useUi(store, "sessions");
  const ready = useUi(store, "sessionsReady");
  const cur = useUi(store, "sid");
  const kw = useUi(store, "sideKw");
  const [closed, setClosed] = useState(closedGrps);
  const seen = useRef(NONE);
  const groups = useMemo(() => sideGroups(sessions, kw, seen.current, cur), [sessions, kw, cur]);
  seen.current = groups;
  const shut = useRef(closed);
  const toggle = useCallback((proj) => {
    const next = new Set(shut.current);
    const close = !next.has(proj);
    if (close) next.add(proj);
    else next.delete(proj);
    shut.current = next;
    setGrpClosed(proj, close);
    setClosed(next);
  }, []);
  if (!groups.length) return ready ? /* @__PURE__ */ jsx("div", { className: "hg-list-empty", children: "暂无会话" }) : /* @__PURE__ */ jsx("div", { className: "hg-list-empty", children: "正在连接…" });
  return /* @__PURE__ */ jsx(Fragment, { children: groups.map(([proj, g]) => /* @__PURE__ */ jsx(Group, { proj, g, closed: closed.has(proj), cur, onToggle: toggle }, proj)) });
}
const Group = memo(function Group2({ proj, g, closed, cur, onToggle }) {
  const anyBusy = g.items.some((s) => s.busy);
  const anyAsk = g.items.some((s) => s.ask_pending && s.sid !== cur);
  const active = g.items.some((s) => s.sid === cur);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs(
      "div",
      {
        className: "hg-grp" + (closed ? " closed" : "") + (active ? " active-grp" : ""),
        "data-grp": proj,
        title: g.cwd,
        onClick: (e) => {
          e.stopPropagation();
          onToggle(proj);
        },
        children: [
          /* @__PURE__ */ jsx("span", { className: "hg-grp-chev", children: "▸" }),
          /* @__PURE__ */ jsx("span", { className: "hg-grp-name", children: proj }),
          /* @__PURE__ */ jsx("span", { className: "hg-grp-count", children: g.items.length > 1 ? g.items.length : "" }),
          anyBusy ? /* @__PURE__ */ jsx("span", { className: "hg-item-busy", title: "回复中", children: "●" }) : null,
          anyAsk ? /* @__PURE__ */ jsx("span", { className: "hg-ask-pend", title: "有会话在等你回答", children: "?" }) : null,
          /* @__PURE__ */ jsx("span", { className: "hg-grp-time", children: _harnessRelTime(g.latest) })
        ]
      }
    ),
    closed ? null : g.items.map((s) => /* @__PURE__ */ jsx(Item, { s, active: s.sid === cur }, s.sid))
  ] });
});
const Item = memo(function Item2({ s, active }) {
  const badge = schemeBadge(s);
  const pend = !!s.ask_pending && !active;
  const stop = (fn) => (e) => {
    e.stopPropagation();
    fn();
  };
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "hg-item" + (active ? " active" : "") + (s.busy ? " running" : "") + " grp-child",
      "data-sid": s.sid,
      title: (s.cwd || "") + " · " + (s.title || ""),
      onClick: () => switchTo(s.sid),
      children: [
        /* @__PURE__ */ jsxs("div", { className: "hg-item-row", children: [
          /* @__PURE__ */ jsxs("span", { className: "hg-item-title", children: [
            s.busy ? /* @__PURE__ */ jsx("span", { className: "hg-item-run", title: "回复中" }) : null,
            s.title || "新会话"
          ] }),
          pend ? /* @__PURE__ */ jsx("span", { className: "hg-ask-pend", title: "该会话在等你回答，点击切换过去", children: "待答" }) : null,
          /* @__PURE__ */ jsxs("span", { className: "hg-item-acts", children: [
            /* @__PURE__ */ jsx(
              "button",
              {
                className: "hg-item-act",
                "data-act": "rename",
                "data-sid": s.sid,
                title: "重命名",
                onClick: stop(() => sessionRename(s.sid)),
                dangerouslySetInnerHTML: { __html: ICO.pencil }
              }
            ),
            /* @__PURE__ */ jsx(
              "button",
              {
                className: "hg-item-act del",
                "data-act": "del",
                "data-sid": s.sid,
                title: "删除会话",
                onClick: stop(() => sessionDelete(s.sid)),
                children: "✕"
              }
            )
          ] })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "hg-item-row", children: /* @__PURE__ */ jsxs("span", { className: "hg-item-sub", children: [
          s.model || "",
          badge ? /* @__PURE__ */ jsxs("span", { className: "hg-item-scheme" + (badge.near ? " diff" : ""), title: badge.tip, children: [
            badge.near ? " ⇄" : " ",
            badge.lbl
          ] }) : null
        ] }) })
      ]
    }
  );
});
export {
  SideList,
  SideSearch,
  focusSideSearch
};
