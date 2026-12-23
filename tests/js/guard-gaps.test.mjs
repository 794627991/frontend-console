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
import { cut, el, fakeFetch, mutant, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
// 哈希面板模块依赖 core/util.js（顶层碰界面，测试里加载不进来）：换成只给被用到的那两个导出的替身
stubWeb('core/util.js', `export const esc = (s) => String(s);
export function showBanner(text) { (globalThis.__banners = globalThis.__banners || []).push(String(text)); }`);
const { createHashPanel } = await web('tools/bit-calc-hash.js');

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', rel), 'utf8');

// ---- 代理用量（net/proxy-usage.js）：连点档位 ----

function usageRig(src) {
  const fx = fakeFetch();
  const body = src
    .replace(/^import\s*\{[^}]*\}\s*from\s*['"][^'"]+['"];?[ 	]*$/gm, '')
    .replace(/^export\s*\{[^}]*\};?[ 	]*$/gm, '');
  // 控制器依赖（guard / createStore / 纯逻辑 usageView / fetch）注入；视图仓库 uStore 是新的（每个 rig 独立）
  const api = new Function('guard', 'createStore', 'usageView', 'fetch',
    body + '\nreturn { pxUsageInit, pxUsageLoad, pxUsageSetRange, uStore };')(
    guard, makeStore, (j, range) => ({ keep: j.keep_days, title: range, cols: (j.items || []) }),
    fx.fetch);
  const st = () => api.uStore.get();
  return {
    fx, api,
    title: () => ({ textContent: st().view ? st().view.title : '' }),
    keep: () => ({ textContent: st().view ? String(st().view.keep) : '' }),
    chart: () => ({ innerHTML: st().error || '' }),
    cols: () => (st().view ? st().view.cols.length : 0),
    payload: (keep, n) => ({ ok: true, keep_days: keep, total: {},
      items: Array.from({ length: n }, (_, i) => ({ key: 'k' + i, label: 'L' + i, models: {} })) }),
  };
}
function makeStore(init) {
  let v = init;
  return { get: () => v, set: (p) => { v = Object.assign({}, v, p); return v; }, subscribe: () => () => {} };
}

const USAGE = 'js/net/proxy-usage.js';

test('代理用量：连点「近 7 日」「近 30 日」，先发后到的 7 日数据不覆盖 30 日', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit();                       // 挂载即拉一次（当日）
  await r.fx.reply(0, r.payload(1, 1));
  r.api.pxUsageSetRange('7d');                             // 近 7 日（慢）
  r.api.pxUsageSetRange('30d');                             // 近 30 日（快）
  assert.match(r.fx.queue[2].url, /range=30d/);
  await r.fx.reply(2, r.payload(30, 30));
  assert.equal(r.title().textContent, '30d');
  assert.equal(r.cols(), 30);
  await r.fx.reply(1, r.payload(7, 7));
  assert.equal(r.cols(), 30, '7 日那趟迟到：图表没被换成 7 日的');
  assert.equal(r.keep().textContent, '30', '7 日那趟迟到：数据没被改');
});

test('代理用量：先发那趟失败晚到，不把新结果盖成「加载失败」', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit();
  await r.fx.reply(0, r.payload(1, 1));
  r.api.pxUsageSetRange('7d');
  r.api.pxUsageSetRange('30d');
  await r.fx.reply(2, r.payload(30, 30));
  assert.equal(r.chart().innerHTML.includes('加载失败'), false);
  await r.fx.fail(1, new Error('网络断了'));
  assert.equal(r.chart().innerHTML.includes('加载失败'), false, '7 日那趟失败晚到：不提示');
});

test('代理用量：最新那趟失败，照常提示「加载失败」', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit();
  await r.fx.fail(0, new Error('网络断了'));
  assert.equal(r.chart().innerHTML.includes('加载失败'), true);
});

test('代理用量：一次回来后再点下一档，照常换成新档', async () => {
  const r = usageRig(read(USAGE));
  r.api.pxUsageInit();
  await r.fx.reply(0, r.payload(1, 1));
  r.api.pxUsageSetRange('7d');
  await r.fx.reply(1, r.payload(7, 7));
  assert.equal(r.cols(), 7);
  r.api.pxUsageSetRange('30d');
  await r.fx.reply(2, r.payload(30, 30));
  assert.equal(r.title().textContent, '30d');
  assert.equal(r.cols(), 30);
});

// ---- 程序员计算器 · 文件哈希面板（tools/bit-calc-hash.js）：连着拖两个文件 ----
// 整个模块直接加载（它顶层不碰界面）；请求、文件选择、复制、提示都由 createHashPanel 的 opt 注入，不碰全局。

function hashRig(build = createHashPanel) {
  const fx = fakeFetch();
  const ac = new AbortController();
  const banners = [];
  const copied = [];
  const ctl = build(ac.signal, {
    fetch: fx.fetch,
    pick: async () => 'D:/选中的.bin',
    copy: (v) => copied.push(v),
    banner: (text) => banners.push(String(text)),
  });
  return {
    ctl, fx, ac, banners, copied,
    hash: (p) => ctl.hashFile(p),
    get file() { return { textContent: ctl.get().file }; },
    get rows() { const rows = ctl.get().rows || []; return { innerHTML: rows.map((x) => x.name + ':' + x.value).join('\n') }; },
  };
}

const HASH = 'js/tools/bit-calc-hash.js';
const hashed = (digest, size) => ({ ok: true, size, md5: digest, sha1: digest, sha256: digest, sha512: digest, crc32: digest });

test('文件哈希：大文件算着的时候拖进小文件，先发的大文件结果迟到不覆盖小文件', async () => {
  const r = hashRig();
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

test('文件哈希：先发那趟失败晚到，不把小文件的结果盖成「计算失败」', async () => {
  const r = hashRig();
  const slow = r.hash('D:/大.bin');
  const fast = r.hash('D:/小.txt');
  await r.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.match(r.file.textContent, /小\.txt/, '大文件那趟失败晚到：文件名没被盖');
});

test('文件哈希：先发那趟算失败了晚到，不把小文件的结果盖成「计算失败」', async () => {
  const r = hashRig();
  const slow = r.hash('D:/大.bin');
  const fast = r.hash('D:/小.txt');
  await r.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  await r.fx.reply(0, { ok: false, err: '读不了' });
  await slow;
  assert.match(r.file.textContent, /小\.txt/, '大文件那趟算失败晚到：文件名没被盖');
  assert.equal(r.rows.innerHTML.includes('小文件的哈希'), true, '大文件那趟算失败晚到：哈希没被清');
});

test('文件哈希：最新那趟失败，照常提示', async () => {
  const r = hashRig();
  const p = r.hash('D:/大.bin');
  await r.fx.reply(0, { ok: false, err: '读不了' });
  await p;
  assert.match(r.file.textContent, /计算失败/);
});

test('文件哈希：一个算完再拖下一个，照常换成下一个', async () => {
  const r = hashRig();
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

test('文件哈希：标签页关了之后结果才回来，不动界面', async () => {
  const r = hashRig();
  const p = r.hash('D:/大.bin');
  assert.match(r.file.textContent, /计算中/);
  r.ac.abort();                                    // 宿主销毁
  await r.fx.reply(0, hashed('大文件的哈希', 1024));
  await p;
  assert.match(r.file.textContent, /计算中/, '宿主销毁之后回来：界面没动');
  assert.equal(r.rows.innerHTML, '', '宿主销毁之后回来：哈希没写');
});

test('文件哈希面板：拖入状态、打开文件、点值复制都接在控制器上（组件只是画状态）', async () => {
  const r = hashRig();
  // 拖入视觉反馈的控制器这一半：拖进来状态置真、离开 / 放下置假。
  // 画成边框色的那一半在 bit-calc-react.test.mjs 的「哈希面板：结果行与拖入高亮态」
  r.ctl.setDrag(true);
  assert.equal(r.ctl.get().drag, true);
  r.ctl.setDrag(false);
  assert.equal(r.ctl.get().drag, false);

  // 打开文件：选中之后交给 hashFile 发请求
  r.ctl.pickFile();
  await tick(); await tick(); await tick();
  assert.equal(r.fx.queue.length, 1, '打开文件：发出了计算请求');
  assert.equal(JSON.parse(r.fx.queue[0].body).path, 'D:/选中的.bin');

  // 点值复制：写剪贴板并提示
  await r.fx.reply(0, hashed('结果的哈希', 3));
  await tick();
  assert.match(r.file.textContent, /选中的\.bin （3 B）/);
  r.banners.length = 0;
  r.ctl.copyValue('sha256值');
  assert.deepEqual(r.copied, ['sha256值']);
  assert.deepEqual(r.banners, ['已复制 sha256值…']);
});

// ---- 技能仓库 · 榜单（harness/skills.js）：连点两个标签 ----

function skillsRig(src) {
  const head = src.includes('const _skReq = guard();') ? cut(src, 'const _skReq = guard();', '\n') + '\n' : '';
  const fn = cut(src, 'function skLoadHome() {', '\n}\n');
  const fx = fakeFetch();
  const SK = { q: '' };
  // loading / tab 在界面状态仓库：替身按真值收下、断言读它；榜单真身还在 SK.rows（快照口
  // skRenderHome 是替身，断言不经过它）
  const state = { tab: 'trending', loading: false };
  const SK_UI = { get: () => state, set(patch) { Object.assign(state, typeof patch === 'function' ? patch(state) : patch); } };
  const banners = [];
  // _skFetch 自己把响应 json 过、把异常兜成 { ok:false }：假的请求封装照这个口径
  const _skFetch = (url) => new Promise((resolve) => { fx.queue.push({ url, resolve }); });
  // 榜单属于哪一次打开（弹层的销毁信号，关面板即作废）；这里当成一直开着。续跑的定时器不执行
  // ——面板开着照常续跑、关了不续跑由 skills-close.test.mjs 守
  const load = new Function('SK', 'SK_UI', '_skFetch', 'skRenderHome', 'skZhPatch', 'showBanner', 'guard', 'timeout',
    head + 'let _skAc = new AbortController();\nlet _skZhRounds = 0;\n' + fn + '\nreturn skLoadHome;')(
    SK, SK_UI, _skFetch, () => {}, () => {}, (t) => banners.push(t), guard, () => 0);
  return { load, SK, state, fx, banners };
}

const SKILLS = 'js/harness/skills.js';

test('技能榜单：外网慢的时候连点「趋势」「热门」，先发的趋势榜迟到不覆盖热门榜', async () => {
  const r = skillsRig(read(SKILLS));
  const slow = r.load();                           // 趋势（慢）
  r.state.tab = 'hot';
  const fast = r.load();                           // 热门（快）
  assert.match(r.fx.queue[0].url, /tab=trending/);
  assert.match(r.fx.queue[1].url, /tab=hot/);
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  assert.equal(r.SK.rows[0].key, 'hot-1');
  assert.equal(r.state.loading, false);
  await r.fx.raw(0, { ok: true, rows: [{ key: 'trending-1' }] });
  await slow;
  assert.equal(r.SK.rows[0].key, 'hot-1', '趋势那趟迟到：榜单没被改回去');
});

test('技能榜单：先发那趟失败晚到，不把热门榜清成空榜、不弹「榜单拉取失败」', async () => {
  const r = skillsRig(read(SKILLS));
  const slow = r.load();
  r.state.tab = 'hot';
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
  r.state.tab = 'hot';
  const fast = r.load();
  assert.equal(r.state.loading, true);
  await r.fx.raw(0, { ok: false, err: '网络请求失败' });
  assert.equal(r.SK.rows[0].key, '上一批', '旧的那趟失败：榜单没被清空');
  assert.equal(r.state.loading, true, '旧的那趟失败：新的一趟还在途，「加载中」不摘');
  assert.equal(r.banners.length, 0, '旧的那趟失败：不弹提示');
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  assert.equal(r.state.loading, false);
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
  r.state.tab = 'hot';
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
  assert.equal(r.state.loading, false);
});

test('技能榜单：中文搜索词的英译还没回来就换了请求——英译回来后不再往下发', async () => {
  const r = skillsRig(read(SKILLS));
  r.SK.q = '中文';
  const slow = r.load();                           // 先发英译（慢）
  assert.match(r.fx.queue[0].url, /\/translate/);
  r.SK.q = '';
  r.state.tab = 'hot';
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

const USAGE_STALE = '    if (!_uReq.live(my)) return;\n    if (j.ok)';
const USAGE_FAIL = '  } catch (e) {\n    if (!_uReq.live(my)) return;';
const HASH_STALE = '      if (!req.live(my)) return;\n      if (!j.ok)';
const HASH_FAIL = '    } catch (e) {\n      if (!req.live(my)) return;';
const HASH_SIGNAL = 'const req = guard(signal);';
const SK_STALE = ')).then(r => {\n      if (!_skReq.live(my)) return;';
const SK_GO = '  const go = en => {\n    if (!_skReq.live(my)) return;';

test('对照（变异）：代理用量不认过期——7 日的数据配着「近 30 日」的标题；先发那趟失败晚到盖成「加载失败」', async () => {
  const src = read(USAGE);
  const a = usageRig(mutant(src, USAGE_STALE, '    if (j.ok)'));
  a.api.pxUsageInit();
  await a.fx.reply(0, a.payload(1, 1));
  a.api.pxUsageSetRange('7d');
  a.api.pxUsageSetRange('30d');
  await a.fx.reply(2, a.payload(30, 30));
  assert.equal(a.cols(), 30);
  await a.fx.reply(1, a.payload(7, 7));
  assert.equal(a.title().textContent, '30d');
  assert.equal(a.cols(), 7, '变异体：7 日那趟迟到把图表换成了 7 日的');
  assert.equal(a.keep().textContent, '7', '变异体：7 日那趟迟到把数据改了回去');

  const b = usageRig(mutant(src, USAGE_FAIL, '  } catch (e) {'));
  b.api.pxUsageInit();
  await b.fx.reply(0, b.payload(1, 1));
  b.api.pxUsageSetRange('7d');
  b.api.pxUsageSetRange('30d');
  await b.fx.reply(2, b.payload(30, 30));
  await b.fx.fail(1, new Error('网络断了'));
  assert.equal(b.chart().innerHTML.includes('加载失败'), true, '变异体：先发那趟失败晚到盖成了「加载失败」');
});

test('对照（变异）：文件哈希不认过期——大文件的结果盖掉小文件；失败晚到盖成「请求失败」；宿主销毁后照写', async (t) => {
  const src = read(HASH);
  const badOf = async (from, to) => (await loadSource(mutant(src, from, to), 'tools/bit-calc-hash.js')).createHashPanel;

  const a = hashRig(await badOf(HASH_STALE, '      if (!j.ok)'));
  const slow = a.hash('D:/大.bin');
  const fast = a.hash('D:/小.txt');
  await a.fx.reply(1, hashed('小文件的哈希', 2));
  await fast;
  await a.fx.reply(0, hashed('大文件的哈希', 1024));
  await slow;
  assert.match(a.file.textContent, /大\.bin/, '变异体：大文件那趟迟到把文件名改了回去');
  assert.equal(a.rows.innerHTML.includes('大文件的哈希'), true, '变异体：大文件那趟迟到盖掉了哈希');

  const b = hashRig(await badOf(HASH_FAIL, '    } catch (e) {'));
  const slow2 = b.hash('D:/大.bin');
  const fast2 = b.hash('D:/小.txt');
  await b.fx.reply(1, hashed('小文件的哈希', 2));
  await fast2;
  await b.fx.fail(0, new Error('网络断了'));
  await slow2;
  assert.match(b.file.textContent, /请求失败/, '变异体：大文件那趟失败晚到盖成了「请求失败」');

  const c = hashRig(await badOf(HASH_SIGNAL, 'const req = guard();'));
  const p = c.hash('D:/大.bin');
  c.ac.abort();
  await c.fx.reply(0, hashed('大文件的哈希', 1024));
  await p;
  assert.equal(c.rows.innerHTML.includes('大文件的哈希'), true, '变异体：不认销毁信号，宿主销毁后照写');
});

test('对照（变异）：技能榜单不认过期——趋势榜盖掉热门榜；失败晚到清空榜单并弹提示', async () => {
  const r = skillsRig(mutant(read(SKILLS), SK_STALE, ')).then(r => {'));
  const slow = r.load();
  r.state.tab = 'hot';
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
  a.state.tab = 'hot';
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
  r.state.tab = 'hot';
  const fast = r.load();
  await r.fx.raw(1, { ok: true, rows: [{ key: 'hot-1' }] });
  await fast;
  await r.fx.raw(0, { ok: true, en: 'chinese' });
  await slow;
  assert.equal(r.fx.queue.length, 3, '变异体：英译回来后又发了一趟已经过期的榜单请求');
});
