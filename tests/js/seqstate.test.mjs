// 带序号的状态推进（web/js/core/seqstate.js）：游标判定的规则本体。
//
// 直接按 ES 模块加载真的它来测（helpers/load-web.mjs）。钉的是四条规矩：快照整体落账、增量只在
// 区间衔接时才落（区间头对不上游标的——断档、重复到的、落在后面的——转为不可信）、序号
// 必须严格前进（区间头对上了但区间不前进的丢弃）、先落状态后走游标。
// 每条带变异对照（拆掉一条，对应断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/core/seqstate.js'), 'utf8');
const { seqState } = await web('core/seqstate.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad)).seqState;
}

/** 走到「落过一份快照、游标在 5」；返回记下每次落状态的记录器。 */
function at5(make = seqState) {
  const cur = make();
  const applied = [];
  const apply = () => applied.push(cur.seq);
  cur.land(5);
  return { cur, applied, apply };
}

test('起步：没有游标，不能带水位；落过一份快照之后才能', () => {
  const cur = seqState();
  assert.equal(cur.seq, 0);
  assert.equal(cur.resumable(), false);
  cur.land(5);
  assert.equal(cur.seq, 5);
  assert.equal(cur.resumable(), true);
});

test('衔接的增量：落状态、游标前进', () => {
  const { cur, applied, apply } = at5();
  assert.equal(cur.advance(5, 8, apply), 'applied');
  assert.deepEqual(applied, [5], '落状态时看到的还是旧游标');
  assert.equal(cur.seq, 8);
});

test('断档：不落状态、游标不动、转为不可信（重订阅不带水位）', () => {
  const { cur, applied, apply } = at5();
  cur.advance(5, 8, apply);
  applied.length = 0;
  assert.equal(cur.advance(6, 9, apply), 'gap', '本地游标是 8，这一帧从 6 开始');
  assert.deepEqual(applied, []);
  assert.equal(cur.seq, 8);
  assert.equal(cur.resumable(), false);
  // 跳到前面去的也不算衔接：中间少了一截
  const two = at5();
  assert.equal(two.cur.advance(7, 9, two.apply), 'gap');
  // 同一帧原样再来、落在后面的帧：区间头都已经走过，同样按断档处理——宁可贵一次重连，
  // 不把同一段内容叠上去
  const again = at5();
  again.cur.advance(5, 6, again.apply);
  assert.equal(again.cur.advance(5, 6, again.apply), 'gap', '同一帧原样再来一次');
  assert.equal(again.applied.length, 1, '没有叠上去');
  assert.equal(again.cur.seq, 6, '游标不动');
  assert.equal(again.cur.resumable(), false, '转为不可信：重订阅不带水位，让服务端给一份快照');
});

test('对照（变异）：区间头对不上游标时不转不可信，只丢帧——重复到的帧被当成没事，永远对不齐', async () => {
  const { cur, applied, apply } = at5(await mutant(
    "      if (fromSeq !== seq) { trusted = false; return 'gap'; }\n", "      if (fromSeq !== seq) return 'dropped';\n"));
  cur.advance(5, 6, apply);
  assert.equal(cur.advance(5, 6, apply), 'dropped', '变异体：重复到的那一帧被丢弃');
  assert.equal(cur.resumable(), true, '变异体：游标还当是可信的，不会重订阅去对齐');
  assert.equal(applied.length, 1);
});

test('区间头对上了、但区间不前进的增量（空的、倒退的）：丢弃，不动状态、不动游标、不动可信与否', () => {
  const { cur, applied, apply } = at5();
  cur.advance(5, 8, apply);
  applied.length = 0;
  assert.equal(cur.advance(8, 8, apply), 'dropped', '空区间');
  assert.equal(cur.advance(8, 7, apply), 'dropped', '区间倒着走');
  assert.deepEqual(applied, []);
  assert.equal(cur.seq, 8);
  assert.equal(cur.resumable(), true, '丢弃不算断档');
  const stale = at5();
  stale.cur.distrust();
  assert.equal(stale.cur.advance(5, 5, stale.apply), 'dropped');
  assert.equal(stale.cur.resumable(), false, '本来不可信的，丢一帧也不会变可信');
});

test('落状态时抛错：异常冒泡、游标不动；服务端重发同一区间还能落', () => {
  const { cur } = at5();
  assert.throws(() => cur.advance(5, 8, () => { throw new Error('坏增量'); }), /坏增量/);
  assert.equal(cur.seq, 5, '状态没落下，游标不许走');
  assert.equal(cur.resumable(), true, '也不算断档');
  const seen = [];
  assert.equal(cur.advance(5, 8, () => seen.push(cur.seq)), 'applied');
  assert.deepEqual(seen, [5]);
  assert.equal(cur.seq, 8);
});

test('断档之外的原因要重来（distrust）：序号留着、转为不可信；服务端说能续传（trust）就恢复', () => {
  const { cur, applied, apply } = at5();
  cur.advance(5, 8, apply);
  cur.distrust();
  assert.equal(cur.seq, 8, '序号留着：服务端说能续传时还要用');
  assert.equal(cur.resumable(), false);
  cur.trust();
  assert.equal(cur.resumable(), true);
  assert.equal(cur.advance(8, 9, apply), 'applied', '序号还在：衔接得上');
});

test('作废游标（reset）：归零、不可信；一份快照落账才恢复', () => {
  const { cur } = at5();
  cur.advance(5, 8, () => {});
  cur.reset();
  assert.equal(cur.seq, 0);
  assert.equal(cur.resumable(), false);
  cur.trust();
  assert.equal(cur.resumable(), false, '序号已经是零：就算可信也没有水位可带');
  cur.land(30);
  assert.equal(cur.resumable(), true);
});

test('以一份现成状态为起点（adopt）：只认它的序号，可信与否不变', () => {
  const fresh = seqState();
  fresh.adopt(12);
  assert.equal(fresh.seq, 12);
  assert.equal(fresh.resumable(), true, '起步算可信：垫着旧内容重来时报的是重连中');
  const { cur } = at5();
  cur.distrust();
  cur.adopt(12);
  assert.equal(cur.seq, 12);
  assert.equal(cur.resumable(), false, '不可信的时候垫一份，还是不可信');
});

// ---- 对照（变异）：拆掉一条规矩，对应断言必须红 ----

test('对照（变异）：序号不要求严格前进——不前进的区间被累加', async () => {
  const { cur, applied, apply } = at5(await mutant("      if (!(toSeq > seq)) return 'dropped';\n", ''));
  cur.advance(5, 8, apply);
  cur.advance(8, 8, apply);
  cur.advance(8, 7, apply);
  assert.deepEqual(applied, [5, 8, 8], '变异体：同一帧落了两次，旧帧也落了');
});

test('对照（变异）：不认区间衔接——断档的那一帧照样落', async () => {
  const { cur, applied, apply } = at5(await mutant("      if (fromSeq !== seq) { trusted = false; return 'gap'; }\n", ''));
  assert.equal(cur.advance(6, 9, apply), 'applied');
  assert.deepEqual(applied, [5], '变异体：中间断了一截也落，游标跟着跳到 9');
  assert.equal(cur.seq, 9);
  assert.equal(cur.resumable(), true);
});

test('对照（变异）：先走游标、后落状态——落状态抛错时状态与游标被拆开', async () => {
  const { cur } = at5(await mutant(/(\s*)apply\(\);[^\n]*\n(\s*)(seq = toSeq;)/, '$1$3\n$2apply();'));
  assert.throws(() => cur.advance(5, 8, () => { throw new Error('坏增量'); }));
  assert.equal(cur.seq, 8, '变异体：状态没落下，游标却走了——下一帧按衔接落上去，中间缺一段');
});

test('对照（变异）：断档不转为不可信——还当游标是可信的', async () => {
  const { cur, apply } = at5(await mutant("if (fromSeq !== seq) { trusted = false; return 'gap'; }",
                                          "if (fromSeq !== seq) { return 'gap'; }"));
  assert.equal(cur.advance(6, 9, apply), 'gap');
  assert.equal(cur.resumable(), true, '变异体：断档之后还以为可以带水位续传');
});

test('对照（变异）：快照落账不恢复可信——之后一直不能带水位', async () => {
  const { cur } = at5(await mutant('    land(toSeq) { seq = toSeq; trusted = true; },',
                                   '    land(toSeq) { seq = toSeq; },'));
  cur.distrust();
  cur.land(40);
  assert.equal(cur.seq, 40);
  assert.equal(cur.resumable(), false, '变异体：权威快照都落账了，还当成游标不可信');
});

test('对照（变异）：distrust 顺带归零——序号丢了，服务端说能续传也接不上', async () => {
  const { cur, apply } = at5(await mutant('    distrust() { trusted = false; },',
                                          '    distrust() { seq = 0; trusted = false; },'));
  cur.advance(5, 8, apply);
  cur.distrust();
  cur.trust();
  assert.equal(cur.seq, 0, '变异体：序号被清掉');
  assert.equal(cur.advance(8, 9, apply), 'gap', '变异体：服务端按原水位续传，本地接不上——再断一次档');
});
