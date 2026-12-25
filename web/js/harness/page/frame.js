// 转译产物：源是同目录的 frame.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useCallback, useMemo, useState } from "react";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
import { SideList, SideSearch } from "../composer/side.js";
import { TaskPanelBtn, TopHead, TopState } from "../composer/topbar.js";
import { Foot } from "../composer/foot.js";
import { QueueBar } from "../composer/queue.js";
import { AttBar, Head, QuoteBar } from "../composer/upper.js";
import { InputOverlay } from "../composer/overlay.js";
import { MentionDrop } from "../pop/mention.js";
import { PopLayer } from "../pop/layer.js";
import { AskDock } from "../ask/card.js";
import { JumpBtm } from "../composer/jumpbtm.js";
import { Capsule } from "../capsule/capsule.js";
import { SubTabs } from "../subpane/tabs.js";
import { Welcome } from "./welcome.js";
import { SysCards } from "./syscards.js";
import { CtxMenu } from "./ctxmenu.js";
function FlowExtras({ store, on }) {
  const welcome = useUi(store, "welcome");
  const cards = useUi(store, "sysCards");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    welcome ? /* @__PURE__ */ jsx(Welcome, {}) : null,
    /* @__PURE__ */ jsx(SysCards, { list: cards, on })
  ] });
}
function ProxyBtn({ store, on }) {
  const proxy = useUi(store, "proxy");
  return /* @__PURE__ */ jsxs(
    "button",
    {
      className: "hg-prompt-btn",
      "data-hg-proxy-btn": true,
      onClick: on.proxyOpen,
      title: "AI 代理：重试代理（429/5xx 自动重试）+ 用量统计。点开代理面板",
      children: [
        /* @__PURE__ */ jsx("img", { src: "/ico/proxy.png", alt: "proxy", style: { width: "14px", height: "14px", verticalAlign: "-2px" } }),
        " Proxy",
        /* @__PURE__ */ jsx("span", { className: "hg-proxy-state" + (proxy && proxy.cls ? proxy.cls : ""), "data-hg-proxy-state": true, children: proxy ? proxy.txt : "检测中…" })
      ]
    }
  );
}
function Side({ store, on }) {
  return /* @__PURE__ */ jsxs("div", { className: "hg-side", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-side-head", children: [
      /* @__PURE__ */ jsx("button", { className: "hg-new-btn", "data-hg-new": true, title: "新建会话", onClick: on.newChat, children: "✚ 新建会话" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "hg-new-btn hg-recover-btn",
          "data-hg-recover": true,
          onClick: on.recoverOpen,
          title: "扫描磁盘上的会话记录，找回列表里消失的会话（异常丢失/误删都可找回）",
          children: "⟲ 恢复会话"
        }
      )
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-search-wrap", "data-hg-searchwrap": true, children: /* @__PURE__ */ jsx(SideSearch, { store }) }),
    /* @__PURE__ */ jsx("div", { className: "hg-sessions", "data-hg-sessions": true, children: /* @__PURE__ */ jsx(SideList, { store }) }),
    /* @__PURE__ */ jsxs(
      "button",
      {
        className: "hg-prompt-btn",
        "data-hg-subagent-cfg": true,
        onClick: on.subagentCfg,
        title: "子代理模型：会话用 Task 派出去的通用子代理（定义里没写 model 的那一类）用哪个模型——每个 API 方案一份，保存后活着的会话从下条消息起生效",
        children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.robot } }),
          " 子代理模型"
        ]
      }
    ),
    /* @__PURE__ */ jsxs(
      "button",
      {
        className: "hg-prompt-btn",
        "data-hg-skills-btn": true,
        onClick: on.skillsRepo,
        title: "技能仓库：发现/安装/管理 AI 技能（skills.sh），支持离线包与中文汉化",
        children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.puzzle } }),
          " 技能仓库"
        ]
      }
    ),
    /* @__PURE__ */ jsx(ProxyBtn, { store, on }),
    /* @__PURE__ */ jsx("div", { className: "hg-side-extras", "data-hg-side-extras": true })
  ] });
}
function Main({ store, on, flowRef, flowEl }) {
  const rf = useMemo(() => ({
    rail: (el) => on.node("rail", el),
    flowSub: (el) => on.node("flowSub", el),
    input: (el) => on.node("input", el),
    card: (el) => on.node("inputCard", el)
  }), [on]);
  const focusSub = useUi(store, "focusSub");
  return /* @__PURE__ */ jsxs("div", { className: "hg-main", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-top", children: [
      /* @__PURE__ */ jsx("div", { "data-hg-tophead": true, children: /* @__PURE__ */ jsx(TopHead, { store }) }),
      /* @__PURE__ */ jsx("span", { className: "hg-flex1" }),
      /* @__PURE__ */ jsx("div", { "data-hg-toppanel": true, children: /* @__PURE__ */ jsx(TaskPanelBtn, { on }) }),
      /* @__PURE__ */ jsx("div", { "data-hg-topstate": true, children: /* @__PURE__ */ jsx(TopState, { store }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-flowwrap", children: [
      /* @__PURE__ */ jsx("nav", { className: "hg-rail", "data-hg-rail": true, "aria-label": "回合导航（ZCode 同款快速跳转）", ref: rf.rail }),
      /* @__PURE__ */ jsx("div", { className: "hg-flow", "data-hg-flow": true, style: focusSub ? { display: "none" } : void 0, ref: flowRef, children: /* @__PURE__ */ jsx(FlowExtras, { store, on }) }),
      /* @__PURE__ */ jsx("div", { className: "hg-flow-sub", "data-hg-flow-sub": true, style: focusSub ? void 0 : { display: "none" }, ref: rf.flowSub }),
      /* @__PURE__ */ jsx("div", { "data-hg-jumpslot": true, children: flowEl && !focusSub ? /* @__PURE__ */ jsx(JumpBtm, { flow: flowEl, on }) : null }),
      /* @__PURE__ */ jsx("div", { "data-hg-capslot": true, children: /* @__PURE__ */ jsx(Capsule, { store, on }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-card-wrap", children: [
      /* @__PURE__ */ jsx("div", { "data-hg-queuebar": true, children: /* @__PURE__ */ jsx(QueueBar, { store, on }) }),
      /* @__PURE__ */ jsx("div", { "data-hg-quotebar": true, children: /* @__PURE__ */ jsx(QuoteBar, { store, on }) }),
      /* @__PURE__ */ jsx("div", { "data-hg-attbar": true, children: /* @__PURE__ */ jsx(AttBar, { store, on }) }),
      /* @__PURE__ */ jsxs("div", { className: "hg-input-card", ref: rf.card, children: [
        /* @__PURE__ */ jsx("div", { "data-hg-askslot": true, children: /* @__PURE__ */ jsx(AskDock, { store, on }) }),
        /* @__PURE__ */ jsx("div", { "data-hg-head": true, children: /* @__PURE__ */ jsx(Head, { store, on }) }),
        /* @__PURE__ */ jsxs("div", { className: "hg-input-stack", children: [
          /* @__PURE__ */ jsx("div", { "data-hg-overlay": true, children: /* @__PURE__ */ jsx(InputOverlay, { store, on }) }),
          /* @__PURE__ */ jsx(
            "textarea",
            {
              name: "hg_input",
              className: "hg-input",
              "data-hg-input": true,
              rows: 1,
              placeholder: focusSub ? "子代理详情是只读视图——点左上「主会话」回去说话" : "发消息，@ 引用文件，/ 选择技能 · 可直接粘贴图片",
              disabled: !!focusSub,
              spellCheck: false,
              ref: rf.input,
              onKeyDown: on.inputKey,
              onInput: on.inputChanged,
              onScroll: on.inputScroll,
              onPaste: on.inputPaste
            }
          )
        ] }),
        /* @__PURE__ */ jsx("div", { "data-hg-mention": true, children: /* @__PURE__ */ jsx(MentionDrop, { store, on }) }),
        /* @__PURE__ */ jsx("div", { "data-hg-foot": true, children: /* @__PURE__ */ jsx(Foot, { store, on }) })
      ] })
    ] }),
    /* @__PURE__ */ jsx("div", { "data-hg-popslot": true, children: /* @__PURE__ */ jsx(PopLayer, { store, on }) })
  ] });
}
function SubPane({ store, on }) {
  const rf = useMemo(() => ({
    pane: (el) => on.node("subPane", el),
    res: (el) => on.node("subRes", el),
    tabs: (el) => on.node("subTabs", el),
    body: (el) => on.node("subBody", el)
  }), [on]);
  return /* @__PURE__ */ jsxs("div", { className: "hg-subpane", "data-hg-subpane": true, style: { display: "none" }, ref: rf.pane, children: [
    /* @__PURE__ */ jsx("div", { className: "hg-sub-resizer", "data-hg-subres": true, title: "拖拽调宽", ref: rf.res }),
    /* @__PURE__ */ jsxs("div", { className: "hg-sub-wrap", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-sub-head", children: [
        /* @__PURE__ */ jsx("div", { className: "hg-sub-tabs", "data-hg-subtabs": true, ref: rf.tabs, children: /* @__PURE__ */ jsx(SubTabs, { store, on }) }),
        /* @__PURE__ */ jsx(
          "button",
          {
            className: "hg-sub-x",
            "data-hg-subx": true,
            onClick: on.subClose,
            title: "收起窗格（手动打开的窗格回合结束不自动收起；收起后点动态胶囊、顶栏「任务管理」或消息流子代理行可重开）",
            children: "✕"
          }
        )
      ] }),
      /* @__PURE__ */ jsx("div", { className: "hg-sub-body", "data-hg-subbody": true, ref: rf.body })
    ] })
  ] });
}
function PageFrame({ store, on }) {
  const [flowEl, setFlowEl] = useState(null);
  const flowRef = useCallback((el) => {
    on.node("flow", el);
    setFlowEl(el);
  }, [on]);
  const fileRef = useCallback((el) => on.node("file", el), [on]);
  return /* @__PURE__ */ jsxs("div", { className: "hg", children: [
    /* @__PURE__ */ jsx(Side, { store, on }),
    /* @__PURE__ */ jsx(Main, { store, on, flowRef, flowEl }),
    /* @__PURE__ */ jsx(SubPane, { store, on }),
    /* @__PURE__ */ jsx("input", { type: "file", "data-hg-file": true, multiple: true, style: { display: "none" }, name: "hg_file", ref: fileRef, onChange: on.fileChange }),
    /* @__PURE__ */ jsx(CtxMenu, { store, on })
  ] });
}
export {
  PageFrame
};
