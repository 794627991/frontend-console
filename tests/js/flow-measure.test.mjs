// 会话流的测高与前插 / 取页的滚动判定（web/js/harness/flow/measure.js、scrolling.js）：纯函数，节点换成假对象。
// 带上超长会话的形态：一个回合一万四千像素、首屏从它中间截断、往前取页时序号整体后移、同一拍里别的行从估高换成真高；
// 占位行靠位移排到位、位移之后的盒子在半像素上来回跳。
// 每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow', rel), 'utf8');
const SRC = { measure: read('measure.js'), scrolling: read('scrolling.js') };
const measure = await web('harness/flow/measure.js');
const scrolling = await web('harness/flow/scrolling.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(which, from, to) {
  const bad = SRC[which].replace(from, to);
  assert.notEqual(bad, SRC[which], '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/' + which + '.js');
}

/** 假的占位行：带回合号与序号，布局多高由 height 给。 */
function row(key, index, height) {
  return { dataset: { key, index: String(index) }, offsetHeight: height };
}

/** 假的占位行，布局高 1311.5：位移之后的盒子照浏览器的 32 位浮点算——位移的小数部分不同，量出来在 1311.5 两侧差千分之一。 */
function halfPixel(key, index) {
  const el = row(key, index, 1312);
  el.style = { transform: 'translateY(7811.22px)' };
  el.getBoundingClientRect = () => {
    // 抖向哪一侧看位移的百分位（照实测：同一个盒子，位移的小数部分一变就换一个数）
    const at = Number(/translateY\(([\d.]+)px\)/.exec(el.style.transform)[1]);
    const cent = Math.round(at * 100) % 10;
    return { height: 1311.5 + (cent < 5 ? -0.0005 : 0.0005) };
  };
  return el;
}

test('记下的各回合高度：覆盖旧的、超了上限挤掉最久没量的', async () => {
  const { remember, HEIGHT_CACHE_MAX } = measure;
  const h = new Map();
  remember(h, 'a', 100);
  remember(h, 'b', 200);
  remember(h, 'a', 14178);
  assert.deepEqual([...h], [['b', 200], ['a', 14178]], '再记一次挪到最后：挤的时候先挤最久没量的');
  for (let i = 0; i < HEIGHT_CACHE_MAX; i++) remember(h, 't' + i, i + 1);
  assert.equal(h.size, HEIGHT_CACHE_MAX);
  assert.equal(h.has('b'), false, '最久没量的那个被挤掉');
  assert.equal(h.has('a'), false);
  assert.equal(h.has('t' + (HEIGHT_CACHE_MAX - 1)), true, '最新的留着');
  const bad = await mutant('measure', '  if (heights.size > HEIGHT_CACHE_MAX) heights.delete(heights.keys().next().value);\n', '');
  const h2 = new Map();
  for (let i = 0; i < HEIGHT_CACHE_MAX + 1; i++) bad.remember(h2, 't' + i, i + 1);
  assert.equal(h2.size, HEIGHT_CACHE_MAX + 1, '对照：不挤就越积越多');
});

test('量一个占位行：高度记在它自己带的回合号上，不看序号', async () => {
  const { measureItem } = measure;
  const h = new Map();
  // 一个回合一万四千像素；往前取页之后它的序号从 2 挪到 5，节点还是那个节点
  const big = row('turn_big', 2, 14178);
  assert.equal(measureItem(big, h), 14178);
  big.dataset.index = '5';
  assert.equal(measureItem(big, h), 14178);
  assert.deepEqual([...h], [['turn_big', 14178]]);
  // 只取布局高度：位移之后的盒子量出来是别的数也不看
  const seen = halfPixel('turn_small', 5);
  assert.equal(measureItem(seen, h), 1312);
  assert.equal(h.get('turn_small'), 1312);
  // 量出来是零的（离屏时排成收起）不记；没有回合号的也不记
  assert.equal(measureItem(row('', 0, 0), h), 0);
  assert.equal(measureItem(row('turn_hidden', 0, 0), h), 0);
  assert.equal(h.has('turn_hidden'), false);
  assert.equal(measureItem({ offsetHeight: 72 }, h), 72);
  const bad = await mutant('measure', '  if (key && h > 0) remember(heights, key, h);\n', '');
  const h2 = new Map();
  bad.measureItem(row('turn_big', 2, 14178), h2);
  assert.equal(h2.size, 0, '对照：不记的话切走再切回来只能按估高排');
});

test('回答虚拟器「这一轮多高」：量出来是零（面板藏起来、离屏排成收起）交回它此刻排的高度，不照实交零', async () => {
  const { measureItem, sizeFor } = measure;
  const h = new Map();
  const table = [{ key: 'a', size: 300 }, { key: 'b', size: 572 }, { key: 'c', size: 80 }];
  // 量到有效高度：就是它（并且记下）
  const live = row('b', 1, 572);
  assert.equal(sizeFor(live, measureItem(live, h), table), 572);
  assert.deepEqual([...h], [['b', 572]]);
  // 藏起来的那一拍布局高度是零：交回排位表里这一轮的高度，虚拟器算出来「没变」、不重写
  const hidden = row('b', 1, 0);
  assert.equal(sizeFor(hidden, measureItem(hidden, h), table), 572);
  assert.equal(h.get('b'), 572, '零不记');
  // 没量过的回合在藏起来的那一拍挂上：交回它的估高
  const fresh = row('c', 2, 0);
  assert.equal(sizeFor(fresh, measureItem(fresh, h), table), 80);
  // 排位表里没有这个序号、或者根本没给排位表：交零——虚拟器对排位表里没有的序号什么都不做
  assert.equal(sizeFor(row('x', 9, 0), 0, table), 0);
  assert.equal(sizeFor(row('x', 1, 0), 0, null), 0);
  assert.equal(sizeFor(null, 0, table), 0);
  // 对照两处：照实交零 / 不看排位表——挂着的这一轮在列表里占的高度就成了零，总高当场塌掉
  // 变异串带上函数头：「有效高度就返回」这一行这个文件里有两处（另一处在 sizeEstimate 里），不带上下文会改错函数
  const honest = await mutant('measure', 'measurements) {\n  if (h > 0) return h;\n', 'measurements) {\n  return h;\n');
  assert.equal(honest.sizeFor(hidden, 0, table), 0, '对照：照实交零');
  const blind = await mutant('measure', '  return m ? m.size : 0;\n', '  return 0;\n');
  assert.equal(blind.sizeFor(hidden, 0, table), 0, '对照：不看排位表');
  assert.equal(blind.sizeFor(fresh, 0, table), 0, '对照：没量过的也不交回估高');
  // 接线：时间线交给虚拟器的量法经它回答；占位行的量只经这一个口（库自带的那套在面板藏起来的那一拍会照实交零）
  const tl = read('timeline.jsx');
  assert.match(tl, /sizeFor\(el, measureItem\(el, heights\), inst \? inst\.getMeasurements\(\) : null\)/);
  assert.match(tl, /ref=\{virtualizer\.measureElement\}/);
});

test('量的是布局高度：占位行靠位移排到位，位移之后的盒子在半像素上来回跳——不许被当成高度变了', async () => {
  const { applySizes, measureItem } = measure;
  const h = new Map();
  const el = halfPixel('turn_half', 4);
  const got = [];
  const measureAll = () => applySizes([el], h, (i, v) => got.push(v));
  assert.equal(measureAll(), 1, '头一回算变了');
  // 重排把这一行挪到别的小数位置上：位移之后的盒子量出来换了一个数，布局高度没变
  for (const at of ['7811.26px', '4229.22px', '10768.3px', '7811.22px']) {
    el.style.transform = 'translateY(' + at + ')';
    assert.equal(measureAll(), 0, '位移到 ' + at + '：高度没变，调用方不必重画');
  }
  assert.deepEqual(got, [1312, 1312, 1312, 1312, 1312], '交给虚拟器的始终是同一个数');
  assert.equal(measureItem(el, h), 1312, '虚拟器挂载时量的那一下也是它');
  // 对照：改回量位移之后的盒子——同一个节点，位移换了就换一个数，量一次变一次
  const bad = await mutant('measure', '  return el.offsetHeight;\n', '  return Math.round(el.getBoundingClientRect().height);\n');
  const hb = new Map();
  const seen = [];
  let flips = 0;
  let was = null;
  for (const at of ['7811.22px', '7811.26px', '7811.22px', '7811.26px']) {
    el.style.transform = 'translateY(' + at + ')';
    const changed = bad.applySizes([el], hb, (i, v) => seen.push(v));
    const now = hb.get('turn_half');
    if (was !== null && now !== was) flips++;
    was = now;
    if (flips === 1) assert.equal(changed, 1, '对照：布局没变也说变了');
  }
  assert.equal(flips, 3, '对照：四次里换了三次数，每次都重画');
  assert.deepEqual([...new Set(seen)].sort(), [1311, 1312]);
});

test('一批占位行逐个重量：新高度逐个交给虚拟器，返回高度变了的行数', async () => {
  const { applySizes } = measure;
  const h = new Map();
  const got = [];
  // 两个回合序号相同也不要紧：谁的高度交给谁，看的是节点身上的序号
  const rows = [row('turn_head', 1, 256), row('turn_big', 2, 5546)];
  assert.equal(applySizes(rows, h, (i, v) => got.push([i, v])), 2, '头一回都算变了');
  assert.deepEqual(got, [[1, 256], [2, 5546]]);
  got.length = 0;
  assert.equal(applySizes(rows, h, (i, v) => got.push([i, v])), 0, '高度没变：调用方不必重画');
  assert.deepEqual(got, [[1, 256], [2, 5546]], '高度照交（虚拟器自己比）：调用方按返回值决定重不重画');
  got.length = 0;
  // 大回合又长高了（更早的页接上）
  rows[1] = row('turn_big', 2, 14178);
  assert.equal(applySizes(rows, h, (i, v) => got.push([i, v])), 1);
  assert.equal(h.get('turn_big'), 14178);
  // 给观察记录也行；零高的、序号不是整数的跳过
  got.length = 0;
  assert.equal(applySizes([{ target: row('turn_a', 3, 190), borderBoxSize: [{ blockSize: 190 }] }, row('turn_zero', 4, 0), row('turn_nan', 'x', 56)], h, (i, v) => got.push([i, v])), 1);
  assert.deepEqual(got, [[3, 190]]);
  const bad = await mutant('measure', '    if (heights.get(key) !== h) changed++;\n', '    changed++;\n');
  const h2 = new Map();
  const rows2 = [row('turn_big', 2, 14178)];
  bad.applySizes(rows2, h2, () => {});
  assert.equal(bad.applySizes(rows2, h2, () => {}), 1, '对照：不比记下的高度，没变也算变了，每帧都白重画一遍');
});

test('头一帧停在哪儿：读在中间就按记下的高度估出那个回合的位置，没量过的按给的那个估（一个数，或者一个函数）', async () => {
  const { startOffset, remember } = measure;
  const MAX = Number.MAX_SAFE_INTEGER;
  const h = new Map();
  remember(h, 'turn_big', 14178);
  // 尾部 60 行只有被截断的大回合；读在它后面的一个小回合里（它前面有两个没量过的小回合）
  const units = [{ key: 'turn_big' }, { key: 'turn_msg_1' }, { key: 'turn_msg_2' }];
  assert.equal(startOffset(units, h, null, 429), MAX, '没读过：从底部起');
  assert.equal(startOffset(units, h, { key: 'turn_msg_2', off: -1984 }, 429), 14178 + 429 + 1984,
    '回合顶在视口顶上面 1984：滚动位置在回合顶下面 1984');
  assert.equal(startOffset(units, h, { key: 'turn_msg_2', off: 12 }, 429), 14607 - 12, '回合顶在视口顶下面 12：往上让 12');
  assert.equal(startOffset(units, h, { key: 'turn_gone', off: -10 }, 429), MAX, '读的那个回合已经不在了：从底部起');
  const bad = await mutant('measure', '    if (u.key === read.key) return Math.max(0, top - read.off);\n', '    if (u.key === read.key) return top - read.off;\n');
  assert.equal(bad.startOffset(units, h, { key: 'turn_msg_2', off: 99999 }, 429), -85392, '对照：不夹到零，负的位置交给浏览器会被当成零');
  // 对照：偏移的符号反回来——读在回合中间时回合顶在视口顶上面、偏移是负的，反了就成了加，首帧落在镜像的位置
  const flip = await mutant('measure', 'return Math.max(0, top - read.off);', 'return Math.max(0, top + read.off);');
  assert.equal(flip.startOffset(units, h, { key: 'turn_msg_2', off: -1984 }, 429), 14178 + 429 - 1984, '对照：符号反了');
  // 没量过的回合按函数估（与虚拟器同一个估法）：这几个单元没有行数，按给的那个底
  const est = measure.sizeEstimate(h, units, 72);
  assert.equal(startOffset(units, h, { key: 'turn_msg_2', off: -1984 }, est), 14178 + 72 + 1984);
  const bad2 = await mutant('measure', "  const est = typeof sizeOf === 'function' ? sizeOf : () => sizeOf;\n", '  const est = () => sizeOf;\n');
  assert.ok(Number.isNaN(bad2.startOffset(units, h, { key: 'turn_msg_2', off: -1984 }, est)), '对照：给的函数不认，位置算成了 NaN');
});

test('没量过的回合按行数估高：一行多高取量过的回合平均，一个量过的都没有按 28；最小是给的那个底', async () => {
  // 不给记估高的那一份（第四个参数）：每次按平均行高现算
  const { rowHeight, sizeEstimate, remember } = measure;
  const h = new Map();
  remember(h, 'a', 300);                     // 量过的那个回合 10 行
  const units = [{ key: 'a', rows: new Array(10).fill({}) }, { key: 'b', rows: new Array(50).fill({}) }];
  assert.equal(rowHeight(h, units, 99), 30, '300 像素 10 行');
  const est = sizeEstimate(h, units, 72);
  assert.deepEqual([est(units[0]), est(units[1])], [300, 1500], '量过的按量到的；没量过的 50 行 × 30');
  // 记下的高度里有早就不在手里的回合：不算进来
  remember(h, 'gone', 9000);
  assert.equal(rowHeight(h, units, 99), 30);
  // 一个量过的都没有：一行按 28；连行数都没有的按给的那个底
  const bare = [{ key: 'x', rows: new Array(4).fill({}) }, { key: 'y', rows: [] }];
  const est2 = sizeEstimate(new Map(), bare, 72);
  assert.deepEqual([est2(bare[0]), est2(bare[1])], [112, 72]);
  // 对照：没量过的还按一屏估——上千行的回合会估矮几十倍，跳过去时它根本挂不到页面上
  const bad = await mutant('measure', '    const px = Math.max(minH, rows * row);\n', '    const px = minH;\n');
  assert.equal(bad.sizeEstimate(h, units, 72)(units[1]), 72, '变异体：50 行的回合估成一屏');
});

test('没量过的回合估一次就定：记下估过的那个数，之后平均行高变了它也不动，量到真高才换，行数变了才重估', async () => {
  const { sizeEstimate, remember, HEIGHT_CACHE_MAX } = measure;
  const h = new Map(), est = new Map();
  const a = { key: 'a', rows: new Array(10).fill({}) }, b = { key: 'b', rows: new Array(50).fill({}) };
  const units = [a, b];
  remember(h, 'a', 300);
  const of = () => sizeEstimate(h, units, 72, est);
  assert.deepEqual([of()(a), of()(b)], [300, 1500]);
  assert.deepEqual(est.get('b'), { rows: 50, px: 1500 }, '估过的记下了');
  // a 里点开了一颗按钮，高了三十倍：平均行高跟着变；b 没量过——估过的那个数不动
  remember(h, 'a', 9000);
  assert.equal(of()(b), 1500, 'b 还是估的那个数：点开一颗按钮不许让没量过的回合跟着伸缩');
  assert.equal(of()(a), 9000, 'a 量过：按量到的');
  assert.equal(sizeEstimate(h, units, 72)(b), 45000, '不给记估高的那一份：照每次按平均行高现算');
  // b 量到了真高：换真高
  remember(h, 'b', 3000);
  assert.equal(of()(b), 3000);
  // 新来的回合行数变了才重估（回合还在长）：一行取此刻的平均
  const grown = { key: 'c', rows: new Array(5).fill({}) };
  assert.equal(sizeEstimate(h, [...units, grown], 72, est)(grown), 5 * 200);
  // 记下的估高超了上限挤掉最久没估的
  for (let i = 0; i < HEIGHT_CACHE_MAX + 5; i++) {
    const one = { key: 't' + i, rows: [{}] };
    sizeEstimate(new Map(), [one], 72, est)(one);
  }
  assert.equal(est.size, HEIGHT_CACHE_MAX);
  assert.equal(est.has('b'), false, '最久没估的先挤掉');
  // 对照：不记——b 的估高跟着平均行高走，点开一颗按钮，上面几百个没量过的回合一起伸缩
  const bad = await mutant('measure', '    if (old && old.rows === rows) return old.px;\n', '');
  const h2 = new Map(), e2 = new Map();
  remember(h2, 'a', 300);
  assert.equal(bad.sizeEstimate(h2, units, 72, e2)(b), 1500);
  remember(h2, 'a', 9000);
  assert.equal(bad.sizeEstimate(h2, units, 72, e2)(b), 45000, '变异体：跟着平均行高伸缩');
});

test('跳到的回合没挂在页面上：这一帧滚多少去逼近——照挂着的离它最近的那个回合估；目标在它下面是正的，在上面是负的', async () => {
  const { seekTo, remember } = measure;
  const h = new Map();
  remember(h, 'near', 400);                   // 10 行，一行 40
  const hist = [
    { key: 't0', rows: new Array(20).fill({}) },
    { key: 'near', rows: new Array(10).fill({}) },
    { key: 't2', rows: new Array(30).fill({}) },
    { key: 'target', rows: new Array(5).fill({}) },
  ];
  // 两个起点之间隔的行数含挂着的那个回合自己的：它 10 行、中间那个 30 行。
  // near（序号 1）的顶边在视口顶上方 100 像素；目标（序号 3）的起点估在它下方 40 行 → 视口顶下方 1500
  assert.equal(seekTo(hist, h, 1, 3, -100), -100 + 40 * 40);
  assert.equal(seekTo(hist, h, 1, 0, -100), -100 - 20 * 40, '目标在它上面：往上滚');
  assert.equal(seekTo(hist, h, 2, 3, 50), 50 + 30 * 40, '紧挨着：隔的就是挂着的那个回合自己的高度');
  // 对照：「从谁到谁」排反了——目标在下面却往上滚，越滚越远
  const bad = await mutant('measure',
    '  return nearTop + rowsBetween(hist, nearIndex, targetIndex) * rowHeight(heights, hist, ROW_HEIGHT);\n',
    '  return nearTop + rowsBetween(hist, targetIndex, nearIndex) * rowHeight(heights, hist, ROW_HEIGHT);\n');
  assert.equal(bad.seekTo(hist, h, 1, 3, -100), -100 - 40 * 40, '变异体：朝相反的方向滚');
});

test('对照：逼近时不拿量过的高度算一行多高——全按 28 估，目标附近行高差得多就偏出去', async () => {
  const { remember } = measure;
  const h = new Map();
  remember(h, 'near', 4000);                  // 10 行，一行 400：满是大工具行的回合
  const hist = [{ key: 'near', rows: new Array(10).fill({}) }, { key: 'target', rows: new Array(10).fill({}) }];
  const bad = await mutant('measure', '  return nearTop + rowsBetween(hist, nearIndex, targetIndex) * rowHeight(heights, hist, ROW_HEIGHT);\n',
    '  return nearTop + rowsBetween(hist, nearIndex, targetIndex) * ROW_HEIGHT;\n');
  assert.equal(bad.seekTo(hist, h, 0, 1, 0), 280, '变异体：10 行估成 280');
  assert.equal(measure.seekTo(hist, h, 0, 1, 0), 4000, '原样：10 行 4000');
});

test('离顶多近往前取页、这一拍取不取', async () => {
  const { olderTrigger, olderWanted } = scrolling;
  assert.equal(olderTrigger(0), 64);
  assert.equal(olderTrigger(429), 858, '提前两个视口');
  assert.equal(olderTrigger(10), 64, '视口再小不低于 64');
  assert.equal(olderWanted(100, 429, true, false), true);
  assert.equal(olderWanted(858, 429, true, false), true, '正好在门槛上');
  assert.equal(olderWanted(859, 429, true, false), false);
  assert.equal(olderWanted(0, 429, true, true), false, '上一页还在路上');
  assert.equal(olderWanted(0, 429, false, false), false, '前头没有页了');
  const bad = await mutant('scrolling', '  return !!hasOlder && !loading && scrollTop <= olderTrigger(viewportHeight);\n', '  return !!hasOlder && scrollTop <= olderTrigger(viewportHeight);\n');
  assert.equal(bad.olderWanted(0, 429, true, true), true, '对照：在途也取，同一页叠着要好几遍');
});

test('视口下方快进视口的缺口：只在条顶还在视口底边之下时自动填（进了视口或在上方的都不填——填了就把读着的内容往下顶）；同一道填过一页、没滚动就不再填', async () => {
  const { gapNear, nearGap, gapFillDue } = scrolling;
  // 视口 400..1000（高 600），提前量 1200：缺口条顶边在 [1000, 2200] 里才填
  assert.equal(gapNear(1000, 400, 600), true, '条顶恰在视口底边');
  assert.equal(gapNear(2200, 400, 600), true, '提前量的边上');
  assert.equal(gapNear(2201, 400, 600), false, '离得太远');
  assert.equal(gapNear(999, 400, 600), false, '条露头一像素：进了视口就不自动填，要填点它');
  assert.equal(gapNear(500, 400, 600), false, '在视口里');
  assert.equal(gapNear(100, 400, 600), false, '在视口上方');
  assert.equal(gapNear(50, 0, 0), true, '视口高还没量出来：按最低的提前量算');
  // 对照：条进了视口也填——页插在视口里条下面，读着的内容被顶走一页
  const inside = await mutant('scrolling', '  return bottom <= y && y <= bottom + olderTrigger(viewportHeight);\n',
    '  return y <= bottom + olderTrigger(viewportHeight);\n');
  assert.equal(inside.gapNear(999, 400, 600), true, '变异体：露头就填');
  // 对照：提前量拿掉——条正好压在视口底边上才填，用户往下滚时多半来不及
  const lazy = await mutant('scrolling', '  return bottom <= y && y <= bottom + olderTrigger(viewportHeight);\n',
    '  return bottom <= y && y <= bottom;\n');
  assert.equal(lazy.gapNear(1500, 400, 600), false, '变异体：提前量里不填');
  // 清单里挑第一道在范围里的：按单元此刻排到多高，不是缺口单元的不算
  const hist = [{ key: 't1' }, { key: 'gap:101', gap: true, after: 50, before: 101 }, { key: 't2' }, { key: 'gap:301', gap: true, after: 250, before: 301 }];
  const at = [0, 1500, 900, 2000];
  assert.equal(nearGap(hist, (i) => [at[i]], 300, 600), hist[1], '第一道在视口下方的提前量里');
  assert.equal(nearGap(hist, (i) => [at[i]], 1000, 600), hist[3], '第一道进了视口不算，第二道在提前量里');
  assert.equal(nearGap(hist, (i) => [at[i]], 1400, 600), hist[3], '第二道的条顶恰在视口底边');
  assert.equal(nearGap(hist, (i) => [at[i]], 1401, 600), null, '第二道露头一像素：两道都不填');
  assert.equal(nearGap(hist, (i) => [at[i]], 0, 600), hist[1], '滚在顶上：下方提前量里的第一道照填');
  assert.equal(nearGap(hist, () => null, 300, 600), null, '没排上位的不算：虚拟器还没量到它');
  assert.equal(nearGap(hist, () => null, 0, 0), null, '视口高还没量出来：没排上位的不算');
  assert.equal(nearGap([], (i) => [0], 0, 600), null);
  // 对照：没排上位的按 0 算——视口高还没量出来时一道没排上位的缺口被当成就在眼前
  const blind = await mutant('scrolling', 'if (at && gapNear(at[0], scrollTop, viewportHeight)) return hist[i];',
    'if (gapNear(at ? at[0] : 0, scrollTop, viewportHeight)) return hist[i];');
  assert.equal(blind.nearGap(hist, () => null, 0, 0), hist[1], '变异体：算快进了');
  // 同一道缺口：填过一页之后还在范围里（缺口条留在原位、页接在它下面），用户没滚动就不再填
  const g = hist[1];
  assert.equal(gapFillDue(g, { after: 0, scrolled: true }), true, '头一回');
  assert.equal(gapFillDue(g, { after: 50, scrolled: false }), false, '刚填过、没滚动：不连着填');
  assert.equal(gapFillDue(g, { after: 50, scrolled: true }), true, '滚过一下：再填一页');
  assert.equal(gapFillDue(hist[3], { after: 50, scrolled: false }), true, '另一道缺口：照填');
  assert.equal(gapFillDue(null, { after: 0, scrolled: true }), false, '没有要填的');
  // 对照：把「没滚动就不再填」拿掉——视口不动也一路填到合上
  const chain = await mutant('scrolling', "  return !!gap && !(gap.after === filled.after && !filled.scrolled);\n", '  return !!gap;\n');
  assert.equal(chain.gapFillDue(g, { after: 50, scrolled: false }), true, '变异体：连着填');
});

test('前插之后滚动位置挪多少：只算插在原头一个单元前头的那一段', () => {
  const { prependShift } = scrolling;
  const at = { turn_a: 0, turn_b: 256, turn_c: 478 };
  // 照视图里查位置的做法：排不进列表的给 null
  const atOf = (k) => (at[k] === undefined ? null : at[k]);
  // 上一份的头一个是 turn_c，前头插进来 a、b（高 478）；同一拍里视口那一行从估高 429 换成真高 14178
  const units = [{ key: 'turn_a' }, { key: 'turn_b' }, { key: 'turn_c' }, { key: 'turn_big' }];
  assert.equal(prependShift('turn_c', units, atOf), 478, '挪的量就是它现在排到的位置，不含别的行长高的那一截');
  assert.equal(prependShift('turn_a', units, atOf), 0, '头一个没变：没有前插');
  assert.equal(prependShift('turn_x', units, atOf), 0, '整份换掉了（本地垫片被权威快照换掉）：不挪');
  assert.equal(prependShift('turn_c', [], atOf), 0, '清空了');
  assert.equal(prependShift('turn_c', units, () => null), 0, '它排不进列表（成了常驻的最后一轮）');
  assert.equal(prependShift(null, units, atOf), 0);
  assert.equal(prependShift('turn_c', units, () => -5), 0, '负的不挪');
});

test('对照：前插的判定拆掉哪一条都不行', async () => {
  const units = [{ key: 'turn_a' }, { key: 'turn_b' }, { key: 'turn_c' }];
  const at = (k) => ({ turn_a: 0, turn_b: 256, turn_c: 478 })[k] ?? null;
  const a = await mutant('scrolling', '  return units.some((u) => u.key === prevFirst) ? Math.max(0, atOf(prevFirst) || 0) : 0;\n', '  return units.some((u) => u.key === prevFirst) ? atOf(prevFirst) || 0 : 0;\n');
  assert.equal(a.prependShift('turn_c', units, () => -5), -5, '对照：不夹到零，往上倒着挪');
  const b = await mutant('scrolling', '  return units.some((u) => u.key === prevFirst) ? Math.max(0, atOf(prevFirst) || 0) : 0;\n', '  return Math.max(0, atOf(prevFirst) || 0);\n');
  assert.equal(scrolling.prependShift('turn_x', units, () => 400), 0, '原版：整份换掉了不挪，哪怕查位置的给了数');
  assert.equal(b.prependShift('turn_x', units, () => 400), 400, '对照：不判在不在，整份换掉也照挪');
});

test('某一行量出了新高度要不要按住视口：只补视口上方（含刚探出头上一点）的，跟着底部走的不补', async () => {
  const { holdForResize } = scrolling;
  assert.equal(holdForResize(12000, 12393, false), true, '行尾在视口顶上方：补');
  assert.equal(holdForResize(12393, 12393, false), true, '正好探出头上');
  assert.equal(holdForResize(12400, 12393, false), false, '视口里的行长高是内容真的长了');
  assert.equal(holdForResize(0, 12393, true), false, '贴着底：贴底自己去追');
  const bad = await mutant('scrolling', '  return !following && itemEnd <= viewTop;\n', '  return itemEnd <= viewTop;\n');
  assert.equal(bad.holdForResize(0, 12393, true), true, '对照：贴着底也补，同贴底叠成推过头');
});
