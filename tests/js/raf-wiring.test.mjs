// 等渲染帧的公共件（core/raf.js）的接入：原来直接排原生帧的十处——挂在标签页连接上的那一批
// （切标签页、终端打开 / 恢复 / 搜索栏、日志标签页激活、编辑器激活聚焦、Markdown 预览的三条
// 同步）——换成 raf / rafSlot 并带上标签页的销毁信号。另钉日志回放面板：它不是「帧排着时
// 宿主没了」，而是「等请求的这会儿面板关了，回来才起帧链」——关掉的那一刻链还没起、停不了。
//
// 从真实源码里切出那一段，配上真的公共件与假的帧队列（什么时候到帧由测试决定）真跑。
// 钉的是：宿主在帧到之前销毁，那一帧不做；没销毁照做，时序不变（该隔一帧的还是隔一帧）。
// 每处带对照：把公共件换成不认销毁信号的原生写法（等于接入之前），断言「销毁后照做」——
// 这一条绿了，才说明上面那条守的确实是销毁保护。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, run, tick } from './helpers/async-rig.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', 'js', rel), 'utf8');
const GOOD = await web('core/raf.js');
const { guard } = await web('core/guard.js');

/** 接入之前的写法：原生帧不认销毁信号。对照用。 */
const NATIVE = {
  raf: (fn, _signal, frames) => {
    if (frames > 1) requestAnimationFrame(() => requestAnimationFrame(fn));
    else requestAnimationFrame(fn);
  },
  rafSlot: (fn) => ({ ask() { requestAnimationFrame(fn); }, cancel() {} }),
};

/** 假的帧队列：排了什么、撤销了什么都看得见。 */
function frames(t) {
  const hadRaf = 'requestAnimationFrame' in globalThis, hadCaf = 'cancelAnimationFrame' in globalThis;
  const prevRaf = globalThis.requestAnimationFrame, prevCaf = globalThis.cancelAnimationFrame;
  const q = new Map();
  let seq = 0;
  globalThis.requestAnimationFrame = (fn) => { q.set(++seq, fn); return seq; };
  globalThis.cancelAnimationFrame = (id) => { q.delete(id); };
  t.after(() => {
    if (hadRaf) globalThis.requestAnimationFrame = prevRaf; else delete globalThis.requestAnimationFrame;
    if (hadCaf) globalThis.cancelAnimationFrame = prevCaf; else delete globalThis.cancelAnimationFrame;
  });
  return { flush() { const cur = [...q.values()]; q.clear(); cur.forEach((fn) => fn()); } };
}

/** 与 core/tabs.js 的 tabSignal 同构：一个连接一把信号；rig.kill() 就是「标签页关了」。 */
function signals() {
  const map = new WeakMap();
  return {
    tabSignal: (conn) => {
      let ac = map.get(conn);
      if (!ac) { ac = new AbortController(); map.set(conn, ac); }
      return ac.signal;
    },
    kill: (conn) => { const ac = map.get(conn); if (ac) ac.abort(); },
  };
}

/** 假元素里认销毁信号的那种：信号作废，监听就摘（真浏览器 addEventListener 的行为）。 */
function sigEl() {
  const e = el('div');
  e.addEventListener = (type, fn, opts) => {
    if (opts && opts.signal) {
      if (opts.signal.aborted) return;
      opts.signal.addEventListener('abort', () => {
        const a = e.listeners[type];
        const i = a.indexOf(fn);
        if (i >= 0) a.splice(i, 1);
      }, { once: true });
    }
    (e.listeners[type] = e.listeners[type] || []).push(fn);
  };
  e.fire = (type) => (e.listeners[type] || []).forEach((fn) => fn());
  return e;
}

const TABS = read('core/tabs.js');
const TCORE = read('term/terminal-core.js');
const SEARCH = read('term/search.js');
const LOG = read('editor/log-viewer.js');
const ED = read('editor/editor.js');

// ---- 切标签页：通用的终端隔一帧适配 + 聚焦（core/tabs.js）----

function switchRig(src, mod) {
  const seg = cut(src, '  const conn = connections[portId];\n  if (conn) {\n    // 按类型的激活联动由各类型在注册表上登记',
                  '      conn.onResumePoll();\n  }\n');
  const calls = [];
  const conn = { meta: { kind: 'shell' }, fit: { fit: () => calls.push('fit') }, term: { focus: () => calls.push('focus') } };
  const sg = signals();
  run(seg, {
    connections: { p1: conn }, portId: 'p1', tabKindSpec: () => null,
    raf: (mod || GOOD).raf, tabSignal: sg.tabSignal,
  });
  return { calls, kill: () => sg.kill(conn) };
}

test('切标签页：通用终端隔一帧适配并聚焦；这两帧里标签页关了就都不做', (t) => {
  const f = frames(t);
  const ok = switchRig(TABS);
  assert.deepEqual(ok.calls, [], '还没到帧：什么都不做');
  f.flush();
  assert.deepEqual(ok.calls, [], '隔的那一帧：还没做');
  f.flush();
  assert.deepEqual(ok.calls, ['fit', 'focus'], '第二帧：先适配后聚焦');

  const gone = switchRig(TABS);
  f.flush();
  gone.kill();
  f.flush(); f.flush();
  assert.deepEqual(gone.calls, [], '关掉的标签页：不再适配、不再聚焦');
});

test('对照（原生写法）：切标签页——不认销毁信号时，关掉的标签页照样适配、聚焦', (t) => {
  const f = frames(t);
  const r = switchRig(TABS, NATIVE);
  f.flush();
  r.kill();
  f.flush(); f.flush();
  assert.deepEqual(r.calls, ['fit', 'focus'], '原生写法销毁后照做');
});

// ---- 终端：初次打开一帧后补一次适配（term/terminal-core.js）----

function fitNextRig(src, mod) {
  const fn = cut(src, 'function _fitNextFrame(conn) {', '\n}\n');
  const calls = [];
  const conn = { _safeFit: () => calls.push('fit') };
  const sg = signals();
  const api = run(fn, { raf: (mod || GOOD).raf, tabSignal: sg.tabSignal }, 'return _fitNextFrame;');
  return { calls, go: () => api(conn), kill: () => sg.kill(conn) };
}

test('终端：初次打开，一帧后补一次适配；这一帧里标签页关了就不补', (t) => {
  const f = frames(t);
  const ok = fitNextRig(TCORE);
  ok.go();
  assert.deepEqual(ok.calls, []);
  f.flush();
  assert.deepEqual(ok.calls, ['fit'], '帧到了：补一次');

  const gone = fitNextRig(TCORE);
  gone.go();
  gone.kill();
  f.flush(); f.flush();
  assert.deepEqual(gone.calls, [], '关掉的终端：不补');
});

test('对照（原生写法）：终端初次打开——不认销毁信号时，关掉的终端照样补适配', (t) => {
  const f = frames(t);
  const r = fitNextRig(TCORE, NATIVE);
  r.go();
  r.kill();
  f.flush();
  assert.deepEqual(r.calls, ['fit'], '原生写法销毁后照做');
});

// ---- 终端：窗口恢复后隔一帧适配 + 重绘（term/terminal-core.js）----

function refitRig(src, mod) {
  const fn = cut(src, 'function _refitActiveTerminal() {', '\n}\n');
  const calls = [];
  const term = { cols: 80, rows: 24, refresh: () => calls.push('refresh') };
  const conn = { meta: { kind: 'shell' }, term, fit: {}, _safeFit: () => { calls.push('fit'); term.cols = 100; } };
  const sg = signals();
  const api = run(fn, {
    document: { hidden: false }, connections: { p1: conn }, activePortId: 'p1', tabKindSpec: () => null,
    raf: (mod || GOOD).raf, tabSignal: sg.tabSignal,
  }, 'return _refitActiveTerminal;');
  return { calls, go: () => api(), kill: () => sg.kill(conn) };
}

test('终端：窗口恢复后隔一帧适配，尺寸变了才重绘；这两帧里标签页关了就都不做', (t) => {
  const f = frames(t);
  const ok = refitRig(TCORE);
  ok.go();
  f.flush();
  assert.deepEqual(ok.calls, [], '隔的那一帧：还没做');
  f.flush();
  assert.deepEqual(ok.calls, ['fit', 'refresh'], '第二帧：适配，尺寸变了所以重绘');

  const gone = refitRig(TCORE);
  gone.go();
  f.flush();
  gone.kill();
  f.flush(); f.flush();
  assert.deepEqual(gone.calls, [], '关掉的终端：不适配、不重绘');
});

test('对照（原生写法）：窗口恢复——不认销毁信号时，关掉的终端照样适配、重绘', (t) => {
  const f = frames(t);
  const r = refitRig(TCORE, NATIVE);
  r.go();
  f.flush();
  r.kill();
  f.flush(); f.flush();
  assert.deepEqual(r.calls, ['fit', 'refresh'], '原生写法销毁后照做');
});

// ---- 终端：搜索栏显隐后一帧再适配一次（term/search.js）----

function searchRig(src, mod) {
  const fn = cut(src, 'function toggleTermSearchPane(conn, show) {', '\n}\n');
  const calls = [];
  const btn = el('button');
  const conn = {
    termSearchPane: el('div'), termSearchInput: Object.assign(el('input'), { focus() {} }),
    wrap: Object.assign(el('div'), { querySelector: () => btn }),
    _safeFit: () => calls.push('fit'),
  };
  const sg = signals();
  const api = run(fn, { raf: (mod || GOOD).raf, tabSignal: sg.tabSignal }, 'return toggleTermSearchPane;');
  return { calls, go: () => api(conn, true), kill: () => sg.kill(conn) };
}

test('终端搜索栏：显示时当场适配一次，下一帧再补一次；这一帧里标签页关了就不补', (t) => {
  const f = frames(t);
  const ok = searchRig(SEARCH);
  ok.go();
  assert.deepEqual(ok.calls, ['fit'], '当场那一次照做');
  f.flush();
  assert.deepEqual(ok.calls, ['fit', 'fit'], '下一帧补的那一次');

  const gone = searchRig(SEARCH);
  gone.go();
  gone.kill();
  f.flush(); f.flush();
  assert.deepEqual(gone.calls, ['fit'], '关掉的终端：只做了当场那一次');
});

test('对照（原生写法）：终端搜索栏——不认销毁信号时，关掉的终端照样补适配', (t) => {
  const f = frames(t);
  const r = searchRig(SEARCH, NATIVE);
  r.go();
  r.kill();
  f.flush();
  assert.deepEqual(r.calls, ['fit', 'fit'], '原生写法销毁后照做');
});

// ---- 日志标签页：激活后隔一帧重渲虚拟列表（editor/log-viewer.js）----

function logRig(src, mod) {
  const seg = cut(src, '  onActivate(conn) {\n    raf(() => renderLogSlice(conn), tabSignal(conn), 2);\n  },', '\n  },');
  let renders = 0;
  const conn = {};
  const sg = signals();
  const spec = run('const spec = {\n' + seg + '\n};', {
    raf: (mod || GOOD).raf, tabSignal: sg.tabSignal, renderLogSlice: () => { renders++; },
  }, 'return spec;');
  return { get renders() { return renders; }, go: () => spec.onActivate(conn), kill: () => sg.kill(conn) };
}

test('日志标签页：激活后隔一帧重渲；这两帧里标签页关了就不渲（渲了会按 0 行高算范围去拉日志）', (t) => {
  const f = frames(t);
  const ok = logRig(LOG);
  ok.go();
  f.flush();
  assert.equal(ok.renders, 0, '隔的那一帧：还没渲');
  f.flush();
  assert.equal(ok.renders, 1, '第二帧：渲一次');

  const gone = logRig(LOG);
  gone.go();
  f.flush();
  gone.kill();
  f.flush(); f.flush();
  assert.equal(gone.renders, 0, '关掉的日志标签页：不渲');
});

test('对照（原生写法）：日志标签页——不认销毁信号时，关掉的标签页照样重渲', (t) => {
  const f = frames(t);
  const r = logRig(LOG, NATIVE);
  r.go();
  f.flush();
  r.kill();
  f.flush(); f.flush();
  assert.equal(r.renders, 1, '原生写法销毁后照做');
});

// ---- 编辑器标签页：激活后一帧聚焦（editor/editor.js）----

function focusRig(src, mod) {
  // 只取到排帧那一句为止：方法后面还有磁盘改动检测，不属于这里守的
  const seg = cut(src, '  onActivate(conn) {\n    // 编辑器 tab：.note 聚焦 Editor.js 区', '    }, tabSignal(conn));\n');
  let focused = 0;
  const conn = { ta: { focus: () => { focused++; } } };
  const sg = signals();
  const spec = run('const spec = {\n' + seg + '  }\n};', {
    raf: (mod || GOOD).raf, tabSignal: sg.tabSignal,
  }, 'return spec;');
  return { get focused() { return focused; }, go: () => spec.onActivate(conn), kill: () => sg.kill(conn) };
}

test('编辑器标签页：激活后一帧聚焦；这一帧里标签页关了就不聚焦', (t) => {
  const f = frames(t);
  const ok = focusRig(ED);
  ok.go();
  assert.equal(ok.focused, 0);
  f.flush();
  assert.equal(ok.focused, 1, '帧到了：聚焦');

  const gone = focusRig(ED);
  gone.go();
  gone.kill();
  f.flush(); f.flush();
  assert.equal(gone.focused, 0, '关掉的编辑器：不聚焦');
});

test('对照（原生写法）：编辑器标签页——不认销毁信号时，关掉的编辑器照样聚焦', (t) => {
  const f = frames(t);
  const r = focusRig(ED, NATIVE);
  r.go();
  r.kill();
  f.flush();
  assert.equal(r.focused, 1, '原生写法销毁后照做');
});

// ---- Markdown 分栏：源码滚动 → 预览同步（editor/editor.js）----

/** 源码滚动→预览同步的合帧排程 + buildEditorTab 里挂上的那两条滚动监听。 */
function srcRig(src, mod) {
  const ask = cut(src, 'function _mdAskSyncScroll(conn) {', '\n}\n');
  const monaco = cut(src, "        conn.monaco.onDidScrollChange(() => {   // 源码滚动 → 预览跟着滚",
                        '          _mdAskSyncScroll(conn);\n        });\n');
  const ta = cut(src, "      conn.ta.addEventListener('scroll', () => {\n        if (!isMd) return;",
                  '        _mdAskSyncScroll(conn);\n      }, { passive: true });\n');
  const synced = [];
  let onMono = null;
  const conn = { monaco: { onDidScrollChange: (fn) => { onMono = fn; } }, ta: el('textarea') };
  const sg = signals();
  run(ask + monaco + ta, {
    conn, isMd: true, rafSlot: (mod || GOOD).rafSlot, tabSignal: sg.tabSignal,
    _mdSyncScroll: (c) => { synced.push(c === conn ? '本页' : '别页'); },
  });
  return { conn, synced, sg, mono: () => onMono(), ta: () => conn.ta.listeners.scroll.forEach((fn) => fn()) };
}

test('Markdown：源码连着滚三下，一帧只同步一次预览', (t) => {
  const f = frames(t);
  const r = srcRig(ED);
  r.ta(); r.ta(); r.ta();
  assert.deepEqual(r.synced, []);
  f.flush();
  assert.deepEqual(r.synced, ['本页'], '一帧同步一次');
});

test('Markdown：标签页关了，排着的那一帧不再同步预览；之后再滚也不同步', (t) => {
  const f = frames(t);
  const r = srcRig(ED);
  r.ta();
  r.sg.kill(r.conn);
  f.flush(); f.flush();
  assert.deepEqual(r.synced, [], '关掉的编辑器：排着的那一帧不同步');
  r.mono(); r.ta();
  f.flush(); f.flush();
  assert.deepEqual(r.synced, [], '关掉的编辑器：再滚也不同步');
});

test('Markdown：两个标签页同一帧各滚一下，各自都同步', (t) => {
  const f = frames(t);
  const r = srcRig(ED);
  // 第二个标签页：同一份排程函数、另一个连接、同一个帧队列
  const ask = cut(ED, 'function _mdAskSyncScroll(conn) {', '\n}\n');
  const other = {};
  const ask2 = run(ask, { rafSlot: GOOD.rafSlot, tabSignal: r.sg.tabSignal, _mdSyncScroll: () => { r.synced.push('别页'); } },
                   'return _mdAskSyncScroll;');
  r.ta();             // 第一个标签页滚一下
  ask2(other);        // 第二个标签页同一帧也滚一下
  assert.deepEqual(r.synced, [], '帧没到：都还没同步');
  f.flush();
  assert.deepEqual(r.synced, ['本页', '别页'], '两个标签页各同步各的，谁也不挡谁');
});

test('对照（原生写法）：Markdown 源码滚动——不认销毁信号时，关掉的编辑器照样同步预览', (t) => {
  const f = frames(t);
  const r = srcRig(ED, NATIVE);
  r.ta();
  r.sg.kill(r.conn);
  f.flush();
  assert.deepEqual(r.synced, ['本页'], '原生写法销毁后照做');
});

test('对照（变异）：Markdown 源码滚动——排程时不带上销毁信号，关掉的编辑器照样同步', (t) => {
  const f = frames(t);
  const bad = mutant(ED, 'rafSlot(() => _mdSyncScroll(conn), tabSignal(conn))', 'rafSlot(() => _mdSyncScroll(conn))');
  const r = srcRig(bad);
  r.ta();
  r.sg.kill(r.conn);
  f.flush();
  assert.deepEqual(r.synced, ['本页'], '不带上信号：销毁后照做');
});

// ---- Markdown 分栏：预览滚动 → 源码同步（editor/editor.js）----

function pvRig(src, mod) {
  const fn = cut(src, 'function _mdBindPvScroll(conn, pv) {', '\n}\n');
  const pv = sigEl();
  const synced = [];
  const conn = {};
  const sg = signals();
  const api = run(fn, {
    _MD_SYNC_GUARD: 80, rafSlot: (mod || GOOD).rafSlot, tabSignal: sg.tabSignal,
    _mdSyncFromPv: () => { synced.push(Date.now()); },
  }, 'return _mdBindPvScroll;');
  return {
    conn, synced, scroll: () => pv.fire('scroll'), kill: () => sg.kill(conn), bind: () => api(conn, pv),
    get listeners() { return (pv.listeners.scroll || []).length; },
  };
}

test('Markdown：预览连着滚三下，一帧只定位一次源码，并记下「这次是预览带动的」', (t) => {
  const f = frames(t);
  const r = pvRig(ED);
  r.bind();
  r.scroll(); r.scroll(); r.scroll();
  assert.equal(r.synced.length, 0);
  assert.equal(r.conn._mdPvDriven, undefined, '帧没到：还没定位');
  f.flush();
  assert.equal(r.synced.length, 1, '一帧定位一次');
  assert.equal(typeof r.conn._mdPvDriven, 'number', '定位时记下方向');
});

test('Markdown：标签页关了，排着的那一帧不再定位源码；预览的滚动监听也跟着摘掉', (t) => {
  const f = frames(t);
  const r = pvRig(ED);
  r.bind();
  r.scroll();
  r.kill();
  f.flush(); f.flush();
  assert.equal(r.synced.length, 0, '关掉的编辑器：排着的那一帧不定位');
  assert.equal(r.listeners, 0, '关掉的编辑器：预览上的滚动监听摘掉了');
  r.scroll(); r.scroll();
  f.flush(); f.flush();
  assert.equal(r.synced.length, 0, '关掉的编辑器：预览再滚也不定位');
});

test('对照（原生写法）：Markdown 预览滚动——不认销毁信号时，关掉的编辑器照样定位源码', (t) => {
  const f = frames(t);
  const r = pvRig(ED, NATIVE);
  r.bind();
  r.scroll();
  r.kill();
  f.flush();
  assert.equal(r.synced.length, 1, '原生写法销毁后照做');
});

test('对照（变异）：Markdown 预览滚动——滚动监听不随标签页摘掉，关了之后还留在预览上', (t) => {
  const bad = mutant(ED, "  }, { passive: true, signal: sig });\n", "  }, { passive: true });\n");
  const r = pvRig(bad);
  r.bind();
  r.kill();
  assert.equal(r.listeners, 1, '监听没摘：标签页关了它还留在预览上');
});

// ---- Markdown 分栏：预览渲染后的二次校准（editor/editor.js）----

function calibRig(src, mod) {
  const seg = cut(src, '    _mdPinBlockImages(pv);   // 图片无固有尺寸', 'tabSignal(conn));   // 图片/高亮落地后二次校准\n');
  let synced = 0;
  const conn = {};
  const sg = signals();
  const go = () => run(seg, {
    pv: {}, conn, _mdPinBlockImages() {}, raf: (mod || GOOD).raf, tabSignal: sg.tabSignal,
    _mdSyncScroll: () => { synced++; },
  });
  return { get synced() { return synced; }, go, kill: () => sg.kill(conn) };
}

test('Markdown：预览渲染完当场同步一次，下一帧再校准一次；这一帧里标签页关了就不校准', (t) => {
  const f = frames(t);
  const ok = calibRig(ED);
  ok.go();
  assert.equal(ok.synced, 1, '当场那一次照做');
  f.flush();
  assert.equal(ok.synced, 2, '下一帧校准');

  const gone = calibRig(ED);
  gone.go();
  gone.kill();
  f.flush(); f.flush();
  assert.equal(gone.synced, 1, '关掉的编辑器：只做了当场那一次');
});

test('对照（原生写法）：Markdown 二次校准——不认销毁信号时，关掉的编辑器照样校准', (t) => {
  const f = frames(t);
  const r = calibRig(ED, NATIVE);
  r.go();
  r.kill();
  f.flush();
  assert.equal(r.synced, 2, '原生写法销毁后照做');
});

// ---- 日志回放面板：等请求的这会儿面板关了，回来不许再起帧链（term/replay.js）----
//
// 回放面板没有销毁信号：关掉那一刻如果帧链还没起（打开时在读元信息、拖进度条时在定位），
// 停不了它——请求回来后才起跑，而且只在「播到结尾」时自停。

const REPLAY = read('term/replay.js');
const META = { ok: true, first_ts: 1000, last_ts: 61000, total: 5000, dur: 60 };
const PAGES = (fx) => fx.queue.filter((q) => q.url.startsWith('/api/replay_page')).length;
/** 队列是累计的（回过的请求不删）：按地址取，不按下标。 */
const at = (fx, prefix) => {
  const i = fx.queue.findIndex((q) => q.url.startsWith(prefix));
  assert.ok(i >= 0, '队列里没有这个请求：' + prefix);
  return i;
};

/** 删掉含这段字的那一整行（变异对照用）；同一个片段出现多次时按 nth 取第几处。 */
function dropLine(src, marker, nth = 1, total = 1) {
  const lines = src.split('\n');
  const hit = [];
  lines.forEach((l, i) => { if (l.includes(marker)) hit.push(i); });
  assert.equal(hit.length, total, '变异命中的处数变了：' + marker);
  return lines.filter((_, i) => i !== hit[nth - 1]).join('\n');
}

/** 回放面板里「打开 / 播放 / 停 / 关闭 / 定位」那一段原样跑：状态变量、这几个函数、按钮的绑定。 */
function replayRig(src) {
  const head = cut(src, 'let replayData = null, replayTimer = null', "\n$('btnReplayPlay').onclick")
    .replace(/\n\$\('btnReplayPlay'\)\.onclick$/, '\n');
  const tail = cut(src, "$('btnReplayClose').onclick", '  playReplay();\n};\n');
  const fx = fakeFetch();
  const els = {};
  const mk = (tag) => {
    const e = el(tag);
    e.childNodes = [];
    e.appendChild = (c) => { e.childNodes.push(c); };
    e.removeChild = (c) => { const i = e.childNodes.indexOf(c); if (i >= 0) e.childNodes.splice(i, 1); };
    Object.defineProperty(e, 'firstChild', { get: () => e.childNodes[0] });
    return e;
  };
  const $ = (id) => els[id] || (els[id] = mk('div'));
  const api = run(head + tail, {
    $, guard, fetch: fx.fetch, fmtTs: String,
    document: { createElement: () => mk('div'), createTextNode: (text) => ({ text }) }, replayShellApi: { flush: () => {} }, replayStore: { set: () => {} },
  }, 'return { openReplay, stopReplay };');
  return { api, fx, $, close: () => $('btnReplayClose').onclick() };
}

test('回放：读元信息的时候关掉面板——回来后不起帧链、不发分页请求', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  const p = r.api.openReplay('a.log');
  assert.deepEqual(r.fx.queue.map((q) => q.url.split('?')[0]), ['/api/replay/a.log']);
  r.close();                       // 等元信息的这会儿点了关闭
  await r.fx.reply(0, META);
  await p; await tick();
  f.flush(); f.flush(); await tick();
  assert.equal(PAGES(r.fx), 0, '面板关了：没有为它去拉分页');
  assert.equal(r.fx.queue.length, 1, '从头到尾只发过读元信息那一个请求');
});

test('回放：拖进度条定位的时候关掉面板——回来后不起帧链（原来会在藏着面板里把整个日志拉完）', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  const p = r.api.openReplay('a.log');
  await r.fx.reply(0, META);
  await p;
  r.api.stopReplay();              // 先停住：下面的分页请求只可能来自定位
  f.flush(); await tick();
  assert.equal(PAGES(r.fx), 0, '先证明链停着、没在拉分页（空转对照）');
  const sent = r.fx.queue.length;

  r.$('replaySeek').value = '30';
  const s = r.$('replaySeek').onchange();
  assert.deepEqual(r.fx.queue.slice(sent).map((q) => q.url.split('?')[0]), ['/api/replay_seek']);
  r.close();                       // 等定位的这会儿点了关闭
  await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: true, row: 100 });
  await s; await tick();
  f.flush(); f.flush(); await tick();
  assert.equal(PAGES(r.fx), 0, '面板关了：回来没有起链、没拉分页');
});

test('回放：连着打开两个日志，先发的迟到不盖后发的', async (t) => {
  frames(t);
  const r = replayRig(REPLAY);
  const a = r.api.openReplay('a.log');
  const b = r.api.openReplay('b.log');
  await r.fx.reply(1, { ...META, total: 9000, dur: 90 });
  await b;
  assert.equal(r.$('replayTotal').textContent, '01:30', '后发的先到：显示的是它');
  await r.fx.reply(0, META);
  await a; await tick();
  assert.equal(r.$('replayTotal').textContent, '01:30', '先发的迟到：总时长没被改回去');
  assert.equal(r.$('replayInfo').textContent.includes('9000'), true, '行数也没被改回去');
});

test('回放：没关面板——元信息回来照常起链、照常分页拉行', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  const p = r.api.openReplay('a.log');
  await r.fx.reply(0, META);
  await p;
  f.flush(); await tick();
  assert.equal(PAGES(r.fx), 1, '链起了：发了一页');
  await r.fx.raw(at(r.fx, '/api/replay_page'), { json: async () => ({ ok: true, total: 5000, lines: [
    { ts: 1000, text: '已到播放头' }, { ts: 61000, text: '还没到播放头' },
  ] }) });
  await tick(); await tick();
  assert.equal(r.$('replayBody').childNodes.length, 1, '渲染到播放头的行；还没到的不渲、留着下帧');
});

test('对照（变异）：回放——打开时不认「面板已经关了」，回来照样起链拉分页', async (t) => {
  const f = frames(t);
  const bad = dropLine(REPLAY, 'if (!replayReq.live(mine)) return;', 1, 2);
  const r = replayRig(bad);
  const p = r.api.openReplay('a.log');
  r.close();
  await r.fx.reply(0, META);
  await p; await tick();
  f.flush(); f.flush(); await tick();
  assert.equal(PAGES(r.fx), 1, '变异体面板关了还去拉分页');
});

test('对照（变异）：回放——关面板时不作废在途的那一趟，回来照样起链拉分页', async (t) => {
  const f = frames(t);
  const bad = dropLine(REPLAY, 'replayReq.revoke();');
  const r = replayRig(bad);
  const p = r.api.openReplay('a.log');
  r.close();
  await r.fx.reply(0, META);
  await p; await tick();
  f.flush(); f.flush(); await tick();
  assert.equal(PAGES(r.fx), 1, '变异体面板关了还去拉分页');
});

test('对照（变异）：回放——定位时不认「面板已经关了」，回来照样起链拉分页', async (t) => {
  const f = frames(t);
  const bad = dropLine(REPLAY, 'if (!replayReq.live(mine)) return;', 2, 2);
  const r = replayRig(bad);
  const p = r.api.openReplay('a.log');
  await r.fx.reply(0, META);
  await p;
  r.api.stopReplay();
  f.flush(); await tick();
  r.$('replaySeek').value = '30';
  const s = r.$('replaySeek').onchange();
  r.close();
  await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: true, row: 100 });
  await s; await tick();
  f.flush(); f.flush(); await tick();
  assert.equal(PAGES(r.fx), 1, '变异体面板关了还去拉分页');
});
