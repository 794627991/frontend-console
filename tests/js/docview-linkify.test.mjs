// docview/linkify 的识别规则单测（AC-2.1、AC-2.4）
//
// 为什么测：这条规则表有 8 种形态，判错的表现是「该点的地方点不了」或
// 「代码块里的路径被改成了链接」（后者会把 diff/脚本内容搞坏，用户看代码
// 时点一下就跳走）。6.3.2 的表逐行钉住。
//
// linkifyNode 要 DOM，这里只测纯函数 asDocPath / findBarePaths——改写逻辑
// 本身在浏览器里验（AI 浏览器）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const L = await import(pathToFileURL(path.join(HERE, '..', '..', 'web', 'js', 'doc', 'view', 'linkify.js')).href);

test('asDocPath：带目录的路径才算，裸文件名不算', () => {
  assert.equal(L.asDocPath('D:\\docs\\报告.docx').ok, true);
  assert.equal(L.asDocPath('/home/a/b.pdf').ok, true);
  assert.equal(L.asDocPath('./rel/x.xlsx').ok, true);
  assert.equal(L.asDocPath('报告.docx').ok, false);      // 裸文件名 → 否
  assert.equal(L.asDocPath('readme.txt').ok, false);     // 也是裸文件名（txt 本身在名单里，挡住它的是没有目录）
  assert.equal(L.asDocPath('').ok, false);
});

test('asDocPath：md / txt / json 在名单里（2026-12-04 用户令：AI 回复里的报告路径要能点）', () => {
  assert.deepEqual(L.asDocPath('docs/审计/报告.md'), { path: 'docs/审计/报告.md', at: '', ok: true });
  assert.deepEqual(L.asDocPath('out/result.json#p:3'), { path: 'out/result.json', at: 'p:3', ok: true });
  assert.equal(L.asDocPath('logs/run.txt').ok, true);
  // 名单是整段扩展名：.md5 / .jsonl 不算
  assert.equal(L.asDocPath('a/b.md5').ok, false);
  assert.equal(L.asDocPath('a/b.jsonl').ok, false);
});

test('asDocPath：Office 的宏启用 / 模板 / 放映变体在名单里（用户原话「允许打开xlsm 以及其他类似的拓展文件」）', () => {
  assert.deepEqual(L.asDocPath('D:\\docs\\book.xlsm#明细!B2'), { path: 'D:\\docs\\book.xlsm', at: '明细!B2', ok: true });
  for (const ext of ['docm', 'dotx', 'dotm', 'xltx', 'xltm', 'pptm', 'potx', 'potm', 'ppsx', 'ppsm']) {
    assert.equal(L.asDocPath('D:\\a\\b.' + ext).ok, true, ext);
  }
  // 二进制的旧格式与 .xlsb 不在名单里
  for (const ext of ['xlsb', 'xlt', 'dot', 'pot', 'pps']) {
    assert.equal(L.asDocPath('D:\\a\\b.' + ext).ok, false, ext);
  }
  // 裸路径里也认
  const hits = L.findBarePaths('见 D:\\docs\\book.xlsm 和 D:\\a\\deck.pptm');
  assert.deepEqual(hits.map(h => h.path), ['D:\\docs\\book.xlsm', 'D:\\a\\deck.pptm']);
});

test('asDocPath：剥掉行号后缀', () => {
  assert.equal(L.asDocPath('D:\\a\\b.docx:12').path, 'D:\\a\\b.docx');
  assert.equal(L.asDocPath('/a/b.pdf:12:5').path, '/a/b.pdf');
});

test('asDocPath：锚点保留（先剥 # 再判扩展名）', () => {
  const r = L.asDocPath('docs/plan.docx#p:12');
  assert.equal(r.ok, true);
  assert.equal(r.path, 'docs/plan.docx');
  assert.equal(r.at, 'p:12');
});

test('asDocPath：去掉包裹的引号 / 反引号', () => {
  assert.equal(L.asDocPath('"D:\\a b\\c.docx"').path, 'D:\\a b\\c.docx');
  assert.equal(L.asDocPath('`D:\\a\\c.docx`').path, 'D:\\a\\c.docx');
});

test('asDocPath：UNC 路径（只在引号/行内代码形态出现）', () => {
  assert.equal(L.asDocPath('\\\\server\\share\\a.docx').ok, true);
});

test('asDocPath：非文档扩展名一律拒绝', () => {
  for (const s of ['a/b.log', 'a/b.py', 'a/b.exe', 'a/b', 'C:\\x\\y.log']) {
    assert.equal(L.asDocPath(s).ok, false, '应拒绝 ' + s);
  }
});

test('asDocPath：http(s) / file: 等带协议的绝不当本地路径', () => {
  // 实测踩过：https://example.com/x.docx 的扩展名命中白名单 → 网页链接被
  // 改成本地文档链接、href 还被删了（6.3.2「已有的 <a href> 不动」）
  for (const s of ['https://example.com/x.docx', 'http://a/b.pdf',
                   'javascript:alert(1)/x.docx', 'ftp://h/a.xlsx', 'mailto:a@b/x.docx']) {
    assert.equal(L.asDocPath(s).ok, false, '应拒绝 ' + s);
  }
  // 但盘符形态的 `D:\` 不是协议
  assert.equal(L.asDocPath('D:\\a\\b.docx').ok, true);
});

test('findBarePaths：反斜杠盘符路径必须认（ZCode 不认，我方必须认）', () => {
  const hits = L.findBarePaths('见 D:\\docs\\报告.docx 里的说明');
  assert.equal(hits.length, 1);
  assert.equal(hits[0].path, 'D:\\docs\\报告.docx');
});

test('findBarePaths：正斜杠路径', () => {
  const hits = L.findBarePaths('打开 /home/u/a.pdf 即可');
  assert.equal(hits.length, 1);
  assert.equal(hits[0].path, '/home/u/a.pdf');
});

test('findBarePaths：相对路径 ./ 与 ../', () => {
  assert.equal(L.findBarePaths('看 ./out/x.xlsx')[0].path, './out/x.xlsx');
  assert.equal(L.findBarePaths('看 ../up/y.pptx')[0].path, '../up/y.pptx');
});

test('findBarePaths：裸文件名不认（误报太多）', () => {
  assert.equal(L.findBarePaths('报告在 a.docx 里').length, 0);
});

test('findBarePaths：一行里多个路径都能找到', () => {
  const hits = L.findBarePaths('先 D:\\a\\1.docx 再 D:\\b\\2.pdf 最后 /c/3.xlsx');
  assert.equal(hits.length, 3);
  assert.deepEqual(hits.map(h => h.path), ['D:\\a\\1.docx', 'D:\\b\\2.pdf', '/c/3.xlsx']);
});

test('findBarePaths：句末标点不被吃进路径', () => {
  const hits = L.findBarePaths('见 D:\\a\\b.docx。');
  assert.equal(hits.length, 1);
  assert.equal(hits[0].path, 'D:\\a\\b.docx');
});

test('findBarePaths：带锚点的路径连锚点一起给出', () => {
  const hits = L.findBarePaths('看 D:\\a\\b.docx#p:3 那段');
  assert.equal(hits.length, 1);
  assert.equal(hits[0].path, 'D:\\a\\b.docx');
  assert.equal(hits[0].at, 'p:3');
});

test('findBarePaths：非白名单扩展名不产生命中', () => {
  assert.equal(L.findBarePaths('见 D:\\a\\b.log 与 /x/y.py').length, 0);
});

test('findBarePaths：md / json 路径能命中（2026-12-04 用户令）', () => {
  // AI 回复里最常见的一句：「报告在 docs/审计/xxx.md」——以前点不了，只能自己去主界面找
  const hits = L.findBarePaths('报告在 docs/审计/报告.md，数据见 out/result.json');
  assert.deepEqual(hits.map(h => h.path), ['docs/审计/报告.md', 'out/result.json']);
  const abs = L.findBarePaths('见 D:\\docs\\README.md 第 3 节');
  assert.deepEqual(abs.map(h => [h.path, h.at]), [['D:\\docs\\README.md', '']]);
  // 对照：扩展名后面紧跟别的字符的不算
  assert.equal(L.findBarePaths('见 D:\\a\\a.md5 out/x.jsonl').length, 0);
});

test('findBarePaths：重复调用不因正则 lastIndex 漂移', () => {
  const s = 'D:\\a\\1.docx';
  for (let i = 0; i < 3; i += 1) assert.equal(L.findBarePaths(s).length, 1, '第 ' + (i + 1) + ' 次');
});

// ---------------- 评审 B6（2026-11-26 a704 评审）----------------
// 这四条对应报告里点名的三个具体误判，逐条钉住。

test('B6：网址不被当成盘符路径（https 里的 s:/ 曾命中）', () => {
  // 实测：旧码 findBarePaths('见 https://example.com/x.docx 那个')
  // 返回 ["s://example.com/x.docx"]，网址被当本地文件去打开。
  for (const s of ['见 https://example.com/x.docx 那个',
                   '见 http://a.cn/y.pdf 哦',
                   '看 //host/z.png 吧']) {
    assert.deepEqual(L.findBarePaths(s).map(h => h.path), [], '不该命中：' + s);
  }
});

test('B6：相对路径不丢目录名（docs\\report.docx 曾被截成 \\report.docx）', () => {
  assert.deepEqual(L.findBarePaths('docs\\report.docx').map(h => h.path),
                   ['docs\\report.docx']);
  assert.deepEqual(L.findBarePaths('a/b/c.xlsx').map(h => h.path), ['a/b/c.xlsx']);
});

test('B6：#slide:3/shape:7 形状级锚点整体识别', () => {
  const hits = L.findBarePaths('看 D:\\p.pptx#slide:3/shape:7 那张');
  assert.equal(hits.length, 1);
  assert.equal(hits[0].path, 'D:\\p.pptx');
  assert.equal(hits[0].at, 'slide:3/shape:7');
});

test('B6：全角标点旁识别且不吃进路径', () => {
  // 旧码把左括号「（」整体吃进路径（缺左边界断言），得到 `（D:\a\b.docx`
  const cases = [
    ['（D:\\a\\b.docx）', 'D:\\a\\b.docx'],
    ['「D:\\a\\c.pdf」', 'D:\\a\\c.docx'.replace('docx', 'pdf')],
    ['《D:\\a\\d.xlsx》', 'D:\\a\\d.xlsx'],
    ['【D:\\a\\e.pptx】', 'D:\\a\\e.pptx'],
  ];
  for (const [text, want] of cases) {
    assert.deepEqual(L.findBarePaths(text).map(h => h.path), [want], text);
  }
});

test('B6：markdown-it 百分号编码后的中文链接能识别（经 decodeURIComponent）', () => {
  // markdown-it 把 `[报告](D:\work\报告.docx)` 渲染成
  // href="D:%5Cwork%5C%E6%8A%A5%E5%91%8A.docx"；不解码的话 asDocPath 看到
  // `D:%` 会按 URL 协议拒收，中文路径的 Markdown 链接全失效。
  // 这里模拟 linkifyNode 解码后的那一跳。
  const href = 'D:%5Cwork%5C%E6%8A%A5%E5%91%8A.docx';
  const r = L.asDocPath(decodeURIComponent(href));
  assert.equal(r.ok, true);
  assert.equal(r.path, 'D:\\work\\报告.docx');
});


test('a706 P3：带行号后缀的裸路径能命中，且 path 不含行号', () => {
  const hits = L.findBarePaths('见 docs/report.docx:12 第 12 行');
  assert.equal(hits.length, 1);
  assert.equal(hits[0].path, 'docs/report.docx');
  const hits2 = L.findBarePaths('错在 src/a.ts:12:5 处');
  assert.equal(hits2.length, 0, '非白名单扩展名不该命中');
  const hits3 = L.findBarePaths('打开 D:\\work\\b.xlsx:88 看看');
  assert.equal(hits3.length, 1);
  assert.equal(hits3[0].path, 'D:\\work\\b.xlsx');
});
