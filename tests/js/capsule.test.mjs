// 会话动态胶囊：消息流右上角那颗，React 画、视图模型是纯函数、重画靠事件驱动。
// 分三层测，每条带变异对照（改坏的那一份用 loadSource 现加载或切出切段用 run 跑，不落盘、不改真实文件，对照必须真的红）：
//   · capsule/model.js 的纯函数：runChains（子代理一链一档、按最新事件定运行态、平局 done 优先）、bgShellsLive
//     （在飞的后台命令）、capsuleView（状态词、摘要轮换、上下文百分比、open/attn/ticking；不画耗时）——直接加载逐个钉；
//     固定的 now 传进去，不碰 Date.now()
//   · 接线：capsuleDirty 给仓库里的 capsuleRev 加一（从 panel.js 切出那段真跑）、renderSideStatus 末尾与
//     agentHost().paint 都记这一拍、main.js 的 capsuleClick 四分支（切段真跑，替身记调用）、subOpen/subActive
//     的写入点与读点（源码钉：写入计数 + 变异对照）
//   · 组件：capsule/capsule.jsx 的 Capsule（测转译产物 capsule.js）对着样本渲染成 HTML 串（helpers/react-server.mjs）；
//     时钟只在 ticking 时起是挂载后才跑的行为，渲染器够不着——工程里没有真跑 effect 的先例（全仓库测试没有
//     react-dom/client），钉源码并说明
// 只依赖 Node 内置模块，不写盘、不联网、不碰界面。
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadSource, web } from './helpers/load-web.mjs';
import { cut, mutant, readWeb, run } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const M = await web('harness/capsule/model.js');
const { createElement } = await import('react');
const render = await serverRenderer();
const { createStore } = await web('core/store.js');
const CAPS = await web('harness/capsule/capsule.js');

const MODEL_SRC = readWeb('harness/capsule/model.js').replace(/\r\n/g, '\n');
const CAPS_JSX = readWeb('harness/capsule/capsule.jsx').replace(/\r\n/g, '\n');
const CAPS_JS = readWeb('harness/capsule/capsule.js').replace(/\r\n/g, '\n');
const PANEL = readWeb('harness/panel.js').replace(/\r\n/g, '\n');
const MAIN = readWeb('harness/main.js').replace(/\r\n/g, '\n');
const SUBPANE = readWeb('harness/subpane.js').replace(/\r\n/g, '\n');

/** 改坏 model.js 一处再加载（变异对照用）；没命中就说明对照自己失效了。 */
const badModel = async (from, to) =>
  loadSource(mutant(MODEL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/capsule/model.js');
/** 改坏转译产物 capsule.js 一处再加载（组件画法的对照）。 */
const badCaps = async (from, to) =>
  loadSource(mutant(CAPS_JS, from, to) + '\n// ' + Math.random() + '\n', 'harness/capsule/capsule.js');

const NOW = 5000;
const AG = (over) => Object.assign({ type: 'executor', t0: 1000, done: false }, over);
/** capsuleView 的输入样板：字段与 panel.js 的 capsuleView 凑的那份一致。 */
const INP = (over) => Object.assign({
  busy: false, alive: true, sid: 's1', agents: {}, sessions: [],
  compacting: false, compactSid: null, compactBase: 90,
  ctxLive: null, ctxMemOk: false, ctxMemUsed: 0, ctxMemMax: 0,
  paneOpen: false, dynActive: false, labels: { executor: '执行器' },
}, over);

// ---- capsule/model.js：runChains ----

test('runChains：一链一档——同代理的派发键与续派键（SendMessage 包装 tid）只算一条（用户实锤「胶囊又显示 8 个」）', async () => {
  const agents = {
    a: AG({ agentId: 'A1', taskId: 'T1', t0: 1000 }),
    b: AG({ agentId: 'A2', taskId: 'T1', t0: 2000, sendAt: 3000 }),   // 同链的续派档
    c: AG({ agentId: 'B1', t0: 1500 }),
  };
  const out = M.runChains(agents);
  assert.deepEqual(out.map((a) => a.agentId).sort(), ['A2', 'B1'], 'T1 的两档并成一条（按最新事件取续派档）；B1 单独一条');
  assert.equal(M.runChains({ x: AG({ t0: 1 }) }).length, 1, '没有链键：退回遍历键本身');
  assert.deepEqual(M.runChains(null), [], '没有档案：空');
  assert.deepEqual(M.runChains({ a: null, b: AG({ t0: 1 }) }).map((a) => a.t0), [1], '空档跳过');
  // 对照：链键退回遍历键——同链翻倍
  const bad = await badModel('const cid = a.taskId || a.agentId || k;', 'const cid = k;');
  assert.equal(bad.runChains(agents).length, 3, '变异体：一链两档数成两条');
});

test('runChains：同链多档按最新的生命周期事件定运行态（含 sendAt），不能先到先占（用户实锤「子代理明明结束了，胶囊还显示」）', async () => {
  assert.deepEqual(M.runChains({
    a: AG({ taskId: 'T1', t0: 1000, done: false }),                       // 残留档先被遍历到
    b: AG({ taskId: 'T1', t0: 2000, done: true, doneAt: 5000 }),          // 带着终态的那一份
  }), [], '终档的事件时刻更晚：链按它判死');
  const alive = M.runChains({
    a: AG({ taskId: 'T1', t0: 1000, done: true, doneAt: 5000 }),          // 先前被收成 done 的那一档
    b: AG({ taskId: 'T1', t0: 1000, sendAt: 9000, done: false }),         // 续派就地复活原档（只写 sendAt）
  });
  assert.equal(alive.length, 1, 'sendAt 必须算进事件时刻：复活的那档赢');
  // 对照一：sendAt 不算事件——复活的链被误判成已结束
  const noSend = await badModel('const at = Math.max(a.doneAt || 0, a.t0 || 0, a.sendAt || 0);',
    'const at = Math.max(a.doneAt || 0, a.t0 || 0);');
  assert.deepEqual(noSend.runChains({
    a: AG({ taskId: 'T1', t0: 1000, done: true, doneAt: 5000 }),
    b: AG({ taskId: 'T1', t0: 1000, sendAt: 9000, done: false }),
  }), [], '变异体：复活档输给 done 档');
  // 对照二：只取 max(doneAt, t0) 的旧写法也判死
  const oldWay = await badModel('const at = Math.max(a.doneAt || 0, a.t0 || 0, a.sendAt || 0);',
    'const at = Math.max(a.doneAt || 0, a.t0 || 0, 0);');
  assert.deepEqual(oldWay.runChains({
    a: AG({ taskId: 'T1', t0: 1000, done: true, doneAt: 5000 }),
    b: AG({ taskId: 'T1', t0: 1000, sendAt: 9000, done: false }),
  }), [], '变异体：同上，链被误判成已结束');
});

test('runChains：平局 done 优先（终态档的 doneAt 可能是 0，不靠键序碰运气）', async () => {
  assert.deepEqual(M.runChains({
    a: AG({ taskId: 'T1', t0: 5000, done: false }),
    b: AG({ taskId: 'T1', t0: 5000, done: true }),
  }), [], '事件时刻相同：done 的赢，链判死');
  // 对照：平局不认 done——先到的活档占住链
  const noTie = await badModel('if (!prev || at > prev.at || (at === prev.at && !!a.done && !prev.a.done)) best.set(cid, { a, at });',
    'if (!prev || at > prev.at) best.set(cid, { a, at });');
  assert.equal(noTie.runChains({
    a: AG({ taskId: 'T1', t0: 5000, done: false }),
    b: AG({ taskId: 'T1', t0: 5000, done: true }),
  }).length, 1, '变异体：平局时先到的活档赢');
});

// ---- capsule/model.js：bgShellsLive ----

test('bgShellsLive：只看当前会话，起点取最早那条，没有在飞返回 null', async () => {
  const sessions = [
    { sid: 's0', bg_shells: [{ t0: 1000 }] },            // 别的会话：不算
    { sid: 's1', bg_shells: [{ t0: 4000 }, { t0: 2000 }] },
  ];
  const live = M.bgShellsLive(sessions, 's1', NOW);
  assert.deepEqual([live.n, live.t0], [2, 2000], '条数与最早起点');
  assert.deepEqual(live.list, sessions[1].bg_shells, '整份清单交出去');
  assert.equal(M.bgShellsLive(sessions, 's0', NOW).n, 1, '点名别的会话：取那个会话的');
  assert.equal(M.bgShellsLive(sessions, '没有的', NOW), null);
  assert.equal(M.bgShellsLive([{ sid: 's1' }], 's1', NOW), null, '没有 bg_shells 字段：null');
  assert.equal(M.bgShellsLive([{ sid: 's1', bg_shells: [] }], 's1', NOW), null, '空清单：null');
  assert.equal(M.bgShellsLive([{ sid: 's1', bg_shells: [{ cmd: 'x' }] }], 's1', NOW).t0, NOW, '起点全缺：退到 now');
  // 对照：起点取成了最晚那条
  const bad = await badModel('if (t > 0 && t < t0) t0 = t;', 'if (t > 0 && (t0 === Infinity || t > t0)) t0 = t;');
  assert.equal(bad.bgShellsLive(sessions, 's1', NOW).t0, 4000, '变异体：起点成了最晚的');
});

// ---- capsule/model.js：capsuleView ----

test('capsuleView：状态词的每一种；压缩只认本会话', async () => {
  const st = (over) => M.capsuleView(INP(over), NOW).state;
  assert.equal(st({ compacting: true, compactSid: 's1' }), '压缩中');
  assert.equal(st({ compacting: true, compactSid: '别的' }), '就绪', '压缩只认本会话的');
  assert.equal(st({ busy: true, agents: { a: AG() } }), '子代理执行中');
  assert.equal(st({ busy: true }), '回复中');
  assert.equal(st({ agents: { a: AG() } }), '子代理后台执行中');
  assert.equal(st({ sessions: [{ sid: 's1', bg_shells: [{ t0: 4000 }, { t0: 4500 }] }] }), '2 个后台命令');
  assert.equal(st({ sid: null }), '新会话');
  assert.equal(st({}), '就绪');
  assert.equal(st({ alive: false }), '待命');
  // 对照：压缩不看会话、忙而子代理的词串了
  const bad = await badModel('if (inp.compacting && inp.compactSid === inp.sid) state = \'压缩中\';',
    'if (inp.compacting) state = \'压缩中\';');
  assert.equal(bad.capsuleView(INP({ compacting: true, compactSid: '别的' }), NOW).state, '压缩中', '变异体：别的会话的压缩也报');
  const bad2 = await badModel("else if (inp.busy && agRun) state = '子代理执行中';", "else if (inp.busy && agRun) state = '回复中';");
  assert.equal(bad2.capsuleView(INP({ busy: true, agents: { a: AG() } }), NOW).state, '回复中', '变异体：词串了');
});

test('capsuleView：胶囊不画耗时（用户令「这个时间已经不准了……只显示基础状态即可，计时不要了」）——什么时候都没有 dur', async () => {
  for (const [label, over] of [['回合在跑', { busy: true }], ['子代理在跑', { agents: { a: AG({ t0: 3000 }) } }],
    ['后台命令在跑', { sessions: [{ sid: 's1', bg_shells: [{ t0: 4500 }, { t0: 4200 }] }] }], ['空着', {}]]) {
    const v = M.capsuleView(INP(over), NOW);
    assert.equal('dur' in v, false, label + '：视图模型不再产出 dur');
    assert.equal(typeof v.dur, 'undefined');
  }
  // ticking 只管摘要轮换 / 溢出滚动 / 后台命令的「已运行」提示——回合在跑而没子代理没后台命令时不起秒表（原先靠计时起）
  assert.equal(M.capsuleView(INP({ busy: true }), NOW).ticking, false, '只有回合在跑：不起每秒一拍');
  assert.equal(M.capsuleView(INP({ agents: { a: AG() } }), NOW).ticking, true, '子代理在跑：摘要要轮换');
  assert.equal(M.capsuleView(INP({ sessions: [{ sid: 's1', bg_shells: [{ t0: 4500 }] }] }), NOW).ticking, true, '后台命令在跑：提示里有已运行');
  // 对照：把 dur 加回来——行为断言必须红
  const bad = await badModel("run, state, ag, ctx,", "run, state, dur: '', ag, ctx,");
  assert.equal('dur' in bad.capsuleView(INP({ busy: true }), NOW), true, '变异体：dur 被加回来');
});

test('capsuleView：摘要——运行数加一条按 4 秒轮换的动作、悬浮提示列全量；没有子代理时让给最新的后台命令', async () => {
  const agents = { a: AG({ t0: 1000, desc: '正在读文件 read_me.md 的第三段' }), b: AG({ t0: 3000, desc: '正在跑单元测试' }) };
  const v0 = M.capsuleView(INP({ agents }), 0);
  assert.deepEqual([v0.ag.text, v0.ag.title],
    ['✦2 正在读文件 read_me.md 的第三段', '· 执行器：正在读文件 read_me.md 的第三段\n· 执行器：正在跑单元测试\n点击打开任务管理'],
    '悬浮提示全量带类型与动作；点开的是任务管理（不再有实况分屏）');
  assert.equal(M.capsuleView(INP({ agents }), NOW).ag.text, '✦2 正在跑单元测试', '轮换：5000ms 落在第二条');
  assert.equal(M.capsuleView(INP({ agents }), 8000).ag.text, '✦2 正在读文件 read_me.md 的第三段', '轮换：8000ms 轮回第一条');
  assert.equal(M.capsuleView(INP({ agents: { a: AG({ desc: '' }) } }), NOW).ag.text, '✦1 执行器', '动作摘要空着：用类型名');
  const vBg = M.capsuleView(INP({ sessions: [{ sid: 's1', bg_shells: [{ t0: 4000, desc: '前面那条' }, { t0: 4500, cmd: 'npm run build --watch' }] }] }), NOW);
  assert.deepEqual([vBg.ag.text, vBg.ag.title],
    ['· npm run build --watch', '· 前面那条（已运行 1s）\n· npm run build --watch（已运行 1s）'],
    '后台命令：摘要取最新一条，悬浮提示全量带已运行');
  // 对照：轮换没了，永远第一条
  const bad = await badModel('const last = list[Math.floor(now / AG_TURN_MS) % list.length] || {};', 'const last = list[0] || {};');
  assert.equal(bad.capsuleView(INP({ agents }), NOW).ag.text, '✦2 正在读文件 read_me.md 的第三段', '变异体：不轮换');
});

test('capsuleView：上下文百分比——忙时读圆环、不忙读记忆、分母不可溯源不画；显示 floor、判色 round', async () => {
  // 忙：圆环上的真值优先（实时链每一拍写真值；记忆最多落后一个轮询周期）
  const busy = M.capsuleView(INP({ busy: true, ctxLive: { used: 795000, max: 1000000 }, ctxMemOk: true, ctxMemUsed: 100000, ctxMemMax: 1000000 }), NOW).ctx;
  assert.deepEqual([busy.text, busy.warn], ['79%', true], '79.5%：显示 floor 成 79，判色 round 到 80 线');
  // 不忙：读记忆
  const mem = M.capsuleView(INP({ ctxMemOk: true, ctxMemUsed: 795000, ctxMemMax: 1000000 }), NOW).ctx;
  assert.deepEqual([mem.text, mem.warn], ['79%', true]);
  // 分母不可溯源（旧版本按模型名猜的没有依据）：不画——回落 256K 会把 500K 会话的 400K 显示成 100%
  const noDenom = M.capsuleView(INP({ ctxMemOk: false, ctxMemUsed: 400000, ctxMemMax: 500000 }), NOW).ctx;
  assert.deepEqual([noDenom.text, noDenom.warn], ['', false]);
  // 压缩线跟着方案走：base 75 → 预警线 70
  const low = M.capsuleView(INP({ compactBase: 75, ctxMemOk: true, ctxMemUsed: 704000, ctxMemMax: 1000000 }), NOW).ctx;
  assert.deepEqual([low.text, low.warn], ['70%', true], '70.4%：显示 70，判色 70 线亮');
  assert.equal(M.capsuleView(INP({ compactBase: 75, ctxMemOk: true, ctxMemUsed: 690000, ctxMemMax: 1000000 }), NOW).ctx.warn, false);
  assert.deepEqual([M.capsuleView(INP({ sid: null }), NOW).ctx.text, M.capsuleView(INP({ busy: true }), NOW).ctx.text], ['', ''],
    '新会话与没有读数：不画');
  // 对照：忙时不认圆环、退回记忆——「环 18% / 胶囊 10%」的老毛病回来
  const bad = await badModel('const live = inp.busy ? (inp.ctxLive || null) : null;', 'const live = null;');
  assert.equal(bad.capsuleView(INP({ busy: true, ctxLive: { used: 795000, max: 1000000 }, ctxMemOk: true, ctxMemUsed: 100000, ctxMemMax: 1000000 }), NOW).ctx.text,
    '10%', '变异体：忙时也读记忆');
  // 对照：显示用了 round——「胶囊橙 80%、圆环蓝 80%」的错档回来
  const bad2 = await badModel('ctx.text = Math.floor(p) + \'%\';', 'ctx.text = Math.round(p) + \'%\';');
  assert.equal(bad2.capsuleView(INP({ ctxMemOk: true, ctxMemUsed: 795000, ctxMemMax: 1000000 }), NOW).ctx.text, '80%',
    '变异体：79.5% 显示成 80%');
});

test('capsuleView：open 按「分屏开且任务管理激活」派生；attn 是「有东西在跑、分屏却没开」；ticking 跟子智能体或后台任务', async () => {
  const v = (over) => M.capsuleView(INP(over), NOW);
  assert.deepEqual([v({ paneOpen: true, taskActive: true }).open, v({ paneOpen: true }).open, v({ taskActive: true }).open],
    [true, false, false], '分屏开着且激活的是任务管理才染边；开着但在别的 tab、没开却说激活，都不染');
  // 对照：open 只看分屏开——在别的 tab 时胶囊也染边，用户看不出再点是「切回」还是「收起」
  const badOpen = await badModel('open: paneOpen && !!inp.taskActive,', 'open: paneOpen,');
  assert.equal(badOpen.capsuleView(INP({ paneOpen: true }), NOW).open, true, '变异体：分屏开着就染边');
  assert.equal(v({ agents: { a: AG() } }).attn, true, '子代理在跑、分屏没开：脉冲提醒');
  assert.equal(v({ agents: { a: AG() }, paneOpen: true }).attn, false, '分屏开着：不提醒');
  assert.equal(v({ sessions: [{ sid: 's1', bg_shells: [{ t0: 4000 }] }] }).attn, true, '后台命令同样提醒');
  assert.equal(v({ busy: true }).run, true);
  assert.deepEqual([v({ agents: { a: AG() } }).ticking, v({}).ticking], [true, false], 'ticking = 有子代理或后台命令在跑（摘要轮换 / 已运行提示），组件据此每秒来要一次');
  assert.equal(v({ busy: true }).ticking, false, '只有回合在跑而没子代理没后台命令：不起拍（胶囊不画耗时了）');
  // 对照：提醒反过来
  const bad = await badModel('attn: (agRun || !!bgSh) && !paneOpen,', 'attn: (agRun || !!bgSh) && paneOpen,');
  assert.equal(bad.capsuleView(INP({ agents: { a: AG() } }), NOW).attn, false, '变异体：该提醒的不提醒');
});

test('「等待协作回传」不在胶囊的视图模型里（全前端没有谁产出协作转交线，这个状态一直显示不出来）', async () => {
  const states = [
    M.capsuleView(INP({ compacting: true, compactSid: 's1' }), NOW),
    M.capsuleView(INP({ busy: true, agents: { a: AG() } }), NOW),
    M.capsuleView(INP({ busy: true }), NOW),
    M.capsuleView(INP({ agents: { a: AG() } }), NOW),
    M.capsuleView(INP({ sessions: [{ sid: 's1', bg_shells: [{ t0: 4000 }] }] }), NOW),
    M.capsuleView(INP({ sid: null }), NOW),
    M.capsuleView(INP({}), NOW),
    M.capsuleView(INP({ alive: false }), NOW),
  ].map((v) => v.state);
  assert.ok(!states.includes('等待协作回传'), '每一种状态里都没有它：' + states.join(' / '));
  assert.equal(new Set(states).size, states.length, '顺带：八种状态词各不相同');
  assert.ok(!MODEL_SRC.includes('等待协作回传'), '视图模型里没有这个词，不作为状态产出');
  assert.ok(!CAPS_JSX.includes('等待协作回传'), '组件里没有这个词');
  assert.ok(!CAPS_JSX.includes('wait'), '胶囊的样子类里没有 wait');
  // 对照：视图模型里塞回这个状态——行为断言必须红
  const bad = await badModel("else state = '待命';", "else state = '等待协作回传';");
  assert.equal(bad.capsuleView(INP({ alive: false }), NOW).state, '等待协作回传', '变异体：待命被换成了等待协作回传');
});

// ---- 接线：capsuleDirty / renderSideStatus / agentHost().paint ----

test('capsuleDirty：给仓库里的 capsuleRev 加一——原先直接重画胶囊的地方现在都改成记这一拍', () => {
  const dirty = (src) => {
    const calls = [];
    run(cut(src, 'function capsuleDirty() {', '\n  }'),
      { _UI: { get: () => ({ capsuleRev: 7 }), set: (p) => calls.push(p) } }, 'capsuleDirty();');
    return calls;
  };
  assert.deepEqual(dirty(PANEL), [{ capsuleRev: 8 }], '7 加一成 8（>>> 0 的有符号翻转留给溢出，计数语义就是加一）');
  assert.deepEqual(dirty(mutant(PANEL, 'capsuleRev + 1', 'capsuleRev + 0')), [{ capsuleRev: 7 }], '对照：加零的变异体没加一');
});

test('renderSideStatus 记这一拍；agentHost().paint 经它记拍；直接画胶囊的旧函数退场', () => {
  const pin = (src) => {
    assert.equal((src.match(/try \{ capsuleDirty\(\); \}/g) || []).length, 1, '记拍只有一处：renderSideStatus 里（paint 经它）');
    assert.ok(src.includes('try { capsuleDirty(); } catch(_) {}  // 胶囊与视图同源刷新'), 'renderSideStatus 里的那一拍');
    assert.ok(src.includes('paint() { try { renderSideStatus(); } catch (e) {} },'), '子代理帧到达走 renderSideStatus 记一拍');
    assert.ok(!src.includes('_hgDynCapsulePaint'), '不再直接画胶囊');
  };
  pin(PANEL);
  assert.ok(!MAIN.includes('_hgDynCapsulePaint'), 'main.js 也没有旧画法');
  // 对照：renderSideStatus 里的那一拍被拿掉
  let threw = false;
  try { pin(mutant(PANEL, '    try { capsuleDirty(); } catch(_) {}  // 胶囊与视图同源刷新', '    /* 无 */')); } catch (e) { threw = true; }
  assert.ok(threw, '对照：少了一拍，钉子必须红');
});

// ---- 接线：capsuleClick（从 main.js 切出那段真跑，替身记调用） ----

/** 把 main.js 的 capsuleClick 段切出来真跑；dep 的每个键是它闭包里能直接用的名字，替身把调用都记下来。 */
const fireClick = (src, over = {}) => {
  const calls = [];
  const dep = {
    _HG: Object.assign({ agents: {}, subOpen: false, sid: 'sA' }, over.HG || {}),
    _sub: Object.assign({ active: null, manual: false, tabs: {} }, over.sub || {}),
    nodes: { subPane: { style: { display: over.pane || 'none' } } },
    _subUserOpenMark: (sid, v) => calls.push(['mark', sid, v]),
    _SUB_TEAM: '__team__',
    taskOpen: () => calls.push(['open']),
    capsuleDirty: () => calls.push(['dirty']),
  };
  run(cut(src, 'function capsuleClick() {', '\n  }'), dep, 'capsuleClick();');
  return { calls, HG: dep._HG, sub: dep._sub, pane: dep.nodes.subPane };
};

test('capsuleClick ①③：分屏没开、或开着但在别的 tab（打开文件 / 文档 / 子代理窗格）——都走 taskOpen：展开、补建、激活任务管理、取数；末尾兜底记一拍', () => {
  // ① 分屏没开：展开（taskOpen 一手办完建伪 tab、展开、激活、取数）
  const r1 = fireClick(MAIN, { HG: { subOpen: false }, pane: 'none' });
  assert.deepEqual(r1.calls, [['open'], ['dirty']], '开 + 记一拍');
  // 有运行中的子代理也不再分流去开实况 tab：子智能体列在任务管理面板的分栏里
  const r1b = fireClick(MAIN, { HG: { subOpen: false, agents: { a: { done: false, t0: 10 }, b: { done: false, t0: 20 } } } });
  assert.deepEqual(r1b.calls, [['open'], ['dirty']], '有运行中的子代理也只走 taskOpen');
  // ③ 分屏开着、在别的 tab：切回任务管理（同样经 taskOpen）
  const r3 = fireClick(MAIN, { HG: { subOpen: true }, sub: { active: '__docopen__' } });
  assert.deepEqual(r3.calls, [['open'], ['dirty']], '切回任务管理');
  // 字段说没开、节点却显示着（两边不同步）：认字段，照样开
  const r3b = fireClick(MAIN, { HG: { subOpen: false }, sub: { active: '__team__' }, pane: 'flex' });
  assert.deepEqual(r3b.calls, [['open'], ['dirty']], '开合只认仓库字段，不读节点上的 display');
  // 对照：判据只剩「任务管理激活中」——字段说没开时被当成收起，点不开
  const bad = fireClick(mutant(MAIN, 'if (_HG.subOpen && _sub.active === _SUB_TEAM) {', 'if (_sub.active === _SUB_TEAM) {'),
    { HG: { subOpen: false }, sub: { active: '__team__' }, pane: 'none' });
  assert.deepEqual(bad.calls, [['mark', 'sA', false], ['dirty']], '变异体：该开的没开，记成了收起');
});

test('capsuleClick ②：任务管理激活中再点 → 收起——节点隐掉、subOpen 写回 false、退出手动常开、记关闭意图；末尾兜底记一拍', () => {
  const r2 = fireClick(MAIN, { HG: { subOpen: true, sid: 'sA' }, sub: { active: '__team__', manual: true }, pane: 'flex' });
  assert.equal(r2.pane.style.display, 'none');
  assert.equal(r2.HG.subOpen, false, '收起时把 subOpen 写成 false');
  assert.equal(r2.sub.manual, false, '同 ✕ 语义：手动常开复位');
  assert.deepEqual(r2.calls, [['mark', 'sA', false], ['dirty']], '胶囊二次点击 = 用户收起，记关闭意图；不再有别的动作');
  // 对照一：收起不写 subOpen——胶囊还挂着展开态
  const noWrite = mutant(MAIN, "        if (nodes.subPane) nodes.subPane.style.display = 'none';\n        _HG.subOpen = false;",
    "        if (nodes.subPane) nodes.subPane.style.display = 'none';");
  const nw = fireClick(noWrite, { HG: { subOpen: true, sid: 'sA' }, sub: { active: '__team__' }, pane: 'flex' });
  assert.equal(nw.HG.subOpen, true, '变异体：subOpen 没写回 false');
  // 对照二：收起不复位手动常开——下次自动展开后回合终结会被收走，与用户收起前的状态不一致
  const noManual = mutant(MAIN, "        _HG.subOpen = false;\n        _sub.manual = false;", "        _HG.subOpen = false;");
  const nm = fireClick(noManual, { HG: { subOpen: true, sid: 'sA' }, sub: { active: '__team__', manual: true }, pane: 'flex' });
  assert.equal(nm.sub.manual, true, '变异体：manual 没复位');
  // 对照三：不记关闭意图——切走再切回来又自己弹开
  const noMark = mutant(MAIN, "        try { _subUserOpenMark(_HG.sid, false); } catch (_) {}\n", '');
  assert.notEqual(noMark, MAIN);
  const nk = fireClick(noMark, { HG: { subOpen: true, sid: 'sA' }, sub: { active: '__team__' }, pane: 'flex' });
  assert.deepEqual(nk.calls, [['dirty']], '变异体：关闭意图没记');
});

// ---- 接线：subOpen / subActive 的写入点与读点（源码钉 + 计数对照） ----

test('subOpen / subActive 的写入点对着受管字段，壳外两处读点读的是字段', () => {
  const cnt = (src, re) => (src.match(re) || []).length;
  const pin = (sp, pl, mn) => {
    assert.equal(cnt(sp, /_HG\.subOpen = /g), 3, 'subpane 写 3 处：清场 false、_subShow true、回合终结 false');
    assert.equal(cnt(sp, /_HG\.subActive = /g), 1, 'subpane 只在 active 访问器的 setter 里写 subActive');
    assert.ok(sp.includes('get active() { return _HG.subActive; }'), '读 subActive 的访问器');
    assert.ok(sp.includes('set active(v) { _HG.subActive = v; }'), '写 subActive 的访问器');
    assert.ok(sp.includes('_sub.tabs = {}; _sub.order = []; _sub.active = null; _sub.manual = false;\n    _HG.subOpen = false;'),
      '清场：开合清掉（激活随 _sub.active 写进仓库）');
    assert.ok(sp.includes('_HG.subOpen = true;'), '开');
    assert.ok(sp.includes('if (_sub.active === old) _sub.active = null;'), '逐出时清激活');
    assert.ok(sp.includes('_sub.active = target;'), '切回会话后认领激活');
    assert.ok(sp.includes("if (nodes.subPane && !_sub.manual) { nodes.subPane.style.display = 'none'; _HG.subOpen = false; }"),
      '回合终结收起（手动常开的除外）');
    assert.equal(cnt(pl, /_HG\.subOpen = /g), 1, 'panel 写 1 处：_subDrop 关到不剩');
    assert.equal(cnt(pl, /_HG\.subActive = /g), 0, 'panel 不直接写 subActive（经 _sub.active 访问器）');
    assert.ok(pl.includes('_sub.active = _sub.order[0] || null;'), 'panel 换激活走访问器');
    assert.equal(cnt(mn, /_HG\.subOpen = /g), 2, 'main 写 2 处：✕ 与胶囊点击的收起');
    assert.equal(cnt(mn, /_HG\.subActive = /g), 0, 'main 不直接写激活（走 _subActivate）');
    assert.ok(pl.includes('paneOpen: _HG.subOpen, taskActive: _HG.subActive === _SUB_TEAM,'), '胶囊的样子读字段');
    assert.equal(cnt(mn, /_HG\.subOpen && _sub\.active === _SUB_TEAM/g), 1, 'main.js 的胶囊点击读字段定开合（任务管理激活中才收）');
  };
  pin(SUBPANE, PANEL, MAIN);
  // 对照：删掉 _subShow 里的写入行——计数钉必须红
  let threw = false;
  try { pin(mutant(SUBPANE, '    _HG.subOpen = true;\n', '    ;\n'), PANEL, MAIN); } catch (e) { threw = true; }
  assert.ok(threw, '对照：写入点少了一处，钉子必须红');
  // 对照：setter 不写仓库——访问器那一条必须红
  let threw2 = false;
  try { pin(mutant(SUBPANE, 'set active(v) { _HG.subActive = v; }', 'set active(v) {}'), PANEL, MAIN); } catch (e) { threw2 = true; }
  assert.ok(threw2, '对照：setter 不写仓库，钉子必须红');
});

// ---- 组件（capsule.jsx 的转译产物 capsule.js，对着样本渲染成 HTML 串） ----

const VIEW = { run: true, state: '子代理执行中',
  ag: { text: '✦1 正在读文件', title: '· 执行器：正在读文件\n点击打开任务管理' },
  ctx: { text: '79%', warn: true }, open: false, attn: true, ticking: true };
const EMPTY_VIEW = { run: false, state: '就绪', ag: { text: '', title: '' }, ctx: { text: '', warn: false },
  open: false, attn: false, ticking: false };
const drawCapsOn = (mod, fields, view) => render(createElement(mod.Capsule, {
  store: createStore(Object.assign({ busy: false, alive: true, sid: 's1', sessions: [], ctxRing: null,
    compactBase: 90, subOpen: false, subActive: null, capsuleRev: 0 }, fields)),
  on: { capsuleView: () => view, capsuleClick: () => {} },
}));
const drawCaps = (fields, view) => drawCapsOn(CAPS, fields, view);

test('Capsule：类名与数据位、样子类随视图模型；摘要的悬浮提示由视图模型给、空就是空', async () => {
  const html = drawCaps({ subOpen: false }, VIEW);
  assert.match(html, /<button type="button" class="hg-dyn-capsule run attn" data-hg-dyncaps="true" title="会话动态：/,
    '整颗：run 与 attn；悬浮提示是常驻说明');
  assert.match(html, /<span class="hg-caps-dot"><\/span>/);
  assert.match(html, /<span class="hg-caps-st" data-hg-caps-st="true">子代理执行中<\/span>/);
  assert.equal(html.includes('hg-caps-dur'), false, '胶囊里没有计时这一段');
  assert.match(html, /<span class="hg-caps-ag" data-hg-caps-ag="true" title="· 执行器：正在读文件\n点击打开任务管理">✦1 正在读文件<\/span>/,
    '摘要槽：文字与悬浮提示都来自视图模型');
  assert.match(html, /<span class="hg-caps-ctx warn" data-hg-caps-ctx="true">79%<\/span>/, '上下文：带 warn');
  const openHtml = drawCaps({ subOpen: true, subActive: '__team__' }, Object.assign({}, VIEW, { open: true, attn: false }));
  assert.match(openHtml, /class="hg-dyn-capsule run open" data-hg-dyncaps/, '展开态染边、不脉冲');
  const empty = drawCaps({}, EMPTY_VIEW);
  assert.match(empty, /class="hg-dyn-capsule" data-hg-dyncaps/, '空视图：run/open/attn 一个都没有');
  assert.match(empty, /data-hg-caps-ag="true" title="">/, '摘要清空，悬浮提示跟着清，不残留上一份');
  assert.match(empty, /<span class="hg-caps-ctx" data-hg-caps-ctx="true"><\/span>/, '没有 warn');
  // 对照：摘要悬浮提示不再跟着视图走（换了常驻说明）
  const bad = await badCaps('"data-hg-caps-ag": true, title: view.ag.title', '"data-hg-caps-ag": true, title: CAPS_TITLE');
  assert.ok(!drawCapsOn(bad, {}, EMPTY_VIEW).includes('data-hg-caps-ag="true" title="">'), '变异体：空视图的悬浮提示残留常驻说明');
});

test('Capsule：点击交回宿主（on.capsuleClick）；时钟只在 ticking（子代理或后台命令在跑）时起；组件盯着 capsuleRev', () => {
  // 点击与 effect 在服务端渲染里都不跑（工程里也没有真跑 effect 的先例——全仓库测试没有 react-dom/client），
  // 钉源码与转译产物
  assert.ok(CAPS_JSX.includes('onClick={() => on.capsuleClick()}'), '源：点击交回宿主');
  assert.ok(CAPS_JS.includes('onClick: () => on.capsuleClick()'), '产物：点击交回宿主');
  const pinClock = (src) => {
    const eff = cut(src, 'useEffect(() => {', '}, [view.ticking]);');
    assert.ok(eff.includes('if (!view.ticking) return undefined;'), 'ticking 假：不起时钟');
    assert.ok(eff.includes('interval(() => setNow(Date.now()), 1000)'), 'ticking 真：每秒一拍（走 core/timers.js）');
  };
  pinClock(CAPS_JSX);
  let threw = false;
  try { pinClock(mutant(CAPS_JSX, 'if (!view.ticking) return undefined;\n    ', '')); } catch (e) { threw = true; }
  assert.ok(threw, '对照：守卫没了，钉子必须红');
  const pinDeps = (src) => assert.ok(src.includes('[on, now, rev, busy, alive, sid, sessions, ctxRing, compactBase, subOpen, subActive]'),
    'useMemo 的依赖：rev 与忙闲 / 会话 / 圆环 / 分屏字段');
  pinDeps(CAPS_JSX);
  let threw2 = false;
  try { pinDeps(mutant(CAPS_JSX, '[on, now, rev, busy', '[on, now, busy')); } catch (e) { threw2 = true; }
  assert.ok(threw2, '对照：rev 不在依赖里——宿主记一拍组件不重取，钉子必须红');
});

test('main.js 里没有原生的 setInterval / requestAnimationFrame（界面计时走 core/timers.js 的 interval）', () => {
  const cnt = (src, re) => (src.match(re) || []).length;
  const pin = (src) => {
    assert.equal(cnt(src, /\bsetInterval\s*\(/g), 0, '原生 setInterval：零');
    assert.equal(cnt(src, /\brequestAnimationFrame\s*\(/g), 0, '原生 requestAnimationFrame：零');
  };
  pin(MAIN);
  // 对照：塞回一条原生 setInterval——钉子必须红
  let threw = false;
  try { pin(mutant(MAIN, '\n  renderSideStatus();', '\n  setInterval(function () {}, 100);\n  renderSideStatus();')); }
  catch (e) { threw = true; }
  assert.ok(threw, '对照：原生 setInterval 回潮，钉子必须红');
});
