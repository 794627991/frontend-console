// 转译产物：源是同目录的 sense-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useLayoutEffect, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { connections } from "../core/util.js";
import { switchTab } from "../core/tabs.js";
import { onSenseLine, senseLines } from "../core/sense.js";
import { createStore } from "../core/store.js";
const MAX_ROWS = 50;
const _senseStore = createStore({ lines: [], filter: "ALL" });
function kwClassOf(text) {
  const t = text.toLowerCase();
  if (/\b(error|fail|panic|fatal|denied|refused|abort|crash|oom|killed)\b/.test(t)) return "kw-error";
  if (/\b(warn|warning|deprecated|timeout|retry|overflow)\b/.test(t)) return "kw-warning";
  if (/\b(info|notice|starting|started|stopped|detected|ready)\b/.test(t)) return "kw-info";
  return "";
}
function Chips() {
  const { lines, filter } = useSyncExternalStore(_senseStore.subscribe, _senseStore.get, _senseStore.get);
  const ports = ["ALL", ...new Set(lines.map((l) => l.port))];
  return ports.map((p) => /* @__PURE__ */ jsx(
    "span",
    {
      className: "chip" + (p === filter ? " active" : ""),
      "data-port": p,
      onClick: () => _senseStore.set({ filter: p }),
      children: p === "ALL" ? "全部" : p
    },
    p
  ));
}
function Lines() {
  const { lines, filter } = useSyncExternalStore(_senseStore.subscribe, _senseStore.get, _senseStore.get);
  const shown = filter === "ALL" ? lines : lines.filter((l) => l.port === filter);
  const recent = shown.slice(-MAX_ROWS);
  useLayoutEffect(() => {
    const el = document.getElementById("senseList");
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines, filter]);
  return recent.map((it, i) => /* @__PURE__ */ jsxs(
    "div",
    {
      className: ("sense-line " + kwClassOf(it.text || "")).trim(),
      "data-port": it.port,
      onClick: () => {
        if (connections[it.port]) switchTab(it.port);
      },
      children: [
        /* @__PURE__ */ jsxs("span", { className: "port-tag", children: [
          "[",
          it.port,
          "]"
        ] }),
        (it.text || "").slice(0, 200)
      ]
    },
    i
  ));
}
function renderSense() {
  _senseStore.set({ lines: senseLines().slice() });
}
function mount() {
  const f = document.getElementById("senseFilter");
  const l = document.getElementById("senseList");
  if (!f || !l) return;
  createRoot(f).render(/* @__PURE__ */ jsx(Chips, {}));
  createRoot(l).render(/* @__PURE__ */ jsx(Lines, {}));
}
mount();
renderSense();
onSenseLine(renderSense);
export {
  kwClassOf,
  renderSense
};
