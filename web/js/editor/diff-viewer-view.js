// 转译产物：源是同目录的 diff-viewer-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { diffShellApi, diffModeApi } from "./diff-viewer-state.js";
import { createDiffModeHost } from "./diff-mode-host.js";
diffShellApi.flush = (fn) => flushSync(fn);
const _icoObj = /* @__PURE__ */ new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) {
    o = { __html: h };
    _icoObj.set(h, o);
  }
  return o;
}
function DiffShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return /* @__PURE__ */ jsxs("div", { className: "editor", children: [
    /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-diff-action": "swap", title: "交换 A/B（左右互换重新对比）", onClick: () => ctl.action("swap"), children: "⇄ 互换" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn" + (st.inline ? " active" : ""), "data-diff-action": "inline", title: "并排/内联视图切换（内联 = 行内 +/- 标记）", onClick: () => ctl.action("inline"), children: "▤ 内联" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-diff-action": "nav-prev", title: "上一处差异", onClick: () => ctl.action("nav-prev"), children: "▲ 上一处" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-diff-action": "nav-next", title: "下一处差异", onClick: () => ctl.action("nav-next"), children: "▼ 下一处" }),
      /* @__PURE__ */ jsx("span", { className: "lv-sep" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn" + (st.wrap ? " active" : ""), "data-diff-action": "wrap", title: "切换超长行折行", onClick: () => ctl.action("wrap"), children: "↩ 折行" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn" + (st.collapse ? " active" : ""), "data-diff-action": "collapse", title: "折叠未变化区域（只看差异段）", onClick: () => ctl.action("collapse"), children: "⇕ 折叠未变" }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-diff-action": "tohex", title: "切换为二进制对比（逐字节高亮，当前两文件不变）", onClick: () => ctl.action("tohex"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.hex) }),
        " 二进制对比"
      ] }),
      /* @__PURE__ */ jsx("span", { className: "lv-sep" }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-diff-action": "sync", title: "把 A（左侧基准）的改动同步到 B（右侧）——同步后 B 标为未保存，需再点「保存 B」写回磁盘", onClick: () => ctl.action("sync"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.arrowRight) }),
        " A→B 同步"
      ] }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn" + (st.dirty ? " active" : ""), "data-diff-action": "save", title: "把 B 侧内容保存回 B 的原文件（Ctrl+S）；改过的 B 标 * 提示未保存", onClick: () => ctl.action("save"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.save) }),
        " 保存 B"
      ] }),
      /* @__PURE__ */ jsx("span", { className: "lv-info" + (st.same ? " diff-same" : ""), "data-diff-info": "", children: st.info })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "ed-main", children: /* @__PURE__ */ jsx("div", { className: "diff-holder" }) })
  ] });
}
function mountDiffShell(host, store, ctl) {
  const root = createRoot(host);
  try {
    diffShellApi.flush(() => root.render(/* @__PURE__ */ jsx(DiffShell, { store, ctl })));
  } catch (e) {
    try {
      root.unmount();
    } catch (_) {
    }
    throw e;
  }
  return { root, unmount() {
    try {
      diffShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
diffShellApi.mount = mountDiffShell;
let _modeRoot = null;
const _modeHost = createDiffModeHost((host, names) => {
  if (!_modeRoot) _modeRoot = createRoot(host);
  diffShellApi.flush(() => _modeRoot.render(/* @__PURE__ */ jsx(DiffModeBox, { names, onFinish: (v) => _modeHost.finish(v) })));
});
diffModeApi.open = (names, resolve) => _modeHost.open(names, resolve);
diffModeApi.finish = (v) => _modeHost.finish(v);
function DiffModeBox({ names, onFinish }) {
  const fin = onFinish || (() => {
  });
  return /* @__PURE__ */ jsxs("div", { className: "box", style: { maxWidth: "400px" }, children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsx("strong", { children: "选择对比方式" }),
      /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "diffModeClose", onClick: () => fin("cancel"), children: "✕" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { padding: "16px 20px" }, children: [
      /* @__PURE__ */ jsx("div", { id: "diffModeNames", style: { fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--fg-bright)", wordBreak: "break-all", marginBottom: "10px" }, children: names || "" }),
      /* @__PURE__ */ jsx("div", { style: { fontSize: "11px", color: "var(--muted)", marginBottom: "14px" }, children: "检测到二进制内容（含 NUL 字节）。文本对比可能显示乱码，字节级对比逐字节高亮。" }),
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: "10px", justifyContent: "flex-end" }, children: [
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "diffModeCancel", onClick: () => fin("cancel"), children: "取消" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "diffModeText", onClick: () => fin("text"), children: "强制文本对比" }),
        /* @__PURE__ */ jsx("button", { className: "btn primary", id: "diffModeHex", onClick: () => fin("hex"), children: "二进制对比（推荐）" })
      ] })
    ] })
  ] });
}
function DiffPickModal({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const side = (k, tag) => /* @__PURE__ */ jsxs(
    "div",
    {
      className: "diff-pick-side" + (st[k] ? " filled" : "") + (st.hover === k ? " dragover" : ""),
      id: k === "a" ? "diffPickA" : "diffPickB",
      "data-side": k,
      onClick: (e) => {
        if (e.target.classList && e.target.classList.contains("rm")) {
          e.stopPropagation();
          ctl.rm(k);
          return;
        }
        ctl.pick(k);
      },
      onDragOver: (e) => {
        e.preventDefault();
        e.stopPropagation();
        ctl.hover(k);
      },
      onDragLeave: () => ctl.leave(k),
      children: [
        /* @__PURE__ */ jsx("div", { className: "diff-pick-tag", children: tag }),
        /* @__PURE__ */ jsxs("div", { className: "diff-pick-zone", children: [
          /* @__PURE__ */ jsxs("div", { className: "diff-pick-empty", style: { display: st[k] ? "none" : "" }, children: [
            "点击选择文件",
            /* @__PURE__ */ jsx("br", {}),
            "或把文件拖到这里"
          ] }),
          /* @__PURE__ */ jsxs("div", { className: "diff-pick-file", style: { display: st[k] ? "flex" : "none" }, children: [
            /* @__PURE__ */ jsx("span", { className: "ico", children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.file) }) }),
            /* @__PURE__ */ jsx("span", { className: "fname", children: st[k] || "" }),
            /* @__PURE__ */ jsx("span", { className: "rm", title: "移除", children: "✕" })
          ] })
        ] })
      ]
    }
  );
  return /* @__PURE__ */ jsxs("div", { className: "box", style: { maxWidth: "720px" }, children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsxs("strong", { children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.compare) }),
        " 文件对比"
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "head-actions", children: [
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "diffPickClear", title: "清空两栏重新选", onClick: () => ctl.clear(), children: "清空" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "diffPickClose", onClick: () => ctl.close(), children: "✕" })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { padding: "16px 20px" }, children: [
      /* @__PURE__ */ jsxs("div", { className: "diff-pick-grid", children: [
        side("a", "A · 基准"),
        /* @__PURE__ */ jsx("div", { className: "diff-pick-vs", children: "VS" }),
        side("b", "B · 对比")
      ] }),
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", justifyContent: "flex-end", marginTop: "16px", gap: "10px" }, children: [
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "diffPickCancel", onClick: () => ctl.close(), children: "取消" }),
        /* @__PURE__ */ jsx("button", { className: "btn primary", id: "diffPickGo", disabled: !(st.a && st.b), onClick: () => ctl.go(), children: "开始对比" })
      ] })
    ] })
  ] });
}
function mountDiffPickModal(host, store, ctl) {
  const root = createRoot(host);
  diffShellApi.flush(() => root.render(/* @__PURE__ */ jsx(DiffPickModal, { store, ctl })));
  return { root, unmount() {
    try {
      diffShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
diffShellApi.mountPick = mountDiffPickModal;
export {
  DiffPickModal,
  DiffShell,
  mountDiffPickModal,
  mountDiffShell
};
