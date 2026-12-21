// 「连接 AI」向导卡（web/js/sys/api-connect.js）
//
// 做法同 mcp-pop.test.mjs：把**真实的**源码去掉 import / export 放进 vm 上下文执行，
// 配一个最小假页面。所有「请求」都是手工控制的 deferred——结束前一定 resolve，不会挂住。
// 只依赖 Node 内置模块，不写盘、不联网。
//
// 为什么测这个（对抗评审 2026-12-06）：这块界面之前没有任何自动化用例，评审靠探针
// 抓到两处——请求进行中回车 / 点「跳过验证」会重复提交（两家并发时先点的覆盖后点的）；
// 「提醒过了」的标记在读状态之前就写下，后端还没起来的新用户这一整个页面会话都不会
// 再被提醒。另外钉住：跳过验证的那一次界面不说成「已连接」，提醒文案不出彩色 emoji。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/sys/api-connect.js'), 'utf8')
  .replace(/^import .*$/mg, '').replace(/^export /mg, '');
assert.ok(SRC.includes('function nudgeIfNotConnected') && SRC.includes('function mountConnectWizard'),
  '源码结构变了，用例要跟着改');

function fakeEl(name, extra = {}) {
  const e = {
    name, value: '', type: 'password', textContent: '', innerHTML: '', disabled: false, href: '',
    style: { display: '' }, handlers: {}, isConnected: true,
    focus() { e.focused = true; },
    addEventListener(ev, fn) { (e.handlers[ev] = e.handlers[ev] || []).push(fn); },
    ...extra,
  };
  return e;
}

// 假 DOM 按真实结构接线：#aiwKeyRow 是挂载宿主（向导卡）的直接子元素，标签与输入行
// 也是宿主下的根层节点；#aiwKey 在 .dd-row（#aiwKeyWrap）里。不能给每个元素配自造的
// parentElement——否则「隐藏宿主整卡」的 bug 会被放行。
function makeHost(list) {
  const els = {};
  const host = {
    style: { display: '' },
    set innerHTML(_h) { /* 不解析：元素由 querySelector 惰性给 */ },
    querySelector(sel) {
      if (!els[sel]) {
        const extra = sel === '#aiwProvider'
          ? { options: list.map(p => ({ value: p.id, textContent: p.name })) } : {};
        els[sel] = fakeEl(sel, extra);
      }
      return els[sel];
    },
  };
  // 真实结构：根层节点（#aiwKeyRow / #aiwKeyLbl / #aiwKeyWrap 等）的父元素是宿主；
  // #aiwKey 的父元素是 .dd-row（#aiwKeyWrap），#aiwKeyWrap 的兄弟 label 是 #aiwKeyLbl
  const rootEls = ['#aiwProvider', '#aiwNote', '#aiwKeyLbl', '#aiwKeyWrap', '#aiwKeyRow',
    '#aiwGo', '#aiwState', '#aiwSkip', '#aiwSkipLink', '#aiwEye', '#aiwKey', '#aiwNow', '#aiwKeyLink'];
  for (const s of rootEls) host.querySelector(s);
  for (const s of rootEls) els[s].parentElement = host;
  const row = els['#aiwKeyWrap'];
  els['#aiwKey'].parentElement = row;
  els['#aiwEye'].parentElement = row;
  row.previousElementSibling = els['#aiwKeyLbl'];
  return { host, el: (s) => host.querySelector(s) };
}

function boot({ fetchImpl, ss = new Map(), hasAction = true } = {}) {
  const log = { fetch: [], pop: [], dispatch: [], banner: [] };
  const ctx = {
    console, setTimeout, clearTimeout, JSON, Object, Array, Math, String, Error,
    esc: (s) => String(s),
    ICO16: { key: '<k/>', link: '<l/>', eye: '<eye/>', eyeOff: '<eyeoff/>' },
    notifyPop: (msg, ms) => { log.pop.push({ msg, ms }); return fakeEl('pop'); },
    showBanner: (msg) => log.banner.push(msg),
    hasUiAction: (a) => hasAction,
    dispatchUi: (r) => log.dispatch.push(r),
    fetch: (u, init) => { log.fetch.push({ u, init }); return fetchImpl(u, init); },
    sessionStorage: {
      getItem: (k) => (ss.has(k) ? ss.get(k) : null),
      setItem: (k, v) => { ss.set(k, String(v)); },
    },
  };
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  return { ctx, log, ss };
}

const LIST = [
  { id: 'company-gateway', name: '公司网关', recommend: true, flagship: 'f0', fast: 'a0' },
  { id: 'deepseek', name: 'DeepSeek', recommend: true, flagship: 'deepseek-v4-pro', fast: 'deepseek-flash',
    key_url: 'https://k.example' },
];
const body = (extra) => JSON.stringify(Object.assign(
  { ok: true, providers: LIST, default: 'deepseek', configured: false, active: '' }, extra || {}));
const resp = (b) => ({ json: async () => (typeof b === 'string' ? JSON.parse(b) : b) });

function deferred() {
  const d = {};
  d.promise = new Promise((res) => { d.res = res; });
  return d;
}
const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));

// 表能读到的假后端；连接请求挂起等用例回答（每再提交一次，用例先 next() 换一个新的挂起请求）
function wizard(extra) {
  let d = deferred();
  const { ctx, log } = boot({ fetchImpl: (u) => (u.endsWith('/providers') ? Promise.resolve(resp(body(extra))) : d.promise) });
  const { host, el } = makeHost(LIST);
  const p = ctx.mountConnectWizard(host, {});
  return { ctx, log, host, el, next: () => { d = deferred(); }, get d() { return d; }, p };
}

// ---- 提交

test('请求进行中：回车再按、主按钮再点、「跳过验证」都不重复提交', async () => {
  const w = wizard();
  await w.p;
  const inp = w.el('#aiwKey'), btn = w.el('#aiwGo');
  inp.value = '  sk-secret\n';
  btn.onclick();
  assert.equal(w.log.fetch.length, 2, '读表 1 次 + 提交 1 次');
  assert.equal(JSON.parse(w.log.fetch[1].init.body).id, 'deepseek', '默认选中推荐的那一家');
  assert.equal(JSON.parse(w.log.fetch[1].init.body).key, 'sk-secret', '首尾换行与空格被 trim');
  assert.equal(JSON.parse(w.log.fetch[1].init.body).verify, true);
  assert.equal(btn.disabled, true);
  inp.onkeydown({ key: 'Enter', preventDefault() {} });     // 回车：不经过主按钮的 disabled
  btn.onclick();
  w.el('#aiwSkipLink').onclick({ preventDefault() {} });     // 边验证边点「跳过验证」
  inp.onkeydown({ key: 'a', preventDefault() {} });          // 普通字符：不提交
  await wait();
  assert.equal(w.log.fetch.length, 2, '进行中只算一次');
  assert.ok(w.el('#aiwState').textContent.startsWith('正在连接'), w.el('#aiwState').textContent);
  w.d.res(resp({ ok: true, name: 'DeepSeek', verified: true }));
  await wait();
  assert.equal(btn.disabled, false, '结束了按钮恢复');
  assert.ok(w.el('#aiwState').textContent.startsWith('已连接到「DeepSeek」'), w.el('#aiwState').textContent);
  assert.equal(inp.value, '', '连上了密钥框清空');
  // 结束后可以再连
  inp.value = 'sk-again';
  w.next();
  btn.onclick();
  assert.equal(w.log.fetch.length, 3);
  w.d.res(resp({ ok: true, name: 'DeepSeek', verified: true }));
  await wait();
  assert.equal(btn.disabled, false);
});

test('空密钥不提交；验证不通时「跳过验证」只在连不上网络时出现', async () => {
  const w = wizard();
  await w.p;
  const inp = w.el('#aiwKey'), btn = w.el('#aiwGo');
  btn.onclick();
  assert.equal(w.log.fetch.length, 1, '没填密钥：不发请求');
  assert.equal(w.el('#aiwState').textContent, '请先粘贴密钥');
  // 密钥不对：说清楚，不给「跳过验证」（那是给网络不通准备的）
  inp.value = 'sk-wrong';
  btn.onclick();
  w.d.res(resp({ ok: false, why: 'bad_key', err: '密钥不对或没有权限' }));
  await wait();
  assert.equal(w.el('#aiwState').textContent, '密钥不对或没有权限');
  assert.equal(w.el('#aiwSkip').style.display, 'none');
  // 连不上：给「跳过验证」这条路
  inp.value = 'sk-may-be-right';
  w.next();
  btn.onclick();
  w.d.res(resp({ ok: false, why: 'unreachable', err: '连不上 api.deepseek.com' }));
  await wait();
  assert.equal(w.el('#aiwSkip').style.display, '');
  assert.equal(inp.value, 'sk-may-be-right', '失败时不清密钥框');
});

test('「跳过验证」那一次：请求体带 verify=false，界面如实说没有验证', async () => {
  const w = wizard();
  await w.p;
  const inp = w.el('#aiwKey');
  inp.value = 'sk-x';
  w.el('#aiwSkipLink').onclick({ preventDefault() {} });
  assert.equal(JSON.parse(w.log.fetch[1].init.body).verify, false);
  assert.ok(w.el('#aiwState').textContent.startsWith('正在保存'));
  w.d.res(resp({ ok: true, name: 'DeepSeek', verified: false }));
  await wait();
  const said = w.el('#aiwState').textContent;
  assert.ok(said.includes('没有验证') && !said.startsWith('已连接到'), said);
  assert.equal(w.el('#aiwSkip').style.display, 'none');
});

test('连上之后通知挂载方刷新，并把这张卡的容器交给它', async () => {
  const got = [];
  const d = deferred();
  const { ctx } = boot({ fetchImpl: (u) => (u.endsWith('/providers') ? Promise.resolve(resp(body())) : d.promise) });
  const { host, el } = makeHost(LIST);
  await ctx.mountConnectWizard(host, { onDone: (h) => got.push(h) });
  el('#aiwKey').value = 'sk-x';
  el('#aiwGo').onclick();
  d.res(resp({ ok: true, name: 'DeepSeek', verified: true, warning: 'w', notice: 'n' }));
  await wait();
  assert.equal(got.length, 1, 'onDone 调一次');
  assert.equal(got[0], host, '参数是容器：挂载方据此判断用户是不是还停在这个分区');
});

// ---- 提醒

test('「提醒过了」的标记只在真弹了之后才置', async () => {
  // 后端还没起来（读状态失败）：不弹、也不算提醒过——缓过来之后再调会弹
  let up = false;
  const a = boot({ fetchImpl: () => (up ? Promise.resolve(resp(body())) : Promise.reject(new Error('worker 未就绪'))) });
  a.ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(a.log.pop.length, 0);
  assert.equal(a.ss.get('fc_ai_nudge'), undefined, '没弹成：不留标记');
  up = true;
  a.ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(a.log.pop.length, 1);
  assert.equal(a.ss.get('fc_ai_nudge'), '1');
  a.ctx.nudgeIfNotConnected(0);                              // 同一页面会话只提醒一次
  await wait();
  assert.equal(a.log.pop.length, 1);
  // 已经连上了：不弹
  const b = boot({ fetchImpl: () => Promise.resolve(resp(body({ configured: true }))) });
  b.ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(b.log.pop.length, 0);
  // 没人接 open_settings（极简页面）：不弹一条点不动的通知，也不留标记
  const c = boot({ fetchImpl: () => Promise.resolve(resp(body())), hasAction: false });
  c.ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(c.log.pop.length, 0);
  assert.equal(c.ss.get('fc_ai_nudge'), undefined);
  // 这一页已经提醒过了：什么都不做
  const e = boot({ fetchImpl: () => Promise.resolve(resp(body())), ss: new Map([['fc_ai_nudge', '1']]) });
  e.ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(e.log.pop.length, 0);
  assert.equal(e.log.fetch.length, 0, '连状态都不读');
  // 同时调两次（延时还没到又调了一次）：只弹一条
  const f = boot({ fetchImpl: () => Promise.resolve(resp(body())) });
  f.ctx.nudgeIfNotConnected(0);
  f.ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(f.log.pop.length, 1);
});

test('提醒文案不出彩色 emoji；点通知走指令总线 open_settings / api', async () => {
  let popped = null;
  const { ctx, log } = boot({ fetchImpl: () => Promise.resolve(resp(body())) });
  const origPop = ctx.notifyPop;
  ctx.notifyPop = (msg, ms) => { popped = origPop(msg, ms); return popped; };
  ctx.nudgeIfNotConnected(0);
  await wait();
  assert.equal(log.pop.length, 1);
  assert.ok(!/\p{Extended_Pictographic}/u.test(log.pop[0].msg), '文案里有彩色 emoji：' + log.pop[0].msg);
  assert.equal(log.dispatch.length, 0);
  for (const fn of popped.handlers.click || []) fn();
  // 跨 vm 上下文的对象原型不同，deepStrictEqual 会判不等：按 JSON 内容比
  assert.equal(JSON.stringify(log.dispatch), JSON.stringify([{ action: 'open_settings', section: 'api' }]));
});

test('可点的文字动作都是 button，没有 <a href="#">（会被全局链接拦截器吞掉）', () => {
  assert.ok(SRC.includes('<button type="button" id="aiwSkipLink"'), '「跳过验证」是按钮');
  assert.ok(!/href="#"[^>]*>\s*(跳过|连接|重试)/.test(SRC), '可点的文字动作不许挂在 <a href="#"> 上');
  assert.ok(SRC.includes('autocomplete="off"') && SRC.includes('type="password"'), '密钥框：密码型 + 不自动填充');
  assert.ok(!/console\.(log|debug)/.test(SRC), '不打日志（密钥会进去）');
});

test('设置页把容器交给 onDone，用户已切走时不再重渲', () => {
  const s = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings.js'), 'utf8');
  assert.ok(s.includes('onDone: (host) => {') && s.includes('if (host && host.isConnected === false) return;'),
    '连接是异步的：用户切到别的分区后不能被顶回来');
  assert.ok(s.includes("import { mountConnectWizard, nudgeIfNotConnected } from './api-connect.js';"));
});

// ---- 免密钥模板（网页版 lanz-v3 的模型）----

const WEB_LIST = [
  { id: 'lanz-web', name: '澜智网页版', no_key: true, flagship: 'E-MiniMax-M4',
    fast: 'E-DeepSeek-V4.1(1214)', note: '免密钥，用当前 SSO 登录态', models: ['E-MiniMax-M4'] },
  { id: 'deepseek', name: 'DeepSeek', flagship: 'deepseek-v4-pro', fast: 'deepseek-flash',
    key_url: 'https://k.example' },
];

function webWizard() {
  let d = deferred();
  const { ctx, log } = boot({ fetchImpl: (u) => (u.endsWith('/providers')
    ? Promise.resolve(resp(body({ providers: WEB_LIST, default: 'lanz-web' }))) : d.promise) });
  const { host, el } = makeHost(WEB_LIST);
  const p = ctx.mountConnectWizard(host, {});
  return { ctx, log, host, el, next: () => { d = deferred(); }, get d() { return d; }, p };
}

test('免密钥模板：隐藏密钥框，不填密钥也能连接，请求体 key 为空且 verify=true', async () => {
  const w = webWizard();
  await w.p;
  assert.equal(w.el('#aiwKey').style.display, 'none', '免密钥模板隐藏密钥输入');
  assert.equal(w.el('#aiwEye').style.display, 'none', '眼睛按钮一起隐藏');
  assert.equal(w.el('#aiwKeyWrap').style.display, 'none', '密钥所在行隐藏');
  assert.equal(w.el('#aiwKeyLbl').style.display, 'none', '「API 密钥」标签隐藏');
  assert.equal(w.el('#aiwKeyRow').style.display, 'none', '去获取链接隐藏');
  assert.equal(w.host.style.display, '', '宿主（整张向导卡）绝不能被隐藏');
  assert.equal(w.el('#aiwGo').disabled, false);
  w.el('#aiwGo').onclick();
  assert.equal(w.log.fetch.length, 2, '读表 1 次 + 提交 1 次');
  const sent = JSON.parse(w.log.fetch[1].init.body);
  assert.equal(sent.id, 'lanz-web');
  assert.equal(sent.key, '', '免密钥模板不带密钥');
  assert.equal(sent.verify, true);
  assert.ok(w.el('#aiwState').textContent.includes('SSO'), w.el('#aiwState').textContent);
  w.d.res(resp({ ok: true, name: '澜智网页版', verified: true }));
  await wait();
  assert.ok(w.el('#aiwState').textContent.startsWith('已连接到「澜智网页版」'), w.el('#aiwState').textContent);
});

test('免密钥模板：没登录被拒时如实显示后端原因，不给「跳过验证」', async () => {
  const w = webWizard();
  await w.p;
  w.el('#aiwGo').onclick();
  w.d.res(resp({ ok: false, why: 'not_ready', err: '还没有登录海康 SSO（或会话已过期）' }));
  await wait();
  assert.equal(w.el('#aiwState').textContent, '还没有登录海康 SSO（或会话已过期）');
  assert.equal(w.el('#aiwSkip').style.display, 'none');
});

test('切回要密钥的模板：密钥框恢复显示，空密钥又会被拦', async () => {
  const w = webWizard();
  await w.p;
  const sel = w.el('#aiwProvider');
  sel.value = 'deepseek';
  sel.onchange();
  assert.equal(w.el('#aiwKey').style.display, '', '要密钥的模板恢复密钥输入');
  assert.equal(w.el('#aiwEye').style.display, '');
  assert.equal(w.el('#aiwKeyWrap').style.display, '', '密钥行恢复');
  assert.equal(w.el('#aiwKeyLbl').style.display, '', '密钥标签恢复');
  assert.equal(w.host.style.display, '', '宿主始终可见');
  w.el('#aiwGo').onclick();
  assert.equal(w.log.fetch.length, 1, '空密钥不发请求');
  assert.equal(w.el('#aiwState').textContent, '请先粘贴密钥');
});
