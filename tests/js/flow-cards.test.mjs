// 结论下方的附件卡片（web/js/harness/flow/cardrefs.js 的纯函数、cards.jsx 的渲染、model.js 的 cards 标记）：
// 抽取与类型、中文排版与括号、引号里的全角标点、长正文耗时、本回合改过的门控（写类工具行 / 变更集 / mtime 落窗）、去重与上限、存在性缓存与可见上限、
// 哪个回合的哪一条正文出卡、一条正文都没有的回合在回合末尾出卡、首屏截断的回合补齐后出卡、画出来的结构与点击入口；
// 另带 AI 定位请求的版本号（harness-pane.js 的 onShowRequest，从真源码切出来执行）。
// 纯函数用例对关键规则带变异对照（改坏一处源码，对应断言必须红）；组件用例走真组件渲染与真行为。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { pathToFileURL } from 'node:url';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';
import { projectRoot, web } from './helpers/load-web.mjs';

const rig = await flowRig();
const { world, turnHtml } = rig;
const refs = await web('harness/flow/cardrefs.js');
const model = await web('harness/flow/model.js');
const { _UI } = await web('harness/base.js');

const CWD = 'D:/proj/app';
const BS = String.fromCharCode(92);
const T0 = 1790000000000;
let rid = 0;
const R = (turnId, kind, f) => Object.assign({ rowId: ++rid, turnId, kind, at: T0 + rid, atSeq: rid }, f);
const head = (state) => R('t', 'turn_header', { state, origin: 'userInput', startedAt: T0, endedAt: T0 + 9000, activeMs: 9000 });
const said = (txt) => R('t', 'assistant_text', { text: txt, model: 'm' });
const tool = (name, status, input) => R('t', 'tool_call', { tool: name, status, input, tid: 'c' + rid, startedAt: T0, endedAt: T0 + 10 });
const srcOf = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8').replace(/\r\n/g, '\n');

// ---- 纯函数：抽取 / 解析 / 类型 ----

test('路径归一化与类型表：md / docx / xlsx / pptx / pdf / 图片认，html / 视频 / 音频不认', async () => {
  assert.equal(refs.typeOf('a/B.MD').kind, 'markdown');
  assert.equal(refs.typeOf('报告.docx').sub, '文档 · DOCX');
  assert.equal(refs.typeOf('表.xlsx').kind, 'xlsx');
  assert.equal(refs.typeOf('页.pptx').kind, 'pptx');
  assert.equal(refs.typeOf('文.pdf').kind, 'pdf');
  assert.equal(refs.typeOf('图.PNG').kind, 'image');
  assert.equal(refs.typeOf('图.ico').sub, '图片 · ICO');
  assert.equal(refs.typeOf('图.svg').kind, 'image');
  assert.equal(refs.typeOf('a.html'), null);
  assert.equal(refs.typeOf('a.mp4'), null);
  assert.equal(refs.typeOf('a.mp3'), null);
  assert.equal(refs.typeOf('a.txt'), null);
  assert.equal(refs.normalizePath('D:\\a\\b\\..\\c//d.md'), 'D:/a/c/d.md');
  assert.equal(refs.normalizePath('//host/share/x.md'), '//host/share/x.md');
  assert.equal(refs.resolvePath('docs\\a.md', CWD), 'D:/proj/app/docs/a.md');
  assert.equal(refs.resolvePath('../x.md', CWD), null, '逃出会话目录的相对引用不认');
  assert.equal(refs.resolvePath('~/x.md', CWD), null, '~/ 路径是给用户看的，不认');
  assert.equal(refs.resolvePath('<D:/x/y.docx>', CWD), 'D:/x/y.docx');
  assert.equal(refs.resolvePath('file:///D:/x/y.pdf', CWD), 'D:/x/y.pdf');
  assert.equal(refs.resolvePath('https://a.com/x.md', CWD), null);
  assert.equal(refs.resolvePath('out/my%20doc.docx', CWD), 'D:/proj/app/out/my doc.docx', '%20 还原成空格');
  // 反斜杠是分隔符：括号目录名不被 Markdown 的转义还原改坏，UNC 的反斜杠写法与正斜杠写法解析成同一个
  assert.equal(refs.resolvePath('D:' + BS + 'docs' + BS + '(v2)' + BS + 'a.docx', CWD), 'D:/docs/(v2)/a.docx');
  assert.equal(refs.resolvePath('D:/docs/(v2)/a.docx', CWD), 'D:/docs/(v2)/a.docx');
  assert.equal(refs.resolvePath(BS + BS + 'server' + BS + 'share' + BS + 'a.docx', CWD), '//server/share/a.docx');
  assert.equal(refs.resolvePath('//server/share/a.docx', CWD), '//server/share/a.docx');
  // `#` 之后是锚点，不参与判型
  assert.equal(refs.typeOf('D:/docs/方案.md#实施步骤').kind, 'markdown');
  assert.equal(refs.typeOf('file:///D:/out/report.pdf#page=3').kind, 'pdf');
  // 变异对照：类型表少一种（png 拿掉），PNG 认不出来
  const noPng = await mutantOf('harness/flow/cardrefs.js', "  { exts: ['.png'], kind: 'image', sub: '图片 · PNG' },\n", '');
  assert.equal(noPng.typeOf('图.PNG'), null, '变异体：png 从类型表里拿掉后认不出');
});

test('反斜杠原生写法与 UNC：转义括号只在 Markdown 链接里还原，别处的反斜杠都是分隔符', async () => {
  // 正文里的 Windows 原生写法：括号目录名、UNC，抽出来与正斜杠写法是同一个路径
  const bs = refs.extractReferences('已生成 D:' + BS + 'docs' + BS + '(v2)' + BS + 'a.docx', CWD).map((r) => r.path);
  assert.deepEqual(bs, ['D:/docs/(v2)/a.docx']);
  const sl = refs.extractReferences('已生成 D:/docs/(v2)/a.docx', CWD).map((r) => r.path);
  assert.deepEqual(sl, ['D:/docs/(v2)/a.docx'], '两种写法解析成同一路径');
  assert.deepEqual(refs.extractReferences('见 ' + BS + BS + 'server' + BS + 'share' + BS + 'a.docx', CWD).map((r) => r.path),
    ['//server/share/a.docx']);
  assert.deepEqual(refs.extractReferences('见 //server/share/a.docx', CWD).map((r) => r.path), ['//server/share/a.docx']);
  // 需要还原的只有 Markdown 链接目的地
  assert.deepEqual(refs.extractReferences('[b](out/b\\(1\\).docx)', CWD).map((r) => r.path), ['D:/proj/app/out/b(1).docx']);
  // 引号里的反斜杠不是 Markdown 转义，全是目录分隔符：`docs\(v2)\a.docx` 与正斜杠写法解析成同一条路径
  assert.deepEqual(refs.extractReferences('`docs\\(v2)\\a.docx`', CWD).map((r) => r.path), ['D:/proj/app/docs/(v2)/a.docx']);
  // 变异对照：把还原加回 resolvePath，反斜杠写法的分隔符被吃掉、UNC 被解析到会话目录下
  const back = await mutantOf('harness/flow/cardrefs.js',
    "  if (/^file:\\/\\//i.test(s)) {",
    "  s = s.replace(/\\\\([()\\\\])/g, '$1');\n  if (/^file:\\/\\//i.test(s)) {");
  assert.notEqual(back.extractReferences('`docs\\(v2)\\a.docx`', CWD).map((r) => r.path)[0], 'D:/proj/app/docs/(v2)/a.docx',
    '变异体：引号里的反斜杠被当成转义，括号前的分隔符丢了');
  assert.equal(back.resolvePath('D:' + BS + 'docs' + BS + '(v2)' + BS + 'a.docx', CWD), 'D:/docs(v2)/a.docx',
    '变异体：括号目录名前的分隔符丢了');
  assert.equal(back.resolvePath(BS + BS + 'server' + BS + 'share' + BS + 'a.docx', CWD), 'D:/proj/app/server/share/a.docx',
    '变异体：UNC 写法不再是 UNC');
});

test('路径带 # 锚点与角括号整段：锚点先剥、带空格的角括号路径不被切断', async () => {
  // `#` 之后是锚点：裸路径、反引号、file URL 三种写法都抽到不带锚点的路径
  assert.deepEqual(refs.extractReferences('见 D:/docs/方案.md#实施步骤', CWD).map((r) => r.path), ['D:/docs/方案.md']);
  assert.deepEqual(refs.extractReferences('见 `out/a.docx#p:3`', CWD).map((r) => r.path), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(refs.extractReferences('见 file:///D:/out/report.pdf#page=3', CWD).map((r) => r.path), ['D:/out/report.pdf']);
  // 文件名里的字面 #（写成 %23）不受影响
  assert.deepEqual(refs.extractReferences('out/a%23b.docx', CWD).map((r) => r.path), ['D:/proj/app/out/a#b.docx']);
  // 变异对照：解析后的路径拿去问会剥锚点的 typeOf——文件名里的 `#` 被当成锚点，这条引用整条丢掉
  const anchorBug = await mutantOf('harness/flow/cardrefs.js', '    const def = path ? typeOfPath(path) : null;',
    '    const def = path ? typeOf(path) : null;');
  assert.deepEqual(anchorBug.extractReferences('out/a%23b.docx', CWD), [], '变异体：%23 的引用被丢');
  assert.deepEqual(anchorBug.extractReferences('见 D:/docs/方案.md#实施步骤', CWD).map((r) => r.path), ['D:/docs/方案.md'],
    '变异体：带锚点的不受影响（剥锚点的是原文那一侧）');
  // 角括号整段包着的带空格路径：整体认，不再只剩尾段
  const ang = refs.extractReferences('见 <out/b doc.docx> 与 <D:/x/y.docx> 和 <D:/My Docs/z.pdf>', CWD).map((r) => r.path);
  assert.deepEqual(ang, ['D:/proj/app/out/b doc.docx', 'D:/x/y.docx', 'D:/My Docs/z.pdf']);
  // HTML 标签里的路径模样不认：带空格的只认首词像路径起点的
  const tag = refs.extractReferences('<img src=x.png> <a href=t.pdf>', CWD).map((r) => r.path);
  assert.equal(tag.includes('D:/proj/app/img src=x.png'), false, '不把标签内容当一条路径：' + tag);
  assert.equal(tag.includes('D:/proj/app/a href=t.pdf'), false, '不把标签内容当一条路径：' + tag);
  assert.deepEqual(refs.extractReferences('<out/x y.png>', CWD).map((r) => r.path), ['D:/proj/app/out/x y.png']);
  // 变异对照：角括号规则不认，带空格的被切成两段、只剩尾段出错卡
  const noAngle = await mutantOf('harness/flow/cardrefs.js',
    '    if (!s || !typeOf(s) || !looksPathStart(s)) continue;', '    if (true) continue;');
  assert.deepEqual(noAngle.extractReferences('见 <out/b doc.docx>', CWD).map((r) => r.path), ['D:/proj/app/doc.docx']);
});

test('抽取顺序：Markdown 链接、file URL、引号路径、裸路径；错配引号保护、重复位置只抽一次、带行号的剥掉', async () => {
  const text = [
    '先看 [方案](docs/plan.docx) 与 `notes/r.md:12`',
    '链接 file:///D:/out/report.pdf',
    '坏引号 "broken/x.md\' 不认，good/y.md 认；然后 图.png。',
  ].join('\n');
  const got = refs.extractReferences(text, CWD).map((r) => [r.kind, r.path]);
  assert.deepEqual(got, [
    ['docx', 'D:/proj/app/docs/plan.docx'],
    ['markdown', 'D:/proj/app/notes/r.md'],
    ['pdf', 'D:/out/report.pdf'],
    ['markdown', 'D:/proj/app/good/y.md'],
    ['image', 'D:/proj/app/图.png'],
  ]);
  assert.equal(got.some(([, p]) => p.includes('broken')), false, '错配引号里的路径不许被后续规则捞回来');
  // 同一个文件 Markdown 链接与裸路径都出现：抽得到两处引用，组装时按归一化路径只留一张卡
  const dup = refs.buildCards({ text: '[a](x.docx) 还有 x.docx', cwd: CWD, changed: [] });
  assert.equal(dup.length, 1);
  assert.equal(dup[0].title, 'x.docx');
  // https 链接里的 `//` 与 `s:/` 不算盘符路径
  assert.deepEqual(refs.extractReferences('看 https://a.com/x.md 好', CWD), []);
  // Markdown 链接：文件名带成对括号、带 title、尖括号包空格、%XX 编码、图片语法都认
  const md = refs.extractReferences([
    '[报告](out/a(1).docx)', '[提示](out/b.docx "标题")', '![图](out/c.png "标题")',
    '[空格](<out/my d.md>)', '[编码](out/e%20f.pdf)',
  ].join(' '), CWD).map((r) => r.path);
  assert.deepEqual(md, [
    'D:/proj/app/out/a(1).docx', 'D:/proj/app/out/b.docx', 'D:/proj/app/out/c.png',
    'D:/proj/app/out/my d.md', 'D:/proj/app/out/e f.pdf',
  ]);
  // 变异对照：错配引号的保护去掉，broken/x.md 会被裸路径规则捞出来
  const noProt = await mutantOf('harness/flow/cardrefs.js',
    "      if (m < n) skip.push([a, m]);               // 保护到下一个引号之前（内层配对照认）",
    "      if (m < n) ;               // 保护到下一个引号之前（内层配对照认）");
  assert.equal(noProt.extractReferences('"broken/x.md\' 不认', CWD).some((r) => r.path.includes('broken')), true,
    '变异体：错配引号保护的 protect 没了，broken/x.md 被捞回来');
});

test('中文排版、紧贴汉字与引号整句：全角标点 / 书名号 / 粗体 / 无空格紧贴都抽对；有歧义处给候选、由存在性定夺', async () => {
  const text = [
    '已生成 D:' + BS + 'docs' + BS + 'report.docx（共 18 页）',
    '见「方案.md」和《报告.pdf》以及（笔记.md）',
    '用 **out/c.docx** 做的，看 (out/b.docx) 与 a(1).docx',
    '文件：D:' + BS + 'docs' + BS + 'photo.png。',
    '已生成D:' + BS + 'docs' + BS + 'tight.docx',
    '见out/joined.docx 和 已修改joined.md',
    '“详见 D:' + BS + 'docs' + BS + 'quoted.docx”',
    '"See D:/docs/english.docx"',
    'It\'s "D:' + BS + 'docs' + BS + 'apos.docx" done',
    '（file:///D:/out/u.pdf）与《file:///D:/out/v.pdf》',
    'file:///D:/out/dots.pdf…',
    'out/a%23b.docx',
    '[a](out/a.docx (t)) 和 [b](out/b\\(1\\).docx)',
  ].join('\n');
  const pick = (text, disk, changed = []) => {
    const at = Date.now() + Math.floor(Math.random() * 1e6);
    const cs = refs.buildCards({ text, cwd: CWD, changed });
    for (const c of cs) for (const x of (c.candidates || [c])) refs.rememberExists(x.path, disk.includes(x.path), at);
    return refs.visibleKnown(cs, at).map((c) => c.path);
  };
  const refsGot = refs.extractReferences(text, CWD);
  const got = refsGot.map((r) => r.path);
  // 首选（非备选）候选就是这些；紧贴汉字的剥前缀形态作备选（alt）额外给，由存在性定夺
  assert.deepEqual(refsGot.filter((r) => !r.alt).map((r) => r.path), [
    'D:/docs/report.docx', 'D:/proj/app/方案.md', 'D:/proj/app/报告.pdf',
    'D:/proj/app/笔记.md', 'D:/proj/app/out/c.docx', 'D:/proj/app/out/b.docx',
    'D:/proj/app/a(1).docx', 'D:/docs/photo.png', 'D:/docs/tight.docx',
    'D:/proj/app/见out/joined.docx', 'D:/proj/app/已修改joined.md',
    'D:/docs/quoted.docx', 'D:/docs/english.docx', 'D:/docs/apos.docx',
    'D:/out/u.pdf', 'D:/out/v.pdf', 'D:/out/dots.pdf', 'D:/proj/app/out/a#b.docx',
    'D:/proj/app/out/a.docx', 'D:/proj/app/out/b(1).docx',
  ]);
  assert.ok(got.includes('D:/proj/app/out/joined.docx') && got.includes('D:/proj/app/joined.md'), '备选候选也在');
  // 歧义由存在性定夺：只有剥掉前缀的那份在盘上 → 卡片只出它；整段在盘上 → 出整段
  assert.deepEqual(pick('见out/joined.docx', ['D:/proj/app/out/joined.docx']), ['D:/proj/app/out/joined.docx']);
  assert.deepEqual(pick('见out/joined.docx', ['D:/proj/app/见out/joined.docx']), ['D:/proj/app/见out/joined.docx']);
  // 中文文件名不被剥掉：整段候选保留
  assert.ok(refs.extractReferences('附件1.docx', CWD).some((r) => r.path === 'D:/proj/app/附件1.docx'));
  {
    const ms = refs.extractReferences('会议纪要2024-12-16.md', CWD);
    assert.equal(ms[0].path, 'D:/proj/app/会议纪要2024-12-16.md');
    assert.equal(ms[0].alt, undefined, '整段是首选');
    assert.ok(ms.some((r) => r.alt && r.path === 'D:/proj/app/2024-12-16.md'), '切到数字开头的形态是备选');
  }
  assert.deepEqual(pick('见「方案.docx」和《报告.pdf》以及（笔记.pptx）', ['D:/proj/app/方案.docx', 'D:/proj/app/报告.pdf', 'D:/proj/app/笔记.pptx']),
    ['D:/proj/app/笔记.pptx', 'D:/proj/app/报告.pdf', 'D:/proj/app/方案.docx']);
  assert.deepEqual(pick('已生成 年度总结2024.docx', ['D:/proj/app/年度总结2024.docx']), ['D:/proj/app/年度总结2024.docx']);
  assert.deepEqual(pick('已生成年度总结2024.docx', ['D:/proj/app/年度总结2024.docx']), ['D:/proj/app/年度总结2024.docx']);
  assert.deepEqual(pick('已生成年度总结2024.docx', ['D:/proj/app/2024.docx']), ['D:/proj/app/2024.docx']);
  assert.deepEqual(pick('请查收附件1.docx', ['D:/proj/app/附件1.docx']), ['D:/proj/app/附件1.docx']);
  assert.deepEqual(pick('请查收数据表v2.xlsx', ['D:/proj/app/数据表v2.xlsx']), ['D:/proj/app/数据表v2.xlsx']);
  assert.deepEqual(pick('已生成年度总结.docx', ['D:/proj/app/年度总结.docx']), ['D:/proj/app/年度总结.docx']);
  // 引号句子里的撇号 / 嵌套引号不放弃整段
  assert.deepEqual(pick('"It\'s out/my file.docx"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('“It\'s out/my file.docx”', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"He said \'out/a.docx\' and out/my file.docx"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  // 带空格的硬起点路径（前后有前缀 / 后缀）
  assert.deepEqual(pick('"See D:/My Documents/report.docx for details"', ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  assert.deepEqual(pick('“详见 D:/docs/my file.docx 完了”', ['D:/docs/my file.docx']), ['D:/docs/my file.docx']);
  assert.deepEqual(pick('"See C:/Program Files/App/report.docx"', ['C:/Program Files/App/report.docx']), ['C:/Program Files/App/report.docx']);
  assert.deepEqual(pick('“file:///D:/my docs/a.pdf”', ['D:/my docs/a.pdf']), ['D:/my docs/a.pdf']);
  // 10 份带数字中文名交付物：歧义备选不占名额，10 张都出
  const ten = Array.from({ length: 10 }, (_, i) => `报告${i + 1}.docx`).join('、');
  const tenDisk = Array.from({ length: 10 }, (_, i) => `D:/proj/app/报告${i + 1}.docx`);
  assert.deepEqual(pick(ten, tenDisk).length, 10);
  const tenBt = Array.from({ length: 10 }, (_, i) => '`报告' + (i + 1) + '.docx`').join(' ');
  const tenCards = refs.buildCards({ text: tenBt, cwd: CWD, changed: [] });
  assert.equal(tenCards.filter((c) => tenDisk.includes(c.path)).length, 10, '10 份首选都在候选里');
  assert.deepEqual(pick(tenBt, tenDisk).length, 10, '盘上 10 份全出');
  // file URL 结尾的长破折号 / 波浪号剥掉
  assert.deepEqual(pick('file:///D:/out/a.pdf— 和 file:///D:/out/b.pdf～', ['D:/out/a.pdf', 'D:/out/b.pdf']).sort(), ['D:/out/a.pdf', 'D:/out/b.pdf']);
  // 引号里带空格的相对路径：整段与各段都作候选（整段第一优先）
  assert.deepEqual(refs.extractReferences('"out/my file.docx"', CWD).map((r) => r.path).slice(0, 1), ['D:/proj/app/out/my file.docx']);
  assert.ok(refs.extractReferences('“out/my file.docx”', CWD).some((r) => r.path === 'D:/proj/app/out/my file.docx'));
  assert.ok(refs.extractReferences('"See out/my file.docx for details"', CWD).some((r) => r.path === 'D:/proj/app/out/my file.docx'));
  // 引号里两个路径各算各的，不拼成一条
  assert.deepEqual(refs.extractReferences('“D:/docs/a.docx 和 D:/docs/b.docx”', CWD).map((r) => r.path),
    ['D:/docs/a.docx', 'D:/docs/b.docx']);
  assert.deepEqual(pick('“D:/docs/a.docx 和 D:/docs/b.docx”', ['D:/docs/a.docx', 'D:/docs/b.docx']),
    ['D:/docs/b.docx', 'D:/docs/a.docx']);
  assert.deepEqual(refs.extractReferences('`详见D:/docs/a.docx` 和 `See D:/docs/c.docx`', CWD).map((r) => r.path),
    ['D:/docs/a.docx', 'D:/docs/c.docx']);
  // 变异对照：不剥括号，`(out/b.docx)` 带着左括号解析不出来
  const raw = await mutantOf('harness/flow/cardrefs.js', '  while (b - a > 1) {', '  while (false) {');
  const rawGot = raw.extractReferences('看 (out/b.docx)', CWD).map((r) => r.path);
  assert.ok(!rawGot.includes('D:/proj/app/out/b.docx'), '变异体：括号不剥，抽出来的是带左括号的错误路径 ' + rawGot);
  // 变异对照：盘符硬起点不往前找，`已生成D:\docs\x.docx` 抽不出盘符路径
  const noHard = await mutantOf('harness/flow/cardrefs.js', 'const hm = DRIVE_AT.exec(stripped);', 'const hm = null;');
  assert.equal(noHard.extractReferences('已生成D:' + BS + 'docs' + BS + 'x.docx', CWD).some((r) => r.path.startsWith('D:/docs/')), false,
    '变异体：不回硬起点，抽不出盘符路径');
  // 长前缀中文句（超过 8 个汉字）：末尾的文件名仍要在候选里（hanCuts 取靠后的切点）
  assert.deepEqual(pick('已经成功为您生成了report.docx', ['D:/proj/app/report.docx']), ['D:/proj/app/report.docx']);
  assert.deepEqual(pick('根据您的要求已经为您生成了年度总结2024.docx', ['D:/proj/app/年度总结2024.docx']), ['D:/proj/app/年度总结2024.docx']);
  assert.deepEqual(pick('这是我在工作目录下为您生成的年度报告2024.docx', ['D:/proj/app/年度报告2024.docx']), ['D:/proj/app/年度报告2024.docx']);
  // 单引号对内 / 嵌套引号里的带空格路径
  assert.deepEqual(pick("'It's out/my file.docx'", ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick("'don't open out/my file.docx'", ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"He said \'out/my file.docx\' done"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('“他说 \'out/my file.docx\' 好了”', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"See \'D:/My Documents/report.docx\' now"', ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  // 错配引号（同行后面还有成对双引号）整段保护不认，不把 broken 当引用
  const mis = refs.extractReferences('"broken/x.docx\' 和 "good/a.docx"', CWD).map((r) => r.path);
  assert.deepEqual(mis, ['D:/proj/app/good/a.docx']);
  // 15 份紧贴带数字中文名：每份一组一张卡，盘上只放剥前缀名时能出 10 张
  const fifteen = Array.from({ length: 15 }, (_, i) => `已生成年度总结${i + 1}.docx`).join(' ');
  const cutDisk = Array.from({ length: 15 }, (_, i) => `D:/proj/app/年度总结${i + 1}.docx`);
  assert.equal(refs.buildCards({ text: fifteen, cwd: CWD, changed: [] }).length, 15, '15 组不放大候选数');
  assert.deepEqual(pick(fifteen, cutDisk).length, 10, '10 张可见上限内全部命中剥前缀名');
  // 8 句带前后缀的硬起点路径：每句一组，8 个都在可见里
  const hard8 = Array.from({ length: 8 }, (_, i) => `"See D:/My Documents/report${i + 1}.docx for details"`).join(' ');
  const hardDisk = Array.from({ length: 8 }, (_, i) => `D:/My Documents/report${i + 1}.docx`);
  assert.deepEqual(pick(hard8, hardDisk).sort(), hardDisk.slice().sort());
  // 14 份紧贴：候选仍是 14 组（不放大 stat 请求）
  const fourteen = Array.from({ length: 14 }, (_, i) => `已生成年度总结${i + 1}.docx`).join(' ');
  assert.equal(refs.buildCards({ text: fourteen, cwd: CWD, changed: [] }).length, 14);
  // 长中文文件名（汉字 ≥ 8）带数字：数字前边界必在候选里，正确文件出卡；盘上同时有 2024.docx 不出错卡
  assert.deepEqual(pick('已生成年度工作总结报告2024.docx', ['D:/proj/app/年度工作总结报告2024.docx']), ['D:/proj/app/年度工作总结报告2024.docx']);
  assert.deepEqual(pick('已生成年度工作总结报告2024.docx', ['D:/proj/app/年度工作总结报告2024.docx', 'D:/proj/app/2024.docx']),
    ['D:/proj/app/年度工作总结报告2024.docx'], '盘上两份都在时组内按长度降序先命中正确的那份');
  assert.deepEqual(pick('请查收项目进度汇报材料2024.docx', ['D:/proj/app/项目进度汇报材料2024.docx']), ['D:/proj/app/项目进度汇报材料2024.docx']);
  assert.deepEqual(pick('请查收年度工作总结报告书.docx', ['D:/proj/app/年度工作总结报告书.docx']), ['D:/proj/app/年度工作总结报告书.docx']);
  assert.deepEqual(pick('已经成功为您生成了年度工作总结报告2024.docx', ['D:/proj/app/年度工作总结报告2024.docx']), ['D:/proj/app/年度工作总结报告2024.docx']);
  // 双引号句内嵌单引号词（'hello' / 'Open' / 'Save As'）：闭引号不是撇号，整段照认；盘上有诱饵也不出错的卡
  assert.deepEqual(pick('"He said \'hello\' out/my file.docx"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"Click \'Save As\' then check D:/My Documents/report.docx"', ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  assert.deepEqual(pick('"See \'report\' at D:/My Documents/report.docx"', ['D:/My Documents/report.docx', 'D:/proj/app/Documents/report.docx']),
    ['D:/My Documents/report.docx'], '盘上有尾段诱饵 Documents/report.docx 时仍出正确绝对路径');
  // 所有格撇号不算引号：整段引号句照认，带空格路径出正确卡
  assert.deepEqual(pick('"Check the teams\' report at out/my file.docx"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"See the users\' guide: D:/My Documents/report.docx"', ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  assert.deepEqual(pick('“参考 teams\' 的报告 out/my file.docx”', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  // 引号内再嵌一层带空格的同种 / 另一种引号：整段照认（两层嵌套）；双引号句里嵌多个带空格路径都认
  assert.deepEqual(pick('“他说 “out/my file.docx” 好了”', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"He said "out/my file.docx" done"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"He said "out/a b.docx" and "out/c d.docx" done"', ['D:/proj/app/out/a b.docx', 'D:/proj/app/out/c d.docx']),
    ['D:/proj/app/out/c d.docx', 'D:/proj/app/out/a b.docx']);
  // 外层开引号没闭合（错配）：整段里的路径不认（“broken/x.docx 和 “good/a.docx” 只认 good）
  assert.deepEqual(pick('“broken/x.docx 和 “good/a.docx”', ['D:/proj/app/good/a.docx']), ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('“broken/x.docx 和 “good/a.docx”', ['D:/proj/app/broken/x.docx']), [], '错配句的 broken 不认');
  assert.deepEqual(pick('‘broken/x.docx 和 ‘good/a.docx’', ['D:/proj/app/broken/x.docx']), []);
  // 多空格原文的单空格归一备选
  assert.deepEqual(pick('"See  D:/My  Documents/report.docx  for  details"', ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  // 文件名 ≥ 64 汉字：切点有界但正确名仍在候选（头 / 尾各留一段切点）
  assert.deepEqual(pick('请查收' + '名'.repeat(64) + '2024.docx', ['D:/proj/app/' + '名'.repeat(64) + '2024.docx']),
    ['D:/proj/app/' + '名'.repeat(64) + '2024.docx']);
  assert.deepEqual(pick('请查收' + '名'.repeat(64) + '.docx', ['D:/proj/app/' + '名'.repeat(64) + '.docx', 'D:/proj/app/2024.docx']),
    ['D:/proj/app/' + '名'.repeat(64) + '.docx']);
  // 单组候选硬上限 1200（头 1160 按长度序 + 尾 40 最短后缀；原文 + 单空格归一两种形态实测最多约 1010，截断兜底）：汉字-数字交替名不膨胀
  const altName = refs.buildCards({ text: '请查收' + '年1'.repeat(250) + '.docx', cwd: CWD, changed: [] });
  assert.ok(altName[0].candidates.length <= 1200, '单组候选有界 ' + altName[0].candidates.length);
  assert.deepEqual(pick('请查收' + '年1'.repeat(250) + '.docx', ['D:/proj/app/' + '年1'.repeat(250) + '.docx']),
    ['D:/proj/app/' + '年1'.repeat(250) + '.docx']);
  const wide = refs.buildCards({ text: '“' + '名'.repeat(500) + '/  x.docx' + '”', cwd: CWD, changed: [] });
  assert.ok(wide.every((c) => c.candidates.length <= 1200), '多空格长名单组候选有界');
  // 多空格长路径 / 长目录名：归一形态 + 原文切点在 1160 头内不被截掉
  {
    const longDir = '名'.repeat(280) + '/' + '名'.repeat(41) + '  ' + '名'.repeat(3) + '.docx';
    const want = 'D:/proj/app/' + '名' + '/' + '名'.repeat(41) + ' ' + '名'.repeat(3) + '.docx';
    assert.deepEqual(pick('“' + longDir + '”', [want]), [want]);
    const want2 = 'D:/proj/app/' + '名'.repeat(20) + '/  x.docx';
    assert.deepEqual(pick('“' + '名'.repeat(500) + '/  x.docx' + '”', [want2]), [want2]);
  }
  // 超长中文前缀（160 汉字）+ 文件名：剥前缀正确名不被上限截掉；盘上同时有 2024.docx 只出正确卡
  const longPre = '请'.repeat(160) + '名'.repeat(41) + '2024.docx';
  const longPreWant = 'D:/proj/app/' + '名'.repeat(41) + '2024.docx';
  assert.deepEqual(pick(longPre, [longPreWant, 'D:/proj/app/2024.docx']), [longPreWant]);
  // 多空格原文 + 前缀汉字 + 盘上剥前缀单空格名
  assert.deepEqual(pick('"out/' + '名'.repeat(4) + '  ' + '名'.repeat(3) + ' 2024.docx"', ['D:/proj/app/' + '名'.repeat(3) + ' ' + '名'.repeat(3) + ' 2024.docx']),
    ['D:/proj/app/' + '名'.repeat(3) + ' ' + '名'.repeat(3) + ' 2024.docx']);
  // 奇数个双引号行（英寸 " / 漏闭引号）+ 句内短单引号词：整句照认
  assert.deepEqual(pick('"Click \'Open\' then out/my file.docx" on a 15" monitor', ['D:/proj/app/out/my file.docx', 'D:/proj/app/file.docx']),
    ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"Click \'Open\' then out/my file.docx" and then "oops', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('He is 6\'2" tall and said "click \'Save As\' to open D:/docs/a.docx"', ['D:/docs/a.docx']), ['D:/docs/a.docx']);
  // 奇数行 + 成对单引号词 / 两个所有格：错配段不泄漏，正常句后续路径不漏
  assert.deepEqual(pick('"broken/x.docx and \'Open\' report 和 "good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
    ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('"broken/x.docx and \'Open\' report 和 "good/a.docx"', ['D:/proj/app/broken/x.docx']), []);
  assert.deepEqual(pick('"broken/x.docx and teams\' and users\' report 和 "good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
    ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('A 15" monitor: click \'Open\' then see out/old.docx and "out/new file.docx"', ['D:/proj/app/out/new file.docx', 'D:/proj/app/file.docx']),
    ['D:/proj/app/out/new file.docx']);
  assert.deepEqual(pick('在 15" 屏上，点 \'Save\' 保存 out/old.docx 后看 "out/new file.docx"', ['D:/proj/app/out/new file.docx']),
    ['D:/proj/app/out/new file.docx']);
  // 引号包住以数字结尾的路径 / 路径 + 尾部说明词 / 尾部行号 / 英寸未闭合句：闭引号不被当英寸
  assert.deepEqual(pick('"out/a.docx:12"', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('"docs/plan.md:12"', ['D:/proj/app/docs/plan.md'], ['docs/plan.md']), ['D:/proj/app/docs/plan.md']);
  assert.deepEqual(pick('"out/a.docx 2024"', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('"out/a.docx v2"', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('"Open out/a.docx in Word 2024"', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('"See out/my file.docx 2024"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"报告 2024.docx v2"', ['D:/proj/app/报告 2024.docx']), ['D:/proj/app/报告 2024.docx']);
  assert.deepEqual(pick('"out/old.docx 2024" and "out/new file.docx"', ['D:/proj/app/out/old.docx', 'D:/proj/app/out/new file.docx', 'D:/proj/app/file.docx']),
    ['D:/proj/app/out/new file.docx', 'D:/proj/app/out/old.docx']);
  assert.deepEqual(pick('"See D:/My Documents/report.docx on a 15" monitor', ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  assert.deepEqual(pick('A 15" monitor: click \'Open\' then see out/old.docx "', ['D:/proj/app/out/old.docx']), ['D:/proj/app/out/old.docx']);
  // 错配句 / 未闭合句的句尾英寸不能搅乱配对：错配段不泄漏、后续路径不漏
  for (const tail of [' on a 15" monitor', ' 15"', ' (15" monitor)', ' on a 27" screen']) {
    assert.deepEqual(pick('"broken/x.docx and \'Open\' report 和 "good/a.docx"' + tail, ['D:/proj/app/broken/x.docx']), [], tail);
    assert.deepEqual(pick('"broken/x.docx and \'Open\' report 和 "good/a.docx"' + tail, ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
      ['D:/proj/app/good/a.docx'], tail);
    assert.deepEqual(pick('"先看 broken/x.docx 的 \'Save\' 按钮，然后 "out/good file.docx"' + tail, ['D:/proj/app/broken/x.docx']), [], tail);
    assert.deepEqual(pick('"先看 broken/x.docx 的 \'Save\' 按钮，然后 "out/good file.docx"' + tail, ['D:/proj/app/out/good file.docx', 'D:/proj/app/file.docx']),
      ['D:/proj/app/out/good file.docx'], tail);
  }
  for (const t of ['"See out/a.docx on a 15" monitor and "out/b.docx', '"out/a.docx on 15" monitor and "out/b.docx',
                   '"out/a.docx on a 15" monitor; "out/b.docx', '"See out/a.docx on a 15" monitor and "out/b.docx"']) {
    assert.deepEqual(pick(t, ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
      ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx'], t);
  }
  // 前置无路径引号词 + 错配引号句：错配段不泄漏，前缀引号词照护
  for (const t of ['"Open" "broken/x.docx\' and "good/a.docx"', '"Click \'Open\' then "broken/x.docx\' and "good/a.docx"',
                   '"Save As" and "broken/x.docx\' and "good/a.docx"', '"Open" "broken/x.docx and \'Open\' report 和 "good/a.docx"']) {
    assert.deepEqual(pick(t, ['D:/proj/app/broken/x.docx']), [], t);
    assert.deepEqual(pick(t, ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']), ['D:/proj/app/good/a.docx'], t);
  }
  assert.deepEqual(pick('"Open" and "broken/x.docx\' and out/a.docx', ['D:/proj/app/broken/x.docx', 'D:/proj/app/out/a.docx']),
    ['D:/proj/app/out/a.docx']);
  // 直引号错配外层 + 句中路径 + 后续引用：旧路径不泄漏、新路径照出（与弯引号 R30 族同语义）
  for (const m of [' 和 ', ' and ', '，然后 ', ' then ', ' 已生成，请查收 ', ' 所述，见 ', ' ', ' and then ', ' 与 ', '，然后']) {
    assert.deepEqual(pick('"broken/x.docx' + m + '"good/a.docx"', ['D:/proj/app/broken/x.docx']), [], '错配外层直引号：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + '"good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
      ['D:/proj/app/good/a.docx'], '错配外层直引号：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + 'out/a.docx', ['D:/proj/app/broken/x.docx']), [], '错配外层直引号裸尾：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + 'out/a.docx', ['D:/proj/app/broken/x.docx', 'D:/proj/app/out/a.docx']),
      ['D:/proj/app/out/a.docx'], '错配外层直引号裸尾：' + m);
  }
  // 中缀是说明词（不是连接词）：引号里「路径 + 说明词」算完整引用，外层不让位，两引用都照认。带不带空格、
  // 带不带全角标点逐句同判——闭引号后紧贴一条不带引号的路径时，旧路径 + 全角逗号 + 说明的写法也在内
  for (const m of [' 请见', '，请见', ' 见', '，见', ' 请查收', '，请查收', ' 详见', '，详见']) {
    assert.deepEqual(pick('"broken/x.docx' + m + '"good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']).sort(),
      ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx'], '说明词中缀：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + '"good/a.docx"', ['D:/proj/app/broken/x.docx']), ['D:/proj/app/broken/x.docx'],
      '说明词中缀：' + m);
  }
  assert.deepEqual(pick('"broken/x.docx 和 "good/a.docx" 都已生成"', ['D:/proj/app/broken/x.docx']), []);
  assert.deepEqual(pick('"broken/x.docx 和 "good/a.docx" 都已生成"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
    ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('"Open" "broken/x.docx and out/a.docx', ['D:/proj/app/broken/x.docx', 'D:/proj/app/out/a.docx']),
    ['D:/proj/app/out/a.docx']);
  // 正常嵌套 / 正常两对引号不误伤
  assert.deepEqual(pick('"He said "out/my file.docx" done"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"He said "out/my file.docx done"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"详见 "out/my file.docx"，请查收"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"out/a.docx done" and "out/b.docx"', ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
    ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']);
  assert.deepEqual(pick('"out/a.docx done"', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('"out/a.docx 2024 和 "out/b.docx"', ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']), ['D:/proj/app/out/b.docx'],
    '外层以空白收尾的「路径 + 尾词」不是完整引用：按错配外层让位');
  // 第 12 次报告的三条边界：连接词紧贴第二开引号 / 闭引号后紧贴括号 / 弯引号 4 引号句
  for (const m of [' 以及', ' 然后', ' ——', '然后']) {
    assert.deepEqual(pick('"broken/x.docx' + m + '"good/a.docx', ['D:/proj/app/broken/x.docx']), [], '紧贴中缀：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + '"good/a.docx', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
      ['D:/proj/app/good/a.docx'], '紧贴中缀：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + '"out/a.docx', ['D:/proj/app/broken/x.docx', 'D:/proj/app/out/a.docx']),
      ['D:/proj/app/out/a.docx'], '紧贴中缀裸尾：' + m);
  }
  assert.deepEqual(pick('"broken/x.docx然后"good/a.docx"', ['D:/proj/app/broken/x.docx']), []);
  assert.deepEqual(pick('"broken/x.docx然后"good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']), ['D:/proj/app/good/a.docx']);
  for (const tail of [')', '）。', ') 都已生成']) {
    assert.deepEqual(pick('"broken/x.docx 和 "good/a.docx' + tail, ['D:/proj/app/broken/x.docx']), [], '尾随括号：' + tail);
    assert.deepEqual(pick('"broken/x.docx 和 "good/a.docx' + tail, ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
      ['D:/proj/app/good/a.docx'], '尾随括号：' + tail);
  }
  assert.deepEqual(pick('"broken/x.docx 和 ("good/a.docx)', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']), ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('“broken/x.docx 和 “good/a.docx” 都已生成”', ['D:/proj/app/broken/x.docx']), []);
  assert.deepEqual(pick('“broken/x.docx 和 “good/a.docx” 都已生成”', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
    ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('“broken/x.docx 和 “good/a.docx”请查收”', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']), ['D:/proj/app/good/a.docx']);
  assert.deepEqual(pick('“他说 “out/my file.docx” 好了”', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('“已为您生成 “out/my file.docx”，请查收”', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('"out/a.docx 2024" and "out/b.docx"', ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
    ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']);
  assert.deepEqual(pick('"out/a.docx 2024 " and "out/b.docx"', ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
    ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']);
  // 第 13 次报告的三条边界：双引号引号词夹层错配句 / 引号内无空格带不配平括号 / 连接词紧贴裸路径
  for (const s of ['"broken/x.docx "mid 15" c 和 "good/a.docx"', '"broken/x.docx "draft v2" 然后 "good/a.docx"',
    '"broken/x.docx "note 12" 以及 "good/a.docx"', '"broken/x.docx "draft" 然后 "good/a.docx"',
    '"broken/x.docx "草稿" 和 "good/a.docx"', '"broken/x.docx "Save As" 和 "good/a.docx"', '"broken/x.docx "12" 和 "good/a.docx"']) {
    assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx']), [], '引号词夹层：' + s);
    assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']), ['D:/proj/app/good/a.docx'], '引号词夹层：' + s);
  }
  for (const s of ['"out/a.docx)"', '"(out/a.docx)"', '"out/a.docx)" done', 'See "out/a.docx)"', 'See "out/a.docx)" done']) {
    assert.deepEqual(pick(s, ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx'], '引号内不配平括号：' + s);
  }
  for (const m of ['和', '以及', '然后', '接着', '还有', '并且', '或者', '及', '或', '与', 'and', 'then', 'or']) {
    assert.deepEqual(pick('"broken/x.docx' + m + 'out/a.docx', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx'], '紧贴连接词裸路径：' + m);
    assert.deepEqual(pick('"broken/x.docx' + m + 'out/a.docx', ['D:/proj/app/broken/x.docx']), [], '紧贴连接词裸路径旧路径不泄漏：' + m);
  }
  // 正常句不误伤
  for (const s of ['"out/a.docx"and"out/b.docx"', '"out/a.docx" 和 "out/b.docx"', '"out/a.docx" then "out/b.docx"',
    '"out/a.docx" and then "out/b.docx"', '"out/a.docx" 详见 "out/b.docx"']) {
    assert.deepEqual(pick(s, ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
      ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx'], '正常句：' + s);
  }
  assert.deepEqual(pick('"He said "out/a.docx" (see below)"', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  // 引号词后紧贴标点、数字前的英寸与闭引号：正常句不误伤
  assert.deepEqual(pick('"Open"：out/a.docx', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('"out/a.docx 2024" on a 15" monitor', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  assert.deepEqual(pick('A 12" and B 15" monitor: "broken/x.docx and \'Open\' report 和 "good/a.docx"', ['D:/proj/app/broken/x.docx']), []);
  assert.deepEqual(pick('"out/a.docx:15" and "out/b.docx:12"', ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
    ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']);
  // 第 14 次报告的三条边界：引号词夹层紧贴族 / 夹层让位后裸尾 / 句首落单开引号紧贴整段路径
  for (const r of ['mid', 'Open', 'Save As', 'a b c d', 'mid 15', 'draft v2', '12']) {
    for (const tail of ['"good/a.docx"', '"out/a.docx"', 'out/a.docx']) {
      const s = '"broken/x.docx "' + r + '""' + tail;
      assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx']), [], '夹层紧贴：' + s);
      const want = tail.includes('good') ? 'D:/proj/app/good/a.docx' : 'D:/proj/app/out/a.docx';
      assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx', want]), [want], '夹层紧贴：' + s);
    }
  }
  for (const s of ['"broken/x.docx "mid 15" "out/a.docx', '"broken/x.docx "draft v2" "out/a.docx',
    '"broken/x.docx "mid 15" 和 "out/a.docx', '"broken/x.docx "mid 15" 然后 "out/a.docx',
    '"broken/x.docx "mid 15" "out/a.docx"', '"broken/x.docx "mid 15" 和 out/a.docx']) {
    assert.deepEqual(pick(s, ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx'], '夹层裸尾：' + s);
    assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx']), [], '夹层裸尾旧路径不泄漏：' + s);
  }
  assert.deepEqual(pick('"out/a.docx', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx'], '句首落单开引号紧贴整段路径照认');
  assert.deepEqual(pick('"out/a.docx\'', ['D:/proj/app/out/a.docx']), [], '词后紧贴的收尾引号仍整段保护');
  assert.deepEqual(pick('"broken/x.md\'', ['D:/proj/app/broken/x.md']), [], '词后紧贴的收尾引号仍整段保护');
  // 让位后开引号不再配回（变异对照：去掉 yieldedOpen 回退检查，夹层紧贴会泄漏 broken）
  const revived = await mutantOf('harness/flow/cardrefs.js',
    '        if (used.has(ai) || yieldedOpen.has(ai)) continue;',
    '        if (used.has(ai)) continue;');
  assert.equal(revived.extractReferences('"broken/x.docx "mid""good/a.docx"', CWD).some((r) => r.path.includes('broken')), true,
    '变异体：让位开引号配回，broken 重新泄漏');
  // 第 15 次报告的新 P1：夹层引号词内容本身含引号字符（`""quoted""`）与多层 / 空夹层
  for (const r of ['"quoted"', '"a b"', '"he said hi"', '"note v2"', '"hi"']) {
    for (const m of ['', ' ', ' 和 ', '，', ' 然后 ', ' 以及 ', ' and ']) {
      for (const tail of ['"good/a.docx"', '"out/a.docx"', 'out/a.docx']) {
        const s = '"broken/x.docx "' + r + '"' + m + tail;
        assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx']), [], '含引号夹层：' + s);
        const want = tail.includes('good') ? 'D:/proj/app/good/a.docx' : 'D:/proj/app/out/a.docx';
        assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx', want]), [want], '含引号夹层：' + s);
      }
    }
  }
  for (const s of ['"broken/x.docx """"good/a.docx"', '"broken/x.docx "" ""good/a.docx"', '"broken/x.docx """" "good/a.docx"',
    '"broken/x.docx """quoted""""good/a.docx"', '"broken/x.docx """" out/a.docx', '"broken/x.docx """" and out/a.docx',
    '"broken/x.docx """quoted""" out/a.docx', '"he said "hi""good/a.docx"']) {
    assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx']), [], '多层 / 空夹层：' + s);
  }
  // 第 15 次报告的「英寸夹层」题面（`"broken/x.docx 15" and "good/a.docx"`）与其必须守住的句子
  // `"out/a.docx 15" and "out/b.docx"` 逐字符同模板（只差路径名），不能按路径名区分：按守句优先两引用都照认
  for (const s of ['"out/a.docx 15" and "out/b.docx"', '"out/a.docx on a 15" monitor and "out/b.docx"']) {
    assert.deepEqual(pick(s, ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
      ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx'], '同模板守句：' + s);
  }
  assert.deepEqual(pick('"broken/x.docx 15" and "good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']).sort(),
    ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx'], '与守句同模板：两引用照认（不泄漏是路径名不可区分所致）');
  // 第 15 次报告的「五引号句」题面 `"out/a.docx "mid" "out/b.docx" done` 与错配族 `"broken/x.docx "mid" "out/a.docx"` 同模板：
  // 外层 `"out/a.docx "` 以空白收尾按错配外层让位、旧路径被保护，只出后写的引用（与错配族同判）
  assert.deepEqual(pick('"out/a.docx "mid" "out/b.docx" done', ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']),
    ['D:/proj/app/out/b.docx'], '同模板让位：只出后写的引用');
  assert.deepEqual(pick('"out/a.docx "mid" done', ['D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx']);
  // 第 16 次报告的新 P1：两引号空夹层 + 英文连接词 + 裸路径尾（与中文连接词同判）
  for (const m of [' and ', ' or ', ' then ', ' AND ', ' OR ', 'and ', 'or ', 'then ', ' 和 ', ' 或 ', ' 然后 ']) {
    for (const s of ['"broken/x.docx ""' + m + 'out/a.docx"', '"broken/x.docx ""' + m + '"out/a.docx"']) {
      assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx']), [], '空夹层连接词：' + s);
      assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx', 'D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx'], '空夹层连接词：' + s);
    }
  }
  for (const s of ['"broken/x.docx "" 和 out/a.docx"', '"broken/x.docx ""and out/a.docx"',
    '"broken/x.docx ""  and out/a.docx"', '"broken/x.docx "" " "" and out/a.docx"']) {
    assert.deepEqual(pick(s, ['D:/proj/app/broken/x.docx', 'D:/proj/app/out/a.docx']), ['D:/proj/app/out/a.docx'], '空夹层：' + s);
  }
  // 完整引用后跟 and 族不受空夹层放行影响
  for (const s of ['"out/a.docx" and "out/b.docx"', '"out/a.docx"and"out/b.docx"', '"out/a.docx" or "out/b.docx"',
    '"out/a.docx"then"out/b.docx"', '"out/a.docx" then out/b.docx"', '"out/a.docx done"" and out/b.docx"']) {
    assert.deepEqual(pick(s, ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx']).sort(),
      ['D:/proj/app/out/a.docx', 'D:/proj/app/out/b.docx'], '完整引用守句：' + s);
  }
  // 候选串不含引号（硬段里粘着的引号串被过滤），但文件名里的字面撇号保留（John's report.docx）
  for (const x of refs.extractReferences('“D:/proj/app/“out/my file.docx”', CWD)) {
    assert.equal(/["'`“”‘’]/.test(x.raw), false, '候选不含引号：' + x.raw);
  }
  assert.deepEqual(pick('"See D:/My Documents/John\'s report.docx"', ["D:/My Documents/John's report.docx"]), ["D:/My Documents/John's report.docx"]);
  assert.deepEqual(pick('"See D:/My Documents/John\'s report.docx"', ["D:/My Documents/John's report.docx", 'D:/proj/app/report.docx']),
    ["D:/My Documents/John's report.docx"], '盘上有尾词诱饵 report.docx 时仍出带撇号的正确路径');
  assert.deepEqual(pick('“详见 D:/docs/team\'s plan.docx 完了”', ["D:/docs/team's plan.docx"]), ["D:/docs/team's plan.docx"]);
  assert.deepEqual(pick('"out/John\'s file.docx"', ["D:/proj/app/out/John's file.docx"]), ["D:/proj/app/out/John's file.docx"]);
  // 嵌套引号句内层路径紧跟汉字 / 全角标点（中文交付排版常见）
  for (const [t, want] of [
    ['“他说 “out/my file.docx”好了”', 'D:/proj/app/out/my file.docx'],
    ['“已为您生成 “out/my file.docx”，请查收”', 'D:/proj/app/out/my file.docx'],
    ['“详见 “out/my file.docx”（共3页）”', 'D:/proj/app/out/my file.docx'],
    ['“详见 “D:/docs/my file.docx”。更多见下一节”', 'D:/docs/my file.docx'],
    ['“请查收 "out/my file.docx"，谢谢”', 'D:/proj/app/out/my file.docx'],
    ['“请查收 \'out/my file.docx\'，谢谢”', 'D:/proj/app/out/my file.docx'],
  ]) assert.deepEqual(pick(t, [want]), [want], t);
  // 错配句里带所有格撇号：错配段的路径仍不认
  assert.deepEqual(pick('"broken/x.docx and teams\' report 和 "good/a.docx"', ['D:/proj/app/broken/x.docx', 'D:/proj/app/good/a.docx']),
    ['D:/proj/app/good/a.docx']);
  // 单引号括整句 + 所有格 + 末尾带空格路径；句首 / 句中所有格不吞整句
  assert.deepEqual(pick('\'Check \'out/a.docx\' and teams\' report at out/my file.docx\'', ['D:/proj/app/out/my file.docx']),
    ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick("'Users' guide at D:/My Documents/report.docx'", ['D:/My Documents/report.docx']), ['D:/My Documents/report.docx']);
  assert.deepEqual(pick("'Users' guide at D:/My Documents/report.docx'", ['D:/My Documents/report.docx', 'D:/proj/app/Documents/report.docx']),
    ['D:/My Documents/report.docx'], '尾段诱饵 Documents/report.docx 不出错卡');
  assert.deepEqual(pick("'The teams' report at out/my file.docx'", ['D:/proj/app/out/my file.docx', 'D:/proj/app/file.docx']),
    ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick("'The teams' and users' reports at out/my file.docx'", ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  // 双 / 中文引号句内的多词单引号短语（≥3 词、>16 字符）照认
  assert.deepEqual(pick('"Click \'Save All Changes\' then check D:/My Documents/report.docx"', ['D:/My Documents/report.docx']),
    ['D:/My Documents/report.docx']);
  assert.deepEqual(pick('"See \'configuration settings\' in out/my file.docx"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('“点击 \'Open Recent Files\' 后看 D:/My Documents/report.docx”', ['D:/My Documents/report.docx']),
    ['D:/My Documents/report.docx']);
  assert.deepEqual(pick('"He said \'This is a fairly long phrase\' out/my file.docx"', ['D:/proj/app/out/my file.docx']),
    ['D:/proj/app/out/my file.docx']);
  // 超长前缀 + 超长文件名（切点总数超过窗口也不靠近似）
  assert.deepEqual(pick('前'.repeat(30) + '名'.repeat(200) + '2024.docx', ['D:/proj/app/' + '名'.repeat(200) + '2024.docx', 'D:/proj/app/2024.docx']),
    ['D:/proj/app/' + '名'.repeat(200) + '2024.docx']);
  // 偏移与原文切片一致：剥引号拼词与多空格原文都按原文跨度给出（归一空格备选 alt 是另一形态）
  for (const t of ['"See \'D:/My Documents/report.docx\' now"', '"out/my  file.docx"', '“详见 D:/docs/my  file.docx 完了”',
                   '"See  D:/My  Documents/report.docx  for  details"', '"He said \'out/a.docx\' and out/my file.docx"']) {
    for (const x of refs.extractReferences(t, CWD)) {
      if (x.alt) continue;
      assert.equal(t.slice(x.start, x.end), x.raw, '偏移与原文切片一致：' + t + ' → ' + JSON.stringify(x.raw));
    }
  }
  // 原文多空格的归一备选仍可命中盘上单空格文件
  assert.deepEqual(pick('"out/my  file.docx"', ['D:/proj/app/out/my file.docx']), ['D:/proj/app/out/my file.docx']);
  assert.deepEqual(pick('“详见 D:/docs/my  file.docx 完了”', ['D:/docs/my file.docx']), ['D:/docs/my file.docx']);
});

test('长正文与嵌套结构不卡：重复引号段、六千段带引号的干扰文本、长括号串、长链接都在 1 秒内完成', async () => {
  const t0 = Date.now();
  const big = '"a/ b "'.repeat(6000) + ' 结尾见 out/final.docx';
  assert.deepEqual(refs.extractReferences(big, CWD).map((r) => r.path), ['D:/proj/app/out/final.docx']);
  const t1 = Date.now();
  refs.extractReferences('"a.docx"'.repeat(8000), CWD);
  const t2 = Date.now();
  refs.extractReferences('('.repeat(6000) + 'a.docx' + ')'.repeat(6000), CWD);
  const t3 = Date.now();
  refs.extractReferences('[a]('.repeat(3000) + 'x.docx' + ')'.repeat(3000), CWD);
  const t4 = Date.now();
  refs.extractReferences('“'.repeat(64000), CWD);
  refs.extractReferences('“'.repeat(32000) + '”', CWD);
  refs.extractReferences('[a]('.repeat(16000), CWD);
  refs.extractReferences('"'.repeat(64000), CWD);
  refs.extractReferences('“' + 'out/a.docx '.repeat(8000) + '”', CWD);
  assert.ok(t1 - t0 < 1000, '干扰文本耗时 ' + (t1 - t0) + 'ms');
  assert.ok(t2 - t1 < 1000, '八千段引号耗时 ' + (t2 - t1) + 'ms');
  assert.ok(t3 - t2 < 1000, '长括号串耗时 ' + (t3 - t2) + 'ms');
  assert.ok(Date.now() - t3 < 1000, '长链接耗时 ' + (Date.now() - t3) + 'ms');
  assert.ok(Date.now() - t4 < 2000, '未配对中文引号与未闭合链接耗时 ' + (Date.now() - t4) + 'ms');
  // 带空格的硬段与 file:// 清单、以及大文本的组装（分桶分组）都是线性的
  const p0 = Date.now();
  refs.extractReferences('“' + 'D:/docs/a b.docx '.repeat(32000) + '”', CWD);
  const p1 = Date.now();
  refs.extractReferences('“' + 'file:///D:/a b.pdf '.repeat(8000) + '”', CWD);
  const p2 = Date.now();
  refs.buildCards({ text: '“' + 'out/a.docx '.repeat(32000) + '”', cwd: CWD, changed: [] });
  const p3 = Date.now();
  // 线性增长的绝对阈值：同样输入实测在 1.1～1.8 秒随负载浮动，阈值取 3000ms 留余量
  assert.ok(p1 - p0 < 3000, '带空格硬段清单耗时 ' + (p1 - p0) + 'ms');
  assert.ok(p2 - p1 < 3000, '带空格 file:// 清单耗时 ' + (p2 - p1) + 'ms');
  assert.ok(p3 - p2 < 3000, '三万多条引用的组装耗时 ' + (p3 - p2) + 'ms');
});

test('组装：正文引用不论类型都出（不再有 md 门控）；本回合改过的文件直接成卡（正文没提到也出）；去重、末尾优先、候选上限 15', async () => {
  const text = '产出 `a.md` 与 `b.docx`、`c.md`。';
  const none = refs.buildCards({ text, cwd: CWD, changed: [] });
  assert.deepEqual(none.map((c) => c.title), ['c.md', 'b.docx', 'a.md'], '正文里的引用都出、末尾提到的排前面');
  // 变更集里正文没提到的文件直接成卡（最近的在前）；正文已出过的去重
  const withChanged = refs.buildCards({ text, cwd: CWD,
    changed: ['D:\\proj\\app\\a.md', 'D:/proj/app/notes/结论.docx', 'D:\\out\\报告.pdf'] });
  assert.deepEqual(withChanged.map((c) => c.title), ['c.md', 'b.docx', 'a.md', '报告.pdf', '结论.docx']);
  // 变更集里类型认不出的与逃出会话目录的相对路径忽略；空正文也照出变更集里的
  assert.deepEqual(refs.buildCards({ text: '就是聊聊天', cwd: CWD,
    changed: ['D:/proj/app/main.py', '../x.md', 'D:/proj/app/ok.docx'] }).map((c) => c.title), ['ok.docx']);
  assert.deepEqual(refs.buildCards({ text: '', cwd: CWD, changed: ['D:/proj/app/only.pdf'] }).map((c) => c.title), ['only.pdf']);
  // 写类工具行：只认成功终态的（success）；出错、被停、还在跑、子代理的写类行都不算；相对路径按会话目录解析
  const rows = [
    tool('Write', 'success', { file_path: 'c.md' }),
    tool('Edit', 'error', { file_path: 'a.md' }),
    tool('Write', 'cancelled', { file_path: 's.md' }),
    tool('Edit', 'running', { file_path: 'r.md' }),
    tool('Write', 'streaming_input', { file_path: 'st.md' }),
    tool('MultiEdit', 'success', { file_path: 'D:/other/b.md' }),
    tool('NotebookEdit', 'success', { notebook_path: 'nb.ipynb' }),
    tool('Read', 'success', { file_path: 'd.md' }),
    // 子代理投影里的写类行（主投影里没有子代理内部的 Write 行）：不算主回合改过的
    R('t', 'subagent', { agentId: 'a1', tool: 'Write', status: 'success', input: { file_path: 'sub.md' }, tid: 'c' + rid }),
  ];
  assert.deepEqual(refs.changedFromRows(rows, CWD), ['D:/proj/app/c.md', 'D:/other/b.md', 'D:/proj/app/nb.ipynb']);
  // wroteRow 是这道的唯一判据（changedFromRows 与「没有正文的回合带不带卡片挂点」都认它）：逐行给结论
  assert.deepEqual(rows.map((r) => refs.wroteRow(r)), [true, false, false, false, false, true, true, false, false]);
  assert.equal(refs.wroteRow(tool('Write', 'success', {})), false, '没带路径的不算');
  assert.equal(refs.wroteRow(tool('Write', 'success', { file_path: '   ' })), false, '路径只有空白的不算');
  assert.equal(refs.wroteRow(null), false);
  // 变异对照：不看来路（kind），子代理的写类行会被算成主回合改过的
  const judge = "if (!row || row.kind !== 'tool_call' || !WRITE_TOOLS.has(row.tool) || row.status !== 'success') return false;";
  const anyKind = await mutantOf('harness/flow/cardrefs.js', judge,
    "if (!row || !WRITE_TOOLS.has(row.tool) || row.status !== 'success') return false;");
  assert.ok(anyKind.changedFromRows(rows, CWD).includes('D:/proj/app/sub.md'), '变异体：子代理的写类行混了进来');
  // 变异对照：恢复成「只排 error」，被停的 s.md 会混进来
  const loose = await mutantOf('harness/flow/cardrefs.js', judge, judge.replace("row.status !== 'success'", "row.status === 'error'"));
  assert.ok(loose.changedFromRows(rows, CWD).includes('D:/proj/app/s.md'), '变异体：被停的写调用也算改过');
  // 变异对照：不带路径也算——空入参的写调用混进来，解析不出路径却占着一席
  const noPath = await mutantOf('harness/flow/cardrefs.js',
    "  return !!String(inp.file_path || inp.notebook_path || '').trim();", "  return true;");
  assert.equal(noPath.wroteRow(tool('Write', 'success', {})), true, '变异体：没带路径的写调用也算改过');
  // 候选上限 15（正文 20 个不同文件）
  const many = Array.from({ length: 20 }, (_, i) => `f${i}.docx`).join(' ');
  const capped = refs.buildCards({ text: many, cwd: CWD, changed: [] });
  assert.equal(capped.length, refs.MAX_CANDIDATES);
  assert.equal(capped.length, 15);
  assert.equal(capped[0].title, 'f19.docx', '从末尾往前数');
  // 变更集与正文共用上限：正文已占满时变更集不再加卡；都算在内时最多 15
  const manyChanged = Array.from({ length: 20 }, (_, i) => `D:/p/g${i}.docx`);
  assert.equal(refs.buildCards({ text: many, cwd: CWD, changed: manyChanged }).length, 15, '变更集不突破候选上限');
  const onlyChanged = refs.buildCards({ text: '聊聊天', cwd: CWD, changed: manyChanged });
  assert.equal(onlyChanged.length, 15);
  assert.equal(onlyChanged[0].title, 'g19.docx', '变更集里最近的排前面');
  // 变异对照：上限改大 / 逃逸检查去掉
  const big = await mutantOf('harness/flow/cardrefs.js', 'export const MAX_CANDIDATES = 15;', 'export const MAX_CANDIDATES = 99;');
  assert.equal(big.buildCards({ text: many, cwd: CWD, changed: [] }).length, 20);
  const badResolve = await mutantOf('harness/flow/cardrefs.js', "if (al !== bl && !al.startsWith(bl + '/')) return null;", 'if (false) return null;');
  assert.equal(badResolve.resolvePath('../x.md', CWD), 'D:/proj/x.md', '变异体：逃出会话目录也被放行');
});

test('存在性缓存与可见上限：全查过才算定、可见最多 10 张、按缓存 60 秒有效', async () => {
  const cards = Array.from({ length: 12 }, (_, i) => ({ id: 'docx:' + i, kind: 'docx', title: i + '.docx', subtitle: '文档 · DOCX', path: `D:/p/${i}.docx` }));
  const now = 5000;
  assert.equal(refs.settledKnown(cards, now), null, '没查过：还不算定');
  assert.deepEqual(refs.settledKnown([], now), []);
  const asked = [];
  const vis = await refs.resolveVisibleCards(cards, async (p) => { asked.push(p); return !p.endsWith('/1.docx'); }, now);
  assert.equal(asked.length, 12, '每一条都问一次');
  assert.equal(vis.length, 10, '存在性校验后可见上限 10 张');
  assert.equal(vis.some((c) => c.title === '1.docx'), false, '不存在的被滤掉');
  assert.equal((await refs.resolveVisibleCards(cards, async () => { throw new Error('不该再问'); }, now)).length, 10, '同一时段再算不重复问');
  assert.equal(refs.settledKnown(cards, now).length, 10);
  assert.equal(refs.settledKnown(cards, now + 61000), null, '过了 60 秒缓存作废');
  const vis9 = await mutantOf('harness/flow/cardrefs.js', 'export const MAX_VISIBLE = 10;', 'export const MAX_VISIBLE = 9;');
  assert.equal((await vis9.resolveVisibleCards(cards, async () => true, now)).length, 9, '变异体：可见上限改小');
  // check 自己抛错：当作「不在」处理，不让整条 resolve 失败；但这一次没有结论，不记进缓存
  const cards2 = [{ id: 'pdf:1', kind: 'pdf', title: 'x.pdf', subtitle: '文档 · PDF', path: 'D:/p/boom.pdf' }];
  assert.deepEqual(await refs.resolveVisibleCards(cards2, async () => { throw new Error('接口炸了'); }, now), []);
  assert.equal(refs.knownExists('D:/p/boom.pdf', now), null, '查询失败没有结论，不当成「不在」记下');
  // 路径写法不同的两张卡只问一次（问的是第一次见到的写法）
  const asked2 = [];
  const cards3 = [
    { id: 'pdf:a', kind: 'pdf', title: 'a.pdf', subtitle: '文档 · PDF', path: 'D:\\q\\a.pdf' },
    { id: 'pdf:b', kind: 'pdf', title: 'a.pdf', subtitle: '文档 · PDF', path: 'D:/q/a.pdf' },
  ];
  const vis3 = await refs.resolveVisibleCards(cards3, async (p) => { asked2.push(p); return true; }, now);
  assert.equal(asked2.length, 1, '同一条归一化路径只问一次');
  assert.equal(vis3.length, 2, '两张卡都保留（去重在组装那一步，resolve 只负责校验）');
  // 分组卡片：组里一条在盘上就停（首选在盘上只问一次）；全不在才逐轮问完
  const groupCard = (id, ...paths) => ({
    id: 'docx:' + id, kind: 'docx', title: id + '.docx', subtitle: '文档 · DOCX', path: paths[0], group: id,
    candidates: paths.map((p, i) => ({ id: 'docx:' + p, kind: 'docx', title: i + '.docx', subtitle: '文档 · DOCX', path: p })),
  });
  const g1 = [groupCard('a', 'D:/g/a1.docx', 'D:/g/a2.docx', 'D:/g/a3.docx')];
  const askedG = [];
  const visG = await refs.resolveVisibleCards(g1, async (p) => { askedG.push(p); return p === 'D:/g/a1.docx'; }, now + 1000);
  assert.deepEqual(askedG, ['D:/g/a1.docx'], '首选就在盘上：只问一次');
  assert.deepEqual(visG.map((c) => c.path), ['D:/g/a1.docx']);
  const g2 = [groupCard('b', 'D:/g/b1.docx', 'D:/g/b2.docx', 'D:/g/b3.docx')];
  const askedG2 = [];
  const visG2 = await refs.resolveVisibleCards(g2, async (p) => { askedG2.push(p); return p === 'D:/g/b2.docx'; }, now + 1000);
  assert.deepEqual(askedG2, ['D:/g/b1.docx', 'D:/g/b2.docx'], '问到第二个命中就停，第三个不问');
  assert.deepEqual(visG2.map((c) => c.path), ['D:/g/b2.docx']);
  const g3 = [groupCard('c', 'D:/g/c1.docx', 'D:/g/c2.docx')];
  const askedG3 = [];
  const visG3 = await refs.resolveVisibleCards(g3, async (p) => { askedG3.push(p); return false; }, now + 1000);
  assert.deepEqual(askedG3, ['D:/g/c1.docx', 'D:/g/c2.docx'], '全不在：逐个问完');
  assert.deepEqual(visG3, []);
  // settledKnown：组内已有命中即算定（后面的候选不必再查）；只有「无命中且有没查的」才悬着
  const g4 = [groupCard('d', 'D:/g/d1.docx', 'D:/g/d2.docx')];
  refs.rememberExists('D:/g/d1.docx', true, now + 2000);
  assert.deepEqual(refs.settledKnown(g4, now + 2000).map((c) => c.path), ['D:/g/d1.docx'], '首选命中就定');
  refs.rememberExists('D:/g/d1.docx', false, now + 2000);
  assert.equal(refs.settledKnown(g4, now + 2000), null, '没命中且第二个没查：悬着');
  refs.rememberExists('D:/g/d2.docx', false, now + 2000);
  assert.deepEqual(refs.settledKnown(g4, now + 2000), [], '全不在：定了，无可见卡');
  // 靠后的候选命中缓存、前面的首选还没查：不能跳过前面直接定成靠后的那个
  const g5 = [groupCard('e', 'D:/g/e1.docx', 'D:/g/e2.docx')];
  refs.rememberExists('D:/g/e2.docx', true, now + 3000);
  assert.equal(refs.settledKnown(g5, now + 3000), null, '首选没查过：整组悬着，交给 resolve 从前往后查');
  const visE = await refs.resolveVisibleCards(g5, async (p) => { return p === 'D:/g/e1.docx'; }, now + 3000);
  assert.deepEqual(visE.map((c) => c.path), ['D:/g/e1.docx'], 'resolve 先查首选 e1，命中就出它而不是缓存里的 e2');
  // 本轮结论不受全局缓存上限淘汰影响：候选总量超过缓存上限时仍可见
  const manyG = Array.from({ length: 15 }, (_, i) => groupCard('m' + i,
    ...Array.from({ length: 150 }, (_, k) => 'D:/g/m' + i + '_' + k + '.docx')));
  const visM = await refs.resolveVisibleCards(manyG, async (p) => p === 'D:/g/m0_10.docx' || p === 'D:/g/m14_10.docx', now + 4000);
  assert.deepEqual(visM.map((c) => c.path), ['D:/g/m0_10.docx', 'D:/g/m14_10.docx'], '超过全局缓存上限的早先组结论也不丢');
});

test('回合门控：本回合改过才出卡——写类工具行 / 变更集 / mtime 落回合窗（±1 秒）三路任一命中；不给门控信息照旧只看存在性', async () => {
  const at = 910000;
  const WIN = { from: T0 + 1000, to: T0 + 5000 };
  const P = (n) => 'D:/proj/app/out/' + n;
  const cardsOf = (paths) => paths.map((p) => {
    const def = refs.typeOfPath(p);
    return { id: def.kind + ':' + p, kind: def.kind, title: refs.leafOf(p), subtitle: def.sub, path: p };
  });
  const cs = cardsOf(['a.docx', 'b.docx', 'c.docx', 'd.docx', 'e.docx'].map(P));
  const mtimeOf = (p) => (p === P('a.docx') ? T0 + 2000 : p === P('b.docx') ? T0 + 5000 + 500
    : p === P('c.docx') ? T0 + 5000 + refs.TURN_SLACK_MS + 1 : p === P('d.docx') ? T0 + 1000 - refs.TURN_SLACK_MS - 1 : 0);
  const seed = (mod, cards, win) => { for (const c of cards) mod.rememberExists(c.path, true, at, mtimeOf(c.path), win); };
  seed(refs, cs, WIN);
  // 不给 turn：旧行为，在盘上的全出
  assert.equal(refs.visibleKnown(cs, at).length, 5);
  // 给 turn：a 在窗内、b 卡在窗尾 + 余量内、c 超出窗 + 余量、d 早于窗 - 余量、e 没有 mtime → 只出 a、b；e 在变更集里也照出
  const turn = { changed: [P('e.docx')], win: WIN };
  assert.deepEqual(refs.visibleKnown(cs, at, turn).map((c) => c.title).sort(), ['a.docx', 'b.docx', 'e.docx']);
  // 变更集里的文件不要求 mtime 落窗（写类工具行证成的也同理，它们本来就不靠 mtime）
  refs.rememberExists(P('e.docx'), true, at, T0 + 900000, WIN);
  assert.deepEqual(refs.visibleKnown(cs, at, turn).map((c) => c.title).sort(), ['a.docx', 'b.docx', 'e.docx']);
  // 没有时间窗（回合末态不明）时 mtime 那一路不生效：只认变更集
  assert.deepEqual(refs.visibleKnown(cs, at, { changed: [P('e.docx')], win: null }).map((c) => c.title), ['e.docx']);
  // 有 from 没 to 也当没有时间窗（不是单点窗）
  assert.equal(refs.turnGate({ changed: [], win: { from: T0 + 1000 } }).win, null, '缺 to 的窗不生效');
  // 变更集里的路径大小写、反斜杠归一后比对
  assert.deepEqual(refs.visibleKnown(cardsOf([P('f.docx')]), at, { changed: ['D:\\PROJ\\APP\\out\\F.docx'], win: null }).map((c) => c.title), []);
  refs.rememberExists(P('f.docx'), true, at, T0 + 900000);
  assert.deepEqual(refs.visibleKnown(cardsOf([P('f.docx')]), at, { changed: ['D:\\PROJ\\APP\\out\\F.docx'], win: null }).map((c) => c.title), ['f.docx']);
  // resolveVisibleCards 带 turn：check 回 {ok, mtime}——同一次请求里按上面同一套判
  const t2 = at + 1;
  const ask = [];
  const got = await refs.resolveVisibleCards(cardsOf([P('g.docx'), P('h.docx')]), async (p) => {
    ask.push(p);
    return { ok: true, mtime: p.endsWith('g.docx') ? T0 + 3000 : T0 + 800000 };
  }, t2, { win: WIN });
  assert.deepEqual(ask.sort(), [P('g.docx'), P('h.docx')]);
  assert.deepEqual(got.map((c) => c.title), ['g.docx'], 'mtime 落窗的才出');
  // 跨回合复用缓存：同一路径在另一个时间窗里查过（winKey 不同）→ 视作没查过，要重问 stat；同一时间窗内照常复用
  const WIN_B = { from: T0 + 60000, to: T0 + 70000 };
  const cardsB = cardsOf([P('g.docx')]);
  assert.equal(refs.settledKnown(cardsB, t2, { win: WIN_B }), null, '旧窗口的 mtime 结论不跨窗复用');
  const askB = [];
  const gotB = await refs.resolveVisibleCards(cardsB, async (p) => { askB.push(p); return { ok: true, mtime: T0 + 65000 }; }, t2 + 1, { win: WIN_B });
  assert.deepEqual(askB, [P('g.docx')], '换窗后重新 stat');
  assert.deepEqual(gotB.map((c) => c.title), ['g.docx']);
  assert.equal(refs.settledKnown(cardsB, t2 + 2, { win: WIN_B }).length, 1, '同一窗口内复用同一份结论，不再问');
  // 反向：上一回合窗里查过的旧 mtime 不能被下一回合误用（不重问就误出卡）
  assert.equal(refs.settledKnown(cardsB, t2 + 3, { win: WIN }), null, '旧窗结论在本窗视作没查过，交给重查');
  assert.equal(refs.settledCached(cardsB, { win: WIN }), null, 'settledCached 在旧窗下也视作没查过（不画旧 mtime 的卡）');
  // UNC 路径不做变更集直出（/api/doc/stat 按安全策略拒绝网络路径）
  assert.deepEqual(refs.buildCards({ text: '聊聊天', cwd: CWD, changed: ['\\\\server\\share\\a.docx', '//server/share/b.docx'] }), []);
  // 变异对照：窗判据恒真 → 窗外的 c、d 也出（变异体是独立模块实例，缓存要给它自己填一遍）
  const noWin = await mutantOf('harness/flow/cardrefs.js',
    "  return rec.mtime >= w.from - TURN_SLACK_MS && rec.mtime <= w.to + TURN_SLACK_MS;", '  return true;');
  seed(noWin, cs, WIN);
  assert.equal(noWin.visibleKnown(cs, at, turn).length, 5, '变异体：窗判据去掉后窗外全出');
  // 变异对照：余量改 0 → 窗尾 + 0.5 秒的 b 不出
  const tight = await mutantOf('harness/flow/cardrefs.js', 'export const TURN_SLACK_MS = 1000;', 'export const TURN_SLACK_MS = 0;');
  seed(tight, cs, WIN);
  assert.deepEqual(tight.visibleKnown(cs, at, turn).map((c) => c.title).sort(), ['a.docx', 'e.docx']);
  // 变异对照：缓存不复核时间窗 → 换窗后旧 mtime 结论被误用，不算「没查过」（变异体独立实例，缓存自己填）
  const leak = await mutantOf('harness/flow/cardrefs.js',
    "  if (gate && gate.win && e.winKey !== winKeyOf(gate.win)) return null;", '');
  leak.rememberExists(P('g.docx'), true, t2 + 1, T0 + 65000, WIN_B);
  assert.notEqual(leak.settledKnown(cardsB, t2 + 3, { win: WIN }), null, '变异体：换窗后仍复用旧结论');
});

test('存在性查询失败不进缓存：这一次不出卡，下一次照常再问；只有明确结论才缓存', async () => {
  const cards = [
    { id: 'pdf:a', kind: 'pdf', title: 'a.pdf', subtitle: '文档 · PDF', path: 'D:/pf/a.pdf' },
    { id: 'pdf:b', kind: 'pdf', title: 'b.pdf', subtitle: '文档 · PDF', path: 'D:/pf/b.pdf' },
  ];
  const asked = [];
  let fail = true;
  const check = async (p) => { asked.push(p); if (fail) throw new Error('网络错误'); return true; };
  const t0 = 90000;
  // 回合结束那一刻接口没答上来：两张都不出，两条都没有缓存结论
  assert.deepEqual(await refs.resolveVisibleCards(cards, check, t0), []);
  assert.deepEqual(asked, ['D:/pf/a.pdf', 'D:/pf/b.pdf'], '每条只问一次，不因为失败反复重问');
  assert.equal(refs.knownExists('D:/pf/a.pdf', t0), null);
  assert.equal(refs.settledKnown(cards, t0), null, '都还没有结论：悬着');
  // 接口恢复（还在 60 秒内）：照常再问，出卡
  fail = false;
  const vis = await refs.resolveVisibleCards(cards, check, t0 + 1000);
  assert.deepEqual(vis.map((c) => c.path), ['D:/pf/a.pdf', 'D:/pf/b.pdf']);
  assert.deepEqual(asked, ['D:/pf/a.pdf', 'D:/pf/b.pdf', 'D:/pf/a.pdf', 'D:/pf/b.pdf']);
  assert.deepEqual(refs.settledKnown(cards, t0 + 1000).map((c) => c.path), ['D:/pf/a.pdf', 'D:/pf/b.pdf'], '明确的结论进了缓存');
  // 对照：明确「不在」照常缓存，60 秒内不再问
  const gone = [{ id: 'pdf:g', kind: 'pdf', title: 'g.pdf', subtitle: '文档 · PDF', path: 'D:/pf/gone.pdf' }];
  const askedG = [];
  const no = async (p) => { askedG.push(p); return false; };
  assert.deepEqual(await refs.resolveVisibleCards(gone, no, t0 + 1000), []);
  assert.equal(refs.knownExists('D:/pf/gone.pdf', t0 + 1000), false);
  assert.deepEqual(await refs.resolveVisibleCards(gone, no, t0 + 2000), []);
  assert.deepEqual(askedG, ['D:/pf/gone.pdf'], '明确不在的 60 秒内不再问');
  // 组内首选查询失败：整组这一次不出，不跳过它去认靠后的候选
  const grp = [{
    id: 'docx:h', kind: 'docx', title: 'h.docx', subtitle: '文档 · DOCX', path: 'D:/pf/h1.docx', group: 'h',
    candidates: [
      { id: 'docx:h1', kind: 'docx', title: '1.docx', subtitle: '文档 · DOCX', path: 'D:/pf/h1.docx' },
      { id: 'docx:h2', kind: 'docx', title: '2.docx', subtitle: '文档 · DOCX', path: 'D:/pf/h2.docx' },
    ],
  }];
  const askedH = [];
  assert.deepEqual(await refs.resolveVisibleCards(grp, async (p) => { askedH.push(p); throw new Error('boom'); }, t0 + 3000), []);
  assert.deepEqual(askedH, ['D:/pf/h1.docx'], '只问首选，失败就停，不问靠后的');
  // 回了非布尔的也算没问到
  const odd = [{ id: 'pdf:o', kind: 'pdf', title: 'o.pdf', subtitle: '文档 · PDF', path: 'D:/pf/odd.pdf' }];
  assert.deepEqual(await refs.resolveVisibleCards(odd, async () => undefined, t0 + 4000), []);
  assert.equal(refs.knownExists('D:/pf/odd.pdf', t0 + 4000), null);
  // 组件问后端的那一半（cards.jsx 的 checkPath）：响应 JSON 的 ok 是布尔才算问到，在时带 mtime（毫秒）；其余抛出去
  const { checkPath } = await web('harness/flow/cards.js');
  assert.equal(typeof checkPath, 'function', 'cards.jsx 要导出 checkPath（转译产物没跟上会走到这里）');
  const realFetch = globalThis.fetch;
  const reply = (body, ok) => { globalThis.fetch = async () => ({ ok, json: async () => body }); };
  try {
    reply({ ok: true, size: 3, mtime: 1797911699.658, revision: '3:1' }, true);
    assert.deepEqual(await checkPath('D:/pf/a.pdf'), { ok: true, mtime: 1797911699658 }, 'mtime 秒转毫秒');
    reply({ ok: true, size: 3, mtime: 1, revision: '3:1' }, true);
    assert.deepEqual(await checkPath('D:/pf/a.pdf'), { ok: true, mtime: 1000 });
    reply({ ok: false, err: '文件不存在' }, false);             // 文件不存在：后端回 400 + JSON，这是明确的「不在」
    assert.equal(await checkPath('D:/pf/none.pdf'), false);
    reply({ ok: true, size: 3 }, true);                         // 在但没有 mtime：只回布尔
    assert.equal(await checkPath('D:/pf/a.pdf'), true);
    reply({ err: '响应里没有 ok' }, true);
    await assert.rejects(checkPath('D:/pf/x.pdf'), /没有给出结论/);
    globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };   // 网络错误
    await assert.rejects(checkPath('D:/pf/x.pdf'), /Failed to fetch/);
    globalThis.fetch = async () => ({ ok: false, json: async () => { throw new SyntaxError('Unexpected token <'); } });   // 5xx 的错误页
    await assert.rejects(checkPath('D:/pf/x.pdf'), /Unexpected token/);
    globalThis.fetch = async (url) => ({ ok: true, json: async () => ({ ok: String(url).includes(encodeURIComponent('D:/pf/a.pdf')) }) });
    assert.equal(await checkPath('D:/pf/a.pdf'), true, '路径经编码放进查询串');
  } finally { globalThis.fetch = realFetch; }
  // 变异对照：把失败改回当成「不在」记进缓存——查询失败的那一条就有了「不在」的缓存结论
  const loose = await mutantOf('harness/flow/cardrefs.js',
    "      if (rec !== null) rememberExists(need[i], rec.ok, stamp, rec.mtime, wkey);",
    "      rememberExists(need[i], rec === null ? false : rec.ok, stamp, rec && rec.mtime, wkey);");
  const one = [{ id: 'pdf:m', kind: 'pdf', title: 'm.pdf', subtitle: '文档 · PDF', path: 'D:/pf/m.pdf' }];
  assert.deepEqual(await loose.resolveVisibleCards(one, async () => { throw new Error('boom'); }, t0 + 5000), []);
  assert.equal(loose.knownExists('D:/pf/m.pdf', t0 + 5000), false, '变异体：失败被记成「不在」');
});

test('缓存过期后重挂载：上一次的结论先画出来，不先空一帧；重查照常再问', async (t) => {
  watchErrors(t);
  const stale = Date.now() - 61000;
  const WIN = { from: T0, to: T0 + 9000 };
  refs.rememberExists('D:/proj/app/out/keep.docx', true, stale, T0 + 4500, WIN);
  refs.rememberExists('D:/proj/app/out/lost.pdf', false, stale, null, WIN);
  _UI.set({ hdrCwd: 'D:/proj/app' });
  const text = '见 [K](out/keep.docx) 与 out/lost.pdf';
  const cs = refs.buildCards({ text, cwd: 'D:/proj/app', changed: [] });
  assert.equal(cs.length, 2);
  // 结论过了 60 秒：settledKnown 当没查过；settledCached 照给上一次那一份
  assert.equal(refs.settledKnown(cs, Date.now()), null);
  assert.deepEqual(refs.settledCached(cs).map((c) => c.path), ['D:/proj/app/out/keep.docx']);
  // 组件初值走它：重挂载的首帧就有卡片。旧初值是 settledKnown(cards) || []——上面那条说明它这时是空的
  const html = turnHtml(world([head('success'), said(text)]));
  assert.ok(html.includes('data-fl-acard="' + encodeURIComponent('D:/proj/app/out/keep.docx') + '"'), '过期缓存先画：' + html.slice(0, 200));
  assert.equal(html.includes('data-fl-acard="' + encodeURIComponent('D:/proj/app/out/lost.pdf') + '"'), false, '上一次的结论是不在：不画');
  // 有任何一组没查过就不给半份结论（与 settledKnown 同口径：等查完一并画）；没有卡片时是空数组
  const half = refs.buildCards({ text: 'out/keep.docx 与 out/newer.pdf', cwd: 'D:/proj/app', changed: [] });
  assert.equal(refs.settledCached(half), null);
  assert.deepEqual(refs.settledCached([]), []);
  // 过期的结论重查时照常再问一遍
  const asked = [];
  await refs.resolveVisibleCards(cs, async (p) => { asked.push(p); return true; }, Date.now());
  assert.deepEqual(asked.slice().sort(), ['D:/proj/app/out/keep.docx', 'D:/proj/app/out/lost.pdf']);
  // 变异对照：settledCached 不看缓存 → 没有旧结论可画
  const noStale = await mutantOf('harness/flow/cardrefs.js', '  return settledBy(cards, recAny, turnGate(turn));', '  return null;');
  assert.equal(noStale.settledCached(cs), null, '变异体：重挂载首帧没有卡片');
});

test('初值兜底：结论与缓存都没查过（settledKnown 与 settledCached 都给 null）时首帧不崩，整树照常画', async (t) => {
  watchErrors(t);
  _UI.set({ hdrCwd: 'D:/proj/app' });
  refs.rememberExists('D:/proj/app/out/fresh.docx', true);
  refs.rememberExists('D:/proj/app/out/fresh.pdf', false);
  // 挑一组从未写入过缓存的路径：写过「过期」结论的组 settledCached 看得到（knownAny 不看时效），走不到 null 分支
  const fresh = '见 [N](out/never-seen-1.docx) 与 [M](out/never-seen-2.pdf)';
  const fcs = refs.buildCards({ text: fresh, cwd: 'D:/proj/app', changed: [] });
  assert.equal(fcs.length, 2);
  assert.equal(refs.knownExists(fcs[0].path, Date.now()), null, '从未查过');
  assert.equal(refs.settledKnown(fcs, Date.now()), null, '还没查过');
  assert.equal(refs.settledCached(fcs), null, '也没有旧结论');
  // 真组件：初值 null 原先直接 visible.length 抛 TypeError，把根渲染整棵树打掉（会话页白屏）
  const w = world([head('success'), said(fresh)]);
  const html = turnHtml(w);
  assert.ok(html.includes('class="fl-turn"'), '整回合照常画出来：' + html.slice(0, 160));
  assert.equal(html.includes('fl-acards'), false, '首帧不出卡（还没查过）');
  // 变异对照：两处兜底拿掉，同一份数据渲染就抛
  const src = srcOf('harness/flow/cards.js');
  assert.ok(src.includes('settledKnown(cards, void 0, turn) || settledCached(cards, turn) || []'), '初值里的兜底在');
  const bad = src.replace('settledKnown(cards, void 0, turn) || settledCached(cards, turn) || []',
    'settledKnown(cards, void 0, turn) || settledCached(cards, turn)')
    .replace('if (!visible || !visible.length) return null;', 'if (!visible.length) return null;');
  assert.notEqual(bad, src, '变异没有命中');
  const base = pathToFileURL(path.join(projectRoot, 'web', 'js', 'harness/flow/cards.js')).href;
  const deps = (s) => s.replace(/(\bfrom\s*|\bimport\s*\(?\s*)(['"])(\.{1,2}\/[^'"]+)\2/g,
    (_m, h, q, spec) => h + q + new URL(spec, base).href + q);
  const badMod = await import('data:text/javascript;base64,' + Buffer.from(deps(bad) + '\n// ' + Math.random(), 'utf8').toString('base64'));
  const { serverRenderer } = await import('./helpers/react-server.mjs');
  const render = await serverRenderer();
  const React = await import('react');
  const u = w.units()[0];
  assert.throws(() => render(React.createElement(rig.bits.FlowCtx.Provider, { value: w.ctx },
    React.createElement(badMod.PreviewCards, { unit: u }))), /Cannot read properties of null/,
  '变异体：还原成首帧直接抛的旧写法');
});

test('切段用的扩展名从类型表派生：每种类型紧贴连接词的复合 token 都切得开', async () => {
  const exts = refs.TYPES.flatMap((t) => t.exts);
  assert.ok(exts.length >= 13, '类型表读得到：' + exts.join(' '));
  assert.equal(new Set(exts).size, exts.length, '类型表里没有重复的扩展名');
  for (const e of exts) {
    // `broken/x.<ext>和out/a.<ext>`：两个紧贴着的路径各抽一条——切段边界认得这个扩展名
    const got = refs.extractReferences('broken/x' + e + '和out/a' + e, CWD).map((r) => r.path);
    assert.ok(got.includes('D:/proj/app/broken/x' + e), e + '：前一段 ' + got);
    assert.ok(got.includes('D:/proj/app/out/a' + e), e + '：后一段 ' + got);
  }
  // 变异对照：切段名单少一种类型（svg），svg 的复合 token 不切分，只剩整段一条
  const missSvg = await mutantOf('harness/flow/cardrefs.js',
    ".map((e) => escapeRe(e.slice(1))).join('|')",
    ".map((e) => escapeRe(e.slice(1))).filter((e) => e !== 'svg').join('|')");
  const one = missSvg.extractReferences('broken/x.svg和out/a.svg', CWD).map((r) => r.path);
  assert.equal(one.length, 1, '变异体：' + one);
});

test('引号里带全角标点：按标点切开各段都认，整段照旧留作候选；空夹层后全角逗号 / 顿号紧跟的路径不丢', async () => {
  const at = 7000000;
  const A = 'D:/proj/app/out/a.docx';
  const B = 'D:/proj/app/out/b.docx';
  const BAD = 'D:/proj/app/broken/x.docx';
  const GOOD = 'D:/proj/app/good/a.docx';
  // mod 给变异体；盘上有哪些文件由 disk 说（不在盘上的候选不出卡）
  const vis = (mod, text, disk, changed = []) => {
    const cs = mod.buildCards({ text, cwd: CWD, changed });
    for (const c of cs) for (const x of (c.candidates || [c])) mod.rememberExists(x.path, disk.includes(x.path), at);
    return mod.visibleKnown(cs, at).map((c) => c.path).sort();
  };
  const pick = (text, disk, changed) => vis(refs, text, disk, changed);
  const wrap = (q, s) => (q === '“”' ? '“' + s + '”' : q + s + q);
  // 两条路径挤在同一对引号里、中间只隔一个全角标点：两份都出（原先整段当成一条带标点的假路径，两份全丢）
  for (const q of ['"', '“”', '`']) {
    for (const sep of ['，', '、', '；', '。']) {
      const s = wrap(q, 'out/a.docx' + sep + 'out/b.docx');
      assert.deepEqual(pick(s, [A, B]), [A, B], '两条路径只隔一个标点：' + s);
      assert.deepEqual(pick(s, [A]), [A], '只有 a 在盘上：' + s);
      assert.deepEqual(pick(s, [B]), [B], '只有 b 在盘上：' + s);
    }
    // 路径后面紧跟全角标点再接说明（带空格的句子、不带空格的、整段括起来的）
    assert.deepEqual(pick(wrap(q, '见 out/a.docx，请查收'), [A]), [A], '路径后面是逗号加说明：' + q);
    assert.deepEqual(pick(wrap(q, '详见 out/a.docx（共3页）'), [A]), [A], '路径后面是全角括号注记：' + q);
    assert.deepEqual(pick(wrap(q, 'out/a.docx，请查收'), [A]), [A], '路径与说明之间没有空格：' + q);
    assert.deepEqual(pick(wrap(q, '（out/a.docx）'), [A]), [A], '整段括起来：' + q);
    assert.deepEqual(pick(wrap(q, '见 out/a.docx，out/b.docx 完了'), [A, B]), [A, B], '句子里两条：' + q);
  }
  // 空夹层（相邻两个引号之间什么都没有）后面跟全角逗号 / 顿号再接路径：让位照旧成立，后写的那份不再跟着丢
  for (const s of ['"broken/x.docx ""，out/a.docx"', '"broken/x.docx ""、out/a.docx"', '"broken/x.docx """，out/a.docx"',
    '"broken/x.docx "" ""，out/a.docx"', '"broken/x.docx "" and ，out/a.docx"', '"broken/x.docx "" and 、"out/a.docx"']) {
    assert.deepEqual(pick(s, [BAD, A]), [A], '空夹层 + 全角标点：' + s);
    assert.deepEqual(pick(s, [BAD]), [], '旧路径不泄漏：' + s);
  }
  // 前后各一条、中间空夹层加全角标点：与中文连接词同判，只出后写的那份
  for (const s of ['"out/a.docx ""，out/b.docx"', '"out/a.docx ""、out/b.docx"']) {
    assert.deepEqual(pick(s, [A, B]), [B], '空夹层让位：' + s);
    assert.deepEqual(pick(s, [A]), [], '前写的那份不认：' + s);
  }
  // 错配外层的判据跟着切：外层自己的部分是「旧路径 + 全角标点 + 说明」时同样让位（标点后面的字也算「后面还有别的字」），
  // 与空格写法同判
  for (const s of ['“broken/x.docx，请看 “good/a.docx” 都已生成”', '“broken/x.docx，请看 “good/a.docx””']) {
    assert.deepEqual(pick(s, [BAD, GOOD]), [GOOD], s);
  }
  assert.deepEqual(pick('“broken/x.docx 请看 “good/a.docx””', [BAD, GOOD]), [GOOD], '空格写法');
  // 同一个判据的守句：外层以路径开头、后面还有字的一律不认外层——哪怕它是句正经话，也与空格写法同判
  assert.deepEqual(pick('“out/a.docx，另见 “out/b.docx””', [A, B]), [B]);
  assert.deepEqual(pick('“out/a.docx 另见 “out/b.docx””', [A, B]), [B], '空格写法');
  // 对照：只按标点切、不按汉字切——路径后面紧跟说明文字、中间没有标点的，引号里引号外都不认
  for (const q of ['"', '“”', '`']) {
    assert.deepEqual(pick(wrap(q, '见out/a.docx请查收'), [A]), [], '路径与汉字连写：' + q);
    assert.deepEqual(pick(wrap(q, '见 out/a.docx请查收'), [A]), [], '路径后面紧跟汉字：' + q);
  }
  assert.deepEqual(pick('见out/a.docx请查收', [A]), [], '裸文本：路径与汉字连写');
  assert.deepEqual(pick('见 out/a.docx请查收', [A]), [], '裸文本：路径后面紧跟汉字');
  // 对照：连接词连写不因为按标点切而放宽——引号里照旧只认整段；裸文本按扩展名切段，两份都出
  assert.deepEqual(pick('`out/a.docx和out/b.docx`', [A, B]), [], '引号里：连写只认整段');
  assert.deepEqual(pick('out/a.docx和out/b.docx', [A, B]), [A, B], '裸文本：按扩展名切段');
  // 对照：文件名里带全角括号的照旧按整段认（各段拼不出这条路径）；盘上只有拼出来的碎片段时不出卡
  const paren = 'D:/proj/app/报告（终稿）.docx';
  assert.deepEqual(pick('`报告（终稿）.docx`', [paren]), [paren]);
  assert.deepEqual(pick('`报告（终稿）.docx`', ['D:/proj/app/终稿.docx']), []);
  const spaced = 'D:/proj/app/out/my file（终稿）.docx';
  assert.deepEqual(pick('"out/my file（终稿）.docx"', [spaced]), [spaced]);
  // 正文引用不论类型都出（不再有 md 门控）；变更集里正文没提到的也直接成卡
  assert.deepEqual(pick('"out/a.md，out/b.md"', ['D:/proj/app/out/a.md'], ['D:\\proj\\app\\out\\a.md']), ['D:/proj/app/out/a.md']);
  assert.deepEqual(pick('"out/a.md，out/b.md"', ['D:/proj/app/out/a.md']), ['D:/proj/app/out/a.md'], '正文引用的 md 照出，不再看写类工具');
  assert.deepEqual(pick('正文没提', ['D:/proj/app/out/a.md'], ['D:/proj/app/out/a.md']), ['D:/proj/app/out/a.md'], '正文没提到、但本回合改过的文件直接成卡');
  // 名单与裸路径规则对得上：名单里每个标点，裸文本与引号里都按它切开（名单在 cardrefs.js 顶部，写法变了要同步这里）
  const fw = /^const FW_PUNCT = '([^']+)';$/m.exec(srcOf('harness/flow/cardrefs.js'));
  assert.ok(fw, 'cardrefs.js 里找不到全角标点名单');
  assert.ok(fw[1].length >= 10, '名单读得到：' + fw[1]);
  for (const ch of fw[1]) {
    assert.deepEqual(pick('前' + ch + 'out/a.docx' + ch + '后', [A]), [A], '裸文本按「' + ch + '」切开');
    assert.deepEqual(pick('"out/a.docx' + ch + 'out/b.docx"', [A, B]), [A, B], '引号里按「' + ch + '」切开');
  }
  // 变异对照：不按全角标点切（整段只认一条）——两条路径挤在一对引号里两份全丢、空夹层后的后写引用也丢；
  // 不带全角标点的句子与带全角括号的文件名本来就不靠切段，变异体上照旧
  const whole = await mutantOf('harness/flow/cardrefs.js',
    "  if (pieces.length === 1 && pieces[0].text === s) return pathsOfSpan(s, lead);", "  return pathsOfSpan(s, lead);");
  assert.deepEqual(vis(whole, '"out/a.docx，out/b.docx"', [A, B]), [], '变异体：两份全丢');
  assert.deepEqual(vis(whole, '"broken/x.docx ""，out/a.docx"', [BAD, A]), [], '变异体：空夹层后的后写引用也丢');
  assert.deepEqual(vis(whole, '"out/a.docx，请查收"', [A]), [], '变异体：路径后面紧跟全角逗号的不出');
  assert.deepEqual(vis(whole, '"out/a.docx 和 out/b.docx"', [A, B]), [A, B], '变异体：不带全角标点的句子照旧');
  assert.deepEqual(vis(whole, '`报告（终稿）.docx`', [paren]), [paren], '变异体：带全角括号的文件名照旧');
  // 变异对照：错配外层的判据不跟着切（开头那个词整词判型）——带全角逗号的旧路径从外层漏出来
  const flat = await mutantOf('harness/flow/cardrefs.js', "  const cut = m[1].search(FW_RUN);", "  const cut = -1;");
  for (const s of ['“broken/x.docx，请看 “good/a.docx” 都已生成”', '“broken/x.docx，请看 “good/a.docx””']) {
    assert.deepEqual(vis(flat, s, [BAD, GOOD]), [BAD, GOOD], '变异体：旧路径漏出来了 ' + s);
  }
  assert.deepEqual(vis(flat, '“broken/x.docx 请看 “good/a.docx””', [BAD, GOOD]), [GOOD], '变异体：空格写法本来就让位');
});

// ---- 模型：哪个回合的哪一条正文档主出卡 ----

test('每个回合的最后一条正文行标 cards：终态（完成 / 被停）才有，在跑与出错没有', async () => {
  const done = model.buildUnits([head('success'), said('一段 [a](x.docx)'), tool('Write', 'success', { file_path: 'm.md' }), said('结尾 `m.md`')], {}, T0 + 20000)[0];
  const texts = done.items.filter((it) => it.type === 'text');
  assert.equal(texts[0].cards, undefined, '中间那条正文不出卡');
  assert.equal(texts[1].cards, true, '最后一条正文行下出卡（就是结论）');
  const stopped = model.buildUnits([
    head('cancelled'), said('先看 `a.docx`'),
    R('t', 'marker', { mkind: 'interrupted', text: '' }),
  ], {}, T0 + 20000)[0];
  assert.equal(stopped.items.filter((it) => it.type === 'text')[0].cards, true, '被停的回合也出卡（ZCode: interrupted）');
  const running = model.buildUnits([head('running'), said('正在做 `a.docx`')], { busy: true, curTurn: 't' }, T0 + 20000)[0];
  assert.equal(running.items.filter((it) => it.type === 'text')[0].cards, undefined, '在跑的回合不出卡');
  const failed = model.buildUnits([head('error'), said('出错了 `a.docx`')], {}, T0 + 20000)[0];
  assert.equal(failed.items.filter((it) => it.type === 'text')[0].cards, undefined, '出错的回合不出卡');
  // 每个回合都有它自己的最后一条正文行（不是全局最后一个回合）
  const two = model.buildUnits([
    head('success'), said('回合一的 `one.docx`'),
    R('t2', 'turn_header', { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 9000 }),
    said('回合二的 `two.docx`'),
  ].map((r, i) => Object.assign(r, { turnId: i < 2 ? 't' : 't2' })), {}, T0 + 20000);
  assert.deepEqual(two.map((u) => u.items.filter((it) => it.type === 'text')[0].cards), [true, true]);
  // 变异对照：在跑的回合也被标上
  const bad = await mutantOf('harness/flow/model.js', "if (last >= 0 && !unit.running && unit.state !== 'error') items[last].cards = true;",
    'if (last >= 0) items[last].cards = true;');
  const rb = bad.buildUnits([head('running'), said('正在做 `a.docx`')], { busy: true, curTurn: 't' }, T0 + 20000)[0];
  assert.equal(rb.items.filter((it) => it.type === 'text')[0].cards, true, '变异体：在跑的回合也出了卡');
});

test('一条正文都没有的回合（只写文件、一句话没说）：到了终态（做完 / 被停）而且本回合改过文件时，回合自己带卡片挂点；在跑的、出错的、没改过文件的不带；有正文的回合卡片仍只挂在最后一条正文行下', async () => {
  const headWith = (state, changedFiles) => R('t', 'turn_header', Object.assign(
    { state, origin: 'userInput', startedAt: T0, endedAt: T0 + 9000, activeMs: 9000 }, changedFiles ? { changedFiles } : {}));
  const ask = () => R('t', 'user_input', { text: '把方案写成文档' });
  const DECK = 'D:/proj/app/out/deck.docx';
  const unit = (rows, state) => model.buildUnits(rows, state || {}, T0 + 20000)[0];
  const done = unit([headWith('success', [DECK]), ask(), tool('Read', 'success', { file_path: 'a.py' })]);
  assert.deepEqual([done.cards, done.hasText, done.items.some((it) => it.type === 'text'), done.items.some((it) => it.cards)],
    [true, false, false, false], '做完了、回合头记着变更集：回合带挂点；没有正文行，条目上没有一处带 cards');
  // 被叫停的同样出卡（与正文行下的卡片同一个口径）；被停的写调用自己不算证据，证据是回合头的变更集
  const stopped = unit([headWith('cancelled', [DECK]), ask(), tool('Write', 'cancelled', { file_path: 'out/x.md' }),
    R('t', 'marker', { mkind: 'interrupted', text: '' })]);
  assert.deepEqual([stopped.stopped, stopped.cards], [true, true]);
  assert.equal(unit([headWith('running', [DECK]), ask(), tool('Write', 'success', { file_path: 'out/x.md' })], { busy: true, curTurn: 't' }).cards,
    false, '在跑的回合不带');
  assert.equal(unit([headWith('error', [DECK]), ask()]).cards, false, '出错的回合不带');
  // 没有本回合改过的证据：只读文件、只跑命令、变更集是空的或只有空白
  assert.equal(unit([headWith('success'), ask(), tool('Read', 'success', { file_path: 'a.py' })]).cards, false, '只读文件');
  assert.equal(unit([headWith('success', []), ask(), tool('Bash', 'success', { command: 'ls' })]).cards, false, '变更集是空数组');
  assert.equal(unit([headWith('success', ['', '   ', 42]), ask()]).cards, false, '变更集里只有空白与不是字符串的');
  // 回合头没带变更集（后端没认出写类结果时就会这样）：行里写成功的写文件类工具行也是证据——两路认一路就够
  assert.equal(unit([headWith('success'), ask(), tool('Write', 'success', { file_path: 'out/x.md' })]).cards, true, '写类工具行证成');
  assert.equal(unit([headWith('success'), ask(), tool('Write', 'error', { file_path: 'out/x.md' }),
    tool('Edit', 'cancelled', { file_path: 'out/y.md' }), tool('Read', 'success', { file_path: 'out/z.md' })]).cards, false,
    '写调用没成功的、读文件的不算证据');
  // 有正文的回合行为不变：回合自己不带挂点（不会多出一处），卡片仍只挂在最后一条正文行下
  const spoken = unit([headWith('success', [DECK]), ask(), said('做好了'), tool('Write', 'success', { file_path: 'out/x.md' }), said('收尾')]);
  assert.equal(spoken.cards, false, '有正文行：回合自己不带挂点');
  assert.deepEqual(spoken.items.filter((it) => it.type === 'text').map((it) => it.cards), [undefined, true]);
  // 视图记忆：在跑时装配的那一份没有挂点，回合结束那一拍（回合头换了状态）重新装配才置上；之后定格的回合复用
  // 同一份单元，挂点跟着留
  const memo = model.newMemo();
  const q = ask(), w = tool('Write', 'success', { file_path: 'out/x.md' });
  assert.equal(model.buildUnits([headWith('running', [DECK]), q, w], { busy: true, curTurn: 't' }, T0 + 5000, memo)[0].cards, false);
  const hDone = headWith('success', [DECK]);
  const fin = model.buildUnits([hDone, q, w], {}, T0 + 20000, memo)[0];
  assert.equal(fin.cards, true, '回合结束那一拍置上');
  const again = model.buildUnits([hDone, q, w], {}, T0 + 30000, memo)[0];
  assert.equal(again, fin, '定格的回合复用上一次装配好的那一份');
  assert.equal(again.cards, true);
  // 对照（变异）四处：不看有没有正文（有正文的回合也带挂点，卡片画两处）、不看终态（出错的也带）、不看有没有
  // 改过文件（只读文件的回合也带）、只认变更集（没带变更集的回合带不上）
  const set = "  unit.cards = last < 0 && !unit.running && unit.state !== 'error' && changedInTurn(unit);";
  assert.ok(srcOf('harness/flow/model.js').includes(set), '对照的基准串过时了');
  const both = await mutantOf('harness/flow/model.js', set, "  unit.cards = !unit.running && unit.state !== 'error' && changedInTurn(unit);");
  assert.equal(both.buildUnits([headWith('success', [DECK]), ask(), said('做好了')], {}, T0 + 20000)[0].cards, true, '变异体：有正文的回合也带挂点');
  const anytime = await mutantOf('harness/flow/model.js', set, "  unit.cards = last < 0 && changedInTurn(unit);");
  assert.equal(anytime.buildUnits([headWith('error', [DECK]), ask()], {}, T0 + 20000)[0].cards, true, '变异体：出错的回合也带挂点');
  const noProof = await mutantOf('harness/flow/model.js', set, "  unit.cards = last < 0 && !unit.running && unit.state !== 'error';");
  assert.equal(noProof.buildUnits([headWith('success'), ask(), tool('Read', 'success', { file_path: 'a.py' })], {}, T0 + 20000)[0].cards, true,
    '变异体：没改过文件也带挂点');
  const headOnly = await mutantOf('harness/flow/model.js', '  return unit.rows.some(wroteRow);', '  return false;');
  assert.equal(headOnly.buildUnits([headWith('success'), ask(), tool('Write', 'success', { file_path: 'out/x.md' })], {}, T0 + 20000)[0].cards,
    false, '变异体：只认变更集，写类工具行证成的不算');
});

test('只写文件、一句话没说的回合：卡片画在回合末尾（回合的 section 里面、条目之后），出什么卡与正文行下同一套；没改过文件、在跑、出错的回合不画，文件不在盘上不留空壳；有正文的回合卡片只出现在最后一条正文行下，不多出一处', async (t) => {
  watchErrors(t);
  _UI.set({ hdrCwd: 'D:/proj/app' });
  const WIN = { from: T0, to: T0 + 9000 };
  const DECK = 'D:/proj/app/out/deck.docx';
  const PLAN = 'D:/proj/app/out/plan.md';
  const OLD = 'D:/proj/app/out/old.pdf';
  const cardOf = (p) => 'data-fl-acard="' + encodeURIComponent(p) + '"';
  const headWith = (state, changedFiles) => R('t', 'turn_header', Object.assign(
    { state, origin: 'userInput', startedAt: T0, endedAt: T0 + 9000, activeMs: 9000 }, changedFiles ? { changedFiles } : {}));
  const ask = () => R('t', 'user_input', { text: '把方案写成文档' });
  const count = (html) => (html.match(/class="fl-acards"/g) || []).length;
  // 三份都在盘上；old.pdf 改于这一回合之前很久（mtime 不在回合窗里）
  refs.rememberExists(DECK, true, undefined, T0 + 4500, WIN);
  refs.rememberExists(PLAN, true, undefined, T0 + 4500, WIN);
  refs.rememberExists(OLD, true, Date.now(), T0 + 900000, WIN);
  const silent = world([headWith('success', [DECK]), ask(), tool('Write', 'success', { file_path: 'out/plan.md' })]);
  const html = turnHtml(silent);
  assert.ok(html.includes(cardOf(DECK)), '变更集里的文件出卡：' + html.slice(0, 300));
  assert.ok(html.includes(cardOf(PLAN)), '写类工具行证成的文件也出卡');
  assert.equal(html.includes(cardOf(OLD)), false, '本回合没改过的旧文件不出');
  assert.equal(count(html), 1, '一个挂载点');
  // 位置：在回合的 section 里面（虚拟列表量的就是这个 section 的高度）、回合的最后一个子元素
  const at = html.indexOf('class="fl-acards"');
  assert.ok(at > html.indexOf('<section class="fl-turn"') && at < html.lastIndexOf('</section>'), '卡片在回合的 section 里');
  assert.equal(html.slice(at).indexOf('class="fl-'), 0, '卡片之后到回合结束没有别的条目');
  assert.ok(html.slice(at).includes('</button></div></section>'), html.slice(-80));
  // 被叫停的也出卡：过程收成「已工作」一行头，卡片跟在头后面——与做完的回合里结论跟在头后面是同一个位置
  const stopped = turnHtml(world([headWith('cancelled', [DECK]), ask(), tool('Read', 'success', { file_path: 'a.py' }),
    R('t', 'marker', { mkind: 'interrupted', text: '' })]));
  assert.ok(stopped.includes(cardOf(DECK)), '被叫停的无正文回合也出卡：' + stopped.slice(0, 300));
  assert.ok(stopped.indexOf('class="fl-acards"') > stopped.indexOf('class="fl-seghead fl-histhead"'), '卡片在「已工作」头之后');
  // 不画的几类
  const quiet = turnHtml(world([headWith('success'), ask(), tool('Read', 'success', { file_path: 'a.py' })]));
  assert.ok(quiet.includes('<section class="fl-turn"'), '回合照常画出来');
  assert.equal(quiet.includes('fl-acards'), false, '只读文件的回合：本回合没改过文件，不画');
  assert.equal(turnHtml(world([headWith('running', [DECK]), ask(), tool('Write', 'success', { file_path: 'out/plan.md' })],
    { busy: true, curTurn: 't' })).includes('fl-acards'), false, '在跑的回合不画');
  assert.equal(turnHtml(world([headWith('error', [DECK]), ask()])).includes('fl-acards'), false, '出错的回合不画');
  refs.rememberExists(DECK, false, Date.now(), null, WIN);
  refs.rememberExists(PLAN, false, Date.now(), null, WIN);
  const empty = turnHtml(silent);
  assert.equal(empty.includes('fl-acard'), false, '缓存说文件都不在：什么都不画，回合里不留空壳');
  assert.ok(empty.includes('<section class="fl-turn"'), '回合照常画出来');
  // 有正文的回合：卡片只有最后一条正文行下那一处，在正文之后、操作栏之前（正文行的内部）
  refs.rememberExists(DECK, true, undefined, T0 + 4500, WIN);
  const spokenW = world([headWith('success', [DECK]), ask(), said('做好了')]);
  const spoken = turnHtml(spokenW);
  const atCards = spoken.indexOf('class="fl-acards"');
  const atActs = spoken.indexOf('class="fl-acts"', atCards);      // 卡片之后的那一个操作栏是结论的（气泡的操作栏在正文之前）
  assert.deepEqual([count(spoken), atCards > spoken.indexOf('class="fl-md"'), atActs > atCards],
    [1, true, true], '只有正文行下那一处：正文之后、结论的操作栏之前');
  // 对照（变异）：回合尾的挂点拿掉——没有正文行的回合卡片不出来了；正文行下那一处照旧
  const mount = '    unit.cards ? /* @__PURE__ */ jsx(PreviewCards, { unit }) : null,\n';
  const noMount = await mutantOf('harness/flow/turn.js', mount, '');
  assert.equal(rig.draw(silent.ctx, noMount.Turn, { unit: silent.units()[0] }).includes('fl-acards'), false, '变异体：没有正文行的回合挂不上卡片');
  assert.ok(rig.draw(spokenW.ctx, noMount.Turn, { unit: spokenW.units()[0] }).includes(cardOf(DECK)), '对照：正文行下那一处不归这个挂点管');
});

test('首屏从一个回合中间截断：开头那个回合由视图自动补齐，补齐之后 md 卡自己出来（不用翻页）；补齐之前那一帧没有', async (t) => {
  watchErrors(t);
  _UI.set({ hdrCwd: 'D:/proj/app' });
  const WIN = { from: T0, to: T0 + 9000 };
  refs.rememberExists('D:/proj/app/out/plan.md', true, undefined, T0 + 4500, WIN);
  refs.rememberExists('D:/proj/app/out/deck.docx', true, undefined, T0 + 4500, WIN);
  const { convModel } = await web('harness/flow/convmodel.js');
  const tick = () => new Promise((r) => setTimeout(r, 0));
  // 这一回合：回合头（记着变更集）、写 md 的工具行、结论。首屏只有尾部一窗，窗里只剩结论那一行——回合头与写类工具行在更早的一页
  const conclusion = said('做好了 [Deck](out/deck.docx)，说明见 `out/plan.md`');
  const earlier = [
    R('t', 'turn_header', { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 9000, activeMs: 9000,
      changedFiles: ['D:/proj/app/out/deck.docx'] }),
    tool('Write', 'success', { file_path: 'out/plan.md' }),
  ];
  const plan = 'data-fl-acard="' + encodeURIComponent('D:/proj/app/out/plan.md') + '"';
  const deck = 'data-fl-acard="' + encodeURIComponent('D:/proj/app/out/deck.docx') + '"';
  /** 一个会话视图：投影只有 window 这几行、前面还有页。往前取页由取页桩接住：服务端给回更早的行、接到投影最前面
   *  （真仓库 V4Store.loadOlder 做的就是这件事）。borrow 借的是夹具的视图记忆、实况源与滚动容器；conv 是展示模型仓库。 */
  const open = (conv) => {
    const borrow = world([]);
    const listeners = [];
    const store = {
      snap: { rows: [conclusion], state: {}, seq: 0, epoch: 'e1' }, sid: borrow.sid,
      subscribe(fn) { listeners.push(fn); return () => {}; },
      push(ev) { for (const fn of listeners.slice()) fn(ev); },
    };
    const model = conv(store, { quiet: true, now: () => 1790003600000 });
    const asks = [];
    store.loadOlder = async (until, page) => {
      asks.push([until, page]);
      await null;
      store.snap.rows = earlier.concat(store.snap.rows);
      store.snap.older = false;
      store.push({ kind: 'older', snap: store.snap });
      return true;
    };
    store.snap.older = true;
    store.push({ kind: 'snapshot', snap: store.snap });
    return { asks, ctx: Object.assign({}, borrow.ctx, { model }), units: () => model.get().units };
  };
  // 快照落下之后视图自己往前取了一页（大页），没有人滚到顶；补齐之后 md 卡自己出来
  const w = open(convModel);
  await tick(); await tick();
  assert.deepEqual(w.asks, [[0, 200]], '视图自己取了一页');
  const html = turnHtml(w);
  assert.ok(html.includes(deck), html.slice(0, 200));
  assert.ok(html.includes(plan), '回合补齐之后两张卡都自己出来（deck 来自回合头变更集、plan 来自写类工具行）：' + html.slice(0, 200));
  // 补齐落地之前的那一帧：回合头与写类工具行都还不在手里（门控缺变更集与时间窗），两张卡都不出，补齐全之后自己出来
  const w0 = open(convModel);
  const first = turnHtml(w0);
  assert.ok(!first.includes(deck) && !first.includes(plan), first.slice(0, 200));
  await tick(); await tick();
  assert.ok(turnHtml(w0).includes(plan) && turnHtml(w0).includes(deck), '等补齐落地它就出来了');
  // 变异对照：视图不补开头被截断的回合（去掉那一行取页）——一次都不取，卡也不出来。
  // 变异串带上前一行定位：源里「一个单元都没有」那条补页分支也有同一句话，光按这一句去换会砍到它
  const lazy = await mutantOf('harness/flow/convmodel.js',
    'filledAt = out.firstRowId; return; }\n    loadOlder(0, FILL_PAGE_ROWS);', 'filledAt = out.firstRowId; return; }');
  const wl = open(lazy.convModel);
  await tick(); await tick();
  assert.deepEqual(wl.asks, [], '变异体：没有取页');
  const late = turnHtml(wl);
  assert.ok(!late.includes(deck) && !late.includes(plan), '变异体：卡不出来');
});

// ---- 组件：画出来的结构 ----

test('正文行下画出附件卡片：文件名、类型文案、「打开」按钮；文件不在盘上的不画；门控：本回合改过才出；整卡点开走 openDoc', async (t) => {
  watchErrors(t);
  _UI.set({ hdrCwd: 'D:/proj/app' });
  // 两张卡都记着在盘上并带 mtime（在回合窗内）；plan.md 由写类工具行证成本回合改过
  const WIN = { from: T0, to: T0 + 9000 };
  refs.rememberExists('D:/proj/app/out/deck.docx', true, undefined, T0 + 4500, WIN);
  refs.rememberExists('D:/proj/app/out/gone.pdf', false, undefined, null, WIN);
  refs.rememberExists('D:/proj/app/out/plan.md', true, undefined, T0 + 4500, WIN);
  const rows = [head('success'), said('做好了 [Deck](out/deck.docx) 与 out/gone.pdf，另见 `out/plan.md`'), tool('Write', 'success', { file_path: 'out/plan.md' })];
  const w = world(rows);
  const html = turnHtml(w);
  assert.ok(html.includes('class="fl-acards"'), html.slice(0, 200));
  const cards = [...html.matchAll(/<button[^>]*class="fl-acard"[^>]*>([\s\S]*?)<\/button>/g)].map((m) => m[0]);
  assert.equal(cards.length, 2, '两张开着：plan.md 与 deck.docx（gone.pdf 不在盘上没画）');
  assert.ok(cards[0].includes('plan.md</span>') && cards[0].includes('文档 · MD') && cards[0].includes('打开'), cards[0]);
  assert.ok(cards[1].includes('deck.docx</span>') && cards[1].includes('文档 · DOCX'), cards[1]);
  assert.ok(cards[1].includes('data-fl-acard="' + encodeURIComponent('D:/proj/app/out/deck.docx') + '"'));
  assert.ok(cards[1].includes('title="D:/proj/app/out/deck.docx"'));
  // 门控：deck.docx 在盘上但 mtime 不在回合窗内、也不在写类工具行与变更集里 → 这一回合不出
  refs.rememberExists('D:/proj/app/out/deck.docx', true, Date.now(), T0 + 900000, WIN);
  const gated = turnHtml(w);
  assert.ok(!gated.includes('data-fl-acard="' + encodeURIComponent('D:/proj/app/out/deck.docx') + '"'), '不在本回合改过的文件不出卡');
  assert.ok(gated.includes('data-fl-acard="' + encodeURIComponent('D:/proj/app/out/plan.md') + '"'), '写类工具行证成的照出');
  // 变更集里的（正文没提到、时间窗也过期）照出：回合头 changedFiles
  const recRows = [
    R('t', 'turn_header', { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 9000, activeMs: 9000,
      changedFiles: ['D:/proj/app/out/deck.docx'] }),
    said('做好了'),
  ];
  const hr = turnHtml(world(recRows));
  assert.ok(hr.includes('data-fl-acard="' + encodeURIComponent('D:/proj/app/out/deck.docx') + '"'), '变更集里的文件正文没提也出卡：' + hr.slice(0, 300));
  // 没有卡片的两类：缓存说文件都不存在 / 正文没有引用
  refs.rememberExists('D:/proj/app/out/deck.docx', false, Date.now(), null, WIN);
  refs.rememberExists('D:/proj/app/out/plan.md', false, Date.now(), null, WIN);
  assert.equal(turnHtml(w).includes('fl-acards'), false, '缓存说不存在的都不画');
  const plain = world([head('success'), said('就是聊聊天')]);
  assert.equal(turnHtml(plain).includes('fl-acards'), false, '正文没有文件引用不出卡');
  // 对照（变异）：把 gone.pdf 记成存在（mtime 落在回合窗内），只剩它一张被画出来——上面「不画不存在的」靠的是缓存结论
  refs.rememberExists('D:/proj/app/out/gone.pdf', true, Date.now(), T0 + 4500, WIN);
  assert.equal([...turnHtml(w).matchAll(/class="fl-acard"/g)].length, 1, '只画缓存说存在的 gone.pdf（对照，不是产品状态）');
  assert.ok(turnHtml(w).includes('gone.pdf'), '对照：画出来的就是 gone.pdf');
  refs.rememberExists('D:/proj/app/out/gone.pdf', false, Date.now(), null, WIN);
  // 正文引用的旧文件（本回合没改过）在组件门控下不出卡：门控对全部正文引用生效
  _UI.set({ hdrCwd: 'D:/proj/app' });
  refs.rememberExists('D:/proj/app/out/old.pdf', true, Date.now(), T0 + 900000, WIN);
  const oldOnly = world([head('success'), said('参考 [旧稿](out/old.pdf)')]);
  assert.equal(turnHtml(oldOnly).includes('fl-acards'), false, '本回合没改过的旧文件不出卡');
  // 组件盯的是 hdrCwd：切到另一个会话目录，相对路径跟着换
  _UI.set({ hdrCwd: 'D:/other/dir' });
  refs.rememberExists('D:/other/dir/out/deck.docx', true, undefined, T0 + 4500, WIN);
  const html2 = turnHtml(world([head('success'), said('见 [Deck](out/deck.docx)')]));
  assert.ok(html2.includes('data-fl-acard="' + encodeURIComponent('D:/other/dir/out/deck.docx') + '"'), '卡片路径按当前会话目录解析');
  _UI.set({ hdrCwd: 'D:/proj/app' });
  // openCard 行为：有 openDoc 就交路径；没有入口时不炸、抛错时记日志
  const cardsMod = await web('harness/flow/cards.js');
  const got = [];
  cardsMod.openCard({ openDoc: (p) => got.push(p) }, 'D:/a/b.docx');
  assert.deepEqual(got, ['D:/a/b.docx']);
  const errs = [];
  const realErr = console.error;
  console.error = (...a) => errs.push(a.join(' '));
  try {
    cardsMod.openCard({}, 'D:/a/b.docx');
    cardsMod.openCard({ openDoc: () => { throw new Error('boom'); } }, 'D:/a/b.docx');
  } finally { console.error = realErr; }
  assert.equal(errs.length, 1, '只有抛错的那一次记日志；没有入口时静默跳过');
  // openDoc 接线走真函数：从 v4main.js 切出 hooks 的 openDoc 方法体，配 DocView 桩求值——路径与 by 交到
  // openInHarness；打不开时（rejected Promise / 同步抛 / 缺 openInHarness）记日志并在界面上提示，不炸；打得开不提示
  const v4 = srcOf('harness/v4main.js');
  const openDocOf = (text) => {
    const m = /openDoc: (function \(path\) \{[\s\S]*?\n    \})/.exec(text);
    assert.ok(m, 'v4main.js 里找不到 openDoc 方法');
    return new Function('DocView', 'showBanner', 'return (' + m[1] + ');');
  };
  const makeOpenDoc = openDocOf(v4);
  const banners = [];
  const mk = (doc) => makeOpenDoc(doc, (...a) => banners.push(a));
  const opened = [];
  const docStub = { openInHarness: (p, o) => { opened.push([p, o]); return Promise.reject(new Error('激活失败')); } };
  const errs2 = [];
  console.error = (...a) => errs2.push(a.join(' '));
  try {
    const fn = mk(docStub);
    fn('D:/a/b.docx');
    await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(opened, [['D:/a/b.docx', { by: 'user' }]]);
    assert.equal(errs2.length, 1, 'rejected Promise 被接住并记日志');
    assert.deepEqual(banners, [['打开失败：激活失败', 3600, true]], '打不开要在界面上说一声');
    const fn2 = mk({});
    fn2('D:/a/b.docx');
    assert.equal(errs2.length, 2, '缺 openInHarness 时记日志、不抛');
    assert.deepEqual(banners[1], ['文档预览模块未加载，打不开附件', 3000, true]);
    const fn3 = mk({ openInHarness: () => { throw new Error('同步炸'); } });
    fn3('D:/a/b.docx');
    assert.deepEqual(banners[2], ['打开失败：同步炸', 3600, true], '同步抛也一样提示');
    const fn4 = mk({ openInHarness: () => Promise.resolve({}) });
    fn4('D:/a/b.docx');
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(banners.length, 3, '打得开不出提示');
    // 对照（变异）：把提示调用去掉，上面「打不开要提示」的断言就没有东西可验
    const quiet = openDocOf(v4.replace(/showBanner\(/g, 'void('));
    assert.notEqual(v4.replace(/showBanner\(/g, 'void('), v4, '变异没有命中');
    const quietBanners = [];
    quiet(docStub, (...a) => quietBanners.push(a))('D:/a/b.docx');
    quiet({}, (...a) => quietBanners.push(a))('D:/a/b.docx');
    await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(quietBanners, []);
  } finally { console.error = realErr; }
});

// ---- AI 定位请求：面板里那一份落后了要先重载（harness-pane.js 的 onShowRequest）----

/** 切出 onShowRequest，依赖（sub / agentOpen / activate / _report / _pathKey）换成记录桩。
 *  面板里默认已经开着 D:/a.docx（opts.reopen 时没有，要经 agentOpen 打开）。
 *  记录下来的东西都是这一侧的数组 / 对象（切片在 vm 里造出来的对象原型不一样，不能直接 deepEqual）。 */
function onShow(src, opts) {
  opts = opts || {};
  const a = src.indexOf('export async function onShowRequest(req) {');
  assert.ok(a >= 0, 'harness-pane.js 里找不到 onShowRequest');
  const body = src.slice(a, src.indexOf('\n}\n', a) + 3).replace('export ', '');
  const order = [];
  const calls = { open: [], sync: [], reveal: [], report: [] };
  const inst = {
    ready: Promise.resolve(),
    reveal: (list, note, seq) => { order.push('reveal'); calls.reveal.push([Array.from(list, (t) => t.anchor), note, seq]); },
    probe: (at) => at !== 'p:9',
  };
  if (opts.syncFails) inst.syncTo = async () => { throw new Error('重载失败'); };
  else if (!opts.noSync) inst.syncTo = async (rev) => { order.push('sync'); calls.sync.push(rev); return true; };
  const tabs = {};
  if (!opts.reopen) tabs.__doca__ = { path: 'D:/a.docx', inst };
  const ctx = {
    sub: () => ({ tabs }),
    DOCA: '__doca__',
    _pathKey: (p) => String(p || '').replace(/\//g, '\\').toLowerCase(),
    agentOpen: async (reqId, p, at) => { calls.open.push([reqId, p, at]); tabs.__doca__ = { path: p, inst }; return inst; },
    activate: () => { order.push('activate'); },
    _report: async (route, body) => { calls.report.push([route, JSON.parse(JSON.stringify(body))]); },
  };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  return { calls, order, run: (req) => { ctx.__req = req; return vm.runInContext('onShowRequest(__req)', ctx); } };
}

test('AI 定位请求：后端认定的版本与面板里不同 → 先重载再高亮；不带版本号不碰面板', async () => {
  const src = srcOf('doc/view/harness-pane.js');
  const targets = [{ anchor: 'p:3', quote: '' }, { anchor: 'p:9', quote: '' }];
  const h = onShow(src);
  await h.run({ req_id: 'w1', path: 'D:/a.docx', targets, note: '看这里', seq: 7, revision: '12:2000' });
  assert.deepEqual(h.calls.open, [], '面板里已是这份文档：不重开');
  assert.deepEqual(h.calls.sync, ['12:2000'], '先把面板里那一份对到后端认定的版本');
  assert.deepEqual(h.order, ['sync', 'activate', 'reveal'], '重载在前、高亮在后');
  assert.deepEqual(h.calls.reveal, [[['p:3', 'p:9'], '看这里', 7]]);
  assert.deepEqual(h.calls.report, [['report_show', { req_id: 'w1', ok: true, path: 'D:/a.docx',
    located: [{ at: 'p:3', found: true }, { at: 'p:9', found: false }] }]]);
  // 不带版本号（旧后端）：不碰面板里的实例，定位照旧
  const plain = onShow(src);
  await plain.run({ req_id: 'w2', path: 'D:/a.docx', targets });
  assert.deepEqual(plain.calls.sync, []);
  assert.deepEqual(plain.order, ['activate', 'reveal']);
  // 面板里是别的文档：先打开这份，版本号照样对一遍
  const reopened = onShow(src, { reopen: true });
  await reopened.run({ req_id: 'w3', path: 'D:/a.docx', targets, revision: '12:2000' });
  assert.deepEqual(reopened.calls.open, [['w3', 'D:/a.docx', 'p:3']]);
  assert.deepEqual(reopened.calls.sync, ['12:2000']);
  assert.deepEqual(reopened.calls.report, [['report_show', { req_id: 'w3', ok: true, path: 'D:/a.docx',
    located: [{ at: 'p:3', found: true }, { at: 'p:9', found: false }] }]]);
  // 实例上没有 syncTo：不炸，定位照旧
  const old = onShow(src, { noSync: true });
  await old.run({ req_id: 'w4', path: 'D:/a.docx', targets, revision: '12:2000' });
  assert.deepEqual(old.order, ['activate', 'reveal']);
  // 重载失败：回传失败让 AI 那边拿到原因，不去高亮旧内容
  const boom = onShow(src, { syncFails: true });
  await boom.run({ req_id: 'w5', path: 'D:/a.docx', targets, revision: '12:2000' });
  assert.deepEqual(boom.calls.report, [['report_show', { req_id: 'w5', ok: false, code: 'show_failed', err: '定位失败：重载失败' }]]);
  assert.deepEqual(boom.order, [], '没有高亮旧内容');
  // 变异对照：去掉按版本号重载那一步，上面「先重载」的断言就没有东西可验
  const line = '    if (req.revision && typeof tb2.inst.syncTo === \'function\') await tb2.inst.syncTo(req.revision);\n';
  assert.ok(src.includes(line), 'harness-pane.js 里找不到按版本号重载那一步（写法变了要同步这个用例）');
  const noSync = onShow(src.replace(line, ''));
  await noSync.run({ req_id: 'w1', path: 'D:/a.docx', targets, revision: '12:2000' });
  assert.deepEqual(noSync.calls.sync, []);
  assert.deepEqual(noSync.order, ['activate', 'reveal'], '变异体：直接高亮旧内容');
});
