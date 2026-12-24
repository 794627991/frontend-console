// 会话页里「按会话存的东西」怎么回收、启动停在哪一页（harness/sessions.js 的 dropSessionRecords / dropFreshSession、
// harness/sidelist.js 的列表删除与 harness/main.js 的启动段）：没开口的新会话上改设置，后端删掉它、本地记录回收、回到欢迎页；本来就在欢迎页上的没有
// 会话可丢；删会话的四个入口都走同一处回收，视图记忆与排着的垫片一起；启动停在欢迎界面、不自动选中会话
// （用户拍板「不在自动选中一个会话，默认显示claude的欢迎界面」）。
//
// 做法同 model-menu.test.mjs：把回收的两个函数从真实源码里切出来放进 vm 上下文、配上假的请求真跑；接线读源码钉住。
// 每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant as mutate, readWeb, run } from './helpers/async-rig.mjs';

const ROOT = projectRoot;
const flat = (rel) => readWeb(rel).replace(/\r\n/g, '\n');

/** 把回收的两个函数从会话模块里切出来真跑：它们用到的东西都换成记录调用的替身。 */
function dropRig(src) {
  const fns = cut(src, '  function dropSessionRecords(sid) {', '\n  }\n') + '\n' +
              cut(src, '  function dropQueue(key) {', '\n  }\n') + '\n' +
              cut(src, '  function dropFreshSession() {', '\n  }\n');
  const fx = fakeFetch();
  const HG = { sid: 's1', attsBy: {}, queues: {}, ctxWinBy: {}, ctxBadMaxBy: {}, modelBySid: {} };
  const items = new Map();
  const gone = { pads: [], tabs: [], mem: [], went: [], asks: [] };
  const two = run(fns, {
    _HG: HG, fetch: fx.fetch, switchTo: (sid) => gone.went.push(sid),
    askDropSession: (sid) => gone.asks.push(sid),
    V4Main: { forgetPad: (sid) => gone.pads.push(sid) },
    _subActiveBySidForget: (sid) => gone.tabs.push(sid),
    forgetSession: (sid) => gone.mem.push(sid),
    localStorage: { removeItem: (k) => items.delete(k) },
  }, 'return { dropSessionRecords, dropFreshSession };');
  return Object.assign({ fx, HG, items, gone }, two);
}

/** 全前端（不含第三方库）里发删除请求的地方有几处。 */
function deleteCalls() {
  let out = '';
  const walk = (dir) => {
    for (const n of fs.readdirSync(dir)) {
      const p = path.join(dir, n);
      if (fs.statSync(p).isDirectory()) { if (n !== 'vendor') walk(p); }
      else if (n.endsWith('.js')) out += fs.readFileSync(p, 'utf8');
    }
  };
  walk(path.join(ROOT, 'web/js'));
  return out.match(/\/api\/harness\/delete/g) || [];
}

/** 一段源码里排队账本（_HG.queues）这个写法出现在哪几行：写法 itself 一律算，不分读还是写、注释里也算——
 *  注释给后来的人指一条绕开入口的路，一样不许。 */
function queueRefs(src) {
  const out = [];
  for (const m of src.matchAll(/_HG\.queues/g)) out.push(src.slice(0, m.index).split('\n').length);
  return out;
}

/** 一个两格缩进的 function 在源码里的范围：从函数头到「同缩进的收尾右花括号」或「下一个两格缩进的 function 头」
 *  里先到的那个（单行函数的收尾括号在头那一行，没有单独的一行）。返回 [起点下标, 终点下标]。 */
function fnSpan(src, name) {
  const at = src.indexOf('  function ' + name + '(');
  assert.ok(at >= 0, '源码里找不到 ' + name);
  const close = src.indexOf('\n  }\n', at), next = src.indexOf('\n  function ', at + 1);
  const end = close < 0 ? next : next < 0 ? close : Math.min(close, next);
  assert.ok(end > at, name + ' 的结尾找不到');
  return [at, end];
}

/** 一段源码里不在给定几个函数体内的那些出现：[行号, 那一行]。 */
function strays(src, names) {
  const within = (name, line) => {
    const [at, end] = fnSpan(src, name);
    const top = src.slice(0, at).split('\n').length;
    return top <= line && line <= src.slice(0, end).split('\n').length;
  };
  const lines = src.split('\n');
  return queueRefs(src).filter((line) => !names.some((n) => within(n, line))).map((line) => [line, lines[line - 1].trim()]);
}

/** 全前端（源与转译产物，不含第三方库）里排队账本这个写法出现的地方：[文件, 行]。 */
function queueRefsAll() {
  const out = [];
  const walk = (dir) => {
    for (const n of fs.readdirSync(dir)) {
      const p = path.join(dir, n);
      if (fs.statSync(p).isDirectory()) { if (n !== 'vendor') walk(p); }
      else if (/\.(js|jsx)$/.test(n)) {
        const src = fs.readFileSync(p, 'utf8').replace(/^\uFEFF/, '');
        for (const line of queueRefs(src)) out.push([path.relative(ROOT, p).replace(/\\/g, '/'), line]);
      }
    }
  };
  walk(path.join(ROOT, 'web/js'));
  return out;
}

test('没开口的新会话上改设置（权限 / 思考档 / 项目目录）：后端删掉它、本地记录回收、回到欢迎页', () => {
  const r = dropRig(flat('harness/sessions.js'));
  Object.assign(r.HG, { attsBy: { s1: [1], s2: [2] }, queues: { s1: [1] },
    ctxWinBy: { s1: 1 }, ctxBadMaxBy: { s1: 2 }, modelBySid: { s1: 'm' } });
  ['hg_v4snap:s1:main', 'hg-open:s1', 'hg-ctx:s1', 'hg_v4snap:s2:main', 'hg-open:s2'].forEach((k) => r.items.set(k, 'x'));
  const queues0 = r.HG.queues;
  r.dropFreshSession();
  assert.deepEqual([r.fx.queue.length, JSON.parse(r.fx.queue[0].body).sid], [1, 's1'], '向后端发了删除');
  const H = r.HG;
  assert.deepEqual([H.attsBy.s1, H.queues.s1, H.ctxWinBy.s1, H.ctxBadMaxBy.s1, H.modelBySid.s1],
    [undefined, undefined, undefined, undefined, undefined], '按会话号存的内存记录都回收了');
  assert.notEqual(H.queues, r.HG0queues, '排队的桶换了引用（画它的才知道变了）');
  assert.deepEqual([r.gone.pads, r.gone.tabs, r.gone.mem, r.gone.asks, r.gone.went], [['s1'], ['s1'], ['s1'], ['s1'], [null]],
    '排着的垫片收回、子代理 tab 的记忆与视图记忆清掉、提问卡的草稿回收、回到欢迎页');
  // 对照：回收时不收提问卡的草稿
  const bada = dropRig(mutate(flat('harness/sessions.js'), '    askDropSession(sid);     // 提问卡的草稿同上\n', ''));
  bada.dropSessionRecords('s1');
  assert.deepEqual(bada.gone.asks, [], '变异体：提问卡的草稿留着');
  assert.deepEqual([...r.items.keys()].sort(), ['hg-open:s2', 'hg_v4snap:s2:main'], '存储里只删这个会话的');
  // 对照：回收时不清排队的草稿
  const badq = dropRig(mutate(flat('harness/sessions.js'), '    dropQueue(sid);          // 排队草稿随会话清\n', ''));
  Object.assign(badq.HG, { queues: { s1: [1] } });
  badq.dropSessionRecords('s1');
  assert.deepEqual(badq.HG.queues.s1, [1], '变异体：排队的草稿留着');
  assert.deepEqual([H.attsBy.s2], [[2]], '别的会话的记录不动');
  // 对照：丢会话时不回收——后端删了、页面切走了，本地的全留着
  const bad = dropRig(mutate(flat('harness/sessions.js'), '    dropSessionRecords(_HG.sid);\n', ''));
  Object.assign(bad.HG, { queues: { s1: [1] } });
  bad.items.set('hg_v4snap:s1:main', 'x');
  bad.dropFreshSession();
  assert.deepEqual([bad.HG.queues.s1, bad.items.has('hg_v4snap:s1:main'), bad.gone.pads.length, bad.gone.went],
    [[1], true, 0, [null]], '变异体：本地的全留着');
});

test('本来就在欢迎页上改设置：没有会话可丢，不发删除、不切', () => {
  const r = dropRig(flat('harness/sessions.js'));
  r.HG.sid = null;
  r.dropFreshSession();
  assert.deepEqual([r.fx.queue.length, r.gone.went.length, r.gone.pads.length], [0, 0, 0]);
});

test('接线：删会话的四个入口都走同一处回收，视图记忆与排着的垫片一起（读源码钉住）', () => {
  const check = (sess, main, chips, side) => {
    assert.match(sess, /import \{ forgetSession \} from '\.\/flow\/memory\.js';/, '从记忆模块取');
    // 回收用到的外部名字都要真的从它们所在的模块导入：下面切出来真跑的时候给的是替身，认不出真实模块漏了导入
    assert.match(sess, /import \{ _subActiveBySidForget, _subReset, _subRestoreForSession \} from '\.\/subpane\.js';/,
      '子代理 tab 的记忆从窗格管理那一层来');
    const at = sess.indexOf("localStorage.removeItem('hg_v4snap:' + sid + ':main')");
    assert.ok(at > 0, '对照的前提：找到删会话的清理处');
    const near = sess.slice(at, at + 400);
    assert.match(near, /forgetSession\(sid\)/, '垫片键删掉的地方，视图记忆也跟着删');
    assert.match(near, /V4Main\.forgetPad\(sid\)/, '排着还没写的那一回也收回来');
    // 入口一：会话列表里删（composer/side.jsx 的删除钮 → sidelist.js）——后端删成功之后回收；删的是当前会话就切走，
    // 不是就刷新列表。main.js 里不再有这一段：两处并存就是两套点击入口
    assert.match(side, /dropSessionRecords\(sid\);\n\s+if \(_HG\.sid === sid\) switchTo\(null\); else refreshSessions\(\);/, '删会话成功之后紧接着调它');
    assert.ok(!main.includes('dropSessionRecords(sid)'), '列表删除的回收不在 main.js 里');
    // 入口二、三：没开口的新会话上改权限、项目目录。思考档不在其中——整段交给 applyThink（已建的会话上
    // 让基座当场换、没建时它只是建会话的参数），两种情况都不丢会话。那一段验的是行为，在
    // pop-layer.test.mjs 的 pickRig 里；这里只数 main.js 里丢会话的调用剩几处，不管思考档那一段怎么写
    assert.equal((main.match(/dropFreshSession\(\);/g) || []).length, 1, '权限一处');
    assert.match(chips, /dropFreshSession\(\);/, '项目目录');
    // 发删除请求的只剩两处：列表里删（等后端删完）、丢掉没开口的新会话（回收函数里）
    assert.equal(deleteCalls().length, 2, '别处不许自己发删除请求——绕开了回收');
  };
  const sess = flat('harness/sessions.js'), main = flat('harness/main.js'), chips = flat('harness/chips.js');
  const side = flat('harness/sidelist.js');
  check(sess, main, chips, side);
  // 对照：下面每一条拿掉，上面的断言都必须报（变异没命中不算——那是对照自己失效了）
  const fails = (who, fn) => assert.throws(fn,
    (e) => e.code === 'ERR_ASSERTION' && !/^变异没有命中/.test(e.message), who + '：拿掉之后断言没有报');
  fails('视图记忆', () => check(mutate(sess, '  try { forgetSession(sid); } catch (_) {}\n', ''), main, chips, side));
  fails('排着的垫片', () => check(mutate(sess, '    V4Main.forgetPad(sid);\n', ''), main, chips, side));
  fails('漏了导入', () => check(mutate(sess, '_subActiveBySidForget, _subReset', '_subReset'), main, chips, side));
  fails('列表删除', () => check(sess, main, chips, mutate(side, '  dropSessionRecords(sid);\n', '')));
  fails('列表删除后不切走', () => check(sess, main, chips, mutate(side, 'switchTo(null); else refreshSessions();', 'refreshSessions();')));
  fails('权限弹层', () => check(sess, mutate(main, '        dropFreshSession();\n        showBanner(\'权限「\'', '        showBanner(\'权限「\''), chips, side));
  fails('多出一处丢会话的入口', () => check(sess,
    mutate(main, '        dropFreshSession();\n', '        dropFreshSession();\n        dropFreshSession();\n'), chips, side));
  fails('项目目录', () => check(sess, main, mutate(chips, '      dropFreshSession();\n', ''), side));
  fails('绕开回收', () => check(sess, main, mutate(chips, '      dropFreshSession();\n',
    "      if (_HG.sid) { fetch('/api/harness/delete', {method:'POST'}).catch(() => {}); switchTo(null); }\n"), side));
});

test('接线：启动停在欢迎界面、不自动选中会话（用户拍板「不在自动选中一个会话，默认显示claude的欢迎界面」）', () => {
  const M = flat('harness/main.js');
  const head = M.indexOf('// ==================== 初始 ====================');
  const boot = M.slice(head, M.indexOf('return _hgConn;', head));
  assert.ok(head > 0 && boot.length > 0);
  assert.ok(boot.includes('showWelcome();'), '先画欢迎页');
  assert.ok(boot.includes('refreshSessions()'), '会话列表照常刷新');
  assert.ok(!/switchTo\(/.test(boot), '启动不自动切到哪个会话：点哪个，哪个走首屏那条路');
  // 对照：启动段里自动切到最近那个会话
  const bad = M.replace('return _hgConn;', 'switchTo(lastSid);\nreturn _hgConn;');
  assert.notEqual(bad, M, '变异没有命中');
  const boot2 = bad.slice(head, bad.indexOf('return _hgConn;', head));
  assert.match(boot2, /switchTo\(/, '对照自己失效了：切了也没被认出来');
});

test('排队账本（_HG.queues）只经 sessions.js 的三个函数碰：queueOf 读、setQueue / dropQueue 写；别处连这个写法都不许出现', () => {
  const all = queueRefsAll();
  assert.equal(all.length, 6, '清单不是空的：' + JSON.stringify(all));
  assert.deepEqual([...new Set(all.map(([file]) => file))], ['web/js/harness/sessions.js'],
    '只有会话模块碰它（写法本身，注释里指路也不许）：' + JSON.stringify(all));
  const src = flat('harness/sessions.js');
  const names = ['queueOf', 'setQueue', 'dropQueue'];
  assert.deepEqual(strays(src, names), [], 'sessions.js 里的出现都落在这三个函数体内');
  /** 把一个函数从源码里切出来（两格缩进的 function 头到它的收尾）。 */
  const cutFn = (name) => {
    const [at, end] = fnSpan(src, name);
    return src.slice(at, end + (src.startsWith('\n  }\n', end) ? 4 : 0));
  };
  assert.deepEqual(names.map((n) => [n, queueRefs(cutFn(n)).length]),
    [['queueOf', 1], ['setQueue', 2], ['dropQueue', 3]], '读口一处；写入口两处整份赋值（各读一次旧账本）');
  assert.equal(cutFn('queueOf'), '  function queueOf(key) { return _HG.queues[key] || []; }', '读口只有一行、只读');
  assert.match(cutFn('setQueue'), /\n    _HG\.queues = Object\.assign\(\{\}, _HG\.queues, \{ \[key\]: list \}\);\n/, '写入口换引用');
  assert.match(cutFn('dropQueue'), /\n    delete next\[key\];\n    _HG\.queues = next;\n/, '写入口换引用，不在旧账本上删');
  // 原先在别处读的那几处都改走读口
  assert.match(flat('harness/main.js'), /arr = queueOf\(key\);/);
  assert.equal(queueRefs(flat('harness/main.js') + flat('harness/v4paint.js')).length, 0);
  // 对照自检（判定是纯函数，拿样本喂）：十类写法插到函数体外，每一类都要被 strays 报出来
  const keyLine = "  function _hgQueueKey() { return queueKey(_HG.sid); }\n";
  assert.equal(src.split(keyLine).length, 2, '插样本的位置应恰好一处');
  const bad = [
    ['整份赋值', "  _HG.queues = {};\n"],
    ['按键赋值', "  _HG.queues[k] = [];\n"],
    ['Object.assign', "  Object.assign(_HG.queues, x);\n"],
    ['Reflect.set', "  Reflect.set(_HG.queues, k, v);\n"],
    ['条目数组上 push', "  _HG.queues[k].push(v);\n"],
    ['delete', "  delete _HG.queues[k];\n"],
    ['逻辑空赋值', "  _HG.queues ??= {};\n"],
    ['经别名', "  const q = _HG.queues;\n  q[k] = [];\n"],
    ['双下标', "  _HG.queues[k][j] = x;\n"],
    ['注释里指路', "  // 真源是 _HG.queues[k]\n"],
  ];
  for (const [label, body] of bad) {
    const grown = src.replace(keyLine, keyLine + body);
    assert.notEqual(grown, src);
    assert.equal(strays(grown, names).length, 1, label + '：插在函数体外要被报出来');
  }
  // 插在三个函数体内的不归这条报（那是入口自己的事，由处数与写法两条钉着）
  const readHead = '  function queueOf(key) { return _HG.queues[key] || []; }';
  assert.equal(src.split(readHead).length, 2);
  assert.deepEqual(strays(src.replace(readHead, '  function queueOf(key) { const all = _HG.queues; return all[key] || []; }'), names), [],
    '读口函数体里的出现不算漏（读口写法那条会红）');
});
