// 测试用的迷你文档（tests/js/helpers/minidom.mjs）自己：innerHTML 的解析认不出哪种写法就报错，不悄悄丢字符、
// 拿着错构的树让用例通过——选择器那一侧早就这么办（看不懂就报错），解析这一侧原先没有。
// 只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { install as installReal } from './helpers/minidom.mjs';

const dom = installReal();
const doc = dom.document;
const el = (html, d = doc) => { const n = d.createElement('div'); n.innerHTML = html; return n; };

test('认得出的照常解析：标签、属性、自闭合、文本、注释、常用实体；闭标签对不上照旧忽略', () => {
  const d = el('<p class="a" data-x=\'1\'>甲 &amp; 乙<br/>丙<!-- 注释 -->丁</p>');
  const p = d.children[0];
  assert.deepEqual([d.children.length, p.tagName, p.className, p.getAttribute('data-x'),
    p.childNodes.map((n) => (n.nodeType === 3 ? n.data : n.tagName))],
  [1, 'P', 'a', '1', ['甲 & 乙', 'BR', '丙', '丁']]);
  // 既有的宽容策略不变：多出来的闭标签忽略、没闭合的开标签自动收起
  const loose = el('a</p>b<div><span>x');
  assert.deepEqual(loose.childNodes.map((n) => (n.nodeType === 3 ? n.data : n.tagName)), ['a', 'b', 'DIV']);
  assert.deepEqual(loose.children[0].children.map((n) => n.textContent), ['x']);
});

test('认不出的写法直接报错，指出从第几个字符起、那一段是什么：没转义的小于号、文档声明、没闭合的注释、结尾的小于号', () => {
  for (const [bad, at] of [['a < b', 2], ['<!DOCTYPE html><p>x</p>', 0], ['<p>x</p><!-- 没完', 8], ['<p>x</p><', 8]]) {
    assert.throws(() => el(bad),
      (e) => e instanceof Error && e.message.startsWith('minidom 认不出这段 HTML（第 ' + at + ' 个字符起）：'), bad);
  }
});

test('对照：不查被跳过的字符（原先的写法）——小于号一声不响地没了，测试拿着少了字的树照样往下跑', async () => {
  const src = fs.readFileSync(new URL('./helpers/minidom.mjs', import.meta.url), 'utf8');
  const load = (code) => import('data:text/javascript;base64,' + Buffer.from(code).toString('base64') + '#' + Math.random());
  const IN = '    if (m.index !== at) reject();\n';
  const TAIL = '  if (at !== html.length) reject();';
  assert.equal(src.includes(IN) && src.includes(TAIL), true, '对照的前提：两道检查都在');
  const quiet = await load(src.replace(IN, '').replace(TAIL, ''));
  const q = quiet.install().document;
  assert.equal(el('a < b', q).textContent, 'a  b', '变异体：小于号被悄悄丢掉');
  assert.equal(el('<p>x</p><', q).children.length, 1, '变异体：结尾的小于号被悄悄丢掉');
  // 选择器那一侧的同一道防线（原本就有）
  assert.throws(() => el('<p></p>', q).querySelector('a b'), /不支持|看不懂/);
});
