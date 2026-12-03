// ============================================================
// 共享右键菜单 builder（a209 批1：文件树 IDE 化地基）
// ------------------------------------------------------------
// 抽自 search.js showCtxMenu 与 file-tree.js contextmenu 的重复模式
// （两方各自 innerHTML + 定位 + 绑 onclick）。命令表驱动：
//   buildCtxMenu(x, y, [
//     { icon: '📋', label: '复制选中', shortcut: 'Ctrl+C', disabled, action() {} },
//     { sep: true },
//     ...
//   ])
// 全局关闭监听（点击外部/滚动/Escape）留在 search.js（唯一注册方，
// 双注册会关两次——无害但没必要）。
// ============================================================
import { $, esc, showBanner } from './util.js';
function buildCtxMenu(x, y, items) {
  const m = typeof $ === 'function' && $('ctxMenu');
  if (!m) return;
  m.innerHTML = items.map(it => it.sep
    ? '<div class="ctx-sep"></div>'
    : `<div class="ctx-item${it.disabled ? ' disabled' : ''}" data-act="${esc(it.act || it.label)}">` +
      // a259：图标装进固定 16×16 居中盒（.ctx-ico）——SVG/emoji 统一光学
      // 对齐（不再与文本基线错位）；icon 原样插入（SVG 字符串），label 转义
      (it.icon ? `<span class="ctx-ico">${it.icon}</span>` : '') + esc(it.label) +
      (it.shortcut ? ` <span class="ctx-kbd">${esc(it.shortcut)}</span>` : '') +
      '</div>').join('');
  m.style.display = 'block';
  const mw = m.offsetWidth, mh = m.offsetHeight;
  m.style.left = Math.max(2, Math.min(x, window.innerWidth - mw - 4)) + 'px';
  m.style.top = Math.max(2, Math.min(y, window.innerHeight - mh - 4)) + 'px';
  m.querySelectorAll('.ctx-item').forEach(el => {
    el.onclick = () => {
      const act = el.dataset.act;
      if (el.classList.contains('disabled')) return;
      hideCtxMenu();
      const it = items.find(i => !i.sep && (i.act || i.label) === act);
      if (it && typeof it.action === 'function') {
        try { it.action(); } catch (e) { showBanner('操作失败: ' + e, 4000, true); }
      }
    };
  });
}

// 关闭菜单 + 全局关闭监听（点击外部 / 滚动 / Escape）
// 全盘模块化阶段 3（M1）：自 search.js 迁入。它原在终端搜索模块里，于是这个
// 通用组件反向依赖 search.js → editor.js，而 tab 系统（core/tabs.js）又依赖
// 本组件——7 条跨域回路都从这一处经过。
function hideCtxMenu() {
  const m = $('ctxMenu');
  if (m) m.style.display = 'none';
}
document.addEventListener('click', hideCtxMenu);
document.addEventListener('scroll', hideCtxMenu, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape') hideCtxMenu(); });

// 模块化一期：转 ES module——当时把跨文件/Python 裸引用消费名挂 window（全盘模块化
// 阶段 3 已撤销：消费名一律改为 ES module 导出，见文件尾）。
// 清单由 eslint no-undef 神谕反推（零启发式）：本文件转模块后，其余

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { buildCtxMenu, hideCtxMenu };
