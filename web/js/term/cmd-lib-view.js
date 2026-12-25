// 转译产物：源是同目录的 cmd-lib-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO } from "../core/icons.js";
import { cmdStore } from "./term-assist-state.js";
const _icoObjMap = /* @__PURE__ */ new Map();
function _icoObj(h) {
  let o = _icoObjMap.get(h);
  if (!o) {
    o = { __html: h };
    _icoObjMap.set(h, o);
  }
  return o;
}
const cmdLibApi = {
  run: null,
  // (i) => void
  remove: null,
  // (i) => void
  edit: null,
  // (i) => void
  resend: null,
  // (cmd) => void
  dragStart: null,
  // (i) => void
  dragEnd: null,
  // () => void
  drop: null,
  // (dragFrom, toIdx, before) => void
  flush: (fn) => flushSync(fn)
};
function CmdLibrary() {
  const st = useSyncExternalStore(cmdStore.subscribe, cmdStore.get, cmdStore.get);
  const lib = st.lib;
  if (!lib || !lib.length) {
    return /* @__PURE__ */ jsx("div", { className: "cmd-empty", children: "点击上方添加常用命令（支持备注名）" });
  }
  return lib.map((c, i) => {
    const showName = c.name && c.name.trim();
    const title = (showName ? `【${c.name}】
` : "") + c.cmd;
    const dropCls = i === st.dropIdx ? st.dropAfter ? " drop-after" : " drop-before" : "";
    return /* @__PURE__ */ jsxs("div", { className: "cmd-item" + (i === st.dragFrom ? " dragging" : "") + dropCls, title, draggable: true, "data-i": i, children: [
      /* @__PURE__ */ jsx(
        "span",
        {
          className: "text cmd-edit-trigger",
          "data-i": i,
          title: "点击编辑",
          style: { display: "flex", flexDirection: "column", lineHeight: 1.3, minWidth: 0, flex: 1, cursor: "pointer" },
          onClick: () => cmdLibApi.edit && cmdLibApi.edit(i),
          children: showName ? /* @__PURE__ */ jsxs(Fragment, { children: [
            /* @__PURE__ */ jsx("span", { className: "name", children: c.name }),
            /* @__PURE__ */ jsx("span", { className: "cmd-sub", children: c.cmd })
          ] }) : /* @__PURE__ */ jsxs(Fragment, { children: [
            /* @__PURE__ */ jsx("span", { className: "cmd-no-name", children: "＋ 备注" }),
            /* @__PURE__ */ jsx("span", { className: "cmd-sub", children: c.cmd })
          ] })
        }
      ),
      /* @__PURE__ */ jsx("button", { className: "run", "data-i": i, onClick: () => cmdLibApi.run && cmdLibApi.run(i), children: "发送" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "edit",
          "data-i": i,
          title: "编辑",
          onClick: () => cmdLibApi.edit && cmdLibApi.edit(i),
          dangerouslySetInnerHTML: _icoObj(ICO.pencil)
        }
      ),
      /* @__PURE__ */ jsx("button", { className: "del", "data-i": i, title: "删除", onClick: () => cmdLibApi.remove && cmdLibApi.remove(i), children: "✕" })
    ] }, i);
  });
}
function CmdRecent() {
  const st = useSyncExternalStore(cmdStore.subscribe, cmdStore.get, cmdStore.get);
  if (st.recent === false) {
    return /* @__PURE__ */ jsx("div", { className: "cmd-empty", children: "无活动连接" });
  }
  if (st.recent === null) return null;
  if (!st.recent.length) return /* @__PURE__ */ jsx("div", { className: "cmd-empty", children: "暂无历史" });
  return st.recent.map((c, i) => /* @__PURE__ */ jsxs("div", { className: "cmd-item", children: [
    /* @__PURE__ */ jsx("span", { className: "text", title: c, children: c }),
    /* @__PURE__ */ jsx("button", { className: "run", "data-cmd": c, onClick: () => cmdLibApi.resend && cmdLibApi.resend(c), children: "重发" })
  ] }, i));
}
function mountCmdLib() {
  const libEl = document.getElementById("cmdLibrary");
  const recEl = document.getElementById("cmdRecent");
  if (!libEl && !recEl) return null;
  const roots = [];
  if (libEl) {
    const r = createRoot(libEl);
    cmdLibApi.flush(() => r.render(/* @__PURE__ */ jsx(CmdLibrary, {})));
    roots.push(r);
  }
  if (recEl) {
    const r = createRoot(recEl);
    cmdLibApi.flush(() => r.render(/* @__PURE__ */ jsx(CmdRecent, {})));
    roots.push(r);
  }
  return { roots, unmount() {
    for (const r of roots) {
      try {
        cmdLibApi.flush(() => r.unmount());
      } catch (_) {
        try {
          r.unmount();
        } catch (_2) {
        }
      }
    }
  } };
}
if (typeof document !== "undefined") {
  try {
    mountCmdLib();
  } catch (e) {
    console.error("[term] 面板挂载失败", e);
  }
}
export {
  CmdLibrary,
  CmdRecent,
  cmdLibApi,
  mountCmdLib
};
