// 弹层贴着锚点开的位置（纯几何，不碰界面）：layer.jsx 量完尺寸调它，测试直接喂矩形。
//
// 一般的弹层：底边在锚点上缘上方 6 像素、左缘对齐锚点左缘；先夹进参照盒（.hg-card-wrap，弹层的 offsetParent），再夹进
// 视口（两侧各留 6）。两道都要：窄窗口下参照盒可能只占视口一角，只夹一道会溢出去。
// 参照盒比弹层还窄时（窄窗口下 MCP 弹层比输入卡宽）盒子装不下它，「夹进盒子」就没有意义了——这时只按视口夹、仍然尽量贴着
// 锚点（只夹盒子的做法这时会把弹层推到盒子左缘、按钮却在盒子另一头）。
// 斜杠菜单是例外：与输入区同宽、贴着输入区上缘（照 CLI 的命令面板），锚点是输入框、输入区是它的父节点。
//
//   box     参照盒 { left, width, bottom }
//   anchor  锚点 { left, top, width, height }；null、或宽高都是 0（被藏起来了）= 锚点不在页面上，按参照盒左下角贴边开
//   stack   斜杠菜单用：输入区 { left, width, top }
//   size    弹层量出来的宽
//   view    视口 { w }
// 返回相对参照盒的 { left, bottom, width }（width 只有斜杠菜单有）
export function popPos(kind, box, anchor, stack, size, view) {
  if (kind === 'slash') {
    if (!stack) return null;
    return { left: stack.left - box.left, width: stack.width, bottom: box.bottom - stack.top + 6 };
  }
  // 锚点被藏起来了（窄屏下贴着的那颗 chip 收进「⋯」菜单，display: none）：矩形宽高都是 0，当作不在页面上——
  // 照 0 去算会把弹层送到参照盒上缘之外、左缘贴视口
  if (anchor && !(anchor.width || anchor.height)) anchor = null;
  const w = size || 0;
  const want = (anchor ? anchor.left : box.left + 6) - box.left;
  const minView = 6 - box.left;
  const maxView = Math.max(view.w - 6 - w - box.left, minView);
  const clamp = (x) => Math.min(Math.max(x, minView), maxView);
  // 盒子装得下（两边各留 6 还放得进）才先按盒子夹；装不下就只按视口夹
  const left = box.width >= w + 12 ? clamp(Math.max(6, Math.min(want, box.width - w - 6))) : clamp(want);
  return { left, bottom: box.bottom - (anchor ? anchor.top : box.bottom) + 6 };
}
