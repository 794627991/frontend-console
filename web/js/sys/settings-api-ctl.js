// 设置页「API 配置」分区控制器：连接向导挂载、新建方案、配置方案卡（设为默认 /
// 展开配置 / 删除 / 改名 / 填网关、密钥与模型表）、打开 settings.json、恢复默认配置。
// React 渲染层在 settings-api.jsx；方案卡与模型表在 settings-profiles-ctl.js /
// profile-models.js。
import { showBanner } from '../core/util.js';
import { _ddConfirm } from '../core/dialog.js';
import { openFileSmart } from '../editor/editor.js';
import { mountConnectWizard } from './api-connect.js';
import { createStore } from '../core/store.js';
import { bindProfiles, apiProfState } from './settings-profiles-ctl.js';

// 整页重渲信号：v 自增让渲染层换 key 重挂（等价旧实现的整块 innerHTML 重建）
export const apiStore = createStore({ v: 0, newMode: false });
function bump() { apiStore.set({ v: apiStore.get().v + 1, newMode: !!apiProfState.newMode }); }
export { bump as bumpApiPane };

export function bindApiPane(pane, opts) {
  const rerender = () => bump();
  const NEW = !!(opts && opts.newMode);
  const refresh = async () => {
    try {
      const j = await (await fetch('/api/claude/api_config')).json();
      const note = pane.querySelector('#apiNote');
      if (note) note.textContent = j.settings_path ? 'settings.json 路径：' + j.settings_path : '';
    } catch (e) {
      const note = pane.querySelector('#apiNote');
      if (note) note.textContent = '读取失败: ' + e;
    }
  };
  refresh();
  // 向导连上之后整页重渲：下面的方案列表跟着换成新配好的值。
  // 连接是异步的（最长约半分钟）：期间用户可能已切到别的分区、或关了设置页——那就别把
  // 人家顶回来，下次进本分区时自然渲染新状态（向导卡的容器已不在页面上 = 本分区已经不是当前内容）
  mountConnectWizard(pane.querySelector('#aiWizard'), {
    onDone: (host) => {
      apiProfState.newMode = false;
      // 连着向导的这段时间用户可能已切到别的分区：不把人家顶回来，但仓库里的 newMode 也要同步，
      // 否则切回 API 分区时仍按「新建中」渲染
      if (host && host.isConnected === false) { apiStore.set({ newMode: false }); return; }
      rerender();
    },
  });
  // 新建方案：建一条空白方案（不拿当前 settings.json），建好后自动展开新卡片，
  // 在卡片里填 BASE_URL、API Key 与模型表，点保存即写入
  pane.querySelector('#profSaveCur').onclick = async () => {
    const name = pane.querySelector('#profName').value.trim();
    if (!name) { showBanner('请先填写方案名', 3000, true); return; }
    try {
      const r = await fetch('/api/claude/profiles/save', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, blank: true }) });
      const j = await r.json();
      if (!j.ok) { showBanner('新建失败: ' + (j.err || ''), 4000, true); return; }
      apiProfState.newMode = false;
      apiProfState.openNext = name;
      showBanner('已新建方案「' + name + '」——填好 BASE_URL、API Key 与模型表后点保存', 4500);
      rerender();
    } catch (e) { showBanner('新建失败: ' + e, 4000, true); }
  };
  if (NEW) pane.querySelector('#apiNewCancel').onclick = () => {
    apiProfState.newMode = false; bump();
  };
  // ---- 配置方案卡（profiles）——独立控制器，共享模块状态 ----
  bindProfiles(pane, { refresh, bump });
  pane.querySelector('#apiOpenSettings').onclick = async () => {
    // 工具内打开（Monaco 编辑器），不是资源管理器——用户要直接改
    try {
      const j = await (await fetch('/api/claude/api_config')).json();
      if (j.settings_path) openFileSmart(j.settings_path, 'auto');
      else showBanner('未获取到 settings.json 路径', 3000, true);
    } catch (_) { showBanner('打开失败', 3000, true); }
  };
  pane.querySelector('#apiProvision').onclick = async () => {
    const ok = await _ddConfirm('恢复 Claude 默认配置',
      '补全 settings.json 缺省项（已有配置不动）+ statusline.py 缺了就铺上 + 把工具自带的 MCP（serial-console-pro）注册进 ~/.claude.json 并授权？\n\n同事机器装完工具后 Claude Code 里用不了自带 MCP，点这个即可修好。');
    if (!ok) return;
    try {
      const r = await fetch('/api/claude/provision', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) });
      const j = await r.json();
      showBanner(j.ok ? ('已完成：' + (j.notes || []).join('、')) : '恢复失败', 5000, !j.ok);
    } catch (e) { showBanner('恢复失败: ' + e, 4000, true); }
  };
}
