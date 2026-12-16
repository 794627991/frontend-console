// 程序员计算器的纯逻辑：整数表达式求值、HEX 模式输入规则（寄存器语义）、DEC 科学浮点求值。
// 不碰 DOM、不碰界面状态；组件层（bit-calc.jsx）与单测都从这里取。
// 标记段 <bit-calc-int> / <bit-calc-hex> / <bit-calc-float> 是单测切源码跑的口子，别改名。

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
    // 示例就是 (0x1F << 2) | 0b101），走低层的 parseAdd 会让括号内位运算
    // 全报"括号不匹配"
    if (peek() === '(') { i++; const v = parseOr(); if (peek() !== ')') throw new Error('括号不匹配'); i++; return v; }
    if (peek() === '~') { i++; return ~parsePrimary() & MASK; }
    if (peek() === '-' && (i + 1 < s.length)) { i++; return (-parsePrimary()) & MASK; }
    if (peek() === '+' && (i + 1 < s.length)) { i++; return parsePrimary() & MASK; }   // 一元 +（2 + +3 要能算）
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
  // C 语言同款（Windows 程序员计算器同款）。位运算别放得比加减还高：那会把
  // 1&2+3 算成 (1&2)+3=3，C 语义是 1&(2+3)=1，结果错误级别（用户实锤严查）。
  // 1<<3+1 按 C 语义 = 1<<(3+1) = 16。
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
    // << >> 合成一个循环：两个独立 while 的话，>> 在前时（8>>1<<2）后者
    // 无人消费报"多余字符"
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
// **主进制参数**（用户令「16进制要全16进制」）：HEX 模式下操作数框里
// 敲 `88` 就是 0x88——纯数字不按十进制读（否则 `AND 88` 在 HEX 模式下算的
// 是十进制 88，和表达式栏同一个毛病）。显式前缀仍然优先。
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
// 框在 HEX 模式下是「位宽定宽的寄存器」，也能拼算式（用户令：敲数字
// 左移并入、写满拒收、运算符后补满宽 0x00000000 占位、「加减乘除取模后面的也要
// 有 16 进制占位」）。规范形态：每个操作数都是 `0x` + 满宽（bits/4 位）大写十六
// 进制，运算符、括号、~ 紧贴接线、不留空格。
//
// 键盘与点按键盘走**同一套**规则（审计实锤：分两套时键盘的 `1(` 残留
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
    // 1/x 键插 '1/(' 而不是做 startsWith('1/') 特判：那个特判对任意位置的
    // 1/ 生效，连按 1/x 两次会拼出 1/1/2 报"无法识别"。普通除法链天然
    // 处理 1/(...) 与 1/2，零特判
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

export { _bcEvalExpr, _bcParseNum, _bcParseRadix, _bcZeroW, _bcHexTok, _bcHexNorm, _bcHexIsPlain,
  _bcHexInsert, _bcHexPush, _bcHexBack, _bcHexFlip, _bcToReg, _bcEvalExprF };
