// md 预览的两件事：
//   · 布局偏好怎么记（用户需求「工具关闭，重新打开，也要记忆用户的选择方式」）——记在后端
//     配置里，不记浏览器本地存储：页面地址带着后端的端口，端口每次启动都变，本地存储按
//     地址隔离，上一次存的读不到。
//   · 只显示预览时大纲面板开了，预览不能被顶出面板（用户令「自适应，文字不能丢」）。
//
// 偏好这段逻辑与布局切换函数从真实的 editor.js 里切出来真跑（fetch、连接表换成假的）；
// 样式读真实的 editor.css。每条带变异对照：把源码改成「各写各的」写法，交给同一个检查
// 必须红。真界面上的排布另由浏览器验证。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
/** 行尾统一成 LF：跨行的 includes 不该看行尾的脸色。 */
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8').replace(/\r\n/g, '\n');
const ED = read('web/js/editor/editor.js');
const CSS = read('web/style/editor.css');

/** 从 from 那一行切到 to 之前。 */
function cut(src, from, to) {
  const a = src.indexOf(from), b = src.indexOf(to, a);
  assert.ok(a >= 0 && b > a, `源码里切不到 ${from} … ${to}`);
  return src.slice(a, b);
}

/** 改完必须真的改到了：要改的那一段应该正好出现一次，替换没命中时后面的断言会空转。 */
function mutate(from, a, b) {
  assert.equal(from.split(a).length - 1, 1, `要改的那一段应该正好出现一次：${a.slice(0, 50)}`);
  const out = from.replace(a, b);
  assert.notEqual(out, from);
  return out;
}

// 偏好这一段：从值的表到取偏好的函数（模块加载时的那次调用另算）
const PREFS = cut(ED, 'const _MD_MODES = [', '_mdLoadPrefs();\n');
// 布局切换：只碰预览列、分隔条、编辑器列的显隐与内联宽度
const APPLY = cut(ED, 'function _mdApplyMode(conn, mode) {', 'function _mdPvApplyTheme(pv) {');
// 新开标签时 md 那一段（到把这个标签登记进连接表之前）
const BUILD = cut(ED, 'function buildEditorTab(name, content, extPath, fileMtime, draftExt) {', '  connections[portId] = conn;');

const FULL = '.ed-md-preview.mdpv-full';
/** 样式表里某条规则（选择器在行首）的声明，压成「属性:值」，空白合并、属性名小写。 */
function declsOfRule(css, selector) {
  const lines = css.split('\n');
  const at = lines.findIndex((l) => l.trim().startsWith(selector + ' {'));
  assert.ok(at >= 0, `样式表里找不到规则 ${selector}`);
  let body = lines[at].slice(lines[at].indexOf('{') + 1);
  for (let k = at + 1; !body.includes('}'); k++) {
    assert.ok(k < lines.length, `规则 ${selector} 没有收尾`);
    body += '\n' + lines[k];
  }
  return body.slice(0, body.indexOf('}')).split(';')
    .map((d) => d.trim().replace(/\s+/g, ' ')).filter(Boolean)
    .map((d) => { const c = d.indexOf(':'); return d.slice(0, c).trim().toLowerCase() + ':' + d.slice(c + 1).trim(); });
}

const jsonOf = (obj) => ({ json: async () => obj });

/** 假的 fetch：GET 给 reply（对象、要抛的 Error、或返回 Promise 的函数），POST 一律成功；记下每次调用。 */
function fakeFetch(reply) {
  const calls = [];
  const f = async (url, opts) => {
    calls.push({ url, opts });
    if (opts && opts.method === 'POST') return jsonOf({ ok: true });
    const r = typeof reply === 'function' ? reply() : reply;
    if (r instanceof Error) throw r;
    return jsonOf(r);
  };
  f.calls = calls;
  return f;
}

/** 把偏好段放进一个独立上下文真跑。套布局的函数换成记账的桩。 */
function prefsWorld(source, fetchImpl, conns) {
  const applied = [];
  const ctx = vm.createContext({
    fetch: fetchImpl, connections: conns, _mdPvTheme: '',
    _mdApplyMode: (conn, mode) => { applied.push([conn, mode]); },
  });
  new vm.Script(source).runInContext(ctx);
  const run = (code) => vm.runInContext(code, ctx);
  return {
    applied,
    load: () => run('_mdLoadPrefs()'),
    pick: (conn, mode) => run('_mdPickMode')(conn, mode),
    pref: () => run('_mdModePref'),
    theme: () => run('_mdPvTheme'),
  };
}

/** 一个 md 标签的连接：带布局下拉；picked 表示用户在这个标签里自己选过布局。 */
function mdConn(picked = false) {
  const sel = { value: 'both' };
  return { isMd: true, _mdPicked: picked, sel, wrap: { querySelector: (s) => (s === '[data-ed-action="mdmode"]' ? sel : null) } };
}

test('后端记的是 pv：请求回来后，已经打开着的 md 标签补套成 pv，下拉跟着改', async () => {
  const a = mdConn(), b = mdConn();
  const w = prefsWorld(PREFS, fakeFetch({ ok: true, md_preview_mode: 'pv' }), { a, b });
  await w.load();
  assert.deepEqual(w.applied, [[a, 'pv'], [b, 'pv']]);
  assert.equal(a.sel.value, 'pv');
  assert.equal(b.sel.value, 'pv');
  assert.equal(w.pref(), 'pv');

  // 变异：请求回来后不给已经打开着的标签补套
  const m = mutate(PREFS, '  Object.values(connections).forEach(_mdModeApplyPref);\n', '');
  const w2 = prefsWorld(m, fakeFetch({ ok: true, md_preview_mode: 'pv' }), { a: mdConn() });
  await w2.load();
  assert.deepEqual(w2.applied, []);
});

test('不是 md 的标签不动；用户在这个标签里自己选过的不动', async () => {
  const plain = { isMd: false }, picked = mdConn(true), fresh = mdConn();
  const w = prefsWorld(PREFS, fakeFetch({ ok: true, md_preview_mode: 'src' }), { plain, picked, fresh });
  await w.load();
  assert.deepEqual(w.applied, [[fresh, 'src']]);

  const m = mutate(PREFS, '  if (!conn.isMd || conn._mdPicked) return;\n', '  if (!conn.isMd) return;\n');
  const conn = mdConn(true);
  const w2 = prefsWorld(m, fakeFetch({ ok: true, md_preview_mode: 'src' }), { conn });
  await w2.load();
  assert.deepEqual(w2.applied, [[conn, 'src']]);
});

test('请求还没回来用户就选了：以他选的为准，后端带回的旧值不许盖掉', async () => {
  const run = async (source) => {
    let release;
    const f = fakeFetch(() => new Promise((ok) => { release = ok; }).then(() => ({ ok: true, md_preview_mode: 'pv' })));
    const conn = mdConn();
    const w = prefsWorld(source, f, { conn });
    const loading = w.load();               // GET 发出去了，挂着
    assert.equal(f.calls.length, 1);
    conn.sel.value = 'src';                 // 这时用户在下拉里选了只显示原文
    w.pick(conn, 'src');
    assert.equal(w.pref(), 'src');
    release();
    await loading;                          // 后端带回的是上一次的 pv
    return { w, conn, f };
  };
  const { w, conn, f } = await run(PREFS);
  assert.equal(w.pref(), 'src');
  assert.equal(conn.sel.value, 'src');
  assert.equal(f.calls.length, 2, '选了就发一次保存');
  assert.deepEqual(JSON.parse(f.calls[1].opts.body), { md_preview_mode: 'src' });

  // 变异：不看「请求期间用户手选过」，拿后端带回的值直接盖
  const m = mutate(PREFS,
    "  if (_mdPrefEdits === 0) _mdModePref = _MD_MODES.includes(mode) ? mode : 'both';\n  else if (!_mdModePref) _mdModePref = 'both';",
    "  _mdModePref = _MD_MODES.includes(mode) ? mode : 'both';");
  assert.equal((await run(m)).w.pref(), 'pv');
});

test('后端带回的值不对、或者请求失败：回落 both，照样补套', async () => {
  const replies = [{ ok: true, md_preview_mode: 'wide' }, { ok: true }, { ok: false, md_preview_mode: 'pv' },
                   new Error('网络断了')];
  for (const reply of replies) {
    const conn = mdConn();
    const w = prefsWorld(PREFS, fakeFetch(reply), { conn });
    await w.load();
    assert.equal(w.pref(), 'both', String(reply));
    assert.deepEqual(w.applied, [[conn, 'both']]);
    assert.equal(conn.sel.value, 'both');
  }
  // 变异：带回什么就认什么
  const m = mutate(PREFS, "_mdModePref = _MD_MODES.includes(mode) ? mode : 'both';", '_mdModePref = mode || "both";');
  const w = prefsWorld(m, fakeFetch({ ok: true, md_preview_mode: 'wide' }), { conn: mdConn() });
  await w.load();
  assert.equal(w.pref(), 'wide');
});

test('配色跟着同一个请求回来', async () => {
  const w = prefsWorld(PREFS, fakeFetch({ ok: true, md_preview_theme: 'github', md_preview_mode: 'both' }), {});
  await w.load();
  assert.equal(w.theme(), 'github');
});

test('用户选了布局：套到这个标签上，并记进后端（md_preview_mode）', () => {
  const conn = mdConn();
  const f = fakeFetch({ ok: true, md_preview_mode: 'both' });
  const w = prefsWorld(PREFS, f, { conn });
  w.pick(conn, 'pv');
  assert.deepEqual(w.applied, [[conn, 'pv']]);
  assert.equal(conn._mdPicked, true);
  assert.equal(w.pref(), 'pv');
  assert.equal(f.calls.length, 1);
  assert.equal(f.calls[0].url, '/api/theme');
  assert.equal(f.calls[0].opts.method, 'POST');
  assert.deepEqual(JSON.parse(f.calls[0].opts.body), { md_preview_mode: 'pv' });

  // 变异：存的键和后端读的不是同一个
  const m = mutate(PREFS, 'body: JSON.stringify({ md_preview_mode: mode })', 'body: JSON.stringify({ md_preview_layout: mode })');
  const g = fakeFetch({ ok: true });
  prefsWorld(m, g, {}).pick(mdConn(), 'pv');
  assert.deepEqual(JSON.parse(g.calls[0].opts.body), { md_preview_layout: 'pv' });
});

// ---- 布局切换函数真跑：假 DOM 只带 style 与类名 ----
function fakeWrap() {
  const mk = (cls) => {
    const el = { style: {}, name: cls, classes: new Set() };
    el.classList = { add: (c) => el.classes.add(c), remove: (c) => el.classes.delete(c) };
    return el;
  };
  const pv = mk('.ed-md-preview'), sp = mk('.ed-md-splitter'), scroll = mk('.ed-scroll');
  const bySel = { '.ed-md-preview': pv, '.ed-md-splitter': sp, '.ed-scroll': scroll };
  return { wrap: { querySelector: (s) => bySel[s] || null }, pv, sp, scroll };
}
function applyWorld(source) {
  const rendered = [];
  const ctx = vm.createContext({ _mdRenderPreview: (conn) => rendered.push(conn) });
  new vm.Script(source + '\nthis.__apply = _mdApplyMode;').runInContext(ctx);
  return { apply: ctx.__apply, rendered };
}
/** 分栏里拖过分隔条 → 只预览 → 分栏，读回预览列的内联宽度与类名。 */
function roundTrip(source) {
  const { apply } = applyWorld(source);
  const dom = fakeWrap();
  const conn = { wrap: dom.wrap };
  dom.pv.style.width = '600px';
  dom.pv.style.flexShrink = '0';
  apply(conn, 'pv');
  const inPv = { width: dom.pv.style.width, shrink: dom.pv.style.flexShrink, full: dom.pv.classes.has('mdpv-full'),
                 scroll: dom.scroll.style.display, splitter: dom.sp.style.display };
  apply(conn, 'both');
  const back = { width: dom.pv.style.width, shrink: dom.pv.style.flexShrink, full: dom.pv.classes.has('mdpv-full'),
                 scroll: dom.scroll.style.display, splitter: dom.sp.style.display };
  return { inPv, back, dom, conn, apply };
}

test('切到只预览：收起分隔条拖出来的内联宽度；切回分栏：还回去', () => {
  const r = roundTrip(APPLY);
  assert.deepEqual(r.inPv, { width: '', shrink: '', full: true, scroll: 'none', splitter: 'none' });
  assert.deepEqual(r.back, { width: '600px', shrink: '0', full: false, scroll: '', splitter: 'block' });
  // 再走一轮：只预览期间是空的，回到分栏拖动的宽度还在
  r.apply(r.conn, 'pv');
  assert.equal(r.dom.pv.style.width, '');
  r.apply(r.conn, 'both');
  assert.equal(r.dom.pv.style.width, '600px');

  // 变异：只预览时不收内联宽度（分隔条拖出来的宽度会盖过「占剩下的宽度」）
  const m1 = mutate(APPLY, "    pv.style.width = '';\n    pv.style.flexShrink = '';\n", '');
  assert.equal(roundTrip(m1).inPv.width, '600px');
  // 变异：切回分栏时不还
  const m2 = mutate(APPLY, '      pv.style.width = conn._mdPvDrag.width;\n      pv.style.flexShrink = conn._mdPvDrag.shrink;\n', '');
  assert.equal(roundTrip(m2).back.width, '');
});

test('只原文：预览列与分隔条藏起来，编辑器列回来', () => {
  const { apply } = applyWorld(APPLY);
  const dom = fakeWrap();
  dom.pv.classes.add('mdpv-full');
  apply({ wrap: dom.wrap }, 'src');
  assert.equal(dom.pv.style.display, 'none');
  assert.equal(dom.sp.style.display, 'none');
  assert.equal(dom.scroll.style.display, '');
  assert.ok(!dom.pv.classes.has('mdpv-full'));
});

test('接线：下拉的改动走 _mdPickMode；新开 md 按后端记的布局摆；模块一加载就去取偏好', () => {
  assert.ok(BUILD.includes("pvSel.onchange = () => _mdPickMode(conn, pvSel.value);"), '下拉的改动要记进后端，不能只套到这一个标签上');
  assert.ok(BUILD.includes('conn.isMd = true;') && BUILD.includes('conn._mdPicked = false;'), '新标签自己没选过布局');
  assert.ok(BUILD.includes("pvSel.value = _mdModePref || 'both';"));
  assert.ok(BUILD.includes("if (_mdModePref && _mdModePref !== 'both') _mdApplyMode(conn, _mdModePref);"), '立即套用，首帧与下拉一致');
  assert.ok(ED.includes('\n_mdLoadPrefs();\n'), '不等打开 md 才取：请求早发出去，打开时多半已经回来了');
  // 布局不再记浏览器本地存储：端口一变，上一次存的就读不到
  assert.ok(!ED.includes('ed-md-mode'));
  assert.ok(!PREFS.includes('localStorage') && !APPLY.includes('localStorage'));

  const m1 = mutate(BUILD, 'pvSel.onchange = () => _mdPickMode(conn, pvSel.value);', 'pvSel.onchange = () => _mdApplyMode(conn, pvSel.value);');
  assert.ok(!m1.includes('_mdPickMode('));
  const m2 = mutate(BUILD, "pvSel.value = _mdModePref || 'both';", "pvSel.value = 'both';");
  assert.ok(!m2.includes("_mdModePref || 'both'"));
  const m3 = mutate(ED, '\n_mdLoadPrefs();\n', '\n');
  assert.ok(!m3.includes('\n_mdLoadPrefs();'));
});

test('样式：只显示预览时预览占「这一行剩下的宽度」、收得下去、正文放不下就断行', () => {
  const check = (css) => {
    const d = declsOfRule(css, FULL);
    return {
      flex: d.includes('flex:1 1 0'),            // 占剩下的宽度，不是 100%
      min0: d.includes('min-width:0'),            // 大纲面板不让位置，预览得让
      auto: d.includes('width:auto'),
      wrap: d.includes('overflow-wrap:anywhere'),  // 长链接、长单词自己不会断：窄了就伸到可视区外面
      pct: d.some((x) => /^width:100%$/.test(x)),
      body: css.includes('\n  .ed-md-preview.mdpv-full .md-preview-body { max-width: 900px; margin: 0 auto; }'),
    };
  };
  assert.deepEqual(check(CSS), { flex: true, min0: true, auto: true, wrap: true, pct: false, body: true });

  // 变异：改回占 100%
  const back = mutate(CSS, '.ed-md-preview.mdpv-full { flex: 1 1 0; min-width: 0; width: auto; border-left: none;',
                      '.ed-md-preview.mdpv-full { width: 100%; border-left: none;');
  assert.deepEqual(check(back), { flex: false, min0: false, auto: false, wrap: true, pct: true, body: true });
  // 变异：不许收缩
  const stiff = mutate(CSS, '.ed-md-preview.mdpv-full { flex: 1 1 0; min-width: 0; width: auto;',
                       '.ed-md-preview.mdpv-full { flex: 1 1 0; width: auto;');
  assert.equal(check(stiff).min0, false);
  // 变异：正文不许断行
  const noWrap = mutate(CSS, '    overflow-wrap: anywhere; }', '  }');
  assert.equal(check(noWrap).wrap, false);
  // 取规则的函数自己：规则没了要报，不许静默给空
  assert.throws(() => declsOfRule(CSS.replace(FULL + ' {', '.ed-md-preview.mdpv-nope {'), FULL), /找不到规则/);
});
