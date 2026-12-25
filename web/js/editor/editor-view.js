// 转译产物：源是同目录的 editor-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { editorShellApi } from "./editor-state.js";
editorShellApi.flush = (fn) => flushSync(fn);
const HIDE = { display: "none" };
const SHOW_FLEX = { display: "flex" };
const SHOW_BLOCK = { display: "block" };
const SLOT = { display: "contents" };
const ENC_OPTS = [
  ["", "编码：自动"],
  ["utf-8", "UTF-8"],
  ["gb2312", "GB2312"],
  ["gbk", "GBK"],
  ["gb18030", "GB18030"],
  ["big5", "Big5"],
  ["latin-1", "Latin-1"]
];
const LANG_OPTS = [
  ["", "语言：自动"],
  ["shell", "Shell"],
  ["python", "Python"],
  ["c", "C"],
  ["cpp", "C++"],
  ["javascript", "JavaScript"],
  ["typescript", "TypeScript"],
  ["json", "JSON"],
  ["yaml", "YAML"],
  ["xml", "XML"],
  ["html", "HTML"],
  ["css", "CSS"],
  ["sql", "SQL"],
  ["java", "Java"],
  ["rust", "Rust"],
  ["go", "Go"],
  ["bat", "Batch"],
  ["powershell", "PowerShell"],
  ["perl", "Perl"],
  ["ruby", "Ruby"],
  ["lua", "Lua"],
  ["markdown", "Markdown"],
  ["ini", "INI"],
  ["plaintext", "纯文本"]
];
const _icoObj = /* @__PURE__ */ new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) {
    o = { __html: h };
    _icoObj.set(h, o);
  }
  return o;
}
function EditorShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const hits = st.searchHits || [];
  return /* @__PURE__ */ jsxs("div", { className: "editor", children: [
    /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-ed-action": "save", title: "Ctrl+S", onClick: () => ctl.action("save"), children: [
        /* @__PURE__ */ jsx("span", { children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.save) }) }),
        " 保存"
      ] }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-ed-action": "saveas", title: "Ctrl+Shift+S", onClick: () => ctl.action("saveas"), children: "另存为…" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-ed-action": "rename", title: "给这个文件改名（标签页右键菜单里也有；标签看得见时双击标题也行）", onClick: () => ctl.action("rename"), children: "重命名" }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-ed-action": "search", title: "Ctrl+F 全局搜索（支持正则/排除）", onClick: () => ctl.action("search"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.search) }),
        " 搜索"
      ] }),
      /* @__PURE__ */ jsx("span", { "data-ed-slot": "mdmode", style: SLOT }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-ed-action": "outline", title: "显示/隐藏右侧大纲面板", onClick: () => ctl.action("outline"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.note) }),
        " 大纲"
      ] }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-ed-action": "links", title: "显示/隐藏双链面板（链入/链出/标签）", style: HIDE, onClick: () => ctl.action("links"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.link) }),
        " 链接"
      ] }),
      /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-ed-action": "exportmd", title: "导出为 Markdown（同目录同名 .md，图片相对路径）", style: HIDE, onClick: () => ctl.action("exportmd"), children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.download) }),
        " .md"
      ] }),
      /* @__PURE__ */ jsx("select", { name: "ed_enc", className: "lv-btn ed-enc-sel", "data-ed-enc": "", style: HIDE, title: "文件编码（切换后按所选编码重新读取；保存按当前编码回写）", defaultValue: "", children: ENC_OPTS.map(([v, t]) => /* @__PURE__ */ jsx("option", { value: v, children: t }, v)) }),
      /* @__PURE__ */ jsx("select", { name: "ed_mdtheme", className: "lv-btn ed-mdtheme-sel", "data-ed-mdtheme": "", style: HIDE, title: "预览/笔记配色（即时生效）", defaultValue: "" }),
      /* @__PURE__ */ jsx("select", { name: "ed_lang", className: "lv-btn ed-lang-sel", "data-ed-lang": "", style: HIDE, title: "语法高亮语言（覆盖按后缀自动判定；按文件路径记忆）", defaultValue: "", children: LANG_OPTS.map(([v, t]) => /* @__PURE__ */ jsx("option", { value: v, children: t }, v)) }),
      /* @__PURE__ */ jsx("span", { className: "lv-info", "data-ed-info": "" }),
      /* @__PURE__ */ jsx("span", { className: "ed-path", "data-ed-path": "", title: "" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "ed-main", children: [
      /* @__PURE__ */ jsxs("div", { className: "ed-outline", style: HIDE, children: [
        /* @__PURE__ */ jsxs("div", { className: "ed-outline-head", children: [
          "大纲",
          /* @__PURE__ */ jsxs("span", { className: "ed-outline-actions", style: HIDE, children: [
            /* @__PURE__ */ jsx("span", { className: "ed-outline-act", "data-act": "collapseAll", title: "全部折叠", children: "⤠" }),
            /* @__PURE__ */ jsx("span", { className: "ed-outline-act", "data-act": "expandAll", title: "全部展开", children: "⤡" })
          ] })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "ed-outline-list" }),
        /* @__PURE__ */ jsx("div", { className: "ed-outline-stats" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "ed-links", style: HIDE, children: [
        /* @__PURE__ */ jsxs("div", { className: "ed-links-head", children: [
          /* @__PURE__ */ jsx("span", { children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: icoObj(ICO16.link) }) }),
          " 链接"
        ] }),
        /* @__PURE__ */ jsx("div", { className: "ed-links-list" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "ed-scroll", children: /* @__PURE__ */ jsx("div", { className: "ed-holder" }) }),
      /* @__PURE__ */ jsx("div", { className: "ed-md-splitter", style: HIDE }),
      /* @__PURE__ */ jsx("div", { className: "ed-md-preview", style: HIDE, children: /* @__PURE__ */ jsx("div", { className: "md-preview-body" }) })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "term-search-splitter ed-search-splitter", style: st.searchOpen ? SHOW_BLOCK : HIDE, title: "拖动调节查找分栏高度" }),
    /* @__PURE__ */ jsxs("div", { className: "term-search-pane ed-search-pane", style: st.searchOpen ? SHOW_FLEX : HIDE, children: [
      /* @__PURE__ */ jsxs("div", { className: "term-search-head", children: [
        /* @__PURE__ */ jsx("input", { type: "text", name: "ed_search_q", className: "term-search-input ed-search-q", placeholder: "查找…（回车搜索，正则支持）", autoComplete: "off" }),
        /* @__PURE__ */ jsx("input", { type: "text", name: "ed_search_ex", className: "term-search-exclude ed-search-ex", placeholder: "排除（多个用 | 分隔，支持正则）", autoComplete: "off" }),
        /* @__PURE__ */ jsx("span", { className: "term-search-count ed-search-count", children: st.searchCount === "busy" ? /* @__PURE__ */ jsxs(Fragment, { children: [
          /* @__PURE__ */ jsx("span", { className: "spin", children: "✳" }),
          " 搜索中…"
        ] }) : st.searchCount || "" }),
        /* @__PURE__ */ jsx(
          "button",
          {
            className: "btn ghost term-search-collapse ed-search-collapse",
            title: "折叠分栏",
            onClick: () => ctl.toggleSearch(),
            children: st.searchOpen ? "▾" : "▴"
          }
        )
      ] }),
      /* @__PURE__ */ jsx("div", { className: "term-search-results ed-search-results", children: hits.length ? hits.map((l, i) => /* @__PURE__ */ jsxs(
        "div",
        {
          className: "hline" + (i === st.searchActive ? " active" : ""),
          "data-i": i,
          title: l.text,
          onClick: () => ctl.hitClick(i),
          children: [
            /* @__PURE__ */ jsx("span", { className: "hrow", children: l.line }),
            " ",
            l.text.length > 200 ? l.text.slice(0, 200) + "…" : l.text
          ]
        },
        i
      )) : st.searchDone ? /* @__PURE__ */ jsx("div", { style: { padding: "10px", color: "var(--muted)" }, children: "无命中" }) : null })
    ] })
  ] });
}
function mountEditorShell(host, store, ctl) {
  const root = createRoot(host);
  try {
    editorShellApi.flush(() => root.render(/* @__PURE__ */ jsx(EditorShell, { store, ctl })));
  } catch (e) {
    try {
      root.unmount();
    } catch (_) {
    }
    throw e;
  }
  return { root, unmount() {
    try {
      editorShellApi.flush(() => root.unmount());
    } catch (_) {
      try {
        root.unmount();
      } catch (_2) {
      }
    }
  } };
}
editorShellApi.mount = mountEditorShell;
export {
  EditorShell,
  mountEditorShell
};
