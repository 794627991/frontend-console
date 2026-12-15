// AI 浏览器按会话分流（用户实测「并行会话开起AI浏览器，在本会话弹出来了」）：后端推来的两条指令帧带着发起
// 会话的会话号，前端 open(sid) / op(d) 发现发起的不是当前会话（_fromOther）时，只建后台态的舞台（近乎透明、
// 不吃鼠标，操作与截图照常）——不切页、不在别人正看着的那个会话的分屏里建面板；发起的是当前会话、或认不出
// 是谁发起的（帧不带会话号）时照旧：切到 AI 会话页、展开分屏、建面板。
//
// 做法同 ai-browser-scale.test.mjs：从真实的 ai-browser.js 里切出 _fromOther / open / op 三段放进函数上下文
// 真的执行，碰界面的依赖换成只记调用的替身（调用了什么、什么顺序，就是这两条指令的全部可见效果）。每条带
// 变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/ai-browser.js'), 'utf8').replace(/\r\n/g, '\n');

/** 从 sig 那一行起、到其后第一个顶格 `}`（含）为止。 */
function cut(sig) {
  const a = SRC.indexOf(sig);
  assert.ok(a >= 0, 'ai-browser.js 里找不到 ' + sig);
  return SRC.slice(a, SRC.indexOf('\n}\n', a) + 3);
}

const BODY = [
  'const AIBR_TID = "__aibr__";',
  cut('function _fromOther(sid) {'),
  cut('function open(sid) {'),
  cut('function op(d) {'),
].join('\n');

/** 一个只记调用的现场：who 是「用户正在看的会话号」，body 是被测源码（变异对照传坏版）。
 *  舞台替身在 _ensureStage 里建成 isConnected 的常驻节点，与真实现「只建一次、不在 DOM 里搬家」一致。 */
function rig(who, body = BODY) {
  const log = [];
  const _S = {
    stage: null, front: false, scale: 1,
    cursor: { style: { transform: '' }, classList: { add: (c) => log.push(['cursor', c]) } },
    fx: { appendChild: (n) => log.push(['fx', n && n.className]) },
  };
  const deps = {
    _HG: { sid: who },
    shell: { available: true, has: (k) => k === 'aiBrowserAttach' },
    buildClaudeHarnessTab: () => log.push(['tab']),
    _ensurePane: () => { log.push(['pane']); return true; },
    _sub: { tabs: {}, manual: false },
    _subShow: (tid, user) => log.push(['show', tid, user]),
    _subActivate: (tid) => log.push(['act', tid]),
    _ensureStage: () => { log.push(['stage']); _S.stage = _S.stage || { isConnected: true }; },
    _teardownStage: () => {},
    _attach: (b) => log.push(['attach', b]),
    _queueSync: () => log.push(['sync']),
    _touchReap: () => log.push(['reap']),
    _status: (m) => log.push(['status', m]),
    _warn: (m) => log.push(['warn', m]),
    _ripple: (x, y) => log.push(['ripple', x, y]),
    _shortUrl: (u) => u,
    _S,
  };
  const api = new Function(...Object.keys(deps), body + '\nreturn { fromOther: _fromOther, open, op };')(...Object.values(deps));
  return { ...api, log, _S };
}

test('当前会话的 AI 开浏览器：照旧——建舞台、切到 AI 会话页、展开分屏建面板、登记', () => {
  const r = rig('mine');
  r.open('mine');
  assert.deepEqual(r.log, [
    ['stage'], ['tab'], ['pane'], ['show', '__aibr__', false], ['act', '__aibr__'],
    ['attach', true], ['sync'],
  ], '展开链一步不少：切页在前、登记在后');
  // 帧不带会话号（后端认不出是谁发起的，比如请求来自别的工具里的同一个 MCP）算「是」：照旧展开
  const noSid = rig('mine');
  noSid.open(undefined);
  assert.ok(noSid.log.some((x) => x[0] === 'tab'), '认不出发起者的照旧切页');
  assert.ok(noSid.log.some((x) => x[0] === 'pane'));
});

test('别的会话的 AI 开浏览器：只建后台态的舞台——不切页、不建面板、不展开', () => {
  const r = rig('mine');
  r.open('other');
  assert.deepEqual(r.log, [['stage'], ['attach', true], ['sync'], ['reap']],
    '舞台照建、登记与同步照做（后台态兜着操作与截图），页与分屏一动不动');
  // 变异对照：判据恒假——并行会话的浏览器弹到用户正看着的会话上（实测的毛病复现）
  const bad = BODY.replace('return !!(sid && sid !== _HG.sid);', 'return false;');
  assert.notEqual(bad, BODY, '变异一没有命中');
  const b = rig('mine', bad);
  b.open('other');
  assert.ok(b.log.some((x) => x[0] === 'tab') && b.log.some((x) => x[0] === 'pane'), '变异体：切页了、建面板了');
  // 变异对照：判据恒真——自己的会话也不展开，浏览器永远见不着
  const worse = BODY.replace('return !!(sid && sid !== _HG.sid);', 'return true;');
  assert.notEqual(worse, BODY, '变异二没有命中');
  const w = rig('mine', worse);
  w.open('mine');
  assert.ok(!w.log.some((x) => x[0] === 'tab'), '变异体：自己的会话也被当成别人的');
});

test('停在欢迎页（没有当前会话）：带会话号的帧都是别的会话的——只建后台舞台，不把人从欢迎页切走', () => {
  // 启动就停在欢迎页、不自动选中会话：这时候没有「用户正在对话的 AI」，后台会话 / 团队成员的 AI
  // 一开浏览器，不该把人拽进 AI 会话页、展开分屏
  for (const nobody of [null, '']) {
    const r = rig(nobody);
    r.open('some-session');
    assert.equal(r.fromOther('some-session'), true, '当前没有会话：带会话号的就是别人的');
    assert.deepEqual(r.log, [['stage'], ['attach', true], ['sync'], ['reap']], '只建后台态的舞台');
    r.op({ sid: 'some-session', op: 'click', x: 10, y: 20, label: '按钮' });
    assert.ok(!r.log.some((x) => x[0] === 'pane' || x[0] === 'tab'), '不切页、不建面板');
    assert.ok(r.log.some((x) => x[0] === 'status'), '操作指示照画');
    // 帧不带会话号（后端认不出是谁发起的）照旧当自己的
    const unknown = rig(nobody);
    unknown.open(undefined);
    assert.equal(unknown.fromOther(undefined), false);
    assert.ok(unknown.log.some((x) => x[0] === 'tab'), '认不出发起者的照旧切页');
  }
  // 对照：旧判据（当前没有会话时判不出别人）——欢迎页上照样切页、建面板
  const old = BODY.replace('return !!(sid && sid !== _HG.sid);', 'return !!(sid && _HG.sid && sid !== _HG.sid);');
  assert.notEqual(old, BODY, '变异没有命中');
  const o = rig(null, old);
  o.open('some-session');
  assert.ok(o.log.some((x) => x[0] === 'tab') && o.log.some((x) => x[0] === 'pane'), '旧判据：被拽进了 AI 会话页');
});

test('别的会话的 AI 操作浏览器：光标、状态条照画，分屏占位框不往当前会话的分屏里建', () => {
  // 舞台已在（不触发 open）：面板只建在发起的那个会话上
  const r = rig('mine');
  r._S.stage = { isConnected: true };
  r.op({ sid: 'other', op: 'click', x: 10, y: 20, label: '按钮' });
  assert.deepEqual(r.log, [['cursor', 'on'], ['ripple', 10, 20], ['status', '点击 按钮'], ['sync'], ['reap']],
    '没有 pane：别人的操作不在我的分屏里添「AI 浏览器」标签');
  assert.equal(r._S.cursor.style.transform, 'translate(10px,20px) scale(var(--aibr-ik, 1))', '光标照移');
  // 同一画面换成当前会话发起的：面板可能被切会话清场，照建
  const own = rig('mine');
  own._S.stage = { isConnected: true };
  own.op({ sid: 'mine', op: 'click', x: 10, y: 20, label: '按钮' });
  assert.deepEqual(own.log, [['pane'], ['cursor', 'on'], ['ripple', 10, 20], ['status', '点击 按钮'], ['sync'], ['reap']]);
  // 变异对照：面板分流没了——别人的操作也往当前分屏里建面板
  const bad = BODY.replace('if (!_fromOther(d.sid)) {\n    try { _ensurePane();', 'if (true) {\n    try { _ensurePane();');
  assert.notEqual(bad, BODY, '变异三没有命中');
  const b = rig('mine', bad);
  b._S.stage = { isConnected: true };
  b.op({ sid: 'other', op: 'click', x: 1, y: 2, label: 'x' });
  assert.ok(b.log.some((x) => x[0] === 'pane'), '变异体：别人的操作在我的分屏里建了面板');
});

test('舞台不在时 op 自己展开（展开请求可能丢在断线期间）：别的会话发起的也只建后台态', () => {
  const r = rig('mine');
  r.op({ sid: 'other', op: 'navigate', text: 'https://x' });
  assert.deepEqual(r.log.slice(0, 3), [['stage'], ['attach', true], ['sync']], '经 open 的分流走后台态');
  assert.ok(!r.log.some((x) => x[0] === 'tab'), '不切页');
  assert.ok(!r.log.some((x) => x[0] === 'pane'), '不建面板');
  assert.ok(r.log.some((x) => x[0] === 'status' && /正在打开/.test(x[1])), '操作指示照画');
});

test('状态条的操作提示：快照、悬停、滚动、选下拉项、拖动各写各的；不认识的写「操作中…」', () => {
  const say = (d, body = BODY) => {
    const r = rig('mine', body);
    r._S.stage = { isConnected: true };
    r.op(Object.assign({ sid: 'mine' }, d));
    return (r.log.find((x) => x[0] === 'status') || [])[1];
  };
  assert.equal(say({ op: 'snapshot' }), '读取页面结构');
  assert.equal(say({ op: 'hover', label: '菜单按钮' }), '悬停 菜单按钮');
  assert.equal(say({ op: 'scroll', label: '结果列表' }), '滚动到 结果列表');
  assert.equal(say({ op: 'scroll' }), '滚动页面', '按坐标滚的没有目标，写滚动页面');
  assert.equal(say({ op: 'select', label: '产地', text: '苹果' }), '选择 苹果');
  // 拖动的帧只带坐标（后端没取起点的名字）：不写成「拖动 」后面空着
  assert.equal(say({ op: 'drag', x: 1, y: 2 }), '拖动元素');
  // 旧有的照旧；不认识的（包括已退役的 dom）落到「操作中…」
  assert.equal(say({ op: 'type', label: '搜索框', text: '关键词' }), '向 搜索框 输入：关键词');
  assert.equal(say({ op: 'whatever' }), '操作中…');
  assert.equal(say({ op: 'dom', text: '.x' }), '操作中…');
  // 变异对照：拿掉滚动那一支，按引用滚的不再写「滚动到 …」
  const bad = BODY.replace("  else if (d.op === 'scroll') msg = label ? '滚动到 ' + label : '滚动页面';\n", '');
  assert.notEqual(bad, BODY, '变异没有命中');
  assert.equal(say({ op: 'scroll', label: '结果列表' }, bad), '操作中…');
});
