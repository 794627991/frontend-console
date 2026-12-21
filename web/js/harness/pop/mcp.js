// 转译产物：源是同目录的 mcp.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect } from "react";
import { useUi } from "../useui.js";
import { PopTitle } from "./items.js";
function McpPop({ store, on }) {
  const info = useUi(store, "mcpInfo");
  const sheet = useUi(store, "mcpSheet") || "tools";
  const tools = info ? info.tools : [];
  const calls = info ? info.calls : [];
  useEffect(() => {
    on.mcpPoll(true);
    return () => on.mcpPoll(false);
  }, [on]);
  const tab = (kind, label, count, attrs) => /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "mcp-sheet-tab" + (sheet === kind ? " active" : ""),
      "data-mcp-sheet": kind,
      onClick: () => on.mcpSheet(kind),
      children: [
        label,
        " ",
        /* @__PURE__ */ jsx("span", { className: "count", ...attrs, children: count })
      ]
    }
  );
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx(PopTitle, { children: "MCP" }),
    /* @__PURE__ */ jsxs("div", { className: "mcp-body", children: [
      /* @__PURE__ */ jsxs("div", { className: "mcp-head", children: [
        /* @__PURE__ */ jsx("span", { className: "dot" + (info && info.on ? " on" : ""), "data-mcp-dot": true }),
        /* @__PURE__ */ jsx("span", { "data-mcp-text": true, children: info ? info.on ? "MCP 后端运行中" : "MCP 后端未运行" : "检测中…" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "mcp-section", children: [
        /* @__PURE__ */ jsx("div", { className: "title", children: "后端地址" }),
        /* @__PURE__ */ jsx("div", { className: "mcp-mono", "data-mcp-url": true, children: info ? info.url : "—" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "mcp-sheets", children: [
        tab("tools", "工具", info ? tools.length : "", { "data-mcp-tools-n": "" }),
        tab("calls", "最近调用", info ? calls.length : 0, { "data-mcp-calls-n": "" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "mcp-sheet-pane" + (sheet === "tools" ? " active" : ""), "data-mcp-pane": "tools", children: /* @__PURE__ */ jsx("div", { className: "mcp-tools", "data-mcp-tools": true, children: !info ? "—" : tools.length ? tools.map((t) => /* @__PURE__ */ jsxs("div", { className: "mcp-tool", children: [
        /* @__PURE__ */ jsx("span", { className: "tname", children: t.name }),
        /* @__PURE__ */ jsx("span", { className: "tdesc", children: t.desc })
      ] }, t.name)) : /* @__PURE__ */ jsx("div", { className: "mcp-empty", children: "—" }) }) }),
      /* @__PURE__ */ jsx("div", { className: "mcp-sheet-pane" + (sheet === "calls" ? " active" : ""), "data-mcp-pane": "calls", children: /* @__PURE__ */ jsx("div", { className: "mcp-calls", "data-mcp-calls": true, children: !info ? "—" : calls.length ? calls.map((c, i) => /* @__PURE__ */ jsxs("div", { className: "mcp-call" + (c.ok ? " ok" : " fail"), children: [
        /* @__PURE__ */ jsx("span", { className: "ctime", children: c.ts }),
        /* @__PURE__ */ jsx("span", { className: "ctool", children: c.tool }),
        " ",
        /* @__PURE__ */ jsx("span", { className: "cargs", children: c.args })
      ] }, i)) : /* @__PURE__ */ jsx("div", { className: "mcp-empty", children: "暂无调用记录（Claude Code 调用 MCP 工具后会显示）" }) }) })
    ] })
  ] });
}
export {
  McpPop
};
