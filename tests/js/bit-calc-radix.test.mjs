// 程序员计算器的整数求值链：**进制必须贯穿输入**（2026-12-07 用户令）。
//
// 用户原话：「16进制要全16进制！10进制全10进制」，起因是在 HEX 模式敲 `88` 得到
// `0x00000058 · 88`——原实现只对「含 a-f 字母」的字面量按十六进制，纯数字无条件
// 按十进制。这是本次要钉死的核心行为。
//
// 做法同 res-pick-rules.test.mjs：从**真实源码**里按标记切出纯函数段，放进 vm
// 真的执行——不是读源码字符串做文本断言（那种断言改错也绿）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function cut(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}

const ctx = {};
vm.runInNewContext(cut(read('web/js/tools/bitcalc-pure.js'), 'bit-calc-int') +
                   '\nthis.E = _bcEvalExpr; this.P = _bcParseNum;', ctx);
const E = (src, bits, radix) => Number(ctx.E(src, bits || 64, radix));
const P = (t, radix) => Number(ctx.P(t, radix));

// ---------------------------------------------------------------------------
// 1. 主进制贯穿输入（本次的核心）
// ---------------------------------------------------------------------------

test('hex 模式下裸数字按十六进制读——用户实锤的那一条', () => {
  // 88（hex）= 136（dec）；修复前得到 88（dec），正是截图里的 0x58
  assert.equal(E('88', 64, 16), 0x88);
  assert.equal(E('88', 64, 16), 136);
  // 单数字、多数字都对
  assert.equal(E('10', 64, 16), 16);
  assert.equal(E('ff', 64, 16), 255);
  assert.equal(E('deadbeef', 64, 16), 0xdeadbeef);
});

test('dec 模式下裸数字按十进制读，不受 hex 分支影响', () => {
  assert.equal(E('88', 64, 10), 88);
  assert.equal(E('10', 64, 10), 10);
  assert.equal(E('1000', 64, 10), 1000);
});

test('dec 模式下出现 A–F 直接报错，不静默当成十六进制', () => {
  // 静默当 hex 的话，用户看不出自己敲的是哪个进制——宁可报错。
  // 两种报法都算对：首字符就是字母 → 「无法识别: ff」；数字开头（1F）→
  // 数字被吃掉、剩下的字母报「多余字符: F」。关键是**必须抛**，不能算出一个数。
  for (const bad of ['ff', '1F', 'DEAD']) {
    assert.throws(() => E(bad, 64, 10), /无法识别|多余字符/, bad);
  }
  // 对照：同样的输入在 hex 模式下是合法值（证明上面抛错是因为进制，不是因为语法）
  assert.equal(E('ff', 64, 16), 255);
  assert.equal(E('1F', 64, 16), 0x1f);
});

test('运算与括号里的字面量同样按主进制', () => {
  assert.equal(E('88+1', 64, 16), 0x89);
  assert.equal(E('88+1', 64, 10), 89);
  assert.equal(E('(10+10)', 64, 16), 0x20);
  assert.equal(E('(10+10)', 64, 10), 20);
  assert.equal(E('f0&0f', 64, 16), 0);
  assert.equal(E('f0&ff', 64, 16), 0xf0);
});

test('显式前缀永远优先，既有写法一个都不能坏', () => {
  // 这条是 HEX 模式下写十进制的唯一出口（0x 之外没有别的写法）
  assert.equal(E('0x10', 64, 16), 16);
  assert.equal(E('0x10+0x10', 64, 16), 32);
  assert.equal(E('0b101', 64, 16), 5);
  assert.equal(E('0o17', 64, 16), 15);
  assert.equal(E('(0x1F << 2) | 0b101', 64, 16), (0x1f << 2) | 0b101);
  assert.equal(E('0x1F', 64, 10), 31);
});

test('1F 不被截成 1（交替顺序不能动）', () => {
  assert.equal(E('1F', 64, 16), 0x1f);
  assert.equal(E('A1', 64, 16), 0xa1);
  assert.equal(E('1a2b', 64, 16), 0x1a2b);
});

// ---------------------------------------------------------------------------
// 2. 位运算语义（原有行为，一并钉住——改进制那次不许顺手弄坏）
// ---------------------------------------------------------------------------

test('C 语言优先级：位运算低于加减', () => {
  assert.equal(E('1&2+3', 64, 16), 1);          // 1 & (2+3)
  assert.equal(E('1<<3+1', 64, 16), 16);        // 1 << 4
});

test('算术右移：负数高位补 1', () => {
  assert.equal(E('-8>>1', 8, 16), 0xfc);
  assert.equal(E('8>>1', 8, 16), 4);
});

test('位宽截断', () => {
  assert.equal(E('ff', 8, 16), 0xff);
  assert.equal(E('1ff', 8, 16), 0xff);          // 截到 8 位
  assert.equal(E('ffffffffffffffffff', 64, 16), 0xffffffffffffffff);
});

test('除零报错', () => {
  assert.throws(() => E('1/0', 64, 16), /除零/);
});

// ---------------------------------------------------------------------------
// 3. 操作数框（AND/OR/XOR 那个输入框）也走主进制
// ---------------------------------------------------------------------------

test('操作数框：hex 模式 88 是 0x88，dec 模式 88 是 88', () => {
  assert.equal(P('88', 16), 0x88);
  assert.equal(P('88', 10), 88);
  assert.equal(P('ff', 16), 255);
  assert.throws(() => P('ff', 10), /ff/);       // dec 模式下 A–F 非法
});

test('操作数框：显式前缀优先、负数可读', () => {
  assert.equal(P('0x10', 16), 16);
  assert.equal(P('0x10', 10), 16);
  assert.equal(P('-10', 16), -16);
  assert.equal(P('-10', 10), -10);
});
