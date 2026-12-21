// 程序员计算器的自测：控制器（bitcalc-ctl.js）的纯函数与行为、哈希面板控制器、
// 组件（bit-calc.jsx 转译产物）结构与 buildBitCalcTab 装配。旧的求值器 / HEX 文本规则 /
// 哈希过期保护用例在 bit-calc-radix.test.mjs、bit-calc-hex.test.mjs、guard-gaps.test.mjs。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

// 组件依赖的宿主模块换成只记调用的替身（转译产物顶层就要 import 它们）
const LOG = 'globalThis.__bcLog = globalThis.__bcLog || {};\n';
stubWeb('core/util.js', LOG + `
export const connections = (globalThis.__bcConn = globalThis.__bcConn || {});
export const tabs = { get children() { return globalThis.__bcTabs.children; },
  querySelector: (...a) => globalThis.__bcTabs.querySelector(...a),
  insertBefore: (...a) => globalThis.__bcTabs.insertBefore(...a) };
export const termArea = { get children() { return globalThis.__bcTerm.children; },
  querySelector: (...a) => globalThis.__bcTerm.querySelector(...a),
  appendChild: (...a) => globalThis.__bcTerm.appendChild(...a) };
export function showBanner(text) { (globalThis.__bcLog.banners = globalThis.__bcLog.banners || []).push(String(text)); }`);
stubWeb('core/tabs.js', LOG + `
export function addTabDisposed(fn) { (globalThis.__bcDisposed = globalThis.__bcDisposed || []).push(fn); }
export function _initTabDrag() {}
export function switchTab(pid) { (globalThis.__bcLog.switched = globalThis.__bcLog.switched || []).push(pid); }
export function tabClose(pid) { (globalThis.__bcLog.closed = globalThis.__bcLog.closed || []).push(pid); }
export function tabSignal() { return new AbortController().signal; }`);
stubWeb('term/sidebar.js', LOG + 'export function refreshSidebar() { globalThis.__bcLog.refresh = (globalThis.__bcLog.refresh || 0) + 1; }');

const ctl = await web('tools/bitcalc-ctl.js');
const { createHashPanel, dragHandlers, fmtSize, HASH_NAMES } = await web('tools/bit-calc-hash.js');
const { BitCalcApp, groupsPerRow, buildBitCalcTab } = await web('tools/bit-calc.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 可控的假请求：GET 回 calc_history，POST 记下来。 */
function rig(opt = {}) {
  const state = { get: [], posts: [] };
  let focused = null;
  const c = ctl.createBitCalc({
    doc: opt.doc || { get activeElement() { return focused; } },
    fetch: (url, o) => {
      if (o && o.method === 'POST') { state.posts.push([url, JSON.parse(o.body)]); return Promise.resolve({ json: async () => ({}) }); }
      state.get.push(url);
      return Promise.resolve({ json: async () => opt.getJson || {} });
    },
  });
  const mkEl = () => {
    const el = { _v: '', sel: 0,
      setSelectionRange(a) { this.sel = a; }, get selectionStart() { return this.sel; }, get selectionEnd() { return this.sel; },
      focus() { focused = el; }, setRangeText(t, a, b) { this.value = this.value.slice(0, a) + t + this.value.slice(b); this.sel = a + t.length; } };
    Object.defineProperty(el, 'value', { get: () => el._v, set: (v) => { v = String(v); if (v !== el._v) { el._v = v; el.sel = v.length; } } });
    return el;
  };
  const e = mkEl();
  e.value = '0x00000000';
  c.attachExpr(e);
  return { c, state, mkEl, expr: e, focusOff() { focused = null; } };
}

// ---- 控制器纯函数 ----

test('运算条：AND/OR/XOR/NOT 与移位（位宽掩码、操作数进制、错误文案）', () => {
  assert.deepEqual(ctl.applyOp('and', 0xF0n, 8, true, '0f', ''), { value: 0n });
  assert.deepEqual(ctl.applyOp('or', 0xF0n, 8, true, '0f', ''), { value: 0xFFn });
  assert.deepEqual(ctl.applyOp('xor', 0xFFn, 8, false, '15', ''), { value: 0xF0n });
  assert.deepEqual(ctl.applyOp('not', 0n, 8, true, '', ''), { value: 0xFFn });
  assert.deepEqual(ctl.applyOp('shl', 1n, 8, true, '', '9'), { value: 0n }, '移过位宽归零');
  assert.deepEqual(ctl.applyOp('shl', 0x80n, 8, true, '', '1'), { value: 0n }, '左移溢出截断');
  assert.deepEqual(ctl.applyOp('shr', 0x80n, 8, true, '', '7'), { value: 1n });
  assert.equal(ctl.applyOp('and', 1n, 8, true, '', '').err, '需要操作数（左侧输入框）');
  assert.match(ctl.applyOp('shl', 1n, 8, true, '', '一次').err, /操作数无效: 位数无效: 一次/);
  assert.match(ctl.applyOp('shl', 1n, 8, true, '', '2000').err, /位数过大: 2000/);
  assert.deepEqual(ctl.applyOp('zzz', 5n, 8, true, '', ''), { value: 5n }, '未知运算原样返回');
});

test('整值框解析：各进制、前缀优先、非法返回 null、空串归零', () => {
  assert.equal(ctl.parseRadixInput('ff', 16), 255n);
  assert.equal(ctl.parseRadixInput('0x10', 10), 16n, '前缀优先于框的进制');
  assert.equal(ctl.parseRadixInput('0b101', 16), 5n);
  assert.equal(ctl.parseRadixInput('17', 8), 15n);
  assert.equal(ctl.parseRadixInput('101', 2), 5n);
  assert.equal(ctl.parseRadixInput('42', 10), 42n);
  assert.equal(ctl.parseRadixInput('  ', 16), 0n);
  assert.equal(ctl.parseRadixInput('zz', 16), null);
  assert.equal(ctl.parseRadixInput('2', 2), null);
  assert.equal(ctl.parseRadixInput('8', 8), null);
  assert.equal(ctl.parseRadixInput('ff', 10), null);
});

test('格式化与字节交换：fmtValue 按位宽补零，swapBytes 按字节反转', () => {
  assert.equal(ctl.fmtValue(0xABn, 16, 16), '00AB');
  assert.equal(ctl.fmtValue(5n, 32, 2), '0'.repeat(29) + '101');
  assert.equal(ctl.fmtValue(0o17n, 16, 8), '000017');
  assert.equal(ctl.fmtValue(15n, 8, 10), '15');
  assert.equal(ctl.swapBytes(0x12345678n, 32), 0x78563412n);
  assert.equal(ctl.swapBytes(0x1234n, 16), 0x3412n);
  assert.equal(ctl.swapBytes(0x12n, 8), 0x12n);
  assert.equal(ctl.maskOf(8), 0xFFn);
  assert.equal(ctl.padOf(64, 16), 16);
});

test('历史：同名表达式提到最前、上限 50；远端合并只补新表达式', () => {
  let h = [];
  for (let i = 0; i < 55; i++) h = ctl.histAddItem(h, 'e' + i, 'r' + i);
  assert.equal(h.length, ctl.HIST_MAX);
  assert.equal(h[0].expr, 'e54');
  h = ctl.histAddItem(h, 'e10', '新');
  assert.equal(h.length, 50);
  assert.deepEqual(h[0], { expr: 'e10', res: '新' });
  assert.equal(h.filter((x) => x.expr === 'e10').length, 1);
  const m = ctl.histMerge([{ expr: 'a', res: '1' }], [{ expr: 'a', res: '旧' }, { expr: 'b', res: '2' }, null, { expr: 1 }]);
  assert.deepEqual(m.map((x) => x.expr), ['a', 'b']);
  assert.equal(m[0].res, '1', '本地先到的留着');
  assert.deepEqual(ctl.histMerge([], '坏数据'), []);
});

test('时间戳换算：秒 / 毫秒 / 0x 识别，反向含 1970 前负秒补码', () => {
  const now = Date.UTC(2026, 0, 1, 0, 0, 0);
  const sec = 1700000000;
  const r = ctl.tsConvert(String(sec), now);
  assert.equal(r.rows.find((x) => x[0] === 'UTC')[1], '2023-11-14 22:13:20');
  assert.equal(r.rows.find((x) => x[0] === 'HEX')[1], '0x6553F100');
  const ms = ctl.tsConvert(String(sec * 1000), now);
  assert.equal(ms.rows.find((x) => x[0] === 'UTC')[1], '2023-11-14 22:13:20', '毫秒按毫秒读');
  // 带非零毫秒的毫秒时间戳：UTC 行与本地行、与秒级时间戳是同一个写法（到秒为止）
  const frac = ctl.tsConvert(String(sec * 1000 + 123), now);
  assert.equal(frac.rows.find((x) => x[0] === 'UTC')[1], '2023-11-14 22:13:20', 'UTC 行不带毫秒、不带 Z');
  assert.match(frac.rows.find((x) => x[0] === '本地')[1], /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/, '与本地行同一格式');
  assert.equal(ctl.tsConvert('0x6553F100', now).rows[1][1], '2023-11-14 22:13:20');
  assert.deepEqual(ctl.tsConvert('', now), { rows: [] });
  assert.match(ctl.tsConvert('abc', now).err, /无法识别/);
  const rev = ctl.tsReverse('2000-01-01T00:00:00');
  assert.equal(rev[0][0], '秒');
  assert.equal(rev[1][1], String(new Date('2000-01-01T00:00:00').getTime()));
  assert.equal(rev[2][0], 'HEX');
  const neg = ctl.tsReverse('1969-12-31T23:59:59');
  assert.equal(neg[2][1], '0x' + BigInt.asUintN(32, BigInt(Math.floor(new Date('1969-12-31T23:59:59').getTime() / 1000))).toString(16).toUpperCase(), '负秒按 32 位补码');
  assert.deepEqual(ctl.tsReverse(''), []);
  assert.match(ctl.relTime(new Date(now + 5 * 60 * 1000), now), /5 分钟后/);
  assert.match(ctl.relTime(new Date(now - 2 * 3600 * 1000), now), /2 小时前/);
});

// ---- 控制器行为 ----

test('值操作：位宽切换截断、位格翻转、Swap、Clear 都通知订阅者并回写表达式框', () => {
  const r = rig();
  const seen = [];
  const off = r.c.subscribe((s) => seen.push(s.value));
  r.c.setValue(0x12345678n);
  assert.equal(r.c.get().value, 0x12345678n);
  assert.equal(r.expr.value, '0x12345678');
  r.c.setBits(16);
  assert.equal(r.c.get().value, 0x5678n);
  assert.equal(r.expr.value, '0x5678');
  r.c.toggleBit(0);
  assert.equal(r.c.get().value, 0x5679n);
  r.c.swap();
  assert.equal(r.c.get().value, 0x7956n);
  r.c.clear();
  assert.equal(r.c.get().value, 0n);
  r.c.setRes('错', true);
  assert.deepEqual([r.c.get().res, r.c.get().resErr], ['错', true]);
  r.c.render();
  off();
  const n = seen.length;
  r.c.clear();
  assert.equal(seen.length, n, '退订后不再通知');
});

test('整值框输入：解析成功改值，非法保持旧值；失焦走 render 重画', () => {
  const r = rig();
  r.c.setBits(8);
  r.c.onRadixInput(16, 'ab');
  assert.equal(r.c.get().value, 0xABn);
  r.c.onRadixInput(10, '12');
  assert.equal(r.c.get().value, 12n);
  r.c.onRadixInput(16, 'zz');
  assert.equal(r.c.get().value, 12n, '非法不动');
  r.c.onRadixInput(10, '300');
  assert.equal(r.c.get().value, 44n, '超出位宽按掩码截断');
  r.c.onRadixBlur();
  assert.equal(r.c.get().value, 44n);
});

test('运算条入口：错误落 resErr、成功改值并清完全屏错误、未知 op 忽略', () => {
  const r = rig();
  r.c.setBits(8); r.c.setValue(0xF0n);
  r.c.runOp('and', '0f', '');
  assert.equal(r.c.get().value, 0n);
  r.c.runOp('and', '', '');
  assert.equal(r.c.get().resErr, true);
  assert.match(r.c.get().res, /需要操作数/);
  r.c.runOp('bogus', '', '');
  assert.equal(r.c.get().value, 0n);
  r.c.runOp('or', '01', '');
  assert.deepEqual([r.c.get().value, r.c.get().res, r.c.get().resErr], [1n, '', false]);
});

test('历史写入：= 成功记一条并 POST /api/theme，重复表达式只留最新；清空发空数组', () => {
  const r = rig();
  r.c.setBits(8);
  r.expr.value = '1+2';
  r.c.doEval();
  assert.equal(r.c.get().value, 3n);
  assert.equal(r.c.get().res, '= 0x03 · 3');
  assert.equal(r.c.get().hist.length, 1);
  assert.deepEqual(r.state.posts.at(-1)[1], { calc_history: [{ expr: '1+2', res: '= 0x03 · 3' }] });
  r.expr.value = '1+2'; r.c.doEval();
  assert.equal(r.c.get().hist.length, 1);
  r.expr.value = 'ff'; r.c.doEval();
  assert.equal(r.c.get().hist[0].expr, 'ff');
  r.expr.value = 'zz'; r.c.doEval();
  assert.equal(r.c.get().resErr, true);
  assert.equal(r.c.get().hist.length, 2, '失败不入历史');
  r.c.clearHist();
  assert.deepEqual(r.c.get().hist, []);
  assert.deepEqual(r.state.posts.at(-1), ['/api/theme', { calc_history: [] }]);
});

test('启动拉取历史：GET /api/theme 后与本地合并，非数组忽略', async () => {
  const r = rig({ getJson: { calc_history: [{ expr: 'a', res: '1' }] } });
  r.c.loadHist();
  await new Promise((res) => setImmediate(res));
  assert.deepEqual(r.state.get, ['/api/theme']);
  assert.deepEqual(r.c.get().hist, [{ expr: 'a', res: '1' }]);
  const r2 = rig({ getJson: { calc_history: '坏' } });
  r2.c.loadHist();
  await new Promise((res) => setImmediate(res));
  assert.deepEqual(r2.c.get().hist, []);
});

test('面板状态：双 sheet 切换、历史回填到表达式框并重算', () => {
  const r = rig();
  assert.equal(r.c.get().sheet, 'ts');
  r.c.setSheet('hist');
  assert.equal(r.c.get().sheet, 'hist');
  r.c.setSheet('ts');
  assert.equal(r.c.get().sheet, 'ts');
  r.expr.value = '0x00000000';
  r.c.onHistPick({ expr: '10+1', res: '= 0x0B · 11' });
  assert.equal(r.expr.value, '0x00000010+0x00000001', 'HEX 模式回填先规范化再算；聚焦着不被打断');
  assert.equal(r.c.get().value, 0x11n);
  r.c.onHistPick(null);
  assert.equal(r.expr.value, '0x00000010+0x00000001');
  r.focusOff();
  r.c.setValue(7n);
  assert.equal(r.expr.value, '0x00000007', '失焦后按值回写');
});

test('表达式框同步：正在编辑含运算符的算式不被打断，force 或无运算符才回写', () => {
  let active = null;
  const el = { _v: '', setSelectionRange() {}, focus() {} };
  Object.defineProperty(el, 'value', { get: () => el._v, set: (v) => { el._v = String(v); } });
  const c = ctl.createBitCalc({ doc: { get activeElement() { return active; } }, fetch: async () => ({ json: async () => ({}) }) });
  c.attachExpr(el);
  c.setValue(5n);
  assert.equal(el.value, '0x00000005');
  active = el;
  el.value = '0x1+';
  c.setValue(6n);
  assert.equal(el.value, '0x1+', '正在敲算式：不打断');
  c.syncExprFromValue(true);
  assert.equal(el.value, '0x00000006', 'force 强制回写');
});

// ---- React 组件（转译产物 SSR） ----

const draw = (state = {}, hashState = {}) => {
  const base = { bits: 32, value: 0n, kpMode: 'hex', res: '', resErr: false, hist: [], sheet: 'ts' };
  const hc = { get: () => hashState, subscribe: () => () => {}, hashFile() {}, pickFile() {}, copyValue() {}, setDrag() {} };
  const real = ctl.createBitCalc({ doc: { activeElement: null }, fetch: () => Promise.resolve({ json: async () => ({}) }) });
  real.setBits(state.bits || base.bits);
  real.setValue(state.value || 0n);
  if (state.kpMode === 'dec') { real.attachExpr({ value: '0', selectionStart: 1, selectionEnd: 1, setSelectionRange() {}, focus() {} }); real.setMode('dec'); }
  if (state.res) real.setRes(state.res, state.resErr || false);
  real.setSheet(state.sheet || 'ts');
  // 历史属于状态：在控制器返回的快照上叠上去（组件只经 get 读）
  const ctlView = { subscribe: real.subscribe, get: () => Object.assign({}, real.get(), { hist: state.hist || [] }) };
  return render(createElement(BitCalcApp, { ctl: ctlView, hashCtl: hc }));
};

test('组件 · 初始态：32 位位格 32 格（无占位）、四进制框、运算条、键盘、时间戳 sheet、哈希面板', () => {
  const html = draw();
  assert.equal((html.match(/data-bc-bit="\d+"/g) || []).length, 32);
  assert.ok(!html.includes('bc-bit-pad'), '32 位整除 8 组没有占位格');
  for (const r of [16, 10, 8, 2]) assert.ok(html.includes(`data-bc-v="${r}"`), '四进制框 ' + r);
  for (const op of ['and', 'or', 'xor', 'not', 'shl', 'shr']) assert.ok(html.includes(`data-bc-op="${op}"`));
  assert.ok(html.includes('data-bcsheet="ts"') && html.includes('data-bcsheet="hist"'));
  assert.ok(html.includes('data-bc-hash'));
  assert.ok(html.includes('32 位 · 0x00000000 · 0(dec)'));
});

test('组件 · 64 位与 8 位：位格数与占位格随位宽；值画在信息行与位格上', () => {
  const h64 = draw({ bits: 64, value: 0x8000000000000001n });
  assert.equal((h64.match(/data-bc-bit="\d+"/g) || []).length, 64);
  assert.ok(h64.includes('64 位 · 0x8000000000000001 · 9223372036854775809(dec)'));
  assert.ok(h64.includes('class="bc-bit on" data-bc-bit="63"'));
  assert.ok(h64.includes('class="bc-bit on" data-bc-bit="0"'));
  const h8 = draw({ bits: 8 });
  assert.equal((h8.match(/data-bc-bit="\d+"/g) || []).length, 8);
  const h24 = draw({ bits: 16 });
  assert.equal((h24.match(/data-bc-bit="\d+"/g) || []).length, 16);
});

test('组件 · 模式与 sheet：DEC 模式键盘 28 键、placeholder 换成科学提示；历史 sheet 列条目；错误结果带 err 类', () => {
  const hex = draw();
  assert.ok(hex.includes('HEX 寄存器：敲数字左移并入'));
  const dec = draw({ kpMode: 'dec' });
  assert.ok(dec.includes('表达式：如 3.5*1.2+sqrt(2)'));
  assert.equal((dec.match(/data-bc-key=/g) || []).length, 28);
  const hist = draw({ sheet: 'hist', hist: [{ expr: '1+2', res: '= 0x03 · 3' }] });
  assert.ok(hist.includes('data-bc-hi="0"') && hist.includes('1+2') && hist.includes('= 0x03 · 3'));
  assert.ok(hist.includes('data-bcsheet-pane="hist"'));
  const err = draw({ res: '除零', resErr: true });
  assert.ok(err.includes('bc-expr-res err') && err.includes('>除零<'));
});

test('组件 · 哈希面板：结果行与拖入高亮态', () => {
  const rows = HASH_NAMES.map(([k, n]) => ({ name: n, value: 'v-' + k }));
  const html = draw({}, { file: 'a.bin （3 B）', rows, drag: true });
  assert.ok(html.includes('a.bin （3 B）'));
  for (const r of rows) assert.ok(html.includes(`data-bc-hash-v="${r.value}"`));
  assert.ok(html.includes('border:1px dashed var(--accent)'), '拖入高亮');
  assert.ok(!html.includes('border:1px dashed var(--border)'));
  const plain = draw({}, { file: '无', rows: null, drag: false });
  assert.ok(plain.includes('border:1px dashed var(--border)'));
});

test('groupsPerRow：按可用宽度 4 / 2 / 1 组，未知宽度默认 4', () => {
  assert.equal(groupsPerRow(0), 4);
  assert.equal(groupsPerRow(1200), 4);
  assert.equal(groupsPerRow(700), 2);
  assert.equal(groupsPerRow(400), 1);
  assert.equal(groupsPerRow(2 * (8 * 26 + 7 * 2 + 8) + 10), 2, '恰好放下两组');
});

test('哈希面板纯函数：fmtSize 分级与 HASH_NAMES 顺序', () => {
  assert.equal(fmtSize(10), '10 B');
  assert.equal(fmtSize(2048), '2.0 KB');
  assert.equal(fmtSize(3 * 1024 * 1024), '3.0 MB');
  assert.equal(fmtSize(1024 ** 3), '1.00 GB');
  assert.deepEqual(HASH_NAMES.map((x) => x[1]), ['MD5', 'SHA1', 'SHA256', 'SHA512', 'CRC32']);
  const dh = dragHandlers({ setDrag(on) { dh.on = on; } });
  let pd = 0, ss = 0;
  dh.onDragOver({ preventDefault() { pd++; }, stopPropagation() { ss++; } });
  assert.deepEqual([pd, ss, dh.on], [1, 1, true]);
  dh.onDragLeave();
  assert.equal(dh.on, false);
  dh.onDrop({ preventDefault() {} });
  assert.equal(dh.on, false);
});

// ---- buildBitCalcTab 装配（转译产物，createRoot 换成记录器） ----

test('buildBitCalcTab：建 tab 骨架、登记 conn 与 hashFile、挂 React 根并激活；已开则只切回', async () => {
  for (const k of Object.keys(globalThis.__bcConn)) delete globalThis.__bcConn[k];
  globalThis.__bcRoots = [];
  globalThis.__bcLog.switched = []; globalThis.__bcLog.refresh = 0;
  globalThis.__bcLog.banners = [];
  globalThis.__bcTabs = { children: [], querySelector: () => null, insertBefore(el) { this.children.push(el); } };
  globalThis.__bcTerm = { children: [], querySelector: () => null, appendChild(el) { this.children.push(el); } };
  const empty = { style: {}, removed: 0, remove() { this.removed++; } };
  const tabProto = { className: '', innerHTML: '', dataset: {}, style: {}, onclick: null, classList: { contains: (c) => c === 'close' } };
  globalThis.document = { createElement: (tag) => (tag === 'div' ? Object.assign({ tag }, { ...tabProto }) : { tag }) };
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { const r = { el, renders: [], unmounted: 0, render(n) { this.renders.push(n); },'
    + ' unmount() { this.unmounted++; } }; (globalThis.__bcRoots = globalThis.__bcRoots || []).push(r); return r; }');
  const src = read('tools/bit-calc.js').replace('"react-dom/client"', JSON.stringify(rootMod));
  const mod = await loadSource(src + '\n// ' + Math.random(), 'tools/bit-calc.js');
  // 页面必有 .empty-state：这里 querySelector 回一个能被 remove 到的对象
  empty.remove = () => { globalThis.__bcLog.emptyRemoved = (globalThis.__bcLog.emptyRemoved || 0) + 1; };
  globalThis.__bcTerm.querySelector = () => empty;
  const conn = mod.buildBitCalcTab();
  assert.equal(conn.meta.kind, 'bitcalc');
  assert.equal(conn.meta.label, '程序员计算器');
  assert.ok(conn.portId.startsWith('bitcalc:'));
  assert.equal(typeof conn.hashFile, 'function');
  assert.equal(typeof conn._bcRoot.unmount, 'function');
  assert.equal(globalThis.__bcConn[conn.portId], conn);
  assert.equal(globalThis.__bcRoots.length, 1);
  assert.equal(globalThis.__bcRoots[0].el, conn.wrap);
  assert.equal(globalThis.__bcRoots[0].renders.length, 1);
  assert.deepEqual(globalThis.__bcLog.switched, [conn.portId]);
  assert.equal(globalThis.__bcLog.refresh, 1);
  assert.equal(globalThis.__bcTabs.children[0], conn.tab);
  assert.equal(globalThis.__bcTerm.children[0], conn.wrap);
  assert.equal(globalThis.__bcLog.emptyRemoved, 1, '空状态占位被移除');
  assert.ok(conn.tab.innerHTML.includes('程序员计算器') && conn.tab.innerHTML.includes('class="close"'));
  // 点 tab 本体切回、点 ✕ 走 tabClose（tabClose 记录在 __bcLog.closed）
  conn.tab.onclick({ target: { classList: { contains: () => false } }, stopPropagation() {} });
  assert.equal(globalThis.__bcLog.switched.at(-1), conn.portId);
  conn.tab.onclick({ target: { classList: { contains: (c) => c === 'close' } }, stopPropagation() {} });
  // 单例：再点一次只切回，不再建 tab / 不动根
  const again = mod.buildBitCalcTab();
  assert.equal(again, conn);
  assert.equal(globalThis.__bcRoots.length, 1);
  assert.equal(globalThis.__bcTabs.children.length, 1);
  assert.equal(globalThis.__bcLog.switched.length, 3, '点击切回一次、单例再开一次');
  assert.equal(globalThis.__bcLog.refresh, 1, '切回不刷侧栏');
  // 关标签：登记的清理钩子卸载根并放掉引用
  for (const fn of globalThis.__bcDisposed || []) fn(conn);
  assert.equal(conn._bcRoot, null);
});

// ---- 组件事件接线（不跑 React 调度：jsx-runtime 与 hooks 换成最小桩，拿到元素树后直接调 handler）----
// effect 的桩不是空的：回调记到 globalThis.__bcFx（{kind: 'effect' | 'layout', fn, deps}），由文末的用例显式执行。

function loadTree() {
  const mk = 'data:text/javascript,' + encodeURIComponent(
    'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
    + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
  const reactStub = 'data:text/javascript,' + encodeURIComponent(
    'export function useRef(v) { return { current: v }; }\n'
    + 'export function useState(v) { let cur = v; const set = (n) => { cur = typeof n === "function" ? n(cur) : n;'
    + ' (globalThis.__bcSets = globalThis.__bcSets || []).push(cur); }; return [cur, set]; }\n'
    + 'export function useSyncExternalStore(sub, get, getServer) { return (getServer || get)(); }\n'
    + 'export function useEffect(fn, deps) { (globalThis.__bcFx = globalThis.__bcFx || []).push({ kind: "effect", fn, deps }); }\n'
    + 'export function useLayoutEffect(fn, deps) { (globalThis.__bcFx = globalThis.__bcFx || []).push({ kind: "layout", fn, deps }); }\n'
    + 'export function createContext(v) { return { _v: v }; }');
  const src = read('tools/bit-calc.js')
    .replace('"react/jsx-runtime"', JSON.stringify(mk))
    .replace('"react"', JSON.stringify(reactStub));
  return loadSource(src + '\n// ' + Math.random(), 'tools/bit-calc.js');
}

/** 展开函数组件（jsx 桩只产出元素描述，不跑 React 调度），得到最终宿主元素树。 */
function expand(node) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map(expand);
  if (typeof node.type === 'function') return expand(node.type(node.props));
  if (node.props && node.props.children !== undefined) {
    return { ...node, props: { ...node.props, children: expand(node.props.children) } };
  }
  return node;
}

/** 深度遍历元素树，收集满足条件的元素（{type, props}）。 */
function walk(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out;
  if (Array.isArray(node)) { node.forEach((n) => walk(n, pred, out)); return out; }
  if (node.type && node.props) {
    if (pred(node)) out.push(node);
    walk(node.props.children, pred, out);
  }
  return out;
}
const byData = (name, val) => (n) => n.props[name] === (val === undefined ? true : val);

test('组件事件接线·哈希面板：拖入/离开/放下接在面板根上，打开文件与点值复制接在按钮和值上', async () => {
  const mod = await loadTree();
  const calls = [];
  const hc = {
    _st: { file: 'a.bin', rows: [{ name: 'MD5', value: 'abc' }], drag: false },
    get: () => hc._st, subscribe() { return () => {}; },
    setDrag(on) { calls.push(['drag', on]); hc._st = { ...hc._st, drag: on }; },
    pickFile() { calls.push(['pick']); return Promise.resolve(); },
    copyValue(v) { calls.push(['copy', v]); },
    hashFile() {},
  };
  const c = ctl.createBitCalc({ doc: { activeElement: null }, fetch: () => Promise.resolve({ json: async () => ({}) }) });
  const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: hc }));
  const root = walk(tree, byData('data-bc-hash'))[0];
  assert.ok(root, '有哈希面板根');
  let pd = 0, ss = 0;
  root.props.onDragOver({ preventDefault() { pd++; }, stopPropagation() { ss++; } });
  root.props.onDragLeave();
  root.props.onDrop({ preventDefault() {} });
  assert.deepEqual([pd, ss], [1, 1]);
  assert.deepEqual(calls.filter((c) => c[0] === 'drag').map((c) => c[1]), [true, false, false]);
  walk(root, byData('data-bc-hash-pick'))[0].props.onClick();
  walk(root, byData('data-bc-hash-v', 'abc'))[0].props.onClick();
  assert.deepEqual(calls.filter((c) => c[0] !== 'drag'), [['pick'], ['copy', 'abc']]);
});

test('组件事件接线·主界面：位格点击、位宽切换、Swap/Clear、表达式框 Enter/失焦、点按键盘、模式切换、运算条都接到控制器', async () => {
  const mod = await loadTree();
  const hc = { get: () => ({ file: '', rows: null, drag: false }), subscribe: () => () => {}, setDrag() {} };
  let focused = null;
  const c = ctl.createBitCalc({ doc: { get activeElement() { return focused; } }, fetch: () => Promise.resolve({ json: async () => ({}) }) });
  const expr = { _v: '0x00000000', sel: 8, setSelectionRange(a) { this.sel = a; }, get selectionStart() { return this.sel; },
    get selectionEnd() { return this.sel; }, focus() { focused = expr; }, setRangeText(t, a, b) { this.value = this.value.slice(0, a) + t + this.value.slice(b); } };
  Object.defineProperty(expr, 'value', { get: () => expr._v, set: (v) => { v = String(v); if (v !== expr._v) { expr._v = v; expr.sel = v.length; } } });
  c.attachExpr(expr);
  const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: hc }));
  // 位格：点 bit 0 翻转
  walk(tree, byData('data-bc-bit', 0))[0].props.onClick();
  assert.equal(c.get().value, 1n);
  // 位宽 select
  walk(tree, byData('data-bc-bits'))[0].props.onChange({ target: { value: '64' } });
  assert.equal(c.get().bits, 64);
  assert.equal(c.get().value, 1n);
  // Swap / Clear
  walk(tree, byData('data-bc-act', 'swap'))[0].props.onClick();
  assert.equal(c.get().value, 1n << 56n, '64 位 Swap：低字节搬到最高字节');
  c.setValue(0x100n);
  walk(tree, byData('data-bc-act', 'clear'))[0].props.onClick();
  assert.equal(c.get().value, 0n);
  // 表达式框：输入 1+2 后按 Enter 提交
  const exprNode = walk(tree, byData('data-bc-expr'))[0];
  expr.value = '1+2';
  exprNode.props.onKeyDown({ key: 'Enter', preventDefault() {} });
  assert.equal(c.get().value, 3n);
  assert.equal(c.get().res, '= 0x0000000000000003 · 3');
  // 点按键盘：点 A 键（HEX 模式；点按数字并入最后一个操作数，此时框里是满宽 3）
  const keyA = walk(tree, byData('data-bc-key', 'A'))[0];
  assert.ok(keyA, 'HEX 模式有 A 键');
  keyA.props.onClick();
  assert.equal(c.get().value, 0x3An, '运算数 3 左移并入 A');
  // 模式切换：DEC
  walk(tree, byData('data-bc-kmode', 'dec'))[0].props.onClick();
  assert.equal(c.get().kpMode, 'dec');
  // 运算条：操作数框 + AND
  const op2 = walk(tree, byData('data-bc-op2'))[0];
  const shift = walk(tree, byData('data-bc-shiftn'))[0];
  op2.props.ref.current = { value: '0f' };
  shift.props.ref.current = { value: '1' };
  c.setMode('hex'); c.setValue(0xF3n);
  walk(tree, byData('data-bc-op', 'and'))[0].props.onClick();
  assert.equal(c.get().value, 0x03n);
  // 表达式框 input 事件：HEX 模式敲入 1+2+3 立刻求值
  c.setValue(0n);
  expr.value = '1+2+3';
  exprNode.props.onInput({ isComposing: false });
  assert.equal(c.get().value, 6n);
  // = 按钮提交：清零结果后按 = 重新算并记历史
  c.setRes('', false);
  walk(tree, byData('data-bc-act', 'eval'))[0].props.onClick();
  assert.equal(c.get().value, 6n);
  assert.equal(c.get().res, '= 0x0000000000000006 · 6');
  // 整值框：HEX 框敲 ff 改值，非法输入不动，失焦走格式化
  const hexV = walk(tree, byData('data-bc-v', 16))[0];
  hexV.props.onInput({ target: { value: 'ff' } });
  assert.equal(c.get().value, 0xFFn);
  hexV.props.onInput({ target: { value: 'zz' } });
  assert.equal(c.get().value, 0xFFn, '非法保持旧值');
  expr.value = '0x1234';                          // 让值同步有可见效果（失焦 → render → 回写表达式框）
  hexV.props.onBlur();
  assert.equal(c.get().value, 0xFFn);
  assert.equal(expr.value, '0x00000000000000FF', 'onBlur 经控制器重画并把表达式框同步成满宽写法');
  // 表达式框失焦事件也接上：合法算式只补齐写法（值由 input 联动时已算过，失焦不重算）
  c.setValue(3n);
  expr.value = '0x00000010+0x00000001';
  exprNode.props.onBlur();
  assert.equal(expr.value, '0x0000000000000010+0x0000000000000001');
  expr.value = '乱写';
  exprNode.props.onBlur();
  assert.equal(expr.value, '0x0000000000000003', '脏串按当前值重写');
});

test('组件事件接线·时间戳/历史 sheet：切 sheet、清历史、回填历史、时间戳 Enter 被拦下都接上', async () => {
  const mod = await loadTree();
  const hc = { get: () => ({ file: '', rows: null, drag: false }), subscribe: () => () => {}, setDrag() {} };
  let focused = null;
  const c = ctl.createBitCalc({ doc: { get activeElement() { return focused; } }, fetch: () => Promise.resolve({ json: async () => ({}) }) });
  const expr = { _v: '0x00000000', sel: 8, setSelectionRange() {}, get selectionStart() { return 8; }, get selectionEnd() { return 8; }, focus() { focused = expr; }, setRangeText() {} };
  Object.defineProperty(expr, 'value', { get: () => expr._v, set: (v) => { expr._v = String(v); } });
  c.attachExpr(expr);
  c.setBits(8);
  expr._v = '1+2';
  c.doEval();                                   // 写一条历史
  const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: hc }));
  walk(tree, byData('data-bcsheet', 'hist'))[0].props.onClick();
  assert.equal(c.get().sheet, 'hist');
  walk(tree, byData('data-bcsheet', 'ts'))[0].props.onClick();
  assert.equal(c.get().sheet, 'ts');
  const histTree = expand(mod.BitCalcApp({ ctl: c, hashCtl: hc }));
  const item = walk(histTree, byData('data-bc-hi', 0))[0];
  assert.ok(item, '历史条目画出来了');
  c.setValue(0n);
  item.props.onClick();
  assert.equal(expr.value, '0x01+0x02', '点历史回填并重算');
  assert.equal(c.get().value, 3n);
  walk(histTree, byData('data-bc-hist-clear'))[0].props.onClick();
  assert.deepEqual(c.get().hist, []);
  // useState 桩把 setter 的实参记到 __bcSets：验 handler 接到 setter（受控输入/「现在」/datetime-local）
  globalThis.__bcSets = [];
  const tsIn = walk(tree, byData('data-bc-ts-in'))[0];
  tsIn.props.onChange({ target: { value: '0x6553F100' } });
  assert.equal(globalThis.__bcSets.at(-1), '0x6553F100', '输入框 onChange 交给 state setter');
  let prevented = 0;
  tsIn.props.onKeyDown({ key: 'Enter', preventDefault() { prevented++; } });
  assert.equal(prevented, 1);
  walk(tree, byData('data-bc-ts-now'))[0].props.onClick();
  assert.match(globalThis.__bcSets.at(-1), /^\d{10}$/, '点「现在」填入当前 Unix 秒');
  const dt = walk(tree, byData('data-bc-ts-dt'))[0];
  dt.props.onChange({ target: { value: '2024-01-01T00:00:00' } });
  assert.equal(globalThis.__bcSets.at(-1), '2024-01-01T00:00:00', 'datetime-local onChange 交给 setter');
});

test('位格测量：ref 落在 .bc-bits 本体上（不是 display:contents 包裹层）', async () => {
  const mod = await loadTree();
  const hc = { get: () => ({ file: '', rows: null, drag: false }), subscribe: () => () => {}, setDrag() {} };
  const c = ctl.createBitCalc({ doc: { activeElement: null }, fetch: () => Promise.resolve({ json: async () => ({}) }) });
  const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: hc }));
  const grid = walk(tree, byData('data-bc-bits-grid'))[0];
  assert.equal(typeof grid.props.ref, 'object', 'ref 挂在 .bc-bits 元素上');
  const contents = walk(tree, (n) => n.props.style && n.props.style.display === 'contents');
  assert.equal(contents.length, 0, '不再有 display:contents 包裹层');
});

test('位格分组几何：groupsPerRow 支持传入实测几何（padding/组宽/行 gap）', () => {
  const geo = { padX: 20, grpW: 250, rowGap: 10 };
  assert.equal(groupsPerRow(20 + 4 * 250 + 30, geo), 4);
  assert.equal(groupsPerRow(20 + 4 * 250 + 29, geo), 2);
  assert.equal(groupsPerRow(20 + 2 * 250 + 10, geo), 2);
  assert.equal(groupsPerRow(20 + 2 * 250 + 9, geo), 1);
  assert.equal(groupsPerRow(0, geo), 4);
  // 不完整的 geo 逐字段回退默认值，不会算出 NaN 一律落 1 组
  assert.equal(groupsPerRow(1200, { grpW: 250 }), 4);
  assert.equal(groupsPerRow(1200, {}), 4);
});

test('DEC 合帧带销毁信号：标签页关闭后排着的那一帧不跑', () => {
  const rafQueue = [];
  const savedRaf = globalThis.requestAnimationFrame, savedCaf = globalThis.cancelAnimationFrame;
  globalThis.requestAnimationFrame = (fn) => { rafQueue.push(fn); return rafQueue.length; };
  globalThis.cancelAnimationFrame = () => {};
  try {
    const ac = new AbortController();
    const c = ctl.createBitCalc({ doc: { activeElement: null }, signal: ac.signal, fetch: () => Promise.resolve({ json: async () => ({}) }) });
    const el = { _v: '1.5+2', sel: 5, setSelectionRange() {}, get selectionStart() { return 5; }, get selectionEnd() { return 5; }, focus() {}, setRangeText() {} };
    Object.defineProperty(el, 'value', { get: () => el._v, set: (v) => { el._v = String(v); } });
    c.attachExpr(el);
    c.setMode('dec');
    el._v = '9.5+0.5';
    c.onInput({});
    assert.equal(rafQueue.length, 1, '排了一帧');
    ac.abort();
    rafQueue.splice(0).forEach((fn) => fn());
    assert.equal(c.get().value, 0n, '作废后这一帧不跑，值不动');
  } finally {
    globalThis.requestAnimationFrame = savedRaf; globalThis.cancelAnimationFrame = savedCaf;
  }
});

// ---- 组件的 effect（桩把回调记下来，由用例显式执行；元素树里的 ref 指到假元素上算「挂载」）----

/** 「挂载」元素树里的 ref：函数的调一下、对象的填 current。元素由 mkEl 按节点造。 */
function mount(tree, mkEl) {
  (function go(node) {
    if (Array.isArray(node)) { node.forEach(go); return; }
    if (!node || typeof node !== 'object' || !(node.type && node.props)) return;
    const ref = node.props.ref;
    if (ref != null) {
      const el = mkEl(node);
      if (typeof ref === 'function') ref(el); else ref.current = el;
    }
    go(node.props.children);
  })(tree);
}
const fxOf = (kind) => globalThis.__bcFx.filter((f) => f.kind === kind);
// 组件登记三处 effect，顺序固定：挂载后接线（effect）、位格测量、进制框同步（都是 layout）
const FX_SHAPE = [['effect', 1], ['layout', 0], ['layout', null]];
const fxShape = () => globalThis.__bcFx.map((f) => [f.kind, f.deps ? f.deps.length : null]);
const noHist = () => ({ get: () => ({ file: '', rows: null, drag: false }), subscribe: () => () => {}, setDrag() {} });
const plainDoc = () => ({ activeElement: null });

test('组件 effect · 进制框同步：值变了把没在编辑的框同步成当前值，正在敲的那个框不覆盖；失焦后按当前值格式化', async () => {
  const mod = await loadTree();
  let focused = null;
  const c = ctl.createBitCalc({ doc: { get activeElement() { return focused; } },
    fetch: () => Promise.resolve({ json: async () => ({}) }) });
  // 组件判「正在编辑」读的是全局 document：与控制器的 doc 指向同一个焦点
  const prevDoc = globalThis.document;
  globalThis.document = { get activeElement() { return focused; } };
  try {
    const els = {};                                  // 四个进制框：同一个假元素跨重画复用（DOM 节点也是复用的）
    const draw = () => {
      globalThis.__bcFx = [];
      const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: noHist() }));
      mount(tree, (n) => {
        const k = n.props['data-bc-v'];
        return k ? (els[k] = els[k] || { radix: k, value: n.props.defaultValue }) : {};
      });
      return { tree, radix: fxOf('layout')[1] };
    };
    const vals = () => Object.fromEntries(Object.values(els).map((e) => [e.radix, e.value]));
    const ZERO = { 16: '00000000', 10: '0', 8: '0'.repeat(11), 2: '0'.repeat(32) };
    let d = draw();
    assert.deepEqual(fxShape(), FX_SHAPE);
    d.radix.fn();
    assert.deepEqual(vals(), ZERO, '挂载后四框写成当前值');
    // 值变了（别处改的）：四框都跟着同步
    c.setValue(0xABn);
    d = draw();
    d.radix.fn();
    assert.deepEqual(vals(), { 16: '000000AB', 10: '171', 8: '00000000253', 2: '0'.repeat(24) + '10101011' },
      '值变后四框同步成新的当前值');
    // 在 HEX 框里敲 ff：值变成 0xFF，正在敲的这个框不被覆盖
    focused = els[16];
    walk(d.tree, byData('data-bc-v', 16))[0].props.onInput({ target: { value: 'ff' } });
    els[16].value = 'ff';                            // 用户敲进去的原文在框里
    assert.equal(c.get().value, 0xFFn);
    const FF = { 10: '255', 8: '00000000377', 2: '0'.repeat(24) + '11111111' };
    d = draw();
    d.radix.fn();
    assert.deepEqual(vals(), { 16: 'ff', ...FF }, '正在敲的框保持原文，另外三个框同步成当前值');
    focused = els[10];                               // 换到 DEC 框里敲：HEX 框不再是正在编辑的，补齐写法
    d = draw();
    d.radix.fn();
    assert.deepEqual(vals(), { 16: '000000FF', ...FF }, '焦点换了框：原来的框按当前值格式化');
    focused = null;
    d = draw();
    d.radix.fn();
    assert.deepEqual(vals(), { 16: '000000FF', ...FF }, '失焦后四框都是当前值的写法');
  } finally { globalThis.document = prevDoc; }
});

test('组件 effect · 挂载：把表达式框交给控制器、按当前值回写、拉历史并合并进来', async () => {
  const mod = await loadTree();
  const expr = { _v: '', sel: 0, setSelectionRange(a) { this.sel = a; }, get selectionStart() { return this.sel; },
    get selectionEnd() { return this.sel; }, focus() {}, setRangeText(t, a, b) { this.value = this.value.slice(0, a) + t + this.value.slice(b); } };
  Object.defineProperty(expr, 'value', { get: () => expr._v, set: (v) => { v = String(v); if (v !== expr._v) { expr._v = v; expr.sel = v.length; } } });
  const gets = [];
  const real = ctl.createBitCalc({ doc: plainDoc(), fetch: (url, o) => {
    if (!(o && o.method === 'POST')) gets.push(url);
    return Promise.resolve({ json: async () => ({ calc_history: [{ expr: '1+2', res: '= 0x00000003 · 3' }] }) });
  } });
  const seen = [];
  const c = Object.assign({}, real, { attachExpr(el) { seen.push(el); real.attachExpr(el); } });
  globalThis.__bcFx = [];
  const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: noHist() }));
  assert.deepEqual(fxShape(), FX_SHAPE);
  const exprRef = walk(tree, byData('data-bc-expr'))[0].props.ref;
  assert.deepEqual(seen, [], '挂载之前控制器拿不到表达式框');
  exprRef.current = expr;                            // 挂载：表达式框落到它的 ref 上
  fxOf('effect')[0].fn();
  assert.deepEqual(seen, [expr], '挂载后交给控制器的就是表达式框这个元素');
  assert.equal(expr.value, '0x00000000', '按当前值回写');
  assert.deepEqual(gets, ['/api/theme'], '拉历史');
  await new Promise((res) => setImmediate(res));
  assert.deepEqual(real.get().hist, [{ expr: '1+2', res: '= 0x00000003 · 3' }], '远端历史合并进来');
});

test('组件 effect · 位格测量：挂载时按容器宽度定每行组数，容器尺寸变化时重算，卸载时断开观察器', async () => {
  const mod = await loadTree();
  const c = ctl.createBitCalc({ doc: plainDoc(), fetch: () => Promise.resolve({ json: async () => ({}) }) });
  const made = [];
  const prevRO = globalThis.ResizeObserver;
  let grid = { clientWidth: 400 };
  const draw = () => {
    globalThis.__bcFx = []; globalThis.__bcSets = [];
    const tree = expand(mod.BitCalcApp({ ctl: c, hashCtl: noHist() }));
    const ref = walk(tree, byData('data-bc-bits-grid'))[0].props.ref;
    if (grid) ref.current = grid;                    // grid 为 null：位格还没挂上
    return fxOf('layout')[0];
  };
  try {
    globalThis.ResizeObserver = undefined;           // 宿主没有 ResizeObserver
    assert.equal(draw().fn(), undefined, '没有观察器可用：什么都不建');
    globalThis.ResizeObserver = class {
      constructor(cb) { this.cb = cb; made.push(this); }
      observe(el) { this.el = el; }
      disconnect() { this.off = true; }
    };
    const cleanup = draw().fn();
    assert.deepEqual([made.length, made[0].el, globalThis.__bcSets], [1, grid, [1]], '建了一个观察器盯住位格区；400px 宽放得下 1 组');
    grid.clientWidth = 1200;
    made[0].cb();                                    // 容器变宽
    assert.equal(globalThis.__bcSets.at(-1), 4, '重算成 4 组');
    grid.clientWidth = 1300;
    made[0].cb();
    assert.equal(globalThis.__bcSets.at(-1), 4, '组数没变还是 4');
    cleanup();
    assert.equal(made[0].off, true, '卸载时断开');
    grid = null;                                     // 位格没挂上（ref 还是空的）
    assert.equal(draw().fn(), undefined, '位格没挂上：什么都不建');
    assert.equal(made.length, 1, '没有多建观察器');
  } finally { globalThis.ResizeObserver = prevRO; }
});
