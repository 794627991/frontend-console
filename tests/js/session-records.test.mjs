// 会话页里「按会话存的东西」怎么回收、启动停在哪一页（harness/sessions.js 的 dropSessionRecords / dropFreshSession 与
// harness/main.js 的启动段）：没开口的新会话上改设置，后端删掉它、本地记录回收、回到欢迎页；本来就在欢迎页上的没有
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
              cut(src, '  function dropFreshSession() {', '\n  }\n');
  const fx = fakeFetch();
  const HG = { sid: 's1', cache: {}, attsBy: {}, queues: {}, tasksBy: {}, liveAgentsBy: {}, ctxWinBy: {}, ctxBadMaxBy: {}, modelBySid: {} };
  const items = new Map();
  const gone = { pads: [], tabs: [], mem: [], went: [] };
  const two = run(fns, {
    _HG: HG, fetch: fx.fetch, switchTo: (sid) => gone.went.push(sid),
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

test('没开口的新会话上改设置（权限 / 思考档 / 项目目录）：后端删掉它、本地记录回收、回到欢迎页', () => {
  const r = dropRig(flat('harness/sessions.js'));
  Object.assign(r.HG, { cache: { s1: {}, s2: {} }, attsBy: { s1: [1] }, queues: { s1: [1] }, tasksBy: { s1: {} },
    liveAgentsBy: { s1: {} }, ctxWinBy: { s1: 1 }, ctxBadMaxBy: { s1: 2 }, modelBySid: { s1: 'm' } });
  ['hg_v4snap:s1:main', 'hg-open:s1', 'hg-ctx:s1', 'hg_v4snap:s2:main', 'hg-open:s2'].forEach((k) => r.items.set(k, 'x'));
  r.dropFreshSession();
  assert.deepEqual([r.fx.queue.length, JSON.parse(r.fx.queue[0].body).sid], [1, 's1'], '向后端发了删除');
  const H = r.HG;
  assert.deepEqual([H.cache.s1, H.attsBy.s1, H.queues.s1, H.tasksBy.s1, H.liveAgentsBy.s1, H.ctxWinBy.s1, H.ctxBadMaxBy.s1, H.modelBySid.s1],
    [undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined], '按会话号存的内存记录都回收了');
  assert.deepEqual([r.gone.pads, r.gone.tabs, r.gone.mem, r.gone.went], [['s1'], ['s1'], ['s1'], [null]],
    '排着的垫片收回、子代理 tab 的记忆与视图记忆清掉、回到欢迎页');
  assert.deepEqual([...r.items.keys()].sort(), ['hg-open:s2', 'hg_v4snap:s2:main'], '存储里只删这个会话的');
  assert.deepEqual([H.cache.s2], [{}], '别的会话的记录不动');
  // 对照：丢会话时不回收——后端删了、页面切走了，本地的全留着
  const bad = dropRig(mutate(flat('harness/sessions.js'), '    dropSessionRecords(_HG.sid);\n', ''));
  Object.assign(bad.HG, { cache: { s1: {} }, queues: { s1: [1] } });
  bad.items.set('hg_v4snap:s1:main', 'x');
  bad.dropFreshSession();
  assert.deepEqual([bad.HG.cache.s1, bad.HG.queues.s1, bad.items.has('hg_v4snap:s1:main'), bad.gone.pads.length, bad.gone.went],
    [{}, [1], true, 0, [null]], '变异体：本地的全留着');
});

test('本来就在欢迎页上改设置：没有会话可丢，不发删除、不切', () => {
  const r = dropRig(flat('harness/sessions.js'));
  r.HG.sid = null;
  r.dropFreshSession();
  assert.deepEqual([r.fx.queue.length, r.gone.went.length, r.gone.pads.length], [0, 0, 0]);
});

test('接线：删会话的四个入口都走同一处回收，视图记忆与排着的垫片一起（读源码钉住）', () => {
  const check = (sess, main, chips) => {
    assert.match(sess, /import \{ forgetSession \} from '\.\/flow\/memory\.js';/, '从记忆模块取');
    // 回收用到的外部名字都要真的从它们所在的模块导入：下面切出来真跑的时候给的是替身，认不出真实模块漏了导入
    assert.match(sess, /import \{ _subActiveBySidForget, _subReset, _subRestoreForSession \} from '\.\/subpane\.js';/,
      '子代理 tab 的记忆从窗格管理那一层来');
    const at = sess.indexOf("localStorage.removeItem('hg_v4snap:' + sid + ':main')");
    assert.ok(at > 0, '对照的前提：找到删会话的清理处');
    const near = sess.slice(at, at + 400);
    assert.match(near, /forgetSession\(sid\)/, '垫片键删掉的地方，视图记忆也跟着删');
    assert.match(near, /V4Main\.forgetPad\(sid\)/, '排着还没写的那一回也收回来');
    // 入口一：列表里删——后端删成功之后回收，紧接着切走
    assert.match(main, /dropSessionRecords\(sid\);\n\s+if \(_HG\.sid === sid\) switchTo\(null\)/, '删会话成功之后紧接着调它');
    // 入口二到四：没开口的新会话上改权限、思考档、项目目录
    assert.equal((main.match(/dropFreshSession\(\);/g) || []).length, 2, '权限、思考档两处');
    assert.match(chips, /dropFreshSession\(\);/, '项目目录');
    // 发删除请求的只剩两处：列表里删（等后端删完）、丢掉没开口的新会话（回收函数里）
    assert.equal(deleteCalls().length, 2, '别处不许自己发删除请求——绕开了回收');
  };
  const sess = flat('harness/sessions.js'), main = flat('harness/main.js'), chips = flat('harness/chips.js');
  check(sess, main, chips);
  // 对照：下面每一条拿掉，上面的断言都必须报（变异没命中不算——那是对照自己失效了）
  const fails = (who, fn) => assert.throws(fn,
    (e) => e.code === 'ERR_ASSERTION' && !/^变异没有命中/.test(e.message), who + '：拿掉之后断言没有报');
  fails('视图记忆', () => check(mutate(sess, '  try { forgetSession(sid); } catch (_) {}\n', ''), main, chips));
  fails('排着的垫片', () => check(mutate(sess, '    V4Main.forgetPad(sid);\n', ''), main, chips));
  fails('漏了导入', () => check(mutate(sess, '_subActiveBySidForget, _subReset', '_subReset'), main, chips));
  fails('列表删除', () => check(sess, mutate(main, '        dropSessionRecords(sid);\n', ''), chips));
  fails('权限弹层', () => check(sess, mutate(main, '        dropFreshSession();\n        showBanner(\'权限「\'', '        showBanner(\'权限「\''), chips));
  fails('思考档弹层', () => check(sess, mutate(main, '        dropFreshSession();\n        showBanner(\'思考等级「\'', '        showBanner(\'思考等级「\''), chips));
  fails('项目目录', () => check(sess, main, mutate(chips, '      dropFreshSession();\n', '')));
  fails('绕开回收', () => check(sess, main, mutate(chips, '      dropFreshSession();\n',
    "      if (_HG.sid) { fetch('/api/harness/delete', {method:'POST'}).catch(() => {}); switchTo(null); }\n")));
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
