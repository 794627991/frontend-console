// 转译产物：源是同目录的 updater-ui.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { raf } from "../core/raf.js";
import {
  updApi,
  state,
  check,
  mount,
  _fcUpdateModal,
  bootAuto
} from "./updater-ctl.js";
const mb = (n) => n ? (n / 1048576).toFixed(1) + " MB" : "";
const pct = (d) => d && d.total ? Math.min(100, Math.round(d.got * 100 / d.total)) : 0;
function UpdateWidget({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const j = st.j, d = st.dl, has = !!j.has_update;
  const head = has ? /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { style: { marginBottom: 6 }, children: [
      "发现新版本 ",
      /* @__PURE__ */ jsxs("b", { children: [
        "v",
        j.latest
      ] }),
      j.size ? " · " + mb(j.size) : "",
      j.date ? " · " + j.date : ""
    ] }),
    j.notes ? /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { maxHeight: 120, overflow: "auto", whiteSpace: "pre-wrap" }, children: j.notes }) : null
  ] }) : null;
  if (d.kind === "download-progress") {
    const p = pct(d);
    return /* @__PURE__ */ jsxs(Fragment, { children: [
      head,
      /* @__PURE__ */ jsxs("div", { style: { marginTop: 10, display: "flex", alignItems: "center", gap: 10 }, children: [
        /* @__PURE__ */ jsx("div", { style: { flex: 1, height: 6, borderRadius: 3, background: "var(--dd-bg,rgba(128,128,128,.15))", overflow: "hidden" }, children: /* @__PURE__ */ jsx("div", { style: { height: "100%", width: p + "%", background: "var(--accent,#5b9cff)", transition: "width .2s" } }) }),
        /* @__PURE__ */ jsxs("span", { style: { fontVariantNumeric: "tabular-nums", fontSize: 12, color: "var(--muted)", minWidth: 120 }, children: [
          mb(d.got),
          d.total ? " / " + mb(d.total) : ""
        ] }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-fc-cancel": true, disabled: !!st.cancelling, onClick: () => ctl.cancel(), children: st.cancelling ? "正在取消…" : "取消" })
      ] })
    ] });
  }
  if (d.kind === "update-downloaded") {
    return /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsxs("div", { style: { marginBottom: 6 }, children: [
        "安装包已就绪 ",
        /* @__PURE__ */ jsxs("b", { children: [
          "v",
          d.version || j.latest
        ] }),
        d.size ? " · " + mb(d.size) : ""
      ] }),
      d.err ? /* @__PURE__ */ jsx("div", { style: { color: "var(--neon-orange)", marginBottom: 6 }, children: d.err }) : null,
      /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginBottom: 8 }, children: "重启后打开安装向导：正在运行的 AI 会话和串口连接会被中断； 向导里点「安装」→「完成」（进度可见），装回原目录，完成后新版自动启动，用户数据保留。" }),
      /* @__PURE__ */ jsxs("button", { className: "btn primary", "data-fc-install": true, disabled: !!st.closing, onClick: () => ctl.install(), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.upload } }),
        " ",
        st.closing ? "正在关闭工具，安装向导马上打开…" : "重启以更新"
      ] })
    ] });
  }
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    head,
    d.err ? /* @__PURE__ */ jsx("div", { style: { color: "var(--neon-orange)", margin: "6px 0" }, children: d.err }) : null,
    has ? /* @__PURE__ */ jsxs("button", { className: "btn primary", "data-fc-dl": true, style: { marginTop: 8 }, onClick: () => ctl.download(), children: [
      /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.upload } }),
      " 下载更新"
    ] }) : null
  ] });
}
function UpdateModal({ j, onClose }) {
  const boxRef = useRef(null);
  const updRef = useRef(null);
  const closed = useRef(false);
  const handleRef = useRef(null);
  useEffect(() => {
    const el = updRef.current;
    if (el) handleRef.current = mount(el, j);
    if (boxRef.current) raf(() => {
      if (boxRef.current) boxRef.current.classList.add("show");
    });
    return () => {
      try {
        if (handleRef.current) handleRef.current.unmount();
      } catch (_) {
      }
    };
  }, []);
  const close = () => {
    if (closed.current) return;
    closed.current = true;
    const m = boxRef.current;
    if (m) {
      m.classList.remove("show");
      setTimeout(() => m.remove(), 250);
    }
    if (onClose) onClose();
  };
  return /* @__PURE__ */ jsx("div", { className: "modal", id: "fcUpdateModal", ref: boxRef, children: /* @__PURE__ */ jsxs("div", { className: "box", style: { maxWidth: 460 }, children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsxs("strong", { children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.star } }),
        " 发现新版本"
      ] }),
      /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", "data-fc-x": true, onClick: close, children: "✕" }) })
    ] }),
    /* @__PURE__ */ jsx("div", { "data-fc-upd": true, ref: updRef, style: { padding: "14px 18px 16px", fontSize: 12.5, lineHeight: 1.7, color: "var(--fg)" } }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { padding: "0 18px 12px" }, children: "关掉这个窗口 = 稍后提醒；设置 → 关于与升级 里随时可以再找到它" })
  ] }) });
}
function mountUpdateWidget(container, store, ctl) {
  const root = createRoot(container);
  flushSync(() => root.render(/* @__PURE__ */ jsx(UpdateWidget, { store, ctl })));
  return root;
}
updApi.mountPane = mountUpdateWidget;
function mountUpdateModal(j, opts) {
  const host = document.createElement("div");
  host.className = "fc-update-modal-host";
  document.body.appendChild(host);
  const root = createRoot(host);
  const onClose = () => {
    if (opts && opts.onClose) opts.onClose();
    setTimeout(() => {
      try {
        root.unmount();
      } catch (_) {
      }
      host.remove();
    }, 300);
  };
  flushSync(() => root.render(/* @__PURE__ */ jsx(UpdateModal, { j, onClose })));
  return root;
}
updApi.mountModal = mountUpdateModal;
bootAuto();
const FC_UPDATE = { state, check, mount, _fcUpdateModal };
export {
  FC_UPDATE,
  mountUpdateModal,
  mountUpdateWidget
};
