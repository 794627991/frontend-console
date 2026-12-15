// 会话列表侧栏上两个要问用户一声的动作：删除、重命名。列表怎么画在 composer/side.jsx，这里只做事。
import { _HG } from './base.js';
import { hgConfirm, hgPrompt } from './modal.js';
import { harnessTitle } from './uistate.js';
import { dropSessionRecords, refreshSessions, switchTo } from './sessions.js';

/** 删除会话：确认后走服务端接口，再把本地的记录回收；删的是当前会话就回到新建。 */
export async function sessionDelete(sid) {
  const ok = await hgConfirm('删除会话', '删除后该会话从列表移除（~/.claude 转写保留）。确定删除？');
  if (!ok) return;
  await fetch('/api/harness/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sid }) });
  dropSessionRecords(sid);
  if (_HG.sid === sid) switchTo(null); else refreshSessions();
}

/** 重命名：改完刷新列表；改的是当前会话，顶栏跟着换。 */
export async function sessionRename(sid) {
  const s = (_HG.sessions || []).find((x) => x.sid === sid);
  const t = await hgPrompt('重命名会话', '会话名称', (s && s.title) || '');
  if (t === null) return;
  await fetch('/api/harness/rename', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sid, title: t }) });
  refreshSessions();
  if (_HG.sid === sid) harnessTitle(t || '会话');
}
