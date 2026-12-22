// 会话页界面状态的写入口：受管的几个字段（base.js 的 _UI）由这里改，跟着它走的东西（标签页上的标签）
// 也在这里一起对齐。界面自己盯仓库（composer/ 里的组件），这里不画。
import { _HG } from './base.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';

/** 顶栏的会话标题；标签页上的标签跟着换。 */
export function harnessTitle(text) {
  _HG.title = text;
  if (!_hgConn) return;
  _hgConn.meta.label = text;
  const lb = _hgConn.tab && _hgConn.tab.querySelector('.label');
  if (lb) lb.textContent = text;
}

/** 工具执行权限（auto | confirm）。输入卡跟着标出「变更前确认」：宽屏靠权限 chip 自己变橙（它看这个状态），
 *  窄屏 chip 被收进「⋯」菜单，这个警示改由「⋯」按钮与菜单里那一行承载——样式认卡片上的 hg-perm-confirm 类。 */
export function harnessPerm(mode) {
  _HG.perm = mode;
  const card = nodes.wrap && nodes.wrap.querySelector('.hg-input-card');
  if (card) card.classList.toggle('hg-perm-confirm', mode === 'confirm');
}
