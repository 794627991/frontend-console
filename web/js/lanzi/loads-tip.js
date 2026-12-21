// lanzi/loads-tip.js — 模型负载悬浮卡
//
// 触发点（用户定调）：顶部 Lanzi 标签 + harness 侧栏「机器人」按钮，任一处
// 悬停都出卡——不开面板也能一眼看到负载。
//
// 数据源：/api/lanzi/status 的 model_loads（后端只在上游是 lanz 时下发）。
// 生命周期：
//   · 悬停 → 建卡 + 拉一次 + 起 20s tick（悬停期间数据不冻住）
//   · 移出 → 收卡 + 停 tick + 作废这一代悬停（迟到的结果不动卡、不改判定）
//   · tab 关闭 → 宿主的 _lzTeardown 调 hide()（指针停在标签上点 ✕ 时
//     Chromium 不补发 mouseout，不主动收会留一张钉在左上角的僵尸卡）
import { esc } from './util.js';
import { guard } from '../core/guard.js';

const TIP_TICK_MS = 20000;

let tipEl = null;
let tick = null;
let loads = null;
let loadsErr = '';
// 上游是否支持负载。初值 true：冷启动时未知，先允许悬停（首拉会立刻纠正）；
// 判过不支持后，悬停不再先画一张空卡，而是先重拉一次、确认支持了再画——
// 上游不刷新页面切回 lanzi 也能恢复出卡。
let supported = true;

// 悬停期间在途的那一趟负载请求：悬停取一张凭据，它名下的请求（首拉 + 每一拍）回来都认这一张；
// 移出与收卡（宿主 teardown 调 hide()）时作废——迟到的结果不动卡、也不改「支持不支持」的判定。
// 判定放在取数的里面、不在调用方：只挡「画」的话，上一次悬停的「不支持」迟到回来会把
// 新一次悬停的卡收掉。
const _hover = guard();

function tipNode() {
  if (tipEl && document.contains(tipEl)) return tipEl;
  tipEl = document.createElement('div');
  tipEl.className = 'hg-loads-tip';
  tipEl.style.display = 'none';
  document.body.appendChild(tipEl);
  return tipEl;
}

function paint(anchor) {
  const el = tipNode();
  if (!loads || !loads.length) {
    el.innerHTML = '<div class="hg-loads-row"><span class="hg-loads-name" ' +
      'style="color:var(--muted)">' +
      (loadsErr ? esc(loadsErr) : '负载加载中…') + '</span></div>';
  } else {
    el.innerHTML = loads.map(m => {
      const pct = (m.pct == null) ? null : m.pct;
      const cls = m.level ? ' px-load--' + m.level : '';
      return '<div class="hg-loads-row"><span class="hg-loads-name">' + esc(m.name) + '</span>' +
        '<span class="hg-loads-bar' + cls + '"><i style="width:' + (pct == null ? 0 : pct) + '%"></i></span>' +
        '<span class="hg-loads-pct' + cls + '">' + (pct == null ? '--' : pct + '%') + '</span></div>';
    }).join('');
  }
  el.style.display = 'block';
  // 定位：优先在锚点下方；下方放不下改上方；都放不下贴顶并允许滚动
  const r = anchor.getBoundingClientRect();
  const tw = el.offsetWidth, th = el.offsetHeight;
  let top = r.bottom + 6;
  if (top + th > window.innerHeight - 8) top = Math.max(8, r.top - th - 6);
  const avail = window.innerHeight - 16;
  if (th > avail) {
    el.style.maxHeight = avail + 'px';
    el.style.overflowY = 'auto';
    top = 8;
  } else {
    el.style.maxHeight = '';
    el.style.overflowY = '';
  }
  el.style.top = Math.round(Math.max(8, Math.min(top, window.innerHeight - th - 8))) + 'px';
  let left = r.left;
  if (left + tw > window.innerWidth - 8) left = Math.max(8, window.innerWidth - tw - 8);
  el.style.left = Math.round(left) + 'px';
}

export function hide() {
  _hover.revoke();
  if (tipEl) tipEl.style.display = 'none';
  stopTick();
}

function stopTick() {
  if (tick) { clearInterval(tick); tick = null; }
}

// 返回：true 这一趟作数且支持（数据已更新，卡可见时已重画）；false 这一趟作数但不支持（已收卡）；
// 其余（请求出错、接口报 ok=false、凭据已过期）什么都不动
async function fetchLoads(anchor, ticket) {
  let j;
  try {
    j = await fetch('/api/lanzi/status').then(r => r.json());
  } catch (_) {
    return supported;
  }
  if (!j || !j.ok || !_hover.live(ticket)) return supported;
  loads = (j.model_loads && j.model_loads.length) ? j.model_loads : null;
  loadsErr = j.model_loads_err || '';
  supported = j.model_loads_supported !== false;
  if (!supported) {
    loadsErr = '';
    hide();
    return false;
  }
  if (anchor && tipEl && tipEl.style.display !== 'none') paint(anchor);
  return true;
}

function startTick(anchor, ticket) {
  stopTick();
  tick = setInterval(() => {
    if (!tipEl || tipEl.style.display === 'none') { stopTick(); return; }
    fetchLoads(anchor, ticket);
  }, TIP_TICK_MS);
}

// 两个悬停锚点：顶部 Lanzi 标签 + harness 侧栏「机器人」按钮
function hoverAnchor(target) {
  if (!target || !target.closest) return null;
  return target.closest('.tab[data-port-id="lanzi:main"]')
    || target.closest('[data-hg-login-toggle]');
}

// 委托挂在 document：标签与侧栏按钮都可能晚于本模块创建，委托天然跟随
// DOM，tab 关闭重开也不会重复挂监听。
export function bindHover() {
  document.addEventListener('mouseover', ev => {
    const anchor = hoverAnchor(ev.target);
    if (!anchor) return;
    if (anchor.contains(ev.relatedTarget)) return;   // 子元素间移动不算重入
    // 这一代悬停的凭据：它名下的请求回来都认它。取号（claim）不行——每次取数都换代，
    // 悬停自己那一张当场就过期了
    const mine = _hover.stamp();
    // 之前判过「不支持」也照拉一次：上游切回 lanzi 后不刷新页面也能恢复出卡。
    // 此时先不画，等这次结果回来确认支持了再画，免得每次悬停闪一张空卡。
    if (!supported) {
      fetchLoads(anchor, mine).then(ok => {
        if (ok !== true || !_hover.live(mine)) return;
        paint(anchor);
        startTick(anchor, mine);
      });
      return;
    }
    paint(anchor);
    startTick(anchor, mine);
    fetchLoads(anchor, mine);     // 拉到不支持由它自己收卡；迟到的什么都不动
  });
  document.addEventListener('mouseout', ev => {
    const anchor = hoverAnchor(ev.target);
    if (!anchor) return;
    if (anchor.contains(ev.relatedTarget)) return;
    loadsErr = '';
    hide();                       // 收卡，顺带作废在途的那一趟
  });
}
