// 转译产物：源是同目录的 web-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import {
  webApi,
  _webAct,
  __webUiIsOwner,
  __fcDiag,
  __webTabUrl,
  __webTabHist,
  __webTabTitle,
  __webTabLoad,
  __webTabShot,
  __webTabNew,
  __newWindow,
  __webTabDead
} from "./web-panel-ctl.js";
const DL_ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 2.5v7.5"/><path d="M4.8 7l3.2 3.2L11.2 7"/><path d="M2.5 11v1.5a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V11"/></svg>';
const ERR_ICON = '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 2.5l6 10.5H2z"/><path d="M8 6.5v3.2M8 11.4v.1"/></svg>';
function WebPane({ conn }) {
  const store = conn._webStore;
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const act = (a) => _webAct(a, conn.wrap);
  const starStyle = st.starred ? { color: "var(--accent)" } : void 0;
  return /* @__PURE__ */ jsxs("div", { className: "web-pane", children: [
    /* @__PURE__ */ jsxs("div", { className: "web-bar", children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost icon-btn",
          "data-web": "back",
          title: "后退（基于本面板导航记录）",
          disabled: st.canBack === false,
          onClick: () => act("back"),
          children: "◀"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost icon-btn",
          "data-web": "fwd",
          title: "前进",
          disabled: st.canFwd === false,
          onClick: () => act("fwd"),
          children: "▶"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost icon-btn",
          "data-web": "reload",
          title: "重载",
          onClick: () => act("reload"),
          children: "⟳"
        }
      ),
      /* @__PURE__ */ jsx(
        "input",
        {
          className: "web-url",
          "data-web-input": true,
          spellCheck: false,
          autoComplete: "off",
          placeholder: "输入网址，回车打开"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost icon-btn",
          "data-web": "star",
          title: st.starred ? "取消收藏当前页" : "收藏当前页",
          disabled: !!st.starBusy,
          style: starStyle,
          onClick: () => act("star"),
          dangerouslySetInnerHTML: { __html: ICO16.star }
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost icon-btn",
          "data-web": "pw",
          title: "密码管理：查看 / 显示 / 删除已保存的站点密码",
          onClick: () => act("pw"),
          dangerouslySetInnerHTML: { __html: ICO16.key }
        }
      ),
      /* @__PURE__ */ jsxs(
        "button",
        {
          className: "btn ghost icon-btn",
          "data-web": "dl",
          title: "下载（进度 / 打开 / 取消）",
          "aria-label": "下载",
          style: { position: "relative" },
          onClick: () => act("dl"),
          children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: DL_ICON } }),
            /* @__PURE__ */ jsx("span", { className: "dl-badge", style: { display: "none" } })
          ]
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost",
          "data-web": "read",
          title: "阅读模式：文本视图（零脚本执行、可选可搜；拒嵌站点也能读）",
          onClick: () => act("read"),
          dangerouslySetInnerHTML: { __html: ICO16.book + " 阅读" }
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost",
          "data-web": "claude",
          title: "取本页正文填入 Claude 输入框",
          disabled: !!st.claudeBusy,
          onClick: () => act("claude"),
          children: st.claudeBusy ? "取页中…" : "发给 Claude"
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "web-body", "data-web-body": true, children: [
      /* @__PURE__ */ jsx("div", { className: "web-frame web-host" }),
      /* @__PURE__ */ jsx("div", { className: "web-reader", "data-web-reader": true, style: { display: "none" } }),
      /* @__PURE__ */ jsxs("div", { className: "web-err", "data-web-err": true, style: { display: "none" }, children: [
        /* @__PURE__ */ jsxs("div", { className: "web-err-title", children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ERR_ICON } }),
          " 页面加载异常"
        ] }),
        /* @__PURE__ */ jsx("div", { className: "web-err-msg", children: "可能是网络不可达（受限网络？）或页面加载失败。" }),
        /* @__PURE__ */ jsxs("div", { className: "web-err-acts", children: [
          /* @__PURE__ */ jsx(
            "button",
            {
              className: "btn",
              "data-web-err": "read",
              dangerouslySetInnerHTML: { __html: ICO16.book + " 用阅读模式打开" }
            }
          ),
          /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-web-err": "dismiss", children: "继续等待" })
        ] })
      ] })
    ] })
  ] });
}
function mountWebPane(conn) {
  const root = createRoot(conn.wrap);
  flushSync(() => root.render(/* @__PURE__ */ jsx(WebPane, { conn })));
  return root;
}
webApi.mountPane = mountWebPane;
export {
  WebPane,
  __fcDiag,
  __newWindow,
  __webTabDead,
  __webTabHist,
  __webTabLoad,
  __webTabNew,
  __webTabShot,
  __webTabTitle,
  __webTabUrl,
  __webUiIsOwner,
  mountWebPane
};
