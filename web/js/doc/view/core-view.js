// 转译产物：源是同目录的 core-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { docShellApi } from "./core-state.js";
docShellApi.flush = (fn) => flushSync(fn);
function DocShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return /* @__PURE__ */ jsxs("div", { className: "dv-root", children: [
    /* @__PURE__ */ jsxs("div", { className: "dv-bar", children: [
      /* @__PURE__ */ jsx("span", { className: "dv-name", title: st.path, onClick: () => ctl.copyPath(), children: st.nameFlash || st.title }),
      /* @__PURE__ */ jsx("span", { className: "dv-pos", children: st.pos }),
      /* @__PURE__ */ jsx("span", { className: "dv-spacer" }),
      /* @__PURE__ */ jsxs("span", { className: "dv-find-wrap", hidden: !st.findOpen, children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            className: "dv-find",
            type: "search",
            placeholder: "查找",
            spellCheck: false,
            onInput: (e) => ctl.findInput(e.target.value),
            onKeyDown: (e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                ctl.findStep(e.target.value, e.shiftKey ? -1 : 1);
              } else if (e.key === "Escape") ctl.findEsc();
            }
          }
        ),
        /* @__PURE__ */ jsx("span", { className: "dv-find-n", children: st.findN }),
        /* @__PURE__ */ jsx(
          "button",
          {
            className: "btn ghost dv-find-prev",
            title: "上一个（Shift+Enter）",
            onClick: () => ctl.findPrev(),
            children: "上"
          }
        ),
        /* @__PURE__ */ jsx(
          "button",
          {
            className: "btn ghost dv-find-next",
            title: "下一个（Enter）",
            onClick: () => ctl.findNext(),
            children: "下"
          }
        )
      ] }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost dv-find-btn", title: "面板内查找", onClick: () => ctl.toggleFind(), children: "查找" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost dv-open-tab",
          title: "在主界面标签页打开（唯一的编辑入口在那里）",
          onClick: () => ctl.openMain(),
          children: "在主界面打开"
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dv-note", hidden: !st.note, children: [
      /* @__PURE__ */ jsx("span", { className: "dv-note-t", children: st.note ? st.note.text : "" }),
      /* @__PURE__ */ jsx("span", { className: "dv-note-x", title: "关闭说明", onClick: () => ctl.closeNote(), children: "✕" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dv-body" }),
    /* @__PURE__ */ jsx("div", { className: "dv-zoom-toast" + (st.zoomOn ? " on" : ""), children: st.zoomPct + "%" })
  ] });
}
function mountDocShell(host, store, ctl) {
  const root = createRoot(host);
  docShellApi.flush(() => root.render(/* @__PURE__ */ jsx(DocShell, { store, ctl })));
  return {
    root,
    el: host.querySelector(".dv-root"),
    unmount() {
      try {
        docShellApi.flush(() => root.unmount());
      } catch (_) {
        try {
          root.unmount();
        } catch (_2) {
        }
      }
    }
  };
}
docShellApi.mountShell = mountDocShell;
export {
  DocShell,
  mountDocShell
};
