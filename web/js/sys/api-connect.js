// 转译产物：源是同目录的 api-connect.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import {
  aiwApi,
  fetchProviders,
  nudgeIfNotConnected,
  mountConnectWizard,
  optionText,
  nowText,
  noteText
} from "./api-connect-ctl.js";
const eyeSvg = (showing) => showing ? ICO16.eye : ICO16.eyeOff;
function ConnectWizard({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const keyRef = useRef(null);
  useEffect(() => {
    if (ctl.registerFocus) ctl.registerFocus(() => {
      if (keyRef.current) keyRef.current.focus();
    });
  }, [ctl]);
  const p = st.list.find((x) => x.id === st.pickId) || st.list[0];
  if (!p) return null;
  const useKey = !p.no_key;
  const showKeyRow = useKey && !!p.key_url;
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("style", { children: `
      .aiw-link { color: var(--accent); text-decoration: none; }
      .aiw-link:hover { text-decoration: underline; }
      .aiw-btnlink { background: none; border: none; padding: 0; margin: 0; font: inherit; cursor: pointer; }
    ` }),
    /* @__PURE__ */ jsxs("div", { className: "dd-label", style: { display: "flex", alignItems: "center", gap: 6 }, children: [
      /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.key } }),
      /* @__PURE__ */ jsx("span", { children: "连接 AI" }),
      /* @__PURE__ */ jsx("span", { id: "aiwNow", className: "dd-sub", style: { margin: "0 0 0 auto" }, children: nowText(st.configured, st.list) })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "选一家服务商、粘贴密钥——接口地址、各档位用哪个模型、上下文窗口全部自动配好，不用再填别的。" }),
    /* @__PURE__ */ jsx("div", { className: "dd-label", style: { marginTop: 12 }, children: "服务商" }),
    /* @__PURE__ */ jsx(
      "select",
      {
        id: "aiwProvider",
        className: "dd-input",
        autoComplete: "off",
        style: { marginTop: 6, cursor: "pointer" },
        value: st.pickId,
        onChange: (e) => ctl.pick(e.target.value),
        children: st.list.map((x) => /* @__PURE__ */ jsx("option", { value: x.id, children: optionText(x) }, x.id))
      }
    ),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "aiwNote", children: noteText(p) }),
    /* @__PURE__ */ jsx("div", { className: "dd-label", id: "aiwKeyLbl", style: { marginTop: 12, display: useKey ? "" : "none" }, children: "API 密钥" }),
    /* @__PURE__ */ jsxs("div", { className: "dd-row", id: "aiwKeyWrap", style: { marginTop: 6, display: useKey ? "" : "none" }, children: [
      /* @__PURE__ */ jsx(
        "input",
        {
          ref: keyRef,
          type: st.showKey ? "text" : "password",
          id: "aiwKey",
          className: "dd-input",
          autoComplete: "off",
          spellCheck: false,
          placeholder: "粘贴密钥",
          style: { minWidth: 0, display: useKey ? "" : "none" },
          value: st.key,
          onChange: (e) => ctl.setKey(e.target.value),
          onKeyDown: (e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              ctl.connect(true);
            }
          }
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "pass-eye",
          id: "aiwEye",
          title: "显示/隐藏密钥",
          style: { width: 32, height: 32, flexShrink: 0, display: useKey ? "" : "none" },
          onClick: () => ctl.toggleEye(),
          dangerouslySetInnerHTML: { __html: eyeSvg(st.showKey) }
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-sub", id: "aiwKeyRow", style: { display: showKeyRow ? "" : "none" }, children: [
      "还没有密钥？",
      /* @__PURE__ */ jsx(
        "a",
        {
          id: "aiwKeyLink",
          className: "aiw-link",
          href: useKey ? p.key_url || "#" : "#",
          target: "_blank",
          rel: "noopener noreferrer",
          style: { display: useKey ? "" : "none" },
          children: "去获取"
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: 10, marginTop: 16 }, children: [
      /* @__PURE__ */ jsxs("button", { className: "btn primary", id: "aiwGo", disabled: !!st.busy, onClick: () => ctl.connect(true), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.link } }),
        " 连接并自动配置"
      ] }),
      /* @__PURE__ */ jsx(
        "span",
        {
          className: "dd-sub",
          id: "aiwState",
          style: { margin: 0, minWidth: 0, color: st.state.bad ? "var(--neon-red)" : "var(--neon-green)" },
          children: st.state.msg
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-sub", id: "aiwSkip", style: { display: st.skipShown ? "" : "none" }, children: [
      "确认密钥没错、只是网络一时不通？",
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          id: "aiwSkipLink",
          className: "aiw-link aiw-btnlink",
          onClick: (e) => {
            e.preventDefault();
            ctl.connect(false);
          },
          children: "跳过验证，直接保存"
        }
      )
    ] })
  ] });
}
function mountWizardRoot(host, store, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(/* @__PURE__ */ jsx(ConnectWizard, { store, ctl })));
  return root;
}
aiwApi.mount = mountWizardRoot;
export {
  ConnectWizard,
  fetchProviders,
  mountConnectWizard,
  mountWizardRoot,
  nudgeIfNotConnected
};
