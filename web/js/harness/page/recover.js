// 转译产物：源是同目录的 recover.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useState } from "react";
function RecoverModal({ rows, onRecover, onClose }) {
  const [done, setDone] = useState(() => new Set((rows || []).filter((r) => r.done).map((r) => r.i)));
  const [busy, setBusy] = useState(null);
  const go = async (i) => {
    if (busy !== null) return;
    setBusy(i);
    try {
      const r = await onRecover(i);
      if (r && r.ok) setDone((prev) => new Set(prev).add(i));
    } finally {
      setBusy(null);
    }
  };
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal hg-modal-recover", children: [
    /* @__PURE__ */ jsx("div", { className: "hg-modal-title", children: "⟲ 恢复会话" }),
    /* @__PURE__ */ jsx("div", { className: "hg-modal-body hg-recover-hint", children: "以下是磁盘上有记录、但不在当前列表里的会话。恢复只是找回入口，不启动任何进程；点开会话发消息即自动续上原上下文。" }),
    /* @__PURE__ */ jsxs("div", { className: "hg-recover-list", children: [
      !(rows || []).length ? /* @__PURE__ */ jsx("div", { className: "hg-list-empty", children: "没有可恢复的会话——列表里的会话和磁盘记录是对得上的" }) : null,
      (rows || []).map((r) => done.has(r.i) ? /* @__PURE__ */ jsxs("div", { className: "hg-r-item done", children: [
        /* @__PURE__ */ jsxs("span", { className: "hg-r-title", children: [
          "✓ ",
          r.title
        ] }),
        /* @__PURE__ */ jsx("span", { className: "hg-r-meta", children: "已恢复到列表" })
      ] }, r.i) : /* @__PURE__ */ jsxs("div", { className: "hg-r-item", children: [
        /* @__PURE__ */ jsxs("div", { className: "hg-r-info", children: [
          /* @__PURE__ */ jsx("div", { className: "hg-r-title", title: r.title, children: r.title }),
          /* @__PURE__ */ jsx("div", { className: "hg-r-meta", children: r.meta })
        ] }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost hg-r-btn", "data-i": r.i, disabled: busy !== null, onClick: () => go(r.i), children: busy === r.i ? "恢复中…" : "恢复" })
      ] }, r.i))
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-modal-acts", children: /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-hg-r-close": true, onClick: () => onClose(null), children: "关闭" }) })
  ] });
}
export {
  RecoverModal
};
