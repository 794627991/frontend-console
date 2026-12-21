// 程序员计算器的控制器：状态与行为（纯 JS，不碰界面结构）。React 组件（bit-calc.jsx）与单测共用。
// 表达式框的文本规则依赖一个 input 适配对象（attachExpr）：真实页面给 DOM input，测试给假输入框。
// 位格宽度、进制框的显示由组件按状态画；这里只管算出来的 value/bits/res/hist 与表达式框里的文本。
import { rafSlot } from '../core/raf.js';
import {
  _bcEvalExpr, _bcEvalExprF, _bcHexBack, _bcHexFlip, _bcHexInsert, _bcHexNorm, _bcHexPush,
  _bcParseNum, _bcParseRadix, _bcToReg,
} from './bitcalc-pure.js';

export const EXPR_PH = {
  hex: 'HEX 寄存器：敲数字左移并入（1 → 0x00000001，再敲 2 → 0x00000012），写满拒收；运算符后自动补 0x00000000 占位；括号、<< >>、~ 可拼算式，如 (1F<<2)|F；粘贴算式认 0x/0b/0o 前缀；回车计算',
  dec: '表达式：如 3.5*1.2+sqrt(2) / 小数域，支持 ^ 乘方、sqrt/log/ln、回车计算',
};

// 点按键盘：键帽显示字符与实际插入 token 分离（÷→/ ×→* −→-），映射表 KP_TOK。
export const KP_TOK = { '÷': '/', '×': '*', '−': '-', '+': '+', '%': '%', '^': '^',
  '(': null, ')': null, '.': '.', '1/x': '1/(' };   // 1/x 插 '1/(' 带括号（求值器零特判）
// 跨格键：[列跨度, 行跨度]——0 宽键填底行空洞（官方习惯），= 跨两行撑住右下角
export const KP_SPAN = { hex: { '0': [3, 1], '=': [1, 2] }, dec: { '0': [2, 1], '=': [1, 2] } };
export const KEYPADS = {
  hex: [   // 程序员：行2 字母 A–F 满行；行3-5 左列位运算 + 数字九宫格 + 右列四则
    ['CE', '⌫', '(', ')', '%', '±'],
    ['A', 'B', 'C', 'D', 'E', 'F'],
    ['&', '7', '8', '9', '÷', '<<'],
    ['|', '4', '5', '6', '×', '>>'],
    ['^', '1', '2', '3', '−', '='],
    ['~', '0', '', '', '+', ''],
  ],
  dec: [   // 科学：行2 函数带开括号（与行1 括号去重）；行3-6 左列留空保持数字区不挪位
    ['CE', '⌫', '(', ')', '%', '±'],
    ['sqrt(', 'log(', 'ln(', 'abs(', '1/x', '^'],
    ['', '7', '8', '9', '÷', ''],
    ['', '4', '5', '6', '×', ''],
    ['', '1', '2', '3', '−', '='],
    ['', '0', '', '.', '+', ''],
  ],
};
// HEX 模式键帽 → 插入键：÷ × − 是四则的显示形，<< >> 一个键就是一整个移位符
export const HEX_KEY = { '÷': '/', '×': '*', '−': '-', '<<': '<', '>>': '>' };
export const HIST_MAX = 50;

export const maskOf = (bits) => (1n << BigInt(bits)) - 1n;
export const padOf = (bits, radix) => (radix === 16 ? bits / 4 : radix === 2 ? bits : radix === 8 ? Math.ceil(bits / 3) : 0);
export const fmtValue = (v, bits, radix) => v.toString(radix).toUpperCase().padStart(padOf(bits, radix), '0');

/** 字节序交换（大小端互换）：按当前位宽的字节数逐字节倒过来。 */
export function swapBytes(value, bits) {
  let v = 0n;
  const nBytes = bits / 8;
  for (let b = 0; b < nBytes; b++) {
    const byte = (value >> BigInt(b * 8)) & 0xFFn;
    v |= byte << BigInt((nBytes - 1 - b) * 8);
  }
  return v;
}

/** 整值输入框（HEX/DEC/OCT/BIN）里敲的文本 → 值。空串 0；非法返回 null（保持旧值）。
 *  带 0x/0b/0o 前缀按前缀进制；无前缀按框标注进制。按进制构造 BigInt（不经过浮点）。 */
export function parseRadixInput(raw, radix) {
  const t = String(raw).trim().toLowerCase();
  if (!t) return 0n;
  if (/^0x[0-9a-f]+$/.test(t)) return BigInt(t);
  if (/^0b[01]+$/.test(t)) return BigInt(t);
  if (/^0o[0-7]+$/.test(t)) return BigInt(t);
  if (radix === 16 && /^[0-9a-f]+$/.test(t)) return _bcParseRadix(t, 16);
  if (radix === 2 && /^[01]+$/.test(t)) return _bcParseRadix(t, 2);
  if (radix === 8 && /^[0-7]+$/.test(t)) return _bcParseRadix(t, 8);
  if (radix === 10 && /^[0-9]+$/.test(t)) return BigInt(t);
  return null;
}

/** 运算条（AND/OR/XOR/NOT/<< >>）的结果：返回 { value } 或 { err }。op2raw 是操作数框、shiftRaw 是位数框；
 *  modeHex 为真时操作数按 16 进制读。 */
export function applyOp(op, value, bits, modeHex, op2raw, shiftRaw) {
  const MASK = maskOf(bits);
  try {
    if (op === 'and' || op === 'or' || op === 'xor') {
      if (!op2raw) return { err: '需要操作数（左侧输入框）' };
      const o = _bcParseNum(op2raw, modeHex ? 16 : 10);
      const v = op === 'and' ? (value & o) : op === 'or' ? (value | o) : (value ^ o);
      return { value: v & MASK };
    }
    if (op === 'not') return { value: ~value & MASK };
    if (op === 'shl' || op === 'shr') {
      if (!/^[0-9]+$/.test(shiftRaw)) throw new Error('位数无效: ' + (shiftRaw || '(空)'));
      const shn = BigInt(shiftRaw);
      if (shn > 1024n) throw new Error('位数过大: ' + shiftRaw);
      if (shn >= BigInt(bits)) return { value: 0n };
      return { value: op === 'shl' ? (value << shn) & MASK : value >> shn };
    }
    return { value };
  } catch (err) {
    return { err: '操作数无效: ' + err.message };
  }
}

/** 历史：= 成功即记录，同一个表达式只留最新一条、最多 HIST_MAX 条（最新在前）。 */
export function histAddItem(items, expr, res) {
  return [{ expr, res }].concat(items.filter((h) => h.expr !== expr)).slice(0, HIST_MAX);
}

/** 启动拉回来的历史与本地合并：本地先到的留着，远端只补本地没有的表达式，保序截断。 */
export function histMerge(local, remote) {
  const clean = (Array.isArray(remote) ? remote : [])
    .filter((h) => h && typeof h.expr === 'string' && typeof h.res === 'string');
  const have = new Set(local.map((h) => h.expr));
  return local.concat(clean.filter((h) => !have.has(h.expr))).slice(0, HIST_MAX);
}

// ---- 时间戳换算：秒/毫秒/0x 自动识别 → 本地/UTC/相对；反向 datetime-local 出三形态 ----
const _p2 = (n) => String(n).padStart(2, '0');
export const fmtDate = (d) => `${d.getFullYear()}-${_p2(d.getMonth() + 1)}-${_p2(d.getDate())} ${_p2(d.getHours())}:${_p2(d.getMinutes())}:${_p2(d.getSeconds())}`;
export function relTime(d, now) {
  const diff = (now - d.getTime()) / 1000;
  const fut = diff < 0; const a = Math.abs(diff);
  let s;
  if (a < 60) s = Math.round(a) + ' 秒';
  else if (a < 3600) s = Math.round(a / 60) + ' 分钟';
  else if (a < 86400) s = Math.round(a / 3600) + ' 小时';
  else if (a < 86400 * 365) s = Math.round(a / 86400) + ' 天';
  else s = (a / 86400 / 365).toFixed(1) + ' 年';
  return fut ? s + '后' : s + '前';
}

/** 时间戳输入 → 四行（本地/UTC/相对/HEX）。返回 { rows } 或 { err }。 */
export function tsConvert(text, now) {
  const t = String(text).trim().toLowerCase();
  if (!t) return { rows: [] };
  let ms;
  try {
    if (/^0x[0-9a-f]+$/.test(t)) ms = Number(BigInt(t)) * 1000;          // 0x 视作秒
    else if (/^[0-9]{13,}$/.test(t)) ms = Number(t);                     // 13 位以上 → 毫秒
    else if (/^[0-9]+$/.test(t)) ms = Number(t) * 1000;                  // 常规秒
    else return { err: '无法识别（支持秒/毫秒/0x）' };
  } catch (_) { return { rows: [] }; }
  const d = new Date(ms);
  if (isNaN(d)) return { err: '超出时间范围' };
  // 四行都到秒为止：输入的毫秒时间戳带非零毫秒时，toISOString() 的尾巴是「.123Z」
  const utc = d.toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, '');
  return { rows: [
    ['本地', fmtDate(d)], ['UTC', utc], ['相对', relTime(d, now)],
    ['HEX', '0x' + Math.floor(ms / 1000).toString(16).toUpperCase()],
  ] };
}

/** datetime-local 的值 → 三行（秒/毫秒/HEX）；1970 前负秒按 32 位补码十六进制。 */
export function tsReverse(dtValue) {
  if (!dtValue) return [];
  const d = new Date(dtValue);
  if (isNaN(d)) return [];
  const sec = Math.floor(d.getTime() / 1000);
  const hex = sec < 0 ? '0x' + BigInt.asUintN(32, BigInt(sec)).toString(16).toUpperCase()
                      : '0x' + sec.toString(16).toUpperCase();
  return [['秒', String(sec)], ['毫秒', String(d.getTime())], ['HEX', hex]];
}

// ---- 控制器：几组 builder 共享一个 ctx（单个函数长度守在 200 行以内） ----

const ONES = new Set(['and', 'or', 'xor', 'not', 'shl', 'shr']);

/** 建共享上下文（状态、订阅、emit、表达式框引用与同步）。 */
function makeCtx(opt) {
  const doc = opt.doc || (typeof document !== 'undefined' ? document : { activeElement: null });
  const doFetch = opt.fetch || ((...a) => fetch(...a));
  const ctx = {
    doc, doFetch, signal: opt.signal, exprEl: null,
    state: { bits: 32, value: 0n, kpMode: 'hex', res: '', resErr: false, hist: [], sheet: 'ts' },
    subs: new Set(),
    // 框里的文本不再代表寄存器的值：DEC 模式下值被位格 / 运算条 / 进制框这类不经框的入口改过，框没跟着
    // 回写。读它的两处：切模式（setMode，不拿它结算）与 DEC 模式失焦重算（onBlur，不拿它求值）；框被写回
    // 值的写法、用户回到框里输入、切完模式，都清掉。
    // 不进 state：它不参与重画
    exprStale: false,
  };
  ctx.emit = (patch) => {
    ctx.state = Object.assign({}, ctx.state, patch);
    for (const fn of Array.from(ctx.subs)) {
      try { fn(ctx.state); } catch (e) { console.error('[bitcalc] 订阅者抛错', e); }
    }
  };
  ctx.get = () => ctx.state;
  ctx.subscribe = (fn) => { ctx.subs.add(fn); return () => ctx.subs.delete(fn); };
  ctx.attachExpr = (el) => { ctx.exprEl = el; };
  ctx.MASK = () => maskOf(ctx.state.bits);
  ctx.fmt = (v, radix) => fmtValue(v, ctx.state.bits, radix);
  ctx.isExprActive = () => !!ctx.exprEl && doc.activeElement === ctx.exprEl;
  // 表达式框 ↔ 位格 双向同步：HEX 模式下真值改了回写 0x 形态；正在编辑算式（含运算符）时不打断，除非 force。
  // DEC 科学模式框里是算式，一律不回写。回写成功 = 框与值重新对上
  ctx.syncExprFromValue = (force) => {
    const el = ctx.exprEl, state = ctx.state;
    if (!el || state.kpMode === 'dec') return;
    if (!force && ctx.isExprActive() && /[+\-*/%&|^~<>()]/.test(el.value)) return;
    let text;
    try { text = '0x' + ctx.fmt(state.value, 16); } catch (_) { return; }
    if (el.value !== text) el.value = text;
    ctx.exprStale = false;
  };
  return ctx;
}

/** 位格 / 进制框 / 运算条那一组入口。 */
function wireValueOps(ctx) {
  const { emit, syncExprFromValue, MASK } = ctx;
  const render = () => { emit({}); syncExprFromValue(); };
  // 这一组入口都不经表达式框改值。DEC 模式的框是算式、不回写，值改了之后框里的文本就不再代表寄存器的值，
  // 记一笔（exprStale），切模式时不拿它结算；HEX 模式框跟着回写，没有这件事
  const valueChanged = () => { if (ctx.state.kpMode === 'dec') ctx.exprStale = true; syncExprFromValue(); };
  const setValue = (v) => { emit({ value: v & MASK() }); valueChanged(); };
  const setRes = (text, err) => emit({ res: text, resErr: !!err });
  const setBits = (bits) => { emit({ bits: +bits, value: ctx.state.value & maskOf(+bits) }); valueChanged(); };
  const toggleBit = (idx) => {
    emit({ value: (ctx.state.value ^ (1n << BigInt(idx))) & MASK() });
    valueChanged();
  };
  const swap = () => { emit({ value: swapBytes(ctx.state.value, ctx.state.bits) }); valueChanged(); };
  const clear = () => { emit({ value: 0n }); valueChanged(); };
  const runOp = (op, op2raw, shiftRaw) => {
    if (!ONES.has(op)) return;
    const r = applyOp(op, ctx.state.value, ctx.state.bits, ctx.state.kpMode === 'hex',
      String(op2raw || '').trim().toLowerCase(), String(shiftRaw || '').trim());
    if (r.err) { emit({ res: r.err, resErr: true }); return; }
    emit({ value: r.value, res: '', resErr: false });
    valueChanged();
  };
  const onRadixInput = (radix, raw) => {
    const v = parseRadixInput(raw, radix);
    if (v === null) return;
    emit({ value: v & MASK() });
    valueChanged();
  };
  const onRadixBlur = () => render();
  return { render, setValue, setRes, setBits, toggleBit, swap, clear, runOp, onRadixInput, onRadixBlur };
}

/** 表达式框的 HEX 寄存器语义与 DEC 科学模式（键盘与点按键盘共用同一套规则）。 */
function wireExpr(ctx) {
  const { emit, syncExprFromValue } = ctx;
  const st = () => ctx.state;
  const FULL_W = () => '0x' + ctx.fmt(st().value, 16);
  const pushHexDigit = (ch, useLast) => {
    const el = ctx.exprEl;
    const pos = useLast ? 'last' : (el.selectionStart ?? el.value.length);
    const r = _bcHexPush(el.value, ch, st().bits, pos);
    if (r.full) return true;                         // 写满：拒收，框和值都不动
    el.value = r.text;
    el.setSelectionRange(r.end, r.end);
    let v;
    try { v = _bcEvalExpr(r.text, st().bits, 16) & ctx.MASK(); }
    catch (_) { v = r.value; }                       // 拼到一半（如括号没闭合）至少当前段的值对
    emit({ value: v });
    syncExprFromValue();
    return true;
  };
  const feedHexDigit = () => {
    const el = ctx.exprEl;
    const raw = el.value.trim().replace(/\s+/g, '');
    const m = /^(0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|[0-9a-fA-F]+)/.exec(raw);
    if (!m || m[0].length !== raw.length) return false;
    const lit = m[0];
    if (/^0[bB]$/.test(lit)) return false;
    const body = lit.replace(/^0[xXbBoO]/, '').replace(/^0+/, '');
    const wide = /^0[bB]/.test(lit) ? 1 : /^0[oO]/.test(lit) ? 3 : 4;
    const v = body ? BigInt(/^0[xXbBoO]/.test(lit) ? lit.toLowerCase() : '0x' + body) : 0n;
    if (body.length * wide > st().bits + wide || v > ctx.MASK()) {
      el.value = FULL_W();
      const end = el.value.length;
      el.setSelectionRange(end, end);
      return true;
    }
    emit({ value: v });
    syncExprFromValue();
    el.value = FULL_W();
    const end = el.value.length;
    el.setSelectionRange(end, end);
    return true;
  };
  const liveEval = () => {
    if (!ctx.exprEl) return;
    if (st().kpMode === 'hex' && feedHexDigit()) return;
    const src = ctx.exprEl.value.trim();
    if (!src) return;
    try {
      let v;
      if (st().kpMode === 'dec') {
        const f = _bcEvalExprF(src);
        if (!isFinite(f)) return;
        v = _bcToReg(f, st().bits);
      } else {
        v = _bcEvalExpr(src, st().bits, 16);
      }
      emit({ value: v & ctx.MASK() });
      syncExprFromValue();
    } catch (_) { /* 写到一半的表达式：静默，旧值不动 */ }
  };
  const hexInsert = (key) => {
    const el = ctx.exprEl;
    const next = _bcHexInsert(_bcHexNorm(el.value, st().bits), key, st().bits);
    if (next === null) return;
    el.value = next;
    el.setSelectionRange(next.length, next.length);
    liveEval();
  };
  const hexAfterInput = () => {
    const el = ctx.exprEl;
    if (!el.value.trim()) {
      // 删空了值也得归零（否则框空着、HEX 框还是旧值）
      emit({ value: 0n, res: '', resErr: false }); syncExprFromValue(); return;
    }
    if (feedHexDigit()) { if (st().res) emit({ res: '', resErr: false }); return; }
    if (el.selectionStart === el.value.length) {
      const norm = _bcHexNorm(el.value, st().bits);
      if (norm !== el.value) {
        el.value = norm;
        el.setSelectionRange(norm.length, norm.length);
      }
    }
    liveEval();
  };
  // rAF 合并：连续敲键时一帧只重算一次（DEC 模式走这条；HEX 模式同步算，输入框文本要即时规范化）
  let liveSlot = null;
  const liveQueue = () => {
    if (!liveSlot) liveSlot = rafSlot(liveEval, ctx.signal);
    liveSlot.ask();
  };
  return { pushHexDigit, feedHexDigit, liveEval, hexInsert, hexAfterInput, liveQueue };
}

/** DEC 结果行与历史里的写法（整数不带小数尾巴，小数最多 12 位去尾零）。 */
function decResultText(v, nv) {
  return '= ' + (Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(12))) + ' · 位格 ' + nv);
}

/** 历史 / 模式 / 点按键盘 / 键盘事件那一组入口。 */
function wireInteract(ctx, ex) {
  const { emit, syncExprFromValue } = ctx;
  const st = () => ctx.state;
  const { hexInsert, pushHexDigit, hexAfterInput, liveQueue, liveEval } = ex;
  const histSave = () => {
    try { ctx.doFetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ calc_history: st().hist }) }); } catch (_) {}
  };
  const histAdd = (expr, res) => { emit({ hist: histAddItem(st().hist, expr, res) }); histSave(); };
  const clearHist = () => { emit({ hist: [] }); histSave(); };
  const setSheet = (sheet) => emit({ sheet });
  const doEval = () => {
    const exprEl = ctx.exprEl;
    if (!exprEl) return;
    const src = exprEl.value.trim();
    if (!src) return;
    try {
      if (st().kpMode === 'dec') {
        const v = _bcEvalExprF(src);
        if (!isFinite(v)) throw new Error('结果非有限数');
        const nv = _bcToReg(v, st().bits);
        const text = decResultText(v, nv);
        emit({ value: nv, res: text, resErr: false });
        syncExprFromValue();
        histAdd(src, text);
      } else {
        const nv = _bcEvalExpr(src, st().bits, 16);
        const text = '= 0x' + fmtValue(nv, st().bits, 16) + ' · ' + nv;
        emit({ value: nv, res: text, resErr: false });
        syncExprFromValue(true);
        histAdd(src, text);
      }
    } catch (err) {
      emit({ res: err.message, resErr: true });
    }
  };
  const composing = (e) => !!(e && (e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing)));
  const onKeydown = (e) => {
    const exprEl = ctx.exprEl;
    if (!exprEl) return;
    if (composing(e)) return;
    // 回车提交排在修饰键放行之前：两种键盘模式都提交，带 Ctrl / Alt 的回车一样提交
    if (e.key === 'Enter') { e.preventDefault(); doEval(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const bits = st().bits;
    if (st().kpMode === 'hex' && e.key === 'Backspace'
        && exprEl.selectionStart === exprEl.value.length && exprEl.selectionEnd === exprEl.value.length) {
      e.preventDefault();
      const next = _bcHexBack(exprEl.value, bits);
      exprEl.value = next;
      exprEl.setSelectionRange(next.length, next.length);
      hexAfterInput();
      return;
    }
    if (e.key.length !== 1) return;
    if (st().kpMode === 'hex') {
      if (/^[0-9a-fA-F]$/.test(e.key)) { e.preventDefault(); pushHexDigit(e.key); return; }
      if (e.key === '=') { e.preventDefault(); doEval(); return; }
      if (/[+\-*/%&|^~<>()]/.test(e.key)) { e.preventDefault(); hexInsert(e.key); return; }
      e.preventDefault();
    }
  };
  const onInput = (e) => {
    if (composing(e)) return;
    // 用户回到框里输入了：之后切模式照旧结算框
    ctx.exprStale = false;
    if (st().kpMode === 'hex') { hexAfterInput(); return; }
    liveQueue();
  };
  const onBlur = () => {
    const exprEl = ctx.exprEl;
    if (!exprEl) return;
    // 框里是过期的旧文本（值被位格那一侧改过，用户还没往框里放东西）：失焦重算也听值的，跳过这一拍
    // （用户拍板「听值的」，同 setMode）。标记不清：之后切模式照旧听值的；用户一旦在框里输入，input 会清
    if (st().kpMode !== 'hex') { if (!ctx.exprStale) liveEval(); return; }
    const text = exprEl.value;
    if (text.trim()) {
      try { _bcEvalExpr(text, st().bits, 16); }
      catch (_) { syncExprFromValue(true); return; }
      const norm = _bcHexNorm(text, st().bits);
      if (norm !== text) exprEl.value = norm;
      return;
    }
    syncExprFromValue(true);
  };
  // 切模式是同一个值的另一种显示，寄存器的值不动。下面两种情况框里没有要结算的算式，不从框里回读：
  // 框里就是当前值的写法（切过来时写的、或回写进去的）——64 位的值写成十进制再读回来要过浮点，
  // 超过 2^53 就不再是原来的数；值被位格 / 运算条 / 进制框改过而框还没跟上（exprStale）——听值的
  // （用户拍板「听值的」）：框里过期的旧文本没有结算权，哪怕里面是敲了一半的算式。
  // 其余（框里是别的算式、还没结算的）才结算；算不了的保留值、不从框里回读，框由下面 HEX 模式的回写换成值的写法
  const setMode = (next) => {
    const exprEl = ctx.exprEl;
    if (!exprEl || next === st().kpMode) return;
    if (next !== 'dec' && next !== 'hex') return;
    const prev = st().kpMode;
    const shownIn = (mode, v) => (mode === 'dec' ? String(v) : '0x' + ctx.fmt(v, 16));
    const keepValue = ctx.exprStale || exprEl.value.trim() === shownIn(prev, st().value);
    let ok = true;
    let nv = st().value;
    if (!keepValue && prev === 'dec') {
      try {
        const f = _bcEvalExprF(exprEl.value.trim());
        if (!isFinite(f)) ok = false;
        else nv = _bcToReg(f, st().bits);
      } catch (_) { ok = false; }
    } else if (!keepValue) {
      try { nv = _bcEvalExpr(exprEl.value.trim(), st().bits, 16) & ctx.MASK(); }
      catch (_) { ok = false; }
    }
    if (ok) nv = nv & ctx.MASK();
    emit({ kpMode: next, value: ok ? nv : st().value, res: '', resErr: false });
    if (ok) {
      exprEl.value = shownIn(next, st().value);
      const end = exprEl.value.length;
      exprEl.setSelectionRange(end, end);
    }
    ctx.exprStale = false;
    syncExprFromValue();
  };
  return { doEval, clearHist, setSheet, onKeydown, onInput, onBlur, setMode };
}

/** 点按键盘（含 ⌫ / ± / CE / =）。 */
function wireTap(ctx, ex, doEval) {
  const { emit, syncExprFromValue } = ctx;
  const st = () => ctx.state;
  const { pushHexDigit, hexInsert, hexAfterInput, liveEval } = ex;
  const tap = (k) => {
    const exprEl = ctx.exprEl;
    if (!exprEl) return;
    exprEl.focus();
    // 点按键盘也是往框里输入：从这里起框里的文本代表用户的意思，不再是过期的旧文本
    ctx.exprStale = false;
    if (k === 'CE') {
      exprEl.value = ''; emit({ res: '', resErr: false });
      if (st().kpMode === 'hex') { emit({ value: 0n }); syncExprFromValue(); }
      return;
    }
    if (k === '⌫') {
      if (st().kpMode === 'hex') {
        const next = _bcHexBack(exprEl.value, st().bits);
        exprEl.value = next;
        exprEl.setSelectionRange(next.length, next.length);
        hexAfterInput();
        return;
      }
      const p = exprEl.selectionStart ?? exprEl.value.length;
      const before = exprEl.value.slice(0, p);
      const multi = ['sqrt(', 'log(', 'ln(', 'abs(', '<<', '>>'].find((t) => before.endsWith(t));
      if (multi) exprEl.setRangeText('', p - multi.length, p, 'end');
      else exprEl.setRangeText('', Math.max(0, p - 1), p, 'end');
      liveEval();
      return;
    }
    if (k === '=') { doEval(); return; }
    if (k === '±') {
      if (st().kpMode === 'hex') {
        const next = _bcHexFlip(exprEl.value, st().bits);
        if (next === null) return;
        exprEl.value = next;
        exprEl.setSelectionRange(next.length, next.length);
        liveEval();
        return;
      }
      const val = exprEl.value;
      const p = exprEl.selectionStart ?? val.length;
      const m = /(0[xXbBoO])?[0-9a-fA-F.]+$/.exec(val.slice(0, p));
      if (!m) { exprEl.setRangeText('-', p, p, 'end'); liveEval(); return; }
      const start = p - m[0].length;
      if (val.slice(start - 1, start) === '-') exprEl.setRangeText('', start - 1, start, 'end');
      else exprEl.setRangeText('-', start, start, 'end');
      liveEval();
      return;
    }
    if (st().kpMode === 'hex') {
      const key = Object.prototype.hasOwnProperty.call(HEX_KEY, k) ? HEX_KEY[k] : k;
      if (/^[0-9a-fA-F]$/.test(key)) { pushHexDigit(key, true); if (st().res) emit({ res: '', resErr: false }); return; }
      if (/^[+\-*/%&|^~<>()]$/.test(key)) hexInsert(key);
      return;
    }
    let tok = Object.prototype.hasOwnProperty.call(KP_TOK, k) ? KP_TOK[k] : null;
    if (tok === null) tok = /[0-9a-fA-F.()]/.test(k) ? k : ' ' + k + ' ';
    const p = exprEl.selectionStart ?? exprEl.value.length;
    exprEl.setRangeText(tok, p, p, 'end');
    liveEval();
  };
  return tap;
}

/** 历史回填：把表达式写回框里，按当前模式规范化后立刻重算。 */
function wireHist(ctx, ex) {
  const st = () => ctx.state;
  const { liveEval } = ex;
  const onHistPick = (item) => {
    const exprEl = ctx.exprEl;
    if (!exprEl || !item) return;
    exprEl.value = item.expr;
    exprEl.focus();
    ctx.exprStale = false;                         // 回填进框的是用户挑的算式，不再是过期的旧文本
    if (st().kpMode === 'hex') {
      const norm = _bcHexNorm(exprEl.value, st().bits);
      if (norm !== exprEl.value) exprEl.value = norm;
    }
    const end = exprEl.value.length;
    exprEl.setSelectionRange(end, end);
    liveEval();
  };
  // 启动拉取历史（config 持久化）：响应到达时合并而非整体替换
  const loadHist = () => {
    (async () => {
      try {
        const j = await (await ctx.doFetch('/api/theme')).json();
        if (Array.isArray(j.calc_history)) ctx.emit({ hist: histMerge(st().hist, j.calc_history) });
      } catch (_) {}
    })();
  };
  return { onHistPick, loadHist };
}

/** 建一个计算器控制器。opt：doc（取 activeElement；默认 document）、fetch（默认全局 fetch）、
 *  signal（宿主销毁信号，作废后合帧的 DEC 求值不再跑）。
 *  返回 { get, subscribe, attachExpr, onKeydown, onInput, onBlur, tap, setMode, doEval, ... }。 */
export function createBitCalc(opt = {}) {
  const ctx = makeCtx(opt);
  const ops = wireValueOps(ctx);
  const ex = wireExpr(ctx);
  const it = wireInteract(ctx, ex);
  const tap = wireTap(ctx, ex, it.doEval);
  const hist = wireHist(ctx, ex);
  return Object.assign({}, ops, ex, it, hist, {
    get: ctx.get, subscribe: ctx.subscribe, attachExpr: ctx.attachExpr,
    tap, syncExprFromValue: ctx.syncExprFromValue,
  });
}
