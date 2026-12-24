// 「连接 AI」向导卡（web/js/sys/api-connect*.js）
//
// 做法同 mcp-pop.test.mjs：把**真实的**控制器源码（api-connect-ctl.js，去掉 import / export）
// 放进 vm 上下文执行，配一个最小假仓库与记录器（组件渲染层换成记录 mount 调用）。所有「请求」
// 都是手工控制的 deferred——结束前一定 resolve，不会挂住。只依赖 Node 内置模块，不写盘、不联网。
//
// 为什么测这个：这块界面之前没有任何自动化用例，评审靠探针抓到两处——请求进行中回车 /
// 点「跳过验证」会重复提交（两家并发时先点的覆盖后点的）；「提醒过了」的标记在读状态之前
// 就写下，后端还没起来的新用户这一整个页面会话都不会再被提醒。另外钉住：跳过验证的那一次
// 界面不说成「已连接」，提醒文案不出彩色 emoji。渲染层换成 React 后，表单节点由组件快照画，
// 这里改为驱动控制器的仓库状态与动作；「可点的文字动作都是 button」「密钥框是密码型」在组件源上钉。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const JSX = fs.readFileSync(path.join(ROOT, 'web/js/sys/api-connect.jsx'), 'utf8');
const CTL_SRC = fs.readFileSync(path.join(ROOT, 'web/js/sys/api-connect-ctl.js'), 'utf8')
  .replace(/^import .*$/mg, '').replace(/^export /mg, '')
  .replace('const aiwApi = { mount: null };',
    'const aiwApi = { mount: (host, store, ctl) => { host.__ctl = ctl; host.__store = store; return {}; } };');
assert.ok(CTL_SRC.includes('function nudgeIfNotConnected') && CTL_SRC.includes('function mountConnectWizard'),
  '源码结构变了，用例要跟着改');

function fakeEl(name, extra = {}) {
  return { name, style: { display: '' }, handlers: {}, addEventListener(ev, fn) { (this.handlers[ev] = this.handlers[ev] || []).push(fn); }, ...extra };
}

// 最小仓库：与 core/store.js 同义（浅合并、Object.is 不变不通知）
function makeStore(init) {
  let st = init;
  return { get: () => st, set(p) { const d = typeof p === 'function' ? p(st) : p; let n = null;
    for (const k of Object.keys(d)) { if (Object.is(d[k], st[k])) continue; if (!n) n = Object.assign({}, st); n[k] = d[k]; }
    if (n) st = n; return st; }, subscribe: () => () => {} };
}

function boot({ fetchImpl, ss = new Map(), hasAction = true } = {}) {
  const log = { fetch: [], pop: [], dispatch: [], banner: [] };
  const ctx = {
    console, setTimeout, clearTimeout, JSON, Object, Array, Math, String, Error, Promise,
    createStore: makeStore,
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
  vm.runInContext(CTL_SRC, ctx);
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
  const host = { innerHTML: '' };
  const p = ctx.mountConnectWizard(host, {});
  return { ctx, log, host, get ctl() { return host.__ctl; }, get st() { return host.__store.get(); },
    next: () => { d = deferred(); }, get d() { return d; }, p };
}

// ---- 提交

test('请求进行中：回车再按、主按钮再点、「跳过验证」都不重复提交', async () => {
  const w = wizard();
  await w.p;
  w.ctl.setKey('  sk-secret\n');
  w.ctl.connect(true);
  assert.equal(w.log.fetch.length, 2, '读表 1 次 + 提交 1 次');
  assert.equal(JSON.parse(w.log.fetch[1].init.body).id, 'deepseek', '默认选中推荐的那一家');
  assert.equal(JSON.parse(w.log.fetch[1].init.body).key, 'sk-secret', '首尾换行与空格被 trim');
  assert.equal(JSON.parse(w.log.fetch[1].init.body).verify, true);
  assert.equal(w.st.busy, true, '进行中按钮禁用');
  w.ctl.connect(true);                 // 回车 / 主按钮再点
  w.ctl.connect(false);                // 边验证边点「跳过验证」
  await wait();
  assert.equal(w.log.fetch.length, 2, '进行中只算一次');
  assert.ok(w.st.state.msg.startsWith('正在连接'), w.st.state.msg);
  w.d.res(resp({ ok: true, name: 'DeepSeek', verified: true }));
  await wait();
  assert.equal(w.st.busy, false, '结束了按钮恢复');
  assert.ok(w.st.state.msg.startsWith('已连接到「DeepSeek」'), w.st.state.msg);
  assert.equal(w.st.key, '', '连上了密钥框清空');
  // 结束后可以再连
  w.ctl.setKey('sk-again');
  w.next();
  w.ctl.connect(true);
  assert.equal(w.log.fetch.length, 3);
  w.d.res(resp({ ok: true, name: 'DeepSeek', verified: true }));
  await wait();
  assert.equal(w.st.busy, false);
});

test('空密钥不提交；验证不通时「跳过验证」只在连不上网络时出现', async () => {
  const w = wizard();
  await w.p;
  let focused = 0;
  w.ctl.registerFocus(() => { focused++; });
  w.ctl.connect(true);
  assert.equal(w.log.fetch.length, 1, '没填密钥：不发请求');
  assert.equal(w.st.state.msg, '请先粘贴密钥');
  assert.equal(focused, 1, '空密钥拦下时把焦点放回密钥框');
  assert.ok(JSX.includes('ctl.registerFocus') && JSX.includes('ref={keyRef}'), '渲染层把密钥框的聚焦钩子登记给控制器');
  // 密钥不对：说清楚，不给「跳过验证」（那是给网络不通准备的）
  w.ctl.setKey('sk-wrong');
  w.ctl.connect(true);
  w.d.res(resp({ ok: false, why: 'bad_key', err: '密钥不对或没有权限' }));
  await wait();
  assert.equal(w.st.state.msg, '密钥不对或没有权限');
  assert.equal(w.st.skipShown, false);
  // 连不上：给「跳过验证」这条路
  w.ctl.setKey('sk-may-be-right');
  w.next();
  w.ctl.connect(true);
  w.d.res(resp({ ok: false, why: 'unreachable', err: '连不上 api.deepseek.com' }));
  await wait();
  assert.equal(w.st.skipShown, true);
  assert.equal(w.st.key, 'sk-may-be-right', '失败时不清密钥框');
});

test('「跳过验证」那一次：请求体带 verify=false，界面如实说没有验证', async () => {
  const w = wizard();
  await w.p;
  w.ctl.setKey('sk-x');
  w.ctl.connect(false);
  assert.equal(JSON.parse(w.log.fetch[1].init.body).verify, false);
  assert.ok(w.st.state.msg.startsWith('正在保存'));
  w.d.res(resp({ ok: true, name: 'DeepSeek', verified: false }));
  await wait();
  const said = w.st.state.msg;
  assert.ok(said.includes('没有验证') && !said.startsWith('已连接到'), said);
  assert.equal(w.st.skipShown, false);
});

test('连上之后通知挂载方刷新，并把这张卡的容器交给它', async () => {
  const got = [];
  const d = deferred();
  const { ctx } = boot({ fetchImpl: (u) => (u.endsWith('/providers') ? Promise.resolve(resp(body())) : d.promise) });
  const host = { innerHTML: '' };
  await ctx.mountConnectWizard(host, { onDone: (h) => got.push(h) });
  host.__ctl.setKey('sk-x');
  host.__ctl.connect(true);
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

test('可点的文字动作都是 button，没有 <a href="#">（会被全局链接拦截器吞掉）；密钥框是密码型', () => {
  assert.ok(JSX.includes('<button type="button" id="aiwSkipLink"'), '「跳过验证」是按钮');
  assert.ok(!/href="#"[^>]*>\s*(跳过|连接|重试)/.test(JSX), '可点的文字动作不许挂在 <a href="#"> 上');
  assert.ok(JSX.includes('autoComplete="off"') && JSX.includes("'password'"), '密钥框：密码型 + 不自动填充');
  assert.ok(!/console\.(log|debug)/.test(CTL_SRC) && !/console\.(log|debug)/.test(JSX), '不打日志（密钥会进去）');
  // 免密钥模板隐藏密钥相关节点只靠这几个 display 开关，宿主（整张卡）从不改样式
  assert.ok(JSX.includes("display: useKey ? '' : 'none'") && JSX.includes("display: showKeyRow ? '' : 'none'"), '免密钥模板的隐藏开关在');
});

test('设置页把容器交给 onDone，用户已切走时不再重渲', () => {
  const s = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings-api-ctl.js'), 'utf8');
  assert.ok(s.includes('onDone: (host) => {') && s.includes('if (host && host.isConnected === false) { apiStore.set({ newMode: false }); return; }'),
    '连接是异步的：用户切到别的分区后不能被顶回来（只同步仓库的 newMode，不重挂）');
  assert.ok(s.includes("import { mountConnectWizard } from './api-connect.js';"));
  // nudgeIfNotConnected 的调用点挪到设置页入口 settings.js（open_settings 登记之后）
  const en = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings.js'), 'utf8');
  assert.ok(en.includes("import { nudgeIfNotConnected } from './api-connect.js';"));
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
  const host = { innerHTML: '' };
  const p = ctx.mountConnectWizard(host, {});
  return { ctx, log, host, get ctl() { return host.__ctl; }, get st() { return host.__store.get(); },
    next: () => { d = deferred(); }, get d() { return d; }, p };
}

test('免密钥模板：隐藏密钥框（组件按 no_key 画），不填密钥也能连接，请求体 key 为空且 verify=true', async () => {
  const w = webWizard();
  await w.p;
  const st = w.st;
  assert.equal(st.pickId, 'lanz-web');
  assert.equal(st.list.find(p => p.id === st.pickId).no_key, true, '免密钥模板：组件据 no_key 隐藏密钥相关节点');
  assert.equal(st.busy, false);
  w.ctl.connect(true);
  assert.equal(w.log.fetch.length, 2, '读表 1 次 + 提交 1 次');
  const sent = JSON.parse(w.log.fetch[1].init.body);
  assert.equal(sent.id, 'lanz-web');
  assert.equal(sent.key, '', '免密钥模板不带密钥');
  assert.equal(sent.verify, true);
  assert.ok(w.st.state.msg.includes('SSO'), w.st.state.msg);
  w.d.res(resp({ ok: true, name: '澜智网页版', verified: true }));
  await wait();
  assert.ok(w.st.state.msg.startsWith('已连接到「澜智网页版」'), w.st.state.msg);
});

test('免密钥模板：没登录被拒时如实显示后端原因，不给「跳过验证」', async () => {
  const w = webWizard();
  await w.p;
  w.ctl.connect(true);
  w.d.res(resp({ ok: false, why: 'not_ready', err: '还没有登录海康 SSO（或会话已过期）' }));
  await wait();
  assert.equal(w.st.state.msg, '还没有登录海康 SSO（或会话已过期）');
  assert.equal(w.st.skipShown, false);
});

test('切回要密钥的模板：密钥相关节点恢复显示（组件按 no_key 判断），空密钥又会被拦', async () => {
  const w = webWizard();
  await w.p;
  w.ctl.pick('deepseek');
  assert.equal(w.st.pickId, 'deepseek');
  assert.equal(w.st.list.find(p => p.id === w.st.pickId).no_key, undefined, '要密钥的模板：组件恢复密钥输入');
  assert.equal(w.st.skipShown, false);
  w.ctl.connect(true);
  assert.equal(w.log.fetch.length, 1, '空密钥不发请求');
  assert.equal(w.st.state.msg, '请先粘贴密钥');
  // 组件源里：免密钥只隐藏密钥 label / 输入行 / 去获取行 / 输入框 / 眼睛，不看宿主
  for (const id of ['aiwKeyLbl', 'aiwKeyWrap', 'aiwKey', 'aiwEye']) {
    assert.ok(new RegExp(`(id="${id}"[^>]*style=\\{\\{[^}]*display: useKey \\? '' : 'none')`).test(JSX), '组件隐藏 ' + id);
  }
});
