// electron/internal/tray-extra.js — 托盘菜单的内部功能扩展（内部版专用）
//
// electron/main.js 在本文件存在时加载它（内部版与调试版的打包清单带 internal/ 目录；
// 对外发布版本的 electron-builder.public.json 不带——那边连这份源码都不进包），只认
// 下面三个函数，不认识任何具体的内部功能：
//   jobs({ cache, endpointUrl, fetchJson, refresh, now }) → [Promise]
//       右键前要拉的缓存任务。数据自己存进 cache（键名自取），刷新节流也自己做；
//       单个任务自己 catch，别让 Promise.all 整体拒绝。
//   tooltip(cache) → string | null
//       托盘悬浮提示的追加段（null = 不追加）。
//   menu({ cache, endpointUrl, post }) → MenuItem[]
//       追加在 Proxy 段之后的菜单项；post(url, body, timeoutMs) 是 fire-and-forget 的
//       POST，完成后主进程会刷新缓存，下次右键见新态。
//
// 数据面在 worker（headless 恒 offload），经主后端 307 中继，fetch 自动跟随。
const KEY = 'lanzi';                    // cache 里的键（TS 键 = KEY + 'Ts'）
const REFRESH_MS = 2000;                // 状态缓存有效期，同 Proxy 段

function fnum(n) {
  // 与 src/lanzi/api.py fnum 同口径（W/k 缩写），勿改格式
  n = Number(n) || 0;
  if (n >= 1e8) return String(Math.round(n));
  if (n >= 1e4) return (n / 1e4).toFixed(1) + 'W';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return Number.isInteger(n) ? String(n) : String(n);
}

function quotaRow(L) {
  const ov = L.quota_overview, u = L.quota_user;
  if (!ov) return '额度: ' + (u ? ('已登录 ' + u) : '未登录/暂无数据');
  return '今日 外 ' + fnum(ov.externalDailyUsed || 0) + '/' +
         fnum(ov.externalDailyLimit || 0) + '  内 ' +
         fnum(ov.internalDailyUsed || 0) + '/' + fnum(ov.internalDailyLimit || 0);
}

function jobs({ cache, endpointUrl, fetchJson, refresh, now }) {
  if (!(refresh || !cache[KEY] || now - cache[KEY + 'Ts'] > REFRESH_MS)) return [];
  return [fetchJson(endpointUrl + '/api/lanzi/status', 1500)
    .then((d) => { cache[KEY] = d || {}; cache[KEY + 'Ts'] = now; })
    .catch(() => { cache[KEY] = cache[KEY] || {}; })];
}

function tooltip(cache) {
  const L = cache[KEY] || {};
  return L.quota_overview ? quotaRow(L) : null;
}

function menu({ cache, endpointUrl, post }) {
  // 未登录/无数据整段隐藏（用户定调：不打扰用不到此功能的用户）
  const L = cache[KEY] || {};
  if (!(L.quota_overview || L.quota_user)) return [];
  return [{ type: 'separator' },
    { label: 'Lanzi', enabled: false },
    { label: quotaRow(L), enabled: false },
    { label: '额度立即刷新',
      click: () => post(endpointUrl + '/api/lanzi/refresh', {}, 3000) }];
}

module.exports = { jobs, tooltip, menu };
