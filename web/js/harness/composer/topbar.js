// 转译产物：源是同目录的 topbar.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useState } from "react";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
import { focusList, focusMain, focusOpen } from "../focusbus.js";
function TopHead({ store }) {
  const title = useUi(store, "title");
  const cwd = useUi(store, "hdrCwd");
  const focus = useUi(store, "focusSub");
  const [menu, setMenu] = useState(false);
  const wrapRef = useRef(null);
  useEffect(() => {
    if (!menu) return void 0;
    const onDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setMenu(false);
    };
    const onKey = (e) => {
      if (e.key === "Escape") setMenu(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [menu]);
  useEffect(() => {
    if (!focus) setMenu(false);
  }, [focus]);
  const labelOf = (a) => a && (a.label || a.type) || "子代理";
  if (!focus) {
    return /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx("span", { className: "hg-cwd lv-btn", "data-hg-cwd": true, title: "会话项目目录", children: cwd }),
      /* @__PURE__ */ jsx("span", { className: "hg-title", "data-hg-title": true, children: title })
    ] });
  }
  const list = () => {
    try {
      return focusList() || [];
    } catch (_) {
      return [];
    }
  };
  const one = (label) => String(label || "").slice(0, 18);
  const items = menu ? list() : [];
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("button", { type: "button", className: "hg-crumb-main", "data-hg-crumb-main": true, title: "回到主会话", onClick: () => {
      setMenu(false);
      focusMain();
    }, children: "主会话" }),
    /* @__PURE__ */ jsx("span", { className: "hg-crumb-sep", "aria-hidden": "true", dangerouslySetInnerHTML: { __html: ICO16.arrowRight } }),
    /* @__PURE__ */ jsxs("span", { className: "hg-crumb-sub", "data-hg-crumb-sub": true, title: focus.desc || focus.key, children: [
      labelOf(focus),
      focus.desc ? " · " + one(focus.desc) : ""
    ] }),
    focus.model ? /* @__PURE__ */ jsx("span", { className: "hg-crumb-model", "data-hg-crumb-model": true, title: "这个子代理实际在用的模型", children: focus.model }) : null,
    /* @__PURE__ */ jsxs("span", { className: "hg-crumb-wrap", ref: wrapRef, children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "hg-crumb-drop",
          "data-hg-crumb-drop": true,
          "aria-expanded": menu ? "true" : "false",
          "aria-label": "切到这个会话的另一个子代理",
          title: "切到这个会话的另一个子代理",
          onClick: () => setMenu(!menu),
          dangerouslySetInnerHTML: { __html: ICO16.chevD }
        }
      ),
      menu ? /* @__PURE__ */ jsx("div", { className: "hg-crumb-menu", "data-hg-crumb-menu": true, children: items.length ? items.map((a) => /* @__PURE__ */ jsxs(
        "button",
        {
          type: "button",
          className: "hg-crumb-item" + (a.key === focus.key ? " cur" : ""),
          "data-hg-crumb-item": a.key,
          onClick: () => {
            setMenu(false);
            focusOpen(a.key, { type: a.type, desc: a.desc, tid: a.tid });
          },
          children: [
            /* @__PURE__ */ jsxs("span", { className: "hg-crumb-lbl", children: [
              labelOf(a),
              a.desc ? " · " + one(a.desc) : ""
            ] }),
            /* @__PURE__ */ jsx("span", { className: "hg-crumb-st" + (a.done ? " done" : " run"), children: a.done ? "已结束" : "运行中" })
          ]
        },
        a.key
      )) : /* @__PURE__ */ jsx("div", { className: "hg-crumb-empty", children: "这个会话还没有可看的子代理" }) }) : null
    ] })
  ] });
}
function TaskPanelBtn({ on }) {
  return /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "hg-taskentry",
      "data-hg-team-panel": true,
      title: "任务管理：子智能体、待办任务、后台任务",
      onClick: on.teamPanel,
      children: [
        /* @__PURE__ */ jsx("span", { className: "hg-taskentry-ico", dangerouslySetInnerHTML: { __html: ICO16.users } }),
        /* @__PURE__ */ jsx("span", { className: "hg-taskentry-lbl", children: "任务管理" })
      ]
    }
  );
}
function TopState({ store }) {
  const busy = useUi(store, "busy");
  const alive = useUi(store, "alive");
  return /* @__PURE__ */ jsx("span", { className: "hg-top-state", "data-hg-state": true, children: !busy && alive ? "就绪" : "" });
}
export {
  TaskPanelBtn,
  TopHead,
  TopState
};
