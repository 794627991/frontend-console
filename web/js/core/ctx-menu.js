// ============================================================
// 共享右键菜单 builder
// ------------------------------------------------------------
// 命令表驱动：
//   buildCtxMenu(x, y, [
//     { icon: '📋', label: '复制选中', shortcut: 'Ctrl+C', disabled, action() {} },
//     { sep: true },
//     ...
//   ])
// 全局关闭监听（点击外部/滚动/Escape）在本文件注册，只此一份——
// 双注册会关两次（无害但没必要）。
// ============================================================
import { $, esc, showBanner } from './util.js';
function buildCtxMenu(x, y, items) {
  const m = typeof $ === 'function' && $('ctxMenu');
  if (!m) return;
  m.innerHTML = items.map(it => it.sep
    ? '<div class="ctx-sep"></div>'
    : `<div class="ctx-item${it.disabled ? ' disabled' : ''}" data-act="${esc(it.act || it.label)}">` +
      // 图标装进固定 16×16 居中盒（.ctx-ico）——SVG/emoji 统一光学对齐；
      // icon 原样插入（SVG 字符串），label 转义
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
// 监听只在本文件注册一份：这个通用组件被 search / file-tree / tabs 多方
// 依赖，若由消费方各自注册会重复关闭（无害但没必要）。
function hideCtxMenu() {
  const m = $('ctxMenu');
  if (m) m.style.display = 'none';
}
document.addEventListener('click', hideCtxMenu);
document.addEventListener('scroll', hideCtxMenu, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape') hideCtxMenu(); });

// 对外表面只有 ES module 导出
export { buildCtxMenu, hideCtxMenu };
