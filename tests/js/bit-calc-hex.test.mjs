// 程序员计算器 HEX 模式的输入规则（2026-12-07 最后审计的一批修复）。
//
// 修的是什么（都是真实界面按键实测复现过的）：
//   · 键盘敲不出带括号的算式：`1(` 残留寄存器值、`)` 后面补占位；`<` 每按一次补
//     一个占位，`<<` 永远拼不出来；点按键盘的括号被数字键顶走、`<<` 插到光标处
//   · DEC 模式的负数 / 超宽进了寄存器没取补码：进制框显示 `000000-7`
//   · 粘贴的 `0b101` 被当成裸十六进制 B101
//   · 点按 ⌫ 删空后框空着、HEX 框还是旧值；点按 ± 连按两次得到 `--0x00000012`
//
// 做法：从真实源码按标记段切出来放进 vm 真的执行——
//   <bit-calc-hex>                   纯函数（文本规则），直接调
//   <bit-calc-float>                 DEC 模式的浮点求值器（接线段要调它——少了它，DEC
//                                    分支的 ReferenceError 会被 try/catch 吞成「值不动」）
//   控制器（bitcalc-ctl.js 的 createBitCalc）   表达式框接线，配一个假输入框真跑
// 不是读源码字符串做文本断言（那种断言改错也绿）；文本断言只用来钉住「接线确实
// 调了纯函数」这类没法在假 DOM 里复现的东西。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { loadSource, web } from './helpers/load-web.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function cut(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}

const SRC = read('web/js/tools/bitcalc-pure.js');          // 纯逻辑（从旧 bit-calc.js 拆出来的那一份）
const CTL = read('web/js/tools/bitcalc-ctl.js');           // 控制器（表达式框规则接线）
const SRC_JSX = read('web/js/tools/bit-calc.jsx');         // React 组件（转译产物 bit-calc.js 的同名源）
const PURE = ['bit-calc-int', 'bit-calc-hex', 'bit-calc-float'].map((t) => cut(SRC, t)).join('\n');

const hex = (v, bits = 32) => '0x' + v.toString(16).toUpperCase().padStart(bits / 4, '0');

// ---------------------------------------------------------------------------
// 1. 纯函数
// ---------------------------------------------------------------------------
const F = vm.runInNewContext(PURE + `
  this.F = { eval: _bcEvalExpr, norm: _bcHexNorm, insert: _bcHexInsert, push: _bcHexPush,
             back: _bcHexBack, flip: _bcHexFlip, toReg: _bcToReg };`, {});
const tryEval = (text, bits = 32) => {
  try { return F.eval(text, bits, 16); } catch (_) { return null; }   // 半截算式：算不了
};

/**
 * 照 buildBitCalcTab 里的做法走一遍按键（HEX 模式）。数字并入、其余接末尾，
 * 每一步与接线层同一个调用顺序；返回每一步之后的文本。
 * ⌫ / ± 是点按键盘的那两个键（物理键盘的退格走 input 事件，见第 2 部分）。
 */
function typeKeys(bits, keys, start) {
  let text = start === undefined ? hex(0, bits) : start;
  const out = [text];
  for (const key of keys) {
    if (/^[0-9a-fA-F]$/.test(key)) {
      const r = F.push(text, key, bits, text.length);
      if (!r.full) text = r.text;
    } else if (key === '⌫') {
      const n = F.back(text, bits);
      text = n === '' ? hex(0, bits) : n;          // 删空：接线层归零后框回写满宽零
    } else if (key === '±') {
      const n = F.flip(text, bits);
      if (n !== null) text = n;
    } else {
      const n = F.insert(F.norm(text, bits), key, bits);
      if (n !== null) text = n;
    }
    out.push(text);
  }
  return out;
}
const typed = (bits, keys, start) => typeKeys(bits, keys, start).pop();

test('规范写法：每个操作数都是 0x + 满宽，0x/0b/0o 前缀按前缀、裸数字按十六进制', () => {
  assert.equal(F.norm('0b101', 32), '0x00000005');       // 原先当成裸十六进制 B101
  assert.equal(F.norm('0B101', 32), '0x00000005');
  assert.equal(F.norm('0o17', 32), '0x0000000F');
  assert.equal(F.norm('0O17', 32), '0x0000000F');
  assert.equal(F.norm('1f', 32), '0x0000001F');
  assert.equal(F.norm('88', 32), '0x00000088');
  assert.equal(F.norm('0x1F', 32), '0x0000001F');
  assert.equal(F.norm('(0x1F << 2) | 0b101', 32), '(0x0000001F << 0x00000002) | 0x00000005');
  assert.equal(F.norm('((A&B)|C)', 32), '((0x0000000A&0x0000000B)|0x0000000C)');
  // 运算符、括号、空白都留着，只动数字
  assert.equal(F.norm('0x12  +  0x34', 32), '0x00000012  +  0x00000034');
});

test('规范写法：超出位宽的截到低位，位宽跟着走', () => {
  assert.equal(F.norm('0x1FFFFFFFF', 32), '0xFFFFFFFF');
  assert.equal(F.norm('0x100000000', 32), '0x00000000');
  assert.equal(F.norm('ff', 8), '0xFF');
  assert.equal(F.norm('ff', 16), '0x00FF');
  assert.equal(F.norm('ff', 64), '0x' + '0'.repeat(14) + 'FF');
  assert.equal(F.norm('0x100', 8), '0x00');
});

test('规范写法：切不开、残缺、带非法字符的输入原样留着，不改「能不能算」', () => {
  // 求值器本来就报错的：原样留着
  const broken = ['0b12', '0b', '0x', '0o', '0o8', '0xg', '0o178', '0x12x'];
  for (const s of broken) {
    assert.equal(F.norm(s, 32), s);
    assert.equal(tryEval(s, 32), null, '求值器对它本来就报错：' + s);
  }
  // 0b12：0b1 是二进制、2 是另一个数；0o8：切出来是 0 + o + 8（原先写成 0x00000000o0x…）；
  // 0b：光秃秃的 0b 被裸数字分支整个吃掉
  // 只隔空白的两个字面量：求值器先去空白，在它那里是粘成一个（或报错）——切分有歧义，
  // 规范化成两个数反而把「能算的改成算不了」，所以也原样留着
  const spaced = [['12 34', 0x1234n], ['0x1F 0x2A', null], ['0b1 1', 3n]];
  for (const [s, v] of spaced) {
    assert.equal(tryEval(s, 32), v);
    assert.equal(F.norm(s, 32), s);
  }
  // 对照：补上缺的那一位、或把空白换成运算符，就都是合法的、都会被规范化
  assert.equal(F.norm('0b10', 32), '0x00000002');
  assert.equal(F.norm('0b0', 32), '0x00000000');
  assert.equal(F.norm('0x0', 32), '0x00000000');
  assert.equal(F.norm('0o7', 32), '0x00000007');
  assert.equal(F.norm('0o70', 32), '0x00000038');
  assert.equal(F.norm('0o0', 32), '0x00000000');
  assert.equal(F.norm('12+34', 32), '0x00000012+0x00000034');
  // Office 粘贴的 − × ÷ 求值器认，规范化的字面量之间也认（字符原样保留）
  assert.equal(F.norm('(0x1F × 2) ÷ − 2', 32), '(0x0000001F × 0x00000002) ÷ − 0x00000002');
  assert.equal(tryEval(F.norm('(0x1F × 2) ÷ − 2', 32)), 0xffffffe1n);
  // 首尾空白、括号没闭合的半截算式照样规范化（退格要靠它补齐写法）
  assert.equal(F.norm('  (0x1F ', 32), '  (0x0000001F ');
  assert.equal(F.norm('', 32), '');
});

test('规范写法不改「能不能算」也不改结果（随机串对照求值器，好坏样本都算）', () => {
  let seed = 20261207;
  const rnd = (n) => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed % n; };
  const goodLits = ['1', '1F', '0x2A', '0b1011', '0o17', '0Xff', 'F0', '0B110', '0x123456789', '0o70'];
  const badLits = ['0o8', '0o', '0b', '0x', '0b12', '0xg'];           // 残缺前缀 / 切不开的
  const ops = ['+', '-', '&', '|', '^', '<<', '>>', '*', ' ', '×'];  // ' '：只隔空白的两个字面量
  let good = 0, bad = 0;
  for (let i = 0; i < 3000; i++) {
    let s = '';
    const n = 1 + rnd(4);
    for (let k = 0; k < n; k++) {
      if (k) s += ops[rnd(ops.length)];
      const pool = rnd(10) < 7 ? goodLits : badLits;     // 七成好字面量、三成坏的
      const wrap = rnd(4) === 0;                         // 多数括号成对
      s += (wrap ? '(' : '') + pool[rnd(pool.length)] + (wrap ? ')' : '');
      if (rnd(10) === 0) s += rnd(2) ? '(' : ')';        // 偶尔一个落单的括号
    }
    const before = tryEval(s, 32);
    const norm = F.norm(s, 32);
    const after = tryEval(norm, 32);
    assert.equal(after === null, before === null,
                 '能不能算变了：' + JSON.stringify(s) + ' → ' + JSON.stringify(norm));
    if (before === null) bad++;
    else { assert.equal(String(after), String(before), s); good++; }
  }
  // 两类样本都得真的出现过——否则这个对照是空转
  assert.ok(good > 300 && bad > 300, '对照样本太少：能算 ' + good + ' 条、算不了 ' + bad + ' 条');
});

test('括号算式敲得出来：提示语里的 (1F<<2)|F', () => {
  const steps = typeKeys(32, ['(', '1', 'F', '<', '2', ')', '|', 'F']);
  assert.equal(steps[1], '(0x00000000', '空寄存器上按 (：括号从空处开始');
  assert.equal(steps[2], '(0x00000001');
  assert.equal(steps[4], '(0x0000001F<<0x00000000', '单个 < 就是一整个移位符');
  assert.equal(steps[6], '(0x0000001F<<0x00000002)', '右括号闭合，后面不补占位');
  assert.equal(steps[7], '(0x0000001F<<0x00000002)|0x00000000');
  assert.equal(steps[8], '(0x0000001F<<0x00000002)|0x0000000F');
  assert.equal(tryEval(steps[6]), 0x7cn, '括号一闭合就能算');
  assert.equal(tryEval(steps[8]), 0x7fn);
  // 空框（还没被回写成满宽零）同样从空处开始
  assert.equal(F.insert('', '(', 32), '(0x00000000');
  assert.equal(F.insert('', '~', 32), '~0x00000000');
  assert.equal(F.insert('', '+', 32), '+0x00000000');
});

test('1 后面按 ( 没有意义：拒收，寄存器的 1 留着', () => {
  assert.equal(typed(32, ['1', '(']), '0x00000001');
  // 运算符后面的占位上可以开括号
  assert.equal(typed(32, ['1', '+', '(']), '0x00000001+(0x00000000');
  assert.equal(typed(32, ['1', '+', '2', '(']), '0x00000001+0x00000002', '已填的操作数后面同样拒收');
  assert.equal(typed(32, ['1', '+', '2', ')', '(']), '0x00000001+0x00000002', '没有开括号，) 也拒收');
});

test('右括号：只在有未闭合括号时闭合，闭合后可以接着接运算符', () => {
  assert.equal(typed(32, [')']), '0x00000000');
  assert.equal(typed(32, ['(', ')']), '(0x00000000)');
  assert.equal(tryEval('(0x00000000)'), 0n);
  assert.equal(typed(32, ['(', ')', '+', '3']), '(0x00000000)+0x00000003');
  assert.equal(tryEval(typed(32, ['(', ')', '+', '3'])), 3n);
  assert.equal(typed(32, ['(', '1', '+', '2', ')', ')']), '(0x00000001+0x00000002)', '多出来的 ) 拒收');
});

test('移位：单个 < > 就是一整个 << >>，按两次不会多出一个', () => {
  assert.equal(typed(32, ['1', '<']), '0x00000001<<0x00000000');
  assert.equal(typed(32, ['1', '<', '<']), '0x00000001<<0x00000000', '习惯性按两次 << 的人');
  assert.equal(typed(32, ['1', '<', '<', '<', '2']), '0x00000001<<0x00000002');
  assert.equal(tryEval(typed(32, ['1', '<', '2'])), 4n);
  assert.equal(tryEval(typed(32, ['8', '>', '1'])), 4n);
  // 右操作数填了以后可以继续接移位（链式）
  assert.equal(typed(32, ['1', '<', '3', '<', '<', '1']), '0x00000001<<0x00000003<<0x00000001');
  assert.equal(tryEval(typed(32, ['1', '<', '3', '<', '<', '1'])), 16n);
});

test('嵌套括号与各种运算符混着敲', () => {
  assert.equal(typed(32, ['(', '(', '1', '+', '2', ')', '*', '3', ')']), '((0x00000001+0x00000002)*0x00000003)');
  assert.equal(tryEval(typed(32, ['(', '(', '1', '+', '2', ')', '*', '3', ')'])), 9n);
  assert.equal(typed(32, ['(', '1', 'F', '<', '2', ')', '>', '1']), '(0x0000001F<<0x00000002)>>0x00000001');
  assert.equal(tryEval(typed(32, ['(', '1', 'F', '<', '2', ')', '>', '1'])), 0x3en);
  for (const [op, want] of [['+', 5n], ['-', 0xffffffffn], ['*', 6n], ['/', 0n], ['%', 2n],
                            ['&', 2n], ['|', 3n], ['^', 1n]]) {
    assert.equal(tryEval(typed(32, ['2', op, '3'])), want, op);
  }
});

test('取反 ~：对当前寄存器、或占位处', () => {
  assert.equal(typed(32, ['1', '2', '~']), '~0x00000012', '已有数字：对这个数取反');
  assert.equal(tryEval(typed(32, ['1', '2', '~'])), 0xffffffedn);
  assert.equal(typed(32, ['~', 'F']), '~0x0000000F');
  assert.equal(tryEval(typed(32, ['~', 'F'])), 0xfffffff0n);
  assert.equal(typed(32, ['1', '+', '~', '5']), '0x00000001+~0x00000005');
  assert.equal(tryEval(typed(32, ['1', '+', '~', '5'])), 0xfffffffbn);
  assert.equal(typed(32, ['1', '+', '2', '~']), '0x00000001+0x00000002', '已填的操作数后面拒收');
});

test('寄存器语义原样保留：敲数字左移并入，写满拒收', () => {
  assert.equal(typed(32, ['1']), '0x00000001');
  assert.equal(typed(32, ['1', '2']), '0x00000012');
  assert.equal(typed(32, ['1', '2', '3']), '0x00000123');
  assert.equal(typed(32, ['1', '2', '3', '4', '5', '6', '7', '8', '9']), '0x12345678', '第 9 个字进不来');
  assert.equal(typed(64, [...'FFFFFFFFFFFFFFFF', 'E']), '0x' + 'F'.repeat(16), '64 位写满 16 个');
  assert.equal(typed(8, ['F', 'F', 'E']), '0xFF', '8 位写满 2 个');
});

test('运算符后自动补满宽零占位，接着敲数字就是填它', () => {
  assert.equal(typed(32, ['1', '2', '+']), '0x00000012+0x00000000');
  assert.equal(typed(32, ['1', '2', '+', '3']), '0x00000012+0x00000003');
  assert.equal(tryEval(typed(32, ['1', '2', '+', '3'])), 0x15n);
  // 连按运算符是合法的（一元正负号），原样接上
  assert.equal(typed(32, ['1', '+', '-']), '0x00000001+0x00000000-0x00000000');
  assert.equal(typed(32, ['1', '+', '2', '+', '+']), '0x00000001+0x00000002+0x00000000+0x00000000');
});

test('数字并入：点按键盘取最后一段，物理键盘取光标所在段', () => {
  // 点按（'last'）：光标位置不可信，一律改最后一段
  let r = F.push('0x00001234+0x00000000', '5', 32, 'last');
  assert.equal(r.text, '0x00001234+0x00000005');
  // 物理键盘：光标停在第一段里就改第一段，别的段原样
  r = F.push('0x00001234+0x00000000', '5', 32, 10);
  assert.equal(r.text, '0x00012345+0x00000000');
  assert.equal(r.end, 10);
});

test('数字并入：光标不在任何段里就在光标处新起一段；写满的那一段拒收', () => {
  const r = F.push('0x00000012+', '3', 32, 11);
  assert.equal(r.text, '0x00000012+0x00000003');
  assert.equal(r.end, 21);
  assert.equal(F.push('0xFFFFFFFF', '1', 32, 10).full, true);
  assert.equal(F.push('0x12345678+0x00000000', '9', 32, 'last').text, '0x12345678+0x00000009');
  assert.equal(F.push('0x12345678+0x00000000', '9', 32, 9).full, true);
  // 0 在已写满的数上也不收（0x123456780 超宽）
  assert.equal(F.push('0x12345678', '0', 32, 'last').full, true);
});

test('点按 ⌫：撤回末尾一个按键的效果，退一格 = 右移一位十六进制', () => {
  let t = hex(0x123);
  for (const want of [0x12, 0x1, 0, 0]) { t = F.back(t, 32); assert.equal(t, hex(want)); }
  // 运算符后面的零占位：连同运算符一起撤回（撤回的是「按下 + 的那一下」）
  assert.equal(F.back('0x00000012+0x00000000', 32), '0x00000012');
  assert.equal(F.back('0x00000001<<0x00000000', 32), '0x00000001');
  assert.equal(F.back('0x00000012+(0x00000000', 32), '0x00000012+');
  assert.equal(F.back('0x00000001+~0x00000000', 32), '0x00000001+');
  assert.equal(F.back('~0x00000000', 32), '', '~ 连同占位一起没了');
  assert.equal(F.back('(0x00000000', 32), '', '开括号连同占位一起没了');
  assert.equal(F.back('0x00000000', 32), '0x00000000', '空寄存器：退不动');
  // 已填的操作数：退一位
  assert.equal(F.back('0x00000012+0x00000005', 32), '0x00000012+0x00000000');
  assert.equal(F.back('0x00000012+0x00000034', 32), '0x00000012+0x00000003');
  assert.equal(F.back('(0x0000001F', 32), '(0x00000001');
  // 残缺的写法先补齐成满宽、再按规则走（先规范化再判断，不靠「几个零算占位」去猜）
  assert.equal(F.back('(0x0000001', 32), '(0x00000000', '少一位的非零数：补齐，再退一位');
  assert.equal(F.back('(0x0000000', 32), '', '少一位的零占位：补齐后就是零占位，连同 ( 撤回');
  assert.equal(F.back('0x00000001<<0x0000000000000000', 32), '0x00000001', '位宽刚从 64 切到 32');
  // 位宽切换后留在末尾的超宽数：按当前位宽它就是零，连同运算符一起撤回（不是先删一位再说）
  assert.equal(F.back('0x00000012+0x100000000', 32), '0x00000012');
  assert.equal(F.back('0x00000012+0x000000001', 32), '0x00000012+0x00000000', '非零：退一位');
  assert.equal(F.back('(0x', 32), '(0x00000000', '残缺的前缀：删掉后补齐');
  // 一条算式从右往左撤干净
  const chain = ['(0x0000001F<<0x00000002)', '(0x0000001F<<0x00000002', '(0x0000001F<<0x00000000',
                 '(0x0000001F', '(0x00000001', '(0x00000000', ''];
  let cur = chain[0];
  for (const want of chain.slice(1)) { cur = F.back(cur, 32); assert.equal(cur, want); }
  assert.equal(F.back('', 32), '');
});

test('点按 ±：翻转末尾操作数（取补码），再按一次回到原值', () => {
  assert.equal(F.flip('0x00000012', 32), '0xFFFFFFEE');
  assert.equal(F.flip('0xFFFFFFEE', 32), '0x00000012');
  assert.equal(F.flip('0x00000000', 32), '0x00000000');
  assert.equal(F.flip('0x00000012+0x00000005', 32), '0x00000012+0xFFFFFFFB');
  assert.equal(tryEval(F.flip('0x00000012+0x00000005', 32)), 0x0dn, '12 + (-5)');
  assert.equal(F.flip('(0x0000001F<<0x00000002)', 32), null, '末尾不是操作数：不动');
  assert.equal(F.flip('0x00000012+0x00000005', 8), '0x00000012+0xFB', '位宽跟着走');
  assert.equal(F.flip('~0x0000000F', 32), '~0xFFFFFFF1');
});

test('小数域进寄存器：向零截断后取位宽补码（负数、超宽都落在 0..2^bits-1）', () => {
  assert.equal(F.toReg(-7, 32), 0xfffffff9n);
  assert.equal(hex(F.toReg(-7, 32)), '0xFFFFFFF9', '不再是 000000-7');
  assert.equal(F.toReg(3.9, 32), 3n);
  assert.equal(F.toReg(-3.9, 32), 0xfffffffdn);
  assert.equal(F.toReg(4294967301, 32), 5n, '超宽截到低位');
  assert.equal(F.toReg(-7, 64), 0xfffffffffffffff9n);
  assert.equal(F.toReg(-7, 8), 0xf9n);
  assert.equal(F.toReg(0, 32), 0n);
});

// ---------------------------------------------------------------------------
// 2. 接线真跑：控制器（bitcalc-ctl.js 的 createBitCalc）+ 假输入框
// ---------------------------------------------------------------------------
const { createBitCalc } = await web('tools/bitcalc-ctl.js');

// 全局 rAF 桩在文件级装一次、测完还原：每次 makeCalc 各装各的时，同一用例多次调用会互相覆盖快照，
// after 钩子按注册顺序执行、先还原的真值又被后一个快照的旧桩盖回去
const rafQueue = [];
const hadRaf = Object.prototype.hasOwnProperty.call(globalThis, 'requestAnimationFrame');
const savedRaf = globalThis.requestAnimationFrame;
const hadCaf = Object.prototype.hasOwnProperty.call(globalThis, 'cancelAnimationFrame');
const savedCaf = globalThis.cancelAnimationFrame;
globalThis.requestAnimationFrame = (fn) => { rafQueue.push(fn); return rafQueue.length; };
globalThis.cancelAnimationFrame = () => {};
test.after(() => {
  if (hadRaf) globalThis.requestAnimationFrame = savedRaf; else delete globalThis.requestAnimationFrame;
  if (hadCaf) globalThis.cancelAnimationFrame = savedCaf; else delete globalThis.cancelAnimationFrame;
});

/** 建一个计算器 + 假表达式框。build 是 createBitCalc（对照用例传改坏了的那一份）。 */
function makeCalc(bits = 32, build = createBitCalc) {
  let focused = null;
  // 够用的假元素：value 一变光标到末尾（浏览器就这样），focus / blur 可切换
  const mkEl = () => {
    const el = {
      _v: '', sel: 0,
      setSelectionRange(a) { this.sel = a; },
      get selectionStart() { return this.sel; },
      get selectionEnd() { return this.sel; },
      focus() { focused = this; },
      blur() { if (focused === this) { focused = null; } },
      setRangeText(txt, a, b) { this.value = this.value.slice(0, a) + txt + this.value.slice(b); this.sel = a + txt.length; },
    };
    Object.defineProperty(el, 'value', {
      get: () => el._v,
      set: (v) => { v = String(v); if (v !== el._v) { el._v = v; el.sel = v.length; } },
    });
    return el;
  };
  const exprInp = mkEl();
  const posts = [];
  const ctl = build({
    doc: { get activeElement() { return focused; } },
    fetch: (url, opt) => { if (opt && opt.method === 'POST') posts.push([url, JSON.parse(opt.body)]); return Promise.resolve({ json: async () => ({}) }); },
  });
  if (bits !== 32) ctl.setBits(bits);
  ctl.attachExpr(exprInp);
  exprInp.value = bits === 32 ? '0x00000000' : '0x' + '0'.repeat(bits / 4);
  ctl.syncExprFromValue(true);
  const key = (k, extra = {}) => {
    let prevented = false;
    ctl.onKeydown({ key: k, ctrlKey: false, metaKey: false, altKey: false, isComposing: false, preventDefault() { prevented = true; }, ...extra });
    return prevented;
  };
  const tap = (k) => ctl.tap(k);
  const modeBtns = ['hex', 'dec'].map((m) => ({ dataset: { bcKmode: m }, onclick: null }));
  modeBtns[0].onclick = () => ctl.setMode('hex');
  modeBtns[1].onclick = () => ctl.setMode('dec');
  return { ctl, exprInp, conn: { get value() { return ctl.get().value; }, get bits() { return ctl.get().bits; } },
    get hist() { return ctl.get().hist.map((h) => [h.expr, h.res]); }, posts, modeBtns, key, tap,
    X: { get mode() { return ctl.get().kpMode; }, doEval: () => ctl.doEval() },
    // 浏览器改了框（退格 / 粘贴 / 输入法…）后派发的 input 事件
    input(text, extra = {}) {
      exprInp.value = text;
      if (extra.cursor !== undefined) exprInp.sel = extra.cursor;
      ctl.onInput(Object.assign({}, extra));
    },
    blur() { focused = null; ctl.onBlur(); },
    flushRaf() { rafQueue.splice(0).forEach((fn) => fn()); },
  };
}

const seq = (c, keys) => keys.forEach((k) => c.key(k));

test('接线·键盘：括号算式一路敲下来，括号一闭合位格就出值', () => {
  const c = makeCalc();
  assert.equal(c.exprInp.value, '0x00000000', '打开时框就是满宽零');
  c.exprInp.focus();
  seq(c, ['(', '1', 'F', '<', '2']);
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002');
  seq(c, [')']);
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002)');
  assert.equal(c.conn.value, 0x7cn, '闭合即出值，不用按 =');
  seq(c, ['|', 'F']);
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002)|0x0000000F');
  assert.equal(c.conn.value, 0x7fn);
});

test('接线·键盘：1 后面按 ( 不动；< 按三次仍是一个 <<；别的字符拒收', () => {
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['1', '(']);
  assert.equal(c.exprInp.value, '0x00000001');
  seq(c, ['<', '<', '<', '2']);
  assert.equal(c.exprInp.value, '0x00000001<<0x00000002');
  assert.equal(c.conn.value, 4n);
  seq(c, ['x', ' ', '!']);
  assert.equal(c.exprInp.value, '0x00000001<<0x00000002', 'x、空格、! 进不来');
});

test('接线·点按键盘：与物理键盘同一套结果；÷ × − 键帽换成四则符号', () => {
  const c = makeCalc();
  ['(', '1', 'F', '<<', '2', ')', '|', 'F'].forEach(c.tap);
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002)|0x0000000F');
  assert.equal(c.conn.value, 0x7fn);
  const d = makeCalc();
  ['8', '÷', '2', '−', '1', '×', '3'].forEach(d.tap);
  assert.equal(d.exprInp.value, '0x00000008/0x00000002-0x00000001*0x00000003');
  assert.equal(d.conn.value, 1n);
});

test('接线·点按数字：并入最后一个操作数，光标被甩到开头也一样（用户实锤）', () => {
  // 点按钮时焦点跳走，光标不可信——按光标找段会改到第一段：
  // 「点 5 得到 0x00012345 而不是 0x00001234+0x00000005」（变异自检实锤：这条不测，
  // 把点按改成按光标找段，其余全绿）
  const c = makeCalc();
  ['1', '2', '3', '4', '+'].forEach(c.tap);
  c.exprInp.sel = 0;
  c.tap('5');
  assert.equal(c.exprInp.value, '0x00001234+0x00000005');
  assert.equal(c.conn.value, 0x1239n);
  // 对照：物理键盘确实按光标所在段改（光标挪到第一段里再敲）
  const d = makeCalc();
  ['1', '2', '3', '4', '+', '5'].forEach(d.tap);
  d.exprInp.sel = 4;
  d.key('9');
  assert.equal(d.exprInp.value, '0x00012349+0x00000005', '光标在第一段：改第一段，后面那段不动');
  assert.equal(d.conn.value, 0x1234en);
});

test('接线·点按 ⌫：从末尾退格，退到头值归零、框回到满宽零（光标在哪都一样）', () => {
  const c = makeCalc();
  ['1', '2', '3'].forEach(c.tap);
  assert.equal(c.conn.value, 0x123n);
  // 模拟点按钮后光标被甩到开头——老代码就是栽在这上面
  c.exprInp.sel = 0;
  c.tap('⌫');
  assert.equal(c.exprInp.value, '0x00000012');
  assert.equal(c.conn.value, 0x12n);
  c.tap('⌫'); c.tap('⌫'); c.tap('⌫');
  assert.equal(c.exprInp.value, '0x00000000', '不再出现「框空着、HEX 框还是旧值」');
  assert.equal(c.conn.value, 0n);
  // 算式一路删到空：每一步值都跟着文本走
  const d = makeCalc();
  ['(', '1', 'F', '<<', '2', ')'].forEach(d.tap);
  assert.equal(d.conn.value, 0x7cn);
  // ) → 2 退成 0 → 零占位连同 << 撤回 → F → 1 → 0 → 零占位连同 ( 撤回 = 删空：共 6 下
  const want = ['(0x0000001F<<0x00000002', '(0x0000001F<<0x00000000', '(0x0000001F', '(0x00000001', '(0x00000000', '0x00000000'];
  want.forEach((w) => { d.tap('⌫'); assert.equal(d.exprInp.value, w); });
  assert.equal(d.conn.value, 0n);
  // 值还非零的时候删空：同样归零（上面那条链删空前值已经是 0，分不出「归零」来）
  const e = makeCalc();
  ['7'].forEach(e.tap);
  assert.equal(e.conn.value, 7n);
  e.exprInp.value = '(0x00000000';               // 算不了的半截算式：值停在 7
  e.tap('⌫');
  assert.equal(e.exprInp.value, '0x00000000');
  assert.equal(e.conn.value, 0n);
});

test('接线·点按 ⌫ 在算式里：值跟着剩下的文本走', () => {
  const c = makeCalc();
  ['(', '1', 'F', '<<', '2', ')'].forEach(c.tap);
  c.tap('⌫');                                   // 去掉 )
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002');
  assert.equal(c.conn.value, 0x7cn, '括号没闭合：算不了，旧值不动');
  c.tap('⌫');                                   // 2 退掉 → 0
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000000');
  assert.equal(c.conn.value, 0x7cn, '括号还开着：照样算不了');
  c.tap('⌫');                                   // 零占位连同 << 撤回
  assert.equal(c.exprInp.value, '(0x0000001F');
  c.tap('⌫'); c.tap('⌫'); c.tap('⌫');           // 1 → 0 → 零占位连同 ( 撤回
  assert.equal(c.exprInp.value, '0x00000000');
  assert.equal(c.conn.value, 0n);
});

test('接线·点按 ±：连按两次回到原值，不会出现 --', () => {
  const c = makeCalc();
  ['1', '2'].forEach(c.tap);
  c.exprInp.sel = 0;                            // 光标不可信
  c.tap('±');
  assert.equal(c.exprInp.value, '0xFFFFFFEE');
  assert.equal(c.conn.value, 0xffffffeen);
  c.tap('±');
  assert.equal(c.exprInp.value, '0x00000012');
  assert.equal(c.conn.value, 0x12n);
  assert.ok(!c.exprInp.value.includes('--'));
  // 算式里只翻最后一个操作数
  const d = makeCalc();
  ['1', '2', '+', '5'].forEach(d.tap);
  d.tap('±');
  assert.equal(d.exprInp.value, '0x00000012+0xFFFFFFFB');
  assert.equal(d.conn.value, 0x0dn);
});

test('接线·CE：清空即归零', () => {
  const c = makeCalc();
  ['(', '1', 'F', '+'].forEach(c.tap);
  c.tap('CE');
  assert.equal(c.exprInp.value, '0x00000000');
  assert.equal(c.conn.value, 0n);
});

test('接线·物理键盘退格：光标在末尾时与点按 ⌫ 同一条路，零占位不会卡住退不动', () => {
  // 真实界面实锤：交给浏览器「删一个字符」，运算符后的零占位删掉一位立刻被补齐，
  // (0x0000001F<<0x00000000 再怎么按退格都不动
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['(', '1', 'F', '<', '2', ')']);
  const want = ['(0x0000001F<<0x00000002', '(0x0000001F<<0x00000000', '(0x0000001F', '(0x00000001', '(0x00000000', '0x00000000'];
  const vals = [0x7cn, 0x7cn, 0x7cn, 0x7cn, 0x7cn, 0n];       // 括号没闭合时旧值不动
  want.forEach((w, i) => { c.key('Backspace'); assert.equal(c.exprInp.value, w); assert.equal(c.conn.value, vals[i]); });
  // 已填的操作数：退一格 = 右移一位
  seq(c, ['1', '2', '3']);
  c.key('Backspace');
  assert.equal(c.exprInp.value, '0x00000012');
  assert.equal(c.conn.value, 0x12n);
  // 光标在中间：不拦，交给浏览器（随后派发的是 input 事件）
  const d = makeCalc();
  d.exprInp.focus();
  seq(d, ['1', '2', '+', '3']);
  d.exprInp.sel = 3;
  const prevented = d.key('Backspace');
  assert.equal(prevented, false, '中间的退格不拦');
  assert.equal(d.exprInp.value, '0x00000012+0x00000003');
  assert.equal(d.conn.value, 0x15n);
});

test('接线·退格（input 事件）：删掉的位立刻补零，删空归零', () => {
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['1', '2', '3']);
  assert.equal(c.conn.value, 0x123n);
  c.input('0x0000012');                          // 浏览器删掉末尾一位
  assert.equal(c.exprInp.value, '0x00000012');
  assert.equal(c.conn.value, 0x12n);
  c.input('');                                   // 值还是 0x12 时全选删空：必须归零
  assert.equal(c.exprInp.value, '0x00000000');
  assert.equal(c.conn.value, 0n);
  // 算式里退格：括号没闭合保持旧值，退到能算就更新
  const d = makeCalc();
  d.exprInp.focus();
  seq(d, ['(', '1', 'F', '<', '2', ')']);
  assert.equal(d.conn.value, 0x7cn);
  d.input('(0x0000001F<<0x0000000');
  assert.equal(d.exprInp.value, '(0x0000001F<<0x00000000');
  assert.equal(d.conn.value, 0x7cn, '括号还开着：算不了，旧值不动');
  d.input('(0x1<<0)');
  assert.equal(d.exprInp.value, '(0x00000001<<0x00000000)');
  assert.equal(d.conn.value, 1n, '退到能算：更新');
  // 光标在中间的改动不重写框（要保光标位置），值照样跟着算
  d.input('(0x0000001<<0x00000000', { cursor: 5 });
  assert.equal(d.exprInp.value, '(0x0000001<<0x00000000');
  assert.equal(d.conn.value, 1n, '短写法照样能算');
});

test('接线·粘贴：0b / 0o 前缀按前缀读，算式落成规范写法，超宽拒收', () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.input('0b101');
  assert.equal(c.exprInp.value, '0x00000005', '不再是 0x0000B101');
  assert.equal(c.conn.value, 5n);
  c.input('0o17');
  assert.equal(c.exprInp.value, '0x0000000F');
  assert.equal(c.conn.value, 15n);
  c.input('(0x1F << 2) | 0b101');
  assert.equal(c.exprInp.value, '(0x0000001F << 0x00000002) | 0x00000005');
  assert.equal(c.conn.value, 0x7dn);
  c.input('0x123456789');                       // 9 位：超宽
  assert.equal(c.exprInp.value, '0x0000007D', '保持旧值，框退回补零显示');
  assert.equal(c.conn.value, 0x7dn);
  c.input('0x12345678');                        // 刚好写满：收
  assert.equal(c.conn.value, 0x12345678n);
  c.input('0b12');                              // 不是二进制：算不了，原文留着，值不动
  assert.equal(c.exprInp.value, '0b12');
  assert.equal(c.conn.value, 0x12345678n);
  c.input('0o8');                               // 残缺的八进制前缀：原先被写成 0x00000000o0x00000008
  assert.equal(c.exprInp.value, '0o8');
  assert.equal(c.conn.value, 0x12345678n);
  c.input('0o');                                // 光秃秃的 0o：原先被写成 0x00000000o
  assert.equal(c.exprInp.value, '0o');
  c.input('12 34');                             // 只隔空白的两个裸数字：去空白后是一个数（与求值器同一口径）
  assert.equal(c.exprInp.value, '0x00001234');
  assert.equal(c.conn.value, 0x1234n);
  c.input('0x1F 0x2A');                         // 带前缀的只隔空白：粘起来是坏串，算不了——原文留着
  assert.equal(c.exprInp.value, '0x1F 0x2A');
  assert.equal(c.conn.value, 0x1234n);
});

test('接线·输入法组合期间不处理，组合结束那一次才收', () => {
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['1', '2']);
  c.input('1', { isComposing: true });           // 组合中的半成品
  assert.equal(c.conn.value, 0x12n);
  c.input('5', { isComposing: false });
  assert.equal(c.conn.value, 0x5n);
});

test('接线·回车：HEX 与 DEC 两模式都提交并记历史', () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.exprInp.value = '1+2';
  assert.equal(c.key('Enter'), true, '拦下默认行为');
  assert.equal(c.conn.value, 3n);
  assert.equal(c.ctl.get().res, '= 0x00000003 · 3');
  assert.deepEqual(c.hist.map((h) => h[0]), ['1+2']);
  c.ctl.setMode('dec');
  c.exprInp.value = '1.5+2';
  assert.equal(c.key('Enter'), true);
  assert.equal(c.conn.value, 3n, 'DEC 结果 3.5 向零截断进位格 3');
  assert.equal(c.hist[0][0], '1.5+2');
  assert.equal(c.posts.length, 2, '两次提交各发一次 POST /api/theme');
  assert.deepEqual(c.posts[0], ['/api/theme', { calc_history: [{ expr: '1+2', res: '= 0x00000003 · 3' }] }]);
});

test('接线·IME 组合：React 合成事件只在 nativeEvent.isComposing 上带组合标志', () => {
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['1', '2']);
  // React 合成事件的字段形态：事件对象顶层没有 isComposing，只有 nativeEvent.isComposing
  c.input('12+3');
  assert.equal(c.conn.value, 0x15n, '非组合的合成事件照常处理（对照）');
  c.input('12+', { nativeEvent: { isComposing: true } });
  assert.equal(c.conn.value, 0x15n, '组合中：不动');
  c.input('0x1234', { nativeEvent: { isComposing: false } });
  assert.equal(c.conn.value, 0x1234n, '组合结束：收下');
  c.exprInp.value = '1+2';
  const prevented = [];
  c.ctl.onKeydown({ key: 'Enter', ctrlKey: false, metaKey: false, altKey: false, nativeEvent: { isComposing: true }, preventDefault() { prevented.push(1); } });
  assert.equal(c.conn.value, 0x1234n, '组合中的回车不提交');
  assert.equal(prevented.length, 0);
});

test('接线·失焦：合法算式只补齐写法，脏串按值重写', () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.input('(0x1F<<2)');
  assert.equal(c.conn.value, 0x7cn);
  c.blur();
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002)', '算式留着，只补齐写法');
  assert.equal(c.conn.value, 0x7cn);
  c.exprInp.focus();
  c.input('0x12x');                              // 脏串
  c.blur();
  assert.equal(c.exprInp.value, '0x0000007C');
});

test('接线·DEC 模式：负数 / 超宽进寄存器取补码（边打边算、按 =、切回 HEX 三条路）', () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.modeBtns[1].onclick();                       // 切到 DEC 科学
  assert.equal(c.X.mode, 'dec');
  c.input('-7');                                 // DEC 模式走 rAF 合并
  assert.equal(c.conn.value, 0n, '还在排队');
  c.flushRaf();
  assert.equal(c.conn.value, 0xfffffff9n, '边打边算');
  c.X.doEval();                                  // 按 =（histAdd 是桩，不写盘）
  assert.equal(c.conn.value, 0xfffffff9n);
  assert.equal(c.hist[0][0], '-7');
  c.exprInp.value = '4294967301';
  c.X.doEval();
  assert.equal(c.conn.value, 5n, '超宽截到低位');
  c.exprInp.value = '-7';
  c.modeBtns[0].onclick();                       // 切回 HEX
  assert.equal(c.X.mode, 'hex');
  assert.equal(c.conn.value, 0xfffffff9n);
  assert.equal(c.exprInp.value, '0xFFFFFFF9', '不再是 0x000000-7');
});

test('接线·DEC 模式点按键盘照旧按光标插入（这次没动它）', () => {
  const c = makeCalc();
  c.modeBtns[1].onclick();
  assert.equal(c.exprInp.value, '0', '切模式：0x00000000 换成十进制写法');
  c.tap('CE');                                   // DEC 模式的 CE 只清框，不动位格
  assert.equal(c.exprInp.value, '');
  ['7', '+', '5'].forEach(c.tap);
  assert.equal(c.exprInp.value, '7+5');
  assert.equal(c.conn.value, 12n, '点按同步重算，不等下一帧');
  c.tap('⌫');
  assert.equal(c.exprInp.value, '7+');
  assert.equal(c.conn.value, 12n, '7+ 算不了：旧值不动');
  ['sqrt(', '4', ')'].forEach(c.tap);
  assert.equal(c.exprInp.value, '7+sqrt(4)');
  assert.equal(c.conn.value, 9n);
  c.tap('⌫'); c.tap('⌫');
  assert.equal(c.exprInp.value, '7+sqrt(');
  c.tap('⌫');
  assert.equal(c.exprInp.value, '7+', '多字符 token sqrt( 一步删掉');
});

// ---------------------------------------------------------------------------
// 2b. 切模式不改值：切模式是同一个值的另一种显示，寄存器的值不许动
// ---------------------------------------------------------------------------
// 64 位的值超过 2^53 时，写成十进制再读回来要过浮点，精度就没了。下面三个样本切一圈
// （HEX → DEC → HEX）回来，值都必须还是原来的
const roundTrip = (build, bits, v) => {
  const c = makeCalc(bits, build);
  c.ctl.setValue(v);
  c.modeBtns[1].onclick();                       // → DEC
  c.modeBtns[0].onclick();                       // → HEX
  return c.conn.value;
};
// 切模式时「不从框里回读」的判据，两半：框里就是当前值的写法；值被框以外的入口改过而框还没跟上（2c）
const STALE_JUDGE = 'const keepValue = ctx.exprStale || exprEl.value.trim() === shownIn(prev, st().value);';

test('接线·切模式不改值：0xFFFFFFFFFFFFFFFF 切一圈回来还是它', () => {
  const c = makeCalc(64);
  c.ctl.setValue(0xFFFFFFFFFFFFFFFFn);
  assert.equal(c.exprInp.value, '0xFFFFFFFFFFFFFFFF');
  c.modeBtns[1].onclick();                       // → DEC
  assert.equal(c.X.mode, 'dec');
  assert.equal(c.conn.value, 0xFFFFFFFFFFFFFFFFn, '切到 DEC：值不动');
  assert.equal(c.exprInp.value, '18446744073709551615', '框换成十进制写法');
  c.modeBtns[0].onclick();                       // → HEX
  assert.equal(c.X.mode, 'hex');
  assert.equal(c.conn.value, 0xFFFFFFFFFFFFFFFFn, '切回 HEX：值还是原来的');
  assert.equal(c.exprInp.value, '0xFFFFFFFFFFFFFFFF');
});

test('接线·切模式不改值：0x123456789ABCDEF0 切一圈回来还是它', () => {
  assert.equal(roundTrip(createBitCalc, 64, 0x123456789ABCDEF0n), 0x123456789ABCDEF0n);
});

test('接线·切模式不改值：2^63-1 切一圈回来还是它', () => {
  assert.equal(roundTrip(createBitCalc, 64, (1n << 63n) - 1n), (1n << 63n) - 1n);
});

test('对照：32 位、以及 64 位 2^53 以内的值切一圈回来本来就不变', () => {
  const c32 = makeCalc(32);
  c32.ctl.setValue(0xDEADBEEFn);
  c32.modeBtns[1].onclick();
  assert.equal(c32.exprInp.value, '3735928559');
  c32.modeBtns[0].onclick();
  assert.deepEqual([c32.conn.value, c32.exprInp.value], [0xDEADBEEFn, '0xDEADBEEF']);
  assert.equal(roundTrip(createBitCalc, 64, (1n << 53n) - 1n), (1n << 53n) - 1n, '2^53-1：浮点还表示得了');
});

test('接线·切模式：框里是敲出来的算式（不是值的写法）照旧结算，再换成新模式的写法', () => {
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['(', '1', 'F', '<', '2', ')', '|', 'F']);
  assert.equal(c.exprInp.value, '(0x0000001F<<0x00000002)|0x0000000F');
  c.blur();                                       // 点模式按钮之前先失焦
  c.modeBtns[1].onclick();                       // → DEC
  assert.deepEqual([c.conn.value, c.exprInp.value], [0x7fn, '127'], '算式结算成值，框换成十进制写法');
  c.modeBtns[0].onclick();                       // → HEX
  assert.deepEqual([c.conn.value, c.exprInp.value], [0x7fn, '0x0000007F']);
});

test('对照（变异）：去掉「框里就是当前值的写法时不回读」——三个样本切一圈回来都变了', async () => {
  assert.ok(CTL.includes(STALE_JUDGE), '源码里有「框里就是当前值的写法」这一判');
  // 变异体：只留「值被框外入口改过」那一半（HEX 模式下它不置位），等于切模式无条件从框里回读
  const { createBitCalc: bad } = await loadSource(CTL.replace(STALE_JUDGE, 'const keepValue = ctx.exprStale;'), 'tools/bitcalc-ctl.js');
  const samples = [0xFFFFFFFFFFFFFFFFn, 0x123456789ABCDEF0n, (1n << 63n) - 1n];
  assert.deepEqual(samples.map((v) => roundTrip(bad, 64, v)), [0n, 0x123456789ABCDF00n, 0x8000000000000000n],
    '变异体：写成十进制再读回来过了浮点——全 1 变成 0、…DEF0 变成 …DF00、2^63-1 变成 2^63');
  // 同一把尺量修复后的：都是原值
  assert.deepEqual(samples.map((v) => roundTrip(createBitCalc, 64, v)), samples);
});

// ---------------------------------------------------------------------------
// 2c. DEC 模式下框以外的入口改了值：切回 HEX 听值的
// ---------------------------------------------------------------------------
// DEC 模式的框是算式、不跟着值回写。位格 / 运算条 / 进制框改了值之后，框里留的还是旧文本；
// 切回 HEX 时它没有结算权——用户最近操作的是位格那一侧，那个值要留住
/** DEC 模式下：框里留一个算式（边打边算出 4），表达式框失焦后用 act 改值，再切回 HEX。
 *  返回 [act 之后的值, 切回 HEX 后的值, 切回 HEX 后的框]。 */
const decChangeThenHex = (build, act) => {
  const c = makeCalc(32, build);
  c.exprInp.focus();
  c.modeBtns[1].onclick();                       // → DEC：框是值的十进制写法
  c.input('3.5*1.2');                            // 框里留一个算式
  c.flushRaf();
  assert.equal(c.conn.value, 4n, '前置：算式边打边算出 4');
  c.blur();                                      // 去点框外的东西之前，表达式框先失焦
  act(c);
  const after = c.conn.value;
  c.modeBtns[0].onclick();                       // → HEX
  return [after, c.conn.value, c.exprInp.value];
};

test('接线·DEC 模式下点位格：切回 HEX 听值的，位格改出来的值不被框里的旧算式盖回', () => {
  assert.deepEqual(decChangeThenHex(createBitCalc, (c) => c.ctl.toggleBit(0)), [5n, 5n, '0x00000005'],
    '4 翻第 0 位是 5：切回 HEX 还是 5，框换成它的写法');
  // 框确实是过期的：点位格前后它都是那个算式
  const c = makeCalc();
  c.exprInp.focus();
  c.modeBtns[1].onclick();
  c.input('3.5*1.2');
  c.flushRaf();
  c.blur();
  c.ctl.toggleBit(0);
  assert.deepEqual([c.conn.value, c.exprInp.value], [5n, '3.5*1.2'], 'DEC 模式框不回写：框里还是算式');
});

test('接线·DEC 模式下别的不经框的入口（运算条、进制框、Clear、Swap）改了值，切回 HEX 同样听值的', () => {
  const cases = [
    ['运算条 OR 1', (c) => c.ctl.runOp('or', '1', ''), 5n, '0x00000005'],
    ['进制框输入 2a', (c) => c.ctl.onRadixInput(16, '2a'), 0x2an, '0x0000002A'],
    ['Clear', (c) => c.ctl.clear(), 0n, '0x00000000'],
    ['Swap', (c) => c.ctl.swap(), 0x04000000n, '0x04000000'],
  ];
  for (const [name, act, want, shown] of cases) {
    assert.deepEqual(decChangeThenHex(createBitCalc, act), [want, want, shown], name + '：值留住，框换成它的写法');
  }
});

test('接线·DEC 模式下切位宽：值被截短后切回 HEX，还是截短后的值', () => {
  const c = makeCalc(64);
  c.ctl.setValue(0xFFFFFFFFFFFFFFFFn);
  c.modeBtns[1].onclick();                       // → DEC：框是 18446744073709551615
  c.ctl.setBits(32);                             // 位宽 64 → 32：值截成低 32 位
  assert.equal(c.conn.value, 0xFFFFFFFFn);
  assert.equal(c.exprInp.value, '18446744073709551615', 'DEC 模式框不回写：还是截短前的写法');
  c.modeBtns[0].onclick();                       // → HEX
  assert.deepEqual([c.conn.value, c.exprInp.value], [0xFFFFFFFFn, '0xFFFFFFFF'], '听值的：截短后的值留住');
});

test('接线·DEC 模式：框里敲了半截算式之后又点位格，切回 HEX 听值的，半截算式丢弃', () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.modeBtns[1].onclick();                       // → DEC
  c.input('7+');                                 // 敲了一半：算不了，值不动
  c.flushRaf();
  assert.equal(c.conn.value, 0n);
  c.blur();
  c.ctl.toggleBit(0);                            // 点第 0 位：0 → 1
  c.modeBtns[0].onclick();                       // → HEX
  assert.deepEqual([c.conn.value, c.exprInp.value], [1n, '0x00000001'], '值留住；框里的 7+ 丢弃，换成值的写法');
  // 对照：没点位格的话值不动。切回 HEX 之后框照样换成值的写法——HEX 模式框跟随值（失焦的框一律回写），
  // 所以对算不了的原文，这一条钉的是行为本身；修复点在不经框的入口改值之后不拿过期文本结算，见上面两条
  const d = makeCalc();
  d.exprInp.focus();
  d.modeBtns[1].onclick();
  d.input('7+');
  d.flushRaf();
  d.blur();
  d.modeBtns[0].onclick();                       // → HEX
  assert.deepEqual([d.conn.value, d.exprInp.value], [0n, '0x00000000'], '没有位格操作：值不动');
});

/** DEC 模式：点第 0 位（0 → 1），再回到框里输入 7*6，不放开着的那一拍，直接切回 HEX。返回 [值, 框]。 */
const bitThenTypeThenHex = (build) => {
  const c = makeCalc(32, build);
  c.modeBtns[1].onclick();                       // → DEC
  c.ctl.toggleBit(0);                            // 点第 0 位：0 → 1
  c.exprInp.focus();
  c.input('7*6');                                // 回到框里输入；DEC 走 rAF 合帧，这一拍先不放
  c.modeBtns[0].onclick();                       // → HEX
  return [c.conn.value, c.exprInp.value];
};

test('接线·DEC 模式：点位格之后又回到框里输入，标记清掉，切回 HEX 照旧结算框里的新算式', async () => {
  assert.deepEqual(bitThenTypeThenHex(createBitCalc), [42n, '0x0000002A'], '结算的是框里的新算式，不是守着位格改出来的 1');
  // 变异对照：input 不清标记的话，守着的还是位格改出来的 1
  const needle = "    ctx.exprStale = false;\n    if (st().kpMode === 'hex') { hexAfterInput(); return; }";
  assert.ok(CTL.includes(needle), '源码里 input 一进来就清标记');
  const { createBitCalc: bad } = await loadSource(CTL.replace(needle, "    if (st().kpMode === 'hex') { hexAfterInput(); return; }"), 'tools/bitcalc-ctl.js');
  assert.deepEqual(bitThenTypeThenHex(bad), [1n, '0x00000001'], '变异体：框里的新算式没被结算');
});

test('接线·DEC 模式：点位格之后点进表达式框、一个字没改又点走，失焦重算跳过，位格改出来的值不被盖回', async () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.modeBtns[1].onclick();                       // → DEC
  c.input('3.5*1.2');                            // 框里留一个算式，边打边算出 4
  c.flushRaf();
  c.blur();                                      // 先离开一次：算式结算过，值是 4
  c.ctl.toggleBit(0);                            // 点第 0 位：4 → 5；框不回写，还是 3.5*1.2
  c.exprInp.focus();                             // 点进框
  c.blur();                                      // 一个字没改，又点走
  assert.deepEqual([c.conn.value, c.exprInp.value], [5n, '3.5*1.2'], '失焦重算跳过：位格改出来的 5 留住，框里的旧算式没被结算');
  c.modeBtns[0].onclick();                       // → HEX：标记没清，切模式照旧听值的
  assert.deepEqual([c.conn.value, c.exprInp.value], [5n, '0x00000005'], '失焦不清标记：切模式还是听值的');
  // 变异对照：失焦重算不跳过的话，框里的 3.5*1.2 结算成 4，把 5 盖回去
  const needle = "if (st().kpMode !== 'hex') { if (!ctx.exprStale) liveEval(); return; }";
  assert.ok(CTL.includes(needle), '源码里失焦重算看标记');
  const { createBitCalc: bad } = await loadSource(CTL.replace(needle, "if (st().kpMode !== 'hex') { liveEval(); return; }"), 'tools/bitcalc-ctl.js');
  const d = makeCalc(32, bad);
  d.exprInp.focus();
  d.modeBtns[1].onclick();
  d.input('3.5*1.2');
  d.flushRaf();
  d.blur();
  d.ctl.toggleBit(0);
  assert.equal(d.conn.value, 5n, '前置：变异体上位格照样把值改成 5');
  d.exprInp.focus();
  d.blur();
  assert.equal(d.conn.value, 4n, '变异体：失焦重算把框里的旧算式结算回去，5 被盖成 4');
});

test('对照：DEC 模式点位格之后在框里改一个字再失焦，失焦重算照旧结算框里的新算式', () => {
  const c = makeCalc();
  c.exprInp.focus();
  c.modeBtns[1].onclick();                       // → DEC
  c.input('3.5*1.2');
  c.flushRaf();
  c.blur();
  c.ctl.toggleBit(0);                            // 4 → 5，框里还是 3.5*1.2
  c.exprInp.focus();
  c.input('3.5*1.2+7');                          // 改一个字：input 清标记；DEC 走 rAF 合帧，这一拍先不放
  assert.equal(c.conn.value, 5n, '前置：还在排队，值没变');
  c.blur();                                      // 失焦重算同步跑：11.2 落进寄存器是 11
  assert.deepEqual([c.conn.value, c.exprInp.value], [11n, '3.5*1.2+7'], '结算的是框里的新算式');
  c.flushRaf();
  assert.equal(c.conn.value, 11n, '排着的那一拍补跑也是 11');
});

test('接线·DEC 模式：点位格之后用点按键盘、历史回填往框里放了算不了的东西，切回 HEX 照旧把原文留着', async () => {
  // 点按键盘与历史回填不走 input 事件，但和敲键一样是把用户的意思放进框里：标记一样清掉
  const typed = (build) => {
    const c = makeCalc(32, build);
    c.modeBtns[1].onclick();                     // → DEC
    c.ctl.toggleBit(0);                          // 点第 0 位：0 → 1
    ['7', '+'].forEach(c.tap);                   // 点按键盘：框 07+，算不了，值是 7
    c.modeBtns[0].onclick();                     // → HEX
    return [c.conn.value, c.exprInp.value];
  };
  const picked = (build) => {
    const c = makeCalc(32, build);
    c.modeBtns[1].onclick();                     // → DEC
    c.ctl.toggleBit(0);                          // 点第 0 位：0 → 1
    c.ctl.onHistPick({ expr: '0x1F<<2' });       // DEC 求值器不认 <<：原文留着，值不动
    c.modeBtns[0].onclick();                     // → HEX
    return [c.conn.value, c.exprInp.value];
  };
  assert.deepEqual(typed(createBitCalc), [7n, '07+'], '点按键盘之后：算不了的原文照旧留着');
  assert.deepEqual(picked(createBitCalc), [1n, '0x1F<<2'], '历史回填之后：回填的原文照旧留着');
  // 变异对照：点按键盘不清标记的话，切换就丢掉原文去守位格改出来的值
  const needle = "    ctx.exprStale = false;\n    if (k === 'CE') {";
  assert.ok(CTL.includes(needle), '源码里点按键盘一进来就清标记');
  const { createBitCalc: bad } = await loadSource(CTL.replace(needle, "    if (k === 'CE') {"), 'tools/bitcalc-ctl.js');
  assert.deepEqual(typed(bad), [7n, '0x00000007'], '变异体：框里的 07+ 被换成值的写法');
});

test('对照（变异）：去掉「值被框外入口改过就不结算框」——改出来的值全被框里的旧算式盖回 4', async () => {
  assert.ok(CTL.includes(STALE_JUDGE), '源码里有这一判');
  // 变异体：只留「框里就是当前值的写法」那一半，标记置了也没人读
  const { createBitCalc: bad } = await loadSource(CTL.replace(STALE_JUDGE,
    'const keepValue = exprEl.value.trim() === shownIn(prev, st().value);'), 'tools/bitcalc-ctl.js');
  const acts = [
    ['位格', (c) => c.ctl.toggleBit(0), 5n],
    ['运算条', (c) => c.ctl.runOp('or', '1', ''), 5n],
    ['进制框', (c) => c.ctl.onRadixInput(16, '2a'), 0x2an],
    ['Clear', (c) => c.ctl.clear(), 0n],
    ['Swap', (c) => c.ctl.swap(), 0x04000000n],
  ];
  for (const [name, act, want] of acts) {
    assert.deepEqual(decChangeThenHex(bad, act), [want, 4n, '0x00000004'], name + '：框里的 3.5*1.2 结算成 4，把改出来的值盖回去');
  }
  // 位宽截短：变异体上框里的 18446744073709551615 过了浮点再截到 32 位，成了 0
  const m = makeCalc(64, bad);
  m.ctl.setValue(0xFFFFFFFFFFFFFFFFn);
  m.modeBtns[1].onclick();
  m.ctl.setBits(32);
  m.modeBtns[0].onclick();
  assert.deepEqual([m.conn.value, m.exprInp.value], [0n, '0x00000000'], '位宽：截短后的 0xFFFFFFFF 被盖成 0');
});

test('对照：HEX 模式点位格框跟着回写，之后框里敲算式再切到 DEC 照旧结算——「听值的」不掺和 HEX', () => {
  const c = makeCalc();
  c.exprInp.focus();
  seq(c, ['(', '1', 'F', '<', '2', ')']);        // 0x7C；框里是算式
  c.blur();
  c.ctl.toggleBit(0);                            // 0x7C → 0x7D
  assert.deepEqual([c.conn.value, c.exprInp.value], [0x7dn, '0x0000007D'], 'HEX 模式：值改了，框跟着回写成值的写法');
  c.exprInp.focus();
  seq(c, ['|', '2']);                            // 框：0x0000007D|0x00000002 = 0x7F
  c.blur();
  c.modeBtns[1].onclick();                       // → DEC
  assert.deepEqual([c.conn.value, c.exprInp.value], [0x7fn, '127'], '框里的算式照旧结算');
});

test('关标签时卸载 React 根：登记的钩子真的去 unmount（行为，不看源码长什么样）', () => {
  // 卸载组件即断开位格的 ResizeObserver 与挂在 DOM 上的监听；不卸载的话根连同它盯着的 DOM 留在内存里
  const a = SRC_JSX.indexOf('\naddTabDisposed((conn) => {');
  const b = SRC_JSX.indexOf('\n});\n', a);
  assert.ok(a >= 0 && b > a, '模块顶层应有一句 addTabDisposed 登记');
  const hooks = [];
  new Function('addTabDisposed', SRC_JSX.slice(a + 1, b + 4))((fn) => hooks.push(fn));
  assert.equal(hooks.length, 1);
  const hook = hooks[0];
  let calls = 0;
  const conn = { _bcRoot: { unmount() { calls++; } } };
  hook(conn);
  assert.equal(calls, 1, '钩子要调到根的 unmount');
  assert.equal(conn._bcRoot, null, '引用要放掉');
  hook({});
  hook({ _bcRoot: null, hashFile() {} });        // 没有根（别的类型的标签）：不抛
  const dying = { _bcRoot: { unmount() { throw new Error('已经断开'); } } };
  hook(dying);                                   // unmount 抛错也不许影响关标签
  assert.equal(dying._bcRoot, null);
  // 根确实挂在 conn 上（创建那一处只能看源码）
  assert.match(SRC_JSX, /const root = createRoot\(wrap\);/);
  assert.match(SRC_JSX, /conn\._bcRoot = root;/);
});

test('接线守卫：提示语、回填、出口这些在假 DOM 里跑不到的', () => {
  // 对外只导出入口：求值函数没有模块外的消费者（测试都是切标记段跑），不扩大模块表面
  assert.match(SRC_JSX, /\nexport \{ buildBitCalcTab \};\s*$/);
  // 提示语只有 EXPR_PH 一份（控制器里），组件按模式取；组件里不写死静态提示语
  assert.equal((CTL.match(/表达式：如/g) || []).length, 1);
  assert.match(SRC_JSX, /placeholder=\{exprPlaceholder\}/);
  assert.ok(!/data-bc-expr placeholder=/.test(SRC_JSX), '组件里不该有静态提示语');
  // 历史回填后重算（先按当前位宽规范化，再 liveEval）
  const h = CTL.slice(CTL.indexOf('const onHistPick = (item) => {'), CTL.indexOf('// 启动拉取历史'));
  assert.match(h, /_bcHexNorm\(exprEl\.value, st\(\)\.bits\)/);
  assert.match(h, /\n    liveEval\(\);\n  \};\n/);
  // 小数域 → 整数域只有 _bcToReg 一个出口：按 =、边打边算、模式切换三处
  assert.equal((SRC.match(/BigInt\(Math\.trunc\(/g) || []).length, 1);
  assert.equal((CTL.match(/_bcToReg\(/g) || []).length, 3);
  // 旧的「整框规范化后尾接运算符 + 占位」「按光标找数字插负号」不许回潮
  assert.ok(!/normalizeHexInPlace|normalizeHexText|ZERO_W|hexTokens|currentOperandSpan|lastOperandSpan/.test(SRC + CTL + SRC_JSX));
  // 纯函数段不碰 DOM
  assert.ok(!/\bexprInp\b|\bdocument\b|\bconn\b|\brender\b/.test(cut(SRC, 'bit-calc-hex')), 'bit-calc-hex 段应保持纯净');
  // 键盘与点按的运算符分支都走 hexInsert；点按的 ÷ × − << >> 走 HEX_KEY
  assert.match(CTL, /if \(\/\[\+\\-\*\/%&\|\^~<>\(\)\]\/\.test\(e\.key\)\) \{ e\.preventDefault\(\); hexInsert\(e\.key\); return; \}/);
  // 字符集合里必须带 < >：漏了它们，点按键盘的 << >> 就完全无效
  assert.match(CTL, /if \(\/\^\[\+\\-\*\/%&\|\^~<>\(\)\]\$\/\.test\(key\)\) hexInsert\(key\);/);
  // 物理键盘退格（光标在末尾）与点按 ⌫ 同一条路
  assert.match(CTL, /if \(st\(\)\.kpMode === 'hex' && e\.key === 'Backspace'\n\s+&& exprEl\.selectionStart === exprEl\.value\.length && exprEl\.selectionEnd === exprEl\.value\.length\) \{\n\s+e\.preventDefault\(\);\n\s+const next = _bcHexBack\(exprEl\.value, bits\);\n(?:[^\n]*\n)*?\s*hexAfterInput\(\);/);
  assert.match(CTL, /export const HEX_KEY = \{ '÷': '\/', '×': '\*', '−': '-', '<<': '<', '>>': '>' \};/);
  // 点按 ⌫ / ± 在 HEX 模式不依赖光标
  const tapBody = CTL.slice(CTL.indexOf('const tap = (k) => {'), CTL.indexOf('const onHistPick'));
  assert.match(tapBody, /const next = _bcHexBack\(exprEl\.value, st\(\)\.bits\);\n(?:[^\n]*\n)*?\s*hexAfterInput\(\);/);
  assert.match(tapBody, /const next = _bcHexFlip\(exprEl\.value, st\(\)\.bits\);/);
  assert.ok(!tapBody.includes('liveQueue'), '点按键盘同步重算，不等下一帧');
  // input 事件：组合期间不处理（原生事件看 isComposing，React 合成事件看 nativeEvent），HEX 模式统一收口到 hexAfterInput
  assert.match(CTL, /const composing = \(e\) => !!\(e && \(e\.isComposing \|\| \(e\.nativeEvent && e\.nativeEvent\.isComposing\)\)\);/);
  assert.match(CTL, /const onInput = \(e\) => \{\n    if \(composing\(e\)\) return;/);
  assert.match(CTL, /if \(st\(\)\.kpMode === 'hex'\) \{ hexAfterInput\(\); return; \}/);
  // 原生 rAF 退役：一帧合帧走 core/raf.js 的 rafSlot
  const hashSrc = read('web/js/tools/bit-calc-hash.js');
  assert.ok(!/requestAnimationFrame/.test(CTL + SRC_JSX + hashSrc), '不许再用原生 rAF');
});

test('提示语里的例子照着敲得出来（文案不许许诺做不到的事）', () => {
  const m = /hex: '[^']*如 ([^；]+)；/.exec(CTL);
  assert.ok(m, 'exprPh.hex 里应有一个「如 …；」的例子');
  const keys = [];
  for (const ch of m[1]) {
    if (ch === '<' || ch === '>') keys.push(ch, ch);     // 单个 < > 就是一整个移位符
    else if (ch !== ' ') keys.push(ch);
  }
  const text = typed(32, keys);
  assert.equal(tryEval(text), 0x7fn, m[1] + ' → ' + text);
  assert.match(cut(SRC, 'bit-calc-hex'), /0\[bB\]\[01\]\+/);             // 粘贴认 0b
  assert.match(cut(SRC, 'bit-calc-hex'), /0\[oO\]\[0-7\]\+/);            // 粘贴认 0o
});
