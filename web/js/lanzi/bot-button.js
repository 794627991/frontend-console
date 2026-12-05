// lanzi/bot-button.js — harness 侧栏的「机器人 / 登录」入口按钮
//
// a672（用户定调）：机器人凭据与账号登录整体迁到 lanzi 域的面板（panel.js）。侧栏
// 这颗按钮只做状态显示；点击行为由 panel.js 的捕获监听接管（直接切/开 lanzi tab）。
// 数据源是 /api/lanzi/bot_status（后端 status_snapshot 原样）。
//
// 为什么在本域：它是内网功能的入口，对外发行版整个裁掉。harness 只在侧栏留一个
// 槽位（harness/shell.js 的 addSideExtras），本模块求值时登记注入——harness 不认识
// 本域，也不必「接口 404 就把按钮藏起来」。本模块晚于 harness 面板加载时，自己往
// 已有的槽位里补（下方的 querySelectorAll）。
import { addSideExtras } from '../harness/shell.js';
import { botLed } from './robot.js';
import { styleReady } from './style.js';

const BTN = `<button class="hg-prompt-btn hg-login-side" data-hg-login-toggle title="打开 Lanzi 专栏（内网登录 + 机器人 + 额度）。指示灯=机器人在线状态，用户名颜色=登录状态">
    <span class="hg-login-dot off" data-hg-login-dot></span>
    <span class="hg-login-botlabel">机器人</span>
    <span class="hg-login-userlabel" data-hg-login-text>未登录</span>
  </button>`;

// 样式就位后再放按钮（本域的样式表是异步补的），免得先闪一下没样式的按钮
function mount(slot) {
  if (!(slot instanceof Element) || slot.querySelector('[data-hg-login-toggle]')) return;
  slot.insertAdjacentHTML('beforeend', BTN);
  refresh();
}
addSideExtras((slot) => { styleReady().then(() => mount(slot)); });
// 本模块晚于 harness 面板加载：已有的槽位现在补
document.querySelectorAll('[data-hg-side-extras]').forEach((slot) => {
  styleReady().then(() => mount(slot));
});

async function refresh() {
  try {
    // 带超时：worker 半死时裸 fetch 永不 settle，30s 定时器会累积 pending
    const ctl = new AbortController();
    const tid = setTimeout(() => ctl.abort(), 4000);
    let j;
    try {
      const r = await fetch('/api/lanzi/bot_status', { signal: ctl.signal });
      j = await r.json();
    } finally { clearTimeout(tid); }
    if (!j || !j.ok) return;
    document.querySelectorAll('[data-hg-login-toggle]').forEach((tg) => {
      const dot = tg.querySelector('[data-hg-login-dot]');
      const txt = tg.querySelector('[data-hg-login-text]');
      // 指示灯与面板里的状态灯同一个函数（robot.js 的 botLed，只差类名前缀）
      if (dot) dot.className = botLed(j).replace(/^lz-dot/, 'hg-login-dot');
      if (!txt) return;
      // 指示灯只表达机器人状态；用户名用颜色表达登录状态
      if (j.username) {
        txt.textContent = j.username;
        txt.className = 'hg-login-userlabel on';
      } else {
        txt.textContent = '未登录';
        txt.className = 'hg-login-userlabel off';
      }
    });
  } catch (_) {}
}
setInterval(refresh, 30000);   // 低频保活（机器人/登录态显示）
