// 会话流里子代理的头像（web/js/harness/flow/face.js）：机身色是身份——按名字散列；眼睛按状态有一套小动作，做完与
// 停止定格、角上带结果徽标；系统设了「减少动画」、销毁信号已作废时不动，表情照状态显示。
//
// 直接按 ES 模块加载真的它，跑在 tests/js/helpers/minidom.mjs 的极简 DOM 上；动作的时刻靠 node 的假定时器与固定
// 的随机数做成确定的。每条带变异对照（改坏一处源码再加载，对应断言必须红）。只依赖 Node 内置模块，不写盘。
import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { install } from './helpers/minidom.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/face.js'), 'utf8').replace(/\r\n/g, '\n');
const { faceColor, faceNode, faceStop, paintFace } = await web('harness/flow/face.js');
const doc = install().document;

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/face.js');
}
const ctx = (over) => Object.assign({ signal: new AbortController().signal, still: false }, over);
/** 假定时器 + 固定的随机数：停顿 2 秒、眨 3 下每下 230ms，动作的时刻是确定的。 */
function inClock() {
  mock.timers.enable({ apis: ['setTimeout'] });
  mock.method(Math, 'random', () => 0.5);
}

test('名字定颜色：同名的永远同一个颜色，在九色板里', async () => {
  assert.equal(faceColor('reviewer'), '#EB4699');
  assert.equal(faceColor('general-purpose'), '#3C82F6');
  assert.equal(faceColor('reviewer'), faceColor('reviewer'));
  const palette = ['#54B9A6', '#F19D38', '#6464EF', '#885CF5', '#3C82F6', '#ED712E', '#EB4699', '#5BC67A', '#EA4045'];
  for (const name of ['', 'a', 'ab', 'abc', '探索', 'worker-1', 'x'.repeat(40)]) {
    assert.ok(palette.includes(faceColor(name)), name + ' 的颜色不在九色板里：' + faceColor(name));
  }
  // 对照：不散列、按名字长度取——reviewer 与 general-purpose 的颜色就不是那两个
  const bad = await mutant("for (const ch of String(name || '')) hash = (hash * 31 + (ch.codePointAt(0) || 0)) % 360;",
    "hash = String(name || '').length * 40;");
  assert.equal(bad.faceColor('reviewer') === '#EB4699' && bad.faceColor('general-purpose') === '#3C82F6', false,
    '对照自己失效了：不散列时颜色应当不一样');
});

test('表情与徽标随状态；该动的才动；做完就定格', async () => {
  inClock();
  try {
    const c = ctx();
    const box = faceNode('reviewer', 'running', c);
    doc.body.appendChild(box);
    const svg = box.firstChild;
    assert.deepEqual([svg.dataset.face, svg.dataset.expression, svg.dataset.result, svg.dataset.motion,
      svg.style.getPropertyValue('--fl-face-body'), typeof box._stop], ['running', 'pill', '', 'idle', '#EB4699', 'function']);
    assert.equal(svg.dataset.motion, 'idle', '建出来是就位、还没动');
    // 第一拍：停顿 2 秒之后开始眨眼（眨到 2.69 秒）
    mock.timers.tick(2100);
    assert.equal(svg.dataset.motion, 'blink');
    mock.timers.tick(700);
    assert.equal(svg.dataset.motion, 'glance', '眨完往旁边看一眼');
    // 状态没变：动作不重起
    const stop = box._stop;
    paintFace(box, 'reviewer', 'running', c);
    assert.equal(box._stop, stop);
    // 状态没变、名字变了（子代理行后到，带回了类型）：颜色跟着换，动作照样不重起
    paintFace(box, 'general-purpose', 'running', c);
    assert.deepEqual([box._stop, svg.style.getPropertyValue('--fl-face-body')], [stop, '#3C82F6']);
    // 做完：笑眼、勾徽标，动作停
    paintFace(box, 'reviewer', 'done', c);
    assert.deepEqual([svg.dataset.face, svg.dataset.expression, svg.dataset.result, svg.dataset.motion, box._stop,
      svg.style.getPropertyValue('--fl-face-x')], ['done', 'happy', 'done', 'idle', null, '0px']);
    // 停止：等待的表情 + 方块徽标；失败：难过的脸，还会动
    paintFace(box, 'reviewer', 'stopped', c);
    assert.deepEqual([svg.dataset.expression, svg.dataset.result, box._stop], ['dots', 'stopped', null]);
    paintFace(box, 'reviewer', 'failed', c);
    assert.deepEqual([svg.dataset.expression, svg.dataset.result, typeof box._stop], ['sad', '', 'function']);
    // 等待：三个点波动
    paintFace(box, 'reviewer', 'waiting', c);
    assert.deepEqual([svg.dataset.expression, svg.dataset.face, typeof box._stop], ['dots', 'waiting', 'function']);
    box._stop();
    box.remove();
    // 对照一：做完不算定格——还会动
    const lively = await mutant("const STILLS = { done: 1, stopped: 1 };", "const STILLS = { stopped: 1 };");
    const b2 = lively.faceNode('reviewer', 'done', ctx());
    assert.equal(typeof b2._stop, 'function', '对照自己失效了：做完不算定格时它还会动');
    // 对照二：状态没变也重起动作
    const restart = await mutant("  if (same && !!box._stop === live) return;\n", "");
    const b3 = restart.faceNode('reviewer', 'running', ctx());
    const was = b3._stop;
    restart.paintFace(b3, 'reviewer', 'running', ctx());
    assert.notEqual(b3._stop, was, '对照自己失效了：每回都重起时停止函数换了新的');
    b3._stop();
    // 对照三：徽标不看是不是定格的状态
    const noBadge = await mutant("  svg.dataset.result = STILLS[status] ? status : '';\n", "  svg.dataset.result = '';\n");
    assert.equal(noBadge.faceNode('reviewer', 'done', ctx()).firstChild.dataset.result, '', '前提：变异体做完没有徽标');
    assert.equal(noBadge.faceNode('reviewer', 'stopped', ctx()).firstChild.dataset.result, '',
      '对照自己失效了：不写徽标时停止的那张也没有');
  } finally { mock.reset(); }
});

test('不该动的一次都不排：「减少动画」只换表情；销毁信号已经作废；这一行被摘掉了，轮到它动的那一拍自己收摊', async () => {
  inClock();
  try {
    const c = ctx();
    // 系统设了「减少动画」：只换表情，一次都不排
    const still = faceNode('reviewer', 'running', ctx({ still: true }));
    assert.deepEqual([still._stop, still.firstChild.dataset.expression, still.firstChild.dataset.face], [undefined, 'pill', 'running']);
    // 销毁信号已经作废：同样一次都不排
    const dead = new AbortController();
    dead.abort();
    const gone = faceNode('reviewer', 'running', ctx({ signal: dead.signal }));
    mock.timers.tick(5000);
    assert.equal(gone.firstChild.dataset.motion, undefined, '一次动作都没有');
    // 这一行被从树上摘掉了：没人再来停它，轮到它动的那一拍自己收摊
    const lost = faceNode('reviewer', 'running', c);
    doc.body.appendChild(lost);
    lost.remove();
    mock.timers.tick(2100);
    assert.equal(lost.firstChild.dataset.motion, 'idle');
    // 留在页面上的那张照样动（对照的前提：同一口气里假定时器是走着的）
    const kept = faceNode('reviewer', 'running', c);
    doc.body.appendChild(kept);
    mock.timers.tick(2100);
    assert.equal(kept.firstChild.dataset.motion, 'blink', '挂在页面上的：2.1 秒后眨眼');
    kept._stop();
    kept.remove();
    // 对照：「减少动画」照样排动作
    const busy = await mutant("  const live = !STILLS[status] && !(ctx && ctx.still);\n", "  const live = !STILLS[status];\n");
    const b = busy.faceNode('reviewer', 'running', ctx({ still: true }));
    assert.equal(typeof b._stop, 'function', '对照自己失效了：不看「减少动画」时它排了动作');
    b._stop();
  } finally { mock.reset(); }
});

test('卸载时停掉：这张脸别再动了', () => {
  inClock();
  try {
    const box = faceNode('reviewer', 'running', ctx());
    doc.body.appendChild(box);
    assert.equal(typeof box._stop, 'function');
    faceStop(box);
    assert.equal(box._stop, null, '停了之后没有待执行的定时器');
    mock.timers.tick(5000);
    assert.equal(box.firstChild.dataset.motion, 'idle');
    faceStop(doc.createElement('span'));                  // 没画过的壳：不出错
    faceStop(faceNode('reviewer', 'done', ctx()));         // 本来就不动的：不出错
  } finally { mock.reset(); }
});

test('头像交给 React 的对象必须是同一个引用（否则每次重渲染都重写 innerHTML，把 paintFace 写的机身色抹掉、脸变黑）', () => {
  const src = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/items.jsx'), 'utf8').replace(/\r\n/g, '\n');
  const built = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/items.js'), 'utf8').replace(/\r\n/g, '\n');
  assert.ok(src.includes('const FACE_HTML_OBJ = { __html: FACE_HTML };'), '源里：模块级的常量对象');
  assert.equal((src.match(/dangerouslySetInnerHTML=\{\{ __html: FACE_HTML \}\}/g) || []).length, 0, '源里：不再内联新对象');
  assert.ok(src.includes('dangerouslySetInnerHTML={FACE_HTML_OBJ}'), '源里：Face 用的是那个常量');
  assert.ok(built.includes('dangerouslySetInnerHTML: FACE_HTML_OBJ'), '转译产物里：Face 用的是那个常量');
  assert.equal((built.match(/__html: FACE_HTML\b/g) || []).length, 1, '转译产物里：整个模块只在一处造这个对象');
  // 真正的行为（重渲染之后 svg 上的机身色还在）要真浏览器里看：这里钉的是写法——写法一改回内联对象就红
});
