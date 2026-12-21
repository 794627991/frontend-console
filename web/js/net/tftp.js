// TFTP/HFS 面板入口：挂 React 根到 #tftpPane、接上分隔条拖动与三档轮询。
// 控制器（仓库、轮询抓取、端口串行链、高度记忆）在 tftp-ctl.js，组件在 tftp-panel.jsx。
import { poller } from '../core/poll.js';
import { $ } from '../core/util.js';
import { mountTftpPanel } from './tftp-panel.js';
import {
  tftpStore, refreshTftp, tftpRunning, tftpActive, initTftpResizer, onHeadClick, toggleSec, toggleTftp,
  pickTftpDir, _tftpInlineDirInput, finishDirEdit, startPortEdit, finishPortEdit,
} from './tftp-ctl.js';

// 挂 React 根到 #tftpPane（index.html 的静态子节点由它接替渲染），并接上分隔条与轮询
function bootTftp() {
  const resizer = $('tftpResizer');
  const pane = $('tftpPane');
  if (!pane) return;
  if (resizer) initTftpResizer(pane, resizer);
  const ctl = {
    onHeadClick, toggleSec, toggleTftp, pickDir: pickTftpDir, startDirEdit: _tftpInlineDirInput,
    finishDirEdit, startPortEdit, finishPortEdit,
  };
  mountTftpPanel(pane, tftpStore, ctl);
  refreshTftp();
  // 传输进度刷新：空闲 2s 兜底，进行中 0.5s 抓进度（active 状态用变量从 status 响应记录，
  // 不查 DOM——传输刚启动时 DOM 还没渲染出 active 项）。空闲轮询带可见性与面板收起门控：
  // TFTP 根在网络盘时每次 status 都是 30+ 次网络 stat，页面在后台 / 面板收起时还 2s 一拍，
  // 会占满浏览器同源连接池，把串口按键的 POST 挤成秒级排队（用户实锤串口敲键 1s+）。
  // 进行中那一档不受门控：进度必须跟。停机不跑 2s 轮询——启停 / 切目录都有显式 refreshTftp
  // （用户实锤「TFTP/HFS 关了轮询还在跑」），只留 10s 慢速哨兵捕获 MCP / 外部启停：
  // 三档频率 传输中 0.5s > 运行中 2s > 停机 10s。
  poller((live) => refreshTftp(live), { ms: 500, immediate: false, visible: () => tftpActive() });
  poller((live) => refreshTftp(live), { ms: 2000, immediate: false, visible: () => {
    if (!tftpRunning() || tftpActive() || document.hidden) return false;
    return !(pane.offsetHeight === 0 || pane.classList.contains('collapsed'));
  } });
  poller((live) => refreshTftp(live), { ms: 10000, immediate: false, visible: () => {
    if (tftpRunning() || tftpActive() || document.hidden) return false;
    return true;
  } });
}

bootTftp();
