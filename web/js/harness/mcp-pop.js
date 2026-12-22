// ============================================================
// harness 输入卡「MCP」弹层（后端地址 + 已注册工具 + 最近调用）
// ------------------------------------------------------------
// 用户令：MCP 弹层挂在 harness 输入卡「技能」旁边，与技能 / 模型走
// 同一套弹层（harness/input-fx.js 的 openPop）。弹层的内容是 React 画的（pop/mcp.jsx）。
// 数据源：GET /api/ai/mcp_info。弹层挂着时每 5 秒拉一次，写进界面状态里的 mcpInfo；输入卡上那颗
// 钮的运行状态由 mcpStateRefresh 低频刷新。
// ============================================================
import { _HG } from './base.js';
import { mcpInfoView } from './composer/model.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';
import { openPop } from './input-fx.js';
import { poller } from '../core/poll.js';
import { tabSignal } from '../core/tabs.js';
let _mcpPoll = null, _mcpSig = '';

/** 打开 MCP 弹层。anchor 是输入卡上的「MCP」钮，窄屏下是「⋯」钮。数据由弹层挂着的那段时间自己拉（mcpPoll）。
 *  上一场的数据在打开这一刻就清掉：弹层挂着的第一帧不能画出上一次的列表与页签——放到数据轮询里去清就晚了一拍
 *  （轮询是组件挂上之后才开始的）。 */
function mcpPopOpen(anchor) {
  if (!anchor) return;
  _HG.mcpSheet = 'tools';
  _HG.mcpInfo = null;
  openPop('mcp', anchor);
}

/** MCP 弹层的数据：弹层挂着时每 5 秒拉一次 /api/ai/mcp_info；卸掉就停（on 传 false）。宿主没了（标签页销毁）轮询器自己停。
 *  每次重新开始都先把上一场留下的状态清掉——关着的时候后端起没起过，要重新检测才算数。
 *  内容没变就不写界面状态（比对整份数据的签名）：弹层每一拍重画一遍工具列表没有必要。 */
function mcpPoll(on) {
  if (!on) {
    if (_mcpPoll) { _mcpPoll.stop(); _mcpPoll = null; }
    return;
  }
  if (_mcpPoll) { _mcpPoll.poke(); return; }
  _HG.mcpSheet = 'tools';   // 打开那一刻 mcpPopOpen 已经清过一回：这里是兜底，不经过它直接开始也重新检测
  _HG.mcpInfo = null;
  _mcpSig = '';
  _mcpPoll = poller((live) => fetch('/api/ai/mcp_info')
    .then((r) => r.json())
    .then((j) => {
      const view = mcpInfoView(j);
      if (!view || !live()) return;
      const sig = JSON.stringify(view);
      if (sig === _mcpSig) return;
      _mcpSig = sig;
      _HG.mcpInfo = view;
    })
    .catch(() => {}), { ms: 5000, signal: _hgConn ? tabSignal(_hgConn) : undefined,
      visible: () => document.visibilityState === 'visible' });
}

// 输入卡「MCP」钮上的运行状态：图标在「插头 / 断开」之间切，看界面状态里的 mcpOn（composer/foot.jsx 画）。
// harness tab 不在就不发请求；周期由 init.js 的轮询区驱动（30 秒一次），harness 建 tab 时也调一次。
// 没取到状态时记成 null——界面标成弱化态、悬浮提示里写「状态未知」，不冒充「未运行」
async function mcpStateRefresh() {
  if (!nodes.wrap || !nodes.wrap.isConnected) return;
  let j = null;
  try { j = await (await fetch('/api/ai/mcp_info')).json(); } catch(_) {}
  _HG.mcpOn = (j && j.ok) ? !!j.backend_url : null;
}

// harness/main.js 静态 import 开弹层与弹层的数据轮询；init.js 的轮询区直调 mcpStateRefresh。
export { mcpPoll, mcpPopOpen, mcpStateRefresh };
