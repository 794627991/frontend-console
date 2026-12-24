// 转译产物：源是同目录的 bits.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { createContext, memo, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { ICO16 } from "../../core/icons.js";
import { interval } from "../../core/timers.js";
import { _hgModelArrow } from "../base.js";
import { clipChars, oneLine, teamNoteLine } from "./text.js";
const FlowCtx = createContext(null);
const useFlow = () => useContext(FlowCtx);
function usePress() {
  const { hooks } = useContext(FlowCtx);
  return useCallback((e) => hooks.press(e.currentTarget), [hooks]);
}
const Icon = memo(function Icon2({ n }) {
  return /* @__PURE__ */ jsx("i", { dangerouslySetInnerHTML: { __html: ICO16[n] || "" } });
});
const Html = memo(function Html2({ as: Tag = "span", html, ...rest }) {
  return /* @__PURE__ */ jsx(Tag, { ...rest, dangerouslySetInnerHTML: { __html: html || "" } });
});
function useNow(active, signal) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return void 0;
    setNow(Date.now());
    const id = interval(() => setNow(Date.now()), 1e3, signal);
    return () => clearInterval(id);
  }, [active, signal]);
  return now;
}
function useSource(src) {
  return useSyncExternalStore(src.subscribe, src.get, src.get);
}
const STILL = Object.freeze({ get: () => 0, subscribe: () => () => {
} });
const MarkRow = memo(function MarkRow2({ row }) {
  const k = row.mkind;
  const raw = String(row.text || "");
  let icon = "";
  let cls = "";
  let text = "";
  if (k === "renew") {
    icon = "refresh";
    text = oneLine(raw, 160) || "上下文压缩";
  } else if (k === "interrupted") {
    icon = "stop";
    cls = " stop";
    text = "已停止";
  } else if (k === "model_switched") {
    icon = "next";
    const t = _hgModelArrow(raw);
    text = "已切换模型" + (t ? " · " + oneLine(t, 80) : "");
  } else if (k === "sysnote" && row.skind === "team-note") {
    icon = "users";
    text = teamNoteLine(raw);
  }
  if (!icon) return null;
  return /* @__PURE__ */ jsxs("div", { className: "fl-mark" + cls, "data-row": "r" + row.rowId, title: clipChars(k === "model_switched" ? _hgModelArrow(raw) : raw, 8e3), children: [
    /* @__PURE__ */ jsx(Icon, { n: icon }),
    /* @__PURE__ */ jsx("span", { children: text })
  ] });
});
export {
  FlowCtx,
  Html,
  Icon,
  MarkRow,
  STILL,
  useFlow,
  useNow,
  usePress,
  useSource
};
