// ============================================================
// 设置：顶栏机器人 logo 即功能按钮，点开设置弹窗。
// 左侧导航分区：数据目录（查看/校验/迁移）、外观主题（配色切换）。
// 首次启动（config 无 data_dir_prompted）弹引导，默认建议 D:\前端控制台。
// 迁移铁律：先复制后切换，失败不切换——数据绝不丢。
// ============================================================

import { shell } from '../core/shell.js';
import { ICO16 } from '../core/icons.js';
import { $, _HK, connections, esc, showBanner } from '../core/util.js';
import { _tabGetMode, _tabSetMode } from '../core/tabs.js';
import { _ddConfirm } from '../core/dialog.js';
import { THEMES, _isLight, _openCustomPanel, applyFontSettings, applyTheme,
  termFontSize, uiZoom } from '../core/theme.js';
import { STYLES, applyStyle, toggleNoGpuMode, togglePerfMode } from '../core/skin.js';
import { onUiAction } from '../core/sense.js';
import { _mdPvSetTheme, _mdPvTheme, openFileSmart } from '../editor/editor.js';
import { NavJump } from '../editor/nav.js';
import { ResPanel } from '../res/resources.js';
import { mountAutoPrepare } from '../res/auto-prepare.js';
import { FC_UPDATE } from './updater-ui.js';
import { mountConnectWizard, nudgeIfNotConnected } from './api-connect.js';
import { mountProfileModels } from './profile-models.js';
import { DL } from '../net/downloads.js';
function _ddFmtSize(n) {
  if (n >= 1024 * 1024 * 1024) return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
  return n + ' B';
}

// <res-pick-rules>
// 外部依赖页的勾选规则（纯函数，不碰 DOM；tests/js/res-pick-rules.test.mjs 按标记
// 切出这一段直接测行为——2026-11-30 自审第 8 节：前端断言原先全是读源码字符串，
// 勾错项这类行为问题一个都抓不到）。
// 每一项有两条安装通道——离线资源包、在线——后端逐项给出 offline / online。
// 自审 D-1、D-11：文档运行时与 qpdf 随安装包自带，两条通道都没有，缺失时原先
// 被默认勾上，两个安装按钮一点就报「未知资源」；Pandoc 等三项在不含它们的
// 资源包里复选框被禁用，连在线安装也用不了。
const RES_PICK_RULES = (() => {
  // inPkg(kind)：当前选的资源包里有没有这一项（没选包时视为有）
  function canOffline(it, inPkg) { return !!it.offline && !!inPkg(it.kind); }
  function canOnline(it) { return !!it.online; }
  // 能不能勾：至少有一条通道走得到。已就绪的项同理（勾上再点「强制重装」才会动它）
  function pickable(it, inPkg) { return canOffline(it, inPkg) || canOnline(it); }
  // 打开页面、「全选缺项」时的默认勾选：缺失、没被忽略、有通道能装
  function defaultPicks(items, ignored, inPkg) {
    const ign = ignored || [];
    return (items || []).filter(function (it) {
      return !it.ok && ign.indexOf(it.kind) < 0 && pickable(it, inPkg);
    }).map(function (it) { return it.kind; });
  }
  // 点安装按钮时真正发出去的 kind：按模式剔掉这条通道装不了的。
  // 返回 { kinds, dropped }——dropped 是被剔掉的，界面要如实告诉用户
  function kindsFor(picked, items, mode, inPkg) {
    const online = mode === 'online';
    const byKind = {};
    (items || []).forEach(function (it) { byKind[it.kind] = it; });
    const kinds = [], dropped = [];
    (picked || []).forEach(function (k) {
      const it = byKind[k] || {};
      const ok = online ? canOnline(it) : canOffline(it, inPkg);
      (ok ? kinds : dropped).push(k);
    });
    return { kinds, dropped };
  }
  return { canOffline, canOnline, pickable, defaultPicks, kindsFor };
})();
// </res-pick-rules>

// ---- 设置弹窗骨架：左导航 + 右内容区（分区懒渲染）----
const _SET_SECTIONS = [
  { id: 'term',  icon: ICO16.keyboard, name: '终端设置', desc: '字号 / 快捷键映射 / 自动复制' },
  { id: 'appearance', icon: ICO16.palette, name: '外观', desc: '换肤 / 界面缩放' },
  { id: 'api',   icon: ICO16.key, name: 'API 配置', desc: 'Claude API Token / settings.json' },
  { id: 'update', icon: ICO16.upload, name: '关于与升级', desc: '版本 / 检查更新 / 升级分发服务' },
  { id: 'resources', icon: ICO16.puzzle, name: '外部依赖安装', desc: '检测 / 用离线资源包重装运行时依赖' },
  { id: 'data',  icon: ICO16.folder, name: '数据目录', desc: '日志 / 笔记 / 缓存的位置与迁移' },
  { id: 'assoc', icon: ICO16.link, name: '文件关联', desc: '接管/还原 txt 等文本文件的双击打开方式' },
  { id: 'help',  icon: ICO16.help, name: '帮助', desc: 'README 使用手册 / 常见问题' },
];

function _stModal() {
  let m = $('settingsModal');
  if (m) return m;
  m = document.createElement('div');
  m.className = 'modal';
  m.id = 'settingsModal';
  m.innerHTML = `
    <div class="box set-box">
      <div class="head">
        <strong><span>${ICO16.gear}</span> 设置</strong>
        <div class="head-actions"><button class="btn ghost icon-btn" id="stClose">✕</button></div>
      </div>
      <div class="set-body">
        <div class="set-nav" id="stNav"></div>
        <div class="set-pane" id="stPane"></div>
      </div>
    </div>`;
  document.body.appendChild(m);
  m.querySelector('#stClose').onclick = () => m.classList.remove('show');
  // 左导航：分区按钮（data-dir 面板不再独立存在，全部收纳于此）
  const nav = m.querySelector('#stNav');
  _SET_SECTIONS.forEach(sec => {
    const b = document.createElement('div');
    b.className = 'set-nav-item';
    b.dataset.sec = sec.id;
    b.innerHTML = `<span class="set-nav-icon">${sec.icon}</span>
      <div class="set-nav-txt"><div class="name">${sec.name}</div><div class="desc">${sec.desc}</div></div>`;
    b.onclick = () => _stShowSection(m, sec.id);
    nav.appendChild(b);
  });
  return m;
}

function _stShowSection(m, sec) {
  // 记住分区：重开设置弹窗时回到上次所在处（曾每次重开都落到终端设置，
  // 用户在 API 面板配到一半被打断，回来要重新找入口，实锤「莫名跳转」）
  try { localStorage.setItem('fc_st_sec', sec); } catch(_) {}
  m.querySelectorAll('.set-nav-item').forEach(el =>
    el.classList.toggle('active', el.dataset.sec === sec));
  const pane = m.querySelector('#stPane');
  if (sec === 'appearance') _stRenderAppearancePane(pane);
  else if (sec === 'api') _stRenderApiPane(pane);
  else if (sec === 'update') _stRenderUpdatePane(pane);
  // 'reinstall' 是旧分区 id 的别名——localStorage.fc_st_sec 里存着老值，
  // 不做映射的话老用户重开设置会落到兜底的外观页，找不到原来的入口
  else if (sec === 'resources' || sec === 'reinstall') _stRenderResourcesPane(pane);
  else if (sec === 'term') _stRenderTermKeysPane(pane);
  else if (sec === 'data') _stRenderDataPane(pane);
  else if (sec === 'assoc') _stRenderAssocPane(pane);
  else if (sec === 'help') _stRenderHelpPane(pane);
  else _stRenderAppearancePane(pane);   // 未知 id 兜底到外观
}

// ---- 帮助子页（顶栏 ？ 按钮挪来；最底部分区）----
// 常见问题速查的扩展条目：可选功能模块（发行版可裁剪）在模块求值时把只在自己
// 在时才有意义的那几条登记进来（"• …"），帮助子页渲染时并进列表（插在「代理」那条
// 之前——沿用它们在内部版里的位置）——本模块不写它们的文案，也不按模块名点名；
// 模块不在就没有那几条
const _faqItems = [];
export function addFaqItem(text) {
  if (typeof text !== 'string' || !text.trim()) throw new Error('[settings] addFaqItem: 要一条非空的文本');
  _faqItems.push(text);
}
function _stRenderHelpPane(pane) {
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-label">帮助文档</div>
      <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;">
        <button class="btn primary" id="hpOpenReadme"><span>${ICO16.book}</span> 打开 README 使用手册</button>
      </div>
      <div class="dd-sub">工具内直接打开（markdown 渲染），含快速上手 / 全功能说明 / 常见问题。</div>
      <div class="dd-cur" style="margin-top:14px;">
        <div class="dd-label">常见问题速查</div>
        <div class="dd-sub" style="margin-top:6px;line-height:2;">
          • 点 ✕ 程序没退出？——默认「关闭到托盘」，单击托盘图标唤出，右键托盘选退出才是真退（设置→终端设置可关）<br>
          • 粘贴没反应？——任何程序复制的内容都能贴；多行会先弹确认框<br>
          • 终端字号调不了？——焦点要在终端里，Ctrl + = / Ctrl + -<br>
          • Telnet 别人连不上？——多数设备 telnet 只支持一个会话，设备固件限制<br>
          • 日志在哪？——数据目录 serial_logs/（设置→数据目录可查/迁移）<br>
          • 上下文显示 96% 但没压缩？——百分比只算已进入上下文的 token；容量卡里「生成中 +X」是估值，不计入<br>
          • 会话列表丢了？——Claude 对话左栏「⟲ 恢复会话」从磁盘转写找回<br>
          ${_faqItems.map(t => t + '<br>').join('')}
          • 代理切了不生效？——需重启 Claude Code 或开新会话
        </div>
      </div>
    </div>`;
  pane.querySelector('#hpOpenReadme').onclick = () => {
    fetch('/api/help_readme').then(r => r.json()).then(j => {
      if (j.ok && j.path) openFileSmart(j.path, 'auto');
      else showBanner('未找到 README.md', 3000, true);
    }).catch(() => showBanner('帮助打开失败', 3000, true));
  };
}

// ---- 外观子页：风格（v4.1 桥接维度）+ 换肤（原 theme 页整块搬入）+ 界面缩放 ----
// a357：CPU 优先卡片（perf_boost）——三档 + 电源计划复选，POST 即时应用
function _stBoostCard(pane) {
  const row = pane.querySelector('#stBoostRow');
  const chk = pane.querySelector('#stBoostPower');
  if (!row || !chk) return;
  const OPTS = [['normal', '关（Normal）'], ['above_normal', '标准（推荐）'], ['high', '高（激进）']];
  let cur = 'normal';
  const btns = {};
  const sync = () => Object.entries(btns).forEach(([lv, b]) =>
    b.classList.toggle('active', lv === cur));
  OPTS.forEach(([lv, label]) => {
    const b = document.createElement('button');
    b.className = 'btn ghost style-chip';
    b.textContent = label;
    b.onclick = async () => {
      cur = lv;
      sync();
      try {
        const r = await fetch('/api/theme', { method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ boost: { level: cur, power_plan: chk.checked } }) });
        // a391（实锤：应用失败 SyntaxError '<!doctype'）：响应不是 JSON
        // 时先报 HTTP 状态——旧版 exe 接口缺失（404/405）或安全软件 /
        // 代理拦截（200+HTML），天书 SyntaxError 换成可定位的提示
        const ct = (r.headers.get('content-type') || '');
        if (!ct.includes('json')) {
          const t = await r.text();
          throw new Error('HTTP ' + r.status + (r.ok
            ? '，返回的是网页而非接口数据（代理 / 安全软件拦截？）'
            : '，接口不可用（exe 版本过旧？升级后再试）')
            + '：' + t.slice(0, 60));
        }
        const j = await r.json();
        showBanner(j.ok ? 'CPU 优先已应用：' + label : ('应用失败：' + (j.err || '')), 3000, !j.ok);
      } catch (e) { showBanner('应用失败: ' + e, 3000, true); }
    };
    btns[lv] = b;
    row.appendChild(b);
  });
  chk.onchange = () => btns[cur] && btns[cur].click();
  // 现值
  fetch('/api/theme').then(r => r.json()).then(j => {
    if (j.boost && j.boost.level) { cur = j.boost.level; sync(); }
    if (j.boost) chk.checked = !!j.boost.power_plan;
  }).catch(() => {});
  sync();
}

// a346：代码跳转快捷键卡片（外观 pane 尾部）——三个录制框：点击→按下
// 组合键→显示；保存 POST /api/theme {nav_keys} → NavJump.applyKeys 热应用
function _stNavKeysCard(pane) {
  const row = pane.querySelector('#stNavKeysRow');
  if (!row) return;
  const DEF = { def: 'f12', ref: 'shift+f12', sym: 'ctrl+t', fsym: 'ctrl+shift+o',
                back: 'alt+arrowleft', fwd: 'alt+arrowright' };
  const NAMES = { def: '转到定义', ref: '查找引用', sym: '工作区符号', fsym: '文件内符号',
                  back: '后退', fwd: '前进' };
  const NJ = NavJump || null;
  // R21-5：NavJump 缺失（nav.js 加载失败）时也要能看能存——文案兜底
  const lbl = s => NJ && NJ.keyLabel ? NJ.keyLabel(s) : s;
  const keys = { ...DEF, ...(NJ && NJ.getKeys ? NJ.getKeys() : {}) };
  const fields = {};
  const _ORDER = ['def', 'ref', 'sym', 'fsym', 'back', 'fwd'];
  _ORDER.forEach(k => {
    const wrap = document.createElement('div');
    wrap.style.cssText = 'display:flex;flex-direction:column;gap:4px;align-items:center;';
    const lab = document.createElement('span');
    lab.textContent = NAMES[k];
    lab.style.cssText = 'font-size:12px;color:var(--muted);';
    const inp = document.createElement('button');
    inp.className = 'btn ghost';
    inp.style.cssText = 'min-width:120px;font-family:var(--font-mono);';
    inp.textContent = lbl(keys[k]);
    let onKey = null;      // R21-4：录制监听统一管理（录完/超时/再点必摘）
    const stopRec = () => {
      if (onKey) { document.removeEventListener('keydown', onKey, true); onKey = null; }
      inp.textContent = lbl(keys[k]);
    };
    inp.onclick = () => {
      if (onKey) { stopRec(); return; }   // 录制中再点=取消
      inp.textContent = '按下组合键…';
      onKey = e => {
        // R22-1（实锤：录制监听残留吞键）：切分区（pane 重渲染 inp 脱离）
        // 或点 ✕ 关设置弹窗（modal 失去 .show）时监听仍在——最长 15s 全局
        // capture 吞掉终端/编辑器按键。首次按键即自检自摘
        if (!inp.isConnected || !inp.closest('.modal.show')) { stopRec(); return; }
        e.preventDefault(); e.stopPropagation();
        if (e.key === 'Escape') { stopRec(); return; }
        if (['Control', 'Shift', 'Alt', 'Meta'].includes(e.key)) return;   // 等主键
        const parts = [];
        if (e.ctrlKey || e.metaKey) parts.push('ctrl');
        if (e.shiftKey) parts.push('shift');
        if (e.altKey) parts.push('alt');
        const main = (e.key || '').toLowerCase();
        // R21-3（实锤：白名单过宽）：旧正则只锚首字符——enter/tab 等被录成
        // 主键导致改键后无法输入。完整匹配：单字母/数字 或 f1-f12。
        // a336：导航历史的两项默认是方向键（VSCode 同款 Alt+←/→），
        // 白名单补 arrowleft/arrowright 四个方向键——但方向键**必须带修饰**
        // （裸方向键是编辑器/终端的基础操作，录成热键会全面瘫痪）。
        const _ARROW = /^arrow(left|right|up|down)$/.test(main);
        const _mods = parts.length > 0;
        if (!/^(f([1-9]|1[0-2])|[a-z0-9])$/.test(main) && !_ARROW) {
          showBanner('只支持 字母/数字/F1-F12/方向键 作主键（' + main + ' 不适用）', 2600, true);
          return;
        }
        if (_ARROW && !_mods) {
          showBanner('方向键需搭配 Ctrl/Alt/Shift（裸方向键会被编辑器占用）', 2600, true);
          return;
        }
        // a375R（审计 P2-7）：方向键只给导航历史——配给转到定义/引用/符号
        // 等于抢走「按词移动光标」，与后端校验同口径
        if (_ARROW && k !== 'back' && k !== 'fwd') {
          showBanner('方向键只可用于「后退 / 前进」', 2600, true);
          return;
        }
        parts.push(main);
        keys[k] = parts.join('+');
        stopRec();
        syncSave();
      };
      document.addEventListener('keydown', onKey, true);
      setTimeout(() => { if (onKey) { stopRec(); showBanner('录制超时已取消', 2000); } }, 15000);
    };
    fields[k] = inp;
    wrap.appendChild(lab); wrap.appendChild(inp);
    row.appendChild(wrap);
  });
  const save = document.createElement('button');
  save.className = 'btn primary';
  save.textContent = '保存';
  save.style.display = 'none';
  const reset = document.createElement('button');
  reset.className = 'btn ghost';
  reset.textContent = '↺ 恢复默认';
  reset.onclick = async () => {
    _ORDER.forEach(k => keys[k] = DEF[k]);
    await saveNow();
  };
  function syncSave() {
    const vals = Object.values(keys);
    const clash = new Set(vals).size !== vals.length;   // a375：键位 3→5 时没跟上，5 键互异仍恒报冲突
    _showSave(true);
    save.disabled = clash;
    save.textContent = clash ? '快捷键冲突' : '保存';
  }
  // a380R（用户实锤：恢复默认与工作区符号列差 13px）：save 隐藏时只藏按钮，
  // 占位标签列（3px+gap）仍占位把恢复默认推偏——整列联动显隐
  function _showSave(show) {
    save.style.display = show ? '' : 'none';
    // R32-1（实锤：现回时 display='' 清内联落级联默认 block，列 flex 布局
    // 丢失错位 20px）——列显式写 flex（_actCol 的 cssText 初值同理）
    if (save.parentElement) save.parentElement.style.display = show ? 'flex' : 'none';
  }
  async function saveNow() {
    try {
      const r = await fetch('/api/theme', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ nav_keys: keys }) });
      const j = await r.json();
      if (!j.ok) { showBanner('保存失败：' + (j.err || ''), 4000, true); return; }
      if (NJ && NJ.applyKeys) NJ.applyKeys(keys);
      showBanner('跳转快捷键已生效：' + _ORDER.map(k => lbl(keys[k])).join(' / '), 4000);   // R33-4：全键拼（fsym 曾漏）
      _showSave(false);
      _ORDER.forEach(k => fields[k].textContent = lbl(keys[k]));
    } catch (e) { showBanner('保存失败: ' + e, 4000, true); }
  }
  save.onclick = saveNow;
  // a378R（用户实锤：恢复默认要与其他键位同水平线对齐）：save/reset 包成
  // 与键位同款「标签+按钮」列放进同一 wrap 流——换行后与相邻键位（前进）
  // 自然同行对齐，不再是独立行甩右侧。save 初始 display:none 不占位，
  // 改动时出现挤入流内
  const _actCol = (btn, hidden) => {
    const w = document.createElement('div');
    w.style.cssText = 'display:' + (hidden ? 'none' : 'flex') + ';flex-direction:column;gap:4px;align-items:center;';
    const ph = document.createElement('span');
    ph.textContent = '\u00a0';
    ph.style.cssText = 'font-size:12px;color:var(--muted);';   // 与键位标签同款字号=同高
    w.appendChild(ph); w.appendChild(btn);
    btn.style.minWidth = '120px';   // 与键位按钮同宽，行内齐整
    const keyBtn0 = row.querySelector('button.btn');
    if (keyBtn0) btn.style.height = keyBtn0.offsetHeight + 'px';   // 同高（↺ glyph 行高偏 1px，运行时对齐自适应）
    row.appendChild(w);
  };
  _actCol(save, true);   // save 初始整列隐藏（display:none 不占位）
  _actCol(reset);
}

function _stRenderAppearancePane(pane) {
  pane.innerHTML = `<div class="dd-body"><div class="dd-label">界面风格</div>
    <div class="set-style-row" id="stStyleRow"></div>
    <div class="dd-note">形态/质感维度（圆角·阴影·字体·装饰），叠加在配色之上即时生效；切风格自动带配套配色，之后仍可单独换色。</div>
    <div class="dd-label" style="margin-top:10px">配色主题</div><div class="set-theme-grid" id="stThemeGrid"></div>
    <div class="dd-note">整窗即时换色（终端/编辑器/阅读面同步）；顶栏「换肤」按钮同样可用。</div>
    <div class="dd-cur" style="margin-top:8px;">
      <div class="dd-label">界面缩放</div>
      <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
        <button class="btn ghost" id="apZoomOut" title="缩小">－</button>
        <span id="apZoomVal" style="font-family:var(--font-mono);min-width:56px;text-align:center;">100%</span>
        <button class="btn ghost" id="apZoomIn" title="放大">＋</button>
        <button class="btn ghost" id="apZoomReset" title="恢复 100%">↺ 重置</button>
      </div>
      <div class="dd-sub">整个界面等比缩放（80%–130%）。也可用 Ctrl+= / Ctrl+- 调终端字号，Ctrl+0 全部恢复默认。</div>
    </div>
    <div class="dd-cur" style="margin-top:8px;">
      <div class="dd-label">外观性能模式（关毛玻璃）</div>
      <div class="dd-row" style="margin-top:6px;">
        <button class="btn ghost" id="apPerfToggle" style="width:100%;text-align:left;padding:8px 12px;"></button>
      </div>
      <div class="dd-sub">只关毛玻璃。动画卡顿请开「无GPU加速」（终端设置页）。</div>
    </div>
    <div class="dd-cur" style="margin-top:8px;">
      <div class="dd-label">Tab 模式</div>
      <div class="dd-row" style="display:flex;gap:6px;margin-top:6px;">
        <button class="btn ghost style-chip" id="apTabFlat" style="flex:1;"></button>
        <button class="btn ghost style-chip" id="apTabDrawer" style="flex:1;"></button>
      </div>
      <div class="dd-sub">平铺=Chrome 式自动收缩+溢出分组下拉；抽屉=同类 tab 收进一个抽屉（点开选择），常用 tab 可右键固定常驻。</div>
    </div>
    <div class="dd-cur" style="margin-top:8px;">
      <div class="dd-label">MD 预览主题</div>
      <div class="dd-row" style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap;" id="stMdPvRow"></div>
      <div class="dd-sub">Markdown 预览面板的配色（独立于全局主题，随时可改）。</div>
    </div>
    </div></div>`;
  const grid = pane.querySelector('#stThemeGrid');
  // 风格行（v4.1 桥接层 skin.js）：逐个胶囊，点选即切（联动配套配色）
  const styleRow = pane.querySelector('#stStyleRow');
  if (styleRow) {
    const curStyle = document.documentElement.getAttribute('data-style') || 'default';
    STYLES.forEach(s => {
      const b = document.createElement('button');
      b.className = 'btn ghost style-chip' + (s.id === curStyle ? ' active' : '');
      b.textContent = s.name;
      b.title = s.desc;
      b.onclick = () => {
        applyStyle(s.id, true);
        showBanner(s.id === 'default' ? '已切回默认风格' : '已切换风格：' + s.name);
        _stRenderAppearancePane(pane);   // 重渲染刷新选中态与配套配色高亮
      };
      styleRow.appendChild(b);
    });
  }
  // a279 批1：MD 预览主题选择器（auto/dark/light/paper）
  const mdPvRow = pane.querySelector('#stMdPvRow');
  if (mdPvRow && typeof _mdPvSetTheme === 'function') {
    const opts = [
      { id: 'auto',  name: '跟随全局' },
      { id: 'dark',  name: '暗色' },
      { id: 'light', name: '亮色' },
      { id: 'paper', name: '护眼纸色' },
    ];
    // 当前值：从 editor.js 的全局变量读（比 DOM 查类更准——可能还没打开过 .md）
    const cur = opts.find(o => o.id === (_mdPvTheme || 'auto')) ? (_mdPvTheme || 'auto') : 'auto';
    opts.forEach(o => {
      const b = document.createElement('button');
      b.className = 'btn ghost style-chip' + (o.id === cur ? ' active' : '');
      b.textContent = o.name;
      b.onclick = () => {
        _mdPvSetTheme(o.id);
        try { fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ md_preview_theme: o.id }) }); } catch (_) {}
        showBanner('MD 预览主题：' + o.name);
        _stRenderAppearancePane(pane);
      };
      mdPvRow.appendChild(b);
    });
  }
  const cur = document.documentElement.getAttribute('data-theme') || 'deepblue';
  // a346：代码跳转快捷键已移到「终端设置」（a335：与其它快捷键配置放一起）
  // a472：无GPU加速开关随用户令移入「终端设置」（性能类归堆，a378 CPU 优先
  // 同款先例）；外观页只留毛玻璃特效向的性能模式
  // a278 性能模式开关（极光玻璃 GPU 合成优化）
  const perfBtn = pane.querySelector('#apPerfToggle');
  if (perfBtn) {
    const syncPerf = () => {
      const on = document.documentElement.hasAttribute('data-perf');
      perfBtn.innerHTML = (ICO16 ? (on ? ICO16.zap : ICO16.eyeOff) + ' ' : '')
        + (on ? '<b style="color:var(--accent)">已开启</b>' : '已关闭')
        + '<small style="color:var(--muted);font-weight:400;">　' + (on ? '过渡/循环动画与毛玻璃已全局关闭' : '点击全局禁用动画与毛玻璃') + '</small>';
    };
    perfBtn.onclick = () => { togglePerfMode(); syncPerf(); };
    syncPerf();
  }
  // a286 Tab 模式切换（平铺收缩 / 分组抽屉）
  const flatBtn = pane.querySelector('#apTabFlat'), drawerBtn = pane.querySelector('#apTabDrawer');
  if (flatBtn && drawerBtn && typeof _tabSetMode === 'function') {
    const syncTabMode = () => {
      const m = _tabGetMode ? _tabGetMode() : 'flat';
      // style-chip.active 才有选中视觉（accent 边框+文字+粗体）——原裸 btn ghost
      // 的 active 无任何样式，用户看不出选中了哪个（用户实锤）
      flatBtn.className = 'btn ghost style-chip' + (m === 'flat' ? ' active' : '');
      drawerBtn.className = 'btn ghost style-chip' + (m === 'drawer' ? ' active' : '');
      flatBtn.textContent = '平铺';
      drawerBtn.textContent = '分组抽屉';
    };
    flatBtn.onclick = () => { _tabSetMode('flat'); syncTabMode(); };
    drawerBtn.onclick = () => { _tabSetMode('drawer'); syncTabMode(); };
    syncTabMode();
  }
  const zoomVal = pane.querySelector('#apZoomVal');
  const syncZoom = () => { zoomVal.textContent = (typeof uiZoom === 'number' ? uiZoom : 100) + '%'; };
  syncZoom();
  const doZoom = (d) => {
    const z = Math.max(80, Math.min(130, (uiZoom || 100) + d));
    if (z === uiZoom) return;
    applyFontSettings(termFontSize, z, true);
    syncZoom();
  };
  pane.querySelector('#apZoomOut').onclick = () => doZoom(-5);
  pane.querySelector('#apZoomIn').onclick = () => doZoom(5);
  pane.querySelector('#apZoomReset').onclick = () => { applyFontSettings(13, 100, true); syncZoom(); };
  // v2.25：两系并列 + 逐行对齐（grid 显式行定位，与换肤弹层同布局）
  const cols = document.createElement('div');
  cols.className = 'set-theme-cols';
  grid.appendChild(cols);
  const put = (el, row, colIdx) => {
    el.style.gridRow = String(row);
    el.style.gridColumn = colIdx === 0 ? '1' : '2';
    cols.appendChild(el);
  };
  // 自定义两入口沉底并肩：两列项数不同（暗 8 / 亮 9），按各自序号排会把
  // 暗色自定义留在倒数第二行、底部空一格（用户误读「暗色自定义没了」）
  const customRow = Math.max(
    THEMES.filter(t => t.group === 'dark').length,
    THEMES.filter(t => t.group === 'light').length) + 2;
  for (const [g, label] of [['dark', '暗色系'], ['light', '亮色系']]) {
    const colIdx = g === 'dark' ? 0 : 1;
    const head = document.createElement('div');
    head.className = 'set-theme-group';
    head.textContent = label;
    put(head, 1, colIdx);
    // active 判定：custom 家族按 light 标志归列（与换肤弹层同逻辑）
    const isCur = (t) => {
      if (cur === 'custom') {
        const lt = _isLight('custom');
        return t.id === 'custom' ? !lt : t.id === 'custom-light' && lt;
      }
      return t.id === cur;
    };
    THEMES.filter(t => t.group === g).forEach((t, i) => {
      const isCustomEntry = t.id === 'custom' || t.id === 'custom-light';
      const item = document.createElement('div');
      item.className = 'theme-item' + (isCur(t) ? ' active' : '');
      item.innerHTML = `<div class="theme-swatch" data-theme="${t.id}"></div>
        <div class="theme-info"><div class="name">${t.name}</div><div class="desc">${t.desc}</div></div>
        ${isCur(t) ? '<span class="theme-check">✓</span>' : ''}`;
      item.onclick = () => {
        if (isCustomEntry) {
          applyTheme('custom', true);
          _openCustomPanel(t.id === 'custom-light');
          _stRenderAppearancePane(pane);
          return;
        }
        applyTheme(t.id, true);
        showBanner('已切换主题：' + t.name);
        _stRenderAppearancePane(pane);   // 重渲染刷新选中态
      };
      put(item, isCustomEntry ? customRow : i + 2, colIdx);
    });
  }
}

// ---- 终端设置子页：字号 + 右键行为 + 自动复制（config.json term_keys）----
const _TK_OPTIONS = [
  { v: 'ctrl_menu',  n: 'Ctrl + 右键 → 弹菜单', d: '默认。普通右键为 xterm 原生行为' },
  { v: 'right_menu', n: '右键 → 直接弹菜单', d: '不需按 Ctrl，单右键即出菜单' },
  { v: 'right_paste', n: '右键 → 直接粘贴', d: '单右键立即粘贴剪贴板（PuTTY 默认风格）' },
];
// 这一页原来还有一块「Claude 打开方式」（界面化对话 / 内嵌终端二选一），2026-12-01
// 按用户令整块去掉：内嵌终端跑 CLI 这种打开方式退役，顶栏 Claude 按钮固定开
// harness 界面化对话（harness/shell.js 的 claudeButtonAction）。只剩一个选项的
// 单选没有意义，所以不留「界面化对话」那一项。
//
// 2026-11-24 加的「AI 浏览器」总开关也曾在这一页，2026-12-03 按用户令整块去掉：
// AI 浏览器是常驻功能，不需要额外配置和控制（config 里那个键不再读写；老配置
// 里残留的值没有任何代码再看）。
async function _stRenderTermKeysPane(pane) {
  let tk = { right_action: 'ctrl_menu', auto_copy: false, term_font_size: 13, ui_zoom: 100 };
  let closeToTray = true;
  let snipHk = 'ctrl+alt+a';
  // v3.5.310 可配置搜索快捷键（页面内 keydown，非系统热键）
  let docHk = 'ctrl+f';
  let notesHk = 'ctrl+alt+f';

  // a239 B3-P2: 探活令牌——await 期间用户切到别的分区时，本渲染的迟到
  // innerHTML 会整体覆盖新分区内容（左导航与右侧内容分裂）
  const _mySec = Symbol('termKeys');
  pane._stSec = _mySec;
  try {
    const j = await (await fetch('/api/theme')).json();
    if (pane._stSec !== _mySec) return;   // 已被别的分区渲染接管
    if (j.ok && j.term_keys) tk = j.term_keys;
    if (j.ok) closeToTray = j.close_to_tray !== false;   // 缺省=开（config 旧版无此键）
    if (j.ok && typeof j.snip_hotkey === 'string') snipHk = j.snip_hotkey || '';
    if (j.ok && typeof j.doc_search_hotkey === 'string') docHk = j.doc_search_hotkey || 'ctrl+f';
    if (j.ok && typeof j.notes_search_hotkey === 'string') notesHk = j.notes_search_hotkey || 'ctrl+alt+f';
  } catch(_) {}
  if (pane._stSec !== _mySec) return;
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-label">终端设置</div>
      <div class="dd-sub">字号与快捷键行为。改动立即生效并持久保存。</div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">终端字号</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
          <button class="btn ghost" id="tkFontOut" title="缩小">－</button>
          <span id="tkFontVal" style="font-family:var(--font-mono);min-width:56px;text-align:center;">${Number(typeof termFontSize === 'number' ? termFontSize : tk.term_font_size) || 13} px</span>
          <button class="btn ghost" id="tkFontIn" title="放大">＋</button>
          <button class="btn ghost" id="tkFontReset" title="恢复 13px">↺ 重置</button>
        </div>
        <div class="dd-sub">10–24px，已开终端实时生效。快捷键：Ctrl+= 放大 / Ctrl+- 缩小 / Ctrl+0 恢复默认。</div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">右键行为</div>
        <div class="dd-row" style="margin-top:6px;display:flex;flex-direction:column;gap:8px;">
          ${_TK_OPTIONS.map(o => `
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;">
              <input type="radio" name="tkRight" value="${o.v}" ${tk.right_action === o.v ? 'checked' : ''} style="margin-top:3px;">
              <span><span style="font-weight:600;">${o.n}</span><br><span style="color:var(--muted);font-size:12px;">${o.d}</span></span>
            </label>`).join('')}
        </div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">选中自动复制</div>
        <label style="display:flex;align-items:center;gap:8px;margin-top:6px;cursor:pointer;">
          <input type="checkbox" id="tkAutoCopy" ${tk.auto_copy ? 'checked' : ''}>
          <span>鼠标选中终端文本后松开即自动复制（PuTTY 风格）</span>
        </label>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">固定快捷键（恒可用，不受上面配置影响）</div>
        <div class="dd-sub" style="margin-top:4px;">
          Ctrl+C 复制选中 / 发 ^C 中断　·　Ctrl+V 粘贴<br>
          Shift+右键 粘贴　·　Ctrl+右键 弹菜单（右键行为=ctrl_menu 时）　·　Ctrl+S 保存（编辑器）
        </div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">截图快捷键（全局）</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
          <input autocomplete="off" type="text" id="snipHk" value="${esc(snipHk)}" spellcheck="false" readonly
                 placeholder="点击录制按键…"
                 style="flex:1;font-family:var(--font-mono);padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--bg-input);color:var(--fg);cursor:pointer;">
          <button class="btn ghost" id="snipHkClear" title="清空=禁用全局快捷键">清除</button>
        </div>
        <div class="dd-sub" style="margin-top:4px;">点击输入框后直接按想要的组合键即录制并生效（Esc 取消）。功能键 F1–F12 可单键；字母/数字键需带修饰（Ctrl/Alt/Shift/Win）。点「清除」禁用。</div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">搜索快捷键</div>
        <div class="dd-sub" style="margin-top:4px;">改键立即生效（热更新，无需重启）。文档内搜索=当前日志/编辑器/终端/十六进制查看的查找；全库笔记搜索=跨全部笔记与文本文件检索（Ctrl+点击双链不受影响）。</div>
        <div class="dd-label" style="margin-top:10px;">文档内搜索（${esc(docHk)}）</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
          <input autocomplete="off" type="text" id="docHkInput" value="${esc(docHk)}" spellcheck="false" readonly
                 placeholder="点击录制按键…"
                 style="flex:1;font-family:var(--font-mono);padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--bg-input);color:var(--fg);cursor:pointer;">
        </div>
        <div class="dd-label" style="margin-top:10px;">全库笔记搜索（${esc(notesHk)}）</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
          <input autocomplete="off" type="text" id="notesHkInput" value="${esc(notesHk)}" spellcheck="false" readonly
                 placeholder="点击录制按键…"
                 style="flex:1;font-family:var(--font-mono);padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--bg-input);color:var(--fg);cursor:pointer;">
        </div>
        <div class="dd-sub" style="margin-top:4px;">录制与截图快捷键同款（Esc 取消）。两键请勿设成相同组合——撞车时全库搜索（页面捕获层）优先。</div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">CPU 优先</div>
        <div class="dd-row" style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap;" id="stBoostRow"></div>
        <label style="display:flex;gap:8px;align-items:center;margin-top:8px;font-size:12px;cursor:pointer;">
          <input type="checkbox" id="stBoostPower">
          <span>同时切换 Windows 高性能电源计划<span class="dd-sub" style="display:block;">（改系统全局设置；关闭或退出工具时还原原计划。笔记本耗电增加）</span></span>
        </label>
        <div class="dd-sub">工具与渲染进程提优先级，CPU 满载时界面不被挤压。标准档无感，高档激进。ormal。</div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">无GPU加速（虚拟机/远程桌面）</div>
        <div class="dd-row" style="margin-top:6px;">
          <button class="btn ghost" id="tkNoGpuToggle" style="width:100%;text-align:left;padding:8px 12px;"></button>
        </div>
        <div class="dd-sub">动画降帧（虚机/远程桌面建议开）：补间 100ms、循环动画 16 帧/周期、关毛玻璃——动画照常动，帧账单降一个量级。</div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">代码跳转快捷键</div>
        <div class="dd-row" style="display:flex;gap:10px;margin-top:8px;flex-wrap:wrap;align-items:flex-start;" id="stNavKeysRow"></div>
        <div class="dd-sub">转到定义 / 查找引用 / 符号搜索（跨文件找函数）。点输入框按新键即生效。</div>
      </div>
      <div class="dd-cur" style="margin-top:8px;">
        <div class="dd-label">关闭行为</div>
        <label style="display:flex;align-items:center;gap:8px;margin-top:6px;cursor:pointer;">
          <input type="checkbox" id="tkCloseToTray" ${closeToTray ? 'checked' : ''}>
          <span>点击窗口 ✕ 时最小化到系统托盘（单击托盘图标唤出，右键托盘可退出）</span>
        </label>
        <div class="dd-sub" style="margin-top:4px;">取消勾选则点 ✕ 直接退出程序。</div>
      </div>
      <div style="margin-top:8px;">
        <button class="btn primary" id="tkSave">保存</button>
      </div>
    </div>`;
  const fontVal = pane.querySelector('#tkFontVal');
  const syncFont = () => { fontVal.textContent = (termFontSize || 13) + ' px'; };
  syncFont();
  const doFont = (d) => {
    const fs = Math.max(10, Math.min(24, (termFontSize || 13) + d));
    if (fs === termFontSize) return;
    applyFontSettings(fs, uiZoom, false);   // 先热调预览（保存时才持久化）
    syncFont();
  };
  pane.querySelector('#tkFontOut').onclick = () => doFont(-1);
  pane.querySelector('#tkFontIn').onclick = () => doFont(1);
  pane.querySelector('#tkFontReset').onclick = () => { applyFontSettings(13, uiZoom, false); syncFont(); };
  pane.querySelector('#tkSave').onclick = async () => {
    const ra = pane.querySelector('input[name="tkRight"]:checked');
    const ac = pane.querySelector('#tkAutoCopy').checked;
    const ct = pane.querySelector('#tkCloseToTray').checked;
    try {
      const body = {term_keys: {right_action: ra ? ra.value : 'ctrl_menu', auto_copy: ac,
                                term_font_size: termFontSize, ui_zoom: uiZoom},
                    close_to_tray: ct};
      await fetch('/api/theme', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(body)});
      // 已开终端连接的配置热更新（下次 contextmenu 读 conn.termKeys）
      Object.values(connections).forEach(c => {
        if (c.termKeys) {
          c.termKeys.right_action = ra ? ra.value : 'ctrl_menu';
          c.termKeys.auto_copy = ac;
        }
      });
      showBanner('终端设置已保存');
    } catch(e) { showBanner('保存失败：' + e, 3000, true); }
  };
  // v2.3.12 截图快捷键：录制式（点输入框 → 按组合键 → 即刻热替换注册，
  // 成功才落盘）。旧版手输 text 改 readonly——键名拼错/顺序不对全靠人肉，
  // 用户要求直接录按键。
  const _hkInput = pane.querySelector('#snipHk');
  const _hkApply = async (val) => {
    try {
      const r = await fetch('/api/theme', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({snip_hotkey: val})});
      const j = await r.json();
      if (j.ok) { snipHk = val; showBanner(val ? `截图快捷键已应用：${val}` : '截图快捷键已禁用'); }
      else { showBanner(j.err || '快捷键无效', 3000, true); _hkInput.value = snipHk; }
    } catch (e) { showBanner('应用失败：' + e, 3000, true); _hkInput.value = snipHk; }
  };
  if (_hkInput) {
    let _rec = false;
    const _setRec = (on) => {
      _rec = on;
      _hkInput.placeholder = on ? '按下组合键…（Esc 取消）' : '点击录制按键…';
      _hkInput.style.borderColor = on ? 'var(--accent, #4a9eff)' : 'var(--border)';
    };
    _hkInput.addEventListener('click', () => {
      if (_rec) return;
      _hkInput.value = '';
      _setRec(true);
      _hkInput.focus();
    });
    _hkInput.addEventListener('keydown', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === 'Escape') { _hkInput.value = snipHk; _setRec(false); return; }
      const mod = [];
      if (e.ctrlKey) mod.push('ctrl');
      if (e.altKey) mod.push('alt');
      if (e.shiftKey) mod.push('shift');
      if (e.metaKey) mod.push('win');
      const k = (e.key || '').toLowerCase();
      const isFn = /^f([1-9]|1[0-2])$/.test(k);
      const isAlnum = /^[a-z0-9]$/.test(k);
      if (!isFn && !isAlnum) return;          // 只按修饰键/其他键：继续等
      if (isAlnum && !mod.length) {           // 裸字母/数字：提示后继续录
        _hkInput.value = '';
        _hkInput.placeholder = '字母/数字需搭配 Ctrl/Alt/Shift/Win…';
        return;
      }
      const combo = mod.concat([k]).join('+');
      _hkInput.value = combo;
      _setRec(false);
      _hkApply(combo);                        // 录到即用，无需再点按钮
    });
    _hkInput.addEventListener('blur', () => {
      if (_rec) { _hkInput.value = snipHk; _setRec(false); }
    });
    const _hkClear = pane.querySelector('#snipHkClear');
    if (_hkClear) _hkClear.onclick = () => {
      _hkInput.value = '';
      snipHk = '';
      _setRec(false);
      _hkApply('');                           // 空串=禁用
    };
  }

  // v3.5.310 可配置搜索快捷键：录制式（同截图快捷键交互），POST /api/theme
  // 落 config + 热更新 window._HK（消费端 hkMatch 即时生效，无需重启）。
  const _bindSearchHk = (inputId, curRef, field) => {
    const inp = pane.querySelector('#' + inputId);
    if (!inp) return;
    let rec = false;
    const setRec = on => {
      rec = on;
      inp.placeholder = on ? '按下组合键…（Esc 取消）' : '点击录制按键…';
      inp.style.borderColor = on ? 'var(--accent, #4a9eff)' : 'var(--border)';
    };
    inp.addEventListener('click', () => { if (rec) return; inp.value = ''; setRec(true); inp.focus(); });
    inp.addEventListener('keydown', e => {
      e.preventDefault(); e.stopPropagation();
      if (e.key === 'Escape') { inp.value = curRef.get(); setRec(false); return; }
      const mod = [];
      if (e.ctrlKey) mod.push('ctrl');
      if (e.altKey) mod.push('alt');
      if (e.shiftKey) mod.push('shift');
      const k = (e.key || '').toLowerCase();
      const isFn = /^f([1-9]|1[0-2])$/.test(k);
      if (!/^[a-z0-9]$/.test(k) && !isFn) return;   // 只收字母/数字/F1-F12
      if (!mod.length && !isFn) { inp.value = ''; inp.placeholder = '字母/数字需搭配 Ctrl/Alt/Shift（功能键可单键）…'; return; }
      inp.value = mod.concat([k]).join('+');
      setRec(false);
      (async () => {
        try {
          const r = await fetch('/api/theme', { method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ [field]: inp.value }) });
          const j = await r.json();
          if (j.ok) {
            curRef.set(inp.value);
            if (_HK) _HK[field === 'doc_search_hotkey' ? 'docSearch' : 'notesSearch'] = inp.value;
            showBanner('搜索快捷键已应用：' + inp.value + '（立即生效）');
          } else { showBanner(j.err || '保存失败', 3000, true); inp.value = curRef.get(); }
        } catch (e) { showBanner('保存失败: ' + e, 3000, true); inp.value = curRef.get(); }
      })();
    });
    inp.addEventListener('blur', () => { if (rec) { inp.value = curRef.get(); setRec(false); } });
  };
  const _docRef = { get: () => docHk, set: v => { docHk = v; } };
  const _notesRef = { get: () => notesHk, set: v => { notesHk = v; } };
  _bindSearchHk('docHkInput', _docRef, 'doc_search_hotkey');
  _bindSearchHk('notesHkInput', _notesRef, 'notes_search_hotkey');
  // a335（用户定调）：代码跳转快捷键属于「快捷键配置」，与截图/搜索快捷键
  // 放在同一页（原来挂在外观 pane，位置不对）。渲染时机与其他快捷键一致。
  _stNavKeysCard(pane);
  _stBoostCard(pane);   // a378：CPU 优先随用户令移入终端设置
  _stNoGpuCard(pane);   // a472：无GPU加速随用户令移入终端设置（性能类归堆）
}

// a472：无GPU加速开关卡（虚机/远程桌面的动画降帧档）——随用户令从外观页
// 迁入（性能设置归堆，CPU 优先同款先例）。跨页不再需要按钮互刷：两个开关
// 分居终端/外观两页，每次进页都整页重渲染、状态实时读取
function _stNoGpuCard(pane) {
  const btn = pane.querySelector('#tkNoGpuToggle');
  if (!btn) return;
  const sync = () => {
    const on = document.documentElement.hasAttribute('data-nogpu');
    // a570：外观性能模式已收窄为「只关毛玻璃」，不再覆盖本档动画行为
    btn.innerHTML = (ICO16 ? (on ? ICO16.zap : ICO16.monitor) + ' ' : '')
      + (on ? '<b style="color:var(--accent)">已开启</b><small style="color:var(--muted);font-weight:400;">　动画降帧</small>'
            : '已关闭<small style="color:var(--muted);font-weight:400;">　动画降帧，虚机/远程桌面建议开</small>');
  };
  btn.onclick = () => { toggleNoGpuMode(); sync(); };
  sync();
}

// 外部依赖分区的界面代际计数：设置页每显示一次这个分区，界面就整体重建一次
let _rsGen = 0;
// 这个分区此刻是不是「当前那一个安装任务」的跟随者（进度条与日志在跟着它刷新）。
// 自动准备的状态卡发现任务开始后要接上进度；而已经在跟随时再调一次 follow，日志会
// 从头重放一遍（新跟随者一接管就从头投递），所以先问它
let _rsFollowing = false;

// ---- 外部依赖安装（v4.1）：运行时依赖检测 + 离线资源包一键装 ----
// 数据源只有 /api/resources/status（manifest 由后端 MANIFEST 注入，前端
// 不硬编码项名——res_boot.MANIFEST 是唯一真源）。
// 勾选语义 = 「这一项本次要处理」，不是「跳过」：默认勾选的只有没装好的，
// 免得一次点击把全部项覆盖（.NET 要 UAC，Claude 是 270MB 拷贝）。
async function _stRenderResourcesPane(pane) {
  // 界面代际：分区每重建一次 +1。安装的界面回调只认自己这一代（见 _installUi）
  _rsGen += 1;
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-label">外部依赖安装</div>
      <div class="dd-sub">正常情况下不用管：打开工具时会自动把缺少的组件装好，进度在下面的「运行环境自动准备」里。再往下是手动安装 / 重装与下载源的设置；已有的 AI 配置不受影响。</div>
      <div class="dd-cur" id="rsAuto" style="margin-top:12px;"></div>

      <div class="dd-cur" style="margin-top:12px;">
        <div class="dd-label">资源包</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
          <input autocomplete="off" type="text" id="rsPkgPath" class="dd-input" spellcheck="false"
                 placeholder="选择或粘贴 .fcpk 资源包路径" style="flex:1;">
          <button class="btn ghost" id="rsPkgPick"><span>${ICO16.folderOpen}</span> 选择…</button>
          <button class="btn ghost icon-btn" id="rsRefresh" title="重新检测">⟳</button>
        </div>
        <div class="dd-sub" id="rsPkgInfo" style="margin-top:6px;">未选择资源包</div>
      </div>

      <div class="dd-cur" style="margin-top:14px;">
        <div class="dd-label" style="display:flex;justify-content:space-between;align-items:center;">
          <span>依赖清单（勾选 = 本次要安装/重装）</span>
          <span style="display:flex;gap:6px;">
            <button class="btn ghost" id="rsPickMiss" style="padding:2px 9px;font-size:11px;">全选缺项</button>
            <button class="btn ghost" id="rsPickNone" style="padding:2px 9px;font-size:11px;">全不选</button>
          </span>
        </div>
        <div id="rsList" style="margin-top:8px;font-size:12.5px;line-height:2.0;">检测中…</div>
      </div>

      <div class="dd-cur" style="margin-top:14px;">
        <div class="dd-label">镜像加速（在线安装下载源）</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;align-items:center;">
          <select id="rsMirror" class="dd-input" style="flex:1;" autocomplete="off"></select>
        </div>
        <div class="dd-sub" id="rsMirrorHint" style="margin-top:6px;">读取镜像配置…</div>
      </div>

      <div class="dd-cur" style="margin-top:14px;">
        <div class="dd-label">安装</div>
        <label style="display:flex;gap:8px;align-items:flex-start;margin-top:8px;font-size:12px;cursor:pointer;">
          <input type="checkbox" id="rsForce" style="margin-top:3px;">
          <span>强制重装（覆盖现有安装）
            <span class="dd-sub" style="display:block;margin-top:2px;">Node/Git 重装可能弹管理员提示。</span></span>
        </label>
        <div class="dd-actions" style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn primary" id="rsGo" disabled><span>${ICO16.wrench}</span> 离线包安装所选</button>
          <button class="btn ghost" id="rsOnlineGo" disabled title="">在线安装所选</button>
          <button class="btn ghost" id="rsCancel" style="display:none;">■ 取消</button>
        </div>
        <div class="dd-sub" id="rsNetInfo" style="display:none;margin-top:6px;">—</div>
        <div id="rsProg" style="display:none;margin-top:10px;">
          <div id="rsProgWrap" style="height:6px;background:var(--border);border-radius:3px;overflow:hidden;position:relative;">
            <div id="rsProgBar" style="height:100%;width:0;background:var(--accent);transition:width .3s;"></div>
          </div>
          <div class="dd-sub" id="rsProgTxt" style="margin-top:4px;">—</div>
        </div>
        <div class="dd-sub" id="rsErr" style="display:none;margin-top:6px;color:var(--neon-red);"></div>
        <div class="cs-log" id="rsLog" style="display:none;max-height:170px;overflow:auto;
             font-size:11px;margin-top:8px;"></div>
      </div>

      <div class="dd-note" id="rsNote"></div>
    </div>`;

  const $q = (sel) => pane.querySelector(sel);
  let _st = null;                 // 最近一次 status
  let _pkg = null;                // 最近一次包预检
  const _picked = new Set();      // 用户勾选的 kind（跨重渲染保留）

  // ---- 资源包选择 ----
  const pathBox = $q('#rsPkgPath');
  try {
    const saved = localStorage.getItem('fc_res_pkg');
    if (saved) pathBox.value = saved;
  } catch (_) {}

  async function loadPkg() {
    const p = pathBox.value.trim();
    const info = $q('#rsPkgInfo');
    if (!p) { _pkg = null; info.textContent = '未选择资源包'; paintList(); return; }
    info.textContent = '读取包信息…';
    try {
      const j = await (await fetch('/api/resources/package?path=' +
        encodeURIComponent(p))).json();
      if (!j.ok) { _pkg = null; info.textContent = '包不可用：' + (j.err || ''); paintList(); return; }
      _pkg = j;
      const kb = Object.keys(j.kinds || {});
      info.textContent = j.name + ' · ' + _ddFmtSize(j.size) +
        (j.created ? ' · ' + j.created : '') +
        ' · 含 ' + (kb.length ? kb.join('/') : '无') +
        (j.plain_len ? ' · 解压后 ' + _ddFmtSize(j.plain_len) : '');
      try { localStorage.setItem('fc_res_pkg', p); } catch (_) {}
      paintList();
    } catch (e) {
      _pkg = null; info.textContent = '读取失败：' + e; paintList();
    }
  }

  // ---- 依赖清单 ----
  function inPkg(kind) {
    if (!_pkg) return true;                 // 没选包时不置灰（点安装会提示）
    return !!(_pkg.kinds && _pkg.kinds[kind]);
  }

  // 这一项能不能勾：规则在 RES_PICK_RULES（文件顶部），这里把「包里有没有」接上
  function pickable(it) { return RES_PICK_RULES.pickable(it, inPkg); }
  function itemOf(kind) {
    return ((_st && _st.items) || []).filter(function (x) { return x.kind === kind; })[0];
  }

  function paintList() {
    const el = $q('#rsList');
    if (!_st) { el.textContent = '检测中…'; return; }
    const items = _st.items || [];
    const row = function (it) {
      const ok = inPkg(it.kind);
      const chk = _picked.has(it.kind) ? ' checked' : '';
      const may = pickable(it);
      // a455（第三轮审计 P2）：unknown=探测没跑出结论，不等于缺失——慢盘/
      // 杀毒首扫时 --version 会超时。原来一律渲染「✗ 缺失」并引导重装。
      const unk = !it.ok && it.state === 'unknown';
      const badge = it.ok
        ? '<span style="color:var(--accent)">✓ 已就绪</span>' +
          (it.ver ? ' <span style="color:var(--muted)">' + esc(it.ver) + '</span>' : '')
        : unk
        ? '<span style="color:var(--muted)">? 探测没有结论（稍后点「重新检测」）</span>'
        : '<span style="color:var(--neon-red)">✗ ' +
          esc(it.state === 'outdated' ? '版本过低' : '缺失') + '</span>';
      // unknown 的 detail 对文档工具照常显示（自审 D-16：探测为什么没出结论
      // ——起不来、超时——要看得见，别只给一个问号）
      const detail = (it.ok || (unk && it.group !== 'doc')) ? '' :
        ' <span style="color:var(--muted);font-size:11px;">' + esc(it.detail || it.fix || '') + '</span>';
      const hard = it.hard
        ? ' <span style="font-size:10px;border:1px solid var(--muted);padding:0 3px;' +
          'border-radius:3px;color:var(--muted);">必需</span>' : '';
      // 包内不含的三项：能在线装，复选框照常可用，标一句；两条通道都没有的
      // 标明「随安装包自带」，不可勾。**已就绪的项这两句都不标**：它们说的是「从哪儿
      // 装」，装好了的项没有这个问题——安装包装好的机器上，文档运行时与 qpdf 的
      // 「✓ 已就绪」后面跟着「包内不含 随安装包自带，不在这里安装」，看着像出了什么
      // 事（2026-12-07 用户令：直接显示已就绪就行）
      const nosrc = (ok || it.ok) ? '' :
        ' <span style="color:var(--warn,#c90);font-size:11px;">' +
        (it.online ? '包内不含（可在线安装）' : '包内不含') + '</span>';
      const bundled = (it.offline || it.online || it.ok) ? '' :
        ' <span style="color:var(--muted);font-size:11px;">随安装包自带，不在这里安装</span>';
      return '<label style="display:flex;gap:8px;align-items:flex-start;' +
        (may ? 'cursor:pointer;' : 'opacity:.5;cursor:not-allowed;') + '">' +
        '<input type="checkbox" data-kind="' + esc(it.kind) + '"' + chk +
        (may ? '' : ' disabled') + ' style="margin-top:6px;flex-shrink:0;">' +
        '<span>' + esc(it.name) + hard + ' — ' + badge + detail + nosrc + bundled +
        '</span></label>';
    };
    // D09：文档工具（后端条目上的 group === 'doc'）归到一个小标题下，说清
    // 装不装的影响。每一项「缺了影响什么」是后端并进 detail 的
    // （res_boot.probe_all），行里照旧显示 detail || fix
    const doc = items.filter(function (it) { return it.group === 'doc'; });
    let html = items.filter(function (it) { return it.group !== 'doc'; })
      .map(row).join('');
    if (doc.length) {
      html += '<div style="margin-top:10px;font-weight:600;">文档工具</div>' +
        '<div style="color:var(--muted);font-size:11px;margin-bottom:4px;">' +
        'AI 的文档技能使用，不装不影响其它功能</div>';
      // 内置技能的同步状态（D12；设计 6.11.4）：冲突、被本地修改、被禁用
      // 各占一行——这三种情况工具都不覆盖，要告诉用户是哪些
      const ds = _st.doc_skills || {};
      // 状态里是源名（docx）；给用户看落点名（fc-docx）——技能列表里看到的是它。
      // 老后端不给 names 映射时原样显示（2026-12-01 对抗审）
      const nm = ds.names || {};
      const shown = arr => (arr || []).map(x => nm[x] || x);
      const note = function (label, arr, color) {
        if (!arr || !arr.length) return '';
        return '<div style="font-size:11px;color:' + (color || 'var(--warn,#c90)') + ';">' +
          esc(label + arr.join('、')) + '</div>';
      };
      html += note('技能被本地修改，未更新：', shown(ds.local_modified)) +
        note('与自己安装的同名技能冲突，未覆盖：', shown(ds.conflicts)) +
        note('技能已禁用，未更新：', shown(ds.disabled)) +
        // 升级迁移：改名之前装在无前缀名字下的那份，被用户改过所以没动
        note('旧版的内置技能还在、被改过所以没动（新版是带 fc- 前缀的那个）：', ds.orphans) +
        note('旧版的内置技能已迁到带 fc- 前缀的落点：', shown(ds.adopted), 'var(--muted)');
      html += doc.map(row).join('');
    }
    el.innerHTML = html;
    el.querySelectorAll('input[data-kind]').forEach(function (cb) {
      cb.onchange = function () {
        if (cb.checked) _picked.add(cb.dataset.kind);
        else _picked.delete(cb.dataset.kind);
        syncGo();
      };
    });
    syncGo();
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function syncGo() {
    const busy = $q('#rsGo').dataset.busy === '1';
    $q('#rsGo').disabled = busy || _picked.size === 0;
    const og = $q('#rsOnlineGo');
    if (og) og.disabled = busy || _picked.size === 0;
  }

  // ---- 检测 ----
  async function loadStatus(pickDefaults, fresh) {
    // fresh=true：让后端跳过缓存重探一遍（「重新检测」按钮）。探测没出结论的项
    // 只缓存 15 秒，但点下去要立刻有反应（自审 D-5）
    try {
      const j = await (await fetch('/api/resources/status' + (fresh ? '?fresh=1' : ''))).json();
      _st = j;
      if (pickDefaults) {
        // a336R（第7轮 P2-4）：用户点过「忽略」的软资源不该被默认勾上——
        // 否则每次打开设置页都提示安装他明确不需要的东西。
        // 只勾有通道能装的（D-1）
        _picked.clear();
        RES_PICK_RULES.defaultPicks(j.items, j.ignored, inPkg).forEach(function (k) {
          _picked.add(k);
        });
      } else {
        // 保留已有勾选，但剔除已经没法装的（换包后包内没有、也没有在线通道的）
        Array.from(_picked).forEach(function (k) {
          const it = itemOf(k);
          if (!it || !pickable(it)) _picked.delete(k);
        });
      }
      paintList();
    } catch (e) {
      $q('#rsList').textContent = '检测失败：' + e;
    }
  }

  // ---- 在线可用性（a322 批2：net_check 禁用态）----
  let _net = null;   // {kind: {ok, code, err}}
  async function loadNet() {
    try {
      const j = await (await fetch('/api/resources/net_check')).json();
      if (!j.ok) return;
      // a595R（审计 #4）：后端改后台探测，pending = 首轮还没跑完——提示并
      // 稍后自动重探一次，不拿空表当「全不可达」吓用户
      if (j.pending) {
        const el0 = $q('#rsNetInfo');
        if (el0) { el0.style.display = ''; el0.textContent = '在线源探测中…（后台进行，稍后自动刷新）'; }
        setTimeout(function () { if ($q('#rsNetInfo')) loadNet(); }, 8000);
        return;
      }
      _net = j.net || {};
      const el = $q('#rsNetInfo');
      if (!el) return;
      const parts = Object.keys(_net).map(function (k) {
        const v = _net[k];
        return (v.ok ? '✓' : '✗') + ' ' + k;
      });
      el.style.display = '';
      el.textContent = '在线源连通性：' + parts.join('　') +
        '（✗ = 无网/被代理拦，请用离线包）';
      syncGo();
    } catch (_) { /* 静默——离线机器不该被报错刷屏 */ }
  }
  function netOk(k) {
    // a595 二批：后端 net_check 已镜像感知，npm/pip 成独立键（claude/
    // codegraph/pydeps 的真实网络面），旧键保留兜底
    if (k === 'claude' || k === 'codegraph') {
      const npm = _net && (_net.npm || _net.node);
      return !!(npm && npm.ok);
    }
    if (k === 'pydeps') {
      // a595R（审计 #2）：pip 键**存在但 false**（pip 面两源全断）时如实回
      // false——只有旧后端「无 pip 键」才退回 node 面，否则 node 面通 pip 面
      // 断的机器会被误判可装，白跑 7 个 pip 源
      if (_net && _net.pip !== undefined) return !!(_net.pip && _net.pip.ok);
      const n = _net && _net.node;        // 旧后端无 pip 键时退回 node 面
      return !!(n && n.ok);
    }
    return !!(_net && _net[k] && _net[k].ok);
  }

  // ---- 镜像加速（a595 二批：多源可选，默认镜像优先，保存即时生效）----
  let _mirrorBusy = false;
  async function loadMirror() {
    const sel = $q('#rsMirror'), hint = $q('#rsMirrorHint');
    if (!sel || !hint) return;
    try {
      const j = await (await fetch('/api/resources/mirror')).json();
      if (!j.ok) { hint.textContent = '镜像配置读取失败'; return; }
      sel.innerHTML = (j.options || []).map(function (o) {
        return '<option value="' + esc(o.id) + '"' +
          (o.id === j.mode ? ' selected' : '') + '>' + esc(o.name) + '</option>';
      }).join('');
      hint.textContent = j.desc +
        '。下载失败自动逐源重试（官方恒在候选列表内兜底）；改选即保存、即时生效，无需重启。';
      sel.onchange = async function () {
        if (_mirrorBusy) return;
        _mirrorBusy = true;
        sel.disabled = true;    // a595R（审计 #7）：在途期间禁选，防「显示已改、后端未存」的假档位
        try {
          const r = await (await fetch('/api/resources/mirror', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode: sel.value })
          })).json();
          if (r.ok) {
            hint.textContent = r.desc + '。已保存并即时生效。';
            loadNet();    // 服务端已清 net_check 缓存——重探刷新连通性行
          } else {
            hint.textContent = '保存失败：' + (r.err || '') ;
          }
        } catch (e) { hint.textContent = '保存失败：' + e; }
        sel.disabled = false;
        _mirrorBusy = false;
      };
    } catch (e) { hint.textContent = '镜像配置读取失败：' + e; }
  }

  // ---- 安装 ----
  async function doInstall(mode) {
    const online = mode === 'online';
    const path = pathBox.value.trim();
    if (!online && !path) { showBanner('请先选择 .fcpk 资源包', 4000, true); return; }
    // 按模式剔掉这条通道装不了的（自审 D-11：包内不含的三项用离线包装不了，
    // 但可以在线装——同一个复选框管两个按钮，所以到这里才分）
    const picked = Array.from(_picked);
    if (!picked.length) return;
    const sel = RES_PICK_RULES.kindsFor(picked, (_st && _st.items) || [], mode, inPkg);
    const kinds = sel.kinds;
    if (!kinds.length) {
      showBanner(online ? '勾选的项都没有在线安装通道'
                        : '勾选的项包内都不含：换一个资源包，或点「在线安装所选」', 5000, true);
      return;
    }
    if (sel.dropped.length) {
      showBanner('已跳过包内不含的：' + sel.dropped.join('、') +
                 '（它们可以点「在线安装所选」）', 6000, true);
    }
    if (online) {
      const off = kinds.filter(function (k) { return !netOk(k); });
      const un = kinds.filter(function (k) { return k === 'bili' || k === 'onlyoffice'; });
      if (un.length) { showBanner(un.join('、') + ' 无官方稳定直链——请用离线包安装', 5000, true); return; }
      if (off.length) {
        const ok = await _ddConfirm('部分源不可达',
          '以下资源的在线源当前不可达，大概率会失败：' + off.join('、') + '\n\n仍要尝试？（无网/被代理拦建议改用离线包）');
        if (!ok) return;
      }
    }
    const force = $q('#rsForce').checked;
    // 强制重装 + 勾了已就绪项 → 二次确认（这是要覆盖人家能用的安装）
    if (force) {
      const ready = kinds.filter(function (k) {
        const it = (_st.items || []).filter(function (x) { return x.kind === k; })[0];
        return it && it.ok;
      });
      if (ready.length) {
        const ok = await _ddConfirm('强制重装',
          '将覆盖以下已就绪的项：' + ready.join('、') +
          '\n\n.Node/Git 可能弹管理员提示；Claude 会先备份再替换（失败自动回滚）。继续？');
        if (!ok) return;
      }
    }
    const logEl = $q('#rsLog'), errEl = $q('#rsErr'), prog = $q('#rsProg');
    logEl.style.display = ''; logEl.innerHTML = '';
    errEl.style.display = 'none';
    prog.style.display = '';
    $q('#rsProgBar').style.width = '0';
    $q('#rsProgTxt').textContent = online ? '在线安装准备…' : '准备…';
    $q('#rsGo').dataset.busy = '1'; syncGo();
    $q('#rsCancel').style.display = '';
    if (!ResPanel.install) {
      errEl.style.display = ''; errEl.textContent = '前端未加载 resources.js';
      // a328（第5轮 P3-2）：这条路径不走 onDone，busy 必须在这里清——
      // 否则 #rsGo/#rsOnlineGo 永久灰，用户只能刷新整页。
      $q('#rsGo').dataset.busy = ''; syncGo();
      $q('#rsCancel').style.display = 'none';
      prog.style.display = 'none';
      return;
    }
    // 回调只认自己这一代界面（分区每重建一次，代际 +1）。旧代的回调一律静默：
    // 原先只探「#rsGo 在不在」，重开设置页后新界面里也有 #rsGo——旧安装的回调
    // 照样跑，往已经不在页面上的旧节点里写日志，结束时还再弹一次横幅
    // （2026-11-30 用户报：安装中关掉设置页再打开，进度和日志都没了）
    ResPanel.install(Object.assign(
      { path: online ? '' : path, kinds: kinds, force: force,
        mode: online ? 'online' : 'offline' },
      _installUi(online)));
  }

  // 一个安装任务的界面回调。doInstall 发起时用，_rsAttach 接回进行中的任务时也用
  // ——同一套，所以重开后看到的进度、日志、结束提示与不关页面时一模一样。
  function _installUi(online) {
    // 记下自己属于哪一代界面：分区每重建一次 _rsGen 就 +1，旧代的回调从此静默
    const myGen = _rsGen;
    const alive = () => myGen === _rsGen && !!$q('#rsGo');
    _rsFollowing = true;          // 这套回调只会交给一次跟随：交出去时它就是在场的那一个
    // DOM 更新一律「现查 + 判空」：安装中切到别的设置分区时 #stPane 被整体替换
    // （全审 N2 实锤：回调里 .style 抛 TypeError，该轮 .then 中断，轮询空转不收尾）
    return {
      onLog: function (msg) {
        if (!alive()) return;
        const logEl = $q('#rsLog');
        if (!logEl) return;
        const d = document.createElement('div');
        d.textContent = msg;
        logEl.appendChild(d);
        logEl.scrollTop = logEl.scrollHeight;
      },
      onTick: function (s) {
        if (!alive()) return;
        const bar = $q('#rsProgBar'), txt = $q('#rsProgTxt'), wrap = $q('#rsProgWrap');
        // a355R（第21轮）：不确定进度（跑外部安装器/复制上万小文件）——百分比
        // 无意义，改成流动条纹 + 文案里的等待秒数。否则用户看到一条不动的 0%
        // 进度条，以为卡死（实测 OnlyOffice 静默安装 10 分钟）。
        if (s.indeterminate) {
          if (wrap) wrap.classList.add('indeterminate');
          if (bar) bar.style.width = '100%';
          if (txt) txt.textContent = (s.phase || '正在安装') +
            (s.cancelling ? ' · 正在取消…' : '');
          return;
        }
        if (wrap) wrap.classList.remove('indeterminate');
        const tot = s.total || 0, cur = s.bytes || 0;
        const pct = tot ? Math.min(100, Math.round(cur * 100 / tot)) : 0;
        if (bar) bar.style.width = pct + '%';
        // R8-4：在线模式 done/total 是 kind 计数——按「x / n 项」展示，
        // 不走字节格式化（离线模式才是字节数）
        const sizeTxt = online
          ? (cur + ' / ' + tot + ' 项')
          : (_ddFmtSize(cur) + ' / ' + _ddFmtSize(tot));
        if (txt) txt.textContent = (s.phase || '') +
          (tot ? ' · ' + sizeTxt + ' (' + pct + '%)' : '') +
          (s.cancelling ? ' · 正在取消…' : '');
      },
        onDone: function (r) {
          // 先弹横幅，再管界面（2026-12-01 评审；同日对抗审更正）。这个回调只在
          // 「没人接管」时才会触发——轮询器一被接管就 stop，迟到的回应作废。页面不
          // 在了（切到别的分区；或分区重建过、新实例还没接管——它正在读状态，或
          // 读取失败）就只弹横幅，不碰界面。
          // 原先第一行就 return，装完、取消、失败都没有任何提示；中间曾改成按
          // 「代变了」直接 return，而那正是没人接管的窗口（alive 本来就含「代没变」）
          // lost：与任务的连接断了（后端重启、一次非 JSON 响应），不是任务失败——
          // 任务多半还在后台跑，不能说成「安装失败」
          _rsFollowing = false;
          const lost = !!r.lost;
          const lostMsg = '与安装任务的连接中断了，任务可能仍在后台进行（稍后重开设置页可接回进度）';
          // 无网跳过的那一轮（自动准备）：后端报 ok 但什么都没装——不说「完成」，只说原因
          const doneMsg = () => (r.no_net ? (r.note || '网络不通，这次没有下载')
                                          : (r.note ? ('资源安装完成 · ' + r.note) : '资源安装完成'));
          if (!alive()) {
            if (r.ok)
              showBanner(doneMsg(), r.note ? 9000 : 4500);
            else if (lost)
              showBanner(lostMsg, 8000, true);
            else
              showBanner(r.cancelled ? '已取消安装' : ('安装失败：' + (r.err || '')),
                         r.cancelled ? 4000 : 6000, !r.cancelled);
            return;
          }
          $q('#rsGo').dataset.busy = '';
          const cancelBtn = $q('#rsCancel');
          if (cancelBtn) cancelBtn.style.display = 'none';
          syncGo();
          const prog = $q('#rsProg'), errEl = $q('#rsErr');
          if (prog) prog.style.display = 'none';
          if (!r.ok && errEl) {
            errEl.style.display = '';
            errEl.textContent = lost ? lostMsg : (r.err || '安装失败');
          }
          if (r.ok) {
            // a333R：软项缺失不判失败，但必须如实告知（原来说"完成"盖过去了）
            showBanner(doneMsg(), r.note ? 9000 : 4500);
          } else if (lost) {
            showBanner(lostMsg, 8000, true);
          } else if (r.cancelled) {
            showBanner('已取消安装', 4000);
          }
          loadStatus(false);
      }
    };
  }

  // 分区每次重建都来接一次「当前那一个」安装任务（2026-11-30 用户报）。任务在
  // 后端后台跑，关掉设置页不会停它：还在跑就把进度条和已有的日志从头接上，继续
  // 跟随到结束；刚跑完的那一次把结果和日志摆出来——别让人关一次页面就再也查不
  // 到「刚才为什么失败」。自动准备发起的安装也是任务，同样在这里接上。
  async function _rsAttach() {
    if (!ResPanel.follow) return;
    const myGen = _rsGen;
    let s;
    try { s = await (await fetch('/api/resources/poll')).json(); } catch (_) { return; }
    // 没跑过任务；或者等接口的这会儿分区又重建了——那一代自己会再接
    if (!s || !s.ts || myGen !== _rsGen || !$q('#rsLog')) return;
    const logEl = $q('#rsLog'), errEl = $q('#rsErr'), prog = $q('#rsProg');
    logEl.style.display = ''; logEl.innerHTML = '';
    errEl.style.display = 'none';
    const mode = s.mode === 'online' ? 'online' : 'offline';
    if (s.running) {
      prog.style.display = '';
      $q('#rsProgWrap').classList.add('indeterminate');
      $q('#rsProgBar').style.width = '100%';
      $q('#rsProgTxt').textContent = '安装进行中，已接上进度…';
      $q('#rsGo').dataset.busy = '1'; syncGo();
      const cancelBtn = $q('#rsCancel');
      if (cancelBtn) cancelBtn.style.display = '';
      ResPanel.follow(_installUi(mode));
      return;
    }
    prog.style.display = 'none';
    // 结束超过半小时的不再翻旧账：日志最多 400 条，早先的那次多半已被后来的覆盖
    const age = Date.now() / 1000 - (s.ended_at || 0);
    if (!s.ended_at || age > 1800) { logEl.style.display = 'none'; return; }
    const head = document.createElement('div');
    head.style.color = s.ok_done ? 'var(--accent)' : 'var(--neon-red)';
    head.textContent = '上一次安装（' + new Date(s.ended_at * 1000).toLocaleTimeString() + '）'
      + (s.cancelled ? '已取消' : s.ok_done ? '完成' : '没有成功');
    logEl.appendChild(head);
    for (const l of (s.log || [])) {
      if (!l) continue;
      const d = document.createElement('div');
      d.textContent = l.msg || '';
      logEl.appendChild(d);
    }
    logEl.scrollTop = logEl.scrollHeight;
    if (!s.ok_done && s.err) {
      errEl.style.display = '';
      errEl.textContent = s.err;
    }
  }

  // ---- 事件 ----
  $q('#rsPkgPick').onclick = async function () {
    let p = '';
    try {
      if (window.pywebview && pywebview.api && pywebview.api.pick_any) {
        const r = await pywebview.api.pick_any();
        p = (typeof r === 'string') ? r : ((r && r.path) || '');
      }
    } catch (_) {}
    if (!p) p = window.prompt('资源包完整路径（*.fcpk）：', pathBox.value || '') || '';
    if (!p) return;
    pathBox.value = p.trim();
    loadPkg();
  };
  pathBox.onchange = loadPkg;
  $q('#rsRefresh').onclick = async function () {
    await loadStatus(false, true);          // 重新检测：跳过后端的探测缓存
    if (pathBox.value.trim()) loadPkg();
  };
  $q('#rsPickMiss').onclick = function () {
    _picked.clear();
    // a336R（第7轮 P2-4）：已忽略的软资源不参与「全选缺项」；有通道能装的才勾
    RES_PICK_RULES.defaultPicks((_st && _st.items) || [], (_st && _st.ignored) || [], inPkg)
      .forEach(function (k) { _picked.add(k); });
    paintList();
  };
  $q('#rsPickNone').onclick = function () { _picked.clear(); paintList(); };
  $q('#rsGo').onclick = () => doInstall('offline');
  $q('#rsOnlineGo').onclick = () => doInstall('online');
  $q('#rsCancel').onclick = function () {
    if (ResPanel && ResPanel.cancel) ResPanel.cancel();
    $q('#rsProgTxt').textContent = '正在取消…';
  };

  // 首次：检测 + 按默认规则勾选；有已保存的包路径则顺带预检 + 在线源连通性
  await loadStatus(true);
  if (pathBox.value.trim()) loadPkg();
  loadNet();
  loadMirror();
  loadClaudeLatest();
  // 接回「当前那一个」安装任务：还在跑就续上进度与日志，刚跑完的把结果摆出来
  _rsAttach();
  // 首启自动准备的状态卡（最上面那块）：每一项的状态与原因、下载进度、
  // 暂停 / 继续 / 跳过 / 重试、总开关。任务开始后由它提醒本分区去跟随
  // 任务开始后（或发现已有任务在跑）由状态卡提醒本分区去接上它。已经在跟随就不重复
  // （新跟随者一接管，日志会从头再投递一遍）。进度条 / 日志 / 按钮状态与 _rsAttach
  // 的「还在跑」分支一致：不管任务是从哪儿发起的，这个分区看到的都一样
  const followTask = () => {
    if (_rsFollowing) return;
    const prog = $q('#rsProg'), logEl = $q('#rsLog');
    if (!prog || !logEl) return;
    prog.style.display = '';
    $q('#rsProgWrap').classList.add('indeterminate');
    $q('#rsProgBar').style.width = '100%';
    $q('#rsProgTxt').textContent = '安装进行中…';
    logEl.style.display = ''; logEl.innerHTML = '';
    $q('#rsErr').style.display = 'none';
    $q('#rsGo').dataset.busy = '1'; syncGo();
    const cancelBtn = $q('#rsCancel');
    if (cancelBtn) cancelBtn.style.display = '';
    ResPanel.follow(_installUi(true));
  };
  const autoHost = $q('#rsAuto');
  if (autoHost && ResPanel && ResPanel.follow) mountAutoPrepare(autoHost, { follow: followTask });

  // ---- claude 在线升级（a322 批3）：已装 vs npm registry 最新 ----
  async function loadClaudeLatest() {
    try {
      const r = await fetch('/api/resources/latest?kind=claude');
      const j = await r.json();
      const host = $q('#rsClaudeUp');
      if (host) host.remove();
      if (!j.ok || !j.latest) return;
      const box = $q('#rsList');
      if (!box) return;
      const el = document.createElement('div');
      el.id = 'rsClaudeUp';
      el.style.cssText = 'margin-top:6px;padding:6px 10px;border:1px dashed var(--border);border-radius:6px;font-size:12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;';
      const cur = j.current || '未装';
      el.innerHTML = '<span>Claude CLI 版本：已装 <b>' + esc(cur) + '</b> · npm 最新 <b>' +
        esc(j.latest) + '</b></span>';
      if (j.upgradable) {
        const b = document.createElement('button');
        b.className = 'btn ghost';
        b.style.cssText = 'padding:2px 10px;font-size:11px;';
        b.textContent = '⬆ 在线升级到 ' + j.latest;
        b.onclick = async () => {
          const ok = await _ddConfirm('在线升级 Claude CLI',
            'npm install -g @anthropic-ai/claude-code（免提权，覆盖安装 ' + esc(cur) + ' → ' + esc(j.latest) + '）？\n\n需联网；升级中 Claude 会话请先保存。');
          if (!ok) return;
          _picked.clear(); _picked.add('claude'); paintList();
          doInstall('online');
        };
        el.appendChild(b);
      } else {
        const s = document.createElement('span');
        s.className = 'dd-sub';
        s.textContent = '（已是最新）';
        el.appendChild(s);
      }
      box.appendChild(el);
    } catch (_) { /* 无网静默 */ }
  }
}

// ---- API 配置子页（v2.25 重排）：配置方案最前（最常用）→ API 配置表单 → 底部操作 ----
// 新建配置模式：表单全空白，保存=写 settings.json + 存为新方案一步完成。
// 获取模型：按 base_url+token 探测网关模型列表，成功后模型映射各档变可下拉。
let _stApiNewMode = false;
let _stApiModels = null;      // 探测到的模型 id 列表（datalist 下拉源）
let _stApiModelsOpen = null;  // 多方案并存：方案卡里正展开着模型表的那个方案名（重渲后恢复展开）
async function _stRenderApiPane(pane) {
  // 模型映射档位（v2.25 对齐 cc_switch：5 角色档 + 默认兜底，砍 Flash 档）。
  // 档位是「模型别名」：Claude Code 按档位名请求模型，这里填的是该档位在本
  // 网关下真正对应的模型名。名字与型号无关（网关没有 Opus，就把最强模型填
  // 在 Opus 档），所以每一档都要写清「什么时候会用到它」，否则配置者填不对。
  // Flash 键（ANTHROPIC_DEFAULT_FLASH_MODEL）不再在 UI 出现，但后端兼容保留
  // ——settings/旧方案快照里已有的值照常生效，UI 不显示不修改。
  const M_SLOTS = [
    ['sonnet','Sonnet','日常主力档。点名 sonnet 时映射到这里，适合大部分普通任务。'],
    ['opus','Opus','最强推理档。任务点名 opus 时（/model 选 Opus、子代理指定 opus）实际调到这里填的模型。'],
    ['fable','Fable','网关侧档位。点名 fable 时映射到这里；不清楚填什么就留空。'],
    ['haiku','Haiku','快速轻量档。生成标题、摘要等后台小任务常走这档，填个便宜快的模型即可。'],
    ['subagent','子代理','Task 子代理会话默认使用的模型（子代理不单独指定档位时用这个）。']];
  const NEW = !!_stApiNewMode;
  // 小白化（2026-12-05 用户令）：最前面是「连接 AI」向导——选服务商、粘贴密钥就完事；
  // 下面原来那一整块手动表单收进「高级设置」（功能一个不少，默认收起）
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-cur" id="aiWizard"></div>
      <details class="dd-cur" id="apiAdvanced"${NEW ? ' open' : ''}>
      <summary style="cursor:pointer;font-size:11px;font-weight:600;color:var(--fg-bright);user-select:none;margin-bottom:12px;">高级设置（手动填网关地址与模型）</summary>
      <div class="dd-cur">
        <div class="dd-label" style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <span>配置方案（每家一套：网关、密钥与它自己的模型表）</span>
          <button class="btn ghost" id="profNew" title="新建一套配置：下方表单清空，填好保存即成新方案"
                  style="padding:3px 10px;font-size:11px;flex-shrink:0;${NEW ? 'display:none;' : ''}">＋ 新建配置</button>
        </div>
        <div id="profList" style="margin-top:10px;margin-bottom:4px;display:flex;flex-direction:column;gap:8px;"></div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:14px;">
          <input autocomplete="off" type="text" id="profName" class="dd-input" spellcheck="false"
                 placeholder="${NEW ? '必填——新配置将保存为这个方案名' : '方案名，如：配置1 / 智谱 / 中转站'}" style="flex:1;${NEW ? 'border-color:var(--accent);' : ''}">
          <button class="btn ghost" id="profSaveCur" title="把当前 settings.json 整份（含 Token、网关、模型映射等）存为方案"
                  style="${NEW ? 'display:none;' : ''}"><span>${ICO16.save}</span> 存当前为方案</button>
        </div>
        <div class="dd-sub" style="margin-top:8px;">每个方案是一家人工智能服务商（网关、密钥、它自己的模型表）。「设为默认」只影响终端里的 claude、机器人与没选过模型的新会话；已有会话用哪一家的哪个模型，在会话的模型菜单里选，互不影响。</div>
      </div>
      <div class="dd-cur" style="padding-top:14px;border-top:1px solid var(--border);">
        <div class="dd-label">Claude API 配置${NEW ? '<span style="color:var(--accent);">（新建中——下方已清空，填好后点「保存为新方案」）</span>' : ''}</div>
        <div class="dd-sub">写入 ~/.claude/settings.json 的 env——留空的项不改动。改动对新开的 Claude 会话生效。</div>
        <div class="dd-label" style="margin-top:12px;">API Token（ANTHROPIC_AUTH_TOKEN）</div>
        <div class="dd-row" style="display:flex;gap:6px;margin-top:6px;">
          <input type="text" id="apiTokenInput" class="dd-input" spellcheck="false" autocomplete="off"
                 placeholder="${NEW ? 'sk-…（新方案的 Token）' : 'sk-…（留空保持不变）'}" style="flex:1;">
          <button class="pass-eye" id="apiTokenEye" type="button" title="显示/隐藏完整 Token"
                  style="width:32px;height:32px;flex-shrink:0;">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path>
              <circle cx="12" cy="12" r="3"></circle>
            </svg>
          </button>
        </div>
        <div class="dd-label" style="margin-top:12px;">BASE_URL（网关地址，随方案切换）</div>
        <div class="dd-row" style="display:flex;gap:8px;margin-top:6px;">
          <input autocomplete="off" type="text" id="apiBaseUrl" class="dd-input" spellcheck="false"
                 placeholder="http://…（留空保持不变）" style="flex:1;">
          <button class="btn ghost" id="apiProbe" title="按上面的 BASE_URL + Token 向网关拉取可用模型列表"
                  style="flex-shrink:0;white-space:nowrap;"><span>${ICO16.search}</span> 获取模型</button>
        </div>
        <div class="dd-sub" id="apiProbeOut" style="margin-top:6px;">${_stApiModels ? '已获取 ' + _stApiModels.length + ' 个模型——模型映射框可下拉选择' : '获取模型后，模型映射框可直接下拉选择'}</div>
        <div class="dd-label" style="margin-top:12px;">模型映射（MODEL 与 _NAME 成对写入，留空不改）</div>
        <div style="display:grid;grid-template-columns:1fr;gap:8px;margin-top:8px;">
          ${M_SLOTS.map(([k, n, tip]) => `
            <label title="${tip}" style="display:flex;align-items:center;gap:6px;min-width:0;cursor:help;">
              <span style="flex-shrink:0;width:50px;font-size:11px;color:var(--muted);">${n}</span>
              <input autocomplete="off" type="text" name="dd_mk_${k}" class="dd-input" data-mk="${k}" spellcheck="false"
                     placeholder="不改" style="flex:1;min-width:0;">
              <button type="button" class="btn ghost" data-mk1m="${k}" title="声明支持 1M：给模型名加/去 [1M] 后缀（网关按此后缀提供百万级上下文）"
                      style="flex-shrink:0;padding:2px 7px;font-size:10px;">1M</button>
            </label>`).join('')}
          <label title="默认兜底模型（ANTHROPIC_MODEL）：未明确落到上面 5 个角色档的请求都用它。新开的会话默认用它，也是本工具模型下拉里显示的那一项。" style="display:flex;align-items:center;gap:6px;min-width:0;cursor:help;">
            <span style="flex-shrink:0;width:50px;font-size:11px;color:var(--muted);">兜底</span>
            <input autocomplete="off" type="text" name="dd_mk_main" class="dd-input" data-mk="main" spellcheck="false"
                   placeholder="不改" style="flex:1;min-width:0;">
            <button type="button" class="btn ghost" data-mk1m="main" title="声明支持 1M：给模型名加/去 [1M] 后缀"
                    style="flex-shrink:0;padding:2px 7px;font-size:10px;">1M</button>
          </label>
        </div>
        <div class="dd-sub" style="margin-top:8px;">档位是「模型别名」：名字不代表型号（网关没有 Opus，就把最强模型填进 Opus 档）。鼠标悬停每档看它什么时候被用到。<b>1M</b> 按钮 = 声明该档用百万级上下文版本（模型名加/去 <b>[1M]</b> 后缀）。</div>
        <div class="dd-label" style="margin-top:14px;">上下文窗口与自动压缩</div>
        <div style="display:grid;grid-template-columns:1fr;gap:8px;margin-top:8px;">
          <label style="display:flex;align-items:center;gap:6px;min-width:0;">
            <span style="flex-shrink:0;width:64px;font-size:11px;color:var(--muted);">压缩窗口</span>
            <input autocomplete="off" type="text" id="apiCtxWindow" class="dd-input" spellcheck="false" placeholder="不改" style="flex:1;min-width:0;">
          </label>
          <label style="display:flex;align-items:center;gap:6px;min-width:0;">
            <span style="flex-shrink:0;width:64px;font-size:11px;color:var(--muted);">最大上下文</span>
            <input autocomplete="off" type="text" id="apiMaxCtx" class="dd-input" spellcheck="false" placeholder="不改" style="flex:1;min-width:0;">
          </label>
          <label style="display:flex;align-items:center;gap:6px;min-width:0;">
            <span style="flex-shrink:0;width:64px;font-size:11px;color:var(--muted);">压缩阈值%</span>
            <input autocomplete="off" type="text" id="apiCompactPct" class="dd-input" spellcheck="false" placeholder="不改" style="flex:1;min-width:0;">
          </label>
        </div>
        <div class="dd-sub" style="margin-top:6px;">压缩窗口 / 最大上下文 = tokens（如 200000），一般不用填：工具里的会话按每个模型的模型表定窗口，这两项只对终端里直接运行的 claude 起作用。压缩阈值 = 用到窗口的百分之几时自动压缩（如 85），留空 = 90%；终端里的 claude 由它自己换算，会略早一点。</div>
      </div>
      <div class="dd-row" style="display:flex;align-items:center;gap:10px;margin-top:14px;">
        <button class="btn primary" id="apiSaveAll">${NEW ? '<span>' + ICO16.save + '</span> 保存为新方案' : '<span>' + ICO16.save + '</span> 保存配置'}</button>
        ${NEW ? '<button class="btn ghost" id="apiNewCancel">取消新建</button>' : ''}
        <span class="dd-sub" style="margin:0;">保存后新开的 Claude 会话生效（运行中的会话不变）。</span>
      </div>
      <div class="dd-actions" style="margin-top:16px;">
        <button class="btn ghost" id="apiOpenSettings" title="在工具内打开 settings.json（Monaco 编辑）"><span>${ICO16.folderOpen}</span> 打开 settings.json</button>
        <button class="btn ghost" id="apiProvision" title="恢复 Claude 默认配置（settings 缺省项补全 + statusline 重铺 + 自带 MCP 注册/授权；已有配置不动，statusline 强制覆盖）">↺ 恢复 Claude 默认配置</button>
      </div>
      <div class="dd-note" id="apiNote"></div>
      </details>
    </div>`;
  const tokEl = pane.querySelector('#apiTokenInput');
  const eyeEl = pane.querySelector('#apiTokenEye');
  // 眼睛图标随状态切换（SSH 密码框同款语义：明文可见=开眼，掩码/隐藏=划线眼）
  const EYE_OPEN_SVG = eyeEl.innerHTML;
  const EYE_OFF_SVG = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"></path>
      <line x1="1" y1="1" x2="23" y2="23"></line>
    </svg>`;
  const syncEye = () => {
    const showing = tokEl.dataset.mode === 'full' || tokEl.dataset.mode === 'edit';
    eyeEl.innerHTML = showing ? EYE_OPEN_SVG : EYE_OFF_SVG;
    eyeEl.title = showing ? 'Token 可见中，点击隐藏' : 'Token 已隐藏，点击显示';
  };
  let tokenFull = '';        // 完整 token（GET 拿到；眼睛显示 / 获取模型用）
  const setTokMasked = () => {
    if (!tokenFull) { tokEl.value = ''; tokEl.dataset.mode = 'empty'; syncEye(); return; }
    const masked = tokenFull.length > 16 ? tokenFull.slice(0, 8) + '…' + tokenFull.slice(-4) : '已设置';
    tokEl.value = masked; tokEl.dataset.mode = 'masked'; tokEl.style.color = 'var(--muted)';
    syncEye();
  };
  const setTokFull = () => {
    tokEl.value = tokenFull; tokEl.dataset.mode = 'full'; tokEl.style.color = '';
    syncEye();
  };
  const refresh = async () => {
    try {
      const j = await (await fetch('/api/claude/api_config')).json();
      tokenFull = j.token || '';
      if (!NEW) {
        if (j.has_token) setTokMasked();
        else { tokEl.value = ''; tokEl.dataset.mode = 'empty'; tokEl.style.color = ''; }
      } else { tokEl.dataset.mode = 'edit'; }
      pane.querySelector('#apiBaseUrl').value = NEW ? '' : (j.base_url || '');
      pane.querySelector('#apiBaseUrl').placeholder = NEW ? 'http://…（新方案的网关地址）'
        : ((j.base_url || j.default_base_url) + '（当前）');
      const models = NEW ? {} : (j.models || {});
      pane.querySelectorAll('[data-mk]').forEach(i => {
        i.value = models[i.dataset.mk] || '';
        i.placeholder = NEW ? '新方案的模型' : (models[i.dataset.mk] ? '当前 ' + models[i.dataset.mk] : '未设置');
      });
      const fill = (sel, v) => {
        const el = pane.querySelector(sel);
        el.value = NEW ? '' : (v || '');
        el.placeholder = NEW ? '新方案的值' : (v ? '当前 ' + v : '未设置');
      };
      fill('#apiCtxWindow', j.ctx_window); fill('#apiMaxCtx', j.max_ctx); fill('#apiCompactPct', j.compact_pct);
      pane.querySelector('#apiNote').textContent = 'settings.json 路径：' + j.settings_path;
    } catch(e) { tokEl.placeholder = '读取失败: ' + e; }
    invalidateModels();   // 重渲/切方案后 base_url 已换人，旧列表一律作废，须重新获取
  };
  // ---- 模型下拉浮层（v2.25）：原生 datalist 交互太弱（箭头悬停才出现、
  // 匹配行为怪，用户实测「下拉不生效」）——自绘浮层，点击输入框即弹列表 ----
  let mdlPop = null;
  const closeMdlPop = () => { if (mdlPop) { mdlPop.remove(); mdlPop = null; } };
  // 列表有效性只归「获取模型」按钮管：成功才有列表，失败/改地址即作废（浮层
  // 每次弹出时现读 _stApiModels，所以作废只需清变量 + 收浮层 + 刷提示文案）
  const invalidateModels = () => {
    if (!_stApiModels) return;
    _stApiModels = null;
    closeMdlPop();
    const out = pane.querySelector('#apiProbeOut');
    if (out) out.textContent = '获取模型后，模型映射框可直接下拉选择';
  };
  const openMdlPop = (inp) => {
    closeMdlPop();
    if (!_stApiModels || !_stApiModels.length) return;
    mdlPop = document.createElement('div');
    mdlPop.className = 'mdl-pop';
    const r = inp.getBoundingClientRect();
    mdlPop.style.left = r.left + 'px';
    mdlPop.style.top = (r.bottom + 4) + 'px';
    mdlPop.style.minWidth = Math.max(r.width, 230) + 'px';
    mdlPop.innerHTML = _stApiModels.map(m =>
      `<div class="mdl-pop-item" data-v="${esc(m)}">${esc(m)}</div>`).join('');
    document.body.appendChild(mdlPop);
    mdlPop.querySelectorAll('.mdl-pop-item').forEach(it => {
      it.onclick = () => {
        inp.value = it.dataset.v;
        sync1mState();
        closeMdlPop();
      };
    });
  };
  pane.querySelectorAll('[data-mk]').forEach(inp => {
    inp.addEventListener('focus', () => openMdlPop(inp));
    inp.addEventListener('input', sync1mState);
  });
  // 改了 BASE_URL 或 Token，上次拉到的列表就是别的网关的了——立即作废
  pane.querySelector('#apiBaseUrl').addEventListener('input', invalidateModels);
  tokEl.addEventListener('input', invalidateModels);
  // a239 B3-P3: 关闭监听单例化——原每次渲染都 addEventListener 一枚到 document，
  // 旧闭包永不摘（长会话无限累积）；用共享标记 + 重绑前先移除
  if (pane._mdlPopCloser) document.removeEventListener('click', pane._mdlPopCloser);
  pane._mdlPopCloser = (e) => {
    if (!mdlPop) return;
    if (mdlPop.contains(e.target)) return;                              // 点列表项：选择逻辑自己处理
    if (e.target.closest && e.target.closest('[data-mk]')) return;      // 点另一个框：focus 已重开浮层
    closeMdlPop();
  };
  document.addEventListener('click', pane._mdlPopCloser);
  // ---- [1M] 开关：给该档模型名加/去 [1M] 后缀（网关按此后缀给百万级上下文）----
  function sync1mState() {
    pane.querySelectorAll('[data-mk1m]').forEach(btn => {
      const inp = pane.querySelector(`[data-mk="${btn.dataset.mk1m}"]`);
      const on = /\[1M\]\s*$/i.test(inp.value || '');
      btn.style.color = on ? 'var(--accent)' : '';
      btn.style.borderColor = on ? 'var(--accent)' : '';
    });
  }
  pane.querySelectorAll('[data-mk1m]').forEach(btn => {
    btn.onclick = (e) => {
      e.preventDefault();
      const inp = pane.querySelector(`[data-mk="${btn.dataset.mk1m}"]`);
      const has = /\[1M\]\s*$/i.test(inp.value || '');
      const base = (inp.value || '').replace(/\s*\[1M\]\s*$/i, '');
      inp.value = has ? base : base + '[1M]';
      sync1mState();
    };
  });
  sync1mState();
  // Token 眼睛：掩码 ↔ 完整值切换（用户手输新 token 时不动值，只提示）
  eyeEl.onclick = () => {
    const m = tokEl.dataset.mode;
    if (m === 'masked') setTokFull();
    else if (m === 'full') setTokMasked();
    else showBanner(m === 'edit' ? '正在输入新 Token——保存时以此为准' : '当前没有已配置的 Token', 2600);
  };
  tokEl.addEventListener('input', () => { tokEl.dataset.mode = 'edit'; tokEl.style.color = ''; syncEye(); });
  syncEye();   // 初始态图标（掩码=划线眼）
  // 获取模型：base_url + token 拉网关模型列表 → datalist 下拉
  pane.querySelector('#apiProbe').onclick = async () => {
    const probeBtn = pane.querySelector('#apiProbe');
    const out = pane.querySelector('#apiProbeOut');
    const base = pane.querySelector('#apiBaseUrl').value.trim();
    const tok = tokEl.dataset.mode === 'edit' ? tokEl.value.trim() : tokenFull;
    if (!base || !tok) { showBanner('获取模型需要 BASE_URL 和 Token 都已填写', 3500, true); return; }
    probeBtn.disabled = true;
    out.textContent = '探测中——正在向网关拉取模型列表…';
    try {
      const r = await fetch('/api/claude/models_probe', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({base_url: base, token: tok})});
      const j = await r.json();
      if (j.ok && (j.models || []).length) {
        _stApiModels = j.models;
        // template 非空 = 这家不提供模型清单接口，后端给的是它固有的那几档——这一步没验证
        // 密钥，别写成「获取到」让人以为密钥是通的
        out.textContent = j.template
          ? '✓ 这家不提供模型清单接口——已给出它固有的 ' + j.models.length + ' 个模型，模型映射框可下拉选择；密钥是否有效以连接结果为准'
          : '✓ 获取到 ' + j.models.length + ' 个模型——模型映射框已可下拉选择';
      } else {
        invalidateModels();
        out.textContent = '✗ 获取失败：' + (j.err || '网关未返回模型列表') + '——模型映射框不可下拉';
      }
    } catch(e) { invalidateModels(); out.textContent = '✗ 获取失败：' + e + '——模型映射框不可下拉'; }
    probeBtn.disabled = false;
  };
  refresh();
  // 向导连上之后整页重渲：下面的手动表单、方案列表跟着换成新配好的值。
  // 连接是异步的（最长约半分钟）：期间用户可能已切到别的分区、或关了设置页——那就别把
  // 人家顶回来，下次进本分区时自然渲染新状态（向导卡的容器已不在页面上 = 本分区已经不是当前内容）
  mountConnectWizard(pane.querySelector('#aiWizard'), {
    onDone: (host) => {
      _stApiNewMode = false;
      if (host && host.isConnected === false) return;
      _stRenderApiPane(pane);
    },
  });
  // v2.22：整卡保存——token/base_url/模型映射/上下文窗口一次提交（空串=不改）
  // v2.25 新建模式：保存=写 settings.json + 按方案名存为新方案，一步完成
  pane.querySelector('#apiSaveAll').onclick = async () => {
    const models = {};
    pane.querySelectorAll('[data-mk]').forEach(i => { models[i.dataset.mk] = i.value.trim(); });
    const body = {
      token: tokEl.dataset.mode === 'edit' ? tokEl.value.trim() : '',
      base_url: pane.querySelector('#apiBaseUrl').value.trim(),
      models,
      ctx_window: pane.querySelector('#apiCtxWindow').value.trim(),
      max_ctx: pane.querySelector('#apiMaxCtx').value.trim(),
      compact_pct: pane.querySelector('#apiCompactPct').value.trim(),
    };
    if (NEW) {
      const name = pane.querySelector('#profName').value.trim();
      if (!name) { showBanner('请先填写方案名——新配置将保存为该方案', 4000, true); return; }
      if (!body.token && !tokenFull) { showBanner('新方案需要填写 Token', 4000, true); return; }
      if (!body.base_url) { showBanner('新方案需要填写 BASE_URL', 4000, true); return; }
      try {
        const r = await fetch('/api/claude/api_config', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
        const j = await r.json();
        if (!j.ok) { showBanner('保存失败: ' + (j.err || ''), 4000, true); return; }
        const r2 = await fetch('/api/claude/profiles/save', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
        const j2 = await r2.json();
        if (!j2.ok) { showBanner('配置已写入 settings.json，但存方案失败: ' + (j2.err || ''), 6000, true); return; }
        // v3.5.102（轻审严重1）：保存新方案后立即把它设为默认——此前 active
        // 仍指旧方案而 settings 已是新方案内容，用户接着点普通「保存配置」
        // 会把新方案内容同步进旧方案快照（污染）。切换让 active 与 settings
        // 重新对齐，后续保存/同步全部落在新方案名下。切不动（409 未稳定
        // 等）只提示手动设为默认，不算保存失败。
        const r3 = await fetch('/api/claude/profiles/apply', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
        let j3 = null;
        try { j3 = await r3.json(); } catch(_) {}
        _stApiNewMode = false;
        if (!j3 || !j3.ok) {
          showBanner('新方案「' + name + '」已保存，但没能自动设为默认（' + ((j3 && j3.err) || '网络错误') + '）——请到方案列表手动点「设为默认」后再做其它修改', 8000, true);
        } else {
          if (j3.warning) showBanner(j3.warning, 9000, true);
          showBanner('新方案「' + name + '」已保存并设为默认——之后在这里点「保存配置」都会同步到它', 5000);
        }
        _stRenderApiPane(pane);
      } catch(e) { showBanner('保存失败: ' + e, 4000, true); }
      return;
    }
    try {
      // v3.5.99：sync_active 只在普通保存分支传（新建分支共用 body——那边
      // active 还指着旧方案，同步会把旧方案快照污染成新方案的配置）。
      const r = await fetch('/api/claude/api_config', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({...body, sync_active: true})});
      const j = await r.json();
      if (!j.ok) { showBanner('保存失败: ' + (j.err || ''), 4000, true); return; }
      // v3.5.99：后端已把激活方案快照同步为本次保存的内容——来回切方案
      // 不再还原；同步失败显式告警（settings 本身已保存成功）。
      showBanner(j.synced ? ('API 配置已保存，方案「' + j.synced + '」快照已同步——来回切方案不再还原')
        : 'API 配置已保存——新开的 Claude 会话生效', j.synced ? 4500 : 4000);
      if (j.sync_err) showBanner(j.sync_err, 7000, true);
      setTokMasked();
      refresh();
    } catch(e) { showBanner('保存失败: ' + e, 4000, true); }
  };
  if (NEW) pane.querySelector('#apiNewCancel').onclick = () => {
    _stApiNewMode = false; _stRenderApiPane(pane);
  };
  // ---- 配置方案：每家一套（v2.21 起；多方案并存 = 2026-12-06 用户令）----
  // 「设为默认」= 原来的「应用」：把这一家写回 settings.json——终端里的 claude、机器人、
  // 没选过模型的新会话读它。已有会话用哪一家在会话的模型菜单里选，不受这里影响。
  // 方案卡下方可展开这一家的模型表（profile-models.js）：窗口、识图、默认模型、添加模型
  const profListEl = pane.querySelector('#profList');
  // 收起正展开着的模型表：有未保存的修改先问，用户选了不收就返回 false（什么都不动）。
  // 只认 _stApiModelsOpen 指着的那一个方案的盒——同一时刻只展开一张（见「模型」按钮）
  const _pmOpenBox = () => _stApiModelsOpen
    ? [...profListEl.querySelectorAll('[data-profbox]')]
        .find(x => x.dataset.profbox === _stApiModelsOpen && !x.hidden) || null
    : null;
  const _pmCollapse = async () => {
    const box = _pmOpenBox();
    if (box) {
      if (box.dataset.dirty
          && !(await _ddConfirm('模型表有未保存的修改', '收起会丢掉刚改的内容。确定收起？', '收起'))) return false;
      box.hidden = true; box.innerHTML = ''; delete box.dataset.dirty;
    }
    _stApiModelsOpen = null;
    return true;
  };
  const renderProfiles = async () => {
    try {
      const j = await (await fetch('/api/claude/profiles')).json();
      if (!j.ok) throw new Error(j.err || '');
      // 展开着的模型表不重建（用户可能正在编辑）：重渲前把它从卡片里摘下来，重渲后插回
      // 它的方案卡下——节点还是原来那个，输入的内容与事件都在。只摘正展开着的那一张
      const keepBox = _pmOpenBox();
      if (keepBox) keepBox.remove();
      profListEl.innerHTML = (j.profiles || []).map(p => `
        <div data-profcard="${esc(p.name)}" style="border:1px solid ${p.legacy ? 'var(--neon-yellow, orange);' : 'var(--border);'}border-radius:8px;${p.name === j.active ? 'border-color:var(--neon-green);' : ''}">
        <div title="${esc((p.token_masked || '未设 Token') + ' · ' + (p.base_url || '默认网关'))}" style="display:flex;align-items:center;gap:12px;padding:9px 12px;">
          <button type="button" data-profrename="${esc(p.name)}" title="点击改名（只改名字，不动密钥、端点与模型表；用着它的会话跟着改）" style="flex-shrink:0;max-width:40%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:text;font:inherit;font-weight:700;color:inherit;background:none;border:0;border-bottom:1px dashed transparent;border-radius:0;padding:0;margin:0;text-align:left;">${esc(p.name)}</button>
          <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);font-size:11px;">${esc(p.base_url || '默认网关')}${p.token_masked ? ' · ' + esc(p.token_masked) : ''}</span>
          ${p.legacy ? '<span style="color:orange;font-size:11px;flex-shrink:0;" title="只存了 Token/网关——切换不会带模型映射，配好后重新『存当前为方案』升级"><span>' + ICO16.warn + '</span> 旧格式</span>' : ''}
          ${p.name === j.active
            ? '<span style="color:var(--neon-green);font-size:11px;flex-shrink:0;" title="终端里的 claude、机器人与没选过模型的新会话用它">● 默认</span>'
            : `<button class="btn ghost" data-prof="${esc(p.name)}" title="设为默认：终端里的 claude、机器人与没选过模型的新会话改用它；已有会话不变" style="flex-shrink:0;${j.switching ? 'opacity:.5;cursor:not-allowed;' : ''}"${j.switching ? ' disabled' : ''}>${j.switching ? '切换中…' : '设为默认'}</button>`}
          <button class="btn ghost" data-profmodels="${esc(p.name)}" title="这一家的模型表：每个模型的窗口大小、能否识图、哪个是默认，可以添加模型" style="flex-shrink:0;">模型 ${(p.models || []).length} 个 ▾</button>
          <button class="btn ghost" data-profdel="${esc(p.name)}" title="删除方案（不影响当前 settings.json；正用着它的会话会回落到默认方案）" style="flex-shrink:0;">✕</button>
        </div>
        <div class="prof-models" data-profbox="${esc(p.name)}" hidden style="border-top:1px solid var(--border);"></div>
        </div>`).join('')
        || '<div class="dd-sub">暂无方案——填好 Token 保存后，点「存当前为方案」留存第一套。</div>';
      if (keepBox) {
        const card = [...profListEl.querySelectorAll('[data-profcard]')]
          .find(c => c.dataset.profcard === keepBox.dataset.profbox);
        // 顶替模板刚渲染出来的那个空盒，卡片里只留这一个。空盒留着的话，下面会照着新数据
        // 再挂一份模型表，卡片里就有两份（保存后实锤）
        if (card) card.querySelector('[data-profbox]').replaceWith(keepBox);
        else _stApiModelsOpen = null;      // 方案已不在了：这份没保存的编辑随之丢弃
      }
      profListEl.querySelectorAll('[data-prof]').forEach(b => {
        b.onclick = async () => {
          if (b.disabled) return;
          try {
            const r = await fetch('/api/claude/profiles/apply', {method:'POST',
              headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: b.dataset.prof})});
            const j2 = await r.json();
            if (!j2.ok) { showBanner('设为默认失败: ' + (j2.err || ''), 4000, true); renderProfiles(); return; }
            if (j2.warning) { showBanner(j2.warning, 9000, true); }
            else showBanner('已把「' + b.dataset.prof + '」设为默认——终端里的 claude、机器人和没选过模型的新会话用它；已有会话不变', 5000);
            _stApiNewMode = false;   // 设为默认 = 退出新建模式
            refresh(); renderProfiles();
          } catch(e) { showBanner('设为默认失败: ' + e, 4000, true); }
        };
      });
      profListEl.querySelectorAll('[data-profmodels]').forEach(b => {
        b.onclick = async () => {
          const name = b.dataset.profmodels;
          // 同一时刻只展开一张（对抗审计 2026-12-06 FE-P1 / P2）：点哪张都先把正展开的收起
          // ——点的是它自己就是收起，点的是别家就先收旧的再展开新的。原先点别家时旧的那张
          // 不收，两张同时开着：重渲只保得住文档序第一张，排在后面的那张连同没保存的修改
          // 一起被重建掉；收起其中一张之后另一张成了没人认领的「幽灵展开」，再点它的按钮
          // 也不弹确认
          const wasOpen = _stApiModelsOpen;
          if (wasOpen && !(await _pmCollapse())) return;
          if (name === wasOpen) return;            // 点的是正展开的这张：收完就是了，不用重渲
          _stApiModelsOpen = name;
          await renderProfiles();
        };
      });
      // 展开着的方案：挂上模型表（重渲后节点是新的；上面摘下来又插回去的那个已有内容，不重挂）
      if (_stApiModelsOpen) {
        const p = (j.profiles || []).find(x => x.name === _stApiModelsOpen);
        const card = [...profListEl.querySelectorAll('[data-profcard]')]
          .find(c => c.dataset.profcard === _stApiModelsOpen);
        const box = card && card.querySelector('[data-profbox]');
        if (!p || !box) _stApiModelsOpen = null;
        else if (!box.firstElementChild) {
          box.hidden = false;
          mountProfileModels(box, p, () => { delete box.dataset.dirty; renderProfiles(); },
                             () => { box.dataset.dirty = '1'; });
        }
      }
      // 点方案名改名（2026-12-07 用户令：新增需求点击可以改名）。就地换成输入框：
      // 回车提交、Esc 取消、失焦提交一次；空名或与原值相同就当取消。
      // 方案名是个真正的按钮（可点的文字动作用 button）：键盘也能点到、回车也能进编辑。
      profListEl.querySelectorAll('[data-profrename]').forEach(b => {
        b.onmouseenter = () => { b.style.borderBottomColor = 'var(--muted)'; };
        b.onmouseleave = () => { b.style.borderBottomColor = 'transparent'; };
        b.onclick = () => {
          const old = b.dataset.profrename;
          if (b._editing) return;                  // 双击别把输入框重建掉
          b._editing = true;
          const inp = document.createElement('input');
          inp.type = 'text';
          inp.value = old;
          inp.maxLength = 60;
          inp.className = 'dd-input';
          inp.dataset.profrenameEdit = '1';        // 自动重渲看到它就让路（见下方切换轮询）
          inp.style.cssText = 'flex-shrink:0;width:150px;font-size:12px;padding:2px 6px;';
          b.replaceWith(inp);
          inp.focus();
          inp.select();
          let done = false;
          const finish = async (commit) => {
            if (done) return;
            done = true;
            const newName = inp.value.trim();
            if (!commit || !newName || newName === old) { renderProfiles(); return; }
            // 这个方案的模型表正展开着：改名后它会按新名字重新载入（那张表记着挂载时的
            // 方案名，保存要用），没保存的修改跟着没了——先问。收起那张表时也是这个规矩
            if (_stApiModelsOpen === old) {
              const box0 = _pmOpenBox();
              if (box0 && box0.dataset.dirty
                  && !(await _ddConfirm('模型表有未保存的修改', '改名后这张表会按新名字重新载入，刚改的内容会丢掉。确定改名？', '改名'))) {
                renderProfiles(); return;
              }
            }
            try {
              const r = await fetch('/api/claude/profiles/rename', {method:'POST',
                headers:{'Content-Type':'application/json'},
                body: JSON.stringify({name: old, new_name: newName})});
              const j2 = await r.json();
              if (!j2.ok) { showBanner('改名失败: ' + (j2.err || ''), 6000, true); renderProfiles(); return; }
              if (j2.warning) showBanner(j2.warning, 9000, true);
              else if (j2.sessions) showBanner('已改名为「' + j2.name + '」——' + j2.sessions + ' 个会话跟着改名', 5000);
              else showBanner('已改名为「' + j2.name + '」', 4000);
              // 展开着的模型表跟着新名字走，否则重渲后它会被当成「方案已不在了」丢掉
              if (_stApiModelsOpen === old) _stApiModelsOpen = newName;
              refresh(); renderProfiles();
            } catch (e) { showBanner('改名失败: ' + e, 6000, true); renderProfiles(); }
          };
          inp.onkeydown = (e) => {
            if (e.key === 'Enter') { e.preventDefault(); finish(true); }
            else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
          };
          inp.onblur = () => finish(true);
        };
      });
      // 切换未稳定：按钮全禁用，1s 后自动重查——稳定即自动恢复可点
      // （后端 409 是最终真相源，这里只是让按钮状态肉眼可见）
      if (j.switching) {
        clearTimeout(profListEl._swT);
        // 正在改名时这一轮不重渲：重渲会把输入框整个冲掉——敲到一半的名字没了；节点
        // 被移除时浏览器再派一次失焦的话，还会把它当成确认提交出去（2026-12-07 审计）。
        // 提交 / 取消都会重渲，那一轮会把切换状态补上
        profListEl._swT = setTimeout(() => {
          if (!profListEl.querySelector('[data-profrename-edit]')) renderProfiles();
        }, 1000);
      }
      profListEl.querySelectorAll('[data-profdel]').forEach(b => {
        b.onclick = async () => {
          const name = b.dataset.profdel;
          const ok = await _ddConfirm('删除配置方案', '删除方案「' + name + '」？（不影响当前 settings.json；'
            + (name === j.active ? '它现在是默认方案，删掉后请给别的一家点「设为默认」' : '正用着它的会话会回落到默认方案') + '）');
          if (!ok) return;
          // 后端拒绝（方案正被用着等）要说出原因，不能让卡片原样留着、用户以为删了没反应
          try {
            const r = await fetch('/api/claude/profiles/del', {method:'POST',
              headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
            const j2 = await r.json();
            if (!j2.ok) { showBanner('删除方案失败: ' + (j2.err || ''), 4000, true); return; }
            // 删掉的正展开着模型表：卡片都没了，它没保存的修改随之作废
            if (_stApiModelsOpen === name) _stApiModelsOpen = null;
            renderProfiles();
          } catch(e) { showBanner('删除方案失败: ' + e, 4000, true); }
        };
      });
    } catch(e) { profListEl.textContent = '方案读取失败: ' + e; }
  };
  renderProfiles();
  pane.querySelector('#profNew').onclick = () => {
    _stApiNewMode = true;
    _stRenderApiPane(pane);   // 重渲：表单清空进入新建模式
    const nav = document.getElementById('stPane');
    if (nav) nav.scrollTop = 0;
    showBanner('新建配置：下方表单已清空，填好后点「保存为新方案」', 4200);
  };
  pane.querySelector('#profSaveCur').onclick = async () => {
    const name = pane.querySelector('#profName').value.trim();
    if (!name) { showBanner('请输入方案名', 3000, true); return; }
    try {
      const r = await fetch('/api/claude/profiles/save', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
      const j = await r.json();
      if (!j.ok) { showBanner('保存失败: ' + (j.err || ''), 4000, true); return; }
      showBanner('已存为方案「' + name + '」');
      pane.querySelector('#profName').value = '';
      renderProfiles();
    } catch(e) { showBanner('保存失败: ' + e, 4000, true); }
  };
  pane.querySelector('#apiOpenSettings').onclick = async () => {
    // 工具内打开（Monaco 编辑器），不是资源管理器——用户要直接改
    try {
      const j = await (await fetch('/api/claude/api_config')).json();
      if (j.settings_path) openFileSmart(j.settings_path, 'auto');
      else showBanner('未获取到 settings.json 路径', 3000, true);
    } catch(_) { showBanner('打开失败', 3000, true); }
  };
  pane.querySelector('#apiProvision').onclick = async () => {
    const ok = await _ddConfirm('恢复 Claude 默认配置',
      '补全 settings.json 缺省项（已有配置不动）+ statusline.py 缺了就铺上 + 把工具自带的 MCP（serial-console-pro）注册进 ~/.claude.json 并授权？\n\n同事机器装完工具后 Claude Code 里用不了自带 MCP，点这个即可修好。');
    if (!ok) return;
    try {
      const r = await fetch('/api/claude/provision', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({})});
      const j = await r.json();
      showBanner(j.ok ? ('已完成：' + (j.notes || []).join('、')) : '恢复失败', 5000, !j.ok);
    } catch(e) { showBanner('恢复失败: ' + e, 4000, true); }
  };
}

// ---- 关于与升级子页（v2.1.0）：版本显示 / 检查更新 / 一键升级 / 发布机分发服务 ----
async function _stRenderUpdatePane(pane) {
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-cur">
        <div class="dd-label">当前版本</div>
        <div class="dd-path" id="upCur">—</div>
        <div class="dd-sub" id="upSrvState"></div>
      </div>
      <div class="dd-form">
        <div class="dd-label">升级服务器地址（发布者提供）</div>
        <div class="dd-row">
          <input autocomplete="off" type="text" id="upUrl" class="dd-input" spellcheck="false" placeholder="http://发布者IP:8765/">
          <button class="btn ghost" id="upSaveUrl">保存</button>
          <button class="btn primary" id="upCheck">检查更新</button>
        </div>
        <div id="upResult" class="dd-msg"></div>
      </div>
      <div class="dd-form" data-fx-srv>
        <div class="dd-label">升级分发服务（仅发布者机器开启）</div>
        <div class="dd-sub" id="upSrvInfo">状态获取中…</div>
        <div class="dd-actions" style="margin-top:8px;">
          <button class="btn ghost" id="upSrvToggle">—</button>
        </div>
        <div class="dd-sub">本机 8765 端口只读分发版本包，供同事升级；首次开启请允许防火墙弹窗。同事填到他们的这个输入框即可。</div>
        <div class="dd-row" style="margin-top:10px;">
          <input autocomplete="off" type="text" id="upPwd" class="dd-input" spellcheck="false" placeholder="Web 门户登录密码（空=默认 888888）" style="flex:1;">
          <button class="btn ghost" id="upPwdSave">改密码</button>
        </div>
      </div>
    </div>`;
  const $p = (id) => pane.querySelector('#' + id);

  // 当前版本 + 地址预填
  try {
    const j = await (await fetch('/api/update/state')).json();
    if (j.ok) {
      $p('upCur').textContent = 'v' + j.current; $p('upUrl').value = j.url || '';
      const mode = j.mode || 'setup';
      // 在线升级只对正式安装包开放（2026-12-01）：调试版与正式版安装身份相同，升级会被
      // 正式版原地覆盖；源码形态没有「安装」这回事
      if (mode === 'debug') {
        $p('upCheck').disabled = true;
        $p('upResult').innerHTML = '<span style="color:var(--neon-orange);">调试版不支持在线升级（会被正式版覆盖）——请用 打包_debug.bat 重新打包</span>';
      } else if (mode === 'dev') {
        $p('upCheck').disabled = true;
        $p('upResult').innerHTML = '<span style="color:var(--neon-orange);">源码形态不支持在线升级</span>';
      } else if (j.dl && (j.dl.kind === 'update-downloaded' || j.dl.kind === 'download-progress')) {
        // 上次下好了没装 / **正在下载**（审计 P2：原来下载中打开设置页看不到进度
        // 与取消入口）——mount 会自己对齐后端状态（进度条 / 取消 / 重启按钮）
        FC_UPDATE.mount($p('upResult'),
          {has_update: true, latest: j.dl.version || '', current: j.current,
           size: j.dl.size, notes: '', downloaded: j.dl.kind === 'update-downloaded'});
      }
    }
    // v2.3.4：打包版（同事机）隐藏分发服务区块（用户定调：发布版本不能有
    // 这部分 UI）——发布者跑源码版才显示
    if (j.frozen) {
      const srv = pane.querySelector('[data-fx-srv]');
      if (srv) srv.style.display = 'none';
    }
  } catch(_) {}
  $p('upSrvState').textContent = '版本号单一来源 src/core/version.py；在线升级走安装包（下载后校验 sha256，重启时装回原目录、保留用户数据）。';

  $p('upSaveUrl').onclick = async () => {
    try {
      const r = await fetch('/api/update/url', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({url: $p('upUrl').value})});
      const j = await r.json();
      if (!j.ok) { showBanner(j.err || '保存失败', 3000, true); return; }
      $p('upUrl').value = j.url;   // 后端规范化（补尾 /）
      showBanner('升级地址已保存', 2500);
    } catch(e) { showBanner('保存失败: ' + e, 3000, true); }
  };

  $p('upCheck').onclick = async () => {
    const btn = $p('upCheck'), res = $p('upResult');
    btn.disabled = true; btn.textContent = '检查中…'; res.textContent = '';
    try {
      const j = await (await fetch('/api/update/check', {method: 'POST'})).json();
      if (j.unreachable) {
        res.innerHTML = '<span style="color:var(--neon-orange);">连不上升级服务器（发布者机器可能没开机）</span>';
      } else if (j.edition_mismatch) {
        // 发布端是另一个发行版的（内部版 / 对外发布版本不能互相覆盖安装）：把后端的说明原样给用户
        res.innerHTML = '<span style="color:var(--neon-orange);">' + esc(j.err || '发布端不是本发行版的') + '</span>';
      } else if (j.has_update) {
        // 两段式（2026-12-01，参照 ZCode）：「下载更新」→「重启以更新」，与启动弹窗共用一套
        FC_UPDATE.mount(res, j);
      } else if (j.configured) {
        res.innerHTML = `已是最新版本（v${esc(j.current)}${j.latest ? '，服务器最新 v' + esc(j.latest) : ''}）`;
      } else {
        res.innerHTML = '<span style="color:var(--neon-orange);">先填写升级服务器地址</span>';
      }
    } catch(e) { res.textContent = '检查失败: ' + e; }
    btn.disabled = false; btn.textContent = '检查更新';
  };

  // 发布机分发服务状态 + 开关
  async function _srvRefresh() {
    try {
      const j = await (await fetch('/api/update_server/status')).json();
      if (!j.ok) { $p('upSrvInfo').textContent = '状态获取失败'; return; }
      const tgl = $p('upSrvToggle');
      tgl.textContent = j.running ? '■ 停止分发服务' : '▶ 开启分发服务';
      const ver = j.code_ver ? ` · 代码 v${esc(j.code_ver)}` : '';
      $p('upSrvInfo').innerHTML = j.running
        ? `<span style="color:var(--neon-green);vertical-align:-2px">${ICO16.dotOn}</span> 运行中 · 已发布 <b>${esc(j.published || '（无版本——先跑打包.bat）')}</b>${ver}<br>` +
          `同事升级地址（发给同事）：<span style="font-family:var(--font-monospace,monospace);user-select:all;">${esc(j.url)}</span>`
        : `<span style="color:var(--muted);vertical-align:-2px">${ICO16.dotOff}</span> 未运行 · 分发目录 ${esc(j.dir)}${ver}`;
    } catch(_) { $p('upSrvInfo').textContent = '状态获取失败'; }
  }
  $p('upSrvToggle').onclick = async () => {
    const tgl = $p('upSrvToggle');
    tgl.disabled = true;
    try {
      const st = await (await fetch('/api/update_server/status')).json();
      const r = await fetch('/api/update_server/toggle', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({enabled: !st.running})});
      const j = await r.json();
      if (!j.ok) showBanner(j.err || '操作失败', 4000, true);
    } catch(e) { showBanner('操作失败: ' + e, 3000, true); }
    tgl.disabled = false;
    _srvRefresh();
  };
  $p('upPwdSave').onclick = async () => {
    try {
      const r = await fetch('/api/update_server/password', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({password: $p('upPwd').value})});
      const j = await r.json();
      if (!j.ok) { showBanner(j.err || '保存失败', 3000, true); return; }
      $p('upPwd').value = '';
      showBanner('门户密码已保存（已登录的浏览器不受影响，新登录用新密码）', 3500);
    } catch(e) { showBanner('保存失败: ' + e, 3000, true); }
  };
  _srvRefresh();
}

// ---- 数据目录子页：查看当前 → 改目录（校验+预览）→ 迁移（进度+结果）----
function _stRenderDataPane(pane) {
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-cur">
        <div class="dd-label">当前数据目录（日志 / 笔记 / 缓存）</div>
        <div class="dd-path" id="ddCurPath">—</div>
        <div class="dd-sub" id="ddCurStat"></div>
      </div>
      <div class="dd-cur" id="ddUsage">
        <div class="dd-label">存储占用</div>
        <div class="dd-sub" id="ddUsageBody">统计中…</div>
      </div>
      <!-- 下载目录（2026-11-24 用户令）：默认跟随数据目录，用户可手动另行指定 -->
      <div class="dd-cur" id="ddDl">
        <div class="dd-label">下载目录（AI 浏览器与网页标签页的下载都存这里，不弹保存窗口）</div>
        <div class="dd-path" id="ddDlPath">—</div>
        <div class="dd-sub" id="ddDlStat"></div>
        <div class="dd-row" style="margin-top:8px;">
          <input autocomplete="off" type="text" id="ddDlNew" class="dd-input" spellcheck="false" placeholder="留空 = 跟随数据目录">
          <button class="btn ghost icon-btn" id="ddDlPick" title="浏览选择目录">${ICO16.folderOpen}</button>
          <button class="btn ghost" id="ddDlApply">应用</button>
        </div>
        <div class="dd-sub">默认跟随数据目录（<span id="ddDlDefault" style="font-family:var(--font-mono);"></span>），随数据目录迁移。手动指定的目录工具只往里存、不提供清理。</div>
        <div id="ddDlMsg" class="dd-msg"></div>
      </div>
      <div class="dd-form">
        <div class="dd-label">修改到</div>
        <div class="dd-row">
          <input autocomplete="off" type="text" id="ddNewPath" class="dd-input" spellcheck="false" placeholder="如 D:\\前端控制台">
          <button class="btn ghost icon-btn" id="ddPick" title="浏览选择目录">${ICO16.folderOpen}</button>
        </div>
        <div class="dd-sub">默认建议：<span id="ddDefault" style="font-family:var(--font-mono);"></span>（数据跟工具目录走，备份工具目录即备份全部；endpoint/config 留 home）</div>
        <div id="ddCheckMsg" class="dd-msg"></div>
      </div>
      <div class="dd-actions">
        <button class="btn ghost" id="ddOpenCur"><span>${ICO16.folderOpen}</span> 打开当前目录</button>
        <span style="flex:1"></span>
        <button class="btn primary" id="ddMigrate" disabled>迁移数据</button>
      </div>
      <div class="dd-note" id="ddNote">迁移规则：命令库与笔记逐文件严格校验（不完整即失败不切换）；日志尽力复制；缓存自动重建。完成后自动删除旧目录。</div>
    </div>`;
  pane.querySelector('#ddOpenCur').onclick = async () => {
    try {
      const r = await fetch('/api/log_dir/open', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({dir: pane.dataset.cur})});
      const j = await r.json();
      if (!j.ok) showBanner('打开失败: ' + (j.err || ''), 3000, true);
    } catch(e) { showBanner('打开失败: ' + e, 3000, true); }
  };
  pane.querySelector('#ddPick').onclick = async () => {
    try {
      const dir = await pywebview.api.pick_dir();
      if (dir) { pane.querySelector('#ddNewPath').value = dir; pane.querySelector('#ddNewPath').dispatchEvent(new Event('input')); }
    } catch(_) { showBanner('目录选择器暂不可用，可直接输入路径', 3000, true); }
  };
  // 下载目录（2026-11-24 用户令）：留空 / 恢复默认 = 跟随数据目录；否则由后端校验
  //（绝对路径、不是系统目录、建得出来写得进）后保存
  pane.querySelector('#ddDlPick').onclick = async () => {
    try {
      const dir = await pywebview.api.pick_dir();
      if (dir) pane.querySelector('#ddDlNew').value = dir;
    } catch(_) { showBanner('目录选择器暂不可用，可直接输入路径', 3000, true); }
  };
  pane.querySelector('#ddDlApply').onclick = async () => {
    const msgEl = pane.querySelector('#ddDlMsg');
    const btn = pane.querySelector('#ddDlApply');
    btn.disabled = true;
    try {
      const r = await fetch('/api/downloads/config', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({dir: pane.querySelector('#ddDlNew').value.trim()})});
      const j = await r.json();
      if (!j.ok) { msgEl.innerHTML = `<span class="dd-err">✕ ${esc(j.err || '')}</span>`; return; }
      msgEl.innerHTML = `<span class="dd-ok">✓ ${j.custom ? '已改为手动指定' : '已恢复为跟随数据目录'}</span>`;
      pane.querySelector('#ddDlNew').value = '';
      // 让壳立刻重新取下载目录（否则最长要等 30 秒的兜底轮询才生效）
      if (shell.available && shell.has('dlRefresh')) shell.dlRefresh();
      if (DL) DL.refresh();          // 顶栏的下载面板若开着，头部的目录文字跟着换
      _ddRefreshUsage(pane);
    } catch(e) { msgEl.innerHTML = `<span class="dd-err">✕ ${esc(String(e))}</span>`; }
    finally { btn.disabled = false; }
  };
  // 输入即校验（check API：有效性+预览+告警）
  const inp = pane.querySelector('#ddNewPath');
  let _ckT = null;
  inp.addEventListener('input', () => {
    clearTimeout(_ckT);
    const btn = pane.querySelector('#ddMigrate');
    btn.disabled = true;
    _ckT = setTimeout(async () => {
      const v = inp.value.trim();
      const msgEl = pane.querySelector('#ddCheckMsg');
      if (!v) { msgEl.innerHTML = ''; return; }
      try {
        const r = await fetch('/api/data_dir/check', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({dir: v})});
        const j = await r.json();
        if (!j.ok) { msgEl.innerHTML = `<span class="dd-err">✕ ${esc(j.err)}</span>`; return; }
        const prev = (j.preview || []).map(p => `${p.name} ${p.count} 项`).join(' · ');
        const warn = (j.warnings || []).length ? `<div class="dd-warn">${esc(j.warnings[0])}</div>` : '';
        msgEl.innerHTML = `<span class="dd-ok">✓ 目录可用</span> 将迁移：${esc(prev)}${warn}`;
        btn.disabled = false;
      } catch(e) { msgEl.innerHTML = `<span class="dd-err">✕ 校验失败: ${esc(String(e))}</span>`; }
    }, 400);
  });
  // 迁移：确认弹窗 → 进度面板（阶段动画）→ 结果
  pane.querySelector('#ddMigrate').onclick = async () => {
    const target = inp.value.trim();
    if (!target) return;
    const ok = await _ddConfirm('迁移数据目录',
      `把命令库、笔记、日志复制到：\n${target}\n\n命令库与笔记严格校验（必须完整），日志尽力复制；完成后自动切换并删除旧目录。\nAI 数据服务会随之重启（约数秒），进行中的 AI 对话会中断。继续？`);
    if (!ok) return;
    // 过程 UI：覆盖式进度面板（迁移在同步请求里跑，无法真流式报进度——
    // 阶段动画按预期节奏推进，请求返回即终态，数据量小时最后一闪而过属正常）
    const prog = _ddProgress();
    prog.show(`正在复制到 ${target}`);
    const btn = pane.querySelector('#ddMigrate');
    btn.disabled = true;
    try {
      const r = await fetch('/api/data_dir/migrate', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({dir: target})});
      const j = await r.json();
      prog.hide();
      if (j.ok) {
        $('settingsModal').classList.remove('show');
        const parts = (j.copied || []).map(c => `${c.name}×${c.files}${c.skipped ? `（跳过${c.skipped}）` : ''}`).join('、');
        // worker_restart（后端 manage_restart 的回执）：AI/可选域/代理的数据面
        // 在 worker 进程，它要重启才认新目录——没重启成功必须让用户重启工具，
        // 否则迁移后到重启之间的写入会落回旧目录。
        const wr = j.worker_restart;
        const tail = wr === 'restarted' ? '；AI 数据服务将在数秒内自动重启'
          : wr === 'inline' ? ''
          : '；请重启工具，让 AI 数据服务切到新目录';
        showBanner(`迁移完成（${parts}），旧目录已自动删除${tail}`, wr === 'restarted' ? 6000 : 9000);
        _ddRefreshDataPane(pane);   // 面板若再开显示新目录
      } else if (j.deleted) {
        // 数据已迁、旧目录已删，只是收尾出了岔子——不能再写「数据仍在原处」
        showBanner('迁移未完成：' + (j.err || '未知'), 9000, true);
      } else {
        showBanner('迁移失败（未切换，数据仍在原处）：' + (j.err || '未知'), 6000, true);
      }
    } catch(e) {
      prog.hide();
      showBanner('迁移请求失败: ' + e, 5000, true);
    }
  };
  _ddRefreshDataPane(pane);
}

async function _ddRefreshDataPane(pane) {
  try {
    const r = await fetch('/api/data_dir');
    const j = await r.json();
    if (!j.ok) return;
    pane.dataset.cur = j.dir;
    const pathEl = pane.querySelector('#ddCurPath');
    if (!pathEl) return;  // 期间已切到别的分区（pane 被重渲染）
    pathEl.textContent = j.dir;
    // 2026-11-23（用户令「太丑，没用的显示删掉」）：此前这一行把每个子目录和
    // 根级 json 逐个列成「name N 项 / 大小 · …」——又长又乱，且那个「共」
    // 只数了其中几项，和下面「用户数据空间」的总大小对不上，两个数打架。
    // 现在只显示整个数据目录的真实大小（dir_total = 全量深扫，与下面同一口径）。
    const _statEl = pane.querySelector('#ddCurStat');
    if (_statEl) {
      // null = 后端统计不出来（读不了/目录失联）——显示「无法统计」而不是空，
      // 更不能是「共 0 B」（用户会以为数据没了）
      _statEl.textContent = typeof j.dir_total === 'number' ? `共 ${_ddFmtSize(j.dir_total)}`
        : (j.dir_total === null ? '无法统计' : '');
    }
    pane.querySelector('#ddDefault').textContent = j.default || '';
  } catch(_) {}
  // v3.5.92：存储感知——用户数据空间（可迁移）/锚点（固定，2026-11-23 退役
  // 改造后仅 config/endpoint/崩溃取证）/
  // 附件目录占用与自动清理策略（异步拉，不阻塞本页首屏）
  _ddRefreshUsage(pane);
}

async function _ddRefreshUsage(pane) {
  const el = pane.querySelector('#ddUsageBody');
  if (!el) return;
  try {
    const r = await fetch('/api/data_dir/usage');
    const j = await r.json();
    // 轻审R1-3：接口 ok=false 不能装「统计中…」——显式失败态
    if (!j.ok) { el.textContent = '统计不可用'; return; }
    if (!pane.querySelector('#ddUsageBody')) return;
    // 下载目录（2026-11-24 用户令）：当前目录、是否手动指定、占用。手动指定的目录
    // 不在下方「可清理项」里——工具不替用户删他自己文件夹里的东西
    const _dlEl = pane.querySelector('#ddDlPath');
    if (_dlEl && j.download_dir) {
      const d = j.download_dir;
      _dlEl.textContent = d.path || '—';
      pane.querySelector('#ddDlDefault').textContent = d.default_dir || '';
      pane.querySelector('#ddDlStat').textContent = `占用 ${_ddFmtSize(d.bytes || 0)} · `
        + (d.custom ? '手动指定（工具不提供清理，要删请自己去文件夹）'
                    : '跟随数据目录（可在下方「可清理项」里按天数删或清空）');
    }
    // v3.5.112（用户实锤「排布太丑」）：两行式行卡取代单行 flex-wrap——
    // 旧行长路径换行后大小/按钮掉行错位、条目间无分隔。新结构：第一行
    // 名称+说明(ellipsis)+大小右对齐(+清理钮)，第二行完整路径可断行，
    // 条目间 border-bottom 分隔
    const row = (t, u, extra) =>
      `<div style="padding:8px 0;border-bottom:1px solid var(--border);">` +
      `<div style="display:flex;gap:8px;align-items:center;">` +
      `<b style="font-weight:600;flex-shrink:0;">${t}</b>` +
      (extra ? `<span style="font-size:11px;color:var(--muted);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${extra}</span>` : '<span style="flex:1"></span>') +
      `<span style="font-variant-numeric:tabular-nums;color:var(--accent);font-weight:600;flex-shrink:0;">${_ddFmtSize(u.bytes)}</span>` +
      `</div>` +
      `<div style="font-family:var(--font-mono);font-size:11px;color:var(--muted);margin-top:3px;word-break:break-all;">${esc(u.path)}</div>` +
      `</div>`;
    // v3.5.93：可清理目标（衍生数据）——每行 🧹 手动清理，范围二选一
    //（按策略 / 全部清空）。笔记/命令库/配置不在此列，永远不可触达
    // 2026-11-23：原 cache 项（旧 WebView2 缓存）已随后端目标一并移除——
    // Electron 壳不读不写它；行由后端 targets 生成，这里只需删映射。
    const POLICY = {
      uploads: '按策略：删超半年 + 超量缩至 80%',
      // 2026-11-23 用户令：串口日志后台永不删除，工具不替用户判断——只有
      // 用户在这里手动选挡位（超过 7/30/90 天）或点「全部清空」才会删
      logs: '工具不会自动删除串口日志；可按天数删除旧日志，或全部清空',
      idx: '按策略：删 3 天未用的索引',
      ask: '按策略：保留最近 500 个',
      nav: '删除全部代码索引（文件树右键可重建）',
      // 2026-11-24 用户令：下载的删除入口统一在这个界面，且**只在这里**删（工具
      // 不自动删、AI 不删；想删别的只能自己去文件夹）。与串口日志同款：按天数
      // 删旧文件 / 全部清空，没有「按策略清理」
      downloads: '工具不会自动删除下载的文件；可按天数删除旧文件，或全部清空',
      // 2026-12-01：在线安装留下的安装包（重装时免下载）。只认「全部清空」，安装进行中
      // 不能清；清了下次安装要重新下载。「不自动删」说的是装好的包——下载失败、校验
      // 不符的坏包，安装器会当场清掉再重下（对抗审：原话说得太满）
      dlcache: '装好的安装包工具不会自动删（重装时免下载；下载失败、校验不符的坏包会被清掉重下）；只能全部清空，正在安装时不能清',
    };
    const DANGER = {
      uploads: '全部清空后，历史会话里引用的图片将失效',
      logs: '全部清空：该目录下所有串口日志都会被删除，无法恢复',
      idx: '', ask: '',
      dlcache: '清空后重装、强制重装要重新下载（LibreOffice 一个就约 350 MB）',
    };
    // AI 浏览器下载的警告按实际位置如实说（后端 targets.downloads.trash）：本地硬盘上
    // 删的文件进回收站、能找回；网络位置 / U 盘上没有回收站，删了就是删了
    // （在线安装缓存同理）
    const _danger = (k) => (k === 'downloads' || k === 'dlcache')
      ? (((j.targets[k] || {}).trash)
        ? (k === 'dlcache'
          ? '安装包会移入回收站，可以找回；清空回收站后才真正腾出空间。' + (DANGER.dlcache || '')
          : '删除的文件会移入回收站，可以找回；清空回收站后才真正腾出空间')
        : (k === 'dlcache'
          ? '这个位置不在本地硬盘上，删除后无法恢复。' + (DANGER.dlcache || '')
          : '这个位置不在本地硬盘上，删除的文件不进回收站，删除后无法恢复'))
      : DANGER[k];
    const trows = Object.entries(j.targets || {}).map(([k, u]) =>
      `<div style="padding:8px 0;border-bottom:1px solid var(--border);">` +
      `<div style="display:flex;gap:8px;align-items:center;">` +
      `<b style="font-weight:500;flex-shrink:0;">${esc(u.name || k)}</b>` +
      `<span style="font-size:11px;color:var(--muted);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${POLICY[k] || ''}">${POLICY[k] || ''}</span>` +
      `<span style="font-variant-numeric:tabular-nums;color:var(--fg);flex-shrink:0;">${_ddFmtSize(u.bytes)}</span>` +
      `<button class="btn ghost icon-btn" data-ddclean="${k}" title="手动清理 ${esc(u.name || k)}" style="font-size:12px;flex-shrink:0;">${ICO16.trash}</button>` +
      `</div>` +
      // 一个目标可能有两个目录（在线安装缓存：工具目录下与回退的 %TEMP%），后端用换行分开
      `<div style="font-family:var(--font-mono);font-size:11px;color:var(--muted);margin-top:3px;word-break:break-all;white-space:pre-line;">${esc(u.path)}</div>` +
      `</div>`).join('');
    el.innerHTML =
      row('用户数据空间（可迁移）', j.user || {}, '日志 / 笔记 / 附件 / 缓存——随上方迁移走') +
      // 2026-11-23 用户令：原「锚点（服务发现/指针）」一行不再显示——指针文件
      // 已废弃、config 已搬去工具目录 data，锚点里只剩 endpoint.json 与崩溃日志
      // （几百字节），列出来既没用、描述也不对。
      // 2026-11-24：下载文件并进这一栏后措辞跟上——下载的是用户的文件，不是衍生数据
      `<div class="dd-label" style="margin-top:14px;">可清理项（衍生数据、下载文件与安装包缓存 · 笔记/命令库/配置不可触达）</div>` +
      trows +
      `<div id="ddCleanBar" style="display:none;gap:8px;align-items:center;flex-wrap:wrap;` +
        `margin-top:8px;padding:8px 10px;border:1px dashed var(--border);border-radius:8px;">` +
        `<span id="ddCleanTip" style="font-size:11px;color:var(--muted);flex:1;min-width:200px;"></span>` +
        `<span id="ddCleanOlder" style="display:none;gap:6px;align-items:center;flex-shrink:0;">` +
          `<span style="font-size:11px;color:var(--muted);">删除超过</span>` +
          `<select id="ddCleanDays" class="dd-input" autocomplete="off" style="width:auto;flex:none;padding:2px 6px;font-size:12px;"></select>` +
          `<button class="btn ghost" id="ddCleanOlderGo">删除旧文件</button></span>` +
        `<button class="btn ghost" id="ddCleanPolicy">按策略清理</button>` +
        `<button class="btn ghost" id="ddCleanAll" style="color:#e5484d;">全部清空</button>` +
        `<button class="btn ghost" id="ddCleanCancel">取消</button></div>`;
    const bar = el.querySelector('#ddCleanBar');
    // 没有「按策略」动作的目标（串口日志、AI 浏览器下载——工具不替用户判断，
    // 只在用户主动按天数删 / 全部清空时才删）：确认条上不显示「按策略清理」
    // 按钮，免得点了没反应。在线安装的安装包缓存（2026-12-01 评审补的清理入口）
    // 也在其列，而且连按天数都没有——只认「全部清空」，装着的包重装时免下载
    const NO_POLICY = { logs: true, downloads: true, dlcache: true };
    // 按天数挡位（2026-11-23 用户令：串口日志只能手动删，给 7/30/90 天可选；
    // 2026-11-24 用户令：AI 浏览器下载同一套）。挡位与「可释放多少」都来自后端
    // targets[k].age_options / by_age——用户点之前就看到会删多少；天数是后端
    // 白名单，前端不自己造
    let pending = '';
    let pendingDays = 0;
    const olderWrap = bar.querySelector('#ddCleanOlder');
    const daysSel = bar.querySelector('#ddCleanDays');
    daysSel.onchange = () => { pendingDays = +daysSel.value || 0; };
    const _fillDays = (u) => {
      const opts = Array.isArray(u && u.age_options) ? u.age_options : [];
      olderWrap.style.display = opts.length ? 'inline-flex' : 'none';
      olderWrap.querySelector('#ddCleanOlderGo').textContent = pending === 'logs' ? '删除旧日志' : '删除旧文件';
      if (!opts.length) return;
      daysSel.innerHTML = opts.map(d =>
        `<option value="${esc(String(d))}">${esc(String(d))} 天前（可释放 ${_ddFmtSize((u.by_age || {})[String(d)] || 0)}）</option>`
      ).join('');
      pendingDays = +opts[0] || 0;
    };
    el.querySelectorAll('[data-ddclean]').forEach(b => {
      b.onclick = () => {
        pending = b.dataset.ddclean;
        bar.style.display = 'flex';
        bar.querySelector('#ddCleanPolicy').style.display = NO_POLICY[pending] ? 'none' : '';
        _fillDays(j.targets[pending]);
        bar.querySelector('#ddCleanTip').innerHTML =
          `清理「${esc((j.targets[pending] || {}).name || pending)}」：${POLICY[pending] || ''}` +
          (_danger(pending) ? `<br>${_danger(pending)}` : '');
      };
    });
    bar.querySelector('#ddCleanCancel').onclick = () => { pending = ''; bar.style.display = 'none'; };
    const _do = async (mode, days) => {
      if (!pending) return;
      const tip = bar.querySelector('#ddCleanTip');
      tip.textContent = '清理中…';
      // 轻审R2-7：请求在途禁用全部清理入口（垃圾桶与确认条），防双击并发
      const btns = el.querySelectorAll('[data-ddclean], #ddCleanPolicy, #ddCleanAll, #ddCleanOlderGo, #ddCleanDays');
      btns.forEach(b => b.disabled = true);
      try {
        const body = days ? {target: pending, mode, days} : {target: pending, mode};
        const r = await fetch('/api/data_dir/clean', {method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(body)});
        const j2 = await r.json();
        if (!j2.ok) { showBanner('清理失败: ' + (j2.err || ''), 3000, true); }
        // 下载进的是回收站：没腾出空间，但能找回——不说成「释放」
        else if ((pending === 'downloads' || pending === 'dlcache') && (j.targets[pending] || {}).trash) {
          showBanner(`已把 ${j2.removed} 项移入回收站（${_ddFmtSize(j2.freed || 0)}），可以找回`, 3600);
        } else showBanner(`已清理 ${j2.removed} 项，释放 ${_ddFmtSize(j2.freed || 0)}`, 3200);
      } catch(e) { showBanner('清理失败: ' + e, 3000, true); }
      pending = '';
      bar.style.display = 'none';
      _ddRefreshUsage(pane);
    };
    bar.querySelector('#ddCleanPolicy').onclick = () => _do('policy');
    bar.querySelector('#ddCleanOlderGo').onclick = () => {
      if (pendingDays) _do('older', pendingDays);
    };
    bar.querySelector('#ddCleanAll').onclick = () => _do('all');
  } catch(_) { el.textContent = '统计不可用'; }
}

// ---- 文件关联子页：各后缀 接管/还原 状态 + 全选/批量操作 ----
async function _stRenderAssocPane(pane) {
  pane.innerHTML = `
    <div class="dd-body">
      <div class="dd-label">文件关联接管</div>
      <div class="dd-sub">接管后双击文件用本工具打开；「还原」恢复系统默认。只改当前用户注册表，可逆。</div>
      <div class="assoc-list" id="assocList">加载中…</div>
      <div class="dd-actions" style="margin-top:14px;">
        <button class="btn ghost" id="assocAll" disabled>全部接管</button>
        <button class="btn ghost" id="assocRestoreAll" disabled>全部还原</button>
        <span class="dd-sub" id="assocHint" style="margin-left:auto;">若双击仍走旧程序：系统「打开方式→选择另一应用→始终」选一次本工具</span>
      </div>
      <div class="dd-note">接管时备份各后缀原默认值，还原即恢复；全部还原后自动清理注册的 ProgId（不留残余）。工具升级/移动位置后再次接管即可刷新命令路径。</div>
    </div>`;
  const list = pane.querySelector('#assocList');
  const render = items => {
    list.innerHTML = items.map(it => `
      <div class="assoc-item">
        <span class="ext">${esc(it.ext)}</span>
        <span class="st ${it.taken ? 'on' : ''}">${it.taken ? '✓ 已接管' : '— 系统默认'}</span>
        <button class="btn ghost assoc-btn" data-ext="${esc(it.ext)}" data-act="${it.taken ? 'restore' : 'takeover'}">${it.taken ? '还原' : '接管'}</button>
      </div>`).join('');
    list.querySelectorAll('.assoc-btn').forEach(btn => {
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const r = await fetch('/api/assoc/' + btn.dataset.act, {method:'POST',
            headers:{'Content-Type':'application/json'},
            body: JSON.stringify({exts: [btn.dataset.ext]})});
          const j = await r.json();
          if (!j.ok) showBanner((btn.dataset.act === 'takeover' ? '接管' : '还原') + '失败：' + (j.err || ''), 4000, true);
          else showBanner((btn.dataset.act === 'takeover' ? '已接管 ' : '已还原 ') + btn.dataset.ext, 2500);
        } catch(e) { showBanner('请求失败: ' + e, 4000, true); }
        _stRefreshAssoc(pane);
      };
    });
    const anyOn = items.some(i => i.taken), anyOff = items.some(i => !i.taken);
    pane.querySelector('#assocAll').disabled = !anyOff;
    pane.querySelector('#assocRestoreAll').disabled = !anyOn;
  };
  pane._assocRender = render;   // 刷新函数挂 pane（_stRefreshAssoc 复用）
  _stRefreshAssoc(pane);
  pane.querySelector('#assocAll').onclick = () => _assocBulk(pane, 'takeover');
  pane.querySelector('#assocRestoreAll').onclick = () => _assocBulk(pane, 'restore');
}

async function _stRefreshAssoc(pane) {
  const list = pane.querySelector('#assocList');
  if (!list) return;   // 已切到别的分区
  try {
    const r = await fetch('/api/assoc/status');
    const j = await r.json();
    if (j.ok && pane._assocRender) pane._assocRender(j.items);
  } catch(_) { list.innerHTML = '<div class="dd-sub">状态读取失败</div>'; }
}

async function _assocBulk(pane, act) {
  try {
    const st = await (await fetch('/api/assoc/status')).json();
    const exts = (st.items || []).filter(i => act === 'takeover' ? !i.taken : i.taken).map(i => i.ext);
    if (!exts.length) return;
    const r = await fetch('/api/assoc/' + act, {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({exts})});
    const j = await r.json();
    if (!j.ok) showBanner((act === 'takeover' ? '接管' : '还原') + '失败：' + (j.err || ''), 4000, true);
    else showBanner((act === 'takeover' ? '已接管 ' : '已还原 ') + exts.join(' '), 3000);
  } catch(e) { showBanner('请求失败: ' + e, 4000, true); }
  _stRefreshAssoc(pane);
}

function openSettingsPanel(section) {
  const m = _stModal();
  // 不指定分区 → 回到上次所在处（首次打开落终端设置，原默认不变）
  _stShowSection(m, section || localStorage.getItem('fc_st_sec') || 'term');
  m.classList.add('show');
}

// 迁移过程进度面板：环形动画 + 阶段文案（复制→校验→切换），请求返回即终态
function _ddProgress() {
  let m = $('ddProgressModal');
  if (!m) {
    m = document.createElement('div');
    m.className = 'modal dd-prog';
    m.id = 'ddProgressModal';
    m.innerHTML = `
      <div class="box" style="max-width:380px;">
        <div class="dd-prog-body">
          <div class="dd-prog-ring"><div class="dd-prog-dot"></div></div>
          <div class="dd-prog-title" id="ddProgTitle">正在迁移</div>
          <div class="dd-prog-stage" id="ddProgStage">复制文件中</div>
          <div class="dd-prog-sub">复制并校验通过后自动切换，旧目录保留。请勿关闭窗口。</div>
        </div>
      </div>`;
    document.body.appendChild(m);
  }
  const stages = ['复制文件中', '逐文件校验中', '切换数据目录'];
  let si = 0, timer = null;
  return {
    show(title) {
      m.querySelector('#ddProgTitle').textContent = title || '正在迁移';
      m.querySelector('#ddProgStage').textContent = stages[0];
      si = 0;
      m.classList.add('show');
      // 阶段文案按典型节奏推进（复制最久、校验次之、切换瞬时）；
      // 请求返回后 hide() 终止计时器，不依赖动画走完
      clearInterval(timer);
      timer = setInterval(() => {
        si = Math.min(si + 1, stages.length - 1);
        m.querySelector('#ddProgStage').textContent = stages[si];
      }, 4000);
    },
    hide() {
      clearInterval(timer);
      m.classList.remove('show');
    },
  };
}

// _ddConfirm 已归位到 core/dialog.js（全盘模块化阶段 3 M3）——入口 / 导航 /
// 可选模块 / 升级界面都要用它，留在设置模块里会让它们反向依赖设置页
// ---- 顶栏机器人 logo 即按钮：点击开设置弹窗 ----
(function initSettingsButton() {
  const logoIcon = document.querySelector('.logo .icon');
  if (logoIcon) {
    logoIcon.title = '设置（数据目录 / 外观主题）';
    logoIcon.style.cursor = 'pointer';
    // 不传分区：回到上次所在分区（曾硬编码 'term'——每次点开设置都被
    // 拉回终端设置，在 API 面板配置的用户实测「莫名跳转」）
    logoIcon.addEventListener('click', () => openSettingsPanel());
  }
})();

// ---- 首启引导：config 无 data_dir_prompted 时弹一次（用户选择数据目录）----
// 坑（曾每次启动都弹）：早期拿「data_dir 是否存在」当首启依据——用户点取消/不迁移
// 就永远不写 data_dir → 每次启动重弹。改用独立标记 data_dir_prompted：
// 引导展示过一次即写入，与用户是否迁移解耦。
(async function initDataDirGuide() {
  try {
    const r = await fetch('/api/data_dir');
    const j = await r.json();
    if (!j.ok) return;
    const r2 = await fetch('/api/theme');
    const cfg = await r2.json();
    if (cfg.data_dir_prompted) return;   // 引导已展示过，不再弹
    // 立即标记（在弹窗前写：进程崩溃/用户强关也不会下次重弹）
    fetch('/api/theme', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({data_dir_prompted: true})});
    const ok = await _ddConfirm('首次启动 · 选择数据目录',
      `日志、笔记、缓存等数据默认保存到：\n${j.default}\n\n数据跟工具目录走（备份工具目录即备份全部）。现在就查看或修改吗？`);
    if (ok) openSettingsPanel('data');
  } catch(_) {}
})();

// 模块化一期：转 ES module——跨文件/Python 裸引用消费名挂 window。
// 清单由 eslint no-undef 神谕反推（零启发式）：本文件转 module 后，其余
// 文件/Python 推送的裸标识符引用全部经 window 解析。
// （openSettingsPanel 的挂载只剩入口 init.js 在用；其它域改走下面的总线）
window.openSettingsPanel = openSettingsPanel;

// 全盘模块化阶段 3（M3）：「打开设置页」的处理者登记到指令总线
// （core/sense.js）。资源面板红条的「去安装」与对话域的「未检测到 claude」
// 引导原来都直接调本文件的 openSettingsPanel——它们因此依赖设置页，而设置
// 页又调资源面板的安装控制器。不指定分区就回到上次所在的分区
onUiAction('open_settings', (it) => openSettingsPanel(it && it.section));
// 小白化（2026-12-05 用户令「开箱即用」）：还没连接 AI 就提醒一次，点了直达上面的
// 连接向导。放在这条登记之后——它要先确认总线上有人接 open_settings 才弹
nudgeIfNotConnected();

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { openSettingsPanel };
