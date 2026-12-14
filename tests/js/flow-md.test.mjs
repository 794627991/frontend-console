// 流出中的正文按块稳定（web/js/harness/flow/mdstream.js）：解析器与渲染器用 vendor 里那份 Markdown-it（配置与页面一致）。
// 每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import MarkdownIt from '../../vendor/markdown-it/dist/markdown-it.min.js';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const REL = 'harness/flow/mdstream.js';
const SRC = fs.readFileSync(path.join(projectRoot, 'web/js', REL), 'utf8');
const { blockStarts, createStreamMd, offsetOfLine } = await web(REL);
const md = new MarkdownIt({ html: false, linkify: false, typographer: false, breaks: false });
const parse = (t) => blockStarts(md.parse(t, {}));
const render = (t) => md.render(t);
const strip = (h) => h.replace(/\s+/g, ' ').trim();
const parts = (r) => r.done.map((b) => strip(b.html)).concat(strip(r.live));

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', REL);
}

/** 把一段正文按给定的步长一拍一拍喂进去，收每一步的结果（at 是这一拍喂到第几个字符）。 */
function play(text, stepLen, step) {
  const run = step || createStreamMd(parse, render);
  const out = [];
  for (let i = stepLen; i < text.length + stepLen; i += stepLen) {
    const at = Math.min(i, text.length);
    out.push(Object.assign({ at }, run(text.slice(0, at))));
  }
  return out;
}

/** 拼起来应该与整段渲染一样：稳定部分的 HTML 接上活动的最后一块，就是整段渲染的结果。 */
function whole(result, text) {
  assert.equal(parts(result).join(' '), strip(render(text)), '拼起来与整段渲染不一样');
}

/** 变异体上：拼起来必须与整段渲染不一样，不然这个对照失效了。 */
function broken(run, text, why) {
  assert.throws(() => whole(run(text), text), /拼起来与整段渲染不一样/, '对照自己失效了：' + why);
}

test('offsetOfLine：行首偏移；越界给长度', () => {
  assert.deepEqual([0, 1, 2, 3, 7].map((n) => offsetOfLine('a\nb\nc\nd', n)), [0, 2, 4, 6, 7]);
  assert.equal(offsetOfLine('', 0), 0);
  assert.equal(offsetOfLine('abc', 5), 3);
});

test('blockStarts：只认顶层块的开头；列表项、项里的段落、行内的、闭标签都不算', async () => {
  // 行：0「- a」1 空 2「- b」3 空 4「> 引用」5 空 6「| a | b |」
  assert.deepEqual(parse('- a\n\n- b\n\n> 引用\n\n| a | b |\n|---|---|\n| 1 | 2 |\n'), [0, 4, 6], '松散列表是一个块，引用、表格各一个');
  assert.deepEqual(parse('```js\nlet a;\n\nstill fence\n```\n\n尾\n'), [0, 6], '闭合的围栏是一个块');
  assert.deepEqual(parse('\n\n   \n'), [], '全是空白没有块');
  assert.deepEqual(parse('段一\n段二\n'), [0], '一个段落两行是一个块');
  // 对照：缩进层级不认了——列表项与项里的段落也被数成块的开头
  const flat = await mutant('if (t.level !== 0 || !t.map) continue;', 'if (!t.map) continue;');
  assert.notDeepEqual(flat.blockStarts(md.parse('- a\n\n- b\n', {})), [0], '对照自己失效了');
  // 对照：没有起止行的不排除——闭标签不带起止行，读它的起止行就崩
  const noMap = await mutant('if (t.level !== 0 || !t.map) continue;', 'if (t.level !== 0) continue;');
  assert.throws(() => noMap.blockStarts(md.parse('- a\n\n- b\n', {})), TypeError, '对照自己失效了');
});

test('一段一段长：后面起了新段落，前面的进稳定部分、活动的只剩最后一块；先稳定的那个块还是同一个对象', () => {
  const step = createStreamMd(parse, render);
  assert.deepEqual(parts(step('第一段')), ['<p>第一段</p>'], '只有一个块时没有稳定的部分');
  const two = step('第一段\n\n第');
  assert.deepEqual(parts(two), ['<p>第一段</p>', '<p>第</p>']);
  const more = step('第一段\n\n第二段\n\n第三段');
  assert.deepEqual(parts(more), ['<p>第一段</p>', '<p>第二段</p>', '<p>第三段</p>']);
  assert.equal(more.done[0], two.done[0], '先前稳定的那个块还是同一个对象：画上去的不重画');
  assert.deepEqual(more.done.map((b) => b.key), [0, 1]);
});

test('稳定部分只增不减：每一步都是上一步那个数组的延长、块对象不动；没新稳定的块时连数组都是同一个', async () => {
  const text = '一\n\n二\n\n三\n\n四\n\n五\n';
  const steps = play(text, 1);
  for (let i = 1; i < steps.length; i++) {
    const a = steps[i - 1].done, b = steps[i].done;
    assert.ok(b.length >= a.length && a.every((x, k) => b[k] === x), '第 ' + i + ' 步的稳定部分被改写了');
    if (a.length === b.length) assert.equal(b, a, '第 ' + i + ' 步没有新稳定的块，数组不该换');
  }
  whole(steps[steps.length - 1], text);
  const bad = await mutant('const out = { done, live: rest.trim() ? render(rest) : \'\' };', 'const out = { done: done.slice(), live: rest.trim() ? render(rest) : \'\' };');
  const run = bad.createStreamMd(parse, render);
  run('一\n\n二\n\n三');
  const x = run('一\n\n二\n\n三');
  const y = run('一\n\n二\n\n三四');
  assert.notEqual(y.done, x.done, '对照自己失效了：数组每次都换的话，没新稳定的块也要重画');
});

test('拼起来与整段渲染一样（性质：各种形态的正文、几种步长）', () => {
  const text = [
    '# 标题', '', '段落，带 **粗体**、`代码` 与 [链接](https://example.com)。', '',
    '- 一', '- 二', '  - 二点一', '', '1. 甲', '2. 乙', '', '> 引用一', '> 引用二', '',
    '| 列一 | 列二 |', '|---|---|', '| 1 | 2 |', '| 3 | 4 |', '',
    '```js', 'const a = 1;', 'console.log(a);', '```', '', '---', '', '收尾的一句。',
  ].join('\n') + '\n';
  for (const n of [1, 3, 7, 40]) {
    const steps = play(text, n);
    for (const s of steps) whole(s, text.slice(0, s.at));
  }
});

test('一拍里跨了几个块：前面的合在一个容器里稳定下来，活动的只剩最后一块', () => {
  const s = createStreamMd(parse, render)('一\n\n二\n\n三\n\n四');
  assert.deepEqual(s.done.map((b) => strip(b.html)), ['<p>一</p> <p>二</p> <p>三</p>']);
  assert.equal(strip(s.live), '<p>四</p>');
});

test('没闭合的代码围栏：整段都在围栏里，不切；闭合之后才稳定', () => {
  const open = '说明\n\n```python\ndef f():\n    return 1\n\n看起来像段落\n\n- 像列表\n';
  const steps = play(open, 5);
  const s = steps[steps.length - 1];
  assert.deepEqual(s.done.map((b) => strip(b.html)), ['<p>说明</p>'], '只有说明稳定了');
  assert.equal((s.live.match(/<pre>/g) || []).length, 1, '围栏是一整块');
  assert.ok(s.live.includes('看起来像段落'), '围栏里的字面量还在围栏里');
  assert.equal(s.live.includes('<ul>'), false, '围栏里的「- 像列表」没画成列表');
  for (const x of steps) whole(x, open.slice(0, x.at));
  const closed = open + '```\n\n后面的一段\n';
  const c = play(closed, 5);
  const last = c[c.length - 1];
  assert.ok(last.done.some((b) => b.html.includes('<pre>')), '闭合后的围栏进了稳定部分');
  assert.equal(strip(last.live), '<p>后面的一段</p>');
  for (const x of c) whole(x, closed.slice(0, x.at));
});

test('松散列表、引用、表格在长的时候是一个块，不被空行切开', () => {
  for (const [text, mark] of [
    ['- 甲\n\n- 乙\n\n- 丙\n', '<ul>'],
    // 引用块之间隔着空行就是两个块；引用里用空的「>」行分段才是一个块在长
    ['> 一\n>\n> 二\n', '<blockquote>'],
    ['| a |\n|---|\n| 1 |\n| 2 |\n', '<table>'],
  ]) {
    const s = play(text, 2).pop();
    assert.equal(s.done.length, 0, mark + ' 还在长：没有稳定的部分');
    assert.equal(strip(s.live), strip(render(text)), mark + ' 活动的就是整块');
  }
});

test('文本换了一份（不是原先那一份往后长）：稳定部分作废、从头来', async () => {
  const step = createStreamMd(parse, render);
  step('甲\n\n乙\n\n丙');
  assert.equal(step('甲\n\n乙\n\n丙').done.length, 1, '同一份还是它（一次给全文：前两段合成一个稳定容器）');
  const again = step('丁\n\n戊\n\n己');
  assert.deepEqual(parts(again), ['<p>丁</p> <p>戊</p>', '<p>己</p>']);
  const short = step('丁');
  assert.deepEqual(parts(short), ['<p>丁</p>']);
  const bad = await mutant("if (done.length && !src.startsWith(head)) { cut = 0; head = ''; done = []; }", '');
  const run = bad.createStreamMd(parse, render);
  run('甲\n\n乙\n\n丙');
  broken(run, '丁\n\n戊\n\n己');
});

test('同一个文本调几遍是同一个结果对象，稳定部分不重复累加', () => {
  const step = createStreamMd(parse, render);
  const text = '甲\n\n乙\n\n丙';
  const a = step(text);
  assert.equal(step(text), a);
  assert.equal(step(text), a);
});

test('行尾：\\r\\n 的与 \\n 的分块一样；孤立的 \\r 也按换行算（Markdown 实例就这么数的）', async () => {
  const want = [['<p>甲</p> <p>乙</p>'], '<p>丙</p>'];
  const lf = createStreamMd(parse, render), crlf = createStreamMd(parse, render), cr = createStreamMd(parse, render);
  assert.deepEqual([lf('甲\n\n乙\n\n丙').done.map((b) => strip(b.html)), strip(lf('甲\n\n乙\n\n丙').live)], want);
  assert.deepEqual([crlf('甲\r\n\r\n乙\r\n\r\n丙\r\n').done.map((b) => strip(b.html)), strip(crlf('甲\r\n\r\n乙\r\n\r\n丙\r\n').live)], want);
  assert.deepEqual(parts(cr('甲\r乙\r\r丙')), ['<p>甲 乙</p>', '<p>丙</p>'], '甲、乙是同一段落的两行');
  assert.equal(strip(cr('甲\r乙\r\r丙丁').live), '<p>丙丁</p>', '接着长的接在活动的那一块上');
  // 对照：行尾不归一——孤立的 \r 在原文里找不到行首，整段被当成稳定下来的，下一拍把最后一块劈开
  const bad = await mutant("const src = text.indexOf('\\r') < 0 ? text : text.replace(/\\r\\n?/g, '\\n');", 'const src = text;');
  const run = bad.createStreamMd(parse, render);
  run('甲\r乙\r\r丙');
  broken(run, '甲\r乙\r\r丙丁');
});

test('每拍只解析活动的部分：长正文逐拍推进，单拍解析量不随正文变长', () => {
  const paras = [];
  for (let i = 0; i < 120; i++) paras.push('第 ' + i + ' 段：' + '字'.repeat(40));
  const text = paras.join('\n\n') + '\n';
  let chars = 0, widest = 0;
  const sized = createStreamMd((t) => { chars += t.length; widest = Math.max(widest, t.length); return parse(t); }, render);
  const steps = play(text, 21, sized);
  assert.ok(steps.length > 200);
  // 全文约 7000 字；每拍都解析全文的话总量是「拍数 × 全文长度」，实际远小于它；单次解析的只有活动的最后一段
  assert.ok(chars * 6 < steps.length * text.length, '解析量 ' + chars + ' 对每拍整解析的 ' + steps.length * text.length);
  assert.ok(widest < text.length / 10, '单次解析了 ' + widest + ' 个字符：活动的部分不该这么长');
  whole(steps[steps.length - 1], text);
});

test('对照（变异）：切点放错——还在长的那一块被当成稳定的、或稳定点切进了它的头一行', async () => {
  const line = 'const at = offsetOfLine(tail, starts[starts.length - 1]);';
  for (const [to, why] of [['const at = tail.length;', '还在长的块被当成稳定的，一个段落被劈成两个'],
                           ['const at = offsetOfLine(tail, starts[starts.length - 1] + 1);', '稳定点落进了还在长的块']]) {
    const bad = await mutant(line, to);
    const run = bad.createStreamMd(parse, render);
    run('甲\n\n乙');
    broken(run, '甲\n\n乙丙\n\n丁', why);
  }
});
