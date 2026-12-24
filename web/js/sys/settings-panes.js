// 转译产物：源是同目录的 settings-panes.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { SET_SECTIONS, TK_OPTIONS } from "./settings-pure.js";
import { showSection, closeSettingsPanel, setApi } from "./settings-ctl.js";
import { bindHelpPane, bindAssocPane, bindUpdatePane } from "./settings-misc-ctl.js";
import { bindTermPane } from "./settings-term-ctl.js";
import { bindAppearancePane } from "./settings-appearance-ctl.js";
import { bindDataPane } from "./settings-data-ctl.js";
import { ApiPane } from "./settings-api.js";
import { ResourcesPane } from "./settings-res.js";
function useBind(ref, fn) {
  useEffect(() => {
    if (ref.current) fn(ref.current);
    return () => {
      const c = ref.current && ref.current.__cleanup;
      if (typeof c === "function") {
        ref.current.__cleanup = null;
        c();
      }
    };
  }, []);
}
function Icon({ html }) {
  return /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: html } });
}
function SettingsModal({ store, onSection, onClose }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const sec = st.section === "reinstall" ? "resources" : st.section;
  let pane;
  if (sec === "appearance") pane = /* @__PURE__ */ jsx(AppearancePane, {});
  else if (sec === "api") pane = /* @__PURE__ */ jsx(ApiPane, {});
  else if (sec === "update") pane = /* @__PURE__ */ jsx(UpdatePane, {});
  else if (sec === "resources") pane = /* @__PURE__ */ jsx(ResourcesPane, {});
  else if (sec === "term") pane = /* @__PURE__ */ jsx(TermPane, {});
  else if (sec === "data") pane = /* @__PURE__ */ jsx(DataPane, {});
  else if (sec === "assoc") pane = /* @__PURE__ */ jsx(AssocPane, {});
  else if (sec === "help") pane = /* @__PURE__ */ jsx(HelpPane, { faq: st.faq });
  else pane = /* @__PURE__ */ jsx(AppearancePane, {});
  return /* @__PURE__ */ jsxs("div", { className: "box set-box", children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsxs("strong", { children: [
        /* @__PURE__ */ jsx(Icon, { html: ICO16.gear }),
        " 设置"
      ] }),
      /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "stClose", onClick: onClose, children: "✕" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "set-body", children: [
      /* @__PURE__ */ jsx("div", { className: "set-nav", id: "stNav", children: SET_SECTIONS.map((s) => /* @__PURE__ */ jsxs(
        "div",
        {
          className: "set-nav-item" + (s.id === sec ? " active" : ""),
          "data-sec": s.id,
          onClick: () => onSection(s.id),
          children: [
            /* @__PURE__ */ jsx("span", { className: "set-nav-icon", dangerouslySetInnerHTML: { __html: s.icon } }),
            /* @__PURE__ */ jsxs("div", { className: "set-nav-txt", children: [
              /* @__PURE__ */ jsx("div", { className: "name", children: s.name }),
              /* @__PURE__ */ jsx("div", { className: "desc", children: s.desc })
            ] })
          ]
        },
        s.id
      )) }),
      /* @__PURE__ */ jsx("div", { className: "set-pane", id: "stPane", children: pane })
    ] })
  ] });
}
function mountSettingsModal(host, store) {
  const root = createRoot(host);
  flushSync(() => root.render(/* @__PURE__ */ jsx(
    SettingsModal,
    {
      store,
      onSection: (id) => showSection(id),
      onClose: () => closeSettingsPanel()
    }
  )));
  return root;
}
function HelpPane({ faq }) {
  const ref = useRef(null);
  useBind(ref, bindHelpPane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsx("div", { className: "dd-label", children: "帮助文档" }),
    /* @__PURE__ */ jsx("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6 }, children: /* @__PURE__ */ jsxs("button", { className: "btn primary", id: "hpOpenReadme", children: [
      /* @__PURE__ */ jsx(Icon, { html: ICO16.book }),
      " 打开 README 使用手册"
    ] }) }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "工具内直接打开（markdown 渲染），含快速上手 / 全功能说明 / 常见问题。" }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 14 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "常见问题速查" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-sub", style: { marginTop: 6, lineHeight: 2 }, children: [
        "• 点 ✕ 程序没退出？——默认「关闭到托盘」，单击托盘图标唤出，右键托盘选退出才是真退（设置→终端设置可关）",
        /* @__PURE__ */ jsx("br", {}),
        "• 粘贴没反应？——任何程序复制的内容都能贴；多行会先弹确认框",
        /* @__PURE__ */ jsx("br", {}),
        "• 终端字号调不了？——焦点要在终端里，Ctrl + = / Ctrl + -",
        /* @__PURE__ */ jsx("br", {}),
        "• Telnet 别人连不上？——多数设备 telnet 只支持一个会话，设备固件限制",
        /* @__PURE__ */ jsx("br", {}),
        "• 日志在哪？——数据目录 serial_logs/（设置→数据目录可查/迁移）",
        /* @__PURE__ */ jsx("br", {}),
        "• 上下文显示 96% 但没压缩？——百分比只算已进入上下文的 token；容量卡里「生成中 +X」是估值，不计入",
        /* @__PURE__ */ jsx("br", {}),
        "• 会话列表丢了？——Claude 对话左栏「⟲ 恢复会话」从磁盘转写找回",
        /* @__PURE__ */ jsx("br", {}),
        (faq || []).map((t, i) => /* @__PURE__ */ jsxs("span", { children: [
          t,
          /* @__PURE__ */ jsx("br", {})
        ] }, i)),
        "• 代理切了不生效？——需重启 Claude Code 或开新会话"
      ] })
    ] })
  ] });
}
function AssocPane() {
  const ref = useRef(null);
  useBind(ref, bindAssocPane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsx("div", { className: "dd-label", children: "文件关联接管" }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "接管后双击文件用本工具打开；「还原」恢复系统默认。只改当前用户注册表，可逆。" }),
    /* @__PURE__ */ jsx("div", { className: "assoc-list", id: "assocList", children: "加载中…" }),
    /* @__PURE__ */ jsxs("div", { className: "dd-actions", style: { marginTop: 14 }, children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "assocAll", disabled: true, children: "全部接管" }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "assocRestoreAll", disabled: true, children: "全部还原" }),
      /* @__PURE__ */ jsx("span", { className: "dd-sub", id: "assocHint", style: { marginLeft: "auto" }, children: "若双击仍走旧程序：系统「打开方式→选择另一应用→始终」选一次本工具" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dd-note", children: "接管时备份各后缀原默认值，还原即恢复；全部还原后自动清理注册的 ProgId（不留残余）。工具升级/移动位置后再次接管即可刷新命令路径。" })
  ] });
}
function TermPane() {
  const ref = useRef(null);
  useBind(ref, bindTermPane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsx("div", { className: "dd-label", children: "终端设置" }),
    /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "字号与快捷键行为。改动立即生效并持久保存。" }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "终端字号" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: [
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "tkFontOut", title: "缩小", children: "－" }),
        /* @__PURE__ */ jsx("span", { id: "tkFontVal", style: { fontFamily: "var(--font-mono)", minWidth: 56, textAlign: "center" }, children: "13 px" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "tkFontIn", title: "放大", children: "＋" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "tkFontReset", title: "恢复 13px", children: "↺ 重置" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "10–24px，已开终端实时生效。快捷键：Ctrl+= 放大 / Ctrl+- 缩小 / Ctrl+0 恢复默认。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "右键行为" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", style: { marginTop: 6, display: "flex", flexDirection: "column", gap: 8 }, children: TK_OPTIONS.map((o) => /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "flex-start", gap: 8, cursor: "pointer" }, children: [
        /* @__PURE__ */ jsx("input", { type: "radio", name: "tkRight", value: o.v, style: { marginTop: 3 } }),
        /* @__PURE__ */ jsxs("span", { children: [
          /* @__PURE__ */ jsx("span", { style: { fontWeight: 600 }, children: o.n }),
          /* @__PURE__ */ jsx("br", {}),
          /* @__PURE__ */ jsx("span", { style: { color: "var(--muted)", fontSize: 12 }, children: o.d })
        ] })
      ] }, o.v)) })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "选中自动复制" }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 8, marginTop: 6, cursor: "pointer" }, children: [
        /* @__PURE__ */ jsx("input", { type: "checkbox", id: "tkAutoCopy" }),
        /* @__PURE__ */ jsx("span", { children: "鼠标选中终端文本后松开即自动复制（PuTTY 风格）" })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "固定快捷键（恒可用，不受上面配置影响）" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-sub", style: { marginTop: 4 }, children: [
        "Ctrl+C 复制选中 / 发 ^C 中断　·　Ctrl+V 粘贴",
        /* @__PURE__ */ jsx("br", {}),
        "Shift+右键 粘贴　·　Ctrl+右键 弹菜单（右键行为=ctrl_menu 时）　·　Ctrl+S 保存（编辑器）"
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "截图快捷键（全局）" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            autoComplete: "off",
            type: "text",
            id: "snipHk",
            spellCheck: false,
            readOnly: true,
            placeholder: "点击录制按键…",
            style: { flex: 1, fontFamily: "var(--font-mono)", padding: "6px 10px", border: "1px solid var(--border)", borderRadius: 6, background: "var(--bg-input)", color: "var(--fg)", cursor: "pointer" }
          }
        ),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "snipHkClear", title: "清空=禁用全局快捷键", children: "清除" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 4 }, children: "点击输入框后直接按想要的组合键即录制并生效（Esc 取消）。功能键 F1–F12 可单键；字母/数字键需带修饰（Ctrl/Alt/Shift/Win）。点「清除」禁用。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "搜索快捷键" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 4 }, children: "改键立即生效（热更新，无需重启）。文档内搜索=当前日志/编辑器/终端/十六进制查看的查找；全库笔记搜索=跨全部笔记与文本文件检索（Ctrl+点击双链不受影响）。" }),
      /* @__PURE__ */ jsx("div", { className: "dd-label", id: "docHkLabel", style: { marginTop: 10 }, children: "文档内搜索（ctrl+f）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: /* @__PURE__ */ jsx(
        "input",
        {
          autoComplete: "off",
          type: "text",
          id: "docHkInput",
          spellCheck: false,
          readOnly: true,
          placeholder: "点击录制按键…",
          style: { flex: 1, fontFamily: "var(--font-mono)", padding: "6px 10px", border: "1px solid var(--border)", borderRadius: 6, background: "var(--bg-input)", color: "var(--fg)", cursor: "pointer" }
        }
      ) }),
      /* @__PURE__ */ jsx("div", { className: "dd-label", id: "notesHkLabel", style: { marginTop: 10 }, children: "全库笔记搜索（ctrl+alt+f）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: /* @__PURE__ */ jsx(
        "input",
        {
          autoComplete: "off",
          type: "text",
          id: "notesHkInput",
          spellCheck: false,
          readOnly: true,
          placeholder: "点击录制按键…",
          style: { flex: 1, fontFamily: "var(--font-mono)", padding: "6px 10px", border: "1px solid var(--border)", borderRadius: 6, background: "var(--bg-input)", color: "var(--fg)", cursor: "pointer" }
        }
      ) }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 4 }, children: "录制与截图快捷键同款（Esc 取消）。两键请勿设成相同组合——撞车时全库搜索（页面捕获层）优先。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "CPU 优先" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", id: "stBoostRow", style: { display: "flex", gap: 6, marginTop: 6, flexWrap: "wrap" } }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", gap: 8, alignItems: "center", marginTop: 8, fontSize: 12, cursor: "pointer" }, children: [
        /* @__PURE__ */ jsx("input", { type: "checkbox", id: "stBoostPower" }),
        /* @__PURE__ */ jsxs("span", { children: [
          "同时切换 Windows 高性能电源计划",
          /* @__PURE__ */ jsx("span", { className: "dd-sub", style: { display: "block" }, children: "（改系统全局设置；关闭或退出工具时还原原计划。笔记本耗电增加）" })
        ] })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "工具与渲染进程提优先级，CPU 满载时界面不被挤压。标准档无感，高档激进。ormal。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "无GPU加速（虚拟机/远程桌面）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", style: { marginTop: 6 }, children: /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "tkNoGpuToggle", style: { width: "100%", textAlign: "left", padding: "8px 12px" } }) }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "动画降帧（虚机/远程桌面建议开）：补间 100ms、循环动画 16 帧/周期、关毛玻璃——动画照常动，帧账单降一个量级。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "代码跳转快捷键" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", id: "stNavKeysRow", style: { display: "flex", gap: 10, marginTop: 8, flexWrap: "wrap", alignItems: "flex-start" } }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "转到定义 / 查找引用 / 符号搜索（跨文件找函数）。点输入框按新键即生效。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "关闭行为" }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 8, marginTop: 6, cursor: "pointer" }, children: [
        /* @__PURE__ */ jsx("input", { type: "checkbox", id: "tkCloseToTray" }),
        /* @__PURE__ */ jsx("span", { children: "点击窗口 ✕ 时最小化到系统托盘（单击托盘图标唤出，右键托盘可退出）" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", style: { marginTop: 4 }, children: "取消勾选则点 ✕ 直接退出程序。" })
    ] }),
    /* @__PURE__ */ jsx("div", { style: { marginTop: 8 }, children: /* @__PURE__ */ jsx("button", { className: "btn primary", id: "tkSave", children: "保存" }) })
  ] });
}
function AppearancePane() {
  const ref = useRef(null);
  useBind(ref, bindAppearancePane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsx("div", { className: "dd-label", children: "界面风格" }),
    /* @__PURE__ */ jsx("div", { className: "set-style-row", id: "stStyleRow" }),
    /* @__PURE__ */ jsx("div", { className: "dd-note", children: "形态/质感维度（圆角·阴影·字体·装饰），叠加在配色之上即时生效；切风格自动带配套配色，之后仍可单独换色。" }),
    /* @__PURE__ */ jsx("div", { className: "dd-label", style: { marginTop: 10 }, children: "配色主题" }),
    /* @__PURE__ */ jsx("div", { className: "set-theme-grid", id: "stThemeGrid" }),
    /* @__PURE__ */ jsx("div", { className: "dd-note", children: "整窗即时换色（终端/编辑器/阅读面同步）；顶栏「换肤」按钮同样可用。" }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "界面缩放" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 8, marginTop: 6, alignItems: "center" }, children: [
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apZoomOut", title: "缩小", children: "－" }),
        /* @__PURE__ */ jsx("span", { id: "apZoomVal", style: { fontFamily: "var(--font-mono)", minWidth: 56, textAlign: "center" }, children: "100%" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apZoomIn", title: "放大", children: "＋" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apZoomReset", title: "恢复 100%", children: "↺ 重置" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "整个界面等比缩放（80%–130%）。也可用 Ctrl+= / Ctrl+- 调终端字号，Ctrl+0 全部恢复默认。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "外观性能模式（关毛玻璃）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", style: { marginTop: 6 }, children: /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "apPerfToggle", style: { width: "100%", textAlign: "left", padding: "8px 12px" } }) }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "只关毛玻璃。动画卡顿请开「无GPU加速」（终端设置页）。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "Tab 模式" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { display: "flex", gap: 6, marginTop: 6 }, children: [
        /* @__PURE__ */ jsx("button", { className: "btn ghost style-chip", id: "apTabFlat", style: { flex: 1 } }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost style-chip", id: "apTabDrawer", style: { flex: 1 } })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "平铺=Chrome 式自动收缩，标签多时收窄，全部标签都在右上的「全部标签」下拉里；抽屉=同类 tab 收进一个抽屉（点开选择），常用 tab 可右键固定常驻。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", style: { marginTop: 8 }, children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "MD 预览主题" }),
      /* @__PURE__ */ jsx("div", { className: "dd-row", id: "stMdPvRow", style: { display: "flex", gap: 6, marginTop: 6, flexWrap: "wrap" } }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "Markdown 预览面板的配色（独立于全局主题，随时可改）。" })
    ] })
  ] });
}
function UpdatePane() {
  const ref = useRef(null);
  useBind(ref, bindUpdatePane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "当前版本" }),
      /* @__PURE__ */ jsx("div", { className: "dd-path", id: "upCur", children: "—" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "upSrvState" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-form", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "升级服务器地址（发布者提供）" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "upUrl", className: "dd-input", spellCheck: false, placeholder: "http://发布者IP:8765/" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "upSaveUrl", children: "保存" }),
        /* @__PURE__ */ jsx("button", { className: "btn primary", id: "upCheck", children: "检查更新" })
      ] }),
      /* @__PURE__ */ jsx("div", { id: "upResult", className: "dd-msg" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-form", "data-fx-srv": "", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "升级分发服务（仅发布者机器开启）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "upSrvInfo", children: "状态获取中…" }),
      /* @__PURE__ */ jsx("div", { className: "dd-actions", style: { marginTop: 8 }, children: /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "upSrvToggle", children: "—" }) }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "本机 8765 端口只读分发版本包，供同事升级；首次开启请允许防火墙弹窗。同事填到他们的这个输入框即可。" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { marginTop: 10 }, children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "upPwd", className: "dd-input", spellCheck: false, placeholder: "Web 门户登录密码（空=默认 888888）", style: { flex: 1 } }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "upPwdSave", children: "改密码" })
      ] })
    ] })
  ] });
}
function DataPane() {
  const ref = useRef(null);
  useBind(ref, bindDataPane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, children: [
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "当前数据目录（日志 / 笔记 / 缓存）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-path", id: "ddCurPath", children: "—" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "ddCurStat" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", id: "ddUsage", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "存储占用" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "ddUsageBody", children: "统计中…" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-cur", id: "ddDl", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "下载目录（AI 浏览器与网页标签页的下载都存这里，不弹保存窗口）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-path", id: "ddDlPath", children: "—" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "ddDlStat" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", style: { marginTop: 8 }, children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "ddDlNew", className: "dd-input", spellCheck: false, placeholder: "留空 = 跟随数据目录" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "ddDlPick", title: "浏览选择目录", children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }) }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "ddDlApply", children: "应用" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-sub", children: [
        "默认跟随数据目录（",
        /* @__PURE__ */ jsx("span", { id: "ddDlDefault", style: { fontFamily: "var(--font-mono)" } }),
        "），随数据目录迁移。手动指定的目录工具只往里存、不提供清理。"
      ] }),
      /* @__PURE__ */ jsx("div", { id: "ddDlMsg", className: "dd-msg" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-form", children: [
      /* @__PURE__ */ jsx("div", { className: "dd-label", children: "修改到" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "ddNewPath", className: "dd-input", spellCheck: false, placeholder: "如 D:\\\\前端控制台" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "ddPick", title: "浏览选择目录", children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }) })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-sub", children: [
        "默认建议：",
        /* @__PURE__ */ jsx("span", { id: "ddDefault", style: { fontFamily: "var(--font-mono)" } }),
        "（数据跟工具目录走，备份工具目录即备份全部；endpoint/config 留 home）"
      ] }),
      /* @__PURE__ */ jsx("div", { id: "ddCheckMsg", className: "dd-msg" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "dd-actions", children: [
      /* @__PURE__ */ jsxs("button", { className: "btn ghost", id: "ddOpenCur", children: [
        /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }),
        " 打开当前目录"
      ] }),
      /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", id: "ddMigrate", disabled: true, children: "迁移数据" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "dd-note", id: "ddNote", children: "迁移规则：命令库与笔记逐文件严格校验（不完整即失败不切换）；日志尽力复制；缓存自动重建。完成后自动删除旧目录。" })
  ] });
}
setApi.mountModal = mountSettingsModal;
export {
  SettingsModal,
  mountSettingsModal
};
