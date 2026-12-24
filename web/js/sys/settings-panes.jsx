// 设置页各分区的 React 渲染层（一）：弹窗骨架与左导航、帮助、文件关联、终端设置、外观、
// 关于与升级、数据目录。交互与数据在各自的 *-ctl 模块里，组件只按静态结构画骨架，
// 控制器用 pane 根的 id 绑定事件与刷新动态区。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { SET_SECTIONS, TK_OPTIONS } from './settings-pure.js';
import { showSection, closeSettingsPanel, setApi } from './settings-ctl.js';
import { bindHelpPane, bindAssocPane, bindUpdatePane } from './settings-misc-ctl.js';
import { bindTermPane } from './settings-term-ctl.js';
import { bindAppearancePane } from './settings-appearance-ctl.js';
import { bindDataPane } from './settings-data-ctl.js';
import { ApiPane } from './settings-api.js';
import { ResourcesPane } from './settings-res.js';

function useBind(ref, fn) {
  useEffect(() => {
    if (ref.current) fn(ref.current);
    // 清理函数由控制器返回（分区卸载就停下定时器与文档监听）
    return () => { const c = ref.current && ref.current.__cleanup; if (typeof c === 'function') { ref.current.__cleanup = null; c(); } };
  }, []);
}

function Icon({ html }) {
  return <span dangerouslySetInnerHTML={{ __html: html }} />;
}

/** 设置弹窗：左导航 + 右内容区（分区切换时卸载重挂内容，等价旧实现的整块重建）。 */
export function SettingsModal({ store, onSection, onClose }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const sec = st.section === 'reinstall' ? 'resources' : st.section;
  let pane;
  if (sec === 'appearance') pane = <AppearancePane />;
  else if (sec === 'api') pane = <ApiPane />;
  else if (sec === 'update') pane = <UpdatePane />;
  else if (sec === 'resources') pane = <ResourcesPane />;
  else if (sec === 'term') pane = <TermPane />;
  else if (sec === 'data') pane = <DataPane />;
  else if (sec === 'assoc') pane = <AssocPane />;
  else if (sec === 'help') pane = <HelpPane faq={st.faq} />;
  else pane = <AppearancePane />;
  return (
    <div className="box set-box">
      <div className="head">
        <strong><Icon html={ICO16.gear} /> 设置</strong>
        <div className="head-actions"><button className="btn ghost icon-btn" id="stClose" onClick={onClose}>✕</button></div>
      </div>
      <div className="set-body">
        <div className="set-nav" id="stNav">
          {SET_SECTIONS.map((s) => (
            <div key={s.id} className={'set-nav-item' + (s.id === sec ? ' active' : '')} data-sec={s.id}
                 onClick={() => onSection(s.id)}>
              <span className="set-nav-icon" dangerouslySetInnerHTML={{ __html: s.icon }} />
              <div className="set-nav-txt"><div className="name">{s.name}</div><div className="desc">{s.desc}</div></div>
            </div>
          ))}
        </div>
        <div className="set-pane" id="stPane">{pane}</div>
      </div>
    </div>
  );
}

/** 往 host 里挂设置弹窗的 React 根（外壳控制器 settings-ctl.js 调）。返回 { unmount() }。 */
export function mountSettingsModal(host, store) {
  const root = createRoot(host);
  flushSync(() => root.render(<SettingsModal store={store}
    onSection={(id) => showSection(id)} onClose={() => closeSettingsPanel()} />));
  return root;
}

// ---- 帮助 ----
function HelpPane({ faq }) {
  const ref = useRef(null);
  useBind(ref, bindHelpPane);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-label">帮助文档</div>
      <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6 }}>
        <button className="btn primary" id="hpOpenReadme"><Icon html={ICO16.book} /> 打开 README 使用手册</button>
      </div>
      <div className="dd-sub">工具内直接打开（markdown 渲染），含快速上手 / 全功能说明 / 常见问题。</div>
      <div className="dd-cur" style={{ marginTop: 14 }}>
        <div className="dd-label">常见问题速查</div>
        <div className="dd-sub" style={{ marginTop: 6, lineHeight: 2 }}>
          • 点 ✕ 程序没退出？——默认「关闭到托盘」，单击托盘图标唤出，右键托盘选退出才是真退（设置→终端设置可关）<br />
          • 粘贴没反应？——任何程序复制的内容都能贴；多行会先弹确认框<br />
          • 终端字号调不了？——焦点要在终端里，Ctrl + = / Ctrl + -<br />
          • Telnet 别人连不上？——多数设备 telnet 只支持一个会话，设备固件限制<br />
          • 日志在哪？——数据目录 serial_logs/（设置→数据目录可查/迁移）<br />
          • 上下文显示 96% 但没压缩？——百分比只算已进入上下文的 token；容量卡里「生成中 +X」是估值，不计入<br />
          • 会话列表丢了？——Claude 对话左栏「⟲ 恢复会话」从磁盘转写找回<br />
          {(faq || []).map((t, i) => <span key={i}>{t}<br /></span>)}
          • 代理切了不生效？——需重启 Claude Code 或开新会话
        </div>
      </div>
    </div>
  );
}

// ---- 文件关联 ----
function AssocPane() {
  const ref = useRef(null);
  useBind(ref, bindAssocPane);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-label">文件关联接管</div>
      <div className="dd-sub">接管后双击文件用本工具打开；「还原」恢复系统默认。只改当前用户注册表，可逆。</div>
      <div className="assoc-list" id="assocList">加载中…</div>
      <div className="dd-actions" style={{ marginTop: 14 }}>
        <button className="btn ghost" id="assocAll" disabled>全部接管</button>
        <button className="btn ghost" id="assocRestoreAll" disabled>全部还原</button>
        <span className="dd-sub" id="assocHint" style={{ marginLeft: 'auto' }}>若双击仍走旧程序：系统「打开方式→选择另一应用→始终」选一次本工具</span>
      </div>
      <div className="dd-note">接管时备份各后缀原默认值，还原即恢复；全部还原后自动清理注册的 ProgId（不留残余）。工具升级/移动位置后再次接管即可刷新命令路径。</div>
    </div>
  );
}

// ---- 终端设置 ----
function TermPane() {
  const ref = useRef(null);
  useBind(ref, bindTermPane);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-label">终端设置</div>
      <div className="dd-sub">字号与快捷键行为。改动立即生效并持久保存。</div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">终端字号</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <button className="btn ghost" id="tkFontOut" title="缩小">－</button>
          <span id="tkFontVal" style={{ fontFamily: 'var(--font-mono)', minWidth: 56, textAlign: 'center' }}>13 px</span>
          <button className="btn ghost" id="tkFontIn" title="放大">＋</button>
          <button className="btn ghost" id="tkFontReset" title="恢复 13px">↺ 重置</button>
        </div>
        <div className="dd-sub">10–24px，已开终端实时生效。快捷键：Ctrl+= 放大 / Ctrl+- 缩小 / Ctrl+0 恢复默认。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">右键行为</div>
        <div className="dd-row" style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 8 }}>
          {TK_OPTIONS.map((o) => (
            <label key={o.v} style={{ display: 'flex', alignItems: 'flex-start', gap: 8, cursor: 'pointer' }}>
              <input type="radio" name="tkRight" value={o.v} style={{ marginTop: 3 }} />
              <span><span style={{ fontWeight: 600 }}>{o.n}</span><br /><span style={{ color: 'var(--muted)', fontSize: 12 }}>{o.d}</span></span>
            </label>
          ))}
        </div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">选中自动复制</div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6, cursor: 'pointer' }}>
          <input type="checkbox" id="tkAutoCopy" />
          <span>鼠标选中终端文本后松开即自动复制（PuTTY 风格）</span>
        </label>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">固定快捷键（恒可用，不受上面配置影响）</div>
        <div className="dd-sub" style={{ marginTop: 4 }}>
          Ctrl+C 复制选中 / 发 ^C 中断　·　Ctrl+V 粘贴<br />
          Shift+右键 粘贴　·　Ctrl+右键 弹菜单（右键行为=ctrl_menu 时）　·　Ctrl+S 保存（编辑器）
        </div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">截图快捷键（全局）</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <input autoComplete="off" type="text" id="snipHk" spellCheck={false} readOnly placeholder="点击录制按键…"
                 style={{ flex: 1, fontFamily: 'var(--font-mono)', padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--bg-input)', color: 'var(--fg)', cursor: 'pointer' }} />
          <button className="btn ghost" id="snipHkClear" title="清空=禁用全局快捷键">清除</button>
        </div>
        <div className="dd-sub" style={{ marginTop: 4 }}>点击输入框后直接按想要的组合键即录制并生效（Esc 取消）。功能键 F1–F12 可单键；字母/数字键需带修饰（Ctrl/Alt/Shift/Win）。点「清除」禁用。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">搜索快捷键</div>
        <div className="dd-sub" style={{ marginTop: 4 }}>改键立即生效（热更新，无需重启）。文档内搜索=当前日志/编辑器/终端/十六进制查看的查找；全库笔记搜索=跨全部笔记与文本文件检索（Ctrl+点击双链不受影响）。</div>
        <div className="dd-label" id="docHkLabel" style={{ marginTop: 10 }}>文档内搜索（ctrl+f）</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <input autoComplete="off" type="text" id="docHkInput" spellCheck={false} readOnly placeholder="点击录制按键…"
                 style={{ flex: 1, fontFamily: 'var(--font-mono)', padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--bg-input)', color: 'var(--fg)', cursor: 'pointer' }} />
        </div>
        <div className="dd-label" id="notesHkLabel" style={{ marginTop: 10 }}>全库笔记搜索（ctrl+alt+f）</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <input autoComplete="off" type="text" id="notesHkInput" spellCheck={false} readOnly placeholder="点击录制按键…"
                 style={{ flex: 1, fontFamily: 'var(--font-mono)', padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--bg-input)', color: 'var(--fg)', cursor: 'pointer' }} />
        </div>
        <div className="dd-sub" style={{ marginTop: 4 }}>录制与截图快捷键同款（Esc 取消）。两键请勿设成相同组合——撞车时全库搜索（页面捕获层）优先。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">CPU 优先</div>
        <div className="dd-row" id="stBoostRow" style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}></div>
        <label style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8, fontSize: 12, cursor: 'pointer' }}>
          <input type="checkbox" id="stBoostPower" />
          <span>同时切换 Windows 高性能电源计划<span className="dd-sub" style={{ display: 'block' }}>（改系统全局设置；关闭或退出工具时还原原计划。笔记本耗电增加）</span></span>
        </label>
        <div className="dd-sub">工具与渲染进程提优先级，CPU 满载时界面不被挤压。标准档无感，高档激进。ormal。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">无GPU加速（虚拟机/远程桌面）</div>
        <div className="dd-row" style={{ marginTop: 6 }}>
          <button className="btn ghost" id="tkNoGpuToggle" style={{ width: '100%', textAlign: 'left', padding: '8px 12px' }}></button>
        </div>
        <div className="dd-sub">动画降帧（虚机/远程桌面建议开）：补间 100ms、循环动画 16 帧/周期、关毛玻璃——动画照常动，帧账单降一个量级。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">代码跳转快捷键</div>
        <div className="dd-row" id="stNavKeysRow" style={{ display: 'flex', gap: 10, marginTop: 8, flexWrap: 'wrap', alignItems: 'flex-start' }}></div>
        <div className="dd-sub">转到定义 / 查找引用 / 符号搜索（跨文件找函数）。点输入框按新键即生效。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">关闭行为</div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6, cursor: 'pointer' }}>
          <input type="checkbox" id="tkCloseToTray" />
          <span>点击窗口 ✕ 时最小化到系统托盘（单击托盘图标唤出，右键托盘可退出）</span>
        </label>
        <div className="dd-sub" style={{ marginTop: 4 }}>取消勾选则点 ✕ 直接退出程序。</div>
      </div>
      <div style={{ marginTop: 8 }}>
        <button className="btn primary" id="tkSave">保存</button>
      </div>
    </div>
  );
}

// ---- 外观 ----
function AppearancePane() {
  const ref = useRef(null);
  useBind(ref, bindAppearancePane);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-label">界面风格</div>
      <div className="set-style-row" id="stStyleRow"></div>
      <div className="dd-note">形态/质感维度（圆角·阴影·字体·装饰），叠加在配色之上即时生效；切风格自动带配套配色，之后仍可单独换色。</div>
      <div className="dd-label" style={{ marginTop: 10 }}>配色主题</div>
      <div className="set-theme-grid" id="stThemeGrid"></div>
      <div className="dd-note">整窗即时换色（终端/编辑器/阅读面同步）；顶栏「换肤」按钮同样可用。</div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">界面缩放</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <button className="btn ghost" id="apZoomOut" title="缩小">－</button>
          <span id="apZoomVal" style={{ fontFamily: 'var(--font-mono)', minWidth: 56, textAlign: 'center' }}>100%</span>
          <button className="btn ghost" id="apZoomIn" title="放大">＋</button>
          <button className="btn ghost" id="apZoomReset" title="恢复 100%">↺ 重置</button>
        </div>
        <div className="dd-sub">整个界面等比缩放（80%–130%）。也可用 Ctrl+= / Ctrl+- 调终端字号，Ctrl+0 全部恢复默认。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">外观性能模式（关毛玻璃）</div>
        <div className="dd-row" style={{ marginTop: 6 }}>
          <button className="btn ghost" id="apPerfToggle" style={{ width: '100%', textAlign: 'left', padding: '8px 12px' }}></button>
        </div>
        <div className="dd-sub">只关毛玻璃。动画卡顿请开「无GPU加速」（终端设置页）。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">Tab 模式</div>
        <div className="dd-row" style={{ display: 'flex', gap: 6, marginTop: 6 }}>
          <button className="btn ghost style-chip" id="apTabFlat" style={{ flex: 1 }}></button>
          <button className="btn ghost style-chip" id="apTabDrawer" style={{ flex: 1 }}></button>
        </div>
        <div className="dd-sub">平铺=Chrome 式自动收缩，标签多时收窄，全部标签都在右上的「全部标签」下拉里；抽屉=同类 tab 收进一个抽屉（点开选择），常用 tab 可右键固定常驻。</div>
      </div>
      <div className="dd-cur" style={{ marginTop: 8 }}>
        <div className="dd-label">MD 预览主题</div>
        <div className="dd-row" id="stMdPvRow" style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}></div>
        <div className="dd-sub">Markdown 预览面板的配色（独立于全局主题，随时可改）。</div>
      </div>
    </div>
  );
}

// ---- 关于与升级 ----
function UpdatePane() {
  const ref = useRef(null);
  useBind(ref, bindUpdatePane);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-cur">
        <div className="dd-label">当前版本</div>
        <div className="dd-path" id="upCur">—</div>
        <div className="dd-sub" id="upSrvState"></div>
      </div>
      <div className="dd-form">
        <div className="dd-label">升级服务器地址（发布者提供）</div>
        <div className="dd-row">
          <input autoComplete="off" type="text" id="upUrl" className="dd-input" spellCheck={false} placeholder="http://发布者IP:8765/" />
          <button className="btn ghost" id="upSaveUrl">保存</button>
          <button className="btn primary" id="upCheck">检查更新</button>
        </div>
        <div id="upResult" className="dd-msg"></div>
      </div>
      <div className="dd-form" data-fx-srv="">
        <div className="dd-label">升级分发服务（仅发布者机器开启）</div>
        <div className="dd-sub" id="upSrvInfo">状态获取中…</div>
        <div className="dd-actions" style={{ marginTop: 8 }}>
          <button className="btn ghost" id="upSrvToggle">—</button>
        </div>
        <div className="dd-sub">本机 8765 端口只读分发版本包，供同事升级；首次开启请允许防火墙弹窗。同事填到他们的这个输入框即可。</div>
        <div className="dd-row" style={{ marginTop: 10 }}>
          <input autoComplete="off" type="text" id="upPwd" className="dd-input" spellCheck={false} placeholder="Web 门户登录密码（空=默认 888888）" style={{ flex: 1 }} />
          <button className="btn ghost" id="upPwdSave">改密码</button>
        </div>
      </div>
    </div>
  );
}

// ---- 数据目录 ----
function DataPane() {
  const ref = useRef(null);
  useBind(ref, bindDataPane);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-cur">
        <div className="dd-label">当前数据目录（日志 / 笔记 / 缓存）</div>
        <div className="dd-path" id="ddCurPath">—</div>
        <div className="dd-sub" id="ddCurStat"></div>
      </div>
      <div className="dd-cur" id="ddUsage">
        <div className="dd-label">存储占用</div>
        <div className="dd-sub" id="ddUsageBody">统计中…</div>
      </div>
      <div className="dd-cur" id="ddDl">
        <div className="dd-label">下载目录（AI 浏览器与网页标签页的下载都存这里，不弹保存窗口）</div>
        <div className="dd-path" id="ddDlPath">—</div>
        <div className="dd-sub" id="ddDlStat"></div>
        <div className="dd-row" style={{ marginTop: 8 }}>
          <input autoComplete="off" type="text" id="ddDlNew" className="dd-input" spellCheck={false} placeholder="留空 = 跟随数据目录" />
          <button className="btn ghost icon-btn" id="ddDlPick" title="浏览选择目录"><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /></button>
          <button className="btn ghost" id="ddDlApply">应用</button>
        </div>
        <div className="dd-sub">默认跟随数据目录（<span id="ddDlDefault" style={{ fontFamily: 'var(--font-mono)' }}></span>），随数据目录迁移。手动指定的目录工具只往里存、不提供清理。</div>
        <div id="ddDlMsg" className="dd-msg"></div>
      </div>
      <div className="dd-form">
        <div className="dd-label">修改到</div>
        <div className="dd-row">
          <input autoComplete="off" type="text" id="ddNewPath" className="dd-input" spellCheck={false} placeholder="如 D:\\前端控制台" />
          <button className="btn ghost icon-btn" id="ddPick" title="浏览选择目录"><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /></button>
        </div>
        <div className="dd-sub">默认建议：<span id="ddDefault" style={{ fontFamily: 'var(--font-mono)' }}></span>（数据跟工具目录走，备份工具目录即备份全部；endpoint/config 留 home）</div>
        <div id="ddCheckMsg" className="dd-msg"></div>
      </div>
      <div className="dd-actions">
        <button className="btn ghost" id="ddOpenCur"><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /> 打开当前目录</button>
        <span style={{ flex: 1 }}></span>
        <button className="btn primary" id="ddMigrate" disabled>迁移数据</button>
      </div>
      <div className="dd-note" id="ddNote">迁移规则：命令库与笔记逐文件严格校验（不完整即失败不切换）；日志尽力复制；缓存自动重建。完成后自动删除旧目录。</div>
    </div>
  );
}

setApi.mountModal = mountSettingsModal;
