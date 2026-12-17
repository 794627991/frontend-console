// TFTP/HFS 面板的纯逻辑：大小格式化、传输/文件条目视图数据、折叠箭头。控制器（tftp-ctl.js）、
// React 组件（tftp-panel.jsx）与单测共用。不碰 DOM，不依赖 core/util.js（它顶层碰界面）。
import { ICO } from '../core/icons.js';

/** 与 core/util.js 的 _fmtSize 同一口径（纯函数版，避免顶层碰界面）。 */
export function fmtSize(n) {
  if (n == null) return '';
  if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + 'GB';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + 'MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + 'KB';
  return n + 'B';
}

export const secArrow = (open) => (open ? '▾' : '▸');

/** 一条传输记录画成组件要用的字段（图标、来源标签、大小文案、进度百分比、提示）。 */
export function transferView(t) {
  const active = t.status !== 'done' && t.status !== 'error';
  // get=设备下载(RRQ,有total)，put=设备上传(WRQ,total可能null)：完成/失败是文本字形，进行中看方向取图标
  const iconText = t.status === 'done' ? '✓' : t.status === 'error' ? '✗' : '';
  const iconHtml = iconText ? '' : (t.kind === 'get' ? ICO.upload : ICO.download);
  const hasTotal = active && t.total;
  const pct = hasTotal ? Math.min(100, Math.round(t.bytes / t.total * 100)) : 0;
  const size = t.status === 'done'
    ? fmtSize(t.bytes)
    : (hasTotal ? `${fmtSize(t.bytes)}/${fmtSize(t.total)} · ${pct}%` : fmtSize(t.bytes));
  const tip = (t.kind === 'get' ? '设备下载' : '设备上传') + (t.via === 'hfs' ? ' · HFS' : ' · TFTP');
  const title = `${tip} · ${t.peer}${t.err ? ' · ' + t.err : ''}`;
  // 无 total（WRQ 未协商 tsize）时进度条用不确定条纹动画，至少表明在传输
  return {
    active,
    statusCls: active ? 'active' : t.status,
    iconText,
    iconHtml,
    viaCls: t.via === 'hfs' ? 'via-hfs' : 'via-tftp',
    viaLabel: t.via === 'hfs' ? 'HFS' : 'TFTP',
    name: t.filename,
    size,
    title,
    hasTotal: !!hasTotal,
    pct,
  };
}

/** 一个目录文件画成组件要用的字段。 */
export function fileView(f) {
  return { name: f.name, size: fmtSize(f.size), title: `${f.name} · ${fmtSize(f.size)}` };
}

/** 脏检查 key：传输区（含进度与折叠态）与文件区（只在文件集变化时变）各一串。 */
export function transfersKey(open, transfers) {
  return JSON.stringify([open, transfers.map((t) => [t.status, t.bytes, t.total, t.filename, t.err, t.via])]);
}
export function filesKey(open, files) {
  return JSON.stringify([open, files.map((f) => [f.name, f.size])]);
}

/** 端口显示文本（标题栏里「 : 8081」这时一格）。 */
export const portText = (p) => ' : ' + p;
