// 转译产物：源是同目录的 tftp-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ICO } from "../core/icons.js";
import { portText, secArrow } from "./tftp-pure.js";
const PORT_INPUT_STYLE = {
  width: "52px",
  fontFamily: "var(--font-mono)",
  fontSize: "10px",
  background: "var(--bg-input,#111)",
  border: "1px solid var(--accent)",
  borderRadius: "5px",
  padding: "2px 4px",
  color: "var(--fg)",
  outline: "none"
};
const DIR_INPUT_STYLE = {
  width: "100%",
  fontFamily: "var(--font-mono)",
  fontSize: "10px",
  background: "var(--bg-input,#111)",
  border: "1px solid var(--accent)",
  borderRadius: "5px",
  padding: "4px 6px",
  color: "var(--fg)",
  outline: "none"
};
const PICK_ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M1.8 12.5l1.4-4.4h9.9l1.1 4.4z"/><path d="M2.5 12.5V4.5a1 1 0 0 1 1-1h2.6l1.4 1.8h4a1 1 0 0 1 1 1v1.8"/></svg>';
const TYPE_ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="1.8" y="4.5" width="12.4" height="7.5" rx="1.2"/><path d="M4 6.8h.01M6.2 6.8h.01M8.4 6.8h.01M10.6 6.8h.01M12.1 6.8h.01M5 9.2h.01M7.2 9.2h.01M9.4 9.2h.01M11.6 9.2h.01M5.6 10.9h4.8"/></svg>';
function TransferItem({ t }) {
  return /* @__PURE__ */ jsxs("div", { className: "tftp-item " + t.statusCls, title: t.title, children: [
    /* @__PURE__ */ jsx("span", { className: "icon", dangerouslySetInnerHTML: { __html: t.iconText ? t.iconText : t.iconHtml } }),
    /* @__PURE__ */ jsx("span", { className: "tftp-via " + t.viaCls, children: t.viaLabel }),
    /* @__PURE__ */ jsx("span", { className: "name", children: t.name }),
    /* @__PURE__ */ jsx("span", { className: "size", children: t.size }),
    /* @__PURE__ */ jsx("div", { className: "bar" + (t.hasTotal ? "" : " indeterminate"), children: /* @__PURE__ */ jsx("i", { style: t.hasTotal ? { width: t.pct + "%" } : void 0 }) })
  ] });
}
function FileItem({ f }) {
  return /* @__PURE__ */ jsxs("div", { className: "tftp-file", title: f.title, children: [
    /* @__PURE__ */ jsx("span", { className: "icon", dangerouslySetInnerHTML: { __html: ICO.file } }),
    /* @__PURE__ */ jsx("span", { className: "name", children: f.name }),
    /* @__PURE__ */ jsx("span", { className: "size", children: f.size })
  ] });
}
function TftpPanel({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const portRef = useRef(null);
  const dirRef = useRef(null);
  useEffect(() => {
    const el = portRef.current;
    if (st.portEditing && el) {
      el.focus();
      el.select();
    }
  }, [st.portEditing]);
  useEffect(() => {
    const el = dirRef.current;
    if (st.dirEditing && el) {
      el.focus();
      el.select();
    }
  }, [st.dirEditing]);
  const composing = (ev) => !!(ev && ev.nativeEvent && ev.nativeEvent.isComposing);
  const blurTo = (commit) => (ev) => {
    if (!document.hasFocus()) return;
    commit(ev.target.value);
  };
  const onPortBlur = blurTo((v) => ctl.finishPortEdit(true, v));
  const onDirBlur = blurTo((v) => ctl.finishDirEdit(true, v));
  const onPortKey = (ev) => {
    ev.stopPropagation();
    if (composing(ev)) return;
    if (ev.key === "Enter") ctl.finishPortEdit(true, ev.target.value);
    else if (ev.key === "Escape") ctl.finishPortEdit(false, ev.target.value);
  };
  const onDirKey = (ev) => {
    ev.stopPropagation();
    if (composing(ev)) return;
    if (ev.key === "Enter") ctl.finishDirEdit(true, ev.target.value);
    else if (ev.key === "Escape") ctl.finishDirEdit(false, ev.target.value);
  };
  const onSecClick = (ev) => {
    const sec = ev.target.closest && ev.target.closest(".tftp-sec");
    if (sec && sec.dataset && sec.dataset.sec) ctl.toggleSec(sec.dataset.sec);
  };
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "tftp-head", style: { cursor: "pointer" }, title: "点击折叠 / 展开（拖到最小也可折叠）", onClick: ctl.onHeadClick, children: [
      /* @__PURE__ */ jsx("span", { className: "tftp-collapse-ind" }),
      /* @__PURE__ */ jsxs("span", { className: "tftp-title", children: [
        "TFTP/HFS",
        /* @__PURE__ */ jsx(
          "span",
          {
            id: "httpFilePort",
            title: "点击修改端口",
            style: { cursor: "text", textDecoration: "underline dotted", fontWeight: 400 },
            onClick: (e) => ctl.startPortEdit(e),
            children: st.portEditing ? /* @__PURE__ */ jsx(
              "input",
              {
                ref: portRef,
                type: "text",
                defaultValue: st.portEditOld,
                style: PORT_INPUT_STYLE,
                onKeyDown: onPortKey,
                onBlur: onPortBlur
              }
            ) : portText(st.httpPort)
          }
        )
      ] }),
      /* @__PURE__ */ jsxs(
        "span",
        {
          className: "tftp-toggle" + (st.running ? " on" : ""),
          id: "tftpToggle",
          title: "启动/停止 TFTP + HFS 服务（目录共享）",
          onClick: ctl.toggleTftp,
          children: [
            /* @__PURE__ */ jsx("span", { className: "led" }),
            /* @__PURE__ */ jsx("span", { id: "tftpToggleText", children: st.running ? "已运行" : "未运行" })
          ]
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tftp-dir", children: [
      /* @__PURE__ */ jsx(
        "span",
        {
          className: "path",
          id: "tftpDirPath",
          title: "点击选择 TFTP 目录",
          onClick: () => {
            if (!st.dirEditing) ctl.pickDir();
          },
          children: st.dirEditing ? /* @__PURE__ */ jsx(
            "input",
            {
              ref: dirRef,
              type: "text",
              defaultValue: st.dirEditOld,
              style: DIR_INPUT_STYLE,
              onKeyDown: onDirKey,
              onBlur: onDirBlur
            }
          ) : st.dirPath
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost",
          id: "tftpPickDir",
          title: "选择 TFTP 目录（原生对话框）",
          onClick: ctl.pickDir,
          dangerouslySetInnerHTML: { __html: PICK_ICON }
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost",
          id: "tftpTypeDir",
          title: "手动输入目录路径",
          onClick: ctl.startDirEdit,
          dangerouslySetInnerHTML: { __html: TYPE_ICON }
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tftp-list tftp-transfers", id: "tftpTransfers", onClick: onSecClick, children: [
      /* @__PURE__ */ jsxs("div", { className: "tftp-sec", "data-sec": "transfers", title: "点击折叠/展开", children: [
        /* @__PURE__ */ jsxs("span", { children: [
          secArrow(st.transfersOpen),
          " 最近传输"
        ] }),
        /* @__PURE__ */ jsx("span", { children: st.transfers.length })
      ] }),
      st.transfersOpen && (st.transfers.length ? st.transfers.map((t, i) => /* @__PURE__ */ jsx(TransferItem, { t }, i)) : /* @__PURE__ */ jsxs("div", { className: "tftp-empty", children: [
        /* @__PURE__ */ jsx("div", { children: "暂无传输" }),
        /* @__PURE__ */ jsx("div", { className: "hint", children: "设备端执行 tftp 命令即可上传/下载" })
      ] }))
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tftp-list tftp-files", id: "tftpFiles", onClick: onSecClick, children: [
      /* @__PURE__ */ jsxs("div", { className: "tftp-sec", "data-sec": "files", title: "点击折叠/展开", children: [
        /* @__PURE__ */ jsxs("span", { children: [
          secArrow(st.filesOpen),
          " 目录文件"
        ] }),
        /* @__PURE__ */ jsx("span", { children: st.files.length })
      ] }),
      st.filesOpen && (st.files.length ? st.files.map((f, i) => /* @__PURE__ */ jsx(FileItem, { f }, i)) : /* @__PURE__ */ jsx("div", { className: "tftp-empty", children: /* @__PURE__ */ jsx("div", { children: "目录为空或未选择" }) }))
    ] })
  ] });
}
function mountTftpPanel(pane, store, ctl) {
  const root = createRoot(pane);
  root.render(/* @__PURE__ */ jsx(TftpPanel, { store, ctl }));
  return root;
}
export {
  TftpPanel,
  mountTftpPanel
};
