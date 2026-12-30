// 渐隐滚动条（web/js/core/util.js 的 _hgFadeSb）：条挂在「宿主的父元素」上，那个父元素
// 自己也是滚动容器时，位置要把它的滚动量补回去。
//
// 做法同 res-pick-rules.test.mjs：从**真实的**源码里切出函数定义，放进 vm 上下文真的执行。
// 这里没有布局引擎，所以给一份最小的假 DOM——rect、scrollHeight、scrollTop 都是手填的数，
// 断言的是 paint 写进条上的行内位置。
//
// 为什么要这么测（2026-12-07 用户实锤「Bash 输出框的滚动条位置错乱」）：工具卡的输出框挂在
// 展开的卡体里，卡体限高 42vh、自己能滚。滚轮在输出框上滚到底再往上回，卡体停在一个没回顶
// 的位置——条随卡体内容上移，而 paint 按视口差值算的位置没补这一段，每重绘一次就把条钉在
// 高出「卡体滚动距离」的地方：滑块跑到了卡头那一行。此前这段逻辑一行测试都没有。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/core/util.js'), 'utf8');

function cutFadeSb() {
  const a = SRC.indexOf('function _hgFadeSb(el) {');
  const b = SRC.indexOf('\n// ---- 渐隐滚动条全局托管');
  assert.ok(a >= 0 && b > a, 'util.js 里找不到 _hgFadeSb 的函数体');
  assert.equal(SRC.indexOf('function _hgFadeSb(el) {', a + 1), -1, '_hgFadeSb 不止一处');
  return SRC.slice(a, b);
}

// ---- 最小的假 DOM：只做记账，不做布局 ----------------------------------------

/** 视口里的矩形：paint 还读 width / height（真 DOM 的 DOMRect 自带）。 */
function box(top, bottom, left, right) {
  return { top, bottom, left, right, width: right - left, height: bottom - top };
}

function node(extra) {
  const n = {
    style: {}, className: '', parentNode: null, isConnected: true,
    rect: box(0, 0, 0, 0),                               // 视口里的矩形（手填的数）
    listeners: {},
    classList: { add() {}, remove() {}, contains() { return false; } },
    getBoundingClientRect() { return n.rect; },
    addEventListener(type, fn) { (n.listeners[type] = n.listeners[type] || []).push(fn); },
    removeEventListener(type, fn) { n.listeners[type] = (n.listeners[type] || []).filter((f) => f !== fn); },
    appendChild(c) { c.parentNode = n; return c; },
    remove() { n.parentNode = null; },
    fire(type) { for (const fn of n.listeners[type] || []) fn({ target: n }); },
  };
  return Object.assign(n, extra);
}

/** 一次挂载：宿主 out 在锚点 coll 里。rect / 滚动量都是可改的数。src 给了就用那一份源码（变异对照用）。 */
function mount(env, src) {
  const anchor = node({ scrollTop: 0, scrollLeft: 0, rect: box(46.5, 255.7, 69, 877) });
  const host = node({
    parentElement: anchor, scrollTop: 0, scrollLeft: 0,
    scrollHeight: 2826, clientHeight: 260, scrollWidth: 788, clientWidth: 788,
    rect: box(257.7, 517.7, 79, 867),      // 卡体没滚时输出框在视口里的位置
  });
  anchor.appendChild(host);
  const made = [];
  const ctx = {
    _HG_FADE_SB_VER: env.ver,
    getComputedStyle: (n) => (n === host
      ? { position: 'static', zIndex: 'auto', overflowX: host._ox || 'auto', overflowY: host._oy || 'auto' }
      : { position: 'static', zIndex: 'auto' }),
    document: { createElement: () => { const n = node(); made.push(n); return n; } },
    setTimeout, clearTimeout, console,
    cleared: [],                       // clearInterval 的记账（拆旧版本实例时用）
    clearInterval: (id) => { ctx.cleared.push(id); },
    addEventListener() {}, removeEventListener() {},
    // 拖拇指在 core/scroll-thumb.js，由 scroll-thumb.test.mjs 守；这里守的是条的位置怎么算
    bindThumbDrag: () => () => {},
  };
  vm.runInNewContext((src || cutFadeSb()) + '\nthis.mount = _hgFadeSb;', ctx);
  const dispose = ctx.mount(host);
  const sb = made[0], th = made[1], sbh = made[2], thh = made[3];
  const r = (s) => parseFloat(s);                // 行内位置都是带 px 的整数或小数
  return { anchor, host, sb, th, thh, sbh, dispose, r, ctx, made,
           // 同一个宿主再挂一次（版本变了才会真的重建）：返回新的清理函数与新建的节点
           remount: (v) => { ctx._HG_FADE_SB_VER = v; const from = made.length; const d = ctx.mount(host);
                            return { d, nodes: made.slice(from) }; } };
}

const ver = parseInt(/const _HG_FADE_SB_VER = (\d+);/.exec(SRC)[1], 10);

test('挂载版本号：这次改了行为，版本要跟着涨（旧实例才会自动拆重建）', () => {
  assert.ok(ver >= 14, 'v14 起清理函数接入出册与版本重建——版本号停在 ' + ver);
});

test('锚点不滚：条顶贴着宿主顶（视口差值 + 4），右缘贴着宿主右缘', () => {
  const m = mount({ ver });
  m.host._hgFadeSb.paint();
  assert.equal(m.r(m.sb.style.top), 257.7 - 46.5 + 4);
  assert.equal(m.r(m.sb.style.right), 877 - 867 + 2);
});

test('锚点自己滚了 100：条的位置把这段滚动量补回去（用户实锤的那个状态）', () => {
  const m = mount({ ver });
  m.anchor.scrollTop = 100;
  m.host.rect = box(157.7, 417.7, 79, 867);       // 卡体滚 100：输出框在视口里上移 100
  m.host._hgFadeSb.paint();
  // 不补的话写的是视口差值 115.2——条作为锚点的后代，渲染时还要再随内容上移 100，
  // 整条就落在输出框上方 100px（用户截图里滑块跑到卡头那一行）
  assert.equal(m.r(m.sb.style.top), 157.7 - 46.5 + 100 + 4);
  assert.equal(m.r(m.sb.style.top) - (157.7 - 46.5 + 4), 100);
});

test('卡体滚到哪，条在卡体内容里的位置都不变（不再每重绘一次钉错一次）', () => {
  const m = mount({ ver });
  const tops = [];
  for (const st of [0, 40, 100, 160]) {
    // 宿主在视口里的位置随卡体滚动上移 st；在卡体内容里的位置不变
    m.anchor.scrollTop = st;
    m.host.rect = box(257.7 - st, 517.7 - st, 79, 867);
    m.host._hgFadeSb.paint();
    tops.push(m.r(m.sb.style.top));
  }
  assert.equal(new Set(tops).size, 1, tops.join(', '));
});

test('横向同理：锚点水平滚了 30，纵向条与横向条都把这段补回去', () => {
  const m = mount({ ver });
  m.host.scrollWidth = 1200;                       // 让横向条也画出来
  m.host._hgFadeSb.paint();
  const right0 = m.r(m.sb.style.right), left0 = m.r(m.sbh.style.left);
  m.anchor.scrollLeft = 30;
  m.host._hgFadeSb.paint();
  assert.equal(m.r(m.sb.style.right), right0 - 30);
  assert.equal(m.r(m.sbh.style.left), left0 + 30);
});

test('只给真能滚的那一轴画条：横轴 clip 的底座（会话流）溢出也不画横向条；auto 照常画', () => {
  const m = mount({ ver });
  m.host._ox = 'clip';
  m.host.scrollWidth = 1200;
  m.host._hgFadeSb.paint();
  assert.equal(m.sbh.style.display, 'none', '横轴 clip 滚不动，画出来的横向条钉在起点（用户实测「条还在」）');
  m.host._ox = 'auto';
  m.host._hgFadeSb.paint();
  assert.equal(m.sbh.style.display, '', '横轴 auto 照常画');
  m.host._ox = 'auto';
  m.host._oy = 'clip';
  m.host.scrollWidth = 788;
  m.host._hgFadeSb.paint();
  assert.equal(m.sb.style.display, 'none', '纵轴 clip 同理不画纵向条');
});

// ---- 拇指长度封顶（用户实锤管理页「这个条格格不入」）---------------------------------------
// 内容只比可视区高一点点时，按比例算的拇指几乎与轨道等长——条没有可见的轨道背景，一根上下顶满的
// 竖杠看着像宿主多出来的一道边（真实渲染量过：内容超出 30px 时拇指 504 / 轨道 532）。

const CAPPED = 'Math.max(32, Math.min(Math.round(view / total * track), Math.round(track * 0.6)))';
const UNCAPPED = 'Math.max(32, Math.round(view / total * track))';

test('内容只超出一点点：拇指最多轨道的六成，不再上下顶满；顶 / 中 / 底位置都按滚动比例对得上', () => {
  assert.ok(ver >= 17, '拇指封顶改了画法，挂载版本号要跟着涨（页面里的旧实例才会拆重建）——现在 ' + ver);
  const m = mount({ ver });
  m.host.scrollHeight = m.host.clientHeight + 30;      // 用户截图的现场：底部说明被裁掉半行
  m.host._hgFadeSb.paint();
  const trackH = m.r(m.sb.style.height);
  const thH = m.r(m.th.style.height);
  assert.equal(thH, Math.round(trackH * 0.6), '拇指 = 轨道的六成（轨道 ' + trackH + '，拇指 ' + thH + '）');
  // 拇指能走的路程 = 轨道 − 拇指；位置 = 滚动比例 × 这个路程
  const maxTop = trackH - thH;
  for (const st of [0, 15, 30]) {
    m.host.scrollTop = st;
    m.host._hgFadeSb.paint();
    assert.ok(Math.abs(m.r(m.th.style.top) - st / 30 * maxTop) < 0.01, 'scrollTop=' + st + ' 时拇指位置不对');
  }
  // 对照（变异）：拿掉上限——拇指几乎与轨道等长
  const src = cutFadeSb();
  assert.ok(src.includes(CAPPED), 'util.js 里找不到拇指长度的公式（搬了地方的话这里跟着改）');
  const uncapped = src.replace(CAPPED, UNCAPPED);
  assert.notEqual(uncapped, src, '变异体没生效');
  const bad = mount({ ver }, uncapped);
  bad.host.scrollHeight = bad.host.clientHeight + 30;
  bad.host._hgFadeSb.paint();
  assert.ok(bad.r(bad.th.style.height) > Math.round(bad.r(bad.sb.style.height) * 0.6), '拿掉上限后拇指又顶满了');
});

test('封顶只管「只超出一点点」那一段：内容超出很多时拇指照旧按比例算、下限 32 不变；轨道很短时下限优先；横向同理', () => {
  const m = mount({ ver });
  const thumbAt = (sh) => { m.host.scrollHeight = sh; m.host._hgFadeSb.paint(); return m.r(m.th.style.height); };
  assert.equal(thumbAt(1000), 66, '可视区 260 / 内容 1000：比例 65.5 → 66，够不着上限');
  assert.equal(thumbAt(400), 151, '可视区 260 / 内容 400：比例 164 → 封到轨道 252 的六成');
  assert.equal(thumbAt(2826), 32, '内容很长：比例 23 → 抬到下限 32');
  // 轨道只有 40px（宿主很矮）：六成才 24，下限优先
  const tiny = mount({ ver });
  tiny.host.rect = box(257.7, 297.7, 79, 867);
  tiny.host.clientHeight = 40;
  tiny.host.scrollHeight = 70;
  tiny.host._hgFadeSb.paint();
  assert.equal(tiny.r(tiny.sb.style.height), 40);
  assert.equal(tiny.r(tiny.th.style.height), 32, '轨道太短时下限优先，拇指再短也要看得见、抓得住');
  // 横向：轨道 776（宿主宽 788 减内缩），内容只宽 30px → 封到 466；滚到底贴到轨道底端
  m.host.scrollHeight = 2826;
  m.host.scrollWidth = m.host.clientWidth + 30;
  m.host._hgFadeSb.paint();
  assert.equal(m.r(m.sbh.style.width), 776);
  assert.equal(m.r(m.thh.style.width), 466);
  m.host.scrollLeft = 30;
  m.host._hgFadeSb.paint();
  assert.equal(m.r(m.thh.style.left), 776 - 466, '横向滚到底：拇指贴到轨道底端');
});

test('锚点一滚就重绘，不等 600ms 的全局循环；卸载时把这条监听摘掉', () => {
  const m = mount({ ver });
  assert.equal((m.anchor.listeners.scroll || []).length, 1, '锚点上没有挂 scroll 监听');
  const before = m.r(m.sb.style.top);
  m.anchor.scrollTop = 100;                      // 宿主在视口里也跟着上移 100
  m.host.rect = box(157.7, 417.7, 79, 867);
  m.anchor.fire('scroll');
  assert.equal(m.r(m.sb.style.top), before, '卡体滚了之后条在卡体内容里的位置不该变');
  m.host.rect = box(207.7, 467.7, 79, 867);      // 布局变了（卡体滚到 50）：一有 scroll 事件就重绘
  m.anchor.scrollTop = 50;
  m.anchor.fire('scroll');
  assert.equal(m.r(m.sb.style.top), before);
  m.dispose();
  assert.equal((m.anchor.listeners.scroll || []).length, 0, '卸载后锚点上的监听还在');
});

// ---- 卸载要有人调（v14，2026-12-07 审计）---------------------------------------
// 清理函数一直由 _hgFadeSb 返回，可全局托管没人接：宿主断连时只摘条本体，挂在锚点上的
// scroll 监听（v13 加的）与宿主自己的监听都不摘。卡体复用、内容反复重渲时，同一个锚点上的
// 死监听越积越多。现在清理函数挂在实例上，出册与版本重建两条路都调它。

test('卸载：清理函数挂在实例上——宿主与锚点上的监听、条本体、实例标记一起清掉', () => {
  const m = mount({ ver });
  const inst = m.host._hgFadeSb;
  assert.equal(typeof inst.dispose, 'function', '实例上没有 dispose：全局托管出册时摘不掉监听');
  assert.equal(m.dispose, inst.dispose, '返回的就是挂在实例上的那一个');
  for (const t of ['scroll', 'mouseenter', 'mouseleave']) {
    assert.equal((m.host.listeners[t] || []).length, 1, '宿主上的 ' + t);
  }
  assert.equal((m.anchor.listeners.scroll || []).length, 1);
  assert.equal(inst.sb.parentNode, m.anchor);
  inst.dispose();
  assert.equal(m.host._hgFadeSb, undefined);
  for (const t of ['scroll', 'mouseenter', 'mouseleave']) {
    assert.equal((m.host.listeners[t] || []).length, 0, '卸载后宿主上的 ' + t + ' 监听还在');
  }
  assert.equal((m.anchor.listeners.scroll || []).length, 0, '卸载后锚点上的监听还在');
  assert.equal(inst.sb.parentNode, null);
  assert.equal(inst.sbh.parentNode, null);
});

test('版本重建：旧实例走它自己的清理函数拆，再挂新的——新旧监听不叠在一起', () => {
  const m = mount({ ver: 12 });
  const old = m.host._hgFadeSb;
  const { d, nodes } = m.remount(ver);
  assert.equal(old.ver, 12);
  assert.equal(m.host._hgFadeSb.ver, ver);
  assert.notEqual(m.host._hgFadeSb, old);
  assert.equal(typeof d, 'function');
  assert.equal(nodes.length, 4, '旧实例拆掉后要新建一套条（两条各带一个滑块）');
  // 旧的清干净了：锚点上只剩新实例的那一个 scroll 监听，旧条不在树上
  assert.equal((m.anchor.listeners.scroll || []).length, 1);
  assert.equal((m.host.listeners.scroll || []).length, 1);
  assert.equal(old.sb.parentNode, null);
  assert.equal(old.sbh.parentNode, null);
  m.host._hgFadeSb.dispose();
  assert.equal((m.anchor.listeners.scroll || []).length, 0);
});

test('版本重建：v14 之前的实例没有清理函数，照它自己那个版本的办法拆', () => {
  // 页面 JS 半新半旧时占着位的是旧函数建的实例：只有 timer 与两条，没有 dispose
  const m = mount({ ver });
  const stale = { ver: 13, timer: 4321, sb: node(), sbh: node() };
  m.anchor.appendChild(stale.sb);
  m.anchor.appendChild(stale.sbh);
  const live = m.host._hgFadeSb;
  m.host._hgFadeSb = stale;
  const { nodes } = m.remount(ver);
  assert.deepEqual(m.ctx.cleared, [4321]);
  assert.equal(stale.sb.parentNode, null);
  assert.equal(stale.sbh.parentNode, null);
  assert.equal(m.host._hgFadeSb.ver, ver);
  assert.equal(nodes.length, 4);
  // 对照：没有这一支的话旧实例的 timer 没人清、旧条留在锚点上
  assert.equal(typeof live.dispose, 'function');
});

test('全局托管出册时调的是清理函数，不只是摘条', () => {
  // 全局循环那段是个立即执行的托管块，这里切不出来执行；钉住它的出册分支写法
  const d = SRC.indexOf('const _disposeHost = (el) => {');
  assert.ok(d >= 0, 'util.js 里找不到出册函数 _disposeHost');
  const end = SRC.indexOf('_hosts.delete(el);', d);
  const seg = SRC.slice(d, end);
  const call = /if \(el\._hgFadeSb\.dispose\) \{\s*try \{ el\._hgFadeSb\.dispose\(\); \} catch \(_\) \{\}\s*\} else \{/;
  assert.match(seg, call);
  // 对照（变异）：把那一处换成只摘条，上面必须红
  const broken = SRC.replace(call, 'if (el._hgFadeSb.sb) { try { el._hgFadeSb.sb.remove(); } catch (_) {}');
  assert.notEqual(broken, SRC);
  const j = broken.indexOf('const _disposeHost = (el) => {');
  assert.doesNotMatch(broken.slice(j, broken.indexOf('_hosts.delete(el);', j)), call);
  // 宿主整块被摘时不等 600ms 循环：DOM 变动即摘掉断连宿主的条（用户反馈
  // 「残留不到 1s、随后自己消失」——那一拍里 sb-drag 全亮态还留在原处）
  const mo = SRC.indexOf('new MutationObserver(() => {', d);
  assert.ok(mo > d, 'util.js 里找不到立即出册的 MutationObserver');
  assert.match(SRC.slice(mo, SRC.indexOf('}).observe(', mo)), /!el\.isConnected\) _disposeHost\(el\)/);
  assert.match(SRC.slice(mo, SRC.indexOf('\n', SRC.indexOf('}).observe(', mo))), /observe\(document\.body, \{ childList: true, subtree: true \}\)/);
});
