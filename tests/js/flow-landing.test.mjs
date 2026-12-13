// 读到的位置怎么回去（web/js/harness/flow/landing.js）：切回来要回到上次读到的那儿，每一步做什么。
// 带上超长会话切回来的形态：读在一个一万四千像素的大回合中间、首份快照里回合在可挂在页外、同一路上还在往前补页、
// 权威快照把本地垫片换掉。每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/landing.js'), 'utf8');
const { landingStep, startLanding, SETTLE_FRAMES, SEEK_MISSES, LANDING_MAX_MS } = await web('harness/flow/landing.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/landing.js');
}

/** 此刻的情况，省的按「回合在手里、挂在页面上、没偏、没有页在途」补齐。 */
const W = (o) => Object.assign({ has: true, older: true, loading: false, mounted: true, rest: 0, firstRowId: 9090, now: 1000 }, o);

test('回合已经在页面上、没偏、没有页在途：连着几步不偏才算回去完；列表从第一步起就能画', () => {
  const st = startLanding({ key: 'turn_big', off: -1984 });
  for (let i = 1; i < SETTLE_FRAMES; i++) {
    assert.deepEqual(landingStep(st, W({})), { act: 'none', paint: true, done: false }, '第 ' + i + ' 步还没完');
  }
  assert.deepEqual(landingStep(st, W({})), { act: 'none', paint: true, done: true });
});

test('在手里、还没挂在页面上：先滚过去让它挂上，挂上之前列表不画；挂上有偏差先摆过去', async () => {
  const st = startLanding({ key: 'turn_big', off: -1984 });
  // 首份快照里回合在，可它在视口外（位置是按估高算的，差得远）
  assert.deepEqual(landingStep(st, W({ mounted: false })), { act: 'scroll', paint: false, done: false });
  assert.deepEqual(landingStep(st, W({ mounted: false })), { act: 'scroll', paint: false, done: false }, '一帧挂不上每帧再滚');
  // 挂上了，离该在的地方差 9706：这一步已经摆过去（调用方量的、摆的），列表可以画了，但还不算稳
  assert.deepEqual(landingStep(st, W({ rest: 9706 })), { act: 'hold', paint: true, done: false });
  assert.deepEqual(landingStep(st, W({ rest: 0.4 })), { act: 'none', paint: true, done: false }, '差不到半个像素算不偏');
  assert.deepEqual(landingStep(st, W({})), { act: 'none', paint: true, done: false });
  assert.deepEqual(landingStep(st, W({})), { act: 'none', paint: true, done: true });
  const bad = await mutant("  if (!w.mounted) {\n    st.calm = 0;\n    return out('scroll', false);\n  }\n", '');
  const st2 = startLanding({ key: 'turn_big', off: -1984 });
  const first = bad.landingStep(st2, W({ mounted: false }));
  assert.equal(first.act, 'none', '对照：没挂在页面上也当没事');
  for (let i = 0; i < SETTLE_FRAMES; i++) bad.landingStep(st2, W({ mounted: false }));
  assert.equal(st2.placed, true, '对照：一回都没摆上就说摆上了，列表画出来是别处');
});

test('不在手里：有更早的页就往前取，在途的等着，没有更早的页才不回、贴底', async () => {
  const st = startLanding({ key: 'turn_early', off: -300 });
  assert.deepEqual(landingStep(st, W({ has: false, firstRowId: 10350 })), { act: 'older', paint: false, done: false });
  assert.deepEqual(landingStep(st, W({ has: false, loading: true, firstRowId: 10350 })), { act: 'none', paint: false, done: false }, '在途不叠着取');
  assert.deepEqual(landingStep(st, W({ has: false, older: false })), { act: 'bottom', paint: true, done: true });
  const bad = await mutant("    if (!w.older) return end(st, 'bottom');          // 前头没有页了它还不在：那个回合已经没了\n", '');
  const st2 = startLanding({ key: 'turn_early', off: -300 });
  assert.equal(bad.landingStep(st2, W({ has: false, older: false })).act, 'older', '对照：前头明明没有页了还一直取');
});

test('取页连着几次没带回更早的行就不再等；带回了重新数', async () => {
  const st = startLanding({ key: 'turn_early', off: -300 });
  // 头一回取页之后才比得上首行号，所以连着 SEEK_MISSES 次没带回要走 SEEK_MISSES + 1 步
  for (let i = 0; i <= SEEK_MISSES; i++) {
    const d = landingStep(st, W({ has: false, firstRowId: 10350 }));
    assert.equal(d.done, i === SEEK_MISSES, '第 ' + (i + 1) + ' 步没带回更早的行' + (d.done ? '：不回了' : '：还等'));
    assert.equal(d.act, d.done ? 'bottom' : 'older');
  }
  const st2 = startLanding({ key: 'turn_early', off: -300 });
  landingStep(st2, W({ has: false, firstRowId: 10350 }));
  landingStep(st2, W({ has: false, firstRowId: 10350 }));
  assert.equal(landingStep(st2, W({ has: false, firstRowId: 10150 })).act, 'older', '这一页带回了更早的行');
  assert.equal(st2.misses, 0);
  const bad = await mutant('    else st.misses = 0;\n', '');
  const st3 = startLanding({ key: 'turn_early', off: -300 });
  for (let i = 0; i < SEEK_MISSES; i++) landingStep(st3, W({ has: false, firstRowId: 10350 }));
  assert.equal(landingStep(st3, W({ has: false, firstRowId: 9090 })).done, false, '原版：取到了就不算连着没取到');
  for (let i = 0; i < SEEK_MISSES; i++) bad.landingStep(st3, W({ has: false, firstRowId: 10350 }));
  assert.equal(bad.landingStep(st3, W({ has: false, firstRowId: 9090 })).done, true, '对照：取到了也接着算没取到，网络慢一点就不回了');
});

test('摆上过之后，一份新的快照把那个回合换掉了：不算完，列表照画，等它被带回来重新摆', async () => {
  const st = startLanding({ key: 'turn_big', off: -1984 });
  assert.equal(landingStep(st, W({})).paint, true);
  // 权威快照到了：只有尾部一窗，读到的回合不在了
  const d = landingStep(st, W({ has: false, firstRowId: 10350 }));
  assert.deepEqual(d, { act: 'older', paint: true, done: false }, '接着往前取，不是「回去完了」');
  assert.deepEqual(landingStep(st, W({ has: false, loading: true })), { act: 'none', paint: true, done: false });
  // 回来了、还没挂在页面上：列表照画（画的是现在这儿），滚过去
  assert.deepEqual(landingStep(st, W({ mounted: false })), { act: 'scroll', paint: true, done: false });
  // 挂上了，位置按估高排的，有偏差，重新摆、重新数
  assert.deepEqual(landingStep(st, W({ rest: -4600 })), { act: 'hold', paint: true, done: false });
  for (let i = 1; i < SETTLE_FRAMES; i++) assert.deepEqual(landingStep(st, W({})), { act: 'none', paint: true, done: false });
  assert.deepEqual(landingStep(st, W({})), { act: 'none', paint: true, done: true });
  const bad = await mutant("  if (!w.has) {\n", "  if (!w.has) {\n    if (st.placed) return end(st, 'none');\n");
  const st2 = startLanding({ key: 'turn_big', off: -1984 });
  bad.landingStep(st2, W({}));
  assert.equal(bad.landingStep(st2, W({ has: false, firstRowId: 10350 })).done, true, '对照：摆过一次就当完了，回合被换掉之后位置听天由命');
});

test('页在途的时候位置还会变：先摆着，不算稳', async () => {
  const st = startLanding({ key: 'turn_big', off: -1984 });
  for (let i = 0; i < 20; i++) {
    assert.deepEqual(landingStep(st, W({ loading: true })), { act: 'hold', paint: true, done: false });
  }
  for (let i = 1; i < SETTLE_FRAMES; i++) assert.equal(landingStep(st, W({})).done, false);
  assert.equal(landingStep(st, W({})).done, true, '页接上了、连着几步不偏才算完');
  const bad = await mutant("  if (Math.abs(w.rest) >= 0.5 || w.loading) { st.calm = 0; return out('hold', false); }\n", "  if (Math.abs(w.rest) >= 0.5) { st.calm = 0; return out('hold', false); }\n");
  const st2 = startLanding({ key: 'turn_big', off: -1984 });
  for (let i = 0; i < SETTLE_FRAMES; i++) bad.landingStep(st2, W({ loading: true }));
  assert.equal(bad.landingStep(st2, W({ loading: true })).done, true, '对照：页还在路上就说完了，接上之后位置跳走没人管');
});

test('最多回这么久：一回都没摆上的贴底，摆上的停在原地', async () => {
  const st = startLanding({ key: 'turn_early', off: -300 });
  landingStep(st, W({ has: false, now: 1000 }));
  assert.deepEqual(landingStep(st, W({ has: false, loading: true, now: 1000 + LANDING_MAX_MS + 1 })), { act: 'bottom', paint: true, done: true });
  const st2 = startLanding({ key: 'turn_big', off: -1984 });
  landingStep(st2, W({ now: 1000 }));
  assert.deepEqual(landingStep(st2, W({ loading: true, now: 1000 + LANDING_MAX_MS + 1 })), { act: 'none', paint: true, done: true }, '已经摆上了：不贴底');
  assert.equal(st2.t0, 1000, '起算的时刻是第一步的时刻');
  const bad = await mutant("  if (w.now - st.t0 > LANDING_MAX_MS) return end(st, st.placed ? 'none' : 'bottom');\n", '');
  const st3 = startLanding({ key: 'turn_early', off: -300 });
  bad.landingStep(st3, W({ has: false, now: 1000 }));
  assert.equal(bad.landingStep(st3, W({ has: false, loading: true, now: 1000 + LANDING_MAX_MS * 10 })).done, false, '对照：页一直在途就一直回，没有头');
});
