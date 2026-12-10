import { connections } from '../core/util.js';
import { scheduleKwHighlight } from '../editor/highlight.js';
async function loadBuffer(portId, conn) {
  if (conn.loadingHistory) return;
  conn.loadingHistory = true;
  try {
    const r = await fetch('/api/buffer?port_id=' + encodeURIComponent(portId) + '&n=500');
    const j = await r.json();
    // await 期间连接可能已关闭，term 已 dispose，校验后再写
    if (connections[portId] !== conn || !conn.term) return;
    const lines = j.lines || [];
    if (lines.length) {
      // 历史行是"逻辑行"（后端已按 \n 切分、\r 覆盖处理过），用 \r\n 写入 xterm
      const text = lines.map(l => l.text || '').join('\r\n');
      if (text) conn.term.write(text + '\r\n');
      conn.oldestSeq = lines[0].seq;
      conn.hasMore = j.has_more !== false;
    } else {
      conn.hasMore = false;
    }
    conn.kwDecorLastRow = 0;
    scheduleKwHighlight(conn);
    if (conn.autoScroll) conn.term.scrollToBottom();
    // flush 历史加载期间缓冲的实时数据
    if (conn.pendingRaw) {
      const pend = conn.pendingRaw; conn.pendingRaw = '';
      conn.term.write(pend);
      scheduleKwHighlight(conn);
      if (conn.autoScroll) conn.term.scrollToBottom();
    }
  } catch(e) {} finally {
    conn.loadingHistory = false;
  }
}

// 跳到底部
function jumpToBottom(portId) {
  const conn = connections[portId];
  if (!conn || !conn.term) return;
  conn.autoScroll = true;
  conn.term.scrollToBottom();
  try { conn.term.focus(); } catch(e){}
}

// ============================================================
// 连接管理
// ============================================================

export { jumpToBottom, loadBuffer };
