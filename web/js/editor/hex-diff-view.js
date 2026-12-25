// 转译产物：源是同目录的 hex-diff-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { hxdShellApi } from "./hex-diff-state.js";
hxdShellApi.flush = (fn) => flushSync(fn);
const _icoObj = /* @__PURE__ */ new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) {
    o = { __html: h };
    _icoObj.set(h, o);
  }
  return o;
}
function HxdShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return /* @__PURE__ */ jsxs("div", { className: "editor", children: [
    /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hxd-action": "nav-prev", title: "上一处差异", children: "▲ 上一处" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hxd-action": "nav-next", title: "下一处差异", children: "▼ 下一处" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn" + (st.onlyDiff ? " active" : ""), "data-hxd-action": "only-diff", title: "只看差异行（其余行隐藏，行号保留真实偏移）", children: "≡ 只看差异" }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-hxd-action": "totext", title: "切换为文本对比（Monaco 双栏 diff，当前两文件不变）", children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.compare) }),
        " 文本对比"
      ] }),
      /* @__PURE__ */ jsx("span", { className: "lv-info" + (st.same ? " diff-same" : ""), "data-hxd-info": "", children: st.info })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hxd-main", children: [
      /* @__PURE__ */ jsxs("div", { className: "hxd-side", "data-hxd-side": "a", children: [
        /* @__PURE__ */ jsxs("div", { className: "hxd-side-tag", children: [
          "A · ",
          ctl.aName,
          " · ",
          ctl.aSize,
          " B"
        ] }),
        /* @__PURE__ */ jsx("div", { className: "hx-scroll hxd-scroll", "data-hxd-scroll-a": "", tabIndex: 0, children: /* @__PURE__ */ jsx("div", { className: "hx-scroll-inner", children: /* @__PURE__ */ jsx("div", { className: "hx-canvas", "data-hxd-canvas-a": "" }) }) })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "hxd-gap" }),
      /* @__PURE__ */ jsxs("div", { className: "hxd-side", "data-hxd-side": "b", children: [
        /* @__PURE__ */ jsxs("div", { className: "hxd-side-tag", children: [
          "B · ",
          ctl.bName,
          " · ",
          ctl.bSize,
          " B"
        ] }),
        /* @__PURE__ */ jsx("div", { className: "hx-scroll hxd-scroll", "data-hxd-scroll-b": "", tabIndex: 0, children: /* @__PURE__ */ jsx("div", { className: "hx-scroll-inner", children: /* @__PURE__ */ jsx("div", { className: "hx-canvas", "data-hxd-canvas-b": "" }) }) })
      ] })
    ] })
  ] });
}
function mountHxdShell(host, store, ctl) {
  const root = createRoot(host);
  try {
    hxdShellApi.flush(() => root.render(/* @__PURE__ */ jsx(HxdShell, { store, ctl })));
  } catch (e) {
    try {
      root.unmount();
    } catch (_) {
    }
    throw e;
  }
  return { root, unmount() {
    try {
      hxdShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
hxdShellApi.mount = mountHxdShell;
export {
  HxdShell,
  mountHxdShell
};
