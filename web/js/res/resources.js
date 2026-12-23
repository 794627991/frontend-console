// 转译产物：源是同目录的 resources.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import {
  resApi,
  resRefresh,
  resOpenPanel,
  _resRun,
  resCancel,
  _resFollow,
  _resOnPoll,
  autoStart,
  _resPrepareAct
} from "./resources-ctl.js";
import { _resBarModel, resGroupItems } from "./res-pure.js";
function ResBar({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const model = _resBarModel(st.miss, st.busy);
  const quiet = st.busy && !model.showInstall;
  return /* @__PURE__ */ jsxs("div", { id: "resBar", style: {
    position: "fixed",
    left: 0,
    right: 0,
    top: 0,
    zIndex: 9990,
    display: "flex",
    alignItems: "center",
    gap: 12,
    padding: "7px 14px",
    background: "#8a1f1f",
    color: "#fff",
    fontSize: 12.5,
    boxShadow: "0 2px 8px rgba(0,0,0,.35)"
  }, children: [
    /* @__PURE__ */ jsx("span", { style: { flex: 1 }, children: model.text }),
    model.showInstall ? /* @__PURE__ */ jsx("button", { className: "btn sm", "data-res-install": true, style: {
      background: "#fff",
      color: "#8a1f1f",
      border: "none",
      padding: "3px 12px",
      borderRadius: 4,
      cursor: "pointer",
      fontSize: 12
    }, onClick: () => ctl.onInstall(), children: "去安装" }) : null,
    quiet ? null : /* @__PURE__ */ jsx("button", { className: "btn sm", "data-res-ignore": true, style: {
      background: "transparent",
      color: "#fdd",
      border: "1px solid #fdd",
      padding: "3px 10px",
      borderRadius: 4,
      cursor: "pointer",
      fontSize: 12
    }, onClick: () => ctl.onIgnore(), children: "忽略" })
  ] });
}
function ResItem({ it }) {
  const icon = it.ok ? /* @__PURE__ */ jsx("span", { style: { color: "var(--accent)" }, children: "✓" }) : /* @__PURE__ */ jsx("span", { style: { color: "var(--neon-red)" }, children: "✗" });
  return /* @__PURE__ */ jsxs("div", { children: [
    icon,
    " ",
    it.name,
    it.hard ? /* @__PURE__ */ jsx("u", { style: {
      fontStyle: "normal",
      fontSize: 10,
      border: "1px solid var(--muted)",
      padding: "0 3px",
      borderRadius: 3,
      color: "var(--muted)"
    }, children: "必需" }) : null,
    it.ok ? it.ver ? /* @__PURE__ */ jsxs("span", { style: { color: "var(--muted)" }, children: [
      " ",
      it.ver
    ] }) : null : /* @__PURE__ */ jsxs("span", { style: { color: "var(--muted)", fontSize: 11 }, children: [
      " ",
      it.detail || it.fix || ""
    ] })
  ] });
}
function ResPanelModal({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const logRef = useRef(null);
  const inpRef = useRef(null);
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [st.log.length, st.installing]);
  useEffect(() => {
    if (st.manual && inpRef.current) inpRef.current.focus();
  }, [!!st.manual]);
  const groups = st.list ? resGroupItems(st.list.items) : null;
  return /* @__PURE__ */ jsx("div", { id: "resPanel", className: "modal show", onClick: (e) => {
    if (e.target !== e.currentTarget) return;
    if (st.installing) return;
    ctl.close();
  }, children: /* @__PURE__ */ jsxs("div", { className: "box", style: { width: 620 }, children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsx("strong", { children: "运行环境资源" }),
      /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", "data-res-close": true, onClick: () => ctl.close(), children: "✕" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { "data-res-body": true, style: { padding: "16px 20px", display: "flex", flexDirection: "column", gap: 12 }, children: [
      /* @__PURE__ */ jsx("div", { "data-res-list": true, style: { fontSize: 12, lineHeight: 1.9 }, children: !st.list ? "检测中…" : groups.main.length || groups.doc.length ? /* @__PURE__ */ jsxs(Fragment, { children: [
        groups.main.map((it) => /* @__PURE__ */ jsx(ResItem, { it }, it.kind)),
        groups.doc.length ? /* @__PURE__ */ jsxs(Fragment, { children: [
          /* @__PURE__ */ jsx("div", { style: { marginTop: 8, fontWeight: 600 }, children: "文档工具" }),
          /* @__PURE__ */ jsx("div", { style: { color: "var(--muted)", fontSize: 11 }, children: "AI 的文档技能使用，不装不影响其它功能" }),
          groups.doc.map((it) => /* @__PURE__ */ jsx(ResItem, { it }, it.kind))
        ] }) : null
      ] }) : /* @__PURE__ */ jsx("span", { style: { color: "var(--muted)" }, children: "（无资源清单）" }) }),
      st.manual ? /* @__PURE__ */ jsxs("div", { className: "res-manual", style: { display: "flex", gap: 8, margin: "8px 0" }, children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            ref: inpRef,
            autoComplete: "off",
            "data-res-inp": true,
            placeholder: "资源包完整路径（*.fcpk）",
            value: st.manual.v || "",
            onChange: (e) => ctl.manualInput(e.target.value),
            onKeyDown: (e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                ctl.manualOk();
              }
            },
            style: { flex: 1, padding: "6px 8px", border: "1px solid #ccc", borderRadius: 4 }
          }
        ),
        /* @__PURE__ */ jsx("button", { className: "btn sm", "data-res-ok": true, onClick: () => ctl.manualOk(), children: "安装" })
      ] }) : null,
      st.prog ? /* @__PURE__ */ jsx("div", { style: { fontSize: 11, color: "var(--accent)", padding: "4px 0" }, children: st.prog.text }) : null,
      /* @__PURE__ */ jsx("div", { "data-res-log": true, className: "cs-log", style: {
        display: st.log.length || st.installing ? "" : "none",
        maxHeight: 160,
        overflow: "auto",
        fontSize: 11
      }, ref: logRef, children: st.log.map((m, i) => /* @__PURE__ */ jsx("div", { children: m }, i)) }),
      /* @__PURE__ */ jsx("div", { "data-res-err": true, style: { color: "var(--neon-red)", fontSize: 11, display: st.err ? "" : "none" }, children: st.err })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "actions", style: {
      padding: "0 20px 16px",
      display: "flex",
      justifyContent: "flex-end",
      gap: 8,
      flexWrap: "wrap"
    }, children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-res-refresh": true, onClick: () => ctl.refresh(), children: "⟳ 重新检测" }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost",
          "data-res-path": true,
          disabled: !!st.installing,
          onClick: () => ctl.manualToggle(),
          children: "手动输入路径…"
        }
      ),
      /* @__PURE__ */ jsxs("button", { className: "btn primary", "data-res-go": true, disabled: !!st.installing, onClick: () => ctl.pick(), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }),
        " 选择资源包安装"
      ] })
    ] })
  ] }) });
}
function mountResBar(host, store, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(/* @__PURE__ */ jsx(ResBar, { store, ctl })));
  return root;
}
resApi.mountBar = mountResBar;
function mountResModal(host, store, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(/* @__PURE__ */ jsx(ResPanelModal, { store, ctl })));
  return root;
}
resApi.mountModal = mountResModal;
const ResPanel = {
  open: resOpenPanel,
  refresh: resRefresh,
  install: _resRun,
  cancel: resCancel,
  follow: _resFollow,
  onPoll: _resOnPoll,
  autoStart,
  prepareAct: _resPrepareAct
};
export {
  ResBar,
  ResPanel,
  ResPanelModal,
  mountResBar,
  mountResModal
};
