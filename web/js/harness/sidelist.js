// 会话列表侧栏上两个要问用户一声的动作：删除、重命名。列表怎么画在 composer/side.jsx，这里只做事。
// 两个动作都看服务端响应的 ok：失败（或请求没发成）只在界面上说一声，本地不回收、不刷新——
// 删 / 改名没做成却在界面上当成做了，刷新后又回来，与盘面不符（用户令：失败弹横幅、本地不回收）。
import { showBanner } from '../core/util.js';
import { _HG } from './base.js';
import { hgConfirm, hgPrompt } from './modal.js';
import { harnessTitle } from './uistate.js';
import { dropSessionRecords, refreshSessions, switchTo } from './sessions.js';

/** 发一个会改盘面的请求，回后端给的 JSON；网络错、非 JSON 当失败（带原因）。 */
async function _postJson(url, body) {
  try {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) });
    const j = await r.json();
    if (!j || typeof j.ok !== 'boolean') return { ok: false, err: '服务端没有给出结果' };
    return j;
  } catch (e) {
    return { ok: false, err: String(e) };
  }
}

/** 删除会话：确认后走服务端接口，成功再把本地的记录回收；删的是当前会话就回到新建。失败弹横幅、本地不动。 */
export async function sessionDelete(sid) {
  const ok = await hgConfirm('删除会话', '删除后该会话从列表移除，它的会话数据（基座会话库与本地文件）一并删除、不可恢复；换基座前建的旧会话，旧版转写仍只读保留（可用「恢复会话」找回）。确定删除？');
  if (!ok) return;
  const j = await _postJson('/api/harness/delete', { sid });
  if (!j.ok) { showBanner('删除会话失败：' + (j.err || '未知'), 3600, true); return; }
  if (j.zcode_left && j.zcode_left.length) showBanner('会话已删除，但它的本地数据没删干净，下次启动会自动重试', 8000, true);
  dropSessionRecords(sid);
  if (_HG.sid === sid) switchTo(null); else refreshSessions();
}

/** 重命名：服务端改成了才刷新列表；改的是当前会话，顶栏跟着换。失败弹横幅、不改顶栏。 */
export async function sessionRename(sid) {
  const s = (_HG.sessions || []).find((x) => x.sid === sid);
  const t = await hgPrompt('重命名会话', '会话名称', (s && s.title) || '');
  if (t === null) return;
  const j = await _postJson('/api/harness/rename', { sid, title: t });
  if (!j.ok) { showBanner('重命名失败：' + (j.err || '未知'), 3600, true); return; }
  refreshSessions();
  if (_HG.sid === sid) harnessTitle(t || '会话');
}
