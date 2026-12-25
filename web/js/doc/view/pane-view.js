// 转译产物：源是同目录的 pane-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../../core/icons.js";
import { docOpenApi } from "./pane-state.js";
docOpenApi.flush = (fn) => flushSync(fn);
const _icoObj = /* @__PURE__ */ new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) {
    o = { __html: h };
    _icoObj.set(h, o);
  }
  return o;
}
function Ico({ h }) {
  return /* @__PURE__ */ jsx("span", { style: { display: "contents" }, dangerouslySetInnerHTML: icoObj(h) });
}
function DocOpenPane({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return /* @__PURE__ */ jsxs("div", { className: "hg-docopen-pane", children: [
    /* @__PURE__ */ jsxs("div", { className: "dv-open-hero", children: [
      /* @__PURE__ */ jsxs("button", { className: "dv-open-pick", "data-dv-pick": "", onClick: () => ctl.pick(), children: [
        /* @__PURE__ */ jsx("span", { className: "dv-open-ico", children: /* @__PURE__ */ jsx(Ico, { h: ICO16.folderOpen }) }),
        /* @__PURE__ */ jsx("span", { className: "dv-open-pick-t", children: "选择文件…" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dv-open-hint", children: "支持 Word、PDF、Excel、PowerPoint、Markdown、文本（txt / json）与常见图片；也可以把文件直接拖到这里" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dv-open-drop" + (st.hot ? " hot" : ""), "data-dv-drop": "", children: [
      /* @__PURE__ */ jsx("div", { className: "dv-open-drop-ico", children: /* @__PURE__ */ jsx(Ico, { h: ICO16.file }) }),
      /* @__PURE__ */ jsx("div", { className: "dv-open-drop-t", children: "拖放文件到此处" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dv-open-sec", "data-dv-recent-sec": "", hidden: !st.recents.length, children: [
      /* @__PURE__ */ jsx("div", { className: "dv-open-sec-head", children: "本次打开" }),
      /* @__PURE__ */ jsx("div", { className: "dv-open-recent", "data-dv-recent": "", children: (st.recents || []).map((r) => /* @__PURE__ */ jsxs(
        "div",
        {
          className: "dv-open-row",
          "data-dv-path": encodeURIComponent(r.path),
          title: r.path,
          onClick: () => ctl.openRecent(r.path),
          children: [
            /* @__PURE__ */ jsx("span", { className: "dv-open-row-ico", children: /* @__PURE__ */ jsx(Ico, { h: ICO16.file }) }),
            /* @__PURE__ */ jsx("span", { className: "dv-open-row-n", children: r.name }),
            /* @__PURE__ */ jsx("span", { className: "dv-open-row-k", children: r.kind })
          ]
        },
        r.path
      )) })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dv-open-note" + (st.noteWarn ? " warn" : ""), children: st.note })
  ] });
}
function mountDocOpenPane(host, store, ctl) {
  const root = createRoot(host);
  try {
    docOpenApi.flush(() => root.render(/* @__PURE__ */ jsx(DocOpenPane, { store, ctl })));
  } catch (e) {
    try {
      root.unmount();
    } catch (_) {
    }
    throw e;
  }
  return { root, unmount() {
    try {
      docOpenApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
docOpenApi.mount = mountDocOpenPane;
export {
  DocOpenPane,
  mountDocOpenPane
};
