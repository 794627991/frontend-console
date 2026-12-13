// 读到哪儿了（web/js/harness/flow/reading.js）：切走时量下视口停在哪个回合上，切回来照它滚回去。
//
// 它的量与滚回要真实排版：这里用假的排版本单测（回合在「文档」里的位置固定，相对视口的位置随容器的滚动算）。
// 直接按 ES 模块加载真的它，每条带变异对照（改坏一处源码再加载，对应断言必须红）。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/reading.js'), 'utf8').replace(/\r\n/g, '\n');
const reading = await web('harness/flow/reading.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/reading.js');
}

// 假的排版：回合在「文档」里的位置固定（顶边 y、高 h），相对视口的位置随容器的滚动算；整列 1000 高，
// 视口 200 高，所以最多滚到 800
function page(scrollTop, boxes, flowTop = 0, clientHeight = 200) {
  let st = scrollTop;
  const flow = { scrollHeight: 1000, clientHeight, clientTop: 0, top: flowTop,
    getBoundingClientRect() { return { top: this.top }; } };
  Object.defineProperty(flow, 'scrollTop', {
    get: () => st,
    set: (v) => { st = Math.max(0, Math.min(1000 - clientHeight, v)); },
  });
  flow.children = boxes.map(([key, y, h]) => ({ dataset: key ? { turn: key } : {}, y, h, offsetHeight: h,
    classList: { contains: (c) => c === 'fl-turn' && !!key && key[0] !== '@' },
    getBoundingClientRect() { const t = this.y - flow.scrollTop; return { top: t, bottom: t + this.h }; } }));
  return flow;
}
// 内容列：回合既是它的直接子节点，也能按 data-turn 找（虚拟列表下回合各自包在一层壳里，只有后一条路认得到）
const colOf = (flow) => ({
  children: flow.children,
  querySelectorAll: (sel) => (sel === '[data-turn]' ? flow.children.filter((n) => n.dataset.turn) : []),
});
/** 回合各自包在一层壳里的内容列（虚拟列表的样子）：直接子节点是壳，壳里才是回合。 */
const wrappedOf = (flow) => ({
  children: flow.children.map((n) => ({ dataset: {} })),
  querySelectorAll: (sel) => (sel === '[data-turn]' ? flow.children.filter((n) => n.dataset.turn) : []),
});
// 「还有更早的 N 轮」那一行（0~100）、t1（100~400）、t2（400~740）、t3（740~1000）
const KIDS = [['', 0, 100], ['t1', 100, 300], ['t2', 400, 340], ['t3', 740, 260]];

test('读到哪儿了：贴着底的不记；读在中间记「视口顶落在哪个回合里、它的顶边离视口顶多远」', async () => {
  const { where, back } = reading;
  assert.equal(where(page(800, KIDS), colOf(page(800, KIDS))), null, '离底 0：贴着底');
  assert.equal(where(page(650, KIDS), colOf(page(650, KIDS))), null, '离底 150：还贴着底');
  let flow = page(649, KIDS);
  assert.deepEqual(where(flow, colOf(flow)), { key: 't2', off: -249 }, '视口顶落在第二个回合里面 249');
  // 虚拟列表的样子（回合各自包在一层壳里、不是内容列的直接子节点）：量与滚回一样认
  flow = page(649, KIDS);
  assert.deepEqual(where(flow, wrappedOf(flow)), { key: 't2', off: -249 }, '回合包在壳里：按 data-turn 找得到');
  // 视口顶卡在两个回合之间那一小段空隙：记下面那一个（正的偏移）
  flow = page(310, [['', 0, 100], ['t1', 100, 200], ['t2', 330, 400]]);
  assert.deepEqual(where(flow, colOf(flow)), { key: 't2', off: 20 });
  flow = page(310, [['', 0, 30]]);
  assert.equal(where(flow, colOf(flow)), null, '内容列里一个回合都没有');
  flow = page(310, KIDS);
  assert.equal(where(flow, null), null, '还没有内容列');
  // 对照一：按「顶边过了视口顶」找——读在回合中段时会记到下一个回合头上
  const wrong = await mutant('if (box.bottom > top) return { key: node.dataset.turn, off: box.top - top };',
    'if (box.top > top) return { key: node.dataset.turn, off: box.top - top };');
  assert.deepEqual(wrong.where(page(649, KIDS), colOf(page(649, KIDS))), { key: 't3', off: 91 }, '变异体记错了回合');
  // 对照二：贴底的门限不看——贴着底也记
  const always = await mutant('  if (!(gap > NEAR_BOTTOM)) return null;\n', '');
  assert.deepEqual(always.where(page(800, KIDS), colOf(page(800, KIDS))), { key: 't3', off: -60 },
    '对照自己失效了：不看门限时贴着底也记了位置');
});

test('滚回去：照记下的偏移把回合顶边对回去，返回这一帧量到的偏差（写之前量的）；那个回合不在窗口里就交给调用方贴底', async () => {
  const { back } = reading;
  // 容器在页面里的位置与它自己的边框都算
  const flow = page(800, [['t1', 100, 300], ['t2', 400, 340]], 300);
  flow.clientTop = 1;
  assert.equal(back(flow, colOf(flow), { key: 't2', off: -249 }), -452);
  assert.equal(flow.scrollTop, 348, '400 − 348 − 301 = −249：对回去了');
  assert.equal(back(flow, colOf(flow), { key: 't2', off: -249 }), 0, '已经在那儿：不动');
  assert.equal(flow.scrollTop, 348);
  assert.equal(back(flow, colOf(flow), { key: 't2', off: -100 }), -149);
  assert.equal(flow.scrollTop, 199, '当初读得靠下一些：往下多滚');
  // 要回到的位置超出了能滚到的范围（上面没有那么多内容）：被截在顶上，如实报偏差，调用方接着校正或者认了
  assert.equal(back(flow, colOf(flow), { key: 't2', off: 900 }), -1000);
  assert.equal(flow.scrollTop, 0);
  flow.scrollTop = 500;
  assert.equal(back(flow, colOf(flow), { key: 't9', off: 0 }), null, '那个回合不在窗口里了');
  assert.equal(flow.scrollTop, 500, '不动，交给调用方贴底');
  // 回合包在壳里：一样找得到
  const w = page(0, [['t1', 100, 300], ['t2', 400, 340]]);
  back(w, wrappedOf(w), { key: 't2', off: -100 });
  assert.equal(w.scrollTop, 500, '回合顶边 400 + 100');
  // 对照一：滚回去不管记下的偏移，把回合顶边对到视口顶上
  const stiff = await mutant('const rest = node.getBoundingClientRect().top - top - pos.off;',
    'const rest = node.getBoundingClientRect().top - top;');
  const pos = { key: 't2', off: -100 };
  const f1 = page(0, [['t1', 100, 300], ['t2', 400, 340]]);
  const f2 = page(0, [['t1', 100, 300], ['t2', 400, 340]]);
  back(f1, colOf(f1), pos);
  stiff.back(f2, colOf(f2), pos);
  assert.deepEqual([f1.scrollTop, f2.scrollTop], [500, 400], '正版回到了当初读到的那一行，变异体把回合整个顶到视口上');
  // 对照二：那个回合找不到也硬滚（拿不到节点时把 scrollTop 加了一个 NaN 之外的东西会露出来——这里钉它原样返回
  // 一个「找到了」的数）
  const blind = await mutant('  if (!node) return null;\n', '  if (!node) return 0;\n');
  const f3 = page(500, [['t1', 100, 300]]);
  assert.deepEqual([back(f3, colOf(f3), { key: 't9', off: 0 }), blind.back(f3, colOf(f3), { key: 't9', off: 0 })], [null, 0],
    '对照自己失效了：找不到回合时变异体不说 null');
});

test('内容列里回合的节点：按它自己的 key 找；没挂在页面上（虚拟列表里滚出视口的）是 null', () => {
  const { turnNode } = reading;
  const flow = page(0, KIDS);
  const col = wrappedOf(flow);
  assert.equal(turnNode(col, 't2'), flow.children[2]);
  assert.equal(turnNode(col, 't9'), null);
  assert.equal(turnNode(col, ''), null, '没有 key 不找');
  assert.equal(turnNode(null, 't2'), null);
  // 对照：不看 key，头一个带 data-turn 的就当是它
  const src = SRC.replace("if (n.dataset.turn === key) return n;", "if (n.dataset.turn) return n;");
  assert.notEqual(src, SRC);
  return loadSource(src + '\n// ' + Math.random() + '\n', 'harness/flow/reading.js').then((bad) => {
    assert.equal(bad.turnNode(col, 't9'), flow.children[1], '对照自己失效了：不看 key 时找不到的也回了别的回合');
  });
});
