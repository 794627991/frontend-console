// 设置页的入口与对外表面：弹窗开合 / 分区切换（settings-ctl.js）、各分区渲染
// （settings-panes.jsx 与 settings-api.jsx / settings-res.jsx）、常见问题扩展条目、顶栏 logo
// 点击、首启数据目录引导、指令总线 open_settings 登记、未连接 AI 提醒。
import { onUiAction } from '../core/sense.js';
import { nudgeIfNotConnected } from './api-connect.js';
import { openSettingsPanel, pushFaq, bootSettings } from './settings-ctl.js';
import './settings-panes.js';

// 常见问题速查的扩展条目：可选功能模块（发行版可裁剪）在模块求值时把只在自己
// 在时才有意义的那几条登记进来（"• …"），帮助子页渲染时并进列表——本模块不写
// 它们的文案，也不按模块名点名；模块不在就没有那几条
export function addFaqItem(text) {
  pushFaq(text);
}

// openSettingsPanel 仍挂 window：入口 init.js 等 module 外的消费方经它取用；
// 其它域改走下面的总线
window.openSettingsPanel = openSettingsPanel;

// 「打开设置页」的处理者登记到指令总线（core/sense.js）：资源面板红条的「去安装」与
// 对话域的「未检测到 claude」引导都经总线来。不指定分区就回到上次所在的分区
onUiAction('open_settings', (it) => openSettingsPanel(it && it.section));

bootSettings();

// 未连接 AI 时提醒一次，点了直达连接向导（放在 open_settings 登记之后——要先有人接）
nudgeIfNotConnected();

export { openSettingsPanel };
