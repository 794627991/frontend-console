// 设置页「外观」分区控制器：界面风格、配色主题网格（两系并列）、界面缩放、
// 外观性能模式、Tab 模式、MD 预览主题。React 只画静态骨架，本模块填充动态区并绑事件。
import { ICO16 } from '../core/icons.js';
import { showBanner } from '../core/util.js';
import { THEMES, _isLight, _openCustomPanel, applyFontSettings, applyTheme, termFontSize, uiZoom } from '../core/theme.js';
import { STYLES, applyStyle, togglePerfMode } from '../core/skin.js';
import { _tabGetMode, _tabSetMode } from '../core/tabs.js';
import { _mdPvSetTheme, _mdPvTheme } from '../editor/editor.js';
import { MD_PV_OPTS } from './settings-pure.js';

export function bindAppearancePane(pane) {
  const q = (sel) => pane.querySelector(sel);
  const grid = q('#stThemeGrid');
  // 风格行：逐个胶囊，点选即切（联动配套配色）
  const styleRow = q('#stStyleRow');
  if (styleRow) {
    styleRow.innerHTML = '';
    const curStyle = document.documentElement.getAttribute('data-style') || 'default';
    STYLES.forEach(s => {
      const b = document.createElement('button');
      b.className = 'btn ghost style-chip' + (s.id === curStyle ? ' active' : '');
      b.textContent = s.name;
      b.title = s.desc;
      b.onclick = () => {
        applyStyle(s.id, true);
        showBanner(s.id === 'default' ? '已切回默认风格' : '已切换风格：' + s.name);
        bindAppearancePane(pane);   // 重渲染刷新选中态与配套配色高亮
      };
      styleRow.appendChild(b);
    });
  }
  // MD 预览主题选择器（auto/dark/light/paper）
  const mdPvRow = q('#stMdPvRow');
  if (mdPvRow && typeof _mdPvSetTheme === 'function') {
    mdPvRow.innerHTML = '';
    const cur = MD_PV_OPTS.find(o => o.id === (_mdPvTheme || 'auto')) ? (_mdPvTheme || 'auto') : 'auto';
    MD_PV_OPTS.forEach(o => {
      const b = document.createElement('button');
      b.className = 'btn ghost style-chip' + (o.id === cur ? ' active' : '');
      b.textContent = o.name;
      b.onclick = () => {
        _mdPvSetTheme(o.id);
        try { fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ md_preview_theme: o.id }) }); } catch (_) {}
        showBanner('MD 预览主题：' + o.name);
        bindAppearancePane(pane);
      };
      mdPvRow.appendChild(b);
    });
  }
  const cur = document.documentElement.getAttribute('data-theme') || 'deepblue';
  // 外观页只留毛玻璃特效向的性能模式
  const perfBtn = q('#apPerfToggle');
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
  // Tab 模式切换（平铺收缩 / 分组抽屉）
  const flatBtn = q('#apTabFlat'), drawerBtn = q('#apTabDrawer');
  if (flatBtn && drawerBtn && typeof _tabSetMode === 'function') {
    const syncTabMode = () => {
      const m = _tabGetMode ? _tabGetMode() : 'flat';
      // style-chip.active 才有选中视觉——原裸 btn ghost 的 active 无任何样式
      flatBtn.className = 'btn ghost style-chip' + (m === 'flat' ? ' active' : '');
      drawerBtn.className = 'btn ghost style-chip' + (m === 'drawer' ? ' active' : '');
      flatBtn.textContent = '平铺';
      drawerBtn.textContent = '分组抽屉';
    };
    flatBtn.onclick = () => { _tabSetMode('flat'); syncTabMode(); };
    drawerBtn.onclick = () => { _tabSetMode('drawer'); syncTabMode(); };
    syncTabMode();
  }
  const zoomVal = q('#apZoomVal');
  const syncZoom = () => { if (zoomVal) zoomVal.textContent = (typeof uiZoom === 'number' ? uiZoom : 100) + '%'; };
  syncZoom();
  const doZoom = (d) => {
    const z = Math.max(80, Math.min(130, (uiZoom || 100) + d));
    if (z === uiZoom) return;
    applyFontSettings(termFontSize, z, true);
    syncZoom();
  };
  if (q('#apZoomOut')) q('#apZoomOut').onclick = () => doZoom(-5);
  if (q('#apZoomIn')) q('#apZoomIn').onclick = () => doZoom(5);
  if (q('#apZoomReset')) q('#apZoomReset').onclick = () => { applyFontSettings(13, 100, true); syncZoom(); };
  if (!grid) return;
  // 两系并列 + 逐行对齐（grid 显式行定位，与换肤弹层同布局）
  grid.innerHTML = '';
  const cols = document.createElement('div');
  cols.className = 'set-theme-cols';
  grid.appendChild(cols);
  const put = (el, row, colIdx) => {
    el.style.gridRow = String(row);
    el.style.gridColumn = colIdx === 0 ? '1' : '2';
    cols.appendChild(el);
  };
  // 自定义两入口沉底并肩：两列项数不同（暗 8 / 亮 9），按各自序号排会把暗色自定义留在倒数第二行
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
          bindAppearancePane(pane);
          return;
        }
        applyTheme(t.id, true);
        showBanner('已切换主题：' + t.name);
        bindAppearancePane(pane);   // 重渲染刷新选中态
      };
      put(item, isCustomEntry ? customRow : i + 2, colIdx);
    });
  }
}
