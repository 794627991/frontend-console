// ============================================================
// 全局状态
// ============================================================
import { ICO16 } from './icons.js';
const $ = id => document.getElementById(id);
const banner = $('banner');
const portList = $('portList');
const tabs = $('tabs');
const termArea = $('termArea');

// a275 批1c（ZCode #33 DOM 泄漏防线）：页面不可见时全局禁 CSS 动画——
// Chromium 隐藏期不出帧，CSSTransition 无法结算，被虚拟列表/折叠收起的
// 元素被 DocumentTimeline 强引用拖住整棵子树无法 GC（ZCode 实测隐藏期
// 23.5 万节点不回收）。hidden 时加 <html data-document-hidden>，
// CSS 侧全局 transition:none/animation:none
document.addEventListener('visibilitychange', () => {
  document.documentElement.toggleAttribute('data-document-hidden', document.hidden);
});
document.documentElement.toggleAttribute('data-document-hidden', document.hidden);

let connections = {};   // port_id -> conn（含 term/fit/search/xtermWrap/sse 等）
let activePortId = null;

let aiSse = null;

// banner 已改右下角悬浮冒泡，不占布局空间，无需再重 fit 终端。
// （保留函数引用兼容旧调用点。）
function refitAllTerms() {}

// ============================================================
// 通知栈（v1.1.2）：右下角向上堆叠的多条冒泡，支持并发长任务各自一条。
// 旧 showBanner(msg,ms,isErr) 是单例 DOM，多个并发操作互相覆盖——多个 SSH
// 同时快捷打开时只剩最后一条。任务型 API：
//   const nid = notifyTask({icon, title, detail})      → 进行中（转圈）
//   notifyTaskDone(nid, {ok, title, detail, ms})       → ✓/✗ 后自动消失
//   notifyPop(msg, ms, isErr)                          → 普通一次性冒泡（等价旧 showBanner）
// 样式见 style.css .notify-* 区块；栈容器 #notifyStack 动态创建不占布局。
// ============================================================
function _notifyStack() {
  let el = document.getElementById('notifyStack');
  if (!el) {
    el = document.createElement('div');
    el.id = 'notifyStack';
    document.body.appendChild(el);
  }
  return el;
}
// claude 用自绘星形图标（.claude-ico 内联 SVG，与顶栏按钮/tab 同款），不用 emoji——
// emoji 在不同系统字体下渲染不一致（Win10 是黑白轮廓），自绘 SVG 才能保品牌色 D97757。
const _NOTIFY_ICON = { ssh: ICO16.link, serial: ICO16.plug, telnet: ICO16.monitor, shell: ICO16.terminal, file: ICO16.file, diff: ICO16.compare, hex: ICO16.hex, log: ICO16.log, generic: ICO16.gear };

function _notifyBuild(o) {
  const d = document.createElement('div');
  d.className = 'notify' + (o.isErr ? ' err' : '');
  const icon = o.icon || _NOTIFY_ICON[o.type] || _NOTIFY_ICON.generic;
  d.innerHTML = `
    <span class="n-ico">${icon}</span>
    <div class="n-body">
      <div class="n-title">${esc(o.title || '')}</div>
      ${o.detail ? `<div class="n-detail">${esc(o.detail)}</div>` : ''}
    </div>
    <span class="n-state"></span>
    <span class="n-close" title="关闭">✕</span>
  `;
  return d;
}
function _notifyMount(d, ms) {
  const stack = _notifyStack();
  // 栈封顶 6 条：超出丢最旧（FIFO）——连环点 20 个快捷打开时不能让转圈
  // 通知盖满半屏（铁律①流畅/可用性）。被丢的条若是常驻任务(无 timer)，
  // 后续 notifyTaskDone 会静默 no-op（DOM 已 remove，_closed 检查兜住）
  // a231 审计 P0：原 while 靠 _notifyDismiss 的 200ms 异步 remove 减计数——
  // 同步循环里定时器不派发、live HTMLCollection 长度不变 → 无限循环整页冻结
  // （第 5 条并发通知必触发）。同步摘除；DOM 首位才是最旧（column-reverse
  // 只反转视觉不反转 DOM 序——旧注释判错，原代码丢的是最新通知）
  // a610：强制摘除（栈满 FIFO）必须走完整收口——原来直接 remove()，
  // 被挤掉的常驻任务/倒计时通知不会经过 _notifyDismiss：它的 interval 会
  // 一直跑到 120s 到点，还会对被挤掉的任务再发一次取消请求（审计实测：
  // 并发 5 条倒计时通知 → 5 个 interval 存活、第 0 条 1.5s 后仍触发）。
  while (stack.children.length >= 4) {
    const victim = stack.children[0];
    if (victim._stopCountdown) {
      try { victim._stopCountdown(); } catch (_) {}
      victim._stopCountdown = null;
    }
    if (victim._timer) { clearTimeout(victim._timer); victim._timer = null; }
    victim._closed = true;
    victim.remove();
  }
  stack.appendChild(d);
  // 入场动画（CSS .notify 定义）后自动消失（ms=0 常驻，由任务完成时关闭）
  if (ms) {
    d._timer = setTimeout(() => _notifyDismiss(d), ms);
  }
  return d;
}
function _notifyDismiss(d) {
  if (d._timer) { clearTimeout(d._timer); d._timer = null; }
  if (d._stopCountdown) { try { d._stopCountdown(); } catch (_) {} d._stopCountdown = null; }
  if (d._closed) return;
  d._closed = true;
  d.classList.add('out');
  setTimeout(() => d.remove(), 200);   // 等 slide-out 动画
}

// 任务型：发起（进行中，转圈）→ 返回 nid
// opts.countdown（秒）：显示倒计时「12.3s / 120s」，到点自动判超时；
// opts.onCancel：用户点「取消」时回调（调用方负责 abort 请求）。
function notifyTask({type, icon, title, detail, countdown, onCancel}) {
  const d = _notifyBuild({icon, type, title, detail});
  d.querySelector('.n-state').innerHTML = '<span class="n-spin"></span>';
  d.querySelector('.n-close').onclick = () => _notifyDismiss(d);
  d.onclick = (e) => { if (!e.target.closest('.n-close')) _notifyDismiss(d); };   // a233 P2: 点体即关（a226 漏任务型）
  _notifyMount(d, 0);   // 常驻直到 done
  if (countdown > 0) {
    // 倒计时：让用户知道还要等多久，而不是无限转圈。带「取消」按钮。
    let det = d.querySelector('.n-detail');
    if (!det) {                       // detail 为空时 _notifyBuild 不渲染该节点
      det = document.createElement('div');
      det.className = 'n-detail';
      d.querySelector('.n-body').appendChild(det);
    }
    const cd = document.createElement('span');
    cd.className = 'n-countdown';
    det.appendChild(cd);
    const btn = document.createElement('button');
    btn.className = 'n-cancel';
    btn.textContent = '取消';
    det.appendChild(btn);
    d._cancelled = false;
    btn.onclick = (ev) => {
      ev.stopPropagation();
      d._cancelled = true;
      stopCd();
      if (typeof onCancel === 'function') { try { onCancel(); } catch (_) {} }
      notifyTaskDone(d, {ok: false, title: '已取消：' + (title || ''), detail: '用户取消', ms: 2500});
    };
    const t0 = Date.now();
    const total = countdown;
    const paint = () => {
      const left = Math.max(0, total - (Date.now() - t0) / 1000);
      cd.textContent = ' · ' + Math.ceil(left) + 's / ' + total + 's';
      if (left <= 0) {
        stopCd();
        if (!d._cancelled) {
          if (typeof onCancel === 'function') { try { onCancel(); } catch (_) {} }
          notifyTaskDone(d, {ok: false, title: '连接超时：' + (title || ''),
                             detail: '超过 ' + total + ' 秒未完成，已中止', ms: 6000});
        }
      }
    };
    let iv = null;
    const stopCd = () => { if (iv) { clearInterval(iv); iv = null; } };
    d._stopCountdown = stopCd;
    paint();
    iv = setInterval(paint, 200);
  }
  return d;
}
// 任务型：结束（ok=true ✓ 绿 / false ✗ 红），改状态后自动消失
function notifyTaskDone(nid, {ok, title, detail, ms=5000}) {
  const d = nid;
  if (!d || d._closed) return;
  if (d._stopCountdown) { try { d._stopCountdown(); } catch (_) {} d._stopCountdown = null; }
  if (title) d.querySelector('.n-title').textContent = title;
  if (detail !== undefined) {
    const det = d.querySelector('.n-detail');
    if (detail) { if (!det) { const nd = document.createElement('div'); nd.className = 'n-detail'; nd.textContent = detail; d.querySelector('.n-body').appendChild(nd); } else det.textContent = detail; }
    else if (det) det.remove();
  }
  const st = d.querySelector('.n-state');
  st.innerHTML = ok ? '✓' : '✗';
  d.classList.toggle('err', !ok);
  d._timer = setTimeout(() => _notifyDismiss(d), ok ? Math.min(ms, 4000) : ms);
}

// 一次性冒泡（旧 showBanner 等价，但走堆叠栈不覆盖其他通知）
function notifyPop(msg, ms=4000, isErr=false, type) {
  // v3.2.20（用户实锤同文案提示连刷 7~8 条）：同文去重——栈内在场的相同
  // 文案+相同级别不再重复弹，仅重置其驻留计时（重要信息不被刷屏淹没）
  try {
    const dup = [..._notifyStack().children].find(n =>
      !n._closed && n.classList.contains('err') === !!isErr &&
      (n.querySelector('.n-title') || {}).textContent === String(msg));
    if (dup) {
      if (dup._timer) clearTimeout(dup._timer);
      dup._timer = setTimeout(() => _notifyDismiss(dup), ms || 4000);
      return dup;
    }
  } catch(_) {}
  const d = _notifyBuild({title: msg, isErr, type});
  d.querySelector('.n-state').innerHTML = isErr ? '✗' : '✓';
  d.querySelector('.n-close').onclick = () => _notifyDismiss(d);
  // a226（用户实锤「ⓘ 连点卡死、通知不消失、点哪都没反应」）：通知体
  // 点击即关——12s 常驻通知墙曾盖住右下功能区且只有小 ✕ 可点，误以为
  // 工具死锁；现在点通知任意处即消失
  d.onclick = (e) => { if (!e.target.closest('.n-close')) _notifyDismiss(d); };
  _notifyMount(d, ms || 4000);
  return d;
}

// 旧 API 兼容层：全部转发到通知栈（153 个既有调用点不动）
function showBanner(msg, ms=4000, isErr=false) {
  notifyPop(msg, ms, isErr);
}

// ---- 工具面板渐隐滚动条（用户需求：常显小丑→悬浮工作区渐显）------------
// 通用自绘：原生滚动条视觉已由 CSS 隐藏（Fluent 绘制层宽度不可控+伪元素
// 不吃 transition,渐隐只能自绘 DOM 才能做）。面板需 position:relative
// （CSS 已给六容器配好）。内容不溢出自动隐藏；拖拽锁 sb-drag 防拖出面板
// 时条闪没；400ms 周期兜底（列表增删不触发 scroll 事件）。返回清理函数
const _HG_FADE_SB_VER = 14;  // 挂载实例版本：行为变更时递增——旧实例自动拆重建
                             // v7：补横向条（用户实锤「文件树横向滚动条没有」）
                             // v8：修鼠标上条抽搐（宿主/条互相触发 enter/leave 死循环）
                             // v9：修 v8 引入的「渐隐消失」——lastPt 陈旧坐标致条永不隐藏
                             // v10：纵向条按宿主右缘定位（原来贴锚点右缘，窄宿主时飞走）
                             // v11：向上弹的宿主（@ 提及下拉 bottom:100%+4px）纵坐标
                             //   允许为负+条层级跟宿主走。a610~a614 只管了横向，
                             //   纵向 Math.max(0,…) 钳位把整个在锚点上方的宿主的
                             //   条钉死在锚点顶部往下延伸（用户实锤截图：条悬在
                             //   输入卡右缘、跟下拉隔了个卡头）。且条 z-index:5 <
                             //   下拉 z-index:35（不透明背景），位置修对也会被盖没
                             //   ——两处必须同改才见效果
                             // v12：条的水平定位也放开下限（v11 放的是纵坐标）。
                             //   宿主比锚点**宽**时（.hg-pop.mcp/.skill 窄窗口下
                             //   560px，锚点 .hg-card-wrap 只有一百多像素），
                             //   ar.right - er.right 与 er.left - ar.left 为负，
                             //   原来 Math.max(0,…) 钳成 0 → 条贴在锚点边缘、
                             //   落在弹层旁边的空白里（用户实锤「技能和MCP在变窄
                             //   显示的情况下滚动条显示异常」）
                             // v13：锚点自己也是滚动容器时，把它的滚动量补回去，锚点
                             //   一滚就重绘。条是锚点（宿主的父元素）的后代，「挂非
                             //   滚动的父级锚点」这个前提并不总成立——工具卡的输出框
                             //   挂在展开的卡体里，卡体限高 42vh、自己能滚；滚轮在
                             //   输出框上滚到底再往上回，卡体停在一个没回顶的位置，
                             //   条随卡体内容上移、而 paint 按视口差值算的位置没补
                             //   这一段，每重绘一次就把条钉在高出「卡体滚动距离」的地方
                             //   （用户实锤截图：Bash 输出框的滑块跑到了卡头那一行）
                             // v14：清理函数真的有人调了。它一直由 _hgFadeSb 返回、却没人
                             //   接：宿主断连时全局循环只摘条本体，挂在锚点上的 scroll
                             //   监听（v13 加的）与宿主自己的监听都不摘——卡体复用、内容
                             //   反复重渲时同一个锚点上的死监听越积越多。现在出册与
                             //   版本重建两条路都调它（2026-12-07 审计）
function _hgFadeSb(el) {
  if (el && el._hgFadeSb && el._hgFadeSb.ver !== _HG_FADE_SB_VER) {
    // 旧版本实例在位（页面 JS 缓存半新半旧的第三层：函数实例本身——服务端
    // 文件再新,页面内存里跑的还是旧函数,旧实例占位新挂载永不重入,用户实锤
    // 「修了效果一样」）。拆旧建新,行为变更递增版本号即生效
    if (el._hgFadeSb.dispose) {
      try { el._hgFadeSb.dispose(); } catch (_) { delete el._hgFadeSb; }
    } else {
      // v14 之前的实例没有清理函数：照它自己那个版本的办法拆
      clearInterval(el._hgFadeSb.timer);
      if (el._hgFadeSb.sb) el._hgFadeSb.sb.remove();
      if (el._hgFadeSb.sbh) el._hgFadeSb.sbh.remove();
      delete el._hgFadeSb;
    }
  }
  if (!el || el._hgFadeSb) return () => {};
  el.classList.add('hg-fade-sb-host');   // v5：CSS 通配标记（隐藏原生条）
  // v4 结构修正（用户实锤「条随内容滚出去/消失」）：absolute 子元素放在
  // 滚动容器**内部**会随内容一起被滚走（CSS 经典坑；终端条无此问题是挂
  // 在不滚的 .xterm-wrap 上）。改为挂「非滚动的父级锚点」，按宿主 rect
  // 动态定位——锚点不滚,条稳定悬浮。显隐改 JS mouseenter/leave 挂
  // sb-drag 类（借既有显形规则,不依赖新 CSS 到达）
  const anchor = el.parentElement || el;
  if (anchor === el) return () => {};   // 无父级（不该发生）放弃托管
  if (getComputedStyle(anchor).position === 'static') anchor.style.position = 'relative';
  el._hgFadeSb = { ver: _HG_FADE_SB_VER };
  const sb = document.createElement('div');
  sb.className = 'hg-fade-sb';
  const th = document.createElement('div');
  th.className = 'hg-fade-sb-th';
  sb.appendChild(th);
  anchor.appendChild(sb);
  // v7 横向条：同一锚点上的第二条（class 换 hg-fade-sbh，CSS 走横排）
  const sbh = document.createElement('div');
  sbh.className = 'hg-fade-sb hg-fade-sbh';
  const thh = document.createElement('div');
  thh.className = 'hg-fade-sb-th';
  sbh.appendChild(thh);
  anchor.appendChild(sbh);
  // v11：条层级跟宿主走。CSS 基础 z-index:5 只够压过普通容器内容；宿主
  // 自己带数值 z-index 且背景不透明时（@ 提及下拉 z-index:35），条会被
  // 盖在下面——位置再对也隐形。取宿主 computed z-index，数值则两条各+1
  // 压过宿主；auto（绝大多数容器）不动，维持 CSS 的 5
  try {
    const hz = parseInt(getComputedStyle(el).zIndex, 10);
    if (!isNaN(hz)) { sb.style.zIndex = hz + 1; sbh.style.zIndex = hz + 1; }
  } catch (_) {}
  // 自愈：宿主 innerHTML 整体重写不影响（条在锚点上不在宿主里），锚点
  // innerHTML 重写时重插
  const ensureInDom = () => {
    if (sb.parentNode !== anchor) anchor.appendChild(sb);
    if (sbh.parentNode !== anchor) anchor.appendChild(sbh);
  };
  let dragging = false;   // 拖拽期间宿主 mouseleave 不收条
  let draggingH = false;
  const paint = () => {
    if (!el.isConnected || !anchor.isConnected) return;
    ensureInDom();
    const er = el.getBoundingClientRect(), ar = anchor.getBoundingClientRect();
    // 锚点自己也是滚动容器时（见文件上方 v13）：条是它的后代，随它的内容一起滚；
    // 下面按视口差值算出来的位置要再补回它自己的滚动量，才是贴着宿主的位置
    const asy = anchor.scrollTop, asx = anchor.scrollLeft;
    // ---- 纵向 ----
    const sh = el.scrollHeight, ch = el.clientHeight;
    if (sh <= ch + 4) { sb.style.display = 'none'; }
    else {
      sb.style.display = '';
      // 条相对锚点定位：宿主可视区映射（每拍校准,布局变化自适应）。
      // v11：不钳 0——宿主可能整个在锚点上方（@ 提及下拉 bottom:100%+4px
      // 向上弹，er.top - ar.top ≈ -260），钳了条就钉死在锚点顶部往下延伸，
      // 跟下拉隔几百 px（用户实锤）。锚点无 overflow 裁剪（.hg-input-card
      // 只有 border-radius），负坐标照常渲染在锚点外，正对下拉
      const top = er.top - ar.top + asy + 4;
      const trackH = Math.max(40, er.height - 8);
      sb.style.top = top + 'px';
      sb.style.bottom = 'auto';
      sb.style.height = trackH + 'px';
      // a614（用户实锤「这个滚动条位置了」）：纵向条也必须按**宿主**右缘
      // 定位。原来只靠 CSS right:2px = 贴锚点右缘——宿主比锚点窄时条就飞
      // 到锚点边上。典型：@ 提及下拉（.hg-mention-drop，300px）挂在整张
      // 输入卡宽的 .hg-input-stack 里，条跑到了输入卡最右侧，跟下拉隔了
      // 几百 px。横向条一直是显式按 er 算的，纵向此前漏了。
      // 2026-12-04（用户实锤「技能和MCP在变窄显示的情况下滚动条显示异常」）：
      // 宿主比锚点**宽**时（.hg-pop.mcp 窄窗口下宽 560 > card-wrap 的一百多
      // 像素），ar.right - er.right 为负，原来 Math.max(0, …) 把它钳成 0 →
      // 条贴锚点右缘，落在弹层右侧的空白里，看上去像飘在弹层中间。下限按
      // 宿主自身宽度给（算出的负值绝不会超过它），负值方向照常生效。
      // v13：末尾减去锚点自己的水平滚动量，道理同上（条随锚点内容走）
      sb.style.right = (Math.max(-er.width, ar.right - er.right + 2) - asx) + 'px';
      sb.style.left = 'auto';
      const thH = Math.max(32, Math.round(ch / sh * trackH));
      const maxTop = trackH - thH;
      th.style.height = thH + 'px';
      th.style.top = (maxTop > 0 ? el.scrollTop / (sh - ch) * maxTop : 0) + 'px';
    }
    // ---- 横向 ----
    const sw = el.scrollWidth, cw = el.clientWidth;
    if (sw <= cw + 4) { sbh.style.display = 'none'; return; }
    sbh.style.display = '';
    // 2026-12-04：同一处钳位问题（宿主比锚点宽时 er.left - ar.left 为负，
    // 原来被钳成 0 → 横向条贴在锚点左缘、落在弹层左边界外的空白里）。v13：加上锚点
    // 自己的水平滚动量（同上）
    const left = Math.max(-er.width, er.left - ar.left + asx + 2);
    // 有纵向条时右缘让开它，两条不打架
    const trackW = Math.max(40, er.width - 4 - (sb.style.display === 'none' ? 0 : 8));
    sbh.style.left = left + 'px';
    sbh.style.right = 'auto';
    sbh.style.width = trackW + 'px';
    // 贴宿主自身底缘（不是锚点底缘——树宿主上方还有工具条，锚点更高）
    sbh.style.top = Math.max(0, er.bottom - ar.top - 10) + 'px';
    sbh.style.bottom = 'auto';
    const thW = Math.max(32, Math.round(cw / sw * trackW));
    const maxLeft = trackW - thW;
    thh.style.width = thW + 'px';
    thh.style.left = (maxLeft > 0 ? el.scrollLeft / (sw - cw) * maxLeft : 0) + 'px';
  };
  sb.addEventListener('mousedown', (e) => {
    e.preventDefault();
    const trackH = sb.clientHeight, thH = th.offsetHeight;
    const maxTop = trackH - thH;
    if (e.target === th) {
      dragging = true;
      sb.classList.add('sb-drag');
      const startY = e.clientY, startScroll = el.scrollTop;
      const move = (ev) => {
        if (maxTop <= 0) return;
        el.scrollTop = startScroll +
          (ev.clientY - startY) / maxTop * (el.scrollHeight - el.clientHeight);
      };
      const up = () => {
        dragging = false;
        if (!hovering) sb.classList.remove('sb-drag');
        removeEventListener('mousemove', move);
        removeEventListener('mouseup', up);
      };
      addEventListener('mousemove', move);
      addEventListener('mouseup', up);
    } else {
      const y = e.clientY - sb.getBoundingClientRect().top;
      const cur = parseFloat(th.style.top) || 0;
      el.scrollTop += (y < cur ? -1 : 1) * el.clientHeight * 0.9;
    }
  });
  sbh.addEventListener('mousedown', (e) => {
    e.preventDefault();
    const trackW = sbh.clientWidth, thW = thh.offsetWidth;
    const maxLeft = trackW - thW;
    if (e.target === thh) {
      draggingH = true;
      sbh.classList.add('sb-drag');
      const startX = e.clientX, startScroll = el.scrollLeft;
      const move = (ev) => {
        if (maxLeft <= 0) return;
        el.scrollLeft = startScroll +
          (ev.clientX - startX) / maxLeft * (el.scrollWidth - el.clientWidth);
      };
      const up = () => {
        draggingH = false;
        if (!hovering) sbh.classList.remove('sb-drag');
        removeEventListener('mousemove', move);
        removeEventListener('mouseup', up);
      };
      addEventListener('mousemove', move);
      addEventListener('mouseup', up);
    } else {
      const x = e.clientX - sbh.getBoundingClientRect().left;
      const cur = parseFloat(thh.style.left) || 0;
      el.scrollLeft += (x < cur ? -1 : 1) * el.clientWidth * 0.9;
    }
  });
  // v8 抽搐修复（用户实锤「鼠标放上去抽搐、时隐时现、拉不动」）：
  // 只看宿主的 mouseenter/leave 是死循环——条**覆盖在宿主上方**（挂在
  // 锚点里、z-index:5），鼠标移到条上 → 宿主触发 mouseleave → 摘 sb-drag
  // → 条变 pointer-events:none → 鼠标穿透回宿主 → mouseenter → 条再出来
  // → 再 mouseleave…… 一帧一循环。
  // 正解：进条/出条也要算「还在悬停区」。条是宿主的兄弟位（同在锚点上），
  // 用条的 mouseenter/leave 续命；另外用 mousemove 兜底（鼠标直接从宿主
  // 划到条上时，宿主的 leave 先到，条自己的 enter 可能因 pointer-events
  // 已关而收不到）。
  let hovering = false;
  let hideTimer = 0;
  // v9（用户实锤「渐隐效果又没了」）：v8 用 lastPt（最后一次 mousemove 坐标）
  // 做几何复查是错的——mousemove 只挂在宿主/条上，鼠标一旦移出就再没有新
  // 坐标，lastPt 永远停在离开前那个「在宿主内」的位置，定时器到点恒判
  // isOverAny()=true，条永不隐藏（实测 12 容器里 6 个 hovered:false 却
  // sbDrag:true）。改用浏览器自己维护的 :hover 真值：它随真实指针位置变，
  // 鼠标移出窗口/Alt+Tab 也会清，且不依赖任何事件记录。
  // 注意条在非 drag 态是 pointer-events:none（不参与命中测试→:hover 恒假），
  // 但那时条本就该藏，无碍；drag 态条 pointer-events:auto，:hover 可判。
  const _hov = (n) => !!(n && n.matches && n.matches(':hover'));
  const isOverAny = () => _hov(el) || _hov(sb) || _hov(sbh);
  const show = () => {
    hovering = true;
    if (hideTimer) { clearTimeout(hideTimer); hideTimer = 0; }
    sb.classList.add('sb-drag'); sbh.classList.add('sb-drag');
    paint();
  };
  const hideSoon = () => {
    hovering = false;
    if (dragging || draggingH) return;      // 拖拽中绝不收条
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      hideTimer = 0;
      // 关键复查：真实指针仍在宿主/条上就继续亮着（enter/leave 漏发兜底）
      if (dragging || draggingH || hovering || isOverAny()) return;
      sb.classList.remove('sb-drag'); sbh.classList.remove('sb-drag');
    }, 260);
  };
  el.addEventListener('mouseenter', show);
  el.addEventListener('mouseleave', hideSoon);
  sb.addEventListener('mouseenter', show);
  sb.addEventListener('mouseleave', hideSoon);
  sbh.addEventListener('mouseenter', show);
  sbh.addEventListener('mouseleave', hideSoon);
  el.addEventListener('scroll', paint, { passive: true });
  // v13：锚点自己滚动（卡体被滚走）时宿主跟着动，条要立刻跟上——不等 600ms 的全局
  // 循环；锚点不可滚动时这个事件永远不会来，没有开销
  anchor.addEventListener('scroll', paint, { passive: true });
  // wheel 处理需要从「条」反查宿主（条在锚点上、不在宿主里），挂个反向指针
  sb._hgFadeCtrl = { host: el };
  sbh._hgFadeCtrl = { host: el };
  // v6 性能事故复盘（trace 实锤 44500 次 paint/145s）：每容器独立 400ms
  // interval 废除——改由全局单 600ms 循环统一刷（托管 IIFE）+scroll 即时
  paint();
  const dispose = () => {
    if (hideTimer) clearTimeout(hideTimer);
    el.removeEventListener('scroll', paint);
    el.removeEventListener('mouseenter', show);
    el.removeEventListener('mouseleave', hideSoon);
    anchor.removeEventListener('scroll', paint);
    sb.remove(); sbh.remove(); delete el._hgFadeSb;
  };
  // dispose 也挂在实例上：全局托管出册、版本重建时要调它（那两处拿不到这里的返回值）
  Object.assign(el._hgFadeSb, { sb, sbh, paint, anchor, dispose });   // ver 已在开头写入
  return dispose;
}

// ---- 渐隐滚动条全局托管（用户拍板全站统一）--------------------------------
// 性能事故复盘（用户 trace 铁证：145s 窗 Layout 100.9s/1 万次,scanAll 单次
// 18.5s×5 + paint 44500 次——主动扫描三宗罪：全 DOM getComputedStyle、每
// 容器独立 interval、observer 增量逐节点样式读）→ 惰性事件驱动。
// v7 补启动粗条闪变（用户截图实锤：启动时原生粗条可见,悬浮才换细条——
// 惰性挂载的固有窗口期）：scroll/capture 委托零成本发现溢出容器——任何
// 容器「滚动或内容增删引发 scroll 信号」即被捕获挂条,启动即接管,粗条
// 窗口只在「从未滚动且鼠标未到」的面板残留（此时它也无从被看见,无感）。
// pointerover 保留兜底（纯 hover 未滚场景）。
(function () {
  const EXCLUDE = '.xterm-viewport, .hg-fade-sb, .hg-fade-sb-th, .hg-term-sb';
  const _hosts = new Set();
  const tryMount = (n) => {
    // v9：这里原先 `|| n._hgFadeSb` 直接 return，把 _hgFadeSb() 内部的版本
    // 拆重建逻辑彻底挡死——已挂载容器永远停在旧 ver（实测页面里全是 ver:8，
    // 改了代码毫无效果）。改为只放过「已是最新 ver」的，旧 ver 放进去重建。
    if (!n || n.nodeType !== 1) return false;
    if (n._hgFadeSb && n._hgFadeSb.ver === _HG_FADE_SB_VER) return false;
    if (n.matches && n.matches(EXCLUDE)) return false;
    let cs;
    try { cs = getComputedStyle(n); } catch (_) { return false; }
    // v7：横向也要接管——早前只认 overflowY，overflow-x:auto 的容器
    // （文件树 .tree-roots / 搜索列表 .ts-results）永远挂不上，横向条
    // 自然没有
    const oy = cs.overflowY, ox = cs.overflowX;
    const okY = (oy === 'auto' || oy === 'scroll');
    const okX = (ox === 'auto' || ox === 'scroll');
    if (!okY && !okX) return false;
    _hgFadeSb(n);
    if (n._hgFadeSb) { _hosts.add(n); return true; }
    return false;
  };
  // 滚动捕获委托：滚动事件沿捕获相位从 document 顶下来,第一个命中目标
  // 即溢出容器本身——零遍历成本,启动后任何滚动信号都即时接管
  document.addEventListener('scroll', (e) => {
    tryMount(e.target);
  }, { capture: true, passive: true });
  // 静态区填充捕获（启动粗条窗口的第二路径）：目录文件/最近列表是启动期
  // innerHTML 填充——只涨 scrollHeight 不发 scroll 事件。轻量 observer 只盯
  // 侧栏子树（低频区,终端热区不observe）;查询范围=侧栏内（O(数百)）——
  // 对抗审修正:曾误写 document.querySelectorAll 全局扫（O(全文档)×每秒）
  const _bootMo = new MutationObserver(() => {
    const side = document.querySelector('.sidebar');
    if (!side) return;
    side.querySelectorAll('.tftp-list, .tftp-transfers, .tftp-files, .recent-list, .port-list, .tree-roots')
      .forEach(tryMount);
  });
  const _bootArm = () => {
    const side = document.querySelector('.sidebar');
    if (side) _bootMo.observe(side, { childList: true, subtree: true });
    else setTimeout(_bootArm, 500);
  };
  _bootArm();
  // hover 兜底（未滚动纯悬浮场景）
  document.addEventListener('pointerover', (e) => {
    let n = e.target;
    while (n && n !== document.body && n.nodeType === 1) {
      if (n._hgFadeSb) return;
      if (tryMount(n)) return;
      n = n.parentElement;
    }
  }, { passive: true });
  // v7 鼠标靠近横条即横向滚动（用户需求：鼠标贴在底部横条附近时滚轮横滚，
  // 离开就恢复竖向正常滚动）。
  // 为什么不用 hover 区域的 CSS/元素判据：横条默认 opacity:0 + pointer-events:
  // none，鼠标「靠近」时它还没显形，必须自己算距离。判据用**锚点矩形底部
  // 上方一条带**（横条住在锚点上，宿主底部不一定等于它）——48px 给足容错，
  // 又不至于把「正在看列表中部」误判成横滚意图。
  const WHEEL_BAND = 48;
  document.addEventListener('wheel', (e) => {
    if (e.ctrlKey || e.shiftKey || e.altKey) return;   // 组合键让给原生语义
    // 终端区永不劫持（xterm 自己有滚轮语义与半屏滚动）
    if (e.target && e.target.closest &&
        e.target.closest('.xterm, .xterm-viewport, .xterm-screen')) return;
    // 找最近的已挂载宿主（自绘条系统内）。条本身挂在锚点上、不在宿主里
    // ——鼠标停在条上滚轮时 e.target 是条，必须能从条找回宿主
    let n = e.target, host = null;
    while (n && n !== document.body && n.nodeType === 1) {
      if (n._hgFadeCtrl) { host = n._hgFadeCtrl.host; break; }
      if (n._hgFadeSb) { host = n; break; }
      n = n.parentElement;
    }
    if (!host || !host.isConnected) return;
    // 仅有横向溢出才谈得上横滚
    if (host.scrollWidth <= host.clientWidth + 4) return;
    const ar = (host._hgFadeSb.anchor || host).getBoundingClientRect();
    const er = host.getBoundingClientRect();
    const baseBottom = Math.min(ar.bottom, er.bottom);
    // 指针在底部横滚带内 + 目标方向是竖向 → 转成横向
    if (e.clientY < baseBottom - WHEEL_BAND || e.clientY > baseBottom + 8) return;
    const d = Math.abs(e.deltaY) > Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
    if (!d) return;
    // deltaMode：0=像素 1=行 2=页。行模式（部分鼠标/驱动）下 deltaY 是 ±3，
    // 直接当像素滚等于没动；按 40px/行折算，与竖向手感对齐
    const px = e.deltaMode === 1 ? d * 40 : (e.deltaMode === 2 ? d * host.clientWidth : d);
    const before = host.scrollLeft;
    host.scrollLeft += px;
    if (host.scrollLeft !== before) {
      e.preventDefault();     // 真的滚到了才吃掉，到头了让回竖向
      if (host._hgFadeSb.paint) host._hgFadeSb.paint();
    }
    // 已经在最左/最右：不吃事件，竖向滚动照常（用户要求「远离时正常竖向」）
  }, { passive: false });
  // 全局单循环统一 paint 已挂载容器（断连自动出册）
  setInterval(() => {
    for (const el of _hosts) {
      if (!el.isConnected || !el._hgFadeSb || !el._hgFadeSb.paint) {
        // a237 P3：出册同时摘自绘条本体——宿主被单独 remove（而非父层
        // innerHTML 重建）时，条以内联样式残留在 anchor 上成幽灵可见
        // v7：竖条与横条都要摘，漏了横条会在旧锚点上留一条孤儿
        // v14：连监听一起摘（锚点还在时，挂在它上面的 scroll 监听不会随宿主消失）
        if (el._hgFadeSb) {
          if (el._hgFadeSb.dispose) {
            try { el._hgFadeSb.dispose(); } catch (_) {}
          } else {
            if (el._hgFadeSb.sb) { try { el._hgFadeSb.sb.remove(); } catch (_) {} }
            if (el._hgFadeSb.sbh) { try { el._hgFadeSb.sbh.remove(); } catch (_) {} }
          }
        }
        _hosts.delete(el);
        continue;
      }
      try { el._hgFadeSb.paint(); } catch (_) {}
    }
  }, 600);
})();
function fmtTs(ms) {
  const d = new Date(ms);
  return d.toLocaleTimeString('zh-CN', {hour12:false}) + '.' + String(ms % 1000).padStart(3,'0');
}
function esc(s){ return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }

// v3.5.109（designer 方案 O1）：写操作统一包装——义务化响应校验，替代各
// 调用点裸 .catch(()=>{})（order 400 静默 3 年的教训：写操作不看响应码，
// 失败无声丢失）。非 2xx 也尝试解析 JSON；j.ok 不真/解析失败/网络错一律
// 失败路径并 banner（label 前缀调用方定文案）。返回 {ok, j} 供调用方做
// 回滚/后续逻辑；成功静默不弹（调用方需要成功提示的自己发）。
async function apiPost(path, body, opt) {
  opt = opt || {};
  try {
    const r = await fetch(path, { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}) });
    let j = null;
    try { j = await r.json(); } catch (_) {}          // 5xx HTML 错误页等
    if (!j || !j.ok) {
      const why = (j && j.err) ? ('：' + j.err) : ('（HTTP ' + r.status + '）');
      showBanner((opt.label || '操作失败') + why, 4000, true);
      return { ok: false, j };
    }
    return { ok: true, j };
  } catch (e) {
    showBanner((opt.label || '操作失败') + '：网络或服务错误', 4000, true);
    return { ok: false, j: null };
  }
}
// 可选功能模块的排序桶登记：pid 前缀（含冒号）→ 桶号。核心不认识的可选类型（发行版
// 可裁剪的模块）经 tabs.js 的 registerTabGroup 一并登记，标签栏排序与 ⋮ 列表 /
// 抽屉的组序同源。同前缀重复登记 = 覆盖；桶号不是有限数字按 9（排最后）。
const _sortBuckets = new Map();
function registerSortBucket(prefix, bucket) {
  if (typeof prefix !== 'string' || !prefix.endsWith(':'))
    throw new Error('[util] registerSortBucket: 前缀要以冒号结尾（页签类型名加冒号）');
  const b = Number(bucket);
  _sortBuckets.set(prefix, Number.isFinite(b) ? b : 9);
}
// 连接排序：串口[0] < SSH[1] < 日志[2] < 编辑器[3] < claude[4]，同类内按自然序
function sortKeyFn(pid) {
  const m = /^COM(\d+)$/i.exec(pid);
  if (m) return [0, parseInt(m[1], 10)];  // 串口：COM 号数字序
  if (pid.startsWith('log:')) return [2, pid];  // 日志：字典序
  if (pid.startsWith('diff:')) return [3, 'd' + pid];  // 对比：编辑器组，字典序排最前（log/编辑器都是数字段后缀）
  if (pid.startsWith('edit:')) return [3, pid];  // 编辑器：字典序（排在日志后）
  if (pid.startsWith('harness:')) return [5, pid];  // claude harness 对话：字典序（排在 claude 终端后）
  // 第8轮盲测缺陷2：bitcalc/proxy 原落默认桶（SSH 前）与 ⋮ 列表组序
  // （编辑器类/代理）矛盾——补齐桶位对齐 _GROUP_ORDER
  if (pid.startsWith('bitcalc:')) return [3, pid];  // 计算器：编辑器类桶
  if (pid.startsWith('vcs:')) return [3, pid];      // 版本控制：编辑器类桶（a435）
  if (pid.startsWith('web:')) return [8, pid];      // 网页：独立桶（a473 审计修，与抽屉分组序对齐）
  if (pid.startsWith('proxy:')) return [6, pid];    // 代理面板：最后
  // 可选功能模块登记过的前缀（内置类型都排在前面的显式分支里）
  const ci = pid.indexOf(':');
  if (ci > 0) {
    const b = _sortBuckets.get(pid.slice(0, ci + 1));
    if (b !== undefined) return [b, pid];
  }
  return [1, pid];  // SSH：字典序
}

// ============================================================
// 关键字高亮（error/warning/info 等）
// v0.3.0：改用 xterm decoration 实现（见下方 highlightNewKw），
// 旧的 DOM textNode 高亮函数 highlightKeywords 已废弃移除。
// ============================================================
// （KW_RULES / KW_COLOR 已移至下方 xterm decoration 区块统一定义）

// ============================================================
// 终端标签页 & 输出区管理
// ============================================================
// 注：实际终端元素由 buildTerminal() 创建，此处不再保留死代码。

// 重新设计：每个连接有自己的 xterm 终端容器

// ============================================================
// v3.5.310 可配置快捷键（设置页录制式）：文档内搜索（原 Ctrl+F）/ 全库
// 笔记搜索（原 Ctrl+Alt+F）。_HK 由启动 GET /api/theme 填充，设置页改键
// 后热更新 window._HK。
// hkMatch(e, combo, loose)：loose=true（文档内搜索——原 sidebar/editor 条件
// 不排 Shift/Alt，宽松保持）；loose 缺省=严格（三修饰键精确匹配，全库搜索
// 原语义）。轻审 F2：strict 语义不可放宽到 docSearch，否则 ctrl+f 吞掉
// ctrl+alt+f。
// ============================================================
function hkMatch(e, combo, loose) {
  if (!combo) return false;
  const parts = String(combo).toLowerCase().split('+').filter(Boolean);
  if (!parts.length) return false;
  const key = parts[parts.length - 1];
  if ((e.key || '').toLowerCase() !== key) return false;
  // 纵深防御（复审 R2）：直连 POST 塞 'win+f' 类脏配置时，未知修饰段使按键
  // 永不命中——比「退化成裸键触发」安全（UI 录制器产不出此类值）
  if (parts.slice(0, -1).some(mm => !['ctrl', 'alt', 'shift'].includes(mm))) return false;
  const chk = (want, got) => (loose ? (!want || got) : want === got);
  if (!chk(parts.includes('ctrl'), !!e.ctrlKey)) return false;
  if (!chk(parts.includes('alt'), !!e.altKey)) return false;
  if (!chk(parts.includes('shift'), !!e.shiftKey)) return false;
  return true;
}
const _HK = { docSearch: 'ctrl+f', notesSearch: 'ctrl+alt+f' };
(function () {
  fetch('/api/theme').then(r => r.json()).then(j => {
    if (!j || !j.ok) return;
    if (typeof j.doc_search_hotkey === 'string' && j.doc_search_hotkey)
      _HK.docSearch = j.doc_search_hotkey;
    if (typeof j.notes_search_hotkey === 'string' && j.notes_search_hotkey)
      _HK.notesSearch = j.notes_search_hotkey;
  }).catch(() => {});
})();

// 字节数格式化（全盘模块化阶段 3 M3：自 tftp.js 迁入）——editor.js 的文件
// 打开方式弹窗也用它（a242 起就跨文件复用），放在 tftp.js 里让编辑器反向
// 依赖 TFTP 面板；它是纯函数，归 util
function _fmtSize(n) {
  if (n == null) return '';
  if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + 'GB';   // a242：GB 档（全局共享函数，打开方式弹窗同用）
  if (n >= 1048576) return (n / 1048576).toFixed(1) + 'MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + 'KB';
  return n + 'B';
}

// 数字缩写（全盘模块化阶段 3 M3：自 proxy-panel.js 迁入）——代理面板与代理
// 用量积木（proxy-usage.js）共用，留在面板里两个文件互相依赖；纯函数，归 util
function _pxFnum(n) {
  // 数字缩写（后端 _fnum 同款）：12345 → 12.3k
  n = Number(n) || 0;
  if (n >= 1e8) return Math.round(n).toString();
  if (n >= 1e4) return (n / 1e4).toFixed(1) + 'W';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return Number.isInteger(n) ? n.toString() : n.toFixed(1);
}
function _pxTok(n) {
  // token 缩写：1234567 → 1.23M（后端 core.fmt_tok 同款）
  n = Number(n) || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(2) + 'k';
  return String(n);
}

// 拖放落点的统一判据（2026-11-26）。三处必须用**同一个**判据：
//   ① editor.js 的全局 drop 分发（决定走附件还是走工具）
//   ② log-viewer.js 的遮罩文案（决定说「添加为附件」还是「打开文件」）
//   ③ 文档面板自己的 drop 处理
// 分三份写就会漂——第一版就把 `.hg-docopen-pane` 误写成 `.dv-open-pane`，
// 结果拖到右侧「打开文件」面板仍被当附件（用户实测）。所以只定义一份。
// 全盘模块化阶段 3（M3）：原在 editor.js；日志查看器的遮罩文案也要用它，
// 留在编辑器里日志查看器就依赖编辑器——它是纯 DOM 判据，迁入 util。
//
// 返回值：''=普通区域（按活跃 tab 分发） / 'sidebar'=左侧栏 / 'doc'=文档面板
const DOC_DROP_SEL = '[data-dv-drop], .hg-docopen-msgs, .hg-docopen-pane, ' +
                     '.hg-doc-pane, .dv-root, .dv-pane-host';
function _dropZoneOf(el) {
  if (!el || !el.closest) return '';
  if (el.closest('#sidebar')) return 'sidebar';
  if (el.closest(DOC_DROP_SEL)) return 'doc';
  return '';
}

// ---- 共享可变状态的写入口（全盘模块化阶段 3）----
// 原 classic 全局 let 被别的文件直接赋值；ESM 的 import 绑定只读，写入必须经
// 这些函数。读取走上面的 export（live binding）。setter 名 = set_ + 变量名；返回 v——
// 赋值表达式出现在逗号表达式 / if 条件里时，表达式的值与原来相同
export function set_activePortId(v) { activePortId = v; return v; }
export function set_aiSse(v) { aiSse = v; return v; }

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { $, _HK, _fmtSize, _pxFnum, _pxTok, _dropZoneOf as fcDropZoneOf, activePortId, connections };
export { esc, showBanner, termArea, tabs, aiSse, portList, notifyTask, notifyTaskDone };
export { hkMatch, sortKeyFn, registerSortBucket, _dropZoneOf, apiPost, fmtTs, notifyPop, _notifyDismiss };
