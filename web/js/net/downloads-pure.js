// 下载中心的纯逻辑：大小格式化、状态文案、进度条与按钮清单。控制器（downloads.js）与
// React 组件（downloads-panel.jsx）与单测共用。不碰 DOM，不依赖 core/util.js（它顶层碰界面）。

/** 人类可读的字节数：B/KB/MB/GB，小数位随量级收。 */
export function fmtBytes(n) {
  n = +n || 0;
  const units = ['B', 'KB', 'MB', 'GB'];
  let u = 0;
  while (n >= 1024 && u < 3) { n /= 1024; u++; }
  return u ? n.toFixed(n < 10 ? 2 : n < 100 ? 1 : 0) + ' ' + units[u] : n + ' B';
}

/** 一行下载的状态文案（带速度估算；ts 是后端记的开始时刻，同一台机器时钟一致）。 */
export function stateText(r, now) {
  if (r.state === 'completed') return '已完成 · ' + fmtBytes(r.received);
  if (r.state === 'cancelled') return '已取消';
  if (r.state === 'interrupted') return '失败：' + (r.error || '原因未知');
  const got = fmtBytes(r.received);
  if (!r.total) return '下载中 · 已收 ' + got;
  const used = (now == null ? Date.now() / 1000 : now) - (+r.ts || 0);
  const speed = used > 1 ? ' · ' + fmtBytes(r.received / used) + '/s' : '';
  return '下载中 · ' + got + ' / ' + fmtBytes(r.total) + speed;
}

/** 进度百分比（完成 100，进行中最多 99，无总数按 0）。 */
export function rowPct(r) {
  if (r.state === 'completed') return 100;
  return r.total ? Math.min(99, Math.floor(100 * r.received / r.total)) : 0;
}

/** 进度条类名：done / bad 区分态。 */
export function barClass(r) {
  return 'dl-bar' + (r.state === 'completed' ? ' done' : r.state === 'interrupted' ? ' bad' : '');
}

/** 这一行该出哪些动作按钮：进行中能取消才给「取消」；已结束给「移除」（完成的还有打开/所在文件夹）。 */
export function rowActs(r, canCancel) {
  const acts = [];
  if (r.state === 'in_progress') {
    if (canCancel) acts.push('cancel');
  } else {
    acts.push('forget');
    if (r.state === 'completed') acts.unshift('reveal', 'open');
  }
  return acts;
}

export const ACT_LABEL = { cancel: '取消', open: '打开', reveal: '所在文件夹', forget: '移除' };

/** 列表展示顺序：最新的在前。 */
export function orderedRows(rows) {
  return Array.from(rows.values()).reverse();
}
