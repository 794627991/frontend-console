// 输入框的着色镜像层：岗位记号与文件引用的底色画在 textarea 下面的镜像层里，两层的文字
// 逐字重合，底色才衬得准。这里读真实的 harness.css 钉两件事——决定文字画在哪、在哪换行
// 的属性，两层只从同一条规则拿；岗位记号的底线是文字的装饰线。
//
// 每条带变异对照：把样式表改成「各写各的」写法，交给同一个检查函数，必须报。
// 只看 harness.css——两层的规则都在这里；别的样式表里直接作用于 textarea 的规则管不到。
// 真界面上的对齐另由浏览器验证。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
/** 行尾统一成 LF：跨行的 includes 不该看行尾的脸色。 */
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8').replace(/\r\n/g, '\n');
const CSS = read('web/style/harness.css');

const INPUT = 'hg-input', OVERLAY = 'hg-input-overlay';
// 决定「字画在哪、在哪换行」的属性，以及会挪动盒子内容的 border / margin
const TYPE_PROPS = ['padding', 'border', 'margin', 'font', 'line-height', 'letter-spacing', 'word-spacing',
  'white-space', 'word-break', 'overflow-wrap', 'word-wrap', 'text-indent', 'text-align', 'text-transform',
  'tab-size', 'text-rendering', 'line-break'];
// 共用规则必须显式写出的：少一项就回到「靠浏览器默认样式碰巧一致」，而输入框的默认样式
// 不继承字重与字距、镜像层继承；默认边框与内外边距也是各走各的
const MUST_SHARE = ['font', 'font-size', 'line-height', 'letter-spacing', 'word-spacing', 'white-space',
  'overflow-wrap', 'word-break', 'margin', 'border', 'padding'];

/** 跳过一段字符串（从引号到配对的引号之后），返回下一个下标。 */
function pastString(text, i) {
  const quote = text[i];
  i += 1;
  while (i < text.length && text[i] !== quote) i += text[i] === '\\' ? 2 : 1;
  return i + 1;
}

/** 把样式表拆成一条条规则：选择器列表 + 声明体。先剥注释；引号里的分号与花括号不算数；
 *  条件组（@media 等）往下拆，@keyframes / @font-face 整块跳过。 */
function rulesOf(css) {
  const src = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const out = [];
  const parse = (from, to) => {
    let i = from;
    while (i < to) {
      let j = i;
      while (j < to && src[j] !== '{' && src[j] !== ';') {
        if (src[j] === '"' || src[j] === "'") j = pastString(src, j); else j += 1;
      }
      if (j >= to || src[j] === ';') { i = j + 1; continue; }
      const prelude = src.slice(i, j).trim();
      let k = j + 1;
      for (let depth = 1; k < to && depth;) {
        if (src[k] === '"' || src[k] === "'") { k = pastString(src, k); continue; }
        if (src[k] === '{') depth += 1; else if (src[k] === '}') depth -= 1;
        k += 1;
      }
      if (/^@(media|supports|layer|container|scope)\b/.test(prelude)) parse(j + 1, k - 1);
      else if (prelude && !prelude.startsWith('@')) {
        out.push({ selectors: prelude.split(',').map((s) => s.trim().replace(/\s+/g, ' ')), body: src.slice(j + 1, k - 1) });
      }
      i = k;
    }
  };
  parse(0, src.length);
  return out;
}

/** 声明体拆成 [{ prop, value }]，属性名小写。 */
function declsOf(body) {
  const out = [];
  let i = 0, at = 0;
  while (i < body.length) {
    if (body[i] === '"' || body[i] === "'") { i = pastString(body, i); continue; }
    if (body[i] === ';') { out.push(body.slice(at, i)); at = i + 1; }
    i += 1;
  }
  out.push(body.slice(at));
  return out.map((d) => {
    const colon = d.indexOf(':');
    return colon < 0 ? null : { prop: d.slice(0, colon).trim().toLowerCase(), value: d.slice(colon + 1).trim() };
  }).filter(Boolean);
}

/** 一条复杂选择器最终作用到的那个类（最后一个简单选择器上的类名），没有类名给 null。 */
function subjectClass(complex) {
  const last = complex.trim().split(/\s*[>+~]\s*|\s+/).pop();
  const m = last.match(/\.(-?[_a-zA-Z][\w-]*)/);
  return m ? m[1] : null;
}

const isLayer = (cls) => cls === INPUT || cls === OVERLAY;

/** 输入框与镜像层的排版是不是同出一条规则。返回问题清单，空数组就是没问题。 */
function overlayProblems(css) {
  const rules = rulesOf(css);
  // 解析器自检：源文件里每个左花括号对应一条规则或一个 @ 块，解析出来的条数不该比它少一截
  const braces = (css.match(/\{/g) || []).length;
  if (rules.length < braces * 0.9 || !rules.some((r) => r.selectors.includes('.hg-input-stack'))) {
    return [`样式表没解析出来（规则 ${rules.length} 条，左花括号 ${braces} 个）：解析器坏了，「没有问题」不算数`];
  }
  const bad = [];
  const own = rules.filter((r) => r.selectors.some((s) => isLayer(subjectClass(s))));
  const shared = own.filter((r) => {
    const subjects = r.selectors.map(subjectClass);
    return subjects.every(isLayer) && new Set(subjects).size === 2;
  });
  if (shared.length !== 1) bad.push(`输入框与镜像层共用的排版规则应该正好 1 条，找到 ${shared.length} 条`);
  for (const r of shared) {
    const props = declsOf(r.body).map((d) => d.prop);
    for (const p of MUST_SHARE) if (!props.includes(p)) bad.push(`共用规则里缺 ${p}`);
  }
  for (const r of own) {
    if (shared.includes(r)) continue;
    const hit = declsOf(r.body).map((d) => d.prop)
      .filter((p) => TYPE_PROPS.some((t) => p === t || p.startsWith(t + '-')));
    if (hit.length) bad.push(`「${r.selectors.join(', ')}」单独改了排版属性 ${hit.join('、')}：两层要一起改，写进共用的那条规则`);
  }
  const overlayOnly = own.filter((r) => !shared.includes(r) && r.selectors.every((s) => subjectClass(s) === OVERLAY));
  if (!overlayOnly.some((r) => declsOf(r.body).some((d) => d.prop === 'inset' && d.value === '0'))) {
    bad.push('镜像层要铺满输入框（inset: 0），否则两层的起点就不同');
  }
  return bad;
}

/** 岗位记号的底线：文字的装饰线，颜色单独给。 */
function underlineProblems(css) {
  const rule = rulesOf(css).find((r) => r.selectors.includes('.hg-input-overlay .hg-mention-post'));
  if (!rule) return ['找不到 .hg-input-overlay .hg-mention-post 的规则'];
  const d = {};
  for (const x of declsOf(rule.body)) d[x.prop] = x.value;
  const bad = [];
  if (d['text-decoration'] !== 'underline') {
    bad.push('记号的底线要是文字的装饰线（text-decoration: underline）：盒子的内阴影贴的是盒子底边，记号折成两行时只有后一行有线');
  }
  if (d['text-decoration-color'] !== 'var(--accent)') {
    bad.push('装饰线的颜色要单独给：镜像层里的文字是透明的，线默认跟随文字色就看不见了');
  }
  if ('box-shadow' in d) bad.push('底线别用盒子的内阴影');
  return bad;
}

/** 改完样式表必须真的改到了：替换没命中时后面的断言会空转。 */
function mutate(from, a, b) {
  const at = from.indexOf(a);
  assert.ok(at >= 0, `样式表里找不到要改的那一段：${a.slice(0, 60)}`);
  const out = from.slice(0, at) + b + from.slice(at + a.length);
  assert.notEqual(out, from);
  return out;
}

test('解析器：注释里的假规则不算，引号里的分号与花括号不算，条件组往下拆，关键帧跳过', () => {
  const sample = [
    '/* .hg-input { padding: 9px; } */',
    '.a::before { content: "{;}"; color: red }',
    '@media (max-width: 600px) { .hg-input { margin: 4px } }',
    '@keyframes x { from { opacity: 0 } to { opacity: 1 } }',
    '@font-face { font-family: q; src: url(a.woff2) }',
    '.b, .c:not(.d) { padding: 1px 2px; }',
  ].join('\n');
  const rules = rulesOf(sample);
  assert.deepEqual(rules.map((r) => r.selectors.join('|')), ['.a::before', '.hg-input', '.b|.c:not(.d)']);
  assert.deepEqual(declsOf(rules[0].body), [{ prop: 'content', value: '"{;}"' }, { prop: 'color', value: 'red' }]);
  assert.deepEqual(declsOf(rules[2].body), [{ prop: 'padding', value: '1px 2px' }]);
  assert.equal(subjectClass('.hg-input-card.hg-team-member .hg-input'), 'hg-input');
  assert.equal(subjectClass('.hg-input-overlay .hg-mention-post'), 'hg-mention-post');
  assert.equal(subjectClass('.hg-input::placeholder'), 'hg-input');
  assert.equal(subjectClass('textarea'), null);
});

test('输入框与镜像层的排版参数同出一条规则，别处不单独改', () => {
  assert.deepEqual(overlayProblems(CSS), []);
  // 解析不出规则时不许给「没有问题」
  assert.ok(overlayProblems('.hg-input, .hg-input-overlay { padding: 4px 6px; }')[0].includes('解析器坏了'));
  // 条数比左花括号少一截（一大半的块没解析成规则）同样不算数
  const manyBlocks = '.hg-input-stack { padding: 0; }' + ' @font-face { font-family: probe; }'.repeat(40);
  assert.ok(overlayProblems(manyBlocks)[0].includes('解析器坏了'));

  const head = '\n.hg-input, .hg-input-overlay {\n';
  const a = CSS.indexOf(head);
  assert.ok(a >= 0 && CSS.indexOf(head, a + 1) < 0, '共用规则应该只有一处，变异才切得准');
  const tail = CSS.indexOf('\n}\n', a) + 3;
  const split = CSS.slice(0, a) + [
    '.hg-input { font: inherit; font-size: 13.5px; line-height: 1.6; letter-spacing: normal; word-spacing: normal;',
    '  text-transform: none; text-indent: 0; text-align: start; white-space: pre-wrap; overflow-wrap: break-word;',
    '  word-break: normal; margin: 0; border: 0; padding: 4px 6px; }',
    '.hg-input-overlay { font: inherit; font-size: 13px; line-height: 1.6; letter-spacing: normal; word-spacing: normal;',
    '  text-transform: none; text-indent: 0; text-align: start; white-space: pre-wrap; overflow-wrap: break-word;',
    '  word-break: normal; margin: 0; border: 0; padding: 2px 4px; }',
  ].join('\n') + CSS.slice(tail);
  const p1 = overlayProblems(split);
  assert.ok(p1.some((p) => p.includes('正好 1 条') && p.includes('找到 0 条')), p1);

  const solo = mutate(CSS, '\n.hg-input { display: block; width: 100%;', '\n.hg-input { display: block; padding: 2px 4px; width: 100%;');
  const p2 = overlayProblems(solo);
  assert.ok(p2.some((p) => p.includes('单独改了排版属性 padding')), p2);

  const dropped = mutate(CSS, 'word-break: normal;\n', '');
  assert.ok(overlayProblems(dropped).some((p) => p.includes('缺 word-break')));

  const noBox = mutate(CSS, '  margin: 0; border: 0; padding: 4px 6px;', '  padding: 4px 6px;');
  const p3 = overlayProblems(noBox);
  assert.ok(p3.some((p) => p.includes('缺 margin')) && p3.some((p) => p.includes('缺 border')), p3);

  const inset = mutate(CSS, 'position: absolute; inset: 0; color: transparent;',
                       'position: absolute; inset: 0 4px 0 0; color: transparent;');
  assert.ok(overlayProblems(inset).some((p) => p.includes('inset: 0')));

  // 记号自己的样式作用在记号上，不算「单独改了镜像层的排版」
  assert.ok(overlayProblems(CSS).length === 0 && CSS.includes('.hg-input-overlay .hg-mention-hl { color: transparent;'));
});

test('岗位记号的底线是文字的装饰线，颜色单独给', () => {
  assert.deepEqual(underlineProblems(CSS), []);
  const line = 'text-decoration: underline; text-decoration-color: var(--accent);\n' +
               '  text-decoration-thickness: 2px; text-underline-offset: 3px; text-decoration-skip-ink: none; }';
  const shadow = mutate(CSS, line, 'box-shadow: inset 0 -2px 0 var(--accent); }');
  const p1 = underlineProblems(shadow);
  assert.ok(p1.some((p) => p.includes('装饰线')) && p1.some((p) => p.includes('内阴影')), p1);

  const noColor = mutate(CSS, 'text-decoration: underline; text-decoration-color: var(--accent);',
                         'text-decoration: underline;');
  assert.ok(underlineProblems(noColor).some((p) => p.includes('单独给')));
});
