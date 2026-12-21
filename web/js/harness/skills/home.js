// 转译产物：源是同目录的 home.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useLayoutEffect, useRef } from "react";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
import { SK_TABS, SK_TOPICS, homeView } from "./model.js";
import { SkIco } from "./ico.js";
function SkHome({ store, on }) {
  const rows = useUi(store, "rows");
  const tab = useUi(store, "tab");
  const topic = useUi(store, "topic");
  const loading = useUi(store, "loading");
  const inst = useUi(store, "inst");
  const sel = useUi(store, "sel");
  const updates = useUi(store, "updates");
  const instKeys = useUi(store, "instKeys");
  const homeAt = useUi(store, "homeAt");
  const v = homeView({ rows, tab, topic, loading, inst, sel, updates, instKeys });
  const first = useRef(null);
  useLayoutEffect(() => {
    const body = first.current ? first.current.parentElement : null;
    if (body) body.scrollTop = homeAt ? homeAt.top : 0;
  }, [homeAt]);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "sk-sec", ref: first, children: [
      /* @__PURE__ */ jsxs("div", { className: "sk-sec-h", children: [
        /* @__PURE__ */ jsxs("b", { children: [
          "已安装 ",
          v.instN
        ] }),
        /* @__PURE__ */ jsxs("span", { className: "sk-sec-ops", children: [
          /* @__PURE__ */ jsx(
            "button",
            {
              type: "button",
              className: "sk-btn sm",
              "data-sk-updates": true,
              onClick: () => on.checkUpdates(),
              children: "检查更新"
            }
          ),
          /* @__PURE__ */ jsxs(
            "button",
            {
              type: "button",
              className: "sk-btn sm",
              "data-sk-export": true,
              disabled: !v.exportN,
              onClick: () => on.exportPack(),
              children: [
                "导出离线包(",
                v.exportN,
                ")"
              ]
            }
          )
        ] })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "sk-grid inst", children: v.instCards.length ? v.instCards.map((c) => /* @__PURE__ */ jsx(SkInstCard, { c, on }, c.name)) : /* @__PURE__ */ jsx("div", { className: "sk-empty", children: "尚未安装任何技能——在下方 SkillHub 挑一个吧" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "sk-sec", children: [
      /* @__PURE__ */ jsx("div", { className: "sk-sec-h", children: /* @__PURE__ */ jsx("b", { children: "SkillHub 发现" }) }),
      /* @__PURE__ */ jsxs("div", { className: "sk-chips", children: [
        SK_TABS.map((t) => /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "sk-chip" + (tab === t[0] ? " on" : ""),
            "data-sk-tab": t[0],
            onClick: () => on.tab(t[0]),
            children: t[1]
          },
          t[0]
        )),
        /* @__PURE__ */ jsx("span", { className: "sk-chip-sep" }),
        SK_TOPICS.map((t) => /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "sk-chip" + (topic === t ? " on" : ""),
            "data-sk-topic": t,
            onClick: () => on.topic(t),
            children: t
          },
          t
        ))
      ] }),
      /* @__PURE__ */ jsx("div", { className: "sk-grid", children: v.grid.kind === "cards" ? v.grid.cards.map((c) => /* @__PURE__ */ jsx(SkRowCard, { c, on }, c.key)) : /* @__PURE__ */ jsx("div", { className: "sk-empty", children: v.grid.text }) })
    ] })
  ] });
}
function SkRowCard({ c, on }) {
  return /* @__PURE__ */ jsxs("div", { className: "sk-card", "data-sk-key": c.key, title: c.title, onClick: () => on.open(c.key), children: [
    /* @__PURE__ */ jsx(SkIco, { v: c.ico }),
    /* @__PURE__ */ jsxs("div", { className: "sk-card-m", children: [
      /* @__PURE__ */ jsx("div", { className: "sk-card-n", children: /* @__PURE__ */ jsx("b", { children: c.name }) }),
      /* @__PURE__ */ jsx("div", { className: "sk-card-d", children: c.desc }),
      /* @__PURE__ */ jsxs("div", { className: "sk-card-f", children: [
        /* @__PURE__ */ jsx("span", { children: c.source }),
        /* @__PURE__ */ jsxs("span", { children: [
          /* @__PURE__ */ jsx("span", { style: { verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: { __html: ICO16.download } }),
          " ",
          c.installs
        ] })
      ] })
    ] }),
    /* @__PURE__ */ jsx(
      "button",
      {
        type: "button",
        className: "sk-btn sm pri",
        "data-sk-install": c.key,
        disabled: c.installing,
        onClick: (e) => {
          e.stopPropagation();
          on.install(c.key);
        },
        children: c.installing ? "安装中…" : "安装"
      }
    )
  ] });
}
function SkInstCard({ c, on }) {
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "sk-card" + (c.off ? " off" : ""),
      "data-sk-local": c.local ? c.name : void 0,
      style: c.local ? { cursor: "pointer" } : void 0,
      onClick: c.local ? (e) => {
        if (!e.target.closest("button,input,label")) on.openLocal(c.name);
      } : void 0,
      children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "checkbox",
            className: "sk-sel",
            "data-sk-sel": c.name,
            checked: c.checked,
            title: "勾选导出离线包",
            onChange: (e) => on.selToggle(c.name, e.target.checked)
          }
        ),
        /* @__PURE__ */ jsx(SkIco, { v: c.ico }),
        /* @__PURE__ */ jsxs("div", { className: "sk-card-m", children: [
          /* @__PURE__ */ jsxs("div", { className: "sk-card-n", children: [
            /* @__PURE__ */ jsx("b", { children: c.name }),
            c.tags.map((t, i) => /* @__PURE__ */ jsx("u", { className: t.cls, title: t.title, children: t.text }, i))
          ] }),
          /* @__PURE__ */ jsx("div", { className: "sk-card-d", children: c.desc }),
          c.updDone ? /* @__PURE__ */ jsx("div", { className: "sk-card-f", children: /* @__PURE__ */ jsx("span", { children: "已是最新" }) }) : null
        ] }),
        /* @__PURE__ */ jsx("span", { className: "sk-ops", children: c.ops ? c.ops.map((o, i) => /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "sk-btn sm" + (o.danger ? " danger" : ""),
            "data-sk-disable": o.act === "disable" ? o.name : void 0,
            "data-sk-off": o.act === "disable" ? o.off : void 0,
            "data-sk-uninstall": o.act === "uninstall" ? o.name : void 0,
            onClick: () => o.act === "disable" ? on.disable(o.name, o.off === "1") : on.uninstall(o.name),
            children: o.label
          },
          i
        )) : /* @__PURE__ */ jsx("span", { className: "sk-ro", children: c.ro }) })
      ]
    }
  );
}
export {
  SkHome
};
