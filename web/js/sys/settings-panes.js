// 转译产物：源是同目录的 settings-panes.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { SET_SECTIONS, TK_OPTIONS, HK_ROWS } from "./settings-pure.js";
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
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, id: "assocPane", children: [
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "assocCardTop", children: [
      /* @__PURE__ */ jsxs("div", { className: "tk-row", style: { marginBottom: 2 }, children: [
        /* @__PURE__ */ jsx("span", { className: "tk-title", style: { margin: 0 }, children: "文件关联" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", id: "assocSum" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "assocAll", style: { flexShrink: 0, padding: "2px 9px", fontSize: 11 }, children: "全部接管" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "assocRestoreAll", style: { flexShrink: 0, padding: "2px 9px", fontSize: 11 }, children: "全部还原" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "assocHint", children: "双击这类文件用本工具打开；只改当前用户注册表，可还原" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "assocCardOn", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "已接管" }),
      /* @__PURE__ */ jsx("div", { className: "assoc-chips", id: "assocOn", children: /* @__PURE__ */ jsx("span", { className: "dd-sub", children: "加载中…" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "assocCardOff", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "未接管" }),
      /* @__PURE__ */ jsx("div", { className: "assoc-chips", id: "assocOff" })
    ] })
  ] });
}
function TermPane() {
  const ref = useRef(null);
  useBind(ref, bindTermPane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, id: "tkPane", children: [
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "tkCardTerm", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "终端" }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "字号" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost tk-step", id: "tkFontOut", title: "缩小", children: "－" }),
        /* @__PURE__ */ jsx("span", { id: "tkFontVal", className: "tk-num", children: "13 px" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost tk-step", id: "tkFontIn", title: "放大", children: "＋" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", children: "10–24px" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost tk-reset", id: "tkFontReset", title: "恢复 13px", children: "恢复 13px" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "右键行为" }),
        /* @__PURE__ */ jsx("span", { className: "tk-seg", id: "tkRight", children: TK_OPTIONS.map((o, i) => /* @__PURE__ */ jsx("button", { type: "button", className: (i === 0 ? "tk-seg-on" : "") + " tk-seg-b", "data-v": o.v, title: o.d, children: o.s }, o.v)) })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "选中复制" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", children: "选中文本松开鼠标即复制（PuTTY 风格）" }),
        /* @__PURE__ */ jsx("label", { className: "tk-sw", children: /* @__PURE__ */ jsx("input", { type: "checkbox", id: "tkAutoCopy" }) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "tkCardPerf", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "性能与窗口" }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "CPU 优先" }),
        /* @__PURE__ */ jsx("span", { className: "tk-seg", id: "stBoostRow" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row tk-indent", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-desc", children: "同时切换 Windows 高性能电源计划（关闭或退出时还原）" }),
        /* @__PURE__ */ jsx("label", { className: "tk-sw", children: /* @__PURE__ */ jsx("input", { type: "checkbox", id: "stBoostPower" }) })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "无 GPU 加速" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", children: "虚机 / 远程桌面建议开（动画降帧）" }),
        /* @__PURE__ */ jsx("label", { className: "tk-sw", children: /* @__PURE__ */ jsx("input", { type: "checkbox", id: "tkNoGpuToggle" }) })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "关闭行为" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", children: "点窗口 ✕ 最小化到系统托盘" }),
        /* @__PURE__ */ jsx("label", { className: "tk-sw", children: /* @__PURE__ */ jsx("input", { type: "checkbox", id: "tkCloseToTray" }) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "tkCardKeys", children: [
      /* @__PURE__ */ jsxs("div", { className: "tk-row", style: { marginBottom: 8 }, children: [
        /* @__PURE__ */ jsx("span", { className: "tk-title", style: { margin: 0 }, children: "快捷键" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", style: { flex: 1 }, title: "点键位框 → 按新组合键即生效（Esc 取消）；冲突会标红", children: "点键位框录制新键 · 冲突标红" }),
        /* @__PURE__ */ jsx("input", { className: "tk-filter", id: "tkFilter", autoComplete: "off", spellCheck: false, placeholder: "筛选动作 / 键位…" })
      ] }),
      /* @__PURE__ */ jsxs("div", { id: "tkKeyList", children: [
        /* @__PURE__ */ jsx("div", { className: "tk-grp", children: "搜索与截图" }),
        HK_ROWS.filter((r) => r.g === "搜索与截图").map((r) => /* @__PURE__ */ jsxs("div", { className: "tk-krow", "data-hk": r.k, children: [
          /* @__PURE__ */ jsx("span", { className: "tk-kname", children: r.name }),
          /* @__PURE__ */ jsx("span", { className: "tk-desc", children: r.desc }),
          /* @__PURE__ */ jsx("button", { type: "button", className: "tk-keybtn", "data-hkbtn": r.k }),
          r.k === "snip" ? /* @__PURE__ */ jsx("button", { type: "button", className: "tk-iconbtn", "data-hkclr": r.k, title: "清空 = 禁用", children: "✕" }) : /* @__PURE__ */ jsx("button", { type: "button", className: "tk-iconbtn", "data-hkdef": r.k, title: "恢复默认", children: "↺" })
        ] }, r.k)),
        /* @__PURE__ */ jsx("div", { className: "tk-grp", children: "代码跳转" }),
        HK_ROWS.filter((r) => r.g === "代码跳转").map((r) => /* @__PURE__ */ jsxs("div", { className: "tk-krow", "data-hk": r.k, children: [
          /* @__PURE__ */ jsx("span", { className: "tk-kname", children: r.name }),
          /* @__PURE__ */ jsx("span", { className: "tk-desc", children: /* @__PURE__ */ jsx("span", { className: "tk-conf", "data-hkconf": r.k }) }),
          /* @__PURE__ */ jsx("button", { type: "button", className: "tk-keybtn", "data-hkbtn": r.k }),
          /* @__PURE__ */ jsx("button", { type: "button", className: "tk-iconbtn", "data-hkdef": r.k, title: "恢复默认", children: "↺" })
        ] }, r.k))
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-fixed", children: [
        /* @__PURE__ */ jsx("div", { className: "tk-fixed-t", children: "固定不变（不可改）" }),
        /* @__PURE__ */ jsxs("div", { className: "tk-fixed-list", children: [
          /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx("code", { children: "Ctrl+C" }),
            "复制选中 / 发 ^C"
          ] }),
          /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx("code", { children: "Ctrl+V" }),
            "粘贴"
          ] }),
          /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx("code", { children: "Shift+右键" }),
            "粘贴"
          ] }),
          /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx("code", { children: "Ctrl+右键" }),
            "弹菜单"
          ] }),
          /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx("code", { children: "Ctrl+S" }),
            "保存"
          ] }),
          /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx("code", { children: "Ctrl+= / - / 0" }),
            "终端字号"
          ] })
        ] })
      ] })
    ] })
  ] });
}
function AppearancePane() {
  const ref = useRef(null);
  useBind(ref, bindAppearancePane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, id: "apPane", children: [
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "apCardUi", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "界面" }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "缩放" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost tk-step", id: "apZoomOut", title: "缩小", children: "－" }),
        /* @__PURE__ */ jsx("span", { id: "apZoomVal", className: "tk-num", children: "100%" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost tk-step", id: "apZoomIn", title: "放大", children: "＋" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", children: "80%–130%" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost tk-reset", id: "apZoomReset", title: "恢复 100%", children: "恢复 100%" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "Tab 模式" }),
        /* @__PURE__ */ jsxs("span", { className: "tk-seg", id: "apTabSeg", children: [
          /* @__PURE__ */ jsx("button", { type: "button", className: "tk-seg-b", id: "apTabFlat", "data-m": "flat", title: "Chrome 式自动收缩，标签多时收窄", children: "平铺" }),
          /* @__PURE__ */ jsx("button", { type: "button", className: "tk-seg-b", id: "apTabDrawer", "data-m": "drawer", title: "同类 tab 收进一个抽屉，常用可右键固定", children: "分组抽屉" })
        ] }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", id: "apTabDesc", title: "平铺：标签多时自动收缩；分组抽屉：同类 tab 收进抽屉，常用可右键固定", children: "平铺：标签多时自动收缩" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "MD 预览" }),
        /* @__PURE__ */ jsx("div", { className: "dd-row", id: "stMdPvRow", style: { display: "flex", gap: 6, flexWrap: "wrap" } })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "tk-row", children: [
        /* @__PURE__ */ jsx("span", { className: "tk-kname", children: "性能模式" }),
        /* @__PURE__ */ jsx("span", { className: "tk-desc", title: "关闭过渡/循环动画与毛玻璃；动画卡顿请用终端设置里的「无GPU加速」", children: "关闭动画与毛玻璃" }),
        /* @__PURE__ */ jsx("label", { className: "tk-sw", children: /* @__PURE__ */ jsx("input", { type: "checkbox", id: "apPerfToggle" }) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "apCardStyle", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "界面风格" }),
      /* @__PURE__ */ jsx("div", { className: "set-style-row", id: "stStyleRow" }),
      /* @__PURE__ */ jsx("div", { className: "tk-desc", id: "apStyleDesc", style: { marginTop: 6 } })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "apCardTheme", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "配色主题" }),
      /* @__PURE__ */ jsx("div", { className: "set-theme-grid", id: "stThemeGrid" })
    ] })
  ] });
}
function UpdatePane() {
  const ref = useRef(null);
  useBind(ref, bindUpdatePane);
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, id: "upPane", children: [
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "upCardVer", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "当前版本" }),
      /* @__PURE__ */ jsx("div", { className: "dd-path", id: "upCur", children: "—" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "upCardCheck", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "检查更新" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "upUrl", className: "dd-input", spellCheck: false, placeholder: "http://发布者IP:8765/" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "upSaveUrl", children: "保存" }),
        /* @__PURE__ */ jsx("button", { className: "btn primary", id: "upCheck", children: "检查更新" })
      ] }),
      /* @__PURE__ */ jsx("div", { id: "upResult", className: "dd-msg", style: { margin: 0, minHeight: 0 } })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", "data-fx-srv": "", id: "upCardSrv", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "升级分发服务（仅发布者机器开启）" }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "upSrvInfo", style: { marginTop: 0 }, children: "状态获取中…" }),
      /* @__PURE__ */ jsx("div", { className: "dd-actions", style: { marginTop: 8 }, children: /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "upSrvToggle", children: "—" }) }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", children: "只读分发升级包供同事更新（8765 端口，首次开启请允许防火墙弹窗）。" }),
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
  return /* @__PURE__ */ jsxs("div", { className: "dd-body", ref, id: "ddPane", children: [
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "ddDir", children: [
      /* @__PURE__ */ jsxs("div", { className: "tk-row", style: { marginBottom: 8 }, children: [
        /* @__PURE__ */ jsx("span", { className: "tk-title", style: { margin: 0 }, children: "数据目录（日志 / 笔记 / 缓存）" }),
        /* @__PURE__ */ jsxs("button", { className: "btn ghost", id: "ddOpenCur", style: { flexShrink: 0, padding: "2px 8px", fontSize: 11 }, children: [
          /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }),
          " 打开当前目录"
        ] })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "ddNewPath", className: "dd-input", spellCheck: false, placeholder: "输入新目录并点「迁移」" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "ddPick", title: "浏览选择目录", children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }) }),
        /* @__PURE__ */ jsx("button", { className: "btn primary", id: "ddMigrate", disabled: true, children: "迁移" })
      ] }),
      /* @__PURE__ */ jsx("div", { id: "ddCheckMsg", className: "dd-msg", style: { margin: 0, minHeight: 0 } })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "ddDl", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "下载目录" }),
      /* @__PURE__ */ jsxs("div", { className: "dd-row", children: [
        /* @__PURE__ */ jsx("input", { autoComplete: "off", type: "text", id: "ddDlNew", className: "dd-input", spellCheck: false, placeholder: "留空 = 跟随数据目录" }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "ddDlPick", title: "浏览选择目录", children: /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }) }),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "ddDlApply", children: "应用" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "dd-sub", id: "ddDlStat", style: { wordBreak: "break-all" } }),
      /* @__PURE__ */ jsx("div", { id: "ddDlMsg", className: "dd-msg", style: { margin: 0, minHeight: 0 } })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "tk-card", id: "ddUsage", children: [
      /* @__PURE__ */ jsx("div", { className: "tk-title", children: "存储占用" }),
      /* @__PURE__ */ jsx("div", { id: "ddUsageBody", className: "dd-sub", style: { marginTop: 0 }, children: "统计中…" })
    ] })
  ] });
}
setApi.mountModal = mountSettingsModal;
export {
  SettingsModal,
  mountSettingsModal
};
