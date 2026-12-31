// 转译产物：源是同目录的 foot.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useState } from "react";
import { ICO, ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
import { escText, modelText, permText, ringView, thinkText } from "./model.js";
function SendKey({ store, onSend }) {
  const busy = useUi(store, "busy");
  const focusSub = useUi(store, "focusSub");
  const off = !!focusSub;
  return /* @__PURE__ */ jsxs(
    "button",
    {
      className: "hg-send" + (busy ? " stop" : ""),
      "data-hg-send": true,
      disabled: off || void 0,
      title: off ? "子代理详情是只读视图" : busy ? "停止生成" : "发送（Enter）",
      "aria-label": off ? "子代理详情是只读视图" : busy ? "停止生成" : "发送",
      onClick: off ? void 0 : onSend,
      children: [
        /* @__PURE__ */ jsx("svg", { className: "hg-ic-send", viewBox: "0 0 24 24", "aria-hidden": "true", children: /* @__PURE__ */ jsx("path", { d: "M4 19.4 21 12 4 4.6v5.5l10.6 1.9L4 13.9z" }) }),
        /* @__PURE__ */ jsx("svg", { className: "hg-ic-stop", viewBox: "0 0 24 24", "aria-hidden": "true", children: /* @__PURE__ */ jsx("rect", { x: "4.5", y: "4.5", width: "15", height: "15", rx: "3" }) })
      ]
    }
  );
}
function SteerChip({ store, onToggle }) {
  const busy = useUi(store, "busy");
  const focusSub = useUi(store, "focusSub");
  const mode = useUi(store, "steerMode");
  const off = !!focusSub;
  if (!busy) return null;
  const steer = mode !== "queue";
  return /* @__PURE__ */ jsx(
    "button",
    {
      className: "hg-chip",
      "data-hg-steermode": steer ? "steer" : "queue",
      disabled: off,
      title: steer ? "现在按回车是插话：交给这一回合，它下一次调模型时带上。点了改成排队" : "现在按回车是排队：这一回合结束后再发。点了改成插话",
      onClick: off ? void 0 : onToggle,
      children: "回车：" + (steer ? "插话" : "排队")
    }
  );
}
function CtxRing({ store, onEl }) {
  const ring = useUi(store, "ctxRing");
  const base = useUi(store, "compactBase");
  const v = ringView(ring, base);
  const C = 2 * Math.PI * 10;
  return /* @__PURE__ */ jsxs("span", { className: "hg-cost" + (v.warn ? " warn" : ""), "data-hg-cost": true, ref: onEl, children: [
    /* @__PURE__ */ jsxs("svg", { className: "hg-ctx-ring", viewBox: "0 0 24 24", children: [
      /* @__PURE__ */ jsx("circle", { cx: "12", cy: "12", r: "10", fill: "none", stroke: "var(--border)", strokeWidth: "3" }),
      v.full ? /* @__PURE__ */ jsx(
        "circle",
        {
          cx: "12",
          cy: "12",
          r: "10",
          fill: "none",
          stroke: v.col,
          strokeWidth: "3",
          strokeDasharray: C,
          strokeDashoffset: C * (1 - v.pct / 100),
          strokeLinecap: "round",
          transform: "rotate(-90 12 12)"
        }
      ) : null
    ] }),
    v.full ? /* @__PURE__ */ jsx("span", { className: "hg-ctx-pct", children: v.text }) : null
  ] });
}
const MCP_TIP = {
  on: "MCP：后端运行中。点开看后端地址 / 已注册工具 / 最近调用",
  off: "MCP：后端未运行。点开看详情",
  unknown: "MCP：状态未知（没取到后端状态）。点开看详情"
};
function Foot({ store, on }) {
  const perm = useUi(store, "perm");
  const thinkLv = useUi(store, "thinkLv");
  const model = useUi(store, "model");
  const models = useUi(store, "models");
  const mcpOn = useUi(store, "mcpOn");
  const narrow = useUi(store, "narrow");
  const focusSub = useUi(store, "focusSub");
  const busy = useUi(store, "busy");
  const steer = useUi(store, "steerMode") !== "queue";
  const off = !!focusSub;
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef(null);
  const menuRef = useRef(null);
  useEffect(() => {
    if (!moreOpen) return void 0;
    const outside = (e) => {
      const menu = menuRef.current, more = moreRef.current;
      if (menu && more && !menu.contains(e.target) && !more.contains(e.target)) setMoreOpen(false);
    };
    document.addEventListener("click", outside);
    return () => document.removeEventListener("click", outside);
  }, [moreOpen]);
  useEffect(() => {
    if (!narrow) setMoreOpen(false);
  }, [narrow]);
  const toggleMore = (e) => {
    e.stopPropagation();
    if (!moreOpen) on.beforeMore();
    setMoreOpen(!moreOpen);
  };
  const pick = (kind, e) => {
    e.stopPropagation();
    setMoreOpen(false);
    on.moreItem(kind, moreRef.current);
  };
  const confirmPerm = perm === "confirm";
  const mcpUp = mcpOn === true;
  const mcpTip = mcpUp ? MCP_TIP.on : mcpOn === false ? MCP_TIP.off : MCP_TIP.unknown;
  return /* @__PURE__ */ jsxs("div", { className: "hg-card-foot", children: [
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip hg-chip-ico hg-more" + (moreOpen ? " open" : ""),
        "data-hg-more": true,
        title: "更多选项",
        ref: moreRef,
        disabled: off,
        onClick: toggleMore,
        children: "⋯"
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip hg-chip-ico",
        "data-hg-att": true,
        title: "添加附件（文档会以路径给模型读取）",
        disabled: off,
        onClick: on.att,
        dangerouslySetInnerHTML: { __html: ICO.plus }
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip hg-chip-ico",
        "data-hg-snip": true,
        title: "截图并标注（Snipaste 式框选/箭头/马赛克/文字；确认后自动挂为附件并复制剪贴板）",
        disabled: off,
        onClick: on.snip,
        dangerouslySetInnerHTML: { __html: ICO.camera }
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip" + (confirmPerm ? " perm-confirm" : ""),
        "data-hg-perm": true,
        title: "工具执行权限：自动执行（点击切换每次确认）",
        disabled: off,
        onClick: (e) => on.pop("perm", e.currentTarget),
        dangerouslySetInnerHTML: { __html: ICO.shield + (confirmPerm ? " 变更前确认 ▾" : "") }
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip hg-chip-ico",
        "data-hg-skill": true,
        title: "加载技能（插入 /技能名）",
        disabled: off,
        onClick: (e) => on.pop("skill", e.currentTarget),
        dangerouslySetInnerHTML: { __html: ICO.zap }
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip hg-chip-ico" + (mcpUp ? "" : " off"),
        "data-hg-mcp": true,
        title: mcpTip,
        disabled: off,
        onClick: (e) => on.pop("mcp", e.currentTarget),
        dangerouslySetInnerHTML: { __html: mcpUp ? ICO16.plug : ICO16.plugOff }
      }
    ),
    /* @__PURE__ */ jsx("span", { className: "hg-flex1" }),
    /* @__PURE__ */ jsx(CtxRing, { store, onEl: on.ringEl }),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip",
        "data-hg-think": true,
        disabled: off,
        title: "思考深度（当场生效；只有这个模型真有的档位）",
        onClick: (e) => on.pop("think", e.currentTarget),
        children: thinkText(thinkLv) + " ▾"
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-chip",
        "data-hg-model": true,
        disabled: off,
        title: "选择模型（当场生效；换到别的方案会重开会话进程）",
        onClick: (e) => on.pop("model", e.currentTarget),
        children: modelText(model, models) + " ▾"
      }
    ),
    /* @__PURE__ */ jsx(SteerChip, { store, onToggle: on.steerToggle }),
    /* @__PURE__ */ jsx(SendKey, { store, onSend: on.send }),
    moreOpen ? /* @__PURE__ */ jsx(MoreMenu, { menuRef, perm, thinkLv, model, models, busy, off, steer, onPick: pick }) : null
  ] });
}
function MoreMenu({ menuRef, perm, thinkLv, model, models, busy, off, steer, onPick }) {
  const item = (kind, html) => /* @__PURE__ */ jsx("button", { className: "hg-more-item", "data-hg-more-item": kind, onClick: (e) => onPick(kind, e), dangerouslySetInnerHTML: { __html: html } });
  return /* @__PURE__ */ jsxs("div", { className: "hg-more-menu", "data-hg-moremenu": true, ref: menuRef, children: [
    item("att", ICO.plus + " 添加附件"),
    item("snip", ICO.camera + " 截图标注"),
    item("perm", ICO.shield + " 权限：<span data-hg-more-permval>" + permText(perm) + "</span>"),
    item("skill", ICO.zap + " 加载技能"),
    item("mcp", ICO.plug + " MCP"),
    item("think", ICO.zap + " 思考深度：<span data-hg-more-thinkval>" + escText(thinkText(thinkLv)) + "</span>"),
    item("model", "模型：<span data-hg-more-modelval>" + escText(modelText(model, models)) + "</span>"),
    busy && !off ? item("steer", ICO.next + " 回车：<span data-hg-more-steerval>" + (steer ? "插话" : "排队") + "</span>") : null
  ] });
}
export {
  CtxRing,
  Foot,
  MoreMenu,
  SendKey,
  SteerChip
};
