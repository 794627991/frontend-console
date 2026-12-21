// 模型负载悬浮卡（web/js/lanzi/loads-tip.js）
//
// 做法同 api-connect.test.mjs：把真实源码去掉 import / export 放进 vm 上下文执行，
// 配一个最小假页面（document / 元素 / fetch / 定时器）；guard 用真的 core/guard.js。
// 只依赖 Node 内置模块与工程内的 guard.js，不落盘。
//
// 钉住的行为：
//   · 悬停两个锚点（顶部 Lanzi 标签 / 侧栏「机器人」按钮）出卡，移出收卡
//   · 判过「当前上游不支持负载」后，再悬停仍会重拉：上游切回 lanzi（不刷新页面）能恢复出卡
//   · 不支持时悬停先不画空卡，等这次结果回来确认支持才画；移出后迟到的结果不画
//   · 支持状态下、悬停中途上游变成不支持 → 收卡
//   · 宿主收卡（标签页关闭时宿主调 hide()，没有 mouseout）同样作废在途的那一趟：
//     迟到的结果不重新出卡、不起定时器
//   · 移出后立刻再悬停：上一次悬停的「不支持」迟到回来，收不掉新一次悬停的卡
//
// buildModule 可给一个改源码的函数（变异对照用）：改坏一处，对应断言必须红。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { guard } from '../../web/js/core/guard.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function buildModule(mut) {
  const raw = read('web/js/lanzi/loads-tip.js');
  const src = (mut ? mut(raw) : raw)
    .replace(/^import .*$/mg, '')
    .replace(/^export /mg, '');
  assert.ok(src.includes('function bindHover()'), 'loads-tip.js 源码结构变了，用例要跟着改');
  assert.ok(src.includes('async function fetchLoads('), 'loads-tip.js 缺 fetchLoads');

  const docListeners = {};
  const timers = new Map();
  let timerSeq = 0;
  let tipEl = null;
  const makeEl = () => ({
    className: '', innerHTML: '', style: {},
    offsetWidth: 260, offsetHeight: 96,
    getBoundingClientRect: () => ({ top: 100, bottom: 135, left: 10, right: 200 }),
  });
  const document = {
    addEventListener(ev, fn) { (docListeners[ev] = docListeners[ev] || []).push(fn); },
    createElement() { return makeEl(); },
    contains(el) { return el === tipEl; },
    body: { appendChild(el) { tipEl = el; } },
  };
  const win = { innerHeight: 720, innerWidth: 1280 };
  const fetchCalls = [];
  const fetchQueue = [];
  const ctx = {
    document, window: win, esc: (s) => String(s), guard,
    fetch: (url) => {
      fetchCalls.push(url);
      return new Promise((resolve) => { fetchQueue.push(resolve); });
    },
    setInterval: (fn) => { const id = ++timerSeq; timers.set(id, fn); return id; },
    clearInterval: (id) => { timers.delete(id); },
  };
  vm.runInNewContext(src, ctx);
  ctx.bindHover();

  const fire = (type, target, relatedTarget = null) => {
    for (const fn of docListeners[type] || []) fn({ target, relatedTarget });
  };
  // 锚点：closest 按 diary 规则只在选择器匹配时返回自身
  const anchorFor = (sel) => ({
    closest(s) { return s === sel ? this : null; },
    contains(x) { return x === this; },
    getBoundingClientRect: () => ({ top: 100, bottom: 135, left: 10, right: 200 }),
  });
  const tabAnchor = anchorFor('.tab[data-port-id="lanzi:main"]');
  const btnAnchor = anchorFor('[data-hg-login-toggle]');
  const kid = {};

  return {
    fire, tabAnchor, btnAnchor, kid, docListeners, timers, fetchCalls, fetchQueue,
    // 宿主收卡的入口（标签页关闭时宿主的 teardown 调它）
    hide: ctx.hide,
    getTip: () => tipEl,
    // 让在途的 fetch 带着给定响应回来
    resolveNext(status) {
      const res = fetchQueue.shift();
      assert.ok(res, '没有在途的 fetch 可回');
      res({ json: async () => status });
      return new Promise((r) => setTimeout(r, 0));
    },
  };
}

const LOADS = [
  { name: 'Lanz-Auto', pct: 42, level: 'normal' },
  { name: 'Lanz-Flash', pct: 5, level: 'idle' },
];
const OK = { ok: true, model_loads_supported: true, lanz_active: true, model_loads: LOADS, model_loads_err: '' };
const UNSUPPORTED = { ok: true, model_loads_supported: false, lanz_active: false, model_loads: null, model_loads_err: '' };

test('悬停两个锚点出卡、移出收卡；接受的 fetch 只打 /api/lanzi/status', async () => {
  const m = buildModule();
  m.fire('mouseover', m.kid);   // 不是锚点：什么都不发生
  assert.equal(m.fetchCalls.length, 0);

  for (const anchor of [m.tabAnchor, m.btnAnchor]) {
    const before = m.fetchCalls.length;
    m.fire('mouseover', anchor);
    assert.equal(m.fetchCalls.length, before + 1);
    assert.equal(m.fetchCalls[m.fetchCalls.length - 1], '/api/lanzi/status');
    await m.resolveNext(OK);
    const tip = m.getTip();
    assert.ok(tip, '悬停应建出卡片元素');
    assert.equal(tip.style.display, 'block', '支持负载时卡应可见');
    assert.ok(tip.innerHTML.includes('Lanz-Auto') && tip.innerHTML.includes('42%'), '卡里应有负载行');

    m.fire('mouseout', anchor);
    assert.equal(tip.style.display, 'none', '移出应收卡');
  }
});

test('先判不支持（lanzi-web / 别家网关），上游切回 lanzi 后不刷新页面再悬停能恢复出卡', async () => {
  const m = buildModule();
  // 第一次悬停：后端说当前上游不支持负载
  m.fire('mouseover', m.tabAnchor);
  await m.resolveNext(UNSUPPORTED);
  assert.notEqual(m.getTip().style.display, 'block', '不支持时不出卡');
  m.fire('mouseout', m.tabAnchor);
  assert.equal(m.timers.size, 0, '移出后不应留定时器');

  // 上游切回 lanzi（不刷新模块）：再悬停必须重新去拉，拉到支持就出卡
  m.fire('mouseover', m.tabAnchor);
  assert.equal(m.fetchCalls.length, 2, '判过不支持后仍要重拉一次');
  await m.resolveNext(OK);
  assert.equal(m.getTip().style.display, 'block', '切回 lanzi 后悬停应恢复出卡');
  assert.ok(m.getTip().innerHTML.includes('Lanz-Flash'), '恢复后卡里是新的负载数据');
  m.fire('mouseout', m.tabAnchor);
});

test('判过不支持后悬停：结果回来前不闪空卡，移出后迟到的结果也不画', async () => {
  const m = buildModule();
  m.fire('mouseover', m.tabAnchor);
  await m.resolveNext(UNSUPPORTED);
  m.fire('mouseout', m.tabAnchor);

  // 再悬停：fetch 还在途，此时卡应保持不可见（不画「负载加载中…」空卡）
  m.fire('mouseover', m.tabAnchor);
  assert.notEqual(m.getTip().style.display, 'block', '结果回来前不画空卡');
  // 还没回来就移出
  m.fire('mouseout', m.tabAnchor);
  await m.resolveNext(OK);   // 迟到的「支持」结果
  assert.notEqual(m.getTip().style.display, 'block', '移出后迟到的结果不许把卡画出来');
  assert.equal(m.timers.size, 0, '迟到的结果不许起定时器');
});

test('支持状态下悬停、中途上游变成不支持 → 收卡', async () => {
  const m = buildModule();
  m.fire('mouseover', m.btnAnchor);
  await m.resolveNext(OK);
  assert.equal(m.getTip().style.display, 'block');

  // 第二次悬停（比如换方案后再来）：这次拉到不支持
  m.fire('mouseout', m.btnAnchor);
  m.fire('mouseover', m.btnAnchor);
  await m.resolveNext(UNSUPPORTED);
  assert.notEqual(m.getTip().style.display, 'block', '拉到不支持后应收卡');
  m.fire('mouseout', m.btnAnchor);
});

test('悬停中负载为空且无错误：出卡显示占位加载文案，不崩', async () => {
  const m = buildModule();
  m.fire('mouseover', m.tabAnchor);
  await m.resolveNext({ ok: true, model_loads_supported: true, lanz_active: true, model_loads: null, model_loads_err: '' });
  const tip = m.getTip();
  assert.equal(tip.style.display, 'block');
  assert.ok(tip.innerHTML.includes('负载加载中'), '空负载时显示加载中占位');
  m.fire('mouseout', m.tabAnchor);
});

test('判过不支持后悬停、请求在途时宿主收卡（标签页关闭调 hide()）：迟到的结果不重新出卡、不起定时器', async () => {
  const m = buildModule();
  m.fire('mouseover', m.tabAnchor);
  await m.resolveNext(UNSUPPORTED);
  m.fire('mouseout', m.tabAnchor);

  // 再悬停：fetch 在途，卡隐藏
  m.fire('mouseover', m.tabAnchor);
  assert.equal(m.fetchCalls.length, 2);
  assert.notEqual(m.getTip().style.display, 'block');
  // 宿主收卡。指针停在标签上点关闭时 Chromium 不补发 mouseout——这条路径没有 mouseout
  // 来收卡，只能靠 hide() 自己作废在途的那一趟
  m.hide();
  assert.equal(m.timers.size, 0);
  await m.resolveNext(OK);   // 迟到的「支持」结果
  assert.notEqual(m.getTip().style.display, 'block', '宿主收卡后，迟到的结果不许把卡重新画出来');
  assert.equal(m.timers.size, 0, '迟到的结果不许起定时器：否则每 20 秒拉一次状态，直到再悬停移出一次');
  // 收卡不是弄死：之后再悬停照常出卡
  m.fire('mouseover', m.tabAnchor);
  assert.equal(m.fetchCalls.length, 3);
  await m.resolveNext(OK);
  assert.equal(m.getTip().style.display, 'block', '宿主收卡之后再悬停应能恢复出卡');
  m.fire('mouseout', m.tabAnchor);
  assert.equal(m.timers.size, 0);
});

test('支持状态下请求在途时宿主收卡：迟到的结果不重画、不留定时器', async () => {
  // 这条路径不靠凭据也安全（结果回来时卡是隐藏的就不画），钉住的是「收卡之后什么都不留」
  const m = buildModule();
  m.fire('mouseover', m.tabAnchor);   // 同步出卡 + 起定时器，fetch 在途
  assert.equal(m.getTip().style.display, 'block');
  m.hide();                           // 宿主收卡
  assert.equal(m.getTip().style.display, 'none');
  assert.equal(m.timers.size, 0);
  await m.resolveNext(OK);            // 迟到结果
  assert.notEqual(m.getTip().style.display, 'block', '宿主收卡后迟到的结果不许重画');
  assert.equal(m.timers.size, 0);
});

test('移出后立刻再悬停：上一次悬停的「不支持」迟到回来，收不掉新一次悬停的卡', async () => {
  // 第一次悬停（supported 初值 true：先出卡、fetch 在途）→ 移出 → 再悬停（新的一代，先出卡、又一个 fetch 在途）
  const m = buildModule();
  m.fire('mouseover', m.tabAnchor);
  m.fire('mouseout', m.tabAnchor);
  m.fire('mouseover', m.tabAnchor);
  assert.equal(m.fetchCalls.length, 2);
  assert.equal(m.getTip().style.display, 'block', '新一次悬停的卡已经出来了');
  await m.resolveNext(UNSUPPORTED);   // 上一次悬停的那一趟先回：不支持
  assert.equal(m.getTip().style.display, 'block', '上一次悬停的迟到结果不许收掉新一次悬停的卡');
  assert.equal(m.timers.size, 1, '定时器是新一次悬停的，不许被收掉');
  await m.resolveNext(OK);            // 新一次悬停的那一趟回来：支持，照常重画
  assert.equal(m.getTip().style.display, 'block');
  assert.ok(m.getTip().innerHTML.includes('Lanz-Auto'));
  m.fire('mouseout', m.tabAnchor);
  // 对照：取数时不认凭据——同一个迟到结果把新一次悬停的卡收掉
  const naive = (s) => {
    const t = s.replace("if (!j || !j.ok || !_hover.live(ticket)) return supported;\n",
      "if (!j || !j.ok) return supported;\n");
    assert.notEqual(t, s, '变异没有命中');
    return t;
  };
  const bad = buildModule(naive);
  bad.fire('mouseover', bad.tabAnchor);
  bad.fire('mouseout', bad.tabAnchor);
  bad.fire('mouseover', bad.tabAnchor);
  await bad.resolveNext(UNSUPPORTED);
  assert.notEqual(bad.getTip().style.display, 'block', '变异体：迟到的不支持结果收掉了新一次悬停的卡');
  assert.equal(bad.timers.size, 0, '变异体：定时器也被收掉了');
});

// ---- 额度区「上游」那一行（web/js/lanzi/panel.js 的 upstreamLabel）----
// panel.js 整体依赖真页面（连接表、标签页、机器人界面），这里只把这一个纯函数切出来跑

test('额度区「上游」那一行：lanz-web 方案按种类显示成人话，其余显示上游 host，读不出是「-」', () => {
  const m = /^function upstreamLabel\(j\) \{\n([\s\S]*?)\n\}/m.exec(read('web/js/lanzi/panel.js'));
  assert.ok(m, 'panel.js 里找不到 upstreamLabel，源码结构变了');
  const body = m[1];
  const label = (j) => vm.runInNewContext('(function (j) {\n' + body + '\n})')(j);
  assert.equal(label({ upstream_kind: 'web_bridge', upstream_host: '127.0.0.1' }), '上游：澜智网页版（经本机桥接）');
  assert.equal(label({ upstream_kind: 'gateway', upstream_host: 'lanzi.example' }), '上游：lanzi.example');
  assert.equal(label({}), '上游：-');
  // 对照（变异）：去掉按种类的分支——lanz-web 方案显示成一串 127.0.0.1
  const flat = body.replace(/j\.upstream_kind === 'web_bridge' \? '[^']*' : /, '');
  assert.notEqual(flat, body, '变异没有命中');
  const bad = (j) => vm.runInNewContext('(function (j) {\n' + flat + '\n})')(j);
  assert.equal(bad({ upstream_kind: 'web_bridge', upstream_host: '127.0.0.1' }), '上游：127.0.0.1');
});
