// 输入卡这一块的视图模型（纯函数）：界面状态仓库里的数怎么变成看到的样子。组件只管画。
import { _hgWarnPct } from '../base.js';

/** 上下文圆环。ring 是 { used, max }（max = 0 是分母还不知道；null 是还没有这个会话的数），base 是这个会话方案的
 *  压缩线（窗口的百分之几）。有用量才画弧与百分比：显示用 floor——99.5% 不能看起来像 100%，那正是「界面满格但
 *  CLI 没压缩」；到预警线变橙、95% 起变红，判色用 round，与胶囊、侧栏同一个口径（否则 79.6% 会出现「胶囊橙、圆环蓝」
 *  的同屏矛盾）。 */
export function ringView(ring, base) {
  const used = (ring && ring.used) || 0;
  const max = (ring && ring.max) || 0;
  if (!(max > 0)) return { used: 0, max: 0, full: false, pct: 0, text: '', col: '', warn: false };
  const pct = Math.min(100, used / max * 100);
  const warnAt = _hgWarnPct(max, base);
  const full = used > 0;
  const band = Math.round(pct);
  return {
    used, max, full, pct,
    text: Math.floor(pct) + '%',
    col: band >= 95 ? 'var(--neon-red, #e06c75)' : band >= warnAt ? 'var(--neon-orange, #d29922)' : 'var(--accent)',
    warn: full && band >= warnAt,
  };
}

// chip 与弹层共用的文案表（chips.js 以原来的名字转出去）
export const PERMS = { auto: '自动执行', confirm: '变更前确认' };
export const THINKS = { low: '低', medium: '中', high: '高', max: '最高' };
export const THINK_TOK = { low: '4K', medium: '10K', high: '20K', max: '32K' };

/** 权限 chip 与菜单里写的字：认不出的档位按默认的「自动执行」写。 */
export const permText = (perm) => PERMS[perm] || PERMS.auto;
/** 思考深度 chip 与菜单里写的字：没设就是「默认」。 */
export const thinkText = (lv) => (lv ? THINKS[lv] || lv : '默认');
/** 模型 chip 上写的名字：会话选了的；没选就是模型表里的默认；表还没到写「模型」。 */
export const modelText = (model, models) => model || (models && models.default) || '模型';
/** 拼进 HTML 串的文字转义（与 core/util.js 的 esc 同一套；这里不依赖那个模块——它顶层碰界面）。 */
export const escText = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

/** 项目目录 chip 上写的字：目录的最后一段；没选就是「选择项目」。 */
export const projText = (cwd) => (cwd ? (String(cwd).split(/[\\/]/).pop() || cwd) : '选择项目');
/** 引用条：谁说的、原文（悬浮提示里给全文）、写在条上的那句——正文里的空白压成单个空格，超过 60 个字截断。 */
export function quoteView(quote) {
  if (!quote) return null;
  const text = String(quote.text || '');
  const brief = text.replace(/\s+/g, ' ').trim();
  return { who: quote.who, text, label: quote.who + '：' + (brief.length > 60 ? brief.slice(0, 59) + '…' : brief) };
}
/** 附件缩略图的地址：走只读路由，不直接拿本地路径当图片地址（http 页面加载不了盘符路径）。路径里带分隔线的按整条路径
 *  回源——拖进来的图片是磁盘绝对路径，按文件名查上传目录会 404；上传 / 贴图来的按文件名。 */
export const attUrl = (a) => {
  const p = String((a && a.path) || '');
  return '/api/harness/file?' + (/[\\/]/.test(p) ? 'path=' + encodeURIComponent(p) : 'name=' + encodeURIComponent(p));
};
