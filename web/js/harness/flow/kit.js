// 会话流渲染层的小工具：图标库里的一枚、重段的门槛。
import { ICO16 } from '../../core/icons.js';

/** 只要图标库里的那一枚、不带槽：槽由组件自己画。ICO16 里没有的名字给空串，不出 undefined。 */
export function icoSvg(name) {
  return ICO16[name] || '';
}

/** 文本量超过这个数的过程段不做高度动画（动画期间每帧都要给整块内容排版）。 */
export const HEAVY_CHARS = 6000;
