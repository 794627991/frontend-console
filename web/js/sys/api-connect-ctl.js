// 「连接 AI」向导卡的状态与交互控制器（纯 JS，不拼界面结构）。
// 渲染在 api-connect.jsx（ConnectWizard 组件订阅每张卡的仓库）；对外接口（fetchProviders /
// nudgeIfNotConnected / mountConnectWizard）由渲染层重导出，调用方（设置页、init）不变。
//
// 连接 = 一次 POST /api/claude/providers/connect：后端先拿密钥发一条最小的测试请求，
// 通了才把端点、七个模型档位、上下文窗口一起写好并存成方案激活。不通就一个字
// 不写，把原因说成能照着做的话带回来。本模块只依赖 core（util / sense），挂载点由设置页给。
import { notifyPop, showBanner } from '../core/util.js';
import { dispatchUi, hasUiAction } from '../core/sense.js';
import { createStore } from '../core/store.js';

// 渲染层在模块顶层登记 mount 回调（建 React 根），控制器经它挂载；避免 ctl→jsx 循环引用。
export const aiwApi = { mount: null };

/** 拉服务商表（读接口，不探网）。失败抛错，由挂载方决定怎么显示。 */
export async function fetchProviders() {
  const r = await fetch('/api/claude/providers');
  const j = await r.json();
  if (!j || !j.ok) throw new Error((j && j.err) || '读取失败');
  return j;
}

let _nudging = false;     // 这一下提醒正在准备（延时 + 读状态）：别叠两次

/**
 * 打开工具后提醒一次：还没连接 AI 就给一条可点的通知，点了直达设置页「API 配置」的
 * 连接向导（走指令总线上设置页登记的 open_settings，本模块不认识设置页）。
 * 已配过密钥、或这个页面会话里提醒过了，什么都不做。
 *
 * 「提醒过了」的标记在**真弹了之后**才置：读状态失败（后端还没起来）、没人接这条指令的
 * 时候不算提醒过——那样新用户这一整个页面会话都不会再被提醒。
 */
export function nudgeIfNotConnected(delayMs = 3500) {
  let seen = false;
  try { seen = sessionStorage.getItem('fc_ai_nudge') === '1'; } catch (_) { /* 存储不可用：每次都提醒 */ }
  if (seen || _nudging) return;
  _nudging = true;
  setTimeout(async () => {
    let j = null;
    try { j = await fetchProviders(); } catch (_) { _nudging = false; return; }    // 没读到：不算提醒过
    _nudging = false;
    if (!j || j.configured || !(j.providers || []).length) return;
    if (!hasUiAction('open_settings')) return;       // 没人接这条指令（极简页面）：不弹一条点不动的通知
    try { sessionStorage.setItem('fc_ai_nudge', '1'); } catch (_) { /* 同上 */ }
    const d = notifyPop('还没连接 AI：选一家服务商、粘贴密钥就能用——点这条通知去连接', 12000);
    if (!d || !d.addEventListener) return;
    d.style.cursor = 'pointer';
    d.addEventListener('click', () => {
      dispatchUi({ action: 'open_settings', section: 'api' });
    });
  }, delayMs);
}

/** 下拉项文案：名称 +（推荐）+ · 当前。 */
export function optionText(p) {
  return p.name + (p.recommend ? '（推荐）' : '') + (p.current ? ' · 当前' : '');
}

/** 当前已连接/已配置的一行提示。 */
export function nowText(configured, list) {
  const cur = (list || []).filter(p => p.current).map(p => p.name);
  return configured || cur.length
    ? '当前：' + (cur.length ? cur.join('、') + ' 已连接' : '已配置（不是下面这些服务商）')
    : '还没连接';
}

/** 服务商说明：note + 主力/小任务模型。 */
export function noteText(p) {
  return [p.note, `主力模型 ${p.flagship}，小任务用 ${p.fast}`].filter(Boolean).join('。');
}

/** 初始快照：选中的服务商默认取「当前」→ 后端 default → 第一项。 */
export function initWizardState(j) {
  const list = (j.providers || []).map(p => Object.assign({}, p));
  const configured = !!j.configured;
  const pick = list.find(p => p.current) || list.find(p => p.id === j.default) || list[0];
  return { list, configured, pickId: pick ? pick.id : '', key: '', showKey: false, busy: false, state: { msg: '', bad: false }, skipShown: false };
}

/**
 * 往 host 里挂一张向导卡（同步挂；读表在挂之前异步做）。onDone(host)：连上之后调一次，
 * 参数是这张卡的容器（设置页用它刷新下面的手动表单与方案列表）。
 */
export async function mountConnectWizard(host, opts = {}) {
  const onDone = typeof opts.onDone === 'function' ? opts.onDone : () => {};
  let j;
  const unmount = () => { if (host.__aiwRoot) { try { host.__aiwRoot.unmount(); } catch (_) {} host.__aiwRoot = null; } };
  try {
    j = await fetchProviders();
  } catch (e) {
    unmount();
    host.innerHTML = `<div class="dd-sub" style="color:var(--neon-red);">服务商列表读取失败：${escapeHtml(e.message || e)}</div>`;
    return;
  }
  if (!(j.providers || []).length) {
    unmount();
    host.innerHTML = `<div class="dd-sub">没有可选的服务商——请到下方高级设置里手动填写。</div>`;
    return;
  }
  const store = createStore(initWizardState(j));
  const w = { host, store, focusKey: null };
  const get = () => store.get();
  // pick 对象随 pickId 走
  const pickOf = (s) => s.list.find(p => p.id === s.pickId) || s.list[0];

  const state = (msg, bad) => store.set({ state: { msg: msg || '', bad: !!bad } });

  async function connect(verify) {
    const s = get();
    // 进行中只算一次：回车、连点主按钮、验证还没回来就点「跳过验证」——并发两次的话，两家
    // 的验证耗时不同，后到的会把先到的覆盖
    if (s.busy) return;
    const p = pickOf(s);
    const useKey = !p.no_key;
    const key = useKey ? String(s.key || '').trim() : '';
    if (useKey && !key) { state('请先粘贴密钥', true); if (w.focusKey) w.focusKey(); return; }
    store.set({ busy: true });
    state(useKey
      ? (verify ? '正在连接：验证密钥，并核对你的账号能用哪些模型（最长约半分钟）…' : '正在保存…')
      : '正在连接：检查 SSO 登录态与网页模型桥接…');
    try {
      const r = await fetch('/api/claude/providers/connect', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: p.id, key, verify }),
      });
      const res = await r.json();
      if (!res.ok) {
        state(res.err || '连接失败', true);
        store.set({ skipShown: !!(useKey && verify && res.why === 'unreachable') });
        return;
      }
      const cur = get();
      const list = cur.list.map(x => Object.assign({}, x, { current: x.id === p.id }));
      store.set({ key: '', skipShown: false, list });
      // 跳过验证的那一次不能说成「已连接」：密钥没验证过，界面文案得让人知道
      state(res.verified === false
        ? `已保存到「${res.name}」——这次没有验证（网络不通时跳过了）：网络恢复后新开一个会话试一下`
        : `已连接到「${res.name}」——模型已配好，新开的会话就能用`);
      if (res.warning) showBanner(res.warning, 9000, true);
      if (res.notice) showBanner(res.notice, 9000, true);
      onDone(host);
    } catch (e) {
      state('连接失败：' + (e && e.message ? e.message : e), true);
    } finally {
      store.set({ busy: false });
    }
  }

  const ctl = {
    store,
    pick: (id) => store.set({ pickId: id, skipShown: false, state: { msg: '', bad: false } }),
    setKey: (v) => store.set({ key: v, skipShown: false, state: { msg: '', bad: false } }),
    toggleEye: () => store.set({ showKey: !get().showKey }),
    connect: (verify) => connect(verify),
    setFocusKey: (fn) => { w.focusKey = fn; },
    registerFocus: (fn) => { w.focusKey = fn; },
  };
  unmount();
  host.innerHTML = '';
  host.__aiwRoot = aiwApi.mount(host, store, ctl);
  // 宿主从页面上消失（设置页重渲 / 切分区）时把根卸载掉：根还挂在 detached 节点上会一直活着
  if (typeof MutationObserver === 'function' && host.isConnected === true) {
    const mo = new MutationObserver(() => {
      if (!host.isConnected) {
        try { mo.disconnect(); } catch (_) {}
        unmount();
      }
    });
    mo.observe(document.body, { childList: true, subtree: true });
  }
  return host;
}

// 读表失败 / 空表的提示用（与 core/util.js 的 esc 同口径）
function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
