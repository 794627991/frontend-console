// docview/anchor 与 text 的纯函数单测（AC-3.10 的 JS 侧，Python 侧另有同语义用例）
//
// 为什么测：锚点语法是 AI、后端、面板三方共用的契约。写错一位（下标从 0 起、
// 范围反向、表名转义）不会报错，只会让「AI 说第 5 段，面板跳到第 4 段」这种
// 静默错位——人工测几乎发现不了。这里把 ZCode 的用例逐条钉住。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const load = rel => import(pathToFileURL(path.join(HERE, '..', '..', 'web', 'js', 'doc', 'view', rel)).href);

const A = await load('anchor.js');
const T = await load('text.js');

test('docx 锚点：单段、范围、表格、单元格', () => {
  assert.deepEqual(A.parseLocator('docx', 'p:14'), { kind: 'docx', paragraph: 14 });
  assert.deepEqual(A.parseLocator('docx', 'p:3-9'), { kind: 'docx', paragraphs: { from: 3, to: 9 } });
  assert.deepEqual(A.parseLocator('docx', 't:2'), { kind: 'docx', table: 2 });
  assert.deepEqual(A.parseLocator('docx', 't:2/r3c1'), { kind: 'docx', table: 2, cell: { row: 3, col: 1 } });
  // 大小写与空白容忍
  assert.deepEqual(A.parseLocator('docx', '  P : 7 '), { kind: 'docx', paragraph: 7 });
});

test('docx 锚点：写错的一律 null（AC-3.5）', () => {
  for (const bad of ['', 'p:', 'p:0', 'p:9-3', 'p:abc', 't:2/r3', 't:0', 'x:3', 'p:1-', 'p:1000001']) {
    assert.equal(A.parseLocator('docx', bad), null, `应拒绝 ${JSON.stringify(bad)}`);
  }
});

test('pdf 锚点', () => {
  assert.deepEqual(A.parseLocator('pdf', 'page:5'), { kind: 'pdf', page: 5 });
  assert.deepEqual(A.parseLocator('pdf', 'page:2-4'), { kind: 'pdf', pages: { from: 2, to: 4 } });
  assert.equal(A.parseLocator('pdf', 'page:0'), null);
  assert.equal(A.parseLocator('pdf', 'p:5'), null);   // 前缀必须是 page
});

test('pdf 锚点：两段都带前缀的范围（2026-11-27）', () => {
  // ZCode 有 page:2-page:4 的官方用例；旧码只认省略第二段前缀的写法，
  // AI 写全两段就整条定位失败。两种写法现在必须等价。
  const want = { kind: 'pdf', pages: { from: 2, to: 4 } };
  assert.deepEqual(A.parseLocator('pdf', 'page:2-page:4'), want);
  assert.deepEqual(A.parseLocator('pdf', 'page: 2 - page: 4'), want);
  assert.deepEqual(A.parseLocator('pdf', 'page:2-page:2'), { kind: 'pdf', page: 2 });
  assert.equal(A.parseLocator('pdf', 'page:4-page:2'), null);
  assert.equal(A.parseLocator('pdf', 'page:2-page:4-page:5'), null);
});

test('pptx 锚点，含形状', () => {
  assert.deepEqual(A.parseLocator('pptx', 'slide:3'), { kind: 'pptx', slide: 3 });
  assert.deepEqual(A.parseLocator('pptx', 'slide:2-4'), { kind: 'pptx', slides: { from: 2, to: 4 } });
  assert.deepEqual(A.parseLocator('pptx', 'slide:3/shape:7'), { kind: 'pptx', slide: 3, shape: 7 });
  // 形状只能落在单张上
  assert.equal(A.parseLocator('pptx', 'slide:2-4/shape:7'), null);
});

test('xlsx 锚点：表名、单元格、区域、带空格表名', () => {
  assert.deepEqual(A.parseLocator('xlsx', 'Revenue'), { kind: 'xlsx', sheet: 'Revenue' });
  assert.deepEqual(A.parseLocator('xlsx', 'Revenue!B2'),
    { kind: 'xlsx', sheet: 'Revenue', range: { from: { row: 2, col: 2 }, to: { row: 2, col: 2 } } });
  assert.deepEqual(A.parseLocator('xlsx', 'Revenue!B2:F9'),
    { kind: 'xlsx', sheet: 'Revenue', range: { from: { row: 2, col: 2 }, to: { row: 9, col: 6 } } });
  // 反向范围归一成左上到右下
  assert.deepEqual(A.parseLocator('xlsx', 'Revenue!F9:B2'),
    { kind: 'xlsx', sheet: 'Revenue', range: { from: { row: 2, col: 2 }, to: { row: 9, col: 6 } } });
  // 表名带空格要单引号；内部单引号写两个
  assert.equal(A.parseLocator('xlsx', "'Q3 data'!A1").sheet, 'Q3 data');
  assert.equal(A.parseLocator('xlsx', "'It''s'!A1").sheet, "It's");
  // 绝对引用 $ 允许
  assert.deepEqual(A.parseLocator('xlsx', 'S!$B$2').range.from, { row: 2, col: 2 });
  // 引号没闭合 / 列超限
  assert.equal(A.parseLocator('xlsx', "'Q3 data!A1"), null);
  assert.equal(A.parseLocator('xlsx', 'S!XFE1'), null);    // 16385 列，超出 16384
});

test('xlsx 表名引号边界与 doc_anchor.py 逐字一致（2026-11-27）', () => {
  // 评审 P2 的分歧：'x''!A1 里两个连续单引号 = 一个字面单引号，收尾引号被
  // 吃光 → 表名畸形。Python 一直拒绝，旧 JS 靠「末字符是不是引号」判断闭合
  // 恰好误判为合法并返回 x'，前后端对同一份文档的定位结果不一致。
  // 正确写法是 'x'''!A1（开头 1 + 转义 2 + 收尾 1）。
  assert.equal(A.parseLocator('xlsx', "'x''!A1"), null);
  assert.equal(A.parseLocator('xlsx', "'x'''!A1").sheet, "x'");
  assert.equal(A.parseLocator('xlsx', "'!A1"), null);
  assert.equal(A.parseLocator('xlsx', "''!A1"), null);
});

test('formatLocator 规范化输出，范围省略第二个前缀', () => {
  assert.equal(A.formatLocator({ kind: 'docx', paragraphs: { from: 3, to: 9 } }), 'p:3-9');
  assert.equal(A.formatLocator({ kind: 'pdf', pages: { from: 2, to: 4 } }), 'page:2-4');
  assert.equal(A.formatLocator({ kind: 'pptx', slides: { from: 2, to: 4 } }), 'slide:2-4');
  assert.equal(A.formatLocator({ kind: 'pptx', slide: 3, shape: 7 }), 'slide:3/shape:7');
  assert.equal(A.formatLocator({ kind: 'docx', table: 2, cell: { row: 3, col: 1 } }), 't:2/r3c1');
  assert.equal(A.formatLocator({ kind: 'xlsx', sheet: 'Q3 data' }), "'Q3 data'");
  assert.equal(A.formatLocator({ kind: 'xlsx', sheet: 'S', range: { from: { row: 2, col: 2 }, to: { row: 9, col: 6 } } }), 'S!B2:F9');
  // 单格区域输出简写
  assert.equal(A.formatLocator({ kind: 'xlsx', sheet: 'S', range: { from: { row: 2, col: 2 }, to: { row: 2, col: 2 } } }), 'S!B2');
});

test('解析→格式化往返稳定', () => {
  const cases = ['docx|p:14', 'docx|p:3-9', 'docx|t:2', 'docx|t:2/r3c1', 'pdf|page:5', 'pdf|page:2-4',
    'pptx|slide:3', 'pptx|slide:2-4', 'pptx|slide:3/shape:7', 'xlsx|Revenue', 'xlsx|Revenue!B2',
    'xlsx|Revenue!B2:F9', "xlsx|'Q3 data'!A1"];
  for (const c of cases) {
    const [k, raw] = c.split('|');
    assert.equal(A.formatLocator(A.parseLocator(k, raw)), raw, `往返失败：${c}`);
  }
});

test('列号与单元格换算', () => {
  assert.equal(A.columnName(1), 'A');
  assert.equal(A.columnName(26), 'Z');
  assert.equal(A.columnName(27), 'AA');
  assert.equal(A.columnName(16384), 'XFD');
  assert.deepEqual(A.parseCell('AA10'), { row: 10, col: 27 });
  assert.equal(A.formatCell({ row: 10, col: 27 }), 'AA10');
});

test('splitAnchor 在第一个受支持扩展名 + # 处切', () => {
  assert.deepEqual(A.splitAnchor('D:\\docs\\报告.docx#p:3'), { path: 'D:\\docs\\报告.docx', at: 'p:3' });
  assert.deepEqual(A.splitAnchor('/a/b.pdf'), { path: '/a/b.pdf', at: '' });
  // .bak 不在扩展名表里，不能被当成切点
  assert.deepEqual(A.splitAnchor('D:\\a\\my.docx.bak'), { path: 'D:\\a\\my.docx.bak', at: '' });
  assert.deepEqual(A.splitAnchor('D:\\a\\x.PPTX#slide:2'), { path: 'D:\\a\\x.PPTX', at: 'slide:2' });
});

test('parseAnchor 同时给出 kind 与 loc', () => {
  const r = A.parseAnchor('D:\\docs\\报告.docx#p:3-9');
  assert.equal(r.kind, 'docx');
  assert.equal(r.path, 'D:\\docs\\报告.docx');
  assert.deepEqual(r.loc, { kind: 'docx', paragraphs: { from: 3, to: 9 } });
  // 锚点写错：loc 为 null，但路径与 kind 仍给出（好让调用方报准确提示）
  const bad = A.parseAnchor('a.pdf#page:0');
  assert.equal(bad.kind, 'pdf');
  assert.equal(bad.loc, null);
});

test('kindOfPath 认扩展名，剥锚点与行号', () => {
  assert.equal(A.kindOfPath('a/b.docx'), 'docx');
  assert.equal(A.kindOfPath('a/b.DOCX'), 'docx');
  assert.equal(A.kindOfPath('a/b.docx#p:3'), 'docx');
  assert.equal(A.kindOfPath('a/b.png'), 'image');
  assert.equal(A.kindOfPath('a/b.log'), null);   // 不在名单里的扩展名
  assert.equal(A.kindOfPath('a/b'), null);
  // 行号后缀
  assert.equal(A.kindOfPath('a/b.docx:12'), 'docx');
});

test('Office 的宏启用 / 模板 / 放映变体：按基础格式的 kind 认，锚点语法也跟着走', () => {
  // 用户原话「允许打开xlsm 以及其他类似的拓展文件」。与 tests/test_doc_anchor.py 是同一组用例
  const VARIANTS = { docm: 'docx', dotx: 'docx', dotm: 'docx',
    xlsm: 'xlsx', xltx: 'xlsx', xltm: 'xlsx',
    pptm: 'pptx', potx: 'pptx', potm: 'pptx', ppsx: 'pptx', ppsm: 'pptx' };
  for (const [ext, kind] of Object.entries(VARIANTS)) {
    assert.equal(A.kindOfPath('a/b.' + ext), kind, ext);
    assert.equal(A.kindOfPath('a/b.' + ext.toUpperCase()), kind, ext);
    assert.equal(A.kindOfPath('a/b.' + ext + '#p:3'), kind, ext);
  }
  // 二进制的旧格式与 .xlsb：渲染引擎读不了，不在名单里
  for (const ext of ['xlsb', 'xlt', 'dot', 'pot', 'pps']) {
    assert.equal(A.kindOfPath('a/b.' + ext), null, ext);
  }
  assert.deepEqual(A.splitAnchor('D:\\docs\\book.xlsm#明细!B2'), { path: 'D:\\docs\\book.xlsm', at: '明细!B2' });
  assert.deepEqual(A.splitAnchor('D:\\a\\deck.PPTM#slide:3'), { path: 'D:\\a\\deck.PPTM', at: 'slide:3' });
  assert.deepEqual(A.splitAnchor('D:\\a\\notes.docm#p:3-9'), { path: 'D:\\a\\notes.docm', at: 'p:3-9' });
  // 变体后面还跟着别的字符的不算切点
  assert.deepEqual(A.splitAnchor('D:\\a\\my.xlsm.bak'), { path: 'D:\\a\\my.xlsm.bak', at: '' });
  assert.deepEqual(A.splitAnchor('D:\\a\\my.pptm1'), { path: 'D:\\a\\my.pptm1', at: '' });
  const r = A.parseAnchor('D:\\docs\\book.xlsm#明细!B2');
  assert.equal(r.kind, 'xlsx');
  assert.equal(r.path, 'D:\\docs\\book.xlsm');
  assert.deepEqual(r.loc, { kind: 'xlsx', sheet: '明细', range: { from: { row: 2, col: 2 }, to: { row: 2, col: 2 } } });
  const p = A.parseAnchor('deck.pptm#slide:3/shape:7');
  assert.equal(p.kind, 'pptx');
  assert.deepEqual(p.loc, { kind: 'pptx', slide: 3, shape: 7 });
});

test('text：归一化统一空白与换行', () => {
  assert.equal(T.normalize('  a\r\n\tb\u3000c  '), 'a b c');
  assert.equal(T.normalizeKeepLines(' a  b \n c '), 'a b\nc');
  assert.equal(T.foldText('  Hello  World '), 'hello world');
});

test('text：截断不切开代理对（AC-3.12）', () => {
  const s = 'ab😀cd';   // 😀 占两个码元，位于索引 2..3
  assert.equal(T.truncate(s, 10), s);
  assert.equal(T.truncate(s, 3), 'ab');       // 切点落在代理对中间 → 退一格
  assert.equal(T.truncate(s, 4), 'ab😀');     // 正好整对
  assert.equal(T.truncate(s, 2), 'ab');
  // 截断结果里不能有孤立代理项
  for (let n = 0; n <= s.length; n += 1) {
    const out = T.truncate(s, n);
    for (let i = 0; i < out.length; i += 1) {
      const c = out.charCodeAt(i);
      if (c >= 0xd800 && c <= 0xdbff) {
        const d = out.charCodeAt(i + 1);
        assert.ok(d >= 0xdc00 && d <= 0xdfff, `截断到 ${n} 时产生了孤立高位代理`);
      }
    }
  }
  assert.equal(T.codePointLength('ab😀cd'), 5);
});

// ---------------- 文本类：md / txt / json（2026-12-04 用户令）----------------
// 用户原话：「AI文件无法打开，md 这个是不是特别不应该？」——AI 在工具内产出最多的就是
// md，面板却整类不认。锚点规则与 tests/test_doc_anchor.py 是同一组用例（AC-3.10）。

test('文本类锚点：md / text 只有 p:N 与 p:N-M', () => {
  for (const k of ['md', 'text']) {
    assert.deepEqual(A.parseLocator(k, 'p:14'), { kind: k, paragraph: 14 });
    assert.deepEqual(A.parseLocator(k, 'p:3-9'), { kind: k, paragraphs: { from: 3, to: 9 } });
    // 表格不是文本类的写法：t:2 不认（后端据此提示「这是 docx 的写法」）
    for (const bad of ['t:2', 'page:5', 'slide:3', 'p:0', 'p:9-3', 'p:abc', 'p:1000001', '']) {
      assert.equal(A.parseLocator(k, bad), null, `${k} 应拒绝 ${JSON.stringify(bad)}`);
    }
  }
});

test('文本类：formatLocator 与往返', () => {
  assert.equal(A.formatLocator({ kind: 'md', paragraph: 14 }), 'p:14');
  assert.equal(A.formatLocator({ kind: 'text', paragraphs: { from: 3, to: 9 } }), 'p:3-9');
  // 表格定位器不是文本类的：不输出
  assert.equal(A.formatLocator({ kind: 'md', table: 2 }), '');
  for (const c of ['md|p:14', 'md|p:3-9', 'text|p:1', 'text|p:2-5']) {
    const [k, raw] = c.split('|');
    assert.equal(A.formatLocator(A.parseLocator(k, raw)), raw, `往返失败：${c}`);
  }
});

test('文本类：kindOfPath / splitAnchor / parseAnchor 认 md / txt / json', () => {
  assert.equal(A.kindOfPath('a/b.md'), 'md');
  assert.equal(A.kindOfPath('a/README.MD#p:3'), 'md');
  assert.equal(A.kindOfPath('a/b.txt'), 'text');
  assert.equal(A.kindOfPath('a/b.json:12'), 'text');
  assert.deepEqual(A.splitAnchor('D:\\docs\\报告.md#p:3'), { path: 'D:\\docs\\报告.md', at: 'p:3' });
  assert.deepEqual(A.splitAnchor('a/b.json#p:3-9'), { path: 'a/b.json', at: 'p:3-9' });
  // 扩展名后面紧跟别的字符的不算：a.md5 不是 md，x.jsonl 不是 json
  assert.deepEqual(A.splitAnchor('D:\\a\\a.md5'), { path: 'D:\\a\\a.md5', at: '' });
  assert.equal(A.kindOfPath('a/b.jsonl'), null);
  assert.equal(A.kindOfPath('a/b.md5'), null);
  const r = A.parseAnchor('D:\\docs\\报告.md#p:3-9');
  assert.equal(r.kind, 'md');
  assert.deepEqual(r.loc, { kind: 'md', paragraphs: { from: 3, to: 9 } });
  // 锚点写错：loc 为 null，路径与 kind 仍给出
  assert.equal(A.parseAnchor('a.md#t:2').loc, null);
});

// ---- 块切分与大纲（纯前端逻辑：后端用的 units 是前端解析后回传的）----
const O = await load('outline.js');

test('文本切块：空行分隔、围栏代码块不切、行号从 1 起', () => {
  const md = '# 标题\n\n第一段\n第二行\n\n```js\nconst a = 1;\n\nconst b = 2;\n```\n\n收尾\n';
  const b = O.splitTextBlocks(md);
  assert.deepEqual(b.map(x => x.text),
    ['# 标题', '第一段\n第二行', '```js\nconst a = 1;\n\nconst b = 2;\n```', '收尾']);
  assert.deepEqual(b.map(x => x.at), ['p:1', 'p:2', 'p:3', 'p:4']);
  assert.deepEqual(b.map(x => [x.line, x.end]), [[1, 1], [3, 4], [6, 10], [12, 12]]);
  // 文件末尾的空行不算块；BOM 与 CRLF 都认
  const c = O.splitTextBlocks('\uFEFFa\r\n\r\nb\r\n');
  assert.deepEqual(c.map(x => [x.at, x.text, x.line]), [['p:1', 'a', 1], ['p:2', 'b', 3]]);
  // 围栏没闭合：到文件尾是一整块
  const open = O.splitTextBlocks('```\na\n\nb\n');
  assert.deepEqual(open.map(x => x.text), ['```\na\n\nb']);
  assert.deepEqual(O.splitTextBlocks(''), []);
  assert.deepEqual(O.splitTextBlocks('  \n\n  '), []);
});

test('文本切块：超长块均分、短块独立成块', () => {
  const long = Array.from({ length: 100 }, (_, i) => 'l' + i).join('\n');   // 100 行没有空行
  const bl = O.splitTextBlocks(long, 40);
  assert.deepEqual(bl.map(x => x.end - x.line + 1), [34, 34, 32]);          // 三段行数相近，没有孤块
  assert.equal(bl.map(x => x.text).join('\n'), long);                       // 拼回去是原文
  const mix = O.splitTextBlocks('# A\n\n' + long + '\n\n# B\n', 40);
  assert.equal(mix.length, 5);
  assert.equal(mix[0].text, '# A');               // 一行的标题独立成块，不并进邻居
  assert.equal(mix[mix.length - 1].text, '# B');
  assert.equal(mix[1].line, 3);                   // 行号跟着原文走（第 2 行是空行）
});

test('文本切块：块数有上限，满了就把相邻的块并起来（内容不丢）', () => {
  const many = Array.from({ length: O.TEXT_MAX_BLOCKS * 2 + 10 }, (_, i) => 'x' + i).join('\n\n');
  const bh = O.splitTextBlocks(many);
  assert.ok(bh.length <= O.TEXT_MAX_BLOCKS, '块数超上限：' + bh.length);
  assert.equal(bh.map(x => x.text).join('\n\n'), many);                     // 每一行都还在
  assert.deepEqual(bh.map(x => x.at), bh.map((_, i) => 'p:' + (i + 1)));   // 序号连续
  // 没超上限的不受影响
  assert.equal(O.splitTextBlocks('a\n\nb\n\nc').length, 3);
});

test('blockAtLine：行号 → 块，空行上没有块', () => {
  const bl = O.splitTextBlocks('a\n\nb\n\nc');
  assert.equal(O.blockAtLine(bl, 1).at, 'p:1');
  assert.equal(O.blockAtLine(bl, 2), null);
  assert.equal(O.blockAtLine(bl, 5).at, 'p:3');
  assert.equal(O.blockAtLine(bl, 99), null);
  assert.deepEqual(O.textUnits(bl).map(u => u.at), ['p:1', 'p:2', 'p:3']);
});

test('Markdown 大纲：ATX 标题，围栏里的 # 行不算', () => {
  const md = '# 一\n\n## 1.1\n\n```sh\n# 不是标题\necho hi\n```\n\n### 三级\n\n####四\n\n## 收尾 ###\n';
  const o = O.markdownOutline(O.splitTextBlocks(md));
  assert.deepEqual(o, [
    { label: '一', at: 'p:1', level: 1 },
    { label: '1.1', at: 'p:2', level: 2 },
    { label: '三级', at: 'p:4', level: 3 },
    { label: '收尾', at: 'p:6', level: 2 },        // 结尾的 ### 去掉；####四 的 # 后面没有空格，不是标题
  ]);
  // 紧凑写法：标题与正文之间没有空行——同属一块，大纲都指向它
  const tight = O.splitTextBlocks('# 标题\n正文一行\n## 小节\n正文');
  assert.equal(tight.length, 1);
  assert.deepEqual(O.markdownOutline(tight).map(x => [x.label, x.at]), [['标题', 'p:1'], ['小节', 'p:1']]);
  assert.deepEqual(O.markdownOutline(O.splitTextBlocks('没有标题的正文')), []);
});

test('Markdown 大纲：长代码块被均分后，里面的 # 行仍不算标题（围栏状态跨块）', () => {
  // 100 行的代码块超过每块 40 行，会被均分成三段——第二段开头不在围栏的起始行上
  const body = Array.from({ length: 100 }, (_, i) => (i === 69 ? '# 第70行是 shell 注释' : 'echo ' + i));
  const md = '# 真标题\n\n```sh\n' + body.join('\n') + '\n```\n\n## 收尾\n';
  const bl = O.splitTextBlocks(md);
  assert.ok(bl.length >= 5, '长代码块应被均分成多段：' + bl.length);
  assert.deepEqual(O.markdownOutline(bl).map(x => [x.label, x.level]), [['真标题', 1], ['收尾', 2]]);
  // 对照：每块各从头判的话，第 70 行就成了标题——这条断言钉住「不是碰巧没认出来」
  const perBlock = bl.flatMap(b => O.markdownOutline([b]));
  assert.ok(perBlock.some(x => x.label.startsWith('第70行')), '对照失效：逐块单独判时那行应当被认成标题');
  // 结束围栏落在最后一段：连着走时它只是结束。逐块判则两头都错——中间段里的注释成了标题，
  // 最后一段里结束标记被当成新围栏的开头、后面的真标题被吞掉
  const md2 = '```\n' + body.join('\n') + '\n```\n# 围栏后的标题\n';
  const b2 = O.splitTextBlocks(md2);
  assert.deepEqual(O.markdownOutline(b2).map(x => x.label), ['围栏后的标题']);
  const wrong = b2.flatMap(b => O.markdownOutline([b])).map(x => x.label);
  assert.ok(wrong.some(l => l.startsWith('第70行')) && !wrong.includes('围栏后的标题'), '对照失效：' + wrong);
});

test('文本切块：闭合围栏行后面不能再带内容（```md 围栏里等长的 ```js 不是闭合行）', () => {
  const md = ['# 标题', '', '```md', '# 假标题', '```js', 'const a = 1;', '', '```', '', '## 真标题'].join('\n');
  const bl = O.splitTextBlocks(md);
  // 第 3~8 行是一整块（markdown-it 也是这么分块的）：```js 有 info string，闭合不了围栏，
  // 中间的空行也不切。按「同种、不短于开头就算闭合」切的话，块在第 5 行断开——
  // [1,1] [3,5] [6,6] [8,10]，面板定位与大纲就都偏了
  assert.deepEqual(bl.map(b => [b.line, b.end]), [[1, 1], [3, 8], [10, 10]]);
  assert.deepEqual(O.markdownOutline(bl).map(x => [x.label, x.at]), [['标题', 'p:1'], ['真标题', 'p:3']]);
  // 对照：闭合行后面只有空白，照常闭合
  assert.deepEqual(O.splitTextBlocks('```\ncode\n```   \n\n之后').map(b => [b.line, b.end]), [[1, 3], [5, 5]]);
  // 对照：同种但更短的围栏串、另一种字符的围栏串，都不是闭合行
  assert.deepEqual(O.splitTextBlocks('````\n```\n~~~\n````\n\n之后').map(b => [b.line, b.end]), [[1, 4], [6, 6]]);
});

test('text：decodeBytes 先按 UTF-8 严格解，解不开按 GBK', () => {
  const enc = new TextEncoder();
  assert.equal(T.decodeBytes(enc.encode('\uFEFF中文 abc')), '中文 abc');   // BOM 去掉
  assert.equal(T.decodeBytes(enc.encode('')), '');
  // GBK 的「中文」是 D6 D0 CE C4——它违反 UTF-8 的续字节规则，严格解会失败
  assert.equal(T.decodeBytes(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4])), '中文');
  assert.equal(T.decodeBytes([0x61, 0x62]), 'ab');                           // 普通数组也收
});

test('text：decodeBytes 认 UTF-16 / UTF-32 的 BOM', () => {
  const s = '中文 ab \u{1F600}';                    // 含代理对：UTF-16 下占两个码元
  const le = Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(s, 'utf16le')]);
  assert.equal(T.decodeBytes(new Uint8Array(le)), s);                       // UTF-16 LE（PowerShell 重定向 / 记事本「Unicode」）
  const be = Buffer.from(le);                                               // UTF-16 BE：字节对调
  for (let i = 2; i + 1 < be.length; i += 2) { const t = be[i]; be[i] = be[i + 1]; be[i + 1] = t; }
  be[0] = 0xfe; be[1] = 0xff;
  assert.equal(T.decodeBytes(new Uint8Array(be)), s);
  const cps = [...s].map(c => c.codePointAt(0));
  const u32 = (big) => {
    const b = Buffer.alloc(4 + cps.length * 4);
    big ? b.writeUInt32BE(0xfeff, 0) : b.writeUInt32LE(0xfeff, 0);
    cps.forEach((cp, i) => big ? b.writeUInt32BE(cp, 4 + i * 4) : b.writeUInt32LE(cp, 4 + i * 4));
    return new Uint8Array(b);
  };
  assert.equal(T.decodeBytes(u32(false)), s);                               // UTF-32 LE
  assert.equal(T.decodeBytes(u32(true)), s);                                // UTF-32 BE
  // UTF-16 LE 的 BOM 后面一个字符都没有：空串，不是乱码
  assert.equal(T.decodeBytes(new Uint8Array([0xff, 0xfe])), '');
  assert.equal(T.decodeBytes(new Uint8Array([0xfe, 0xff])), '');
  // 没有合法码点的（代理区 U+D800、超出 U+10FFFF 的 U+110000）：各给一个替换符，不抛
  const bad = Buffer.concat([Buffer.from([0xff, 0xfe, 0, 0]),
    Buffer.from([0x00, 0xd8, 0x00, 0x00]), Buffer.from([0x00, 0x00, 0x11, 0x00])]);
  assert.equal(T.decodeBytes(new Uint8Array(bad)), '\uFFFD\uFFFD');
});

test('text：decodeBytes 的 UTF-8 与 GBK 两步都是严格的，解不了才落到宽松', () => {
  // TextDecoder 默认不严格：坏字节悄悄变替换符、不抛异常——那样「宽松兜底」那一步永远走不到
  const made = [];
  const Real = globalThis.TextDecoder;
  globalThis.TextDecoder = class {
    constructor(label, opts) { made.push([label, !!(opts && opts.fatal)]); return new Real(label, opts); }
  };
  let out;
  try {
    out = T.decodeBytes(new Uint8Array([0x61, 0xff, 0x62]));   // 0xFF 在 UTF-8 与 GBK 里都不合法
  } finally {
    globalThis.TextDecoder = Real;
  }
  assert.deepEqual(made, [['utf-8', true], ['gbk', true], ['utf-8', false]]);
  assert.equal(out, 'a\uFFFDb');
});

test('text：httpErrorText 取出后端写在响应体里的原因', async () => {
  const why = '文本文件超过 8MB 上限，请用编辑器打开';
  assert.equal(await T.httpErrorText(new Response(JSON.stringify({ ok: false, err: why }), { status: 400 })), why);
  assert.equal(await T.httpErrorText(new Response('not json', { status: 500 })), '');      // 调用方退回状态码
  assert.equal(await T.httpErrorText(new Response('{"ok":false}', { status: 400 })), '');
});

// ---- 高亮的落点（hl.js；纯逻辑部分）----
const H = await load('hl.js');

test('hl：区间的终点落在节点起点时归到上一个节点末尾', () => {
  // 三个被索引的文本节点（「项二」「项三」之间隔着被跳过的空白节点，不在这里）
  const starts = [0, 2, 4], lens = [2, 2, 2];
  // 作为起点：偏移等于节点起点就归这个节点
  assert.deepEqual(H.locateIndex(starts, lens, 2, false), { i: 1, offset: 0 });
  assert.deepEqual(H.locateIndex(starts, lens, 0, false), { i: 0, offset: 0 });
  // 作为终点：偏移 4 是第三个节点的起点——要归第二个节点的末尾，否则 Range 会把
  // 两者之间的空白（以及 Chromium 里下一节点所在的整块）也圈进高亮
  assert.deepEqual(H.locateIndex(starts, lens, 4, true), { i: 1, offset: 2 });
  assert.deepEqual(H.locateIndex(starts, lens, 5, true), { i: 2, offset: 1 });
  // 越界收敛到最近的边界；没有节点时给 null
  assert.deepEqual(H.locateIndex(starts, lens, 99, true), { i: 2, offset: 2 });
  assert.deepEqual(H.locateIndex(starts, lens, -3, false), { i: 0, offset: 0 });
  assert.equal(H.locateIndex([], [], 3, false), null);
});
