// 设置页外壳控制器：弹窗开合、分区切换、常见问题扩展条目、启动副作用（顶栏 logo 点击、
// 首启数据目录引导）。分区渲染在 settings-panes.jsx / settings-res.jsx / settings-api.jsx，
// 对外入口由 settings.js 收口（openSettingsPanel 挂 window、open_settings 登记总线）。
import { createStore } from '../core/store.js';
import { _ddConfirm } from '../core/dialog.js';

// jsx 渲染层在模块顶层登记挂载回调（建 React 根）
export const setApi = { mountModal: null };

// 常见问题速查的扩展条目：可选功能模块（发行版可裁剪）在模块求值时把只在自己
// 在时才有意义的那几条登记进来（"• …"），帮助子页渲染时并进列表——本模块不写
// 它们的文案，也不按模块名点名；模块不在就没有那几条
export function pushFaq(text) {
  if (typeof text !== 'string' || !text.trim()) throw new Error('[settings] addFaqItem: 要一条非空的文本');
  modalStore.set({ faq: (modalStore.get().faq || []).concat([text]) });
}

// section：当前分区 id；open：弹窗是否显示
export const modalStore = createStore({ open: false, section: 'term', faq: [] });

let _modalHost = null, _modalRoot = null;

function _syncShow() {
  if (!_modalHost) return;
  _modalHost.classList.toggle('show', !!modalStore.get().open);
}

function _ensureModal() {
  if (_modalHost) return;
  _modalHost = document.createElement('div');
  _modalHost.id = 'settingsModal';
  _modalHost.className = 'modal';
  document.body.appendChild(_modalHost);
  modalStore.subscribe(_syncShow);
  if (setApi.mountModal) _modalRoot = setApi.mountModal(_modalHost, modalStore);
}

// 分区切换：记住上次所在分区（localStorage.fc_st_sec），未知 id 兜底到外观
export function showSection(sec) {
  try { localStorage.setItem('fc_st_sec', sec); } catch (_) {}
  modalStore.set({ section: sec, open: true });
  _syncShow();
}

export function openSettingsPanel(section) {
  _ensureModal();
  let sec = section;
  if (!sec) {
    try { sec = localStorage.getItem('fc_st_sec') || 'term'; } catch (_) { sec = 'term'; }
  }
  showSection(sec);
  modalStore.set({ open: true });
  _syncShow();
}

export function closeSettingsPanel() {
  modalStore.set({ open: false });
  _syncShow();
}

// ---- 顶栏机器人 logo 即按钮：点击开设置弹窗 ----
function initSettingsButton() {
  const logoIcon = document.querySelector('.logo .icon');
  if (!logoIcon) return;
  logoIcon.title = '设置（数据目录 / 外观主题）';
  logoIcon.style.cursor = 'pointer';
  // 不传分区：回到上次所在分区——硬编码 'term' 会把每次点开都拉回终端设置
  logoIcon.addEventListener('click', () => openSettingsPanel());
}

// ---- 首启引导：config 无 data_dir_prompted 时弹一次（用户选择数据目录）----
// 用独立标记 data_dir_prompted：引导展示过一次即写入，与用户是否迁移解耦。
async function initDataDirGuide() {
  try {
    const r = await fetch('/api/data_dir');
    const j = await r.json();
    if (!j.ok) return;
    const r2 = await fetch('/api/theme');
    const cfg = await r2.json();
    if (cfg.data_dir_prompted) return;
    // 立即标记（在弹窗前写：进程崩溃/用户强关也不会下次重弹）
    fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data_dir_prompted: true }) });
    const ok = await _ddConfirm('首次启动 · 选择数据目录',
      `日志、笔记、缓存等数据默认保存到：\n${j.default}\n\n数据跟工具目录走（备份工具目录即备份全部）。现在就查看或修改吗？`);
    if (ok) openSettingsPanel('data');
  } catch (_) {}
}

export function bootSettings() {
  initSettingsButton();
  initDataDirGuide();
}
