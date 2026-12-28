// 设置页各分区的 React 渲染层（一）：弹窗骨架与左导航、帮助、文件关联、终端设置、外观、
// 关于与升级、数据目录。交互与数据在各自的 *-ctl 模块里，组件只按静态结构画骨架，
// 控制器用 pane 根的 id 绑定事件与刷新动态区。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { SET_SECTIONS, TK_OPTIONS, HK_ROWS } from './settings-pure.js';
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
// 三段卡：总开关/批量操作 → 已接管列表 → 未接管列表（后缀胶囊一行排开，点一下切换接管/还原）
function AssocPane() {
  const ref = useRef(null);
  useBind(ref, bindAssocPane);
  return (
    <div className="dd-body" ref={ref} id="assocPane">
      <div className="tk-card" id="assocCardTop">
        <div className="tk-row" style={{ marginBottom: 2 }}>
          <span className="tk-title" style={{ margin: 0 }}>文件关联</span>
          <span className="tk-desc" id="assocSum"></span>
          <button className="btn ghost" id="assocAll" style={{ flexShrink: 0, padding: '2px 9px', fontSize: 11 }}>全部接管</button>
          <button className="btn ghost" id="assocRestoreAll" style={{ flexShrink: 0, padding: '2px 9px', fontSize: 11 }}>全部还原</button>
        </div>
        <div className="dd-sub" id="assocHint">双击这类文件用本工具打开；只改当前用户注册表，可还原</div>
      </div>
      <div className="tk-card" id="assocCardOn">
        <div className="tk-title">已接管</div>
        <div className="assoc-chips" id="assocOn"><span className="dd-sub">加载中…</span></div>
      </div>
      <div className="tk-card" id="assocCardOff">
        <div className="tk-title">未接管</div>
        <div className="assoc-chips" id="assocOff"></div>
      </div>
    </div>
  );
}

// ---- 终端设置 ----
// 三张卡按草稿排：终端（字号 / 右键行为 / 选中复制）→ 性能与窗口（CPU 优先 / 无GPU / 关闭到托盘）
// → 快捷键（一张统一表，点键位即录制即生效，冲突标红，改过的才有「恢复默认」）。控制器 settings-term-ctl.js。
function TermPane() {
  const ref = useRef(null);
  useBind(ref, bindTermPane);
  return (
    <div className="dd-body" ref={ref} id="tkPane">
      <div className="tk-card" id="tkCardTerm">
        <div className="tk-title">终端</div>
        <div className="tk-row">
          <span className="tk-kname">字号</span>
          <button className="btn ghost tk-step" id="tkFontOut" title="缩小">－</button>
          <span id="tkFontVal" className="tk-num">13 px</span>
          <button className="btn ghost tk-step" id="tkFontIn" title="放大">＋</button>
          <span className="tk-desc">10–24px</span>
          <button className="btn ghost tk-reset" id="tkFontReset" title="恢复 13px">恢复 13px</button>
        </div>
        <div className="tk-row">
          <span className="tk-kname">右键行为</span>
          <span className="tk-seg" id="tkRight">
            {TK_OPTIONS.map((o, i) => (
              <button key={o.v} type="button" className={(i === 0 ? 'tk-seg-on' : '') + ' tk-seg-b'} data-v={o.v} title={o.d}>{o.s}</button>
            ))}
          </span>
        </div>
        <div className="tk-row">
          <span className="tk-kname">选中复制</span>
          <span className="tk-desc">选中文本松开鼠标即复制（PuTTY 风格）</span>
          <label className="tk-sw"><input type="checkbox" id="tkAutoCopy" /></label>
        </div>
      </div>

      <div className="tk-card" id="tkCardPerf">
        <div className="tk-title">性能与窗口</div>
        <div className="tk-row">
          <span className="tk-kname">CPU 优先</span>
          <span className="tk-seg" id="stBoostRow"></span>
        </div>
        <div className="tk-row tk-indent">
          <span className="tk-desc">同时切换 Windows 高性能电源计划（关闭或退出时还原）</span>
          <label className="tk-sw"><input type="checkbox" id="stBoostPower" /></label>
        </div>
        <div className="tk-row">
          <span className="tk-kname">无 GPU 加速</span>
          <span className="tk-desc">虚机 / 远程桌面建议开（动画降帧）</span>
          <label className="tk-sw"><input type="checkbox" id="tkNoGpuToggle" /></label>
        </div>
        <div className="tk-row">
          <span className="tk-kname">关闭行为</span>
          <span className="tk-desc">点窗口 ✕ 最小化到系统托盘</span>
          <label className="tk-sw"><input type="checkbox" id="tkCloseToTray" /></label>
        </div>
      </div>

      <div className="tk-card" id="tkCardKeys">
        <div className="tk-row" style={{ marginBottom: 8 }}>
          <span className="tk-title" style={{ margin: 0 }}>快捷键</span>
          <span className="tk-desc" style={{ flex: 1 }} title="点键位框 → 按新组合键即生效（Esc 取消）；冲突会标红">点键位框录制新键 · 冲突标红</span>
          <input className="tk-filter" id="tkFilter" autoComplete="off" spellCheck={false} placeholder="筛选动作 / 键位…" />
        </div>
        <div id="tkKeyList">
          <div className="tk-grp">搜索与截图</div>
          {HK_ROWS.filter((r) => r.g === '搜索与截图').map((r) => (
            <div key={r.k} className="tk-krow" data-hk={r.k}>
              <span className="tk-kname">{r.name}</span>
              <span className="tk-desc">{r.desc}</span>
              <button type="button" className="tk-keybtn" data-hkbtn={r.k}></button>
              {r.k === 'snip' ? <button type="button" className="tk-iconbtn" data-hkclr={r.k} title="清空 = 禁用">✕</button>
                : <button type="button" className="tk-iconbtn" data-hkdef={r.k} title="恢复默认">↺</button>}
            </div>
          ))}
          <div className="tk-grp">代码跳转</div>
          {HK_ROWS.filter((r) => r.g === '代码跳转').map((r) => (
            <div key={r.k} className="tk-krow" data-hk={r.k}>
              <span className="tk-kname">{r.name}</span>
              <span className="tk-desc"><span className="tk-conf" data-hkconf={r.k}></span></span>
              <button type="button" className="tk-keybtn" data-hkbtn={r.k}></button>
              <button type="button" className="tk-iconbtn" data-hkdef={r.k} title="恢复默认">↺</button>
            </div>
          ))}
        </div>
        <div className="tk-fixed">
          <div className="tk-fixed-t">固定不变（不可改）</div>
          <div className="tk-fixed-list">
            <span><code>Ctrl+C</code>复制选中 / 发 ^C</span>
            <span><code>Ctrl+V</code>粘贴</span>
            <span><code>Shift+右键</code>粘贴</span>
            <span><code>Ctrl+右键</code>弹菜单</span>
            <span><code>Ctrl+S</code>保存</span>
            <span><code>Ctrl+= / - / 0</code>终端字号</span>
          </div>
        </div>
      </div>
    </div>
  );
}

// ---- 外观 ----
// 与终端设置同款三段卡，按用户定的顺序：界面（缩放 / Tab 模式 / MD 预览 / 性能模式）
// → 界面风格 chips → 配色主题两列网格。交互在 settings-appearance-ctl.js。
function AppearancePane() {
  const ref = useRef(null);
  useBind(ref, bindAppearancePane);
  return (
    <div className="dd-body" ref={ref} id="apPane">
      <div className="tk-card" id="apCardUi">
        <div className="tk-title">界面</div>
        <div className="tk-row">
          <span className="tk-kname">缩放</span>
          <button className="btn ghost tk-step" id="apZoomOut" title="缩小">－</button>
          <span id="apZoomVal" className="tk-num">100%</span>
          <button className="btn ghost tk-step" id="apZoomIn" title="放大">＋</button>
          <span className="tk-desc">80%–130%</span>
          <button className="btn ghost tk-reset" id="apZoomReset" title="恢复 100%">恢复 100%</button>
        </div>
        <div className="tk-row">
          <span className="tk-kname">Tab 模式</span>
          <span className="tk-seg" id="apTabSeg">
            <button type="button" className="tk-seg-b" id="apTabFlat" data-m="flat" title="Chrome 式自动收缩，标签多时收窄">平铺</button>
            <button type="button" className="tk-seg-b" id="apTabDrawer" data-m="drawer" title="同类 tab 收进一个抽屉，常用可右键固定">分组抽屉</button>
          </span>
          <span className="tk-desc" id="apTabDesc" title="平铺：标签多时自动收缩；分组抽屉：同类 tab 收进抽屉，常用可右键固定">平铺：标签多时自动收缩</span>
        </div>
        <div className="tk-row">
          <span className="tk-kname">MD 预览</span>
          <div className="dd-row" id="stMdPvRow" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}></div>
        </div>
        <div className="tk-row">
          <span className="tk-kname">性能模式</span>
          <span className="tk-desc" title="关闭过渡/循环动画与毛玻璃；动画卡顿请用终端设置里的「无GPU加速」">关闭动画与毛玻璃</span>
          <label className="tk-sw"><input type="checkbox" id="apPerfToggle" /></label>
        </div>
      </div>
      <div className="tk-card" id="apCardStyle">
        <div className="tk-title">界面风格</div>
        <div className="set-style-row" id="stStyleRow"></div>
        <div className="tk-desc" id="apStyleDesc" style={{ marginTop: 6 }}></div>
      </div>
      <div className="tk-card" id="apCardTheme">
        <div className="tk-title">配色主题</div>
        <div className="set-theme-grid" id="stThemeGrid"></div>
      </div>
    </div>
  );
}

// ---- 关于与升级 ----
// 与终端/外观/数据目录同款卡片：当前版本 → 检查更新（地址 + 检查）→ 升级分发服务（仅发布者机）。
function UpdatePane() {
  const ref = useRef(null);
  useBind(ref, bindUpdatePane);
  return (
    <div className="dd-body" ref={ref} id="upPane">
      <div className="tk-card" id="upCardVer">
        <div className="tk-title">当前版本</div>
        <div className="dd-path" id="upCur">—</div>
      </div>
      <div className="tk-card" id="upCardCheck">
        <div className="tk-title">检查更新</div>
        <div className="dd-row">
          <input autoComplete="off" type="text" id="upUrl" className="dd-input" spellCheck={false} placeholder="http://发布者IP:8765/" />
          <button className="btn ghost" id="upSaveUrl">保存</button>
          <button className="btn primary" id="upCheck">检查更新</button>
        </div>
        <div id="upResult" className="dd-msg" style={{ margin: 0, minHeight: 0 }}></div>
      </div>
      <div className="tk-card" data-fx-srv="" id="upCardSrv">
        <div className="tk-title">升级分发服务（仅发布者机器开启）</div>
        <div className="dd-sub" id="upSrvInfo" style={{ marginTop: 0 }}>状态获取中…</div>
        <div className="dd-actions" style={{ marginTop: 8 }}>
          <button className="btn ghost" id="upSrvToggle">—</button>
        </div>
        <div className="dd-sub">只读分发升级包供同事更新（8765 端口，首次开启请允许防火墙弹窗）。</div>
        <div className="dd-row" style={{ marginTop: 10 }}>
          <input autoComplete="off" type="text" id="upPwd" className="dd-input" spellCheck={false} placeholder="Web 门户登录密码（空=默认 888888）" style={{ flex: 1 }} />
          <button className="btn ghost" id="upPwdSave">改密码</button>
        </div>
      </div>
    </div>
  );
}

// ---- 数据目录 ----
// 与终端 / 外观同款卡片：数据目录 → 下载目录 → 存储占用（含可清理项）。交互在 settings-data-ctl.js。
function DataPane() {
  const ref = useRef(null);
  useBind(ref, bindDataPane);
  return (
    <div className="dd-body" ref={ref} id="ddPane">
      <div className="tk-card" id="ddDir">
        <div className="tk-row" style={{ marginBottom: 8 }}>
          <span className="tk-title" style={{ margin: 0 }}>数据目录（日志 / 笔记 / 缓存）</span>
          <button className="btn ghost" id="ddOpenCur" style={{ flexShrink: 0, padding: '2px 8px', fontSize: 11 }}><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /> 打开当前目录</button>
        </div>
        <div className="dd-row">
          <input autoComplete="off" type="text" id="ddNewPath" className="dd-input" spellCheck={false} placeholder="输入新目录并点「迁移」" />
          <button className="btn ghost icon-btn" id="ddPick" title="浏览选择目录"><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /></button>
          <button className="btn primary" id="ddMigrate" disabled>迁移</button>
        </div>
        <div id="ddCheckMsg" className="dd-msg" style={{ margin: 0, minHeight: 0 }}></div>
      </div>
      <div className="tk-card" id="ddDl">
        <div className="tk-title">下载目录</div>
        <div className="dd-row">
          <input autoComplete="off" type="text" id="ddDlNew" className="dd-input" spellCheck={false} placeholder="留空 = 跟随数据目录" />
          <button className="btn ghost icon-btn" id="ddDlPick" title="浏览选择目录"><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /></button>
          <button className="btn ghost" id="ddDlApply">应用</button>
        </div>
        <div className="dd-sub" id="ddDlStat" style={{ wordBreak: 'break-all' }}></div>
        <div id="ddDlMsg" className="dd-msg" style={{ margin: 0, minHeight: 0 }}></div>
      </div>
      <div className="tk-card" id="ddUsage">
        <div className="tk-title">存储占用</div>
        <div id="ddUsageBody" className="dd-sub" style={{ marginTop: 0 }}>统计中…</div>
      </div>
    </div>
  );
}

setApi.mountModal = mountSettingsModal;
