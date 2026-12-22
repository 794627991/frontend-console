// 转译产物：源是同目录的 cards.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { memo, useContext, useEffect, useMemo, useRef, useState } from "react";
import { guard } from "../../core/guard.js";
import { _UI } from "../base.js";
import { useUi } from "../useui.js";
import { FlowCtx, Icon } from "./bits.js";
import { buildCards, changedFromRows, resolveVisibleCards, settledCached, settledKnown, turnText } from "./cardrefs.js";
const CARD_ICONS = {
  markdown: "note",
  docx: "file",
  xlsx: "chart",
  pptx: "layers",
  pdf: "book",
  image: "eye"
};
function checkPath(path) {
  return fetch("/api/doc/stat?path=" + encodeURIComponent(path)).then((r) => r.json()).then((j) => {
    if (!j || typeof j.ok !== "boolean") throw new Error("存在性查询没有给出结论");
    return j.ok;
  });
}
function openCard(hooks, path) {
  const fn = hooks && hooks.openDoc;
  if (!fn) return;
  try {
    fn(path);
  } catch (e) {
    console.error("[flow] 打开附件出错", e);
  }
}
const PreviewCards = memo(function PreviewCards2({ unit }) {
  const { hooks, signal } = useContext(FlowCtx);
  const dir = useUi(_UI, "hdrCwd") || "";
  const cards = useMemo(() => buildCards({
    text: turnText(unit.rows),
    cwd: dir,
    changed: changedFromRows(unit.rows, dir)
  }), [unit.rows, dir]);
  const g = useRef(null);
  if (!g.current) g.current = guard(signal);
  const [visible, setVisible] = useState(() => settledKnown(cards) || settledCached(cards) || []);
  useEffect(() => {
    if (!cards.length) {
      setVisible([]);
      return;
    }
    const settled = settledKnown(cards);
    if (settled) {
      setVisible(settled);
      return;
    }
    const ticket = g.current.claim();
    resolveVisibleCards(cards, checkPath).then((v) => {
      if (g.current.live(ticket)) setVisible(v);
    }, () => {
      if (g.current.live(ticket)) setVisible([]);
    });
  }, [cards]);
  if (!visible || !visible.length) return null;
  return /* @__PURE__ */ jsx("div", { className: "fl-acards", "data-fl-acards": unit.key, children: visible.map((c) => /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "fl-acard",
      "data-fl-acard": encodeURIComponent(c.path),
      title: c.path,
      onClick: () => openCard(hooks, c.path),
      children: [
        /* @__PURE__ */ jsx("span", { className: "fl-acard-ico", children: /* @__PURE__ */ jsx(Icon, { n: CARD_ICONS[c.kind] || "file" }) }),
        /* @__PURE__ */ jsxs("span", { className: "fl-acard-body", children: [
          /* @__PURE__ */ jsx("span", { className: "fl-acard-title", children: c.title }),
          /* @__PURE__ */ jsx("span", { className: "fl-acard-sub", children: c.subtitle })
        ] }),
        /* @__PURE__ */ jsx("span", { className: "fl-acard-open", children: "打开" })
      ]
    },
    c.id
  )) });
});
export {
  PreviewCards,
  checkPath,
  openCard
};
