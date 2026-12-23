// ============================================================
// 代理用量统计的控制器（前端）：档位切换、请求凭据、视图数据落仓库。
//  - 后端 src/proxy_usage.py（GET /api/usage/summary?range=hour|7d|30d）
//  - 渲染在 proxy-panel.jsx 的用量段（订阅 uStore）；纯逻辑在 proxy-pure.js
// 挂载接口：
//  - pxUsageInit()        面板构建时调一次：拉一次数据（档位保持上次的选择）
//  - pxUsageLoad()        重拉当前档位
//  - pxUsageSetRange(r)   切档位并拉数据（组件按钮用）
// ============================================================
import { guard } from '../core/guard.js';
import { createStore } from '../core/store.js';
import { usageView } from './proxy-pure.js';

let _uInited = false;
let uRange = 'hour';
// 哪一次用量请求还作数：连点档位时先发的后到，不许拿旧档的数据配新档的标题
const _uReq = guard();
// 视图仓库：range 当前档位；view 最近一次成功的数据（usageView 的结果）；error 最近一次失败文案
const uStore = createStore({ range: 'hour', view: null, error: '' });

async function loadUsage() {
  if (!_uInited) return;
  const my = _uReq.claim();
  try {
    const r = await fetch('/api/usage/summary?range=' + uRange);
    const j = await r.json();
    if (!_uReq.live(my)) return;
    if (j.ok) uStore.set({ view: usageView(j, uRange), error: '' });
  } catch (e) {
    if (!_uReq.live(my)) return;
    uStore.set({ error: '加载失败: ' + String(e) });
  }
}

// ---- 挂载接口 ----
const pxUsageInit = function () {
  _uInited = true;
  loadUsage();
};
const pxUsageLoad = function () { loadUsage(); };
function pxUsageSetRange(range) {
  uRange = range;
  uStore.set({ range });
  loadUsage();
}

export { pxUsageInit, pxUsageLoad, pxUsageSetRange, uStore };
