// 会话流里子代理的头像：一块圆角小方块加两只眼（照 ZCode 的「瓦片脸」）。机身色是身份——按名字散列到
// 九色板，同名的子代理永远同一个颜色；眼睛按状态有一套随机的小动作：运行时眨眼、左右看、偶尔换成
// 「专注」「困惑」的脸，等待时三个点波动，失败时漂浮、发抖、难过；做完与停止定格，角上带结果徽标。
//
// 动作只改 SVG 的 data 属性与 CSS 变量，不重建节点；一张脸同一时刻只有一个待执行的定时器（随宿主销毁
// 作废）。页面不可见、头像滚出视口、系统设了「减少动画」时不动——表情本身照状态显示，它是信息不是装饰。
import { timeout } from '../../core/timers.js';

const COLORS = ['#54B9A6', '#F19D38', '#6464EF', '#885CF5', '#3C82F6', '#ED712E', '#EB4699', '#5BC67A', '#EA4045'];

/** 名字散列选色（31 进制取模 360 后映射到九色板）。 */
export function faceColor(name) {
  let hash = 0;
  for (const ch of String(name || '')) hash = (hash * 31 + (ch.codePointAt(0) || 0)) % 360;
  return COLORS[hash % COLORS.length];
}

// 状态 → 基础表情；运行中还会偶发换成 SPECIAL 里的那两种。做完、停止带结果徽标，脸定格
const BASE = { waiting: 'dots', running: 'pill', done: 'happy', failed: 'sad', stopped: 'dots' };
const SPECIAL = { running: ['focused', 'confused'] };
const STILLS = { done: 1, stopped: 1 };

const EYE = 'fill="var(--fl-face-eye)"';
const EYES = '<g class="fl-face-eyes"><g class="fl-face-bounce"><g class="fl-face-lids">'
  + '<g data-eye="dots" ' + EYE + '><circle cx="5" cy="10" r="1.5"/><circle cx="10" cy="10" r="1.5"/>'
  + '<circle cx="15" cy="10" r="1.5"/></g>'
  + '<g data-eye="pill" ' + EYE + '><rect x="7" y="6" width="4" height="6" rx="2"/>'
  + '<rect x="13" y="6" width="4" height="6" rx="2"/></g>'
  + '<g data-eye="happy" ' + EYE + '><path transform="translate(7 0)" d="M0 11 V8 A2 2 0 0 1 4 8 V11 Z"/>'
  + '<path transform="translate(13 0)" d="M0 11 V8 A2 2 0 0 1 4 8 V11 Z"/></g>'
  + '<g data-eye="focused" ' + EYE + '><path transform="translate(7 0)" d="M0 6 L4 8 V10 A2 2 0 0 1 0 10 Z"/>'
  + '<path transform="translate(13 0)" d="M0 8 L4 6 V10 A2 2 0 0 1 0 10 Z"/></g>'
  + '<g data-eye="sad" ' + EYE + '><path transform="translate(7 0)" d="M0 8 L4 6 V10 A2 2 0 0 1 0 10 Z"/>'
  + '<path transform="translate(13 0)" d="M0 6 L4 8 V10 A2 2 0 0 1 0 10 Z"/></g>'
  + '<g data-eye="confused" ' + EYE + '><rect x="7" y="6" width="4" height="6" rx="2"/>'
  + '<rect x="13" y="8" width="4" height="4" rx="2"/></g>'
  + '</g><g class="fl-face-closed" ' + EYE + '><rect x="7" y="8" width="4" height="2" rx="1"/>'
  + '<rect x="13" y="8" width="4" height="2" rx="1"/></g>'
  + '</g></g>';
// 结果徽标：贴在左下角的小圆——做完是勾、停止是方块。先垫一层页面底色，头像的颜色不从底下透出来
const BADGE = '<g class="fl-face-badge"><circle class="fl-face-badge-bg" cx="3" cy="17" r="5.5"/>'
  + '<circle class="fl-face-badge-fill" cx="3" cy="17" r="5.5" stroke="var(--fl-face-bg)" stroke-width="1.5"/>'
  + '<path class="fl-face-badge-done" d="m0.5 17 1.7 1.7 3.3-3.4" fill="none" stroke-width="1.5" '
  + 'stroke-linecap="round" stroke-linejoin="round"/>'
  + '<rect class="fl-face-badge-stopped" x="1" y="15" width="4" height="4" rx="0.5"/></g>';

function resetFace(svg) {
  svg.dataset.motion = 'idle';
  svg.style.setProperty('--fl-face-x', '0px');
  svg.style.setProperty('--fl-face-y', svg.dataset.face === 'failed' ? '0.3px' : '0px');
}

function stopFace(box) {
  if (box._stop) { box._stop(); box._stop = null; }
}

/** 头像的整张 SVG（机身、眼睛、结果徽标）。壳由外面给（.fl-facebox），画与动作走 paintFace / stopFace。 */
export const FACE_HTML = '<svg class="fl-face" viewBox="0 0 20 20" aria-hidden="true">'
  + '<rect class="fl-face-body" fill="var(--fl-face-body)" width="20" height="20" rx="7"/>' + EYES + BADGE + '</svg>';

/** 这张脸别再动了（它所在的那一行从树上摘下来的时候调）。 */
export function faceStop(box) {
  stopFace(box);
}

/** 建一张脸。status 是 waiting / running / done / failed / stopped。 */
export function faceNode(name, status, ctx) {
  const box = document.createElement('span');
  box.className = 'fl-facebox';
  box.innerHTML = FACE_HTML;
  paintFace(box, name, status, ctx);
  return box;
}

/** 就地改一张脸：颜色、表情、结果徽标；该动的状态起动作，不该动的停掉。状态没变就不重起。 */
export function paintFace(box, name, status, ctx) {
  const svg = box.firstChild;
  svg.style.setProperty('--fl-face-body', faceColor(name));
  // 做完、停止，或者系统设了「减少动画」：只换表情，不动
  const live = !STILLS[status] && !(ctx && ctx.still);
  const same = box._status === status;
  box._status = status;
  if (same && !!box._stop === live) return;
  // 先停旧的再写新的：停止函数的收尾会把表情写回它那一个状态的基础表情，反过来写会被它盖掉
  stopFace(box);
  svg.dataset.face = status;
  svg.dataset.expression = BASE[status] || 'pill';
  svg.dataset.result = STILLS[status] ? status : '';
  if (!live) { resetFace(svg); return; }
  box._stop = faceMotion(svg, status, ctx && ctx.signal);
}

// 一张脸的动作：随机的小动作串成一个循环。返回停止函数。
function faceMotion(svg, state, signal) {
  if (signal && signal.aborted) return () => {};
  let timer = 0;
  let rounds = 0;
  let lookLeft = false;
  let previous = '';
  let alive = true;
  let seen = true;
  const media = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const rand = (a, b) => a + Math.random() * (b - a);
  const later = (ms, fn) => { timer = timeout(fn, ms, signal); };
  const motion = (v) => { svg.dataset.motion = v; };
  const base = () => { svg.dataset.expression = BASE[state]; resetFace(svg); };
  const pause = () => later(state === 'waiting' ? rand(1500, 3000)
    : (state === 'failed' ? rand(1800, 4000) : rand(1000, 2000)), cycle);
  // 闭眼时换轮廓，避免从圆眼直接跳到斜切眼；返回基础表情也走同样的过渡
  const morph = (expr, next) => {
    motion('morph');
    later(80, () => {
      svg.dataset.expression = expr;
      later(100, () => { motion('idle'); next(); });
    });
  };
  // 跑了两轮基础动作以上，才有一定机会换成偶发的表情；不连着换
  const maybe = () => {
    rounds++;
    if (rounds < 2 || Math.random() >= 0.45) { pause(); return; }
    const pool = SPECIAL[state].filter((e) => e !== previous);
    const expr = pool[Math.floor(Math.random() * pool.length)];
    previous = expr;
    rounds = 0;
    morph(expr, () => later(expr === 'confused' ? rand(2200, 3800) : rand(800, 1800), () => morph(BASE[state], pause)));
  };
  // 瞥视：眼睛横移到脸的另一侧停一下（只挪一点像在抖，看不出左右）
  const glance = () => {
    motion('glance');
    lookLeft = !lookLeft;
    svg.style.setProperty('--fl-face-x', lookLeft ? '-4px' : '0px');
    later(360, maybe);
  };
  const fail = () => {
    const floats = Math.random() < 0.5 ? 1 : 2;
    svg.style.setProperty('--fl-face-floats', String(floats));
    motion('float');
    later(floats * 600, () => {
      if (Math.random() >= 0.4) { pause(); return; }
      morph('focused', () => {
        const shakes = 3 + Math.floor(Math.random() * 3);
        svg.style.setProperty('--fl-face-shakes', String(shakes));
        motion('shake');
        later(shakes * 90, () => { motion('idle'); later(rand(500, 1000), () => morph('sad', pause)); });
      });
    });
  };
  function cycle() {
    if (!alive) return;
    // 这一行已经被对账摘掉了：没人再来停它，自己收摊
    if (!svg.isConnected) return stop();
    if (state === 'waiting') { motion('dots-wave'); later(900, pause); return; }
    if (state === 'failed') return fail();
    const blinks = Math.random() < 0.5 ? 2 : 3;
    const duration = rand(200, 260);
    svg.style.setProperty('--fl-face-blinks', String(blinks));
    svg.style.setProperty('--fl-face-blink-time', duration + 'ms');
    motion('blink');
    later(duration * blinks, glance);
  }
  // 页面回到可见、头像滚回视口、系统不再要求减少动画：从头来
  const restart = () => {
    clearTimeout(timer);
    rounds = 0;
    lookLeft = false;
    base();
    if (seen && !document.hidden && !(media && media.matches)) later(rand(1200, 2800), cycle);
  };
  const observer = typeof IntersectionObserver === 'undefined' ? null
    : new IntersectionObserver((entries) => {
      const now = !!(entries[0] && entries[0].isIntersecting);
      if (now !== seen) { seen = now; restart(); }
    });
  const stop = () => {
    alive = false;
    clearTimeout(timer);
    if (observer) observer.disconnect();
    document.removeEventListener('visibilitychange', restart);
    if (signal) signal.removeEventListener('abort', stop);
    base();
  };
  if (signal) signal.addEventListener('abort', stop, { once: true });
  document.addEventListener('visibilitychange', restart);
  if (observer) observer.observe(svg);
  restart();
  return stop;
}
