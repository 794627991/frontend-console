// 转译产物：源是同目录的 hex-viewer-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { hexShellApi } from "./hex-viewer-state.js";
hexShellApi.flush = (fn) => flushSync(fn);
const HIDE = { display: "none" };
const _icoObj = /* @__PURE__ */ new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) {
    o = { __html: h };
    _icoObj.set(h, o);
  }
  return o;
}
function HexShell() {
  return /* @__PURE__ */ jsxs("div", { className: "editor", children: [
    /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-hx-action": "save", title: "Ctrl+S", children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.save) }),
        " 保存"
      ] }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hx-action": "goto", title: "跳转偏移（支持 0x 前缀）", children: "⤓ 跳转" }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-hx-action": "find", title: "Ctrl+F 搜索（hex 字节或文本）", children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.search) }),
        " 搜索"
      ] }),
      /* @__PURE__ */ jsxs("select", { name: "hx_view", className: "hx-view-sel", "data-hx-view": "", title: "查看方式：进制 × 位宽分组（HxD 同款）", defaultValue: "8", children: [
        /* @__PURE__ */ jsx("option", { value: "8", children: "十六进制(8 位)" }),
        /* @__PURE__ */ jsx("option", { value: "16", children: "十六进制(16 位)" }),
        /* @__PURE__ */ jsx("option", { value: "32", children: "十六进制(32 位)" }),
        /* @__PURE__ */ jsx("option", { value: "64", children: "十六进制(64 位)" }),
        /* @__PURE__ */ jsx("option", { value: "u8", children: "无符号十进制(8 位)" }),
        /* @__PURE__ */ jsx("option", { value: "u16", children: "无符号十进制(16 位)" }),
        /* @__PURE__ */ jsx("option", { value: "u32", children: "无符号十进制(32 位)" }),
        /* @__PURE__ */ jsx("option", { value: "u64", children: "无符号十进制(64 位)" })
      ] }),
      /* @__PURE__ */ jsxs("label", { className: "hx-zero-toggle", title: "0x00 字节灰色弱化显示（ImHex 同款），可配置", children: [
        /* @__PURE__ */ jsx("input", { type: "checkbox", "data-hx-zero": "", name: "hg_hx_zero" }),
        " 00 灰显"
      ] }),
      /* @__PURE__ */ jsx("span", { className: "lv-info", "data-hx-info": "" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hx-body", children: [
      /* @__PURE__ */ jsxs("div", { className: "hx-goto-bar", style: HIDE, children: [
        /* @__PURE__ */ jsx("span", { children: "偏移(h):" }),
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", "data-hx-goto-input": "", name: "hx_goto", placeholder: "如 0x100 或 256" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hx-action": "gotoOk", children: "跳转" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hx-action": "gotoCancel", children: "✕" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hx-find-bar", style: HIDE, children: [
        /* @__PURE__ */ jsx("span", { children: "查找:" }),
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", "data-hx-find-input": "", name: "hx_find", placeholder: "hex（如 55 AA）或文本" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hx-action": "findNext", children: "下一个" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hx-action": "findAll", children: "全部" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-hx-action": "findCancel", children: "✕" }),
        /* @__PURE__ */ jsx("span", { className: "hx-find-count", "data-hx-find-count": "" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hx-main", children: [
        /* @__PURE__ */ jsxs("div", { className: "hx-scroll", "data-hx-scroll": "", tabIndex: 0, children: [
          /* @__PURE__ */ jsxs("div", { className: "hx-head-row", children: [
            /* @__PURE__ */ jsx("span", { className: "hx-off" }),
            /* @__PURE__ */ jsx("span", { className: "hx-hexcol", "data-hx-head": "" }),
            /* @__PURE__ */ jsx("span", { className: "hx-ascii" })
          ] }),
          /* @__PURE__ */ jsx("div", { className: "hx-scroll-inner", children: /* @__PURE__ */ jsx("div", { className: "hx-canvas", "data-hx-canvas": "" }) })
        ] }),
        /* @__PURE__ */ jsxs("div", { className: "hx-inspector", children: [
          /* @__PURE__ */ jsx("div", { className: "hx-insp-title", children: "数据检视" }),
          /* @__PURE__ */ jsx("div", { className: "hx-insp-grid", "data-hx-insp": "" }),
          /* @__PURE__ */ jsxs("div", { className: "hx-insp-be", children: [
            /* @__PURE__ */ jsxs("label", { children: [
              /* @__PURE__ */ jsx("input", { type: "radio", name: "hx-be", value: "le", defaultChecked: true }),
              " 小端序"
            ] }),
            /* @__PURE__ */ jsxs("label", { children: [
              /* @__PURE__ */ jsx("input", { type: "radio", name: "hx-be", value: "be" }),
              " 大端序"
            ] })
          ] })
        ] })
      ] })
    ] })
  ] });
}
function mountHexShell(host) {
  const root = createRoot(host);
  hexShellApi.flush(() => root.render(/* @__PURE__ */ jsx(HexShell, {})));
  return { root, unmount() {
    try {
      hexShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
hexShellApi.mount = mountHexShell;
export {
  HexShell,
  mountHexShell
};
