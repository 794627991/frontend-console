// 会话流里改动类工具的详情体（web/js/harness/flow/diff.js）：两段旧新文本怎么画成带行号的 diff，行号什么情况下
// 是文件里的真实行号，大文件 / 超长行 / 超出比法上限时怎么收。工具行怎么把它装进详情体另见 flow-tools.test.mjs。
//
// 行号是用户下过令的东西（用户拍板「完全参考 ZCode，反反复复修不好」）：这里逐条钉住「有基准就是真实行号，
// 折叠掉的、没画出来的行也要照推；没基准（没定位到）就不编，不拿片段里的序号冒充文件行号」。做法同 flow-model.test.mjs：按 ES 模块加载真的它们，只依赖 Node 内置
// 模块，不写盘。带变异对照。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';

const ROOT = projectRoot;
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/diff.js'), 'utf8');

stubWeb('core/util.js', 'export const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")\n'
  + '  .replace(/>/g, "&gt;").replace(/"/g, "&quot;");\nexport const showBanner = () => {};\n');

const { DIFF_LIMITS, cutNote, diffHtmlFor, diffParts, diffRows, rowsHtml } = await web('harness/flow/diff.js');
// 改动统计在工具摘要模块里
const { diffStat } = await web('harness/flow/toolmeta.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。file 是会话流模块目录下的文件名。 */
const SOURCE = { 'diff.js': SRC, 'toolmeta.js': fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/toolmeta.js'), 'utf8') };
async function mutantIn(file, from, to) {
  const good = SOURCE[file];
  const bad = good.replace(from, to);
  assert.notEqual(bad, good, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/' + file);
}
const mutant = (from, to) => mutantIn('diff.js', from, to);

// 行模型压成一行：没变的 =行号:文本，增 +行号:文本，删 -行号:文本，折叠 …行数，没显示 还有N行；没编行号的写 #
const brief = (rows) => rows.map((r) => (r.gap ? '…' + r.gap : r.rest ? '还有' + r.rest
  : r.op + (r.ln == null ? '#' : r.ln) + ':' + r.text)).join(' |');
const seq = (n, pre) => Array.from({ length: n }, (_, i) => pre + (i + 1)).join('\n');
const at = (rows, text) => rows.findIndex((r) => r.text === text);

// ---- 行号 ----

test('给了起始行：没变的行与新增的行是改完之后的行号，删掉的行是改动之前的行号', () => {
  const rows = diffRows('a\nb\nc\nd\ne', 'a\nb\nX\nd\ne', 259);
  assert.equal(brief(rows), '=259:a |=260:b |-261:c |+261:X |=262:d |=263:e');
});

test('增删行数不一样：两侧的行号各推各的', () => {
  const rows = diffRows('l1\nl2\nl3\nl4\nl5', 'l1\nl2\nN1\nN2\nN3\nl4\nl5', 10);
  assert.equal(brief(rows), '=10:l1 |=11:l2 |-12:l3 |+12:N1 |+13:N2 |+14:N3 |=15:l4 |=16:l5');
});

test('没给起始行（没定位到）就不编行号：不拿片段里的序号冒充文件行号；给了 0 是从第 1 行起编（整份写出）', () => {
  assert.equal(brief(diffRows('', 'a\nb\nc')), '+#:a |+#:b |+#:c');
  assert.equal(brief(diffRows('a\nb', '')), '-#:a |-#:b');
  assert.equal(brief(diffRows('a\nb', 'a\nX')), '=#:a |-#:b |+#:X');
  assert.equal(brief(diffRows('', 'a\nb\nc', 0)), '+1:a |+2:b |+3:c');
  assert.equal(brief(diffRows('a\nb', 'a\nX', 0)), '=1:a |-2:b |+2:X');
});

test('没有差异给空数组', () => {
  assert.deepEqual(diffRows('a\nb', 'a\nb', 9), []);
  assert.deepEqual(diffRows('', ''), []);
  assert.deepEqual(diffRows(undefined, null), []);
});

test('起始行是 1 与不是正数：1 是文件第一行；数字但不是正数当从第 1 行起编；不是数字就不编', () => {
  assert.equal(brief(diffRows('a\nb', 'X\nb', 1)), '-1:a |+1:X |=2:b');
  for (const v of [0, -3, NaN]) {
    assert.equal(brief(diffRows('a\nb', 'X\nb', v)), '-1:a |+1:X |=2:b', '起始行 ' + String(v));
  }
  for (const v of ['259', null, undefined, [259]]) {
    assert.equal(brief(diffRows('a\nb', 'X\nb', v)), '-#:a |+#:X |=#:b', '起始行 ' + String(v));
  }
});

test('折叠掉的开头长区间照推行号：后面的行号不许错位', async () => {
  const old = seq(20, 'x');
  const neu = seq(16, 'x') + '\nY\nx18\nx19\nx20';
  const rows = diffRows(old, neu, 1);
  assert.equal(brief(rows), '…13 |=14:x14 |=15:x15 |=16:x16 |-17:x17 |+17:Y |=18:x18 |=19:x19 |=20:x20');
  // 对照：折叠不推行号，x14 就成了第 1 行
  const bad = await mutant('lnOld += n;\n    lnNew += n;\n    if (shown >= MAX)', 'if (shown >= MAX)');
  assert.equal(brief(bad.diffRows(old, neu, 1)), '…13 |=1:x14 |=2:x15 |=3:x16 |-4:x17 |+4:Y |=5:x18 |=6:x19 |=7:x20');
});

test('夹在两段改动之间的长区间：两头各留三行，中间折叠，两头的行号都对', () => {
  const rows = diffRows('A\n' + seq(20, 'm') + '\nB', "A'\n" + seq(20, 'm') + "\nB'", 5);
  assert.equal(brief(rows), "-5:A |+5:A' |=6:m1 |=7:m2 |=8:m3 |…14 |=23:m18 |=24:m19 |=25:m20 |-26:B |+26:B'");
});

test('结尾的长区间只留头部三行', () => {
  const rows = diffRows('A\n' + seq(20, 'z'), "A'\n" + seq(20, 'z'), 41);
  assert.equal(brief(rows), "-41:A |+41:A' |=42:z1 |=43:z2 |=44:z3 |…17");
});

test('要折的不到两行就别折：提示行自己占一行，还得搭上一行没变的', () => {
  for (let k = 1; k <= 7; k++) {
    const mid = seq(k, 'p');
    const rows = diffRows('A\n' + mid + '\nB', "A'\n" + mid + "\nB'", 1);
    assert.ok(!rows.some((r) => r.gap), '中间 ' + k + ' 行不该折：' + brief(rows));
    assert.equal(rows.filter((r) => r.op === '=').length, k);
  }
  const eight = diffRows('A\n' + seq(8, 'p') + '\nB', "A'\n" + seq(8, 'p') + "\nB'", 1);
  assert.equal(eight.filter((r) => r.gap).length, 1);
  assert.equal(eight.find((r) => r.gap).gap, 2);
});

// ---- 内容的边角 ----

test('行尾的回车不算内容：一侧带一侧不带，不算改动', () => {
  const rows = diffRows('a\r\nb\r\nc', 'a\nB\nc', 4);
  assert.equal(brief(rows), '=4:a |-5:b |+5:B |=6:c');
});

test('空串是没有行、不是空行：一个换行是两行', () => {
  assert.equal(brief(diffRows('', '\n', 1)), '+1: |+2:');
  assert.equal(brief(diffRows('\n', '', 1)), '-1: |-2:');
  // 末尾的换行多出一个空行元素，增删它算一处改动
  assert.equal(brief(diffRows('a\nb', 'a\nb\n', 1)), '=1:a |=2:b |+3:');
});

test('缩进、空行、引号、反斜杠、制表符原样进文本，不被当成格式', () => {
  const old = 'def f():\n    return "a\\b"\n\tif x:\n\t\tpass\n';
  const neu = old.replace('"a\\b"', '"a\\c"');
  assert.equal(brief(diffRows(old, neu, 12)), '=12:def f(): |-13:    return "a\\b" |+13:    return "a\\c"'
    + ' |=14:\tif x: |=15:\t\tpass |=16:');
});

test('空行与只有空白的行也按内容比：把一行清成空白算改动', () => {
  const rows = diffRows('a\n    return 1\nb', 'a\n\nb', 30);
  assert.equal(brief(rows), '=30:a |-31:    return 1 |+31: |=32:b');
});

test('表意文字、组合字符、零宽字符、替换符都按原样比；只差一个零宽字符也算改动', () => {
  const old = '中文行 é\nx\n坏字节 \uFFFD 行\n\u200B';
  const neu = '中文行 e\u0301\nx\n坏字节 \uFFFD 行\n\u200C';
  const rows = diffRows(old, neu, 7);
  // 组合序列（e + 结合重音）与预组字符（é）是不同的码点，照实算改动
  assert.deepEqual(rows.map((r) => r.op), ['-', '+', '=', '=', '-', '+']);
  assert.equal(rows[5].text, '\u200C');
});

test('一行最多画这么多字符，超出截断并标出来；恰好不超不截', () => {
  const N = DIFF_LIMITS.line;
  const rows = diffRows('', 'z'.repeat(N + 2500));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].text.length, N);
  assert.equal(rows[0].cut, true);
  assert.ok(rowsHtml(rows).endsWith('…</span></div>'), '截断的行末尾带省略号');
  const exact = diffRows('', 'z'.repeat(N));
  assert.equal(exact[0].text.length, N);
  assert.ok(!exact[0].cut);
});

test('超长行里有表意文字：截断不许把一个字符切成两半', async () => {
  const rows = diffRows('', '😀'.repeat(1500));
  assert.equal(rows[0].cut, true);
  assert.equal(Array.from(rows[0].text).length, 1000, '上限正好落在字符边界上：整 1000 个');
  // 一个表情占两个码元：上限正好落在字符边界上，取整不受影响；上限是奇数时才见分晓
  const odd = diffRows('', '😀'.repeat(1500), 1, { line: 2001 });
  assert.equal(odd[0].text.length, 2000, '少画一个字符，也不留半个');
  assert.equal(Array.from(odd[0].text).length, 1000);
  assert.ok(!/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(odd[0].text), '没有落单的代理项');
  // 对照：按码元硬切，末尾就落单一个
  const bad = await mutant('text: cut ? clipLine(t, cfg.line) : t', 'text: cut ? t.slice(0, cfg.line) : t');
  assert.ok(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(bad.diffRows('', '😀'.repeat(1500), 1, { line: 2001 })[0].text));
});

test('文本里的标记与引号都转义，不许拼出元素或属性', async () => {
  const rows = diffRows('', '<script>x & "y" \'z\'</script>', 1);
  const h = rowsHtml(rows);
  assert.ok(!h.includes('<script>'), h);
  assert.ok(h.includes('&lt;script&gt;x &amp; &quot;y&quot; \'z\'&lt;/script&gt;'), h);
  // 对照：不转义就拼出元素了
  const bad = await mutant('+ (r.op === \'=\' ? \'\' : r.op + \' \') + esc(r.text)', '+ (r.op === \'=\' ? \'\' : r.op + \' \') + r.text');
  assert.ok(bad.rowsHtml(rows).includes('<script>'));
});

test('一次真实的编辑：一个函数里只改一行，其余全是没变的行，行号是文件里的行号', () => {
  const old = ['def _dln_locate(fp, news):', '    """当前文件定位各 new_string 起始行（歧义/未命中给 None，不造假）。"""', '    try:',
    '        if os.path.getsize(fp) > 8 * 1024 * 1024:', '            return [None] * len(news)'].join('\n');
  const neu = old.replace('> 8 * 1024', '> 32 * 1024');
  const rows = diffRows(old, neu, 1081);
  assert.equal(brief(rows), '=1081:def _dln_locate(fp, news): |=1082:    """当前文件定位各 new_string 起始行（歧义/未命中给 None，不造假）。"""'
    + ' |=1083:    try: |-1084:        if os.path.getsize(fp) > 8 * 1024 * 1024:'
    + ' |+1084:        if os.path.getsize(fp) > 32 * 1024 * 1024: |=1085:            return [None] * len(news)');
});

test('一次真实的多行改写：函数体大半重排，没变的几行留作上下文', () => {
  const old = ['    out = []', '    cur = 0', '    for s in news:', '        pat = str(s or "").split("\\n")',
    '        hit = None', '        if hit is None:', '            out.append(None)', '    return out'].join('\n');
  const neu = ['    out = []', '    cur = 0', '    for idx, s in enumerate(news):', '        pat = str(s or "").split("\\n")',
    '        hit = _find(fl, pat, cur)', '        if hit is None:', '            out.append(None)', '    return out'].join('\n');
  const rows = diffRows(old, neu, 1087);
  assert.equal(brief(rows), '=1087:    out = [] |=1088:    cur = 0 |-1089:    for s in news:'
    + ' |+1089:    for idx, s in enumerate(news): |=1090:        pat = str(s or "").split("\\n")'
    + ' |-1091:        hit = None |+1091:        hit = _find(fl, pat, cur) |=1092:        if hit is None: |=1093:            out.append(None) |=1094:    return out');
});

// ---- 大改动 ----

test('整份写出的大文件：只画开头一段，其余折叠成一行「还有多少行」，行号照推', async () => {
  const MAX = DIFF_LIMITS.rows;
  const rows = diffRows('', seq(5000, 'w'), 0);
  assert.equal(rows.length, MAX + 1);
  assert.equal(brief(rows.slice(0, 2)), '+1:w1 |+2:w2');
  assert.equal(brief(rows.slice(-2)), '+' + MAX + ':w' + MAX + ' |还有' + (5000 - MAX));
  const based = diffRows('', seq(5000, 'w'), 100);
  assert.equal(brief(based.slice(-2)), '+699:w600 |还有4400');
  assert.equal(based.filter((r) => r.op === '+').length, MAX);
  // 对照：去掉行数上限，整份都画出来了
  const bad = await mutant('if (shown >= MAX) { rest++; return; }', 'if (false) { rest++; return; }');
  assert.equal(bad.diffRows('', seq(5000, 'w'), 0).length, 5000);
});

test('画满上限之后，后面的改动与折叠的区间一并算进「还有多少行」', () => {
  // 开头是 620 行全改（画到上限），后面跟着 50 行没变的与结尾一处改动
  const old = seq(620, 'a') + '\n' + seq(50, 'q') + '\nEND';
  const neu = seq(620, 'b') + '\n' + seq(50, 'q') + '\nEND!';
  const rows = diffRows(old, neu, 1);
  assert.equal(rows.length, DIFF_LIMITS.rows + 1);
  assert.equal(brief(rows.slice(-2)), '-' + DIFF_LIMITS.rows + ':a' + DIFF_LIMITS.rows + ' |还有692');
});

test('大文件只改中间一行：前后各留三行，两头折叠，全程不建整份文件的行', () => {
  const old = seq(20000, 'k');
  const neu = seq(9999, 'k') + '\nK\n' + Array.from({ length: 10000 }, (_, i) => 'k' + (i + 10001)).join('\n');
  const rows = diffRows(old, neu, 1);
  assert.equal(rows.length, 10);
  assert.equal(brief(rows), '…9996 |=9997:k9997 |=9998:k9998 |=9999:k9999 |-10000:k10000 |+10000:K'
    + ' |=10001:k10001 |=10002:k10002 |=10003:k10003 |…9997');
});

test('超出比法上限又没有一行对得上：整段先删后增，不崩、行号连着', () => {
  const lim = { cells: 100 };
  const rows = diffRows(seq(12, 'a'), seq(12, 'b'), 1, lim);
  assert.equal(rows.length, 24);
  assert.equal(brief(rows.slice(0, 3)), '-1:a1 |-2:a2 |-3:a3');
  assert.equal(brief(rows.slice(11, 15)), '-12:a12 |+1:b1 |+2:b2 |+3:b3');
  assert.equal(brief(rows.slice(-1)), '+12:b12');
});

test('超出比法上限、中间有两侧都只出现一次的行：拿它当锚点切段，没改的行仍是没变的', async () => {
  const old = 'x\n' + seq(11, 'a') + '\nmid\n' + seq(11, 'c');
  const neu = 'y\n' + seq(11, 'b') + '\nmid\n' + seq(11, 'd');
  const rows = diffRows(old, neu, 1, { cells: 100 });
  assert.equal(rows.length, 47);
  const i = at(rows, 'mid');
  assert.equal(brief(rows.slice(i - 1, i + 2)), '+12:b11 |=13:mid |-14:c1');
  // 对照：超限不管有没有锚点一律整段增删，没改的 mid 也被染成改动
  const bad = await mutant('const anchors = lineAnchors(a, b);\n  if (!anchors.length) {', 'const anchors = [];\n  if (!anchors.length) {');
  assert.deepEqual(bad.diffRows(old, neu, 1, { cells: 100 }).filter((r) => r.text === 'mid').map((r) => r.op), ['-', '+']);
});

test('重复的行不当锚点；切段之后它在那一小段里只剩一次，才拿来用', () => {
  const old = '}\na1\n}\nmid\n}\nc1\n}';
  const neu = '}\nb1\n}\nmid\n}\nd1\n}';
  const rows = diffRows(old, neu, 1, { cells: 1 });
  assert.equal(brief(rows), '=1:} |-2:a1 |+2:b1 |=3:} |=4:mid |=5:} |-6:c1 |+6:d1 |=7:}');
});

test('默认上限下的中等改动走逐行比对：几百行的函数里改一行，没变的行留作上下文', () => {
  const body = seq(400, 'f');
  const neu = body.replace('\nf200\n', '\nCHANGED\n');
  const rows = diffRows(body, neu, 61);
  assert.equal(brief(rows.slice(0, 6)), '…196 |=257:f197 |=258:f198 |=259:f199 |-260:f200 |+260:CHANGED');
  assert.equal(brief(rows.slice(-5)), '+260:CHANGED |=261:f201 |=262:f202 |=263:f203 |…197');
  assert.equal(rows.length, 10);
});

test('默认上限下重写一个大函数（上千行、没有一行不变）：走锚点也只画到上限', () => {
  const old = seq(3000, 'o');
  const neu = seq(3000, 'n');
  const rows = diffRows(old, neu, 300);
  assert.equal(rows.length, DIFF_LIMITS.rows + 1);
  assert.equal(brief(rows.slice(0, 2)), '-300:o1 |-301:o2');
  assert.equal(rows[rows.length - 1].rest, 6000 - DIFF_LIMITS.rows);
});

// ---- 一个工具的各处编辑怎么对行号 ----

const editRow = (extra) => Object.assign({ rowId: 7, tool: 'Edit', status: 'success', endedAt: 9,
  input: { file_path: 'D:\\w\\a.py', old_string: 'a\nb\nc', new_string: 'a\nB\nc' } }, extra);

test('编辑：后端给的起始行是数组（每处编辑一个），取这一处的；数字形态也认；没有、是 null、是 0 都算没定位到', async () => {
  assert.deepEqual(diffParts(editRow({ dln: [259] })).map((p) => p.ln), [259]);
  assert.deepEqual(diffParts(editRow({ dln: 259 })).map((p) => p.ln), [259]);
  assert.deepEqual(diffParts(editRow({})).map((p) => p.ln), [null]);
  assert.deepEqual(diffParts(editRow({ dln: [null] })).map((p) => p.ln), [null]);
  assert.deepEqual(diffParts(editRow({ dln: [0] })).map((p) => p.ln), [null], '0 不是文件里的行');
  assert.deepEqual(diffParts(editRow({ dln: 0 })).map((p) => p.ln), [null]);
  assert.deepEqual(diffParts(editRow({ dln: 'x' })).map((p) => p.ln), [null]);
  assert.deepEqual(diffParts(editRow({ dln: [] })).map((p) => p.ln), [null], '数组短了：这一处没有');
  assert.deepEqual(diffParts(editRow({ input: undefined })), [{ old: '', neu: '', ln: null }]);
  // 对照：0 也当起始行
  const bad = await mutant("typeof n === 'number' && n > 0 ? n : null", "typeof n === 'number' ? n : null");
  assert.deepEqual(bad.diffParts(editRow({ dln: [0] })).map((p) => p.ln), [0]);
});

test('编辑的详情体：有起始行时行号是文件里的真实行号（数组形态也要认）', async () => {
  const h = diffHtmlFor(editRow({ dln: [259] }));
  assert.ok(h.includes('<span class="d-ln">259</span><span class="d-tx">a</span>'), h);
  assert.ok(h.includes('<span class="d-ln">260</span><span class="d-tx">- b</span>'), h);
  assert.ok(h.includes('<span class="d-ln">261</span><span class="d-tx">c</span>'), h);
  assert.ok(!h.includes('第 1 处'), '只有一处不写「第几处」');
  // 没定位到起始行：行号列空着，一个数字都没有
  const none = diffHtmlFor(editRow({}));
  assert.equal(none.match(/d-ln">\d+</g), null);
  assert.ok(none.includes('<span class="d-ln"></span><span class="d-tx">a</span>'), none);
  // 对照：起始行不落到偏移上，真实行号就成了相对行号
  const bad = await mutant("lay(ops, typeof ln0 === 'number' && ln0 > 0 ? ln0 - 1 : 0, cfg,", 'lay(ops, 0, cfg,');
  assert.equal(bad.diffHtmlFor(editRow({ dln: [259] })).match(/d-ln">(\d+)/)[1], '1');
});

test('多处编辑：每处各用自己的起始行，前面写明第几处、从第几行起', async () => {
  const row = { rowId: 8, tool: 'MultiEdit', status: 'success', endedAt: 9, dln: [12, 40, null],
    input: { file_path: 'D:\\w\\a.py', edits: [
      { old_string: 'p\nq', new_string: 'p\nQ' }, { old_string: 'r\ns', new_string: 'r\nS' }, { old_string: 't', new_string: 'T' }] } };
  assert.deepEqual(diffParts(row).map((p) => p.ln), [12, 40, null]);
  const h = diffHtmlFor(row);
  assert.ok(h.includes('<div class="d-head">第 1 处 · 从第 12 行起</div>'), h);
  assert.ok(h.includes('<div class="d-head">第 2 处 · 从第 40 行起</div>'), h);
  assert.ok(h.includes('<div class="d-head">第 3 处</div>'), h);
  assert.equal(h.split('<div class="d-sep"></div>').length, 3, '两处分隔');
  assert.deepEqual([...h.matchAll(/d-ln">(\d+)/g)].map((m) => Number(m[1])), [12, 13, 13, 40, 41, 41]);
  // 第三处没定位到：它的两行行号列是空的
  const third = h.split('<div class="d-sep"></div>')[2];
  assert.deepEqual(third.match(/<span class="d-ln">(.*?)<\/span>/g), ['<span class="d-ln"></span>', '<span class="d-ln"></span>']);
  // 对照：每处都用第一处的起始行
  const bad = await mutant('ln: at(i) }));', 'ln: at(0) }));');
  assert.deepEqual(bad.diffParts(row).map((p) => p.ln), [12, 12, 12]);
});

test('多处编辑里某一处的输入残缺（流出中、模型给少了字段）：当空文本，不抛', () => {
  const row = { rowId: 8, tool: 'MultiEdit', input: { edits: [null, { old_string: 'a' }, { new_string: 'b' }] } };
  const h = diffHtmlFor(row);
  assert.ok(h.includes('第 3 处'));
  assert.ok(h.includes('(无文本差异)'));
  assert.deepEqual(diffParts({ tool: 'MultiEdit', input: {} }), []);
  assert.equal(diffHtmlFor({ tool: 'MultiEdit', input: {} }), '');
});

test('同一个回合里对同一个文件连续编辑：第二处的起始行是它自己那次编辑之后的行号，两处各对各的', () => {
  // 第一处在第 10 行把 1 行换成 3 行；第二处改的是原来第 20 行的内容，此时已经在第 22 行
  const row = { rowId: 8, tool: 'MultiEdit', dln: [10, 22], input: { edits: [
    { old_string: 'def a():\n    return 1', new_string: 'def a():\n    x = 1\n    y = 2\n    return x + y' },
    { old_string: 'def b():\n    pass', new_string: 'def b():\n    return b_value' }] } };
  const h = diffHtmlFor(row);
  assert.deepEqual([...h.matchAll(/d-ln">(\d+)/g)].map((m) => Number(m[1])), [10, 11, 11, 12, 13, 22, 23, 23]);
});

test('整份写出：没有起始行，行号就是新文件的行号；内容里的标记转义', () => {
  const row = { rowId: 9, tool: 'Write', status: 'success', endedAt: 9, input: { file_path: 'D:\\w\\n.js', content: 'let a = 1;\n// <b>&\n' } };
  assert.deepEqual(diffParts(row), [{ old: '', neu: 'let a = 1;\n// <b>&\n', ln: 0 }]);
  const h = diffHtmlFor(row);
  assert.ok(h.includes('<span class="d-ln">1</span><span class="d-tx">+ let a = 1;</span>'), h);
  assert.ok(h.includes('// &lt;b&gt;&amp;'), h);
  assert.equal(diffHtmlFor({ tool: 'Write', input: { content: '' } }), '<div class="d-info">(无文本差异)</div>');
});

// ---- 详情体的 HTML ----

test('整份写出大文件时详情体里画的行数受控：画到上限为止，最后一行是「还有多少行未显示」', () => {
  const h = diffHtmlFor({ rowId: 9, tool: 'Write', status: 'success', endedAt: 9,
    input: { file_path: 'D:\\w\\big.js', content: seq(20000, 'line') } });
  assert.equal((h.match(/class="d-add"/g) || []).length, DIFF_LIMITS.rows);
  assert.equal((h.match(/<div class="d-/g) || []).length, DIFF_LIMITS.rows + 1, '画出来的每行一个块，加一行提示');
  assert.ok(h.endsWith('<div class="d-info">… 还有 ' + (20000 - DIFF_LIMITS.rows) + ' 行未显示 …</div>'), h.slice(-80));
});

test('出错的编辑、定位不到起始行：diff 照画它想改什么，行号列空着，不拿第 1 行冒充', async () => {
  const row = editRow({ status: 'error', output: 'String to replace not found in file.', dln: [null] });
  const h = diffHtmlFor(row);
  assert.deepEqual([...h.matchAll(/<span class="d-ln">(.*?)<\/span>/g)].map((m) => m[1]), ['', '', '', '']);
  assert.deepEqual([...h.matchAll(/<span class="d-tx">(.*?)<\/span>/g)].map((m) => m[1]), ['a', '- b', '+ B', 'c'], '想改什么照画');
  // 对照一：一律编行号，就成了 1、2、2、3
  const bad = await mutant("cfg, typeof ln0 === 'number');", 'cfg, true);');
  assert.equal(bad.diffHtmlFor(row).match(/d-ln">(\d+)/)[1], '1');
  // 对照二：定位不到的填 0（0 是「从第 1 行起编」的意思），同样成了 1
  const bad2 = await mutant("typeof n === 'number' && n > 0 ? n : null", "typeof n === 'number' ? n : 0");
  assert.equal(bad2.diffHtmlFor(row).match(/d-ln">(\d+)/)[1], '1');
});

// ---- 输入在投影里被截过（后端只留开头 4000 字符，行上带 trunc：哪些字段、原文多少行）----

const CLIPPED = 'x'.repeat(4001).slice(0, 4000) + '…';

test('写文件的内容被截过：详情体先说明只留了开头一段、原文多少行；行首的统计用原文行数', async () => {
  const row = { rowId: 11, tool: 'Write', status: 'success', endedAt: 9, trunc: { content: 300 },
    input: { file_path: 'D:\\w\\big.js', content: CLIPPED } };
  const h = diffHtmlFor(row);
  assert.ok(h.indexOf('<div class="d-cut">输入过长，这里只留了开头一段：写入的内容（原文 300 行）</div>') === 0, h);
  assert.deepEqual(diffStat('Write', row.input, row.trunc), { add: 300, del: 0 });
  // 对照：统计仍按截过的文本算，就成了 98
  const bad = await mutantIn('toolmeta.js', 'return { add: cut.content || inp.content.split', 'return { add: inp.content.split');
  assert.equal(bad.diffStat('Write', row.input, row.trunc).add, CLIPPED.split('\n').length);
});

test('编辑有一侧被截过：说明是哪一侧；增删行数算不准，不给', () => {
  const row = editRow({ trunc: { new_string: 300 }, input: { file_path: 'a.py', old_string: 'short', new_string: CLIPPED } });
  assert.equal(cutNote(row.trunc), '输入过长，这里只留了开头一段：新文本（原文 300 行）');
  assert.equal(diffStat('Edit', row.input, row.trunc), null);
  assert.equal(diffStat('Edit', editRow({ trunc: { old_string: 12 } }).input, { old_string: 12 }), null);
  const whole = editRow({});
  assert.deepEqual(diffStat('Edit', whole.input), { add: 1, del: 1 }, '没截过的照常给');
});

test('多处编辑里有被截过的那一处：说明第几处；统计不给', () => {
  const row = { tool: 'MultiEdit', trunc: { 'edits[1].old_string': 300, 'edits[1].new_string': 301 },
    input: { edits: [{ old_string: 'a', new_string: 'b' }, { old_string: CLIPPED, new_string: CLIPPED }] } };
  assert.equal(cutNote(row.trunc), '输入过长，这里只留了开头一段：第 2 处的旧文本（原文 300 行）、第 2 处的新文本（原文 301 行）');
  assert.equal(diffStat('MultiEdit', row.input, row.trunc), null);
  assert.deepEqual(diffStat('MultiEdit', { edits: [{ old_string: 'a', new_string: 'b' }] }, {}), { add: 1, del: 1 });
});

test('没被截过就没有说明', () => {
  assert.equal(cutNote(undefined), '');
  assert.equal(cutNote({}), '');
  assert.ok(!diffHtmlFor(editRow({})).includes('d-cut'));
});
