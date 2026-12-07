// ============================================================
// 程序员计算器（仿 Marvell Register Analyzer + 计算器合体）
// - 位宽 8/16/32/64 可选，BigInt 精确计算（64 位也零溢出）
// - 逐位格：点击翻转 0/1，按字节分 8 组着色（分域辨识）
// - 整值输入：Hex/Dec/Oct 三进制，实时联动位格
// - 位运算：AND OR XOR NOT << >>（带位数）字节序 Swap Clear
// - 表达式计算器：支持 0x 前缀 hex、二进制 0b、按位运算符、加减乘除
//   括号优先级（递归下降解析，纯前端零依赖——流畅守则：闲置零开销）
// ============================================================

// ---- 表达式解析（递归下降）：+ - * / % () & | ^ << >> ~ 一元 -
// 字面量支持 0x 0X(hex) 0b 0B(bin) 0o 0O(oct) 与纯 dec
import { ICO16 } from '../core/icons.js';
import { connections, esc, showBanner, tabs, termArea } from '../core/util.js';
import { _initTabDrag, addTabDisposed, switchTab, tabClose } from '../core/tabs.js';
import { refreshSidebar } from '../term/sidebar.js';
// 关 tab 时断开位格的尺寸观察（见 buildBitCalcTab 里的 conn._bcRo）：不断开的话
// observer 连同它盯着的整棵位格 DOM、conn 闭包一起留在内存里，开关一次积一份
addTabDisposed((conn) => {
  if (conn && conn._bcRo) { try { conn._bcRo.disconnect(); } catch (_) {} conn._bcRo = null; }
});
/**
 * 整数表达式求值。
 *
 * `radix` 是**当前模式的主进制**（2026-12-07 用户令：「16进制要全16进制！10进制全10进制」）。
 * HEX 模式下裸数字一律按 16 进制读——`88` 就是 0x88，不是十进制 88（原实现只对
 * 「含 a-f 字母」的字面量按 hex，纯数字走十进制，用户实锤：HEX 模式敲 88 得到
 * 0x58）。DEC 模式反过来：数字按十进制，**A–F 直接报错**——不静默当成 hex，
 * 那样用户看不出自己敲的是哪个进制。
 *
 * **显式前缀永远优先**（0x / 0b / 0o）：HEX 模式下想写十进制就写 `0x` 之外的形式
 * 得靠这个例外——`(0x1F << 2) | 0b101` 这类既有写法一个都不能坏。
 */
// <bit-calc-int>
function _bcEvalExpr(src, bits, radix) {
  radix = radix === 16 ? 16 : 10;
  const MASK = (1n << BigInt(bits)) - 1n;
  let i = 0;
  // 粘贴归一（用户实锤）：Office/网页复制把 - 换成 U+2212 −、* 换 ×、/ 换 ÷，
  // 键帽 KP_TOK 早有同款映射，手输路径收敛一致
  const s = src.replace(/\s+/g, '').replace(/−/g, '-').replace(/×/g, '*').replace(/÷/g, '/');
  if (!s) throw new Error('空表达式');
  const peek = () => s[i];
  const _sx = (v) => BigInt.asIntN(bits, v);   // 补码解读（除法/取模/右移用有符号语义）
  function parsePrimary() {
    // 括号必须走顶层 parseOr——括号内含 | ^ & << >> 是常态（placeholder 自家
    // 示例就是 (0x1F << 2) | 0b101）。旧代码调 parseAdd，重排优先级后
    // parseAdd 不再经过位运算层，括号内位运算全报"括号不匹配"（对抗审查实锤）
    if (peek() === '(') { i++; const v = parseOr(); if (peek() !== ')') throw new Error('括号不匹配'); i++; return v; }
    if (peek() === '~') { i++; return ~parsePrimary() & MASK; }
    if (peek() === '-' && (i + 1 < s.length)) { i++; return (-parsePrimary()) & MASK; }
    if (peek() === '+' && (i + 1 < s.length)) { i++; return parsePrimary() & MASK; }   // 一元 +（2 + +3 之前崩）
    // 字面量：显式前缀永远优先；无前缀的按当前模式的主进制读。
    //
    // 交替顺序不能动（`1F` 不许被截成 `1`）：**hex/oct/bin 在前、dec 在后**。
    //  · 主进制 16：`[0-9a-f]+` 一个分支吃掉全部（含纯数字），88 → 0x88
    //  · 主进制 10：`[0-9]+` 只吃数字；`A–F` 落到 goods 分支之外 → 报错，
    //    不静默当成十六进制（用户看不出自己敲的是哪个进制）
    const m = radix === 16
      ? /^0[xX][0-9a-fA-F]+|^0[bB][01]+|^0[oO][0-7]+|^[0-9a-fA-F]+/.exec(s.slice(i))
      : /^0[xX][0-9a-fA-F]+|^0[bB][01]+|^0[oO][0-7]+|^[0-9]+/.exec(s.slice(i));
    if (!m) throw new Error('无法识别: ' + (s.slice(i, i + 8) || '(结尾)'));
    i += m[0].length;
    const tok = m[0];
    if (/^0[xX]/.test(tok)) return BigInt(tok) & MASK;
    if (/^0[bB]/.test(tok)) return BigInt(tok) & MASK;
    if (/^0[oO]/.test(tok)) return BigInt(tok) & MASK;
    // 无前缀：主进制 16 时含字母的按 hex、纯数字也按 hex（同一个分支）；
    // 主进制 10 时走到这里的只可能是纯数字（含字母的上面的正则就不匹配）
    return (radix === 16 ? BigInt('0x' + tok) : BigInt(tok)) & MASK;
  }
  // 优先级（低→高）：| → ^ → & → << >> → + - → * / % → 一元/字面量
  // C 语言同款（Windows 程序员计算器同款）。初版把位运算放得比加减还高
  // ——1&2+3 算成 (1&2)+3=3，C 语义是 1&(2+3)=1，结果错误级别，用户实锤严查。
  // 1<<3+1 此后按 C 语义 = 1<<(3+1) = 16。
  function parseMul() {
    let v = parsePrimary();
    while (peek() === '*' || peek() === '/' || peek() === '%') {
      const op = s[i++];
      const r = parsePrimary();
      if ((op === '/' || op === '%') && r === 0n) throw new Error('除零');
      // 有符号语义（Windows 程序员计算器同款）：-5/3 = -1 不是无符号大数
      if (op === '*') v = (v * r) & MASK;
      else if (op === '/') v = BigInt.asUintN(bits, BigInt(_sx(v) / _sx(r)));
      else v = BigInt.asUintN(bits, BigInt(_sx(v) % _sx(r)));
    }
    return v;
  }
  function parseAdd() {
    let v = parseMul();
    while (peek() === '+' || peek() === '-') {
      const op = s[i++];
      const r = parseMul();
      v = op === '+' ? (v + r) & MASK : (v - r) & MASK;
    }
    return v;
  }
  function parseShift() {
    let v = parseAdd();
    // << >> 合成一个循环：旧版两个独立 while，>> 在前时（8>>1<<2）后者
    // 无人消费报"多余字符"（对抗审查实锤）
    while ((s[i] === '<' && s[i+1] === '<') || (s[i] === '>' && s[i+1] === '>')) {
      const right = s[i] === '>';
      i += 2; const n = parseAdd();
      if (n < 0n || n > 1024n) throw new Error('移位位数无效');
      if (n >= BigInt(bits)) { v = 0n; continue; }
      if (right) {
        // 算术右移（Windows 程序员计算器同款有符号语义）：负数 wrap 形态
        // 高位补 1，不是逻辑右移高位补 0（-8>>1 该是 FFFFFFFC 不是 7FFFFFFC）
        if ((v >> BigInt(bits - 1)) & 1n) v = (v >> n) | (((1n << n) - 1n) << (BigInt(bits) - n));
        else v >>= n;
      } else v = (v << n) & MASK;
    }
    return v;
  }
  function parseAnd() { let v = parseShift(); while (peek() === '&') { i++; v &= parseShift(); } return v; }
  function parseXor() { let v = parseAnd(); while (peek() === '^') { i++; v ^= parseAnd(); } return v; }
  function parseOr() { let v = parseXor(); while (peek() === '|') { i++; v |= parseXor(); } return v; }
  const v = parseOr();
  if (i < s.length) throw new Error('多余字符: ' + s.slice(i, i + 8));
  return v;
}

// 单数字面量解析：0x/0b/0o 前缀、纯十进制、裸 hex（含字母如 AA——键盘 A–F
// 键按出来就该能算）→ BigInt（操作数框用）。
//
// **主进制参数**（2026-12-07 用户令「16进制要全16进制」）：HEX 模式下操作数框里
// 敲 `88` 就是 0x88。原实现无条件把纯数字按十进制读，于是 `AND 88` 在 HEX 模式
// 下算的是十进制 88——和表达式栏同一个毛病。显式前缀仍然优先。
function _bcParseNum(t, radix) {
  t = String(t).trim().toLowerCase();
  if (/^0x[0-9a-f]+$/.test(t) || /^0b[01]+$/.test(t) || /^0o[0-7]+$/.test(t))
    return BigInt(t);
  const neg = t.startsWith('-');
  let body = neg ? t.slice(1) : t;
  const pre = radix === 16 ? '0x' : '';
  if (/^[0-9a-f]+$/.test(body) && (radix === 16 || /^[0-9]+$/.test(body))) {
    const v = BigInt(pre + body);
    return neg ? -v : v;
  }
  throw new Error(t || '(空)');
}

// </bit-calc-int>

// <bit-calc-hex>
// ---- HEX 模式下表达式框的文本规则（纯函数，不碰 DOM）----
// 框在 HEX 模式下是「位宽定宽的寄存器」，也能拼算式（用户令 2026-12-07：敲数字
// 左移并入、写满拒收、运算符后补满宽 0x00000000 占位、「加减乘除取模后面的也要
// 有 16 进制占位」）。规范形态：每个操作数都是 `0x` + 满宽（bits/4 位）大写十六
// 进制，运算符、括号、~ 紧贴接线、不留空格。
//
// 键盘与点按键盘走**同一套**规则（2026-12-07 审计实锤：分两套时键盘的 `1(` 残留
// 寄存器值、`<` 每按一次补一个占位 `<<` 永远拼不出来；点按的括号被数字键顶走、
// 点按 `<<` 插到了光标处）。

/** 满宽零占位。 */
const _bcZeroW = (bits) => '0x' + '0'.repeat(bits / 4);

/** 一个切好的字面量 → `0x` + 满宽大写十六进制（超出位宽的截到低位，求值器同样截）。 */
function _bcHexTok(tok, bits) {
  const v = /^(0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+)$/.test(tok) ? BigInt(tok.toLowerCase()) : BigInt('0x' + tok);
  return '0x' + BigInt.asUintN(bits, v).toString(16).toUpperCase().padStart(bits / 4, '0');
}

/** 规范化写法：操作数统一成 `0x` + 满宽大写十六进制。0x/0b/0o 前缀按前缀读、裸数字
 *  按十六进制——切分顺序与 _bcEvalExpr 主进制 16 的字面量正则完全一致。粘贴、输入法、
 *  退格、历史回填进来的 `0b101` 原先被当成裸十六进制 B101（审计实锤）。
 *
 *  **规范化不改变「能不能算」**：逐个字面量扫描，字面量之间与首尾只允许出现运算符、
 *  括号、空白（− × ÷ 求值器认，这里也认）；两个相邻的字面量之间必须隔着运算符或括号。
 *  不满足就整个原样返回——那是求值器本来就报错的输入，宁可留着用户的原文，也不写出
 *  一串更怪的坏串：
 *    · `0o8` `0o`：残缺的八进制前缀切出来是 `0` + `o` + `8`（原先写成 `0x00000000o0x…`）
 *    · `0b`：光秃秃的 0b 被裸数字分支整个吃掉，而求值器对它报错
 *    · `0b12`：切成 `0b1` 与 `2` 两个紧贴的字面量
 *    · `12 34`：只隔空白的两个字面量——求值器先去空白，在它那里是一个数 0x1234 */
function _bcHexNorm(src, bits) {
  const s = String(src);
  const onlyOps = (t) => /^[+\-*/%&|^~<>()\s−×÷]*$/.test(t);
  const re = /0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|[0-9a-fA-F]+/g;
  let out = '', last = 0, seen = false, ok = true, m;
  while (ok && (m = re.exec(s))) {
    const gap = s.slice(last, m.index);
    if (!onlyOps(gap) || (seen && gap.trim() === '') || /^0[bB]$/.test(m[0])) ok = false;
    out += gap + _bcHexTok(m[0], bits);
    last = m.index + m[0].length;
    seen = true;
  }
  if (!ok) return s;
  const tail = s.slice(last);
  return onlyOps(tail) ? out + tail : s;
}

/** 整框就是一个操作数（寄存器态）。 */
const _bcHexIsPlain = (text) => /^0[xX][0-9a-fA-F]+$/.test(text);

/**
 * 往算式末尾接一个运算符 / 括号 / ~。返回新文本；返回 null = 这个按键在这里没有
 * 意义，拒收（框和值都不动，与「写满拒收」同一个态度）。
 *
 *   二元运算符 + - * / % & | ^  接到末尾操作数 / 右括号之后，后面跟一个满宽零占位
 *   < >                          一个键就是一整个 << >>（同样带占位）。右操作数还是
 *                                空占位时再按同一个键不重复追加——习惯性按两次 <<
 *                                的人得到的仍是一个 <<
 *   (                            从空处开始：空寄存器、或一个还没填的占位。已有
 *                                数字时拒收：`1(` 没有意义，包住它又会让人接着敲的
 *                                数字并进那个数里
 *   )                            有未闭合的括号、且末尾是操作数 / 右括号时闭合；
 *                                闭合后不补占位（括号整体就是一个操作数）
 *   ~                            对当前寄存器取反；或把末尾的空占位换成 ~0x0…
 */
function _bcHexInsert(text, key, bits) {
  const t = String(text).replace(/\s+$/, '');
  const Z = _bcZeroW(bits);
  // 末尾操作数 token，以及它前面的那一段
  const mTok = /(0[xX][0-9a-fA-F]+)$/.exec(t);
  const tok = mTok ? mTok[1] : '';
  const head = mTok ? t.slice(0, mTok.index) : t;
  const isZero = !!tok && /^0[xX]0*$/.test(tok);
  // 空框 = 空寄存器（位格归零后框被回写成满宽零，这里只是不依赖那一步）
  const empty = t === '';
  // 待填占位：末尾操作数是零，且它前面是行首 / 二元运算符 / ( / ~
  const pending = empty || (isZero && (head === '' || /(<<|>>|[+\-*/%&|^(~])$/.test(head)));
  const lastIsOperand = empty || !!mTok || /\)$/.test(t);
  if (key === '(') return pending ? head + '(' + Z : null;
  if (key === '~') return _bcHexIsPlain(t) ? '~' + t : (pending ? head + '~' + Z : null);
  if (key === ')') {
    const opens = t.split('(').length - t.split(')').length;   // 未闭合的括号数
    return (opens > 0 && lastIsOperand) ? t + ')' : null;
  }
  if (key === '<' || key === '>') {
    const op = key + key;
    if (isZero && head.endsWith(op)) return null;
    return lastIsOperand ? t + op + Z : null;
  }
  if (/^[+\-*/%&|^]$/.test(key)) return lastIsOperand ? t + key + Z : null;
  return null;
}

/**
 * 敲一位十六进制数字：左移并入光标所在的操作数段（点按键盘传 'last' 取最后一段
 * ——点按钮时焦点会跳走，光标不可信）。光标不在任何段里（如 `1+` 后面）就在光标
 * 处新起一段。写满拒收：返回 {full: true}，框和值都不动。
 */
function _bcHexPush(text, ch, bits, pos) {
  const toks = [];
  const re = /(0[xX])?([0-9a-fA-F]+)/g;
  let m;
  while ((m = re.exec(text))) toks.push({ start: m.index, end: m.index + m[0].length, body: m[2] });
  let span = null;
  if (pos === 'last') span = toks.length ? toks[toks.length - 1] : null;
  // 光标落在某一段的范围内（含它的末尾位置 pos === end）就算那一段——接着敲是继续
  // 往后打。规范文本里两段之间必隔着运算符 / 括号，光标不会同时落在两段上
  else for (const t of toks) if (pos >= t.start && pos <= t.end) span = t;
  if (!span) {
    const at = pos === 'last' ? text.length : pos;
    span = { start: at, end: at, body: '' };
  }
  const body = span.body.replace(/^0+(?=[0-9a-fA-F])/, '');
  const next = ((body ? BigInt('0x' + body) : 0n) << 4n) | BigInt(parseInt(ch, 16));
  if (next > (1n << BigInt(bits)) - 1n) return { full: true };
  const tok = '0x' + next.toString(16).toUpperCase().padStart(bits / 4, '0');
  return { text: text.slice(0, span.start) + tok + text.slice(span.end), end: span.start + tok.length, value: next };
}

/** 点按 ⌫（HEX 模式，光标在末尾时的物理键盘退格也走它）：撤回末尾一个按键的效果，
 *  不看光标（点按钮后光标不可信）。
 *   · 末尾是还没填的零占位 → 连同紧挨着它的运算符 / ( / ~ 一起撤回（那正是上一次
 *     按键插进来的 `+0x00000000`）；空寄存器的零退不动
 *   · 其余：删末尾一个单元（整个 << >>、或一个字符），再把写法补齐成满宽——
 *     `0x…02` 退一格 = 右移一位十六进制，与物理键盘退格同效
 *  返回 '' = 删空。 */
function _bcHexBack(text, bits) {
  // 先把写法补齐再判断：残缺的、或位宽刚切换的（64 位的 16 个零）零占位都先落成当前
  // 位宽的满宽形态，下面认「零占位」就只认这一种——不用再去猜几个零算占位
  const t = _bcHexNorm(String(text).replace(/\s+$/, ''), bits);
  if (!t) return '';
  const z = /(<<|>>|[+\-*/%&|^(~])?0[xX]0+$/.exec(t);
  if (z) return z[1] ? _bcHexNorm(t.slice(0, z.index), bits) : t;
  const m = /(<<|>>|.)$/.exec(t);
  return _bcHexNorm(t.slice(0, t.length - m[1].length).replace(/0[xX]$/, ''), bits);
}

/** 点按 ±（HEX 模式）：翻转末尾操作数的符号（取位宽补码），不插负号、不看光标。
 *  末尾不是操作数 → null（不动）。 */
function _bcHexFlip(text, bits) {
  const m = /(0[xX][0-9a-fA-F]+)(\s*)$/.exec(String(text));
  if (!m) return null;
  const v = BigInt.asUintN(bits, -BigInt(m[1].toLowerCase()));
  return String(text).slice(0, m.index) + '0x' + v.toString(16).toUpperCase().padStart(bits / 4, '0') + m[2];
}

/** 小数域 → 整数域寄存器（按 = 、模式切换、边打边算三处共用）：向零截断后取位宽
 *  补码——负数、超宽都落进 0..2^bits-1。寄存器永远存无符号值；原先直接存截断后的
 *  负 BigInt，-7 让进制框显示成 `000000-7`（审计实锤）。 */
function _bcToReg(f, bits) { return BigInt.asUintN(bits, BigInt(Math.trunc(f))); }
// </bit-calc-hex>

// ---- 浮点表达式（DEC 科学模式）：小数点、^ 乘方、sqrt/log/ln 函数、0x 前缀 ----
// 与整数版平行的一条求值链（程序员整数/科学小数分开算，互不掺和）
// <bit-calc-float>
function _bcEvalExprF(src) {
  let i = 0;
  const s = src.replace(/\s+/g, '');
  if (!s) throw new Error('空表达式');
  function parsePrimary() {
    const rest = s.slice(i);
    if (rest[0] === '(') { i++; const v = parseAdd(); if (s[i] !== ')') throw new Error('括号不匹配'); i++; return v; }
    const fn = /^(sqrt|log|ln|abs)\(/.exec(rest);
    if (fn) {
      i += fn[0].length;
      const v = parseAdd();
      if (s[i] !== ')') throw new Error('括号不匹配'); i++;
      return fn[1] === 'sqrt' ? Math.sqrt(v) : fn[1] === 'log' ? Math.log10(v)
           : fn[1] === 'abs' ? Math.abs(v) : Math.log(v);
    }
    // 1/x 特判已删：旧 startsWith('1/') 对任意位置的 1/ 生效，连按 1/x
    // 两次拼出 1/1/2 报"无法识别"（对抗审查实锤）。1/x 键改插 '1/('，
    // 普通除法链天然处理 1/(...) 与 1/2，零特判
    const m = /^(0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)/.exec(rest);
    if (!m) throw new Error('无法识别: ' + (rest.slice(0, 8) || '(结尾)'));
    i += m[0].length;
    return /^0[xXbBoO]/.test(m[0]) ? Number(BigInt(m[0])) : Number(m[0]);
  }
  function parseUnary() { if (s[i] === '-') { i++; return -parseUnary(); } if (s[i] === '+') { i++; return parseUnary(); } return parsePrimary(); }
  function parsePow() { const v = parseUnary(); if (s[i] === '^') { i++; return Math.pow(v, parsePow()); } return v; }   // 乘方右结合
  function parseMul() {
    let v = parsePow();
    while (s[i] === '*' || s[i] === '/' || s[i] === '%') {
      const op = s[i++]; const r = parsePow();
      if ((op === '/' || op === '%') && r === 0) throw new Error('除零');
      v = op === '*' ? v * r : op === '/' ? v / r : v % r;
    }
    return v;
  }
  function parseAdd() {
    let v = parseMul();
    while (s[i] === '+' || s[i] === '-') { const op = s[i++]; const r = parseMul(); v = op === '+' ? v + r : v - r; }
    return v;
  }
  const v = parseAdd();
  if (i < s.length) throw new Error('多余字符: ' + s.slice(i, i + 8));
  return v;
}

// 无前缀按进制构造 BigInt：给 '0b'/'0o' 前缀再 BigInt()——按进制构造
// 不经过浮点（parseInt 是浮点解析，>2^53 丢精度，计算正确性红线）
function _bcParseRadix(t, radix) {
  const pre = radix === 16 ? '0x' : radix === 2 ? '0b' : radix === 8 ? '0o' : '';
  return BigInt(pre + t);
}
// </bit-calc-float>

// ---- tab 构建（模式同 hex-viewer：tab + term-area wrap + connections 表）----
function buildBitCalcTab() {
  // 单例：已开就激活（计算器一个就够，不堆 tab）
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'bitcalc') { switchTab(pid); return; }
  }
  const portId = 'bitcalc:' + Date.now();
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${ICO16.calc}</span><span class="label">程序员计算器</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => { if (e.target.classList.contains('close')) { e.stopPropagation(); tabClose(portId); return; } switchTab(portId); };

  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  wrap.innerHTML = `
    <div class="editor">
      <div class="log-viewer-toolbar">
        <select name="bc_bits" class="lv-btn" data-bc-bits title="寄存器位宽">
          <option value="8">8 位</option>
          <option value="16">16 位</option>
          <option value="32" selected>32 位</option>
          <option value="64">64 位</option>
        </select>
        <button class="lv-btn" data-bc-act="swap" title="字节序交换（大小端互换，仿 Marvell Swap）">⇄ Swap</button>
        <button class="lv-btn" data-bc-act="clear" title="清零（仿 Marvell Clear）">Clear</button>
        <span class="lv-info" data-bc-info></span>
      </div>
      <div class="bc-body">
        <!-- 位格区：按字节分组着色（分域辨识，仿 Marvell 8 组位号） -->
        <div class="bc-bits" data-bc-bits-grid></div>
        <!-- 整值三进制显示/输入（仿 Marvell Hex/Dec/Oct 单选 + MSB 输入框） -->
        <div class="bc-values">
          <label class="bc-vrow">HEX <input autocomplete="off" data-bc-v="16" spellcheck="false" name="hg_bc_v"></label>
          <label class="bc-vrow">DEC <input autocomplete="off" data-bc-v="10" spellcheck="false" name="hg_bc_v"></label>
          <label class="bc-vrow">OCT <input autocomplete="off" data-bc-v="8" spellcheck="false" name="hg_bc_v"></label>
          <label class="bc-vrow">BIN <input autocomplete="off" data-bc-v="2" spellcheck="false" name="hg_bc_v"></label>
        </div>
        <!-- 位运算速算：对当前值直接施加（带可选第二操作数） -->
        <div class="bc-opbar">
          <input autocomplete="off" class="bc-op2" data-bc-op2 placeholder="操作数（按当前模式的主进制：HEX 模式 88 = 0x88）" spellcheck="false" name="hg_bc_op2">
          <button class="lv-btn" data-bc-op="and">AND</button>
          <button class="lv-btn" data-bc-op="or">OR</button>
          <button class="lv-btn" data-bc-op="xor">XOR</button>
          <button class="lv-btn" data-bc-op="not">NOT</button>
          <button class="lv-btn" data-bc-op="shl" title="左移（右侧「位数」框的位数）"><<</button>
          <button class="lv-btn" data-bc-op="shr" title="右移（右侧「位数」框的位数）">>></button>
          <span class="bc-shift-n"><input autocomplete="off" data-bc-shiftn value="1" style="width:34px" name="hg_bc_shiftn"> 位</span>
        </div>
        <!-- 表达式计算器：完整运算（+ - * / % & | ^ ~ << >> 括号） -->
        <div class="bc-calc">
          <!-- 提示语不写在这里：由 buildBitCalcTab 按键盘模式设（exprPh，只有那一份） -->
          <input autocomplete="off" class="bc-expr" data-bc-expr spellcheck="false" name="hg_bc_expr">
          <button class="lv-btn" data-bc-act="eval">=</button>
          <span class="bc-expr-res" data-bc-expr-res></span>
        </div>
        <!-- 点按键盘 + 时间戳 + 历史（仿 Windows 计算器：不止手动输入、有历史记录） -->
        <div class="bc-extra">
          <!-- 点按键盘：点击插入表达式框光标处（⌫/CE/= 也作用于表达式框），与手动输入完全打通。
               两模式（Windows 计算器同款分法）：
               HEX=程序员（A–F/位运算/整数）；DEC=科学（小数点/^ 乘方/函数） -->
          <div class="bc-keypad-wrap">
            <div class="bc-kp-modes">
              <button class="bc-kp-mode active" data-bc-kmode="hex">HEX 程序员</button>
              <button class="bc-kp-mode" data-bc-kmode="dec">DEC 科学</button>
            </div>
            <div class="bc-keypad" data-bc-keypad></div>
          </div>
          <div class="bc-side">
            <!-- 时间戳/历史共用一框双 sheet：同时只显示一个，内容再多也不会
                 双双拉满把下方文件哈希挤走（用户实锤布局问题） -->
            <div class="bc-box">
              <div class="bc-sheets">
                <div class="bc-sheet-tab active" data-bcsheet="ts"><span>${ICO16.clock}</span> 时间戳</div>
                <div class="bc-sheet-tab" data-bcsheet="hist"><span>${ICO16.restore}</span> 历史</div>
                <span style="flex:1"></span>
                <button class="lv-btn" data-bc-hist-clear title="清空全部历史" style="display:none;">清空</button>
              </div>
              <!-- 时间戳 sheet：Unix 秒/毫秒/0x → 本地+UTC+相对；datetime-local 反向出三形态 -->
              <div class="bc-sheet-pane active" data-bcsheet-pane="ts">
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                  <input autocomplete="off" class="bc-expr" data-bc-ts-in placeholder="Unix 秒 / 毫秒 / 0x 时间戳" spellcheck="false" style="flex:1;min-width:150px;" name="hg_bc_ts_in">
                  <button class="lv-btn" data-bc-ts-now title="取当前时间戳（秒）">现在</button>
                </div>
                <div class="bc-ts-out" data-bc-ts-out></div>
                <div style="display:flex;align-items:center;gap:8px;margin-top:8px;flex-wrap:wrap;">
                  <span style="color:var(--muted);font-size:11px;">反向</span>
                  <input type="datetime-local" class="bc-dt" data-bc-ts-dt step="1" name="hg_bc_ts_dt">
                </div>
                <div class="bc-ts-out" data-bc-ts-rev></div>
              </div>
              <!-- 历史 sheet：= 成功即记录，点击条目回填表达式（持久化 config，重启不丢） -->
              <div class="bc-sheet-pane" data-bcsheet-pane="hist">
                <div class="bc-hlist" data-bc-hist-list></div>
              </div>
            </div>
          </div>
        </div>
        <!-- 文件哈希：拖入或选择文件 → MD5/SHA1/SHA256/SHA512/CRC32（点值即复制） -->
        <div class="bc-hash" data-bc-hash
             style="border:1px dashed var(--border);border-radius:8px;padding:10px 12px;">
          <div style="display:flex;align-items:center;gap:8px;">
            <span style="font-weight:600;font-size:12px;"><span>${ICO16.lock}</span> 文件哈希</span>
            <button class="lv-btn" data-bc-hash-pick title="选择文件计算哈希"><span>${ICO16.folderOpen}</span> 打开文件</button>
            <span data-bc-hash-file style="color:var(--muted);font-size:12px;font-family:var(--font-mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;">拖入文件到此处，或点「打开文件」</span>
          </div>
          <div data-bc-hash-result style="display:none;margin-top:8px;font-family:var(--font-mono);font-size:12px;line-height:1.9;">
            <div data-bc-hash-rows></div>
          </div>
        </div>
      </div>
    </div>`;
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);
  termArea.appendChild(wrap);

  const conn = {
    portId,
    meta: { kind: 'bitcalc', label: '程序员计算器' },
    tab, wrap,
    bits: 32,
    value: 0n,
  };
  connections[portId] = conn;

  const grid = wrap.querySelector('[data-bc-bits-grid]');
  const inputs = wrap.querySelectorAll('[data-bc-v]');
  const infoEl = wrap.querySelector('[data-bc-info]');
  const exprRes = wrap.querySelector('[data-bc-expr-res]');
  const exprInp = wrap.querySelector('[data-bc-expr]');
  // <bc-hex-base>
  let kpMode = 'hex';   // 键盘模式（hex 程序员整数 / dec 科学小数），render 与 doEval 共用
  // 表达式框的提示语（跟键盘模式走）。只有这一份，初始提示也由这里设——HTML 模板里
  // 原先另有一句静态的，两份对不上（模板写着「0x/0b/0o 前缀」，实际 0b 被当成十六进制）
  const exprPh = {
    hex: 'HEX 寄存器：敲数字左移并入（1 → 0x00000001，再敲 2 → 0x00000012），写满拒收；运算符后自动补 0x00000000 占位；括号、<< >>、~ 可拼算式，如 (1F<<2)|F；粘贴算式认 0x/0b/0o 前缀；回车计算',
    dec: '表达式：如 3.5*1.2+sqrt(2) / 小数域，支持 ^ 乘方、sqrt/log/ln、回车计算',
  };
  exprInp.placeholder = exprPh[kpMode];

  /**
   * 把当前值回填进表达式框（2026-12-07 用户令：上面的位计算器改了值，下面立刻跟着改）。
   *
   * 为什么要它：表达式框与位格/四个进制框原来是**单向**的——表达式算出的值进位格，
   * 但在下面点位格翻转、改 HEX 框、按 Swap/Clear，表达式框都纹丝不动（用户实锤：
   * 「我最开始输入 0x23，然后将该位置高，下面没变化」）。现在改成双向：位格是唯一
   * 的真值源，任何人改了它就回写到这里。
   *
   * **十六进制值带 `0x` 前缀**（同一条用户令）：「如果是 16 进制，前面增加 0x」——
   * 不带前缀的 `23` 在 HEX 模式下虽然也按 16 进制读，但看上去像十进制，容易误读；
   * 带上 `0x` 之后，进制语义写在字面上，显式前缀的优先级也保证它回读不会歧义。
   *
   * 只在「用户没在表达式框里编辑」时回写：正在敲表达式时不能在光标处插值。
   * 提交点（按 `=` / 失焦）传 force：编辑中也要回写，否则超出位宽的字面量
   * 会原样留在框里，和上面 HEX 框对不上（用户实锤：表达式框 0x0000012B5689、
   * HEX 框 012B5689，「0 没变少」）。
   *
   * **DEC 科学模式一律不回写**：那个框放的是算式（3.5*1.2+sqrt(2)），不是整数。
   * 失焦、点位格都会走到 render→这里，原先的「用十进制整数顶上」会把用户刚拼的
   * 算式直接擦成 `4`（审计 2026-12-07）——框的内容归用户，位格联动只管 HEX 的 0x 形态。
   */
  const syncExprFromValue = (force) => {
    if (kpMode === 'dec') return;
    // HEX 模式下：位格/进制框/位宽/Swap/Clear 改了真值，框必须跟着——哪怕焦点
    // 还在框里（用户令「全程同步」）。正在编辑的算式（框里有运算符）例外：那是
    // 用户拼到一半的 1F << 2，不许在中间插值；这类回写只发生在它已不算「编辑器
    // 内容」时（force，如失焦）。
    if (!force && document.activeElement === exprInp && /[+\-*/%&|^~<>()]/.test(exprInp.value)) return;
    let text;
    try {
      text = '0x' + fmt(conn.value, 16);
    } catch (_) { return; }
    if (exprInp.value !== text) exprInp.value = text;
  };

  const MASK = () => (1n << BigInt(conn.bits)) - 1n;
  const pad = (radix) => {
    if (radix === 16) return conn.bits / 4;
    if (radix === 2) return conn.bits;
    if (radix === 8) return Math.ceil(conn.bits / 3);
    return 0;
  };
  const fmt = (v, radix) => v.toString(radix).toUpperCase().padStart(pad(radix), '0');
  // </bc-hex-base>

  // 正在输入的框：document.activeElement 即正在敲的那个，render 时跳过
  // （输入中 inp.value 被覆盖会破坏光标位置）
  // 位格每行容量：4 组（32 位）→ 2 组（16/16）→ 1 组（8/8/8/8），按容器实际
  // 可用宽度自适应（用户令 2026-12-07）。宽度变了（窗口缩放 / 侧栏开合 / 分屏）
  // 重新分行。位格是 flex 可缩的，所以不能用「当前渲染宽度」反推——用 CSS 里
  // 位格的 max-width(34px) + 组内间隙 + 组 padding + 行 gap 算出「满宽一组」的
  // 宽度，再算能放几组。窗口很窄时位格会被压缩到 min-width，仍不会溢出。
  const groupsPerRow = () => {
    const avail = grid.clientWidth;
    if (!avail) return 4;
    const cs = getComputedStyle(grid);
    const pl = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
    const usable = avail - pl;
    const g = grid.querySelector('.bc-bit-group');
    const row = grid.querySelector('.bc-bit-row');
    const gcs = g ? getComputedStyle(g) : null;
    const gpad = gcs ? (parseFloat(gcs.paddingLeft) || 0) * 2 : 8;
    const ggap = gcs ? (parseFloat(gcs.columnGap) || 0) : 2;
    const bitMin = 26;                                          // 与 base.css 位格 min-width 一致
    const rowGap = row ? (parseFloat(getComputedStyle(row).columnGap) || 0) : 10;
    const grpW = 8 * bitMin + 7 * ggap + gpad;                  // 最窄情况一组（8 位格可收缩到 26px）
    for (const n of [4, 2, 1]) {
      if (usable >= n * grpW + (n - 1) * rowGap) return n;
    }
    return 1;
  };

  function render() {
    // 位格：MSB 在左（仿 Marvell 位号），按字节 8 组分色。64 位分两排显示
    // （高 32 / 低 32），窄了就再减半成 16/16、8/8/8/8（用户令 2026-12-07）。
    const gpr = groupsPerRow();
    const totalGroups = Math.ceil(conn.bits / 8);
    let html = '';
    for (let rowStart = totalGroups - 1; rowStart >= 0; rowStart -= gpr) {
      html += '<div class="bc-bit-row">';
      for (let g = rowStart; g > rowStart - gpr && g >= 0; g--) {   // 高字节组在左
        html += '<div class="bc-bit-group">';
        for (let b = 7; b >= 0; b--) {
          const idx = g * 8 + b;
          if (idx >= conn.bits) { html += '<div class="bc-bit bc-bit-pad"></div>'; continue; }   // 补齐空位保持对齐
          const on = (conn.value >> BigInt(idx)) & 1n;
          html += `<div class="bc-bit${on ? ' on' : ''}" data-bc-bit="${idx}" title="bit ${idx}"><span class="bc-bit-n">${idx}</span><span class="bc-bit-v">${on}</span></div>`;
        }
        html += '</div>';
      }
      html += '</div>';
    }
    grid.innerHTML = html;
    // 三进制联动（正在敲的框不动——保光标；activeElement 即焦点框，
    // 不依赖手动 _bcTyping 状态——状态机卡死时 render 会永久跳过该框，
    // 造成"HEX 空框其他正常"的不同步，用户实锤）
    const active = document.activeElement;
    inputs.forEach(inp => {
      if (inp === active) return;
      inp.value = fmt(conn.value, +inp.dataset.bcV);
    });
    infoEl.textContent = `${conn.bits} 位 · 0x${fmt(conn.value, 16)} · ${conn.value}(dec)`;
    // 位格/进制框/位宽改了值 → 下面表达式框立刻跟上（用户令，见 syncExprFromValue）。
    // 放在 render 里而不是各调用点：所有改 conn.value 的路径最后都会 render()，
    // 漏一处就是一次不同步（位格点击、进制框输入、Swap、Clear、位宽切换、表达式求值）。
    syncExprFromValue();
  }

  // 位格点击翻转（含按住拖动连翻不实现——单击已够用，流畅守则不做重的）
  grid.addEventListener('click', e => {
    const cell = e.target.closest('[data-bc-bit]');
    if (!cell) return;
    const idx = BigInt(cell.dataset.bcBit);
    conn.value = (conn.value ^ (1n << idx)) & MASK();
    render();
  });

  // 宽度变化（窗口缩放 / 侧栏开合 / 分屏）→ 重新分行：64 位 4 组 → 2 组 → 1 组
  // 自适应（用户令 2026-12-07）。只在组数真的变了时才重排，避免抖动。
  let _lastGpr = 0;
  if (typeof ResizeObserver !== 'undefined') {
    // observer 挂在 conn 上：关 tab 时由本文件顶层的 addTabDisposed 钩子断开
    conn._bcRo = new ResizeObserver(() => {
      const g = groupsPerRow();
      if (g !== _lastGpr) { _lastGpr = g; render(); }
    });
    conn._bcRo.observe(grid);
  }

  // 整值输入（任一进制框输入即解析，其他进制联动）。
  // 解析规则：带 0x/0b/0o 前缀按前缀进制；无前缀按框标注进制。
  inputs.forEach(inp => {
    inp.addEventListener('input', () => {
      const radix = +inp.dataset.bcV;
      const t = inp.value.trim().toLowerCase();
      if (!t) { conn.value = 0n; render(); return; }   // 清空=归零且必须 render——
      // 之前只置 0n 就 return，位格/DEC/OCT/BIN 全停在旧值造成不同步，用户实锤
      try {
        let v;
        if (/^0x[0-9a-f]+$/.test(t)) v = BigInt(t);
        else if (/^0b[01]+$/.test(t)) v = BigInt(t);
        else if (/^0o[0-7]+$/.test(t)) v = BigInt(t);
        // 无前缀：按框标注进制解析。HEX 框收 [0-9a-f]（'3d' 是合法 hex 值，
        // 不是"非法输入"——之前 /^0-9+$/ 把 '3d' 当非法 return 保持旧值，
        // 框里却留着用户敲的字符造成"HEX 空框/不同步"的观感，用户实锤）。
        // 按进制构造 BigInt（绝不能用 parseInt——浮点解析，64 位满宽输入
        // 超 2^53 丢精度，计算正确性红线）
        else if (radix === 16 && /^[0-9a-f]+$/.test(t)) v = _bcParseRadix(t, 16);
        else if (radix === 2 && /^[01]+$/.test(t)) v = _bcParseRadix(t, 2);
        else if (radix === 8 && /^[0-7]+$/.test(t)) v = _bcParseRadix(t, 8);
        else if (radix === 10 && /^[0-9]+$/.test(t)) v = BigInt(t);
        else return;   // 确实非法（如 DEC 框敲字母），保持旧值
        conn.value = v & MASK();
        // 联动其他进制框（正在输入的框不动——光标位置保不住）
        inputs.forEach(o => { if (o !== inp) o.value = fmt(conn.value, +o.dataset.bcV); });
        infoEl.textContent = `${conn.bits} 位 · 0x${fmt(conn.value, 16)} · ${conn.value}(dec)`;
        // 进制框也是「改了值」的入口：表达式框要跟着改（同 render 末尾那条用户令）。
        // 这里不走 render()，因为 render 会重建位格、敲键时更重，只补这一处联动。
        syncExprFromValue();
      } catch (err) { /* 保持旧值 */ }
    });
    inp.addEventListener('blur', () => render());   // 失焦全量格式化（补前导零）
  });

  // 位宽切换：值截断到新位宽
  wrap.querySelector('[data-bc-bits]').addEventListener('change', e => {
    conn.bits = +e.target.value;
    conn.value &= MASK();
    render();
  });

  // 运算按钮（对当前值施加）：
  // AND/OR/XOR 用操作数框；NOT 无参；移位用「位数」框
  wrap.querySelectorAll('[data-bc-op]').forEach(btn => {
    btn.onclick = () => {
      const op = btn.dataset.bcOp;
      const op2raw = wrap.querySelector('[data-bc-op2]').value.trim().toLowerCase();
      try {
        if (op === 'and' || op === 'or' || op === 'xor') {
          if (!op2raw) { exprRes.textContent = '需要操作数（左侧输入框）'; exprRes.classList.add('err'); return; }
          const o = _bcParseNum(op2raw, kpMode === 'hex' ? 16 : 10);   // 主进制跟着键盘模式
          // 结果必 & MASK：OR/XOR 遇负操作数曾出负 BigInt，HEX 框显示 -0000001 乱码
          if (op === 'and') conn.value = (conn.value & o) & MASK();
          else if (op === 'or') conn.value = (conn.value | o) & MASK();
          else conn.value = (conn.value ^ o) & MASK();
        } else if (op === 'not') {
          conn.value = ~conn.value & MASK();
        } else if (op === 'shl' || op === 'shr') {
          // 移位一律用「位数」框——操作数框只归 AND/OR/XOR，
          // 之前"操作数有值就优先"导致 << 一次跳 N 位不好预期。
          // 位数非法（空/非数字/负数/超大）给中文提示，不抛英文异常
          const raw = wrap.querySelector('[data-bc-shiftn]').value.trim();
          if (!/^[0-9]+$/.test(raw)) throw new Error('位数无效: ' + (raw || '(空)'));
          const shn = BigInt(raw);
          if (shn > 1024n) throw new Error('位数过大: ' + raw);
          if (shn >= BigInt(conn.bits)) { conn.value = op === 'shl' ? 0n : (conn.value & 0n); }
          else if (op === 'shl') conn.value = (conn.value << shn) & MASK();
          else conn.value >>= shn;
        }
        exprRes.textContent = '';
        render();
      } catch (err) {
        exprRes.textContent = '操作数无效: ' + err.message;
        exprRes.classList.add('err');
      }
    };
  });

  // Swap/Clear
  wrap.querySelector('[data-bc-act="swap"]').onclick = () => {
    let v = 0n;
    const nBytes = conn.bits / 8;
    for (let b = 0; b < nBytes; b++) {
      const byte = (conn.value >> BigInt(b * 8)) & 0xFFn;
      v |= byte << BigInt((nBytes - 1 - b) * 8);
    }
    conn.value = v;
    render();
  };
  wrap.querySelector('[data-bc-act="clear"]').onclick = () => { conn.value = 0n; render(); };

  // ---- 表达式计算：HEX 模式结果进当前值（计算器与寄存器视图打通）；
  // DEC 科学模式走浮点求值器（小数域），结果只显示不进位格——寄存器是整数域
  // <bc-hex-wire>
  const doEval = () => {
    const src = exprInp.value.trim();
    if (!src) return;
    try {
      if (kpMode === 'dec') {
        const v = _bcEvalExprF(src);
        if (!isFinite(v)) throw new Error('结果非有限数');
        // 用户需求：DEC 科学模式按 = 也要联动上面的位数计算器（hex 模式一直可以）。
        // 小数域→整数域寄存器用向零截断（程序员语义），完整值在结果行保留不丢。
        // 负数、超宽经 _bcToReg 落成位宽补码——原先直接存负 BigInt，进制框显示成
        // `000000-7`、位格也与别的路径不一致（审计实锤）
        conn.value = _bcToReg(v, conn.bits);
        render();
        // 智能精度：整数结果不带小数尾巴；小数最多 12 位去尾零（位格为截断整数）
        exprRes.textContent = '= ' + (Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(12))) + ' · 位格 ' + conn.value);
        exprRes.classList.remove('err');
      } else {
        conn.value = _bcEvalExpr(src, conn.bits, kpMode === 'hex' ? 16 : 10);   // 主进制跟着键盘模式
        render();
        // 提交时表达式框也要按位宽规范化回写（超出位宽的字面量在被 & MASK 截断后
        // 不该原样留着——用户要「格式要对」：0x0000012B5689 → 0x012B5689）
        syncExprFromValue(true);
        exprRes.textContent = '= 0x' + fmt(conn.value, 16) + ' · ' + conn.value;
        exprRes.classList.remove('err');
      }
      histAdd(src, exprRes.textContent);
    } catch (err) {
      exprRes.textContent = err.message;
      exprRes.classList.add('err');
    }
  };
  /**
   * 边打边算：表达式框里能算出来就立刻联动上面的位格与四个进制框，不用按 `=`。
   *
   * 用户实锤（2026-12-07）：「不同步，现在只有按=才同步……使用不方便」。加实时求值
   * 时必须**保持安静**：表达式写到一半（`88+`、`(1F`）一定抛错，那种情况不动旧值、
   * 不弹红字——否则每敲一个运算符就闪一次错误，比不同步更烦。按 `=` 仍然是那次
   * 「正式提交」：写历史、把结果行填上、错误红字照常显示。
   *
   * 求值引擎与 `=` 完全同一条（`_bcEvalExpr` / `_bcEvalExprF`，主进制跟着模式走），
   * 不另写一套——两套实现迟早分叉。
   */
  // HEX 模式寄存器语义（2026-12-07 用户令）：
  // 「如果是16进制，32位。无论我怎么输入，都要是 0x00000000 这样。输入 123 显示
  //  0x00000123，再输入 456 就是 0x00123456。如果溢出，比如输入 789，这个 9 就不
  //  能输入了！变成 0x12345678。除非改成64位。全程同步！」
  //
  // 即：表达式框在 HEX 模式下不是算式输入框，是**位宽定宽的寄存器**——敲一位十六
  // 进制就左移 4 位并入，显示始终补零到满宽；写满后再敲数字直接拒收。运算符 /
  // 括号 / 移位 / 取反接到算式末尾（规则在 _bcHexInsert），仍然边打边算。

  const FULL_W = () => '0x' + fmt(conn.value, 16);

  /**
   * 敲一位十六进制数字 = 左移并入（寄存器语义）。返回 true = 这个按键已处理（写满
   * 拒收时框和值都不动）。规则在 _bcHexPush：物理键盘取光标所在段，点按键盘取最后
   * 一段（点按钮时焦点跳走，光标不可信——用户实锤 2026-12-07：点 5 得到
   * 0x00012345 而不是 0x00001234+0x00000005）。
   */
  const pushHexDigit = (ch, useLast) => {
    const r = _bcHexPush(exprInp.value, ch, conn.bits, useLast ? 'last' : (exprInp.selectionStart ?? exprInp.value.length));
    if (r.full) return true;                        // 写满：拒收，框和值都不动
    exprInp.value = r.text;
    exprInp.setSelectionRange(r.end, r.end);
    try { conn.value = _bcEvalExpr(r.text, conn.bits, 16) & MASK(); }
    catch (_) { conn.value = r.value; }             // 拼到一半（如括号没闭合）至少当前段的值对
    render();
    return true;
  };

  /**
   * 把表达式框当寄存器喂入（粘贴 / 输入法 / 退格等非单字符路径）：框里是**一个**
   * 字面量时按内容取值，补零到满宽回写；超出位宽 → 拒收，框退回旧值的补零显示。
   * 字面量带 0x/0b/0o 前缀按前缀读，不带前缀按十六进制（HEX 模式的主进制）——
   * 原先只剥 0x 前缀，粘贴进来的 `0b101` 被当成裸十六进制 B101（审计实锤）。
   * 框里是算式（含运算符 / 括号）时返回 false，交给 liveEval 走算式求值。
   */
  const feedHexDigit = () => {
    const raw = exprInp.value.trim().replace(/\s+/g, '');
    // 与 _bcEvalExpr 同一个切分顺序取第一个字面量；它得占满整框才算「框里是一个字面量」
    // （`0b12` 切出来是 0b1 + 2，求值器报「多余字符」，这里同样不认）
    const m = /^(0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|[0-9a-fA-F]+)/.exec(raw);
    if (!m || m[0].length !== raw.length) return false;
    const lit = m[0];
    // 光秃秃的 0b（b 也是十六进制数字，被裸数字分支吃掉）：求值器对它报错，这里同样不认
    if (/^0[bB]$/.test(lit)) return false;
    const body = lit.replace(/^0[xXbBoO]/, '').replace(/^0+/, '');
    // 位数先粗筛（每位 hex 4 bit / bin 1 bit / oct 3 bit，多留一位余量给八进制）：
    // 超长粘贴不必构造大数；过了粗筛再按实际值判
    const wide = /^0[bB]/.test(lit) ? 1 : /^0[oO]/.test(lit) ? 3 : 4;
    const v = body ? BigInt(/^0[xXbBoO]/.test(lit) ? lit.toLowerCase() : '0x' + body) : 0n;
    if (body.length * wide > conn.bits + wide || v > MASK()) {
      // 溢出（粘贴超长串时走到这里；单字符键入在 _bcHexPush 里就先拒）：
      // 保持旧值，框退回补零显示——不让超宽的字面量留在框里和位格对不上。
      exprInp.value = FULL_W();
      const end = exprInp.value.length;
      exprInp.setSelectionRange(end, end);
      return true;
    }
    conn.value = v;
    render();
    // render 里 syncExprFromValue 因为「正在编辑」跳过，这里自己回写补零显示，
    // 光标停在末尾（继续敲就是继续追加）
    exprInp.value = FULL_W();
    const end = exprInp.value.length;
    exprInp.setSelectionRange(end, end);
    return true;
  };

  /** 运算符 / 括号 / 移位 / 取反按键（键盘与点按键盘共用）：按 _bcHexInsert 接到
   *  算式末尾，拒收就什么都不动；接上后立刻重算——括号一闭合值就出来，半截算式
   *  由 liveEval 静默放过。 */
  const hexInsert = (key) => {
    const next = _bcHexInsert(_bcHexNorm(exprInp.value, conn.bits), key, conn.bits);
    if (next === null) return;
    exprInp.value = next;
    const end = next.length;
    exprInp.setSelectionRange(end, end);
    liveEval();
  };

  /** 框被非键盘手段改了（退格 / 粘贴 / 输入法 / 拖放 / 撤销 / 点按 ⌫）之后的统一收口：
   *  删空归零；整框是一个字面量走寄存器（溢出照旧拒收——排在规范化前面，否则
   *  9 位的粘贴会先被截成满宽、变成「接受了」）；否则是算式：改写发生在末尾（光标
   *  在末尾）时先把写法规范成满宽 0x，粘贴进来的 `(0x1F << 2) | 0b101` 按前缀 /
   *  十六进制落成规范形态。光标在中间的改动不重写框（要保光标位置），留给失焦时
   *  收口。 */
  const hexAfterInput = () => {
    if (!exprInp.value.trim()) {
      // 删空了值也得归零（否则框空着、HEX 框还是旧值，与「全程同步」相悖）
      conn.value = 0n; render(); exprRes.textContent = ''; return;
    }
    if (feedHexDigit()) { exprRes.textContent = ''; return; }
    if (exprInp.selectionStart === exprInp.value.length) {
      const norm = _bcHexNorm(exprInp.value, conn.bits);
      if (norm !== exprInp.value) {
        exprInp.value = norm;
        exprInp.setSelectionRange(norm.length, norm.length);
      }
    }
    liveEval();
  };

  const liveEval = () => {
    // HEX 模式：纯数字走寄存器喂入（与键入同一个函数），含运算符才走算式
    if (kpMode === 'hex' && feedHexDigit()) return;
    const src = exprInp.value.trim();
    if (!src) return;
    try {
      let v;
      if (kpMode === 'dec') {
        const f = _bcEvalExprF(src);
        if (!isFinite(f)) return;
        v = _bcToReg(f, conn.bits);                 // 与按 = 同一个出口（截断 + 位宽补码）
      } else {
        v = _bcEvalExpr(src, conn.bits, kpMode === 'hex' ? 16 : 10);   // 主进制与 `=` 一致
      }
      conn.value = v & MASK();
      render();
    } catch (_) { /* 写到一半的表达式：静默，旧值不动 */ }
  };
  // rAF 合并：连续敲键时一帧只重排一次位格（render 全量重建 32 个格子）
  let liveRaf = 0;
  const liveQueue = () => {
    if (liveRaf) return;
    liveRaf = requestAnimationFrame(() => { liveRaf = 0; liveEval(); });
  };
  // 敲一个字 = 左移并入（用户令）：输入 1 → 0x00000001，再输 2 → 0x00000012，
  // 再输 3 → 0x00000123。写满（32 位 = 8 个十六进制位）后第 9 个字直接拒收。
  //
  // 运算符 / 括号 / 移位 / 取反一律接到算式末尾（规则在 _bcHexInsert，与点按键盘
  // 同一套）：二元运算符后自动补满宽占位 `0x00000000`（用户令：「加减乘除取模后面
  // 的也要有 16 进制占位的 0x00000000」），接着敲数字就是在填这个新操作数；单个
  // < > 就是一整个 << >>；括号从空处开始，右括号闭合即出值。
  //
  // 退格（光标在末尾、没有选区时）与点按 ⌫ 走同一条路（_bcHexBack）：运算符后面
  // 还没填的零占位连同运算符一起撤回。交给浏览器默认的「删一个字符」不行——删掉
  // 一位立刻被补齐成满宽，那个占位永远退不动（真实界面实锤）。
  exprInp.addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    if (kpMode === 'hex' && e.key === 'Backspace'
        && exprInp.selectionStart === exprInp.value.length && exprInp.selectionEnd === exprInp.value.length) {
      e.preventDefault();
      const next = _bcHexBack(exprInp.value, conn.bits);
      exprInp.value = next;
      exprInp.setSelectionRange(next.length, next.length);
      hexAfterInput();
      return;
    }
    if (e.key.length !== 1) return;
    if (kpMode === 'hex') {
      // HEX 模式：数字永远落到「光标所在的操作数段」——运算符后已自动补了满宽零
      // 占位，所以即便框里有运算符，敲数字也是改那一段，不是自由文本插入。
      if (/^[0-9a-fA-F]$/.test(e.key)) { e.preventDefault(); pushHexDigit(e.key); return; }
      if (e.key === '=') { e.preventDefault(); doEval(); return; }
      if (/[+\-*/%&|^~<>()]/.test(e.key)) { e.preventDefault(); hexInsert(e.key); return; }
      // 其余字符一律拒收：x、空格、!、引号……这些会让框失控
      e.preventDefault();
    }
  });
  exprInp.addEventListener('input', (e) => {
    if (e.isComposing) return;   // 输入法组合中：框里是半成品，组合结束还会再来一次
    if (kpMode === 'hex') { hexAfterInput(); return; }
    liveQueue();
  });
  // 失焦（用户要「格式要对」）：
  //  · 框里是**合法算式**（能求值，如 `0x00001234+0x00004567`）→ 原样保留，只把
  //    写法补齐成满宽 0x。不能抹掉！点按键盘的按钮会让输入框先失焦再执行，抹掉就
  //    等于「点按钮吃掉前面的操作数」（用户实锤 2026-12-07：点 5 得到 0x00012345）。
  //  · 框里是脏串（x、空格、半截算式）→ 按当前值重写成规范 0x 形态。
  exprInp.addEventListener('blur', () => {
    if (kpMode !== 'hex') { liveEval(); return; }
    const text = exprInp.value;
    if (text.trim()) {
      try { _bcEvalExpr(text, conn.bits, 16); }
      catch (_) { syncExprFromValue(true); return; }   // 算不了：脏串，按值重写
      const norm = _bcHexNorm(text, conn.bits);        // 能算：合法输入，只补齐写法
      if (norm !== text) exprInp.value = norm;
      return;
    }
    syncExprFromValue(true);
  });

  wrap.querySelector('[data-bc-act="eval"]').onclick = doEval;
  exprInp.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); doEval(); }
  });

  // ---- 点按键盘：按钮插入表达式框光标处（与手动输入共用同一条求值链，零重复逻辑）。
  // 排布规则（对照官方计算器实拍修复 v3 的阶梯错位/空槽/缺 0）：
  //   6 列网格，数字 7-8-9/4-5-6/1-2-3 与 0/. 严格同列对齐（列 3-5，官方九宫格）；
  //   四则 ÷ × − + 独占右列（列 6）；位运算/函数独占左列（列 1）；
  //   顶行 CE/⌫/括号/%/±；A–F 独占一行（HEX），DEC 同一行换函数。
  //   键帽显示字符与实际插入 token 分离（÷→/ ×→* −→-），映射表 KP_TOK。
  //   模式切换键盘内容跟着换——不出现"DEC 高亮还摆着 A–F"的错配。
  const KP_TOK = { '÷':'/', '×':'*', '−':'-', '+':'+', '%':'%', '^':'^',
                   '(':null, ')':null, '.':'.', '1/x':'1/(' };   // 1/x 插 '1/(' 带括号（求值器零特判）
  // ± 切换正负（官方行为：不是插符号键，是翻转当前数字符号）。DEC 模式：光标前
  // 截取连续数字 token（0x 前缀/数字/字母/小数点），有 - 前缀去掉、没有加上；
  // HEX 模式：末尾操作数取补码（_bcHexFlip）。
  // 跨格键：[列跨度, 行跨度]——0 宽键填底行空洞（官方习惯），= 跨两行撑住右下角
  const KP_SPAN = { hex: { '0': [3, 1], '=': [1, 2] },
                    dec: { '0': [2, 1], '=': [1, 2] } };
  const KEYPADS = {
    hex: [   // 程序员：行2 字母 A–F 满行；行3-5 左列位运算 + 数字九宫格 + 右列四则
      ['CE','⌫','(',')','%','±'],
      ['A','B','C','D','E','F'],
      ['&','7','8','9','÷','<<'],
      ['|','4','5','6','×','>>'],
      ['^','1','2','3','−','='],
      ['~','0','','','+',''],
    ],
    dec: [   // 科学：行2 函数带开括号（与行1 括号去重）；行3-6 左列留空保持数字区不挪位
      ['CE','⌫','(',')','%','±'],
      ['sqrt(','log(','ln(','abs(','1/x','^'],
      ['','7','8','9','÷',''],
      ['','4','5','6','×',''],
      ['','1','2','3','−','='],
      ['','0','','.','+',''],
    ],
  };
  // HEX 模式键帽 → 插入键：÷ × − 是四则的显示形，<< >> 一个键就是一整个移位符
  // （与物理键盘共用 _bcHexInsert）
  const HEX_KEY = { '÷': '/', '×': '*', '−': '-', '<<': '<', '>>': '>' };
  const keypad = wrap.querySelector('[data-bc-keypad]');
  const kpRender = () => {
    keypad.innerHTML = KEYPADS[kpMode].flatMap((row, r) => row.map((k, c) => {
      // 空槽不渲染（跨格键覆盖的格曾渲染 hidden div 与其重叠——v4 实测重叠无害
      // 但显式跳过更干净，且 dim 占位只为保网格感，跳过后布局依旧对齐）
      if (!k) return '';
      // 键帽显示去尾巴：多字符函数键 sqrt( → sqrt（单独的 ( ) 不剥——
      // v4 bug：endsWith('(') 把裸 ( 键也剥成空串，键帽空白被用户红框实锤）
      const disp = (k.length > 1 && k.endsWith('(')) ? k.slice(0, -1) : k;
      const [cs, rs] = KP_SPAN[kpMode][k] || [1, 1];
      const pos = (cs > 1 ? `grid-column:${c+1} / span ${cs};` : `grid-column:${c+1};`)
                + (rs > 1 ? `grid-row:${r+1} / span ${rs};` : `grid-row:${r+1};`);
      return `<div class="bc-key" data-bc-key="${esc(k)}" title="插入 ${esc(k)}" style="${pos}">${esc(disp)}</div>`;
    }).join('')).join('');
  };
  kpRender();
  // 模式切换：键盘换布 + 表达式框提示语同步（求值链 doEval 按 mode 分流）
  wrap.querySelectorAll('[data-bc-kmode]').forEach(btn => {
    btn.onclick = () => {
      const prev = kpMode;
      const next = btn.dataset.bcKmode;
      if (prev === next) return;
      // 模式切换时框内文本换进制表示（用户令 2026-12-07：「从16进制切10进制，
      // 留在输入框中的数字要自动转换进制，比如 0x00000579 -> 1401」）。
      // 先在旧模式里把框里的内容求成值（DEC 走浮点求值器），再按新模式写回；
      // 求不出来（拼到一半的算式）就不动框，免得吞掉用户输入。
      let ok = true;
      if (prev === 'dec') {
        try {
          const f = _bcEvalExprF(exprInp.value.trim());
          if (!isFinite(f)) ok = false;
          else conn.value = _bcToReg(f, conn.bits);   // 与按 = 同一个出口：负数 / 超宽落成位宽补码
        } catch (_) { ok = false; }
      } else {
        try { conn.value = _bcEvalExpr(exprInp.value.trim(), conn.bits, 16) & MASK(); }
        catch (_) { ok = false; }
      }
      kpMode = next;
      wrap.querySelectorAll('[data-bc-kmode]').forEach(b => b.classList.toggle('active', b === btn));
      exprInp.placeholder = exprPh[kpMode];
      exprRes.textContent = '';
      if (ok) {
        exprInp.value = kpMode === 'dec' ? String(conn.value) : '0x' + fmt(conn.value, 16);
        const end = exprInp.value.length;
        exprInp.setSelectionRange(end, end);
      }
      render();
      kpRender();   // 键盘内容跟模式换（v3 的错配：DEC 高亮还摆着 A–F——实锤）
    };
  });
  keypad.addEventListener('click', e => {
    const cell = e.target.closest('[data-bc-key]');
    if (!cell || !cell.dataset.bcKey) return;
    const k = cell.dataset.bcKey;
    exprInp.focus();   // 插入前聚焦：DEC 模式按光标处插入（没焦点时在末尾插）
    if (k === 'CE') {
      // CE 清空输入：HEX 模式框就是寄存器，清空即归零（render 回写 0x00000000，
      // 位格/进制框一起清零——「全程同步」）。DEC 科学模式只清算式，不动位格。
      exprInp.value = ''; exprRes.textContent = '';
      if (kpMode === 'hex') { conn.value = 0n; render(); }
      return;
    }
    if (k === '⌫') {
      if (kpMode === 'hex') {
        // 点按钮时光标不可信：一律从末尾删（_bcHexBack），删空即归零——两条都在
        // hexAfterInput 里收口。原先按光标删、又只排队重算，删空后框空着而 HEX
        // 框还是旧值（审计实锤）
        const next = _bcHexBack(exprInp.value, conn.bits);
        exprInp.value = next;
        exprInp.setSelectionRange(next.length, next.length);
        hexAfterInput();
        return;
      }
      const p = exprInp.selectionStart ?? exprInp.value.length;
      // 光标前若是多字符 token（<< >> sqrt( 等）整个删掉，符合按键直觉
      // （abs( 曾漏——abs 键删一次只掉一个 (，对抗审查实锤）
      const before = exprInp.value.slice(0, p);
      const multi = ['sqrt(', 'log(', 'ln(', 'abs(', '<<', '>>'].find(t => before.endsWith(t));
      if (multi) exprInp.setRangeText('', p - multi.length, p, 'end');
      else exprInp.setRangeText('', Math.max(0, p - 1), p, 'end');
      liveEval();          // 点按键盘也要边打边同步（setRangeText 不派发 input）
      return;
    }
    if (k === '=') { doEval(); return; }
    if (k === '±') {
      if (kpMode === 'hex') {
        // 翻转末尾操作数的符号（取补码，_bcHexFlip）。原先按光标找数字、在它前面
        // 插 -：点按钮后光标不在末尾，连按两次得到 `--0x00000012`（审计实锤）
        const next = _bcHexFlip(exprInp.value, conn.bits);
        if (next === null) return;
        exprInp.value = next;
        exprInp.setSelectionRange(next.length, next.length);
        liveEval();
        return;
      }
      // 翻转光标前当前数字的符号（官方 ± 行为）。往左扫数字 token：
      // 十六进制字母算数字一部分（A–F）；0x/0b/0o 前缀整体算。没数字就插 -。
      const val = exprInp.value;
      const p = exprInp.selectionStart ?? val.length;
      const m = /(0[xXbBoO])?[0-9a-fA-F.]+$/.exec(val.slice(0, p));
      if (!m) { exprInp.setRangeText('-', p, p, 'end'); liveEval(); return; }
      const start = p - m[0].length;
      // token 前若已有负号则摘掉；没有则在数字前插 -（保持前缀在前）
      if (val.slice(start - 1, start) === '-') exprInp.setRangeText('', start - 1, start, 'end');
      else exprInp.setRangeText('-', start, start, 'end');
      liveEval();
      return;
    }
    if (kpMode === 'hex') {
      // HEX 模式不按光标插（点按钮后光标不可信）：数字并入最后一个操作数，其余
      // 一律按 _bcHexInsert 接到末尾
      const key = Object.prototype.hasOwnProperty.call(HEX_KEY, k) ? HEX_KEY[k] : k;
      if (/^[0-9a-fA-F]$/.test(key)) { pushHexDigit(key, true); exprRes.textContent = ''; return; }
      if (/^[+\-*/%&|^~<>()]$/.test(key)) hexInsert(key);
      return;
    }
    // 插入 token：KP_TOK 有映射用映射；括号/点/数字/字母直接贴；其余运算符两侧留空格
    let tok = Object.prototype.hasOwnProperty.call(KP_TOK, k) ? KP_TOK[k] : null;
    if (tok === null) tok = /[0-9a-fA-F.()]/.test(k) ? k : ' ' + k + ' ';
    const p = exprInp.selectionStart ?? exprInp.value.length;
    exprInp.setRangeText(tok, p, p, 'end');
    liveEval();            // 点按键盘：与手工敲字同一条实时同步（见 liveEval 注释）
  });
  // </bc-hex-wire>

  // ---- 时间戳/历史双 sheet 切换（同时只显示一个——两块都拉满曾把文件哈希挤走）----
  const histClearBtn = wrap.querySelector('[data-bc-hist-clear]');
  wrap.querySelectorAll('[data-bcsheet]').forEach(tab => {
    tab.onclick = () => {
      wrap.querySelectorAll('[data-bcsheet]').forEach(t => t.classList.toggle('active', t === tab));
      const s = tab.dataset.bcsheet;
      wrap.querySelectorAll('[data-bcsheet-pane]').forEach(p =>
        p.classList.toggle('active', p.dataset.bcsheetPane === s));
      histClearBtn.style.display = s === 'hist' ? '' : 'none';   // 清空按钮只归历史 sheet
    };
  });

  // ---- 时间戳换算：程序员向——秒/毫秒/0x 自动识别 → 本地/UTC/相对时间；反向 datetime 出三形态 ----
  const tsIn = wrap.querySelector('[data-bc-ts-in]');
  const tsOut = wrap.querySelector('[data-bc-ts-out]');
  const tsDt = wrap.querySelector('[data-bc-ts-dt]');
  const tsRev = wrap.querySelector('[data-bc-ts-rev]');
  const tsNow = wrap.querySelector('[data-bc-ts-now]');
  const _p2 = (n) => String(n).padStart(2, '0');
  const _fmtDate = (d) => `${d.getFullYear()}-${_p2(d.getMonth()+1)}-${_p2(d.getDate())} ${_p2(d.getHours())}:${_p2(d.getMinutes())}:${_p2(d.getSeconds())}`;
  const _rel = (d) => {
    const diff = (Date.now() - d.getTime()) / 1000;
    const fut = diff < 0; const a = Math.abs(diff);
    let s;
    if (a < 60) s = Math.round(a) + ' 秒';
    else if (a < 3600) s = Math.round(a/60) + ' 分钟';
    else if (a < 86400) s = Math.round(a/3600) + ' 小时';
    else if (a < 86400*365) s = Math.round(a/86400) + ' 天';
    else s = (a/86400/365).toFixed(1) + ' 年';
    return fut ? s + '后' : s + '前';
  };
  const _tsRow = (lbl, val) =>
    `<div style="display:flex;gap:8px;align-items:baseline;">
       <span style="color:var(--muted);width:44px;flex-shrink:0;font-size:11px;">${lbl}</span>
       <span data-bc-ts-v="${esc(val)}" style="word-break:break-all;cursor:pointer;font-size:12px;" title="点击复制">${esc(val)}</span>
     </div>`;
  const _tsRevRender = () => {
    tsRev.innerHTML = '';
    if (!tsDt.value) return;
    const d = new Date(tsDt.value);
    if (isNaN(d)) return;
    const sec = Math.floor(d.getTime() / 1000);
    // 1970 前负秒显示 32 位补码 hex（负数 BigInt toString 带 - 号，0x-80000000
    // 是坏值——对抗审查实锤；程序员时间戳惯例按 32 位补码看）
    const hex = sec < 0 ? '0x' + BigInt.asUintN(32, BigInt(sec)).toString(16).toUpperCase()
                        : '0x' + sec.toString(16).toUpperCase();
    tsRev.innerHTML = _tsRow('秒', String(sec)) + _tsRow('毫秒', String(d.getTime())) + _tsRow('HEX', hex);
  };
  // 点值即复制（与哈希面板同交互）
  [tsOut, tsRev].forEach(box => box.addEventListener('click', e => {
    const el = e.target.closest('[data-bc-ts-v]');
    if (!el) return;
    try { navigator.clipboard.writeText(el.dataset.bcTsV); showBanner('已复制 ' + el.dataset.bcTsV.slice(0, 20)); } catch(_){}
  }));
  const tsConvert = () => {
    const t = tsIn.value.trim().toLowerCase();
    tsOut.innerHTML = '';
    if (!t) return;
    let ms;
    try {
      if (/^0x[0-9a-f]+$/.test(t)) ms = Number(BigInt(t)) * 1000;          // 0x 视作秒
      else if (/^[0-9]{13,}$/.test(t)) ms = Number(t);                    // 13 位以上 → 毫秒
      else if (/^[0-9]+$/.test(t)) ms = Number(t) * 1000;                 // 常规秒
      else { tsOut.innerHTML = '<span style="color:var(--neon-red);font-size:11px;">无法识别（支持秒/毫秒/0x）</span>'; return; }
    } catch(_) { return; }
    const d = new Date(ms);
    if (isNaN(d)) { tsOut.innerHTML = '<span style="color:var(--neon-red);font-size:11px;">超出时间范围</span>'; return; }
    const utc = d.toISOString().replace('T', ' ').replace('.000Z', '');
    tsOut.innerHTML = _tsRow('本地', _fmtDate(d)) + _tsRow('UTC', utc) +
      `<div style="display:flex;gap:8px;align-items:baseline;">
         <span style="color:var(--muted);width:44px;flex-shrink:0;font-size:11px;">相对</span>
         <span style="font-size:12px;">${_rel(d)}</span>
       </div>` + _tsRow('HEX', '0x' + Math.floor(ms/1000).toString(16).toUpperCase());
  };
  tsIn.addEventListener('input', tsConvert);
  tsIn.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); tsConvert(); } });
  tsNow.onclick = () => { tsIn.value = String(Math.floor(Date.now() / 1000)); tsConvert(); };
  tsDt.addEventListener('change', _tsRevRender);
  tsDt.addEventListener('input', _tsRevRender);

  // ---- 计算历史：= 成功即记录（表达式→结果），点击条目回填表达式；config 持久化 ----
  const histList = wrap.querySelector('[data-bc-hist-list]');
  let histItems = [];   // [{expr, res}] 最新在前，上限 50
  const HIST_MAX = 50;
  const histRender = () => {
    if (!histItems.length) {
      histList.innerHTML = '<div style="color:var(--muted);font-size:11px;padding:4px 0;">尚无历史记录</div>';
      return;
    }
    histList.innerHTML = histItems.map((h, i) =>
      `<div class="bc-hitem" data-bc-hi="${i}" title="点击回填到表达式框">
         <span class="bc-hitem-e">${esc(h.expr)}</span>
         <span class="bc-hitem-r">${esc(h.res)}</span>
       </div>`).join('');
  };
  const histSave = () => {
    try { fetch('/api/theme', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({calc_history: histItems})}); } catch(_) {}
  };
  const histAdd = (expr, res) => {
    histItems = [{expr, res}, ...histItems.filter(h => h.expr !== expr)].slice(0, HIST_MAX);
    histRender(); histSave();
  };
  histList.addEventListener('click', e => {
    const it = e.target.closest('[data-bc-hi]');
    if (!it) return;
    exprInp.value = histItems[+it.dataset.bcHi].expr;
    exprInp.value = histItems[+it.dataset.bcHi].expr;
    exprInp.focus();
    // 回填后立刻按当前模式重算一遍，位格 / 进制框跟上（HEX 模式先把写法规范成
    // 满宽 0x）：原先只回填文本，位格停在回填前的值（审计实锤）
    if (kpMode === 'hex') {
      const norm = _bcHexNorm(exprInp.value, conn.bits);
      if (norm !== exprInp.value) exprInp.value = norm;
    }
    const end = exprInp.value.length;
    exprInp.setSelectionRange(end, end);
    liveEval();
  });
  wrap.querySelector('[data-bc-hist-clear]').onclick = () => {
    histItems = []; histRender(); histSave();
  };
  // 启动拉取历史（config 持久化——Flask 端口随机，localStorage 按 origin 隔离读不回）。
  // 响应到达时合并而非整体替换：打开 tab 后、GET 返回前先算的条目曾被旧
  // 数据覆盖，下一次 histSave 再把覆盖后的列表写回——条目永久丢（对抗审查实锤）
  (async () => {
    try {
      const j = await (await fetch('/api/theme')).json();
      if (Array.isArray(j.calc_history)) {
        const remote = j.calc_history
          .filter(h => h && typeof h.expr === 'string' && typeof h.res === 'string');
        const localExprs = new Set(histItems.map(h => h.expr));
        histItems = [...histItems, ...remote.filter(h => !localExprs.has(h.expr))]
          .slice(0, HIST_MAX);
        histRender();
      }
    } catch(_) {}
  })();

  // ---- 文件哈希面板：拖入 / 打开 → /api/hash_file → 全套哈希（点值复制） ----
  const hashBox = wrap.querySelector('[data-bc-hash]');
  const hashFileEl = wrap.querySelector('[data-bc-hash-file]');
  const hashRowsEl = wrap.querySelector('[data-bc-hash-rows]');
  const hashResultEl = wrap.querySelector('[data-bc-hash-result]');
  const HASH_NAMES = [['md5','MD5'],['sha1','SHA1'],['sha256','SHA256'],['sha512','SHA512'],['crc32','CRC32']];
  const _hashFmtSize = (n) => n >= 1024*1024*1024 ? (n/1024/1024/1024).toFixed(2)+' GB'
    : n >= 1024*1024 ? (n/1024/1024).toFixed(1)+' MB' : n >= 1024 ? (n/1024).toFixed(1)+' KB' : n + ' B';
  async function _hashFile(path) {
    if (!path) return;
    hashFileEl.textContent = path.split(/[\\/]/).pop() + '（计算中…）';
    hashResultEl.style.display = 'none';
    try {
      const r = await fetch('/api/hash_file', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})});
      const j = await r.json();
      if (!j.ok) { hashFileEl.textContent = '计算失败：' + (j.err || ''); return; }
      hashFileEl.textContent = `${path} （${_hashFmtSize(j.size)}）`;
      hashRowsEl.innerHTML = HASH_NAMES.map(([k, n]) =>
        `<div style="display:flex;gap:8px;align-items:baseline;">
           <span style="color:var(--muted);width:56px;flex-shrink:0;">${n}</span>
           <span data-bc-hash-v="${esc(j[k])}" style="word-break:break-all;cursor:pointer;" title="点击复制">${esc(j[k])}</span>
         </div>`).join('');
      hashResultEl.style.display = '';
      hashRowsEl.querySelectorAll('[data-bc-hash-v]').forEach(el => {
        el.onclick = () => {
          try { navigator.clipboard.writeText(el.dataset.bcHashV); showBanner('已复制 ' + el.textContent.slice(0, 16) + '…'); } catch(_){}
        };
      });
    } catch(e) { hashFileEl.textContent = '请求失败: ' + e; }
  }
  wrap.querySelector('[data-bc-hash-pick]').onclick = async () => {
    try {
      const p = await pywebview.api.pick_any();
      if (p) _hashFile(p);
    } catch(e) { showBanner('文件选择器不可用: ' + e, 3000, true); }
  };
  conn.hashFile = _hashFile;   // 挂到 conn：openDroppedFile 拖到计算器 tab 时分发用
  // 拖入视觉反馈：dragover 高亮边框。真实路径处理不在这里——WebView2 拖文件
  // File.path 恒空（安全模型），pywebview 原生全局 drop_handler 独立于 JS 事件
  // 流（stopPropagation 阻不断），它拿 pywebviewFullPath 转 openDroppedFile，
  // 计算器 tab 激活时分发回 _hashFile（editor.js 分发头）。
  hashBox.addEventListener('dragover', e => { e.preventDefault(); e.stopPropagation(); hashBox.style.borderColor = 'var(--accent)'; });
  hashBox.addEventListener('dragleave', () => { hashBox.style.borderColor = 'var(--border)'; });
  hashBox.addEventListener('drop', e => { e.preventDefault(); hashBox.style.borderColor = 'var(--border)'; });

  render();
  switchTab(portId);
  refreshSidebar();
  return conn;
}

// 模块化一期：转 ES module——跨文件/Python 裸引用消费名挂 window。
// 清单由 eslint no-undef 神谕反推（零启发式）：本文件转模块后，其余

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { buildBitCalcTab };
