// 「异步回来没有过期保护」的缺口：连着发起两趟，后发先到，先发那趟迟到把界面盖回去。
//
// 被测的那一段从真实源码来：切出那一段、整模块去掉 import，或者整个模块直接加载；配上可控的
// 假请求与假的界面元素真跑。
// 钉的是：后发先到时界面是后发那趟的结果；先发那趟迟到不覆盖（成功、算失败、请求异常
// 三种回来）；最新那趟失败照常提示；一次回来再发下一次照常；宿主销毁之后回来的不动界面。
// 断言只用可观察的行为。
// 每处带变异对照（把过期判定拆掉，断言必须看见坏结果）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web, loadSource, stubWeb } from './helpers/load-web.mjs';

const { guard } = await web('core/guard.js');
// 哈希面板模块依赖 core/util.js（顶层碰界面，测试里加载不进来）：换成只给被用到的那两个导出的替身
stubWeb('core/util.js', `export const esc = (s) => String(s);
export function showBanner(text) { (globalThis.__banners = globalThis.__banners || []).push(String(text)); }`);
const { buildHashPanel } = await web('tools/bit-calc-hash.js');

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', rel), 'utf8');

/** 从 from 起、到其后第一处 end 为止，切出一段源码（含首尾）。 */
function cut(src, from, end) {
  const a = src.indexOf(from);
  assert.ok(a >= 0, '找不到 ' + from);
  const b = src.indexOf(end, a + from.length);
  assert.ok(b > a, '找不到收尾 ' + JSON.stringify(end));
  return src.slice(a, b + end.length);
}

/** 让微任务排空。 */
const tick = () => new Promise((r) => setImmediate(r));

/** 可控的请求：每一趟都挂起，测试决定谁先回来、回什么。 */
function fakeFetch() {
  const queue = [];
  const fetch = (url, opts) => new Promise((resolve, reject) => {
    queue.push({ url: String(url), body: opts && opts.body, resolve, reject });
  });
  const settle = async (i, fn) => { fn(queue[i]); await tick(); await tick(); };
  return {
    fetch, queue,
    reply: (i, payload) => settle(i, (q) => q.resolve({ json: async () => payload })),
    fail: (i, err) => settle(i, (q) => q.reject(err)),
    raw: (i, value) => settle(i, (q) => q.resolve(value)),       // 请求封装自己 json 过了：直接回结果对象
  };
}

/** 假元素：innerHTML 与 textContent 每次赋值都记下来；监听与事件回调都留着可点。 */
function el() {
  const e = {
    html: [], texts: [], dataset: {}, style: {}, listeners: {}, found: {},
    classList: { toggle() {}, add() {}, remove() {}, contains: () => false },
    querySelector: () => el(),
    querySelectorAll: (sel) => e.found[sel] || [],
    addEventListener: (type, fn) => { (e.listeners[type] = e.listeners[type] || []).push(fn); },
  };
  Object.defineProperty(e, 'innerHTML', {
    set: (v) => { e.html.push(String(v)); },
    get: () => e.html[e.html.length - 1] || '',
  });
  Object.defineProperty(e, 'textContent', {
    set: (v) => { e.texts.push(String(v)); },
    get: () => e.texts[e.texts.length - 1] || '',
  });
  return e;
}

// ---- 代理用量（net/proxy-usage.js）：连点档位 ----

function usageRig(src) {
  const fx = fakeFetch();
  const els = {};
  const q = (sel) => els[sel] || (els[sel] = el());
  const btns = ['7d', '30d'].map((r) => Object.assign(el(), { dataset: { pxURange: r } }));
  const wrap = { querySelector: q, querySelectorAll: (sel) => (sel === '[data-px-u-range]' ? btns : []) };
  const body = src
    .replace(/^import\s*\{[^}]*\}\s*from\s*['"][^'"]+['"];?[ \t]*$/gm, '')
    .replace(/^export\s*\{[^}]*\};?[ \t]*$/gm, '');
  const api = new Function('_pxFnum', '_pxTok', 'esc', 'guard', 'fetch',
    body + '\nreturn { pxUsageInit, pxUsageLoad };')(
    (n) => String(n), (n) => String(n), (s) => String(s), guard, fx.fetch);
  return {
    fx, btns, api, wrap,
    title: () => q('[data-px-u-title]'), keep: () => q('[data-px-u-keep]'), chart: () => q('[data-px-u-chart]'),
    // 标题只跟当前档位走、不取响应：数据换没换要看图表的柱子数
    cols: () => (q('[data-px-u-chart]').innerHTML.match(/class="px-u-col"/g) || []).length,
    payload: (keep, n) => ({ ok: true, keep_days: keep, total: {},
      items: Array.from({ length: n }, (_, i) => ({ key: 'k' + i, label: 'L' + i, models: {} })) }),
  };
}

const USAGE = 'js/net/proxy-usage.js';

test('代理用量：连点「近 7 日」「近 30 日」，先发后到的 7 日数据不覆盖 30 日', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit(r.wrap);                       // 挂载即拉一次（当日）
  await r.fx.reply(0, r.payload(1, 1));
  r.btns[0].onclick();                             // 近 7 日（慢）
  r.btns[1].onclick();                             // 近 30 日（快）
  assert.match(r.fx.queue[2].url, /range=30d/);
  await r.fx.reply(2, r.payload(30, 30));
  assert.match(r.title().textContent, /近 30 日/);
  assert.equal(r.cols(), 30);
  await r.fx.reply(1, r.payload(7, 7));
  assert.equal(r.cols(), 30, '7 日那趟迟到：图表没被换成 7 日的');
  assert.equal(r.keep().textContent, '30', '7 日那趟迟到：数据没被改');
});

test('代理用量：先发那趟失败晚到，不把新结果盖成「加载失败」', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit(r.wrap);
  await r.fx.reply(0, r.payload(1, 1));
  r.btns[0].onclick();
  r.btns[1].onclick();
  await r.fx.reply(2, r.payload(30, 30));
  assert.equal(r.chart().innerHTML.includes('加载失败'), false);
  await r.fx.fail(1, new Error('网络断了'));
  assert.equal(r.chart().innerHTML.includes('加载失败'), false, '7 日那趟失败晚到：不提示');
});

test('代理用量：最新那趟失败，照常提示「加载失败」', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit(r.wrap);
  await r.fx.fail(0, new Error('网络断了'));
  assert.equal(r.chart().innerHTML.includes('加载失败'), true);
});

test('代理用量：一次回来后再点下一档，照常换成新档', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit(r.wrap);
  await r.fx.reply(0, r.payload(1, 1));
  r.btns[0].onclick();
  await r.fx.reply(1, r.payload(7, 7));
  assert.equal(r.cols(), 7);
  r.btns[1].onclick();
  await r.fx.reply(2, r.payload(30, 30));
  assert.match(r.title().textContent, /近 30 日/);
  assert.equal(r.cols(), 30);
});

// ---- 程序员计算器 · 文件哈希面板（tools/bit-calc-hash.js）：连着拖两个文件 ----
// 整个模块直接加载（它顶层不碰界面）；请求是模块里取的全局，用例期间换成可控的假的。

const REAL_FETCH = globalThis.fetch;

function hashRig(t, build = buildHashPanel) {
  const fx = fakeFetch();
  const els = {};
  const q = (sel) => els[sel] || (els[sel] = el());
  const ac = new AbortController();
  globalThis.fetch = fx.fetch;
  t.after(() => { globalThis.fetch = REAL_FETCH; });
  const hash = build({ querySelector: q }, ac.signal);
  return {
    hash, fx, q, ac,
    file: q('[data-bc-hash-file]'), rows: q('[data-bc-hash-rows]'), box: q('[data-bc-hash]'),
  };
}

const HASH = 'js/tools/bit-calc-hash.js';
const hashed = (digest, size) => ({ ok: true, size, md5: digest, sha1: digest, sha256: digest, sha512: digest, crc32: digest });

test('文件哈希：大文件算着的时候拖进小文件，先发的大文件结果迟到不覆盖小文件', async (t) => {
  const r = hashRig(t);
  const slow = r.hash('D:/大.bin');
  const fast = r.hash('D:/小.txt');
  await r.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  assert.match(r.file.textContent, /小\.txt/);
  assert.equal(r.rows.innerHTML.includes('小文件的哈希'), true);
  await r.fx.reply(0, hashed('大文件的哈希', 1024));
  await slow;
  assert.match(r.file.textContent, /小\.txt/, '大文件那趟迟到：文件名没被改');
  assert.equal(r.rows.innerHTML.includes('大文件的哈希'), false, '大文件那趟迟到：哈希没被改');
});

test('文件哈希：先发那趟失败晚到，不把小文件的结果盖成「计算失败」', async (t) => {
  const r = hashRig(t);
  const slow = r.hash('D:/大.bin');
  const fast = r.hash('D:/小.txt');
  await r.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.match(r.file.textContent, /小\.txt/, '大文件那趟失败晚到：文件名没被盖');
});

test('文件哈希：先发那趟算失败了晚到，不把小文件的结果盖成「计算失败」', async (t) => {
  const r = hashRig(t);
  const slow = r.hash('D:/大.bin');
  const fast = r.hash('D:/小.txt');
  await r.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  await r.fx.reply(0, { ok: false, err: '读不了' });
  await slow;
  assert.match(r.file.textContent, /小\.txt/, '大文件那趟算失败晚到：文件名没被盖');
  assert.equal(r.rows.innerHTML.includes('小文件的哈希'), true, '大文件那趟算失败晚到：哈希没被清');
});

test('文件哈希：最新那趟失败，照常提示', async (t) => {
  const r = hashRig(t);
  const p = r.hash('D:/大.bin');
  await r.fx.reply(0, { ok: false, err: '读不了' });
  await p;
  assert.match(r.file.textContent, /计算失败/);
});

test('文件哈希：一个算完再拖下一个，照常换成下一个', async (t) => {
  const r = hashRig(t);
  const first = r.hash('D:/甲.bin');
  await r.fx.reply(0, hashed('甲的哈希', 1));
  await first;
  assert.equal(r.rows.innerHTML.includes('甲的哈希'), true);
  const second = r.hash('D:/乙.txt');
  assert.match(r.file.textContent, /乙\.txt（计算中…）/);
  await r.fx.reply(1, hashed('乙的哈希', 2));
  await second;
  assert.match(r.file.textContent, /乙\.txt/);
  assert.equal(r.rows.innerHTML.includes('乙的哈希'), true);
});

test('文件哈希：标签页关了之后结果才回来，不动界面', async (t) => {
  const r = hashRig(t);
  const p = r.hash('D:/大.bin');
  assert.match(r.file.textContent, /计算中/);
  r.ac.abort();                                    // 宿主销毁
  await r.fx.reply(0, hashed('大文件的哈希', 1024));
  await p;
  assert.match(r.file.textContent, /计算中/, '宿主销毁之后回来：界面没动');
  assert.equal(r.rows.innerHTML, '', '宿主销毁之后回来：哈希没写');
});

test('文件哈希面板：打开文件按钮、点值复制、拖入高亮都接在面板上', async (t) => {
  const r = hashRig(t);
  // 拖入视觉反馈：三种拖放事件各绑了一个监听
  assert.equal((r.box.listeners.dragover || []).length, 1);
  assert.equal((r.box.listeners.dragleave || []).length, 1);
  assert.equal((r.box.listeners.drop || []).length, 1);
  const ev = { preventDefault() {}, stopPropagation() {} };
  r.box.listeners.dragover[0](ev);
  assert.equal(r.box.style.borderColor, 'var(--accent)');
  r.box.listeners.drop[0](ev);
  assert.equal(r.box.style.borderColor, 'var(--border)');

  // 打开文件：选中之后交给 hashFile 发请求
  const prevPicker = Object.getOwnPropertyDescriptor(globalThis, 'pywebview');
  Object.defineProperty(globalThis, 'pywebview', { value: { api: { pick_any: async () => 'D:/选中的.bin' } },
    configurable: true, writable: true });
  t.after(() => { prevPicker ? Object.defineProperty(globalThis, 'pywebview', prevPicker) : delete globalThis.pywebview; });
  r.q('[data-bc-hash-pick]').onclick();
  await tick(); await tick(); await tick();
  assert.equal(r.fx.queue.length, 1, '打开文件：发出了计算请求');
  assert.equal(JSON.parse(r.fx.queue[0].body).path, 'D:/选中的.bin');

  // 点值复制：写剪贴板并提示
  const copied = [];
  const prevNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (s) => { copied.push(s); } } },
    configurable: true, writable: true });
  t.after(() => { prevNav ? Object.defineProperty(globalThis, 'navigator', prevNav) : delete globalThis.navigator; });
  const values = ['md5', 'sha1', 'sha256', 'sha512', 'crc32'].map((k) => {
    const v = Object.assign(el(), { dataset: { bcHashV: k + '值' } });
    v.textContent = k + '值';
    return v;
  });
  r.rows.found['[data-bc-hash-v]'] = values;
  await r.fx.reply(0, hashed('结果的哈希', 3));
  await tick();
  assert.match(r.file.textContent, /选中的\.bin （3 B）/);
  globalThis.__banners = [];
  values[2].onclick();
  await tick();
  assert.deepEqual(copied, ['sha256值']);
  assert.deepEqual(globalThis.__banners, ['已复制 sha256值…']);
  delete globalThis.__banners;
});

// ---- 技能仓库 · 榜单（harness/skills.js）：连点两个标签 ----

function skillsRig(src) {
  const head = src.includes('const _skReq = guard();') ? cut(src, 'const _skReq = guard();', '\n') + '\n' : '';
  const fn = cut(src, 'function skLoadHome() {', '\n}\n');
  const fx = fakeFetch();
  const SK = { tab: 'trending', q: '', view: 'home', rows: null, loading: false };
  const banners = [];
  // _skFetch 自己把响应 json 过、把异常兜成 { ok:false }：假的请求封装照这个口径
  const _skFetch = (url) => new Promise((resolve) => { fx.queue.push({ url, resolve }); });
  const load = new Function('SK', '_skFetch', 'skRenderHome', 'skZhPatch', 'showBanner', 'setTimeout', 'guard',
    head + 'let _skZhRounds = 0;\n' + fn + '\nreturn skLoadHome;')(
    SK, _skFetch, () => {}, () => {}, (t) => banners.push(t), () => 0, guard);
  return { load, SK, fx, banners };
}

const SKILLS = 'js/harness/skills.js';

test('技能榜单：外网慢的时候连点「趋势」「热门」，先发的趋势榜迟到不覆盖热门榜', async () => {
  const r = skillsRig(read(SKILLS));
  const slow = r.load();                           // 趋势（慢）
  r.SK.tab = 'hot';
  const fast = r.load();                           // 热门（快）
  assert.match(r.fx.queue[0].url, /tab=trending/);
  assert.match(r.fx.queue[1].url, /tab=hot/);
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  assert.equal(r.SK.rows[0].key, 'hot-1');
  assert.equal(r.SK.loading, false);
  await r.fx.raw(0, { ok: true, rows: [{ key: 'trending-1' }] });
  await slow;
  assert.equal(r.SK.rows[0].key, 'hot-1', '趋势那趟迟到：榜单没被改回去');
});

test('技能榜单：先发那趟失败晚到，不把热门榜清成空榜、不弹「榜单拉取失败」', async () => {
  const r = skillsRig(read(SKILLS));
  const slow = r.load();
  r.SK.tab = 'hot';
  const fast = r.load();
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  await r.fx.raw(0, { ok: false, err: '网络请求失败' });
  await slow;
  assert.equal(r.SK.rows[0].key, 'hot-1', '趋势那趟失败晚到：榜单没被清空');
  assert.equal(r.banners.length, 0, '趋势那趟失败晚到：不弹提示');
});

test('技能榜单：新的一趟还在途，旧的那趟失败先回来——不清榜、不摘「加载中」、不弹提示', async () => {
  const r = skillsRig(read(SKILLS));
  r.SK.rows = [{ key: '上一批' }];
  const slow = r.load();
  r.SK.tab = 'hot';
  const fast = r.load();
  assert.equal(r.SK.loading, true);
  await r.fx.raw(0, { ok: false, err: '网络请求失败' });
  assert.equal(r.SK.rows[0].key, '上一批', '旧的那趟失败：榜单没被清空');
  assert.equal(r.SK.loading, true, '旧的那趟失败：新的一趟还在途，「加载中」不摘');
  assert.equal(r.banners.length, 0, '旧的那趟失败：不弹提示');
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  assert.equal(r.SK.loading, false);
  assert.equal(r.SK.rows[0].key, 'hot-1');
});

test('技能榜单：最新那趟失败，照常弹「榜单拉取失败」', async () => {
  const r = skillsRig(read(SKILLS));
  const p = r.load();
  await r.fx.raw(0, { ok: false, err: '网络请求失败' });
  await p;
  assert.equal(r.banners.length, 1);
  assert.equal(r.SK.rows, null);
});

test('技能榜单：一榜回来后再点下一标签，照常换成下一榜', async () => {
  const r = skillsRig(read(SKILLS));
  const first = r.load();
  await r.fx.raw(0, { ok: true, rows: [{ key: 'trending-1' }] });
  await first;
  assert.equal(r.SK.rows[0].key, 'trending-1');
  r.SK.tab = 'hot';
  const second = r.load();
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await second;
  assert.equal(r.SK.rows[0].key, 'hot-1');
});

test('技能榜单：中文搜索词——英译回来后发榜单请求，照常落榜', async () => {
  const r = skillsRig(read(SKILLS));
  r.SK.q = '中文';
  r.load();
  assert.equal(r.fx.queue.length, 1);
  assert.match(r.fx.queue[0].url, /\/api\/skills\/translate/);
  await r.fx.raw(0, { ok: true, en: 'chinese' });
  assert.equal(r.fx.queue.length, 2, '英译回来后发榜单请求');
  assert.match(r.fx.queue[1].url, /q=chinese/);
  await r.fx.raw(1, { ok: true, rows: [{ key: 'a-1' }] });
  assert.equal(r.SK.rows[0].key, 'a-1');
  assert.equal(r.SK.loading, false);
});

test('技能榜单：中文搜索词的英译还没回来就换了请求——英译回来后不再往下发', async () => {
  const r = skillsRig(read(SKILLS));
  r.SK.q = '中文';
  const slow = r.load();                           // 先发英译（慢）
  assert.match(r.fx.queue[0].url, /\/translate/);
  r.SK.q = '';
  r.SK.tab = 'hot';
  const fast = r.load();                           // 换成热门榜（快）
  assert.match(r.fx.queue[1].url, /tab=hot/);
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  await r.fx.raw(0, { ok: true, en: 'chinese' });  // 英译这才回来
  await slow;
  assert.equal(r.fx.queue.length, 2, '英译回来时这次请求已经过期：不再往下发');
  assert.equal(r.SK.rows[0].key, 'hot-1');
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须看得见坏结果 ----

/** 改坏一处源码；没命中就说明对照自己失效了。 */
function mutant(src, from, to) {
  assert.ok(src.includes(from), '变异没有命中：' + JSON.stringify(from.slice(0, 60)));
  return src.replace(from, to);
}

const USAGE_STALE = '      if (!_uReq.live(my)) return;\n      if (j.ok)';
const USAGE_FAIL = '    } catch (e) {\n      if (!_uReq.live(my)) return;';
const HASH_STALE = '      if (!req.live(my)) return;\n      if (!j.ok)';
const HASH_FAIL = '    } catch(e) {\n      if (!req.live(my)) return;';
const HASH_SIGNAL = 'const req = guard(signal);';
const SK_STALE = ')).then(r => {\n      if (!_skReq.live(my)) return;';
const SK_GO = '  const go = en => {\n    if (!_skReq.live(my)) return;';

test('对照（变异）：代理用量不认过期——7 日的数据配着「近 30 日」的标题；先发那趟失败晚到盖成「加载失败」', async () => {
  const src = read(USAGE);
  const a = usageRig(mutant(src, USAGE_STALE, '      if (j.ok)'));
  a.api.pxUsageInit(a.wrap);
  await a.fx.reply(0, a.payload(1, 1));
  a.btns[0].onclick();
  a.btns[1].onclick();
  await a.fx.reply(2, a.payload(30, 30));
  assert.equal(a.cols(), 30);
  await a.fx.reply(1, a.payload(7, 7));
  assert.match(a.title().textContent, /近 30 日/);
  assert.equal(a.cols(), 7, '变异体：7 日那趟迟到把图表换成了 7 日的');
  assert.equal(a.keep().textContent, '7', '变异体：7 日那趟迟到把数据改了回去');

  const b = usageRig(mutant(src, USAGE_FAIL, '    } catch (e) {'));
  b.api.pxUsageInit(b.wrap);
  await b.fx.reply(0, b.payload(1, 1));
  b.btns[0].onclick();
  b.btns[1].onclick();
  await b.fx.reply(2, b.payload(30, 30));
  await b.fx.fail(1, new Error('网络断了'));
  assert.equal(b.chart().innerHTML.includes('加载失败'), true, '变异体：先发那趟失败晚到盖成了「加载失败」');
});

test('对照（变异）：文件哈希不认过期——大文件的结果盖掉小文件；失败晚到盖成「请求失败」；宿主销毁后照写', async (t) => {
  const src = read(HASH);
  const badOf = async (from, to) => (await loadSource(mutant(src, from, to), 'tools/bit-calc-hash.js')).buildHashPanel;

  const a = hashRig(t, await badOf(HASH_STALE, '      if (!j.ok)'));
  const slow = a.hash('D:/大.bin');
  const fast = a.hash('D:/小.txt');
  await a.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  await a.fx.reply(0, hashed('大文件的哈希', 1024));
  await slow;
  assert.match(a.file.textContent, /大\.bin/, '变异体：大文件那趟迟到把文件名改了回去');
  assert.equal(a.rows.innerHTML.includes('大文件的哈希'), true, '变异体：大文件那趟迟到盖掉了哈希');

  const b = hashRig(t, await badOf(HASH_FAIL, '    } catch(e) {'));
  const slow2 = b.hash('D:/大.bin');
  const fast2 = b.hash('D:/小.txt');
  await b.fx.reply(1, hashed('小文件的哈希', 2));
  await fast2;
  await b.fx.fail(0, new Error('网络断了'));
  await slow2;
  assert.match(b.file.textContent, /请求失败/, '变异体：大文件那趟失败晚到盖成了「请求失败」');

  const c = hashRig(t, await badOf(HASH_SIGNAL, 'const req = guard();'));
  const p = c.hash('D:/大.bin');
  c.ac.abort();
  await c.fx.reply(0, hashed('大文件的哈希', 1024));
  await p;
  assert.equal(c.rows.innerHTML.includes('大文件的哈希'), true, '变异体：不认销毁信号，宿主销毁后照写');
});

test('对照（变异）：技能榜单不认过期——趋势榜盖掉热门榜；失败晚到清空榜单并弹提示', async () => {
  const r = skillsRig(mutant(read(SKILLS), SK_STALE, ')).then(r => {'));
  const slow = r.load();
  r.SK.tab = 'hot';
  const fast = r.load();
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  assert.equal(r.SK.rows[0].key, 'hot-1');
  await r.fx.raw(0, { ok: false, err: '网络请求失败' });
  await slow;
  assert.equal(r.SK.rows, null, '变异体：先发那趟失败晚到把热门榜清成了空榜');
  assert.equal(r.banners.length, 1, '变异体：先发那趟失败晚到弹了「榜单拉取失败」');

  const a = skillsRig(mutant(read(SKILLS), SK_STALE, ')).then(r => {'));
  const slow2 = a.load();
  a.SK.tab = 'hot';
  const fast2 = a.load();
  await a.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast2;
  await a.fx.raw(0, { ok: true, rows: [{ key: 'trending-1' }] });
  await slow2;
  assert.equal(a.SK.rows[0].key, 'trending-1', '变异体：趋势那趟迟到把榜单改了回去');
});

test('对照（变异）：技能榜单的英译那一步不认过期——换了请求之后仍然往下发', async () => {
  const r = skillsRig(mutant(read(SKILLS), SK_GO, '  const go = en => {'));
  r.SK.q = '中文';
  const slow = r.load();
  r.SK.q = '';
  r.SK.tab = 'hot';
  const fast = r.load();
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  await r.fx.raw(0, { ok: true, en: 'chinese' });
  await slow;
  assert.equal(r.fx.queue.length, 3, '变异体：英译回来后又发了一趟已经过期的榜单请求');
});
