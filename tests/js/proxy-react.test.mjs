// 代理与方案（net/proxy-*、sys/api-connect*、sys/profile-models*）React 迁移的测试：
// 纯函数（proxy-pure）、控制器行为（proxy-panel-ctl 落仓库 / 保鲜期 / 历史增量 / 弹窗；proxy-usage 档位凭据）、
// 组件 SSR 结构与事件接线（ProxyPane / ConnectWizard / ProfileModels）、装配（buildProxyTab、mountConnectWizard、
// mountProfileModels）。只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {},
  dataset: {}, classList: { contains: () => false, add() {}, remove() {}, toggle() {} }, innerHTML: '', children: [],
  appendChild(c) { this.children.push(c); }, removeChild() {}, insertBefore() {}, querySelector: () => null,
  querySelectorAll: () => [], ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || {
  body: T(), createElement: () => T(), querySelectorAll: () => [], querySelector: () => null,
  getElementById: () => null, addEventListener() {}, removeEventListener() {},
};
globalThis.__pxLog = { banners: [], polls: [], disposed: [], fetches: [], switched: [], refreshed: 0, mounted: 0 };
globalThis.MutationObserver = class { constructor(cb) { this.cb = cb; } observe(target, opts) { this.target = target; this.opts = opts; globalThis.__pxMO = this; } disconnect() { this.disconnected = true; } };
stubWeb('core/util.js', `
export const connections = (globalThis.__pxConns = globalThis.__pxConns || {});
export const tabs = (globalThis.__pxTabs = { children: [], querySelector: () => null, insertBefore(el) { this.children.push(el); } });
export const termArea = (globalThis.__pxTerm = { children: [], querySelector: () => null, appendChild(el) { this.children.push(el); } });
export const $ = () => null;
export const esc = (s) => String(s == null ? '' : s);
export const showBanner = (t) => { globalThis.__pxLog.banners.push(String(t)); };
export const notifyPop = () => ({ addEventListener() {}, style: {} });
export const dispatchUi = () => {}; export const hasUiAction = () => true;
`);
stubWeb('core/tabs.js', `
export function _initTabDrag() {}
export function addTabDisposed(fn) { globalThis.__pxLog.disposed.push(fn); }
export function switchTab(pid) { globalThis.__pxLog.switched.push(pid); const c = globalThis.__pxConns[pid]; if (c && c.wrap) c.wrap.style.display = 'flex'; if (c && typeof c.onResumePoll === 'function') c.onResumePoll(); }
export function tabClose() {}
export function tabSignal() { return new AbortController().signal; }
`);
stubWeb('core/poll.js', `
export function poller(fn, opts) {
  const p = { fn, opts, stops: 0, pokes: 0 };
  (globalThis.__pxLog.polls.push(p));
  return { stop() { p.stops++; }, poke() { p.pokes++; if (p.opts.visible && !p.opts.visible()) return;
    p.busy = true; const r = fn(() => p.live !== false); Promise.resolve(r).then(() => { p.busy = false; }); } };
}`);
stubWeb('core/sense.js', `export function dispatchUi() {} export function hasUiAction() { return true; }`);
stubWeb('term/sidebar.js', `export function refreshSidebar() { globalThis.__pxLog.refreshed++; }`);
stubWeb('harness/base.js', `
export function _hgWinTag(n) { n = Number(n) || 0; if (!n) return ''; return n >= 1000000 ? Math.round(n / 1000000) + 'M' : n >= 1000 ? Math.round(n / 1000) + 'K' : String(n); }`);

const pure = await web('net/proxy-pure.js');
const uStoreMod = await web('net/proxy-usage.js');
const ctl = await web('net/proxy-panel-ctl.js');
const { ProxyPane, RetryModal, HrModal } = await web('net/proxy-panel.js');
const aic = await web('sys/api-connect.js');
const { ProfileModels } = await web('sys/profile-models-panel.js');
const { createStore } = await web('core/store.js');
const { createElement } = await import('react');
const render = await serverRenderer();

const makeStore = (init) => { let st = init; const subs = new Set(); return { get: () => st,
  subscribe: (fn) => { subs.add(fn); return () => subs.delete(fn); }, set: (p) => { st = Object.assign({}, st, p); for (const f of subs) f(st); return st; } }; };
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };
const tick = () => new Promise((r) => setImmediate(r));

// ---- 纯函数 ----

test('proxy-pure：统计卡、状态类名、时长与入口过滤', () => {
  assert.equal(pure.statusClass('HEALTHY'), 'px-badge px-healthy');
  assert.equal(pure.statusClass('WEIRD'), 'px-badge px-stopped');
  assert.equal(pure.fnum(12345), '1.2W');
  assert.equal(pure.fnum(1234), '1.2k');
  assert.equal(pure.tok(1234567), '1.23M');
  assert.equal(pure.upTxt(45), '45s');
  assert.equal(pure.upTxt(120), '2m');
  assert.equal(pure.upTxt(5400), '1.5h');
  assert.equal(pure.statsCards(null), null);
  const cards = pure.statsCards({ total_requests: 10, total_success: 8, total_giveups: 1, total_client_gone: 1,
    total_overloads: 3, total_retries: 2, total_input_tokens: 1234, total_output_tokens: 567, uptime_seconds: 30 });
  assert.deepEqual(cards.map(c => c[0]), ['总请求', '成功率', '429/5xx', '重试', '失败', '输入 tokens', '输出 tokens', '运行']);
  assert.equal(cards[1][1], '80.0%');
  assert.equal(cards[4][1], '2');
  assert.equal(cards[7][1], '30s');
  assert.equal(pure.statsCards({}).find(c => c[0] === '成功率')[1], '100.0%', '零请求成功率 100.0%');
  // 护栏拒量不计失败、成功率分母剔除；全拒显示「—」
  const cr = pure.statsCards({ total_requests: 2, total_success: 1, total_body_refused: 1 });
  assert.equal(cr.find(c => c[0] === '成功率')[1], '100.0%');
  assert.equal(cr.find(c => c[0] === '失败')[1], '0');
  const allRefused = pure.statsCards({ total_requests: 2, total_success: 0, total_body_refused: 2 });
  assert.equal(allRefused.find(c => c[0] === '成功率')[1], '—', '全被护栏拒没有有效请求，显示 —');
  assert.equal(pure.notEntry('http://127.0.0.1:37349/anthropic'), '');
  assert.equal(pure.notEntry('http://localhost:8787/x'), '');
  assert.equal(pure.notEntry('  https://api.deepseek.com  '), 'https://api.deepseek.com');
});

test('proxy-pure：上游地址行（多方案 / 计数 / 入口过滤 / 地址读不到）/ 压缩与重试文案 / 历史行', () => {
  const j = { base_url: 'http://127.0.0.1:37349/anthropic', direct_url: 'https://direct.example/anthropic',
    routing: { ready: true, counts: [{ name: 'A', requests: 3 }, { tag: 't2', name: 'Ghost', requests: 1 }] } };
  const profiles = [{ name: 'A', base_url: 'https://a.example/anthropic', active: true },
    { name: 'B', base_url: 'https://b.example/anthropic', active: false }];
  const v = pure.routesView(j, profiles);
  assert.equal(v.state.text, '入口可用');
  assert.equal(v.title, '各方案的上游地址');
  assert.equal(v.named, true); assert.equal(v.counted, true);
  assert.deepEqual(v.rows, [
    { name: 'A', url: 'https://direct.example/anthropic', active: true, n: 3 },
    { name: 'B', url: 'https://b.example/anthropic', active: false, n: 0 },
    { name: 'Ghost', url: '', active: false, n: 1 },
  ]);
  // 无方案表：单个上游直出、不计次数、不显示名字列
  const v1 = pure.routesView({ base_url: 'https://one.example', routing: { ready: false, stopped_by_user: true, counts: [{ name: 'X', requests: 1 }] } }, null);
  assert.equal(v1.title, '各方案的上游地址'); assert.equal(v1.named, true); assert.equal(v1.counted, true);
  assert.equal(v1.rows[0].url, 'https://one.example');
  assert.match(v1.state.text, /手动停止/);
  const v1b = pure.routesView({ base_url: 'https://one.example', routing: { ready: false } }, null);
  assert.equal(v1b.state.text, '');
  assert.equal(v1b.title, '上游地址'); assert.equal(v1b.named, false); assert.equal(v1b.counted, false);
  // 地址全是入口：整段隐藏
  const v0 = pure.routesView({ base_url: 'http://127.0.0.1:37349/x', direct_url: 'http://localhost:18788/y' }, null);
  assert.equal(v0.secHidden, true);
  assert.equal(v0.state.text, '', '没路由信息不说入口状态');
  assert.equal(pure.histRowView([1700000000, 'm'.repeat(40), 0, 0, 'brief', 31]).bad, true);
  assert.equal(pure.histRowView([1700000000, 'm', 10, 10, '', 1]).bad, false);
  assert.equal(pure.histRowView([1700000000, null, 10, 10, '', 1]).model, '?');
  assert.equal(pure.histRowView([1700000000, 'm', 10, 10, '', 1]).elapsedTxt, '1.0s');
  assert.equal(pure.retryCfgFmt(null), '重试配置：—');
  assert.equal(pure.retryCfgFmt({ max_attempts: 0, max_retry_seconds: 0, backoff_enabled: false, max_backoff_seconds: 10 }),
    '重试配置：上限 无限 ｜ 时长 无限 ｜ 退避 关 ｜ 封顶 10s');
  assert.equal(pure.hrStatsView({}).text, 'bili: 未运行（无压缩，仅重试代理）');
  assert.equal(pure.hrStatsView({ bili_running: true }).text, 'bili: 在线 :18788（stats 拉取中/失败）');
  assert.equal(pure.hrStatsView({ bili_running: true, bili_stats: { totals: { requests: 5, tokensSaved: 0, cacheHitPct: 90 } } }).text,
    'bili :18788 | 5 请求 | 压缩节省 0 token | 缓存命中 90%');
  assert.equal(pure.hrCfgButton({ bili_mode: 'on', running: true }).text, '压缩模式：开启压缩');
  assert.equal(pure.hrCfgButton({ bili_mode: 'off', running: false }).text, '压缩模式：关闭');
  assert.match(pure.hrCfgButton({ bili_mode: 'on', running: false }).title, /需先启动代理/);
  assert.equal(pure.biliInstallView({ bili_ready: true }), null);
  assert.deepEqual(pure.biliInstallView({ bili_install: { log: ['a'], running: true, err: 'e' } }), { log: 'a\n… 安装进行中（联网下载）\n✗ e' });
});

test('proxy-pure：请求历史增量（倒序插顶 / 上限 200 / 重启清表 / 未运行归零）', () => {
  const mk = (n, from) => Array.from({ length: n }, (_, i) => [1700000000 + from + i, 'm' + (from + i), 1, 1, '', 1]);
  let r = pure.histAdvance([], 0, { req_history: mk(2, 0), req_history_total: 2 });
  assert.equal(r.rows.length, 2); assert.equal(r.rows[0].model, 'm1', '最新在最上');
  assert.equal(r.seen, 2);
  r = pure.histAdvance(r.rows, r.seen, { req_history: mk(3, 0), req_history_total: 3 });
  assert.equal(r.rows.length, 3); assert.equal(r.rows[0].model, 'm2'); assert.equal(r.seen, 3);
  const big = pure.histAdvance([], 0, { req_history: mk(250, 0), req_history_total: 250 });
  assert.equal(big.rows.length, 200, '上限 200');
  assert.equal(big.rows[0].model, 'm249');
  const reset = pure.histAdvance(r.rows, r.seen, { req_history: [], req_history_total: 1 });
  assert.deepEqual(reset, { rows: [], seen: 0 }, 'total 变小 = 代理重启，清表归零');
  assert.equal(pure.histAdvance(r.rows, r.seen, null), null);
  assert.equal(pure.histAdvance(r.rows, r.seen, { req_history: [], req_history_total: 3 }).rows.length, 3, '没有新行不动');
});

test('proxy-pure：用量视图（汇总、柱、刻度、图例、明细表）', () => {
  const j = { keep_days: 180, total: { 'z-model': [2, 100, 50], 'a-model': [1, 30, 20] },
    items: [{ key: 'h1', label: '01', models: { 'z-model': [2, 60, 40] } }, { key: 'h2', label: '02', models: {} }] };
  const v = pure.usageView(j, 'hour');
  assert.equal(v.keep, 180);
  assert.deepEqual(v.totals, [['请求数', '3'], ['输入 tokens', '130'], ['输出 tokens', '70']]);
  assert.equal(v.legend.hasData, true);
  assert.match(v.legend.gradient, /linear-gradient\(90deg,hsl\(220,72%,58%\)/);
  assert.equal(v.title, '当日 Token 用量（输入+输出，按小时）');
  assert.equal(v.hasCols, true);
  assert.equal(v.cols[0].segs.length, 1); assert.equal(v.cols[0].segs[0].h, 100);
  assert.equal(v.cols[0].title, 'h1　请求 2 次　输入 60　输出 40\nz-model：输入 60 / 输出 40');
  assert.equal(v.cols[1].empty, true); assert.equal(v.cols[1].title, '');
  assert.deepEqual(v.xs.map(x => x.label), ['01', ''], 'hour 档每 2 格一个刻度');
  assert.deepEqual(v.table.rows.map(r => r.m), ['a-model', 'z-model'], '模型名稳定排序');
  assert.equal(v.table.rows[0].color, pure.uColor(j.total)[0][1]);
  const v7 = pure.usageView({ items: [], total: {} }, '7d');
  assert.equal(v7.title, 'Token 用量（输入+输出，近 7 日）');
  assert.equal(v7.hasCols, false); assert.equal(v7.legend.hasData, false); assert.equal(v7.table.hasRows, false);
  assert.equal(pure.usageView({ items: [] }, '30d').title, 'Token 用量（输入+输出，近 30 日）');
  // 全零柱：不除零、按空柱画
  const vz = pure.usageView({ keep_days: 1, total: { m: [0, 0, 0] }, items: [{ key: 'k', label: 'L', models: { m: [0, 0, 0] } }] }, '7d');
  assert.equal(vz.cols[0].empty, true); assert.equal(vz.cols[0].segs.length, 0);
  const vz2 = pure.usageView({ keep_days: 1, total: { m: [1, 0, 0] }, items: [{ key: 'k', label: 'L', models: { m: [1, 0, 0] } }] }, '7d');
  assert.equal(vz2.cols[0].empty, true, '有请求但零 token：按空柱画');
  assert.equal(pure.heatColor(0), 'hsl(220,72%,58%)');
  assert.equal(pure.heatColor(1), 'hsl(0,72%,44%)');
});

// ---- 控制器：状态轮询落仓库、保鲜期、弹窗 ----

function mkConn(extra = {}) {
  const store = createStore(Object.assign({ status: 'STOPPED', badgeCls: 'px-badge px-stopped', running: false, busy: false,
    last: null, msg: { text: '', bad: false }, msgKeep: false, msgKeepUntil: 0, stats: null, routes: null,
    hist: [], seenHist: 0, bili: null, biliBusy: false, hrStats: { text: '', color: '' }, hrCfg: { text: '', title: '' },
    retryCfg: { text: '', title: '' }, hrState: null, biliKeep: false, modal: '', retryForm: null, retryBusy: false,
    hrForm: null, hrBusy: false }, extra));
  const conn = { portId: 'proxy:t', meta: { kind: 'proxy' }, wrap: { style: { display: '' } }, _pxStore: store,
    seenHist: 0, _msgKeepUntil: 0, _poller: null, _pfLoaded: true, _pfDirect: 'https://d', _pfTicks: 1, ...extra };
  conn._pxCtl = { toggle: () => {}, setMode: () => {}, installBili: () => {}, openRetry: () => {}, closeModal: () => {},
    saveRetry: () => {}, openHr: () => {}, applyHr: () => {}, setRetryField: () => {}, pickHr: () => {} };
  return conn;
}

test('proxy-panel-ctl：_poll 抓状态落仓库（徽章、统计、历史、bili 统计、配置按钮）与失败一次性提示', async () => {
  const conn = mkConn();
  globalThis.__pxLog.fetches.length = 0;
  let reply = { ok: true, status: 'HEALTHY', running: true, direct_url: 'https://d', retry_cfg: { max_attempts: 3, max_retry_seconds: 0, backoff_enabled: true, max_backoff_seconds: 5 },
    bili_ready: true, bili_mode: 'off', bili_running: true, bili_stats: { totals: { requests: 7, tokensSaved: 100, cacheHitPct: 50 } },
    snapshot: { total_requests: 4, total_success: 4, req_history: [[1700000000, 'm', 1, 2, 'b', 1]], req_history_total: 1 } };
  globalThis.fetch = async (u) => { globalThis.__pxLog.fetches.push(String(u)); return { json: async () => reply }; };
  await ctl.__pxTest._poll(conn);
  let s = conn._pxStore.get();
  assert.equal(s.status, 'HEALTHY'); assert.equal(s.badgeCls, 'px-badge px-healthy'); assert.equal(s.running, true);
  assert.equal(s.stats[0][1], '4'); assert.equal(s.hist.length, 1); assert.equal(s.seenHist, 1);
  assert.match(s.hrStats.text, /7 请求/); assert.equal(s.hrCfg.text, '压缩模式：关闭');
  assert.match(s.retryCfg.text, /上限 3次/);
  // 失败：后端降级一次性提示，不重复刷
  reply = { ok: false, status_err: '坏了' };
  await ctl.__pxTest._poll(conn);
  assert.equal(conn._pxStore.get().msg.text, '状态获取失败: 坏了');
  await ctl.__pxTest._poll(conn);
  assert.equal(conn._pxStore.get().msg.text, '状态获取失败: 坏了', '未恢复前仍显示旧提示（没被清空）');
  // 恢复再失败：重新提示（_pollErrShown 复位）
  reply = { ok: true, status: 'STOPPED', running: false, direct_url: 'https://d', bili_mode: 'off' };
  await ctl.__pxTest._poll(conn);
  assert.equal(conn._pxStore.get().status, 'STOPPED');
  assert.equal(conn._pxStore.get().msg.text, '', '正常状态清掉旧错误');
});

test('proxy-panel-ctl：_poll 迟到的旧一拍（live 为 false）不动仓库、不提示', async () => {
  const conn = mkConn({ status: 'HEALTHY' });
  globalThis.fetch = async () => ({ json: async () => ({ ok: true, status: 'STOPPED', running: false, direct_url: 'https://d' }) });
  await ctl.__pxTest._poll(conn, () => false);
  assert.equal(conn._pxStore.get().status, 'HEALTHY', '过期的一拍不改状态');
  globalThis.fetch = async () => { throw new Error('断了'); };
  await ctl.__pxTest._poll(conn, () => false);
  assert.equal(conn._pxStore.get().msg.text, '', '过期的一拍失败也不提示');
  // 作废的那一拍拿到降级回包同样不提示
  globalThis.fetch = async () => ({ json: async () => ({ ok: false, status_err: '坏了' }) });
  await ctl.__pxTest._poll(conn, () => false);
  assert.equal(conn._pxStore.get().msg.text, '');
  // 仍作数的一拍照常落仓库
  globalThis.fetch = async () => ({ json: async () => ({ ok: true, status: 'RETRY', running: true, direct_url: 'https://d' }) });
  await ctl.__pxTest._poll(conn, () => true);
  assert.equal(conn._pxStore.get().status, 'RETRY');
});

test('proxy-panel-ctl：_landRoutes 内容没变不通知；_poll 按首拉 / 默认上游变化 / 每 20 轮重拉方案表', async () => {
  const conn = mkConn();
  let n = 0;
  conn._pxStore.subscribe(() => { n++; });
  const j = { base_url: 'https://up.example', routing: { ready: true, counts: [] } };
  ctl.__pxTest._landRoutes(conn, j);
  const n1 = n;
  ctl.__pxTest._landRoutes(conn, j);
  assert.equal(n, n1, '路由内容没变：不 set、不通知');
  ctl.__pxTest._landRoutes(conn, { base_url: 'https://other.example', routing: { ready: true, counts: [] } });
  assert.ok(n > n1, '地址变了才通知');
  globalThis.__pxLog.fetches.length = 0;
  const status = { ok: true, status: 'HEALTHY', running: true, direct_url: 'https://d', base_url: 'https://late.example', routing: { ready: true, counts: [] } };
  const profiles = { ok: true, active: 'A', profiles: [{ name: 'A', base_url: 'https://a.example' }] };
  globalThis.fetch = async (u) => { globalThis.__pxLog.fetches.push(String(u)); return { json: async () => (String(u) === '/api/claude/profiles' ? profiles : status) }; };
  conn._pfLoaded = false; conn._pfTicks = 0;
  await ctl.__pxTest._poll(conn, () => true);
  await flush();
  assert.ok(globalThis.__pxLog.fetches.includes('/api/claude/profiles'), '首拉方案表');
  assert.equal(conn._pfLoaded, true);
  assert.equal(conn._pxStore.get().routes.rows[0].url, 'https://late.example', '默认方案用状态接口给的上游（以代理为准）');
  assert.equal(conn._pfTicks, 1);
  globalThis.__pxLog.fetches.length = 0;
  status.direct_url = 'https://d2';
  await ctl.__pxTest._poll(conn, () => true);
  await flush();
  assert.ok(globalThis.__pxLog.fetches.includes('/api/claude/profiles'), 'direct_url 变了重拉');
  globalThis.__pxLog.fetches.length = 0;
  conn._pfTicks = 20;
  await ctl.__pxTest._poll(conn, () => true);
  await flush();
  assert.ok(globalThis.__pxLog.fetches.includes('/api/claude/profiles'), '满 20 轮重拉');
  assert.equal(conn._pfTicks, 1);
  globalThis.__pxLog.fetches.length = 0;
  await ctl.__pxTest._poll(conn, () => true);
  await flush();
  assert.equal(globalThis.__pxLog.fetches.includes('/api/claude/profiles'), false, '中间轮不重拉');
});

test('proxy-panel-ctl：操作反馈 6s 保鲜期压住轮询状态文案；bili 常驻提示让位且清除时不动保鲜期', async () => {
  const conn = mkConn();
  const now = Date.now;
  let fake = 1000000;
  Date.now = () => fake;
  try {
    globalThis.fetch = async () => ({ json: async () => ({ ok: true, status: 'STOPPED', running: false, direct_url: 'https://d',
      bili_mode: 'off', bili_ready: false, bili_last_err: '切换失败原因' }) });
    // 写一条保鲜期内的操作反馈
    ctl.__pxTest._msgKeep(conn, '刚点的结果', false);
    assert.equal(conn._pxStore.get().msgKeep, true);
    await ctl.__pxTest._poll(conn);
    assert.equal(conn._pxStore.get().msg.text, '刚点的结果', '保鲜期内不覆盖');
    assert.equal(conn._pxStore.get().biliKeep, true, 'bili 常驻标志照样记');
    // 过 6s：保鲜期过了，bili 常驻提示上来
    fake += 7000;
    await ctl.__pxTest._poll(conn);
    assert.equal(conn._pxStore.get().msg.text, '切换失败原因');
    assert.equal(conn._pxStore.get().msg.bad, true);
    // bili 恢复：常驻提示清掉
    globalThis.fetch = async () => ({ json: async () => ({ ok: true, status: 'STOPPED', running: false, direct_url: 'https://d',
      bili_mode: 'off', bili_ready: false }) });
    await ctl.__pxTest._poll(conn);
    assert.equal(conn._pxStore.get().msg.text, '');
    assert.equal(conn._pxStore.get().biliKeep, false);
  } finally { Date.now = now; }
});

test('proxy-panel-ctl：重试弹窗预填/保存、压缩弹窗卡禁用态与提交', async () => {
  const conn = mkConn();
  globalThis.__pxLog.fetches.length = 0;
  globalThis.fetch = async (u, o) => { globalThis.__pxLog.fetches.push([String(u), o && o.body ? JSON.parse(o.body) : null]);
    if (String(u) === '/api/proxy/retry' && o && o.method === 'POST') return { json: async () => ({ ok: true, cfg: { max_attempts: 5, max_retry_seconds: 0, backoff_enabled: true, max_backoff_seconds: 10 } }) };
    if (String(u) === '/api/proxy/retry') return { json: async () => ({ ok: true, cfg: { max_attempts: 2, max_retry_seconds: 60, backoff_enabled: false, max_backoff_seconds: 8 } }) };
    if (String(u) === '/api/proxy/compression') return { json: async () => ({ ok: true }) };
    return { json: async () => ({ ok: true, status: 'STOPPED', running: false }) };
  };
  conn._pxStore.set({ hrState: { running: false, bili_ready: false, bili_mode: 'off' } });
  // 没有 retry_cfg：GET 补一次
  ctl.__pxTest._openRetry(conn);
  assert.equal(conn._pxStore.get().modal, 'retry');
  await flush();
  assert.deepEqual(conn._pxStore.get().retryForm, { attempts: 2, seconds: 60, backoff: false, cap: 8 });
  await ctl.__pxTest._saveRetry(conn, { attempts: '5', seconds: '', backoff: true, cap: '' });
  const post = globalThis.__pxLog.fetches.find(f => f[0] === '/api/proxy/retry' && f[1]);
  assert.deepEqual(post[1], { max_attempts: 5, max_retry_seconds: 0, backoff_enabled: true, max_backoff_seconds: 10 });
  assert.equal(conn._pxStore.get().modal, '', '保存成功关闭弹窗');
  assert.equal(conn._pxStore.get().msg.text, '重试策略已保存并热生效');
  assert.match(conn._pxStore.get().retryCfg.text, /上限 5次/);
  // 压缩弹窗：未装 bili 且未运行 → on 卡禁用、off 可选、预选当前
  ctl.__pxTest._openHr(conn);
  const hf = conn._pxStore.get().hrForm;
  assert.equal(hf.mode, 'off'); assert.equal(hf.hasHr, false);
  assert.deepEqual(hf.cards, [{ k: 'on', dis: true }, { k: 'off', dis: false }]);
  await ctl.__pxTest._applyHr(conn, 'off');
  assert.equal(conn._pxStore.get().msg.text, '已关闭压缩');
  assert.equal(conn._pxStore.get().modal, '');
  // 已装且在跑：on 可选
  conn._pxStore.set({ hrState: { running: true, bili_ready: true, bili_mode: 'on' } });
  ctl.__pxTest._openHr(conn);
  assert.deepEqual(conn._pxStore.get().hrForm.cards, [{ k: 'on', dis: false }, { k: 'off', dis: false }]);
  assert.equal(conn._pxStore.get().hrForm.mode, 'on');
});

test('proxy-panel-ctl：重试弹窗打开即可输入；配置回来只补没动过的字段；关掉之后迟到的配置不写', async () => {
  // setRetryField 只在 buildProxyTab 建的那份控制器上：建一个真连接（不挂 React 根）
  for (const k of Object.keys(globalThis.__pxConns)) delete globalThis.__pxConns[k];
  const origMount = ctl.pxApi.mountPane;
  const origFetch = globalThis.fetch;
  ctl.pxApi.mountPane = null;
  const pending = [];            // GET /api/proxy/retry 一趟趟挂起，用例决定何时回
  const cfg = { max_attempts: 3, max_retry_seconds: 60, backoff_enabled: true, max_backoff_seconds: 8 };
  globalThis.fetch = (u, o) => {
    if (String(u) === '/api/proxy/retry' && !o) return new Promise((res) => pending.push(res));
    return Promise.resolve({ json: async () => ({ ok: true, status: 'STOPPED', running: false, direct_url: 'https://d',
      keep_days: 180, total: {}, items: [] }) });
  };
  const back = async (i) => { pending[i]({ json: async () => ({ ok: true, cfg }) }); await flush(); };
  try {
    const conn = ctl.buildProxyTab();
    await flush();
    conn._pxCtl.openRetry();
    assert.equal(conn._pxStore.get().modal, 'retry');
    assert.deepEqual(conn._pxStore.get().retryForm, { attempts: '', seconds: '', backoff: false, cap: '' },
      '配置还没回来：先是空表单（不是 null）');
    conn._pxCtl.setRetryField('attempts', '9');
    assert.equal(conn._pxStore.get().retryForm.attempts, '9', '配置回来之前就能输入');
    // 配置回来：动过的字段留着，没动过的补成真实配置
    await back(0);
    assert.deepEqual(conn._pxStore.get().retryForm, { attempts: '9', seconds: 60, backoff: true, cap: 8 });
    // 一个字段都没动：整体按真实配置来
    conn._pxCtl.closeModal();
    conn._pxCtl.openRetry();
    await back(1);
    assert.deepEqual(conn._pxStore.get().retryForm, { attempts: 3, seconds: 60, backoff: true, cap: 8 });
    // 关掉弹窗之后配置才回来：不写
    conn._pxCtl.closeModal();
    conn._pxCtl.openRetry();
    conn._pxCtl.closeModal();
    const before = conn._pxStore.get().retryForm;
    await back(2);
    assert.equal(conn._pxStore.get().retryForm, before, '弹窗已关：迟到的配置不落仓库');
    // 接口没给配置：表单原样留着，不抛
    conn._pxCtl.openRetry();
    const kept = conn._pxStore.get().retryForm;
    pending[3]({ json: async () => ({ ok: true }) });
    await flush();
    assert.equal(conn._pxStore.get().retryForm, kept);
  } finally {
    const made = Object.values(globalThis.__pxConns)[0];
    if (made) globalThis.__pxLog.disposed.forEach((fn) => fn(made));   // 关 tab：停轮询
    for (const k of Object.keys(globalThis.__pxConns)) delete globalThis.__pxConns[k];
    ctl.pxApi.mountPane = origMount;
    globalThis.fetch = origFetch;
  }
});

test('proxy-panel-ctl：同一份状态连落两拍，派生视图沿用上一拍的引用、仓库不通知；内容变了才换新', () => {
  const conn = mkConn();
  let n = 0;
  conn._pxStore.subscribe(() => { n++; });
  // 每次都重新解析：模拟接口每拍回来的新对象（内容相同、引用不同）
  const mk = () => JSON.parse(JSON.stringify({ ok: true, status: 'HEALTHY', running: true, direct_url: 'https://d',
    retry_cfg: { max_attempts: 3, max_retry_seconds: 0, backoff_enabled: true, max_backoff_seconds: 5 },
    bili_ready: true, bili_mode: 'off', bili_running: true,
    bili_stats: { totals: { requests: 7, tokensSaved: 100, cacheHitPct: 50 } },
    snapshot: { total_requests: 4, total_success: 4, req_history: [[1700000000, 'm', 1, 2, 'b', 1]], req_history_total: 1 } }));
  ctl.__pxTest._landStatus(conn, mk());
  const s1 = conn._pxStore.get();
  const n1 = n;
  ctl.__pxTest._landStatus(conn, mk());
  const s2 = conn._pxStore.get();
  assert.equal(s2, s1, '整拍内容没变：快照还是原来那一份');
  assert.equal(n, n1, '整拍内容没变：不通知');
  for (const k of ['stats', 'bili', 'hrState', 'hrStats', 'hrCfg', 'retryCfg']) assert.equal(s2[k], s1[k], k + ' 沿用上一拍的引用');
  // 统计数字变了：统计卡换新（整份状态里含 snapshot，也跟着换），其余照旧
  const j3 = mk(); j3.snapshot.total_requests = 5;
  ctl.__pxTest._landStatus(conn, j3);
  const s3 = conn._pxStore.get();
  assert.notEqual(s3, s2); assert.equal(n, n1 + 1, '变了才通知一次');
  assert.notEqual(s3.stats, s2.stats); assert.equal(s3.stats[0][1], '5');
  assert.equal(s3.hrState, j3); assert.notEqual(s3.hrState, s2.hrState);
  for (const k of ['bili', 'hrStats', 'hrCfg', 'retryCfg']) assert.equal(s3[k], s2[k], k + ' 没变就沿用');
  // 安装行从无到有、状态整份变：各自换新
  const off = () => { const j = mk(); j.bili_ready = false; j.bili_install = { log: ['npm …'] }; return j; };
  const j4 = off();
  ctl.__pxTest._landStatus(conn, j4);
  const s4 = conn._pxStore.get();
  assert.notEqual(s4.bili, s3.bili); assert.deepEqual(s4.bili, { log: 'npm …' });
  assert.notEqual(s4.hrState, s3.hrState); assert.equal(s4.hrState, j4);
  // 再来一拍与上一拍同内容：又不通知
  const n4 = n;
  ctl.__pxTest._landStatus(conn, off());
  assert.equal(conn._pxStore.get(), s4); assert.equal(n, n4);
});

test('proxy-panel-ctl：toggle / setMode / installBili 调接口、文案与历史游标归零', async () => {
  const conn = mkConn();
  conn._pxStore.set({ status: 'HEALTHY', hist: [{ t: '1' }], seenHist: 9 });
  globalThis.__pxLog.fetches.length = 0;
  globalThis.fetch = async (u, o) => { globalThis.__pxLog.fetches.push(String(u));
    if (String(u) === '/api/proxy/stop') return { json: async () => ({ ok: true, msg: '已停止' }) };
    if (String(u) === '/api/proxy/mode') return { json: async () => ({ ok: true, changed: ['base_url'] }) };
    if (String(u) === '/api/proxy/bili_install') return { json: async () => ({ ok: false, msg: '没网' }) };
    return { json: async () => ({ ok: true, status: 'STOPPED', running: false, direct_url: 'https://d' }) }; };
  await ctl.__pxTest._toggle(conn);
  assert.ok(globalThis.__pxLog.fetches.includes('/api/proxy/stop'));
  assert.equal(conn._pxStore.get().msg.text, '已停止');
  assert.deepEqual(conn._pxStore.get().hist, [], '停止时清历史');
  await ctl.__pxTest._setMode(conn, 'direct');
  assert.equal(conn._pxStore.get().msg.text, '已切换，重启 Claude Code / 开新会话后生效');
  await ctl.__pxTest._installBili(conn);
  assert.equal(conn._pxStore.get().msg.text, '启动失败：没网');
  assert.equal(conn._pxStore.get().biliBusy, false);
});

test('proxy-usage：档位凭据——后发先到时旧档数据不落仓库，最新一趟失败照常提示', async () => {
  const fx = [];
  globalThis.fetch = (u) => new Promise((res, rej) => fx.push({ u: String(u), res, rej }));
  uStoreMod.pxUsageInit();
  assert.match(fx[0].u, /range=hour/);
  fx[0].res({ json: async () => ({ ok: true, keep_days: 1, total: {}, items: [] }) });
  await flush();
  uStoreMod.pxUsageSetRange('7d');
  uStoreMod.pxUsageSetRange('30d');
  assert.match(fx[2].u, /range=30d/);
  fx[2].res({ json: async () => ({ ok: true, keep_days: 30, total: {}, items: [{ key: 'k', label: 'L', models: {} }] }) });
  await flush();
  assert.equal(uStoreMod.uStore.get().view.keep, 30);
  fx[1].res({ json: async () => ({ ok: true, keep_days: 7, total: {}, items: [] }) });
  await flush();
  assert.equal(uStoreMod.uStore.get().view.keep, 30, '7 日那趟迟到不覆盖');
  uStoreMod.pxUsageSetRange('7d');
  fx[3].rej(new Error('断了'));
  await flush();
  assert.match(uStoreMod.uStore.get().error, /加载失败: Error: 断了/);
  assert.equal(uStoreMod.uStore.get().range, '7d');
});

// ---- 组件 SSR 与事件接线 ----

function loadComp(rel, extra = {}) {
  const mk = 'data:text/javascript,' + encodeURIComponent(
    'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
    + 'export const jsxs = jsx;\nexport const Fragment = "Fragment";');
  const reactStub = 'data:text/javascript,' + encodeURIComponent(
    'export function useRef(v) { return { current: v }; }\n'
    + 'export function useState(v) { return [v, () => {}]; }\n'
    + 'export function useSyncExternalStore(sub, get, gs) { return (get || get)(); }\n'
    + 'export function useEffect() {}\nexport function useLayoutEffect() {}');
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { return { el, renders: [], render(n) { this.renders.push(n); }, unmount() {} }; }');
  const domMod = 'data:text/javascript,' + encodeURIComponent(
    'export function flushSync(fn) { globalThis.__pxLog.mounted++; return fn(); }\n'
    + 'export function createPortal(n, el) { globalThis.__pxLog.portalEl = el; return n; }');
  let src = read(rel)
    .split('"react/jsx-runtime"').join(JSON.stringify(mk))
    .split('"react-dom/client"').join(JSON.stringify(rootMod))
    .split('"react-dom"').join(JSON.stringify(domMod))
    .split('"react"').join(JSON.stringify(reactStub));
  for (const [a, b] of Object.entries(extra)) src = src.split(a).join(b);
  return loadSource(src + '\n// ' + Math.random(), rel);
}
function expand(node) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map(expand);
  if (node.type === 'Fragment' || (typeof node.type === 'symbol' && String(node.type).includes('Fragment'))) return expand(node.props.children);
  if (typeof node.type === 'function') return expand(node.type(node.props));
  if (node.props && node.props.children !== undefined) {
    return { ...node, props: { ...node.props, children: expand(node.props.children) } };
  }
  return node;
}
function FragmentSym() { return null; }
function walk(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out;
  if (Array.isArray(node)) { node.forEach((n) => walk(n, pred, out)); return out; }
  if (node.type && node.props) { if (pred(node)) out.push(node); walk(node.props.children, pred, out); }
  return out;
}

test('ProxyPane · SSR 结构：工具栏顺序、统计卡、上游地址、历史、安装行、用量与弹窗', () => {
  const st = { status: 'HEALTHY', badgeCls: 'px-badge px-healthy', running: true, busy: false, last: {},
    msg: { text: '提示', bad: true }, msgKeep: false, msgKeepUntil: 0,
    stats: [['总请求', '1'], ['成功率', '100.0%']],
    routes: { state: { text: '入口可用', title: 't' }, secHidden: false, title: '上游地址', named: false, counted: false,
      rows: [{ name: '', url: 'https://up.example', active: false, n: null }], note: '终端里的 claude、机器人、没选过模型的会话都走它。' },
    hist: [{ t: '10:00:00', model: 'm', brief: 'b', inTxt: 'in 1', outTxt: 'out 2', elapsedTxt: '1.0s', bad: true }],
    seenHist: 1, bili: { log: 'l1' }, biliBusy: false, hrStats: { text: 'bili: 未运行', color: 'var(--muted)' },
    hrCfg: { text: '压缩模式：—', title: '' }, retryCfg: { text: '重试配置：—', title: '' }, hrState: null, biliKeep: false,
    modal: '', retryForm: null, retryBusy: false, hrForm: null, hrBusy: false };
  const conn = { _pxStore: makeStore(st), _pxCtl: {} };
  const html = render(createElement(ProxyPane, { conn }));
  const order = ['data-px-status-badge', 'data-px-toggle', 'data-px-mode="proxy"', 'data-px-mode="direct"', 'data-px-msg', 'data-px-stats',
    'data-px-routes-sec', 'data-px-hist', 'data-px-hr-cfg', 'data-px-hr-stats', 'id="px-bili-inst"', 'data-px-retry-cfg',
    'data-px-u-keep', 'data-px-u-range="hour"', 'data-px-u-range="7d"', 'data-px-u-range="30d"', 'data-px-u-total', 'data-px-u-chart', 'data-px-u-x', 'data-px-u-legend', 'data-px-u-table'];
  let last = -1;
  for (const k of order) { const i = html.indexOf(k); assert.ok(i > last, '顺序断了：' + k); last = i; }
  assert.ok(html.includes('color:var(--danger,#ff5468)'));
  assert.ok(html.includes('>■ 停止代理<'));
  assert.ok(html.includes('px-hrow px-hrow-bad'));
  assert.ok(html.includes('https://up.example'));
  assert.ok(html.includes('id="px-bili-inst-log"'));
  // 未运行占位 + 空历史文案（histSnap 为 -1 = 后端没在跑）。历史那一句只认历史区（data-px-hist
  // 之后）：统计占位本身就带「代理未运行」四个字，整页找这四个字是恒真的
  const html0 = render(createElement(ProxyPane, { conn: { _pxStore: makeStore({ ...st, status: 'STOPPED', running: false, stats: null, hist: [], histSnap: -1, routes: null, bili: null, modal: '' }), _pxCtl: {} } }));
  assert.ok(html0.includes('代理未运行，无统计数据'));
  const histAt = html0.indexOf('data-px-hist');
  assert.ok(histAt > 0 && html0.slice(histAt).includes('>代理未运行<'), '未运行空历史显示「代理未运行」');
  const htmlRun = render(createElement(ProxyPane, { conn: { _pxStore: makeStore({ ...st, status: 'HEALTHY', running: true, stats: [], hist: [], histSnap: 1 }), _pxCtl: {} } }));
  assert.ok(htmlRun.includes('暂无请求'), '运行中空历史显示「暂无请求」');
  const htmlInit = render(createElement(ProxyPane, { conn: { _pxStore: makeStore({ ...st, status: 'STOPPED', running: false, stats: null, hist: [], histSnap: 0 }), _pxCtl: {} } }));
  assert.ok(htmlInit.includes('代理启动后这里显示每个请求的模型/tokens/耗时（429 重试过的标红）'), '初始引导语');
  assert.ok(html0.includes('>▶ 启动代理<'));
  assert.ok(html0.includes('data-px-routes-sec="true" hidden='), '无路由时整段隐藏');
  // 弹窗内容（不 portal，直接渲染组件看结构）
  const retryHtml = render(createElement(RetryModal, { form: { attempts: 1, seconds: 0, backoff: true, cap: 10 }, busy: false, ctl: {} }));
  assert.ok(retryHtml.includes('pxRetryModal') && retryHtml.includes('data-rt-attempts') && retryHtml.includes('data-rt-save'));
  const hrHtml = render(createElement(HrModal, { form: { mode: 'off', hasHr: false, cards: [{ k: 'on', dis: true }, { k: 'off', dis: false }] }, busy: false, ctl: {} }));
  assert.ok(hrHtml.includes('pxHrModal') && hrHtml.includes('px-dis') && hrHtml.includes('未检测到 billion-context'));
});

test('ProxyPane · 事件接线：启停/模式/压缩/重试/安装/用量档位/弹窗按钮与字段', async () => {
  const mod = await loadComp('net/proxy-panel.js', {
    '"./proxy-panel-ctl.js"': JSON.stringify('data:text/javascript,' + encodeURIComponent(
      'export const pxApi = {}; export function buildProxyTab() {}')),
    '"./proxy-usage.js"': JSON.stringify('data:text/javascript,' + encodeURIComponent(
      'export const uStore = { get: () => ({ range: "hour", view: null, error: "" }), subscribe: () => () => {} };'
      + 'export function pxUsageSetRange(r) { globalThis.__pxLog.range = r; }')),
  });
  const calls = [];
  const ctl = new Proxy({}, { get: (_t, k) => (...a) => calls.push([String(k), ...a]) });
  const st = { status: 'STOPPED', badgeCls: 'px-badge px-stopped', running: false, busy: false, last: {},
    msg: { text: '', bad: false }, stats: null, routes: null, hist: [], seenHist: 0, bili: { log: '' }, hrStats: { text: '', color: '' },
    hrCfg: { text: 'x', title: '' }, retryCfg: { text: 'y', title: '' }, modal: 'retry', retryForm: { attempts: 1, seconds: 2, backoff: true, cap: 3 },
    retryBusy: false, hrForm: { mode: 'on', hasHr: true, cards: [{ k: 'on', dis: false }, { k: 'off', dis: false }] }, hrBusy: false };
  let tree = expand(expand(mod.ProxyPane({ conn: { _pxStore: makeStore(st), _pxCtl: ctl } })));
  walk(tree, (n) => n.props['data-px-toggle'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['toggle']);
  walk(tree, (n) => n.props['data-px-mode'] === 'direct')[0].props.onClick();
  assert.deepEqual(calls.pop(), ['setMode', 'direct']);
  walk(tree, (n) => n.props['data-px-hr-cfg'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['openHr']);
  walk(tree, (n) => n.props['data-px-retry-cfg'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['openRetry']);
  walk(tree, (n) => n.type === 'button' && n.props.id === undefined && n.props.title && String(n.props.title).startsWith('npm install -g'))[0].props.onClick();
  assert.deepEqual(calls.pop(), ['installBili']);
  // 重试弹窗字段与按钮
  walk(tree, (n) => n.props['data-rt-attempts'] === true)[0].props.onChange({ target: { value: '9' } });
  assert.deepEqual(calls.pop(), ['setRetryField', 'attempts', '9']);
  walk(tree, (n) => n.props['data-rt-backoff'] === true)[0].props.onChange({ target: { checked: false } });
  assert.deepEqual(calls.pop(), ['setRetryField', 'backoff', false]);
  walk(tree, (n) => n.props['data-rt-save'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['saveRetry', st.retryForm]);
  walk(tree, (n) => n.props['data-rt-cancel'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['closeModal']);
  // 压缩弹窗 radio 切换与按钮（单独展开一棵树：modal 换成 hr）
  const treeH = expand(expand(mod.ProxyPane({ conn: { _pxStore: makeStore({ ...st, modal: 'hr' }), _pxCtl: ctl } })));
  walk(treeH, (n) => n.type === 'input' && n.props.name === 'pxhrmode' && n.props.value === 'off')[0].props.onChange();
  assert.deepEqual(calls.pop(), ['pickHr', 'off']);
  walk(treeH, (n) => n.props['data-hr-apply'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['applyHr', 'on']);
  walk(treeH, (n) => n.props['data-hr-cancel'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['closeModal']);
  walk(treeH, (n) => n.props['data-hr-x'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['closeModal']);
  assert.equal(globalThis.__pxLog.portalEl, globalThis.document.body, '弹窗经 createPortal 挂 body');
  // 用量档位
  globalThis.__pxLog.range = null;
  walk(tree, (n) => n.props['data-px-u-range'] === '7d')[0].props.onClick();
  assert.equal(globalThis.__pxLog.range, '7d');
});

test('ConnectWizard · SSE：按快照画表单、免密钥模板只隐藏密钥相关节点、事件交回控制器', async () => {
  const mod = await loadComp('sys/api-connect.js', { '"./api-connect-ctl.js"': JSON.stringify('data:text/javascript,' + encodeURIComponent(
    'export const aiwApi = {}; export async function fetchProviders() {} export function nudgeIfNotConnected() {}'
    + ' export async function mountConnectWizard() {} export const optionText = (p) => p.name + (p.recommend ? "（推荐）" : "") + (p.current ? " · 当前" : "");'
    + ' export const nowText = () => "还没连接"; export const noteText = (p) => [p.note, "主力模型 " + p.flagship + "，小任务用 " + p.fast].filter(Boolean).join("。");')) });
  const calls = [];
  const ctl = new Proxy({ store: null }, { get: (_t, k) => (k === 'store' ? undefined : (...a) => calls.push([String(k), ...a])) });
  const list = [{ id: 'a', name: 'A家', recommend: true, flagship: 'f0', fast: 'a0', key_url: 'https://k' },
    { id: 'b', name: 'B家', no_key: true, flagship: 'f1', fast: 'a1', note: '免密钥' }];
  const st = { list, configured: false, pickId: 'a', key: '', showKey: false, busy: false, state: { msg: '', bad: false }, skipShown: false };
  // 用组件树桩展开（jsx 桩：拿到元素树直接查 props）
  const raw0 = mod.ConnectWizard({ store: makeStore(st), ctl });
  assert.equal(raw0.type, 'Fragment', '组件根是 Fragment：没有可被整体隐藏的根容器');
  const tree0 = expand(raw0);
  const t0 = (id) => walk(tree0, (n) => n.props.id === id)[0];
  assert.ok(t0('aiwProvider') && walk(tree0, (n) => n.type === 'option').some(n => [].concat(n.props.children).join('') === 'A家（推荐）'));
  assert.equal(t0('aiwKeyLbl').props.style.display, '', '要密钥模板：标签可见');
  assert.equal(t0('aiwKey').props.type, 'password'); assert.equal(t0('aiwKey').props.autoComplete, 'off');
  assert.equal(t0('aiwKeyLink').props.href, 'https://k');
  assert.equal(t0('aiwSkipLink').props.type, 'button');
  assert.ok(t0('aiwGo'));
  assert.equal(walk(tree0, n => n.type === 'a' && n.props.href === '#').length, 0, '没有 <a href="#">');
  // 免密钥模板：隐藏密钥 label/输入行/去获取，宿主（组件根）不隐藏
  const treeB = expand(mod.ConnectWizard({ store: makeStore({ ...st, pickId: 'b' }), ctl }));
  const tb = (id) => walk(treeB, (n) => n.props.id === id)[0];
  for (const id of ['aiwKeyLbl', 'aiwKeyWrap', 'aiwKeyRow', 'aiwKey', 'aiwEye']) {
    assert.equal(tb(id).props.style.display, 'none', '免密钥隐藏 ' + id);
  }
  assert.equal(tb('aiwNote').props.children, '免密钥。主力模型 f1，小任务用 a1');
  assert.equal(tb('aiwNow').props.children, '还没连接');
  // 事件：切换 / 输入 / Enter / 眼睛 / 连接 / 跳过验证
  let tree = tree0;
  walk(tree, (n) => n.props.id === 'aiwProvider')[0].props.onChange({ target: { value: 'b' } });
  assert.deepEqual(calls.pop(), ['pick', 'b']);
  walk(tree, (n) => n.props.id === 'aiwKey')[0].props.onChange({ target: { value: 'sk-1' } });
  assert.deepEqual(calls.pop(), ['setKey', 'sk-1']);
  let prevented = 0;
  walk(tree, (n) => n.props.id === 'aiwKey')[0].props.onKeyDown({ key: 'Enter', preventDefault() { prevented++; } });
  assert.deepEqual(calls.pop(), ['connect', true]); assert.equal(prevented, 1);
  walk(tree, (n) => n.props.id === 'aiwKey')[0].props.onKeyDown({ key: 'a', preventDefault() { prevented++; } });
  assert.equal(calls.length, 0, '普通字符不提交');
  walk(tree, (n) => n.props.id === 'aiwEye')[0].props.onClick();
  assert.deepEqual(calls.pop(), ['toggleEye']);
  walk(tree, (n) => n.props.id === 'aiwGo')[0].props.onClick();
  assert.deepEqual(calls.pop(), ['connect', true]);
  walk(tree, (n) => n.props.id === 'aiwSkipLink')[0].props.onClick({ preventDefault() {} });
  assert.deepEqual(calls.pop(), ['connect', false]);
  // 状态行颜色：失败红
  const treeBad = expand(mod.ConnectWizard({ store: makeStore({ ...st, state: { msg: '密钥不对', bad: true } }), ctl }));
  assert.equal(walk(treeBad, (n) => n.props.id === 'aiwState')[0].props.style.color, 'var(--neon-red)');
  assert.equal(walk(treeBad, (n) => n.props.id === 'aiwState')[0].props.children, '密钥不对');
});

test('ProfileModels · SSR 与事件接线：BASE_URL/API Key、行结构、data-orig、视觉/默认、加行/删行/改值/保存', async () => {
  const mod = await loadComp('sys/profile-models-panel.js', { '"./profile-models.js"': JSON.stringify('data:text/javascript,' + encodeURIComponent('')) });
  const calls = [];
  const store = makeStore({ seq: 1, rows: [{ id: 'a', ctx: '1M', orig: '1000000', dflt: true, vision: true }, { id: '', ctx: '', orig: '', dflt: false, vision: false }],
    focus: null, saving: false, base: 'https://a.example.com', key: 'sk-a', showKey: false, probe: { busy: false, list: ['a', 'b'], msg: '' } });
  const ctl = new Proxy({ store }, { get: (t, k) => (k === 'store' ? t.store : (...a) => calls.push([String(k), ...a])) });
  let tree = expand(mod.ProfileModels({ ctl }));
  assert.equal(walk(tree, n => n.props['data-pm-host'] === true).length, 1);
  assert.equal(walk(tree, n => n.props['data-pm-rows'] === true).length, 1);
  const rows = walk(tree, n => n.props['data-pm-i'] !== undefined);
  assert.deepEqual(rows.map(r => r.props['data-pm-i']), [0, 1]);
  const ids = walk(tree, n => n.props['data-pm-id'] === true);
  assert.equal(ids[0].props.value, 'a');
  const ctxs = walk(tree, n => n.props['data-pm-ctx'] === true);
  assert.equal(ctxs[0].props.value, '1M'); assert.equal(ctxs[0].props['data-orig'], '1000000');
  assert.equal(ctxs[1].props['data-orig'], '');
  const radios = walk(tree, n => n.props['data-pm-dflt'] === true);
  assert.equal(radios[0].props.checked, true); assert.equal(radios[1].props.checked, false);
  assert.equal(radios[0].props.name, 'pm-dflt-1');
  assert.equal(walk(tree, n => n.props['data-pm-del'] === true).length, 2);
  assert.equal(walk(tree, n => n.props['data-pm-add'] === true).length, 1);
  assert.equal(walk(tree, n => n.props['data-pm-save'] === true).length, 1);
  walk(tree, (n) => n.props['data-pm-add'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['add']);
  walk(tree, (n) => n.props['data-pm-save'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['save']);
  walk(tree, (n) => n.props['data-pm-id'] === true)[0].props.onChange({ target: { value: 'x' } });
  assert.deepEqual(calls.pop(), ['edit', 0, 'id', 'x']);
  walk(tree, (n) => n.props['data-pm-ctx'] === true)[1].props.onChange({ target: { value: '256K' } });
  assert.deepEqual(calls.pop(), ['edit', 1, 'ctx', '256K']);
  walk(tree, (n) => n.type === 'input' && n.props['data-pm-dflt'] === true)[0].props.onChange();
  assert.deepEqual(calls.pop(), ['setDflt', 0]);
  walk(tree, (n) => n.props['data-pm-del'] === true)[1].props.onClick();
  assert.deepEqual(calls.pop(), ['del', 1]);
  // 网关与密钥：默认密码型（隐藏），眼睛切换显示/隐藏，获取模型按钮，探测结果列表进 datalist
  const bases = walk(tree, n => n.props['data-pm-base'] === true);
  assert.equal(bases.length, 1); assert.equal(bases[0].props.value, 'https://a.example.com');
  bases[0].props.onChange({ target: { value: 'https://b.example.com' } });
  assert.deepEqual(calls.pop(), ['setBase', 'https://b.example.com']);
  const keys = walk(tree, n => n.props['data-pm-key'] === true);
  assert.equal(keys[0].props.type, 'password', 'API Key 默认隐藏');
  assert.equal(keys[0].props.value, 'sk-a');
  keys[0].props.onChange({ target: { value: 'sk-b' } });
  assert.deepEqual(calls.pop(), ['setKey', 'sk-b']);
  assert.equal(walk(tree, n => n.props['data-pm-eye'] === true).length, 1);
  walk(tree, n => n.props['data-pm-eye'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['toggleEye']);
  walk(tree, n => n.props['data-pm-probe'] === true)[0].props.onClick();
  assert.deepEqual(calls.pop(), ['probe']);
  assert.equal(walk(tree, n => n.type === 'datalist')[0].props.id, 'pm-models-1');
  assert.deepEqual(walk(tree, n => n.type === 'option').map(o => o.props.value), ['a', 'b']);
  assert.equal(walk(tree, n => n.props['data-pm-id'] === true)[0].props.list, 'pm-models-1', '模型名框挂 datalist 下拉');
  // 视觉列：勾选状态与改值
  const vis = walk(tree, n => n.props['data-pm-vis'] === true);
  assert.equal(vis[0].props.checked, true); assert.equal(vis[1].props.checked, false);
  vis[1].props.onChange({ target: { checked: true } });
  assert.deepEqual(calls.pop(), ['setVis', 1, true]);
  // 显示密钥时输入框变明文
  const treeShow = expand(mod.ProfileModels({ ctl: { store: makeStore({ ...store.get(), showKey: true }) } }));
  assert.equal(walk(treeShow, n => n.props['data-pm-key'] === true)[0].props.type, 'text');
});

// ---- 装配：buildProxyTab / mountConnectWizard / mountProfileModels ----

test('buildProxyTab：建 tab 与 wrap、登记 connections、挂 React 根（flushSync）、poller 3s 可见性门控、关 tab 停轮询并卸载', async () => {
  for (const k of Object.keys(globalThis.__pxConns)) delete globalThis.__pxConns[k];
  globalThis.__pxLog.disposedLen0 = globalThis.__pxLog.disposed.length; globalThis.__pxLog.switched.length = 0; globalThis.__pxLog.polls.length = 0;
  globalThis.__pxLog.fetches.length = 0; globalThis.__pxLog.refreshed = 0; globalThis.__pxLog.mounted = 0;
  globalThis.fetch = async (u) => { globalThis.__pxLog.fetches.push(String(u));
    return { json: async () => ({ ok: true, status: 'STOPPED', running: false, direct_url: 'https://d', keep_days: 180, total: {}, items: [] }) }; };
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { const r = { el, renders: [], unmounted: 0, render(n) { this.renders.push(n); }, unmount() { this.unmounted++; } };'
    + ' (globalThis.__pxRoots = globalThis.__pxRoots || []).push(r); return r; }');
  const src = read('net/proxy-panel.js').split('"react-dom/client"').join(JSON.stringify(rootMod))
    .split('"react-dom"').join(JSON.stringify('data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { return fn(); } export function createPortal(n, el) { return n; }')));
  const mod = await loadSource(src, 'net/proxy-panel.js');
  const conn = mod.buildProxyTab();
  assert.ok(conn.portId.startsWith('proxy:'));
  assert.deepEqual(conn.meta, { kind: 'proxy', label: 'Claude Proxy' });
  assert.ok(globalThis.__pxConns[conn.portId] === conn);
  assert.ok(globalThis.__pxTerm.children.includes(conn.wrap));
  assert.ok(globalThis.__pxTabs.children.includes(conn.tab));
  assert.ok(globalThis.__pxRoots[0].renders.length === 1 && globalThis.__pxRoots[0].renders[0].type === mod.ProxyPane, '挂了 React 根');
  assert.equal(globalThis.__pxRoots[0].el, conn.wrap);
  assert.equal(globalThis.__pxLog.switched.at(-1), conn.portId);
  assert.equal(globalThis.__pxLog.refreshed, 1);
  const p = globalThis.__pxLog.polls.at(-1);
  assert.equal(p.opts.ms, 3000);
  assert.equal(p.opts.immediate, false, '首拍由切到 tab 后的 poke 发出');
  assert.equal(p.pokes, 1, 'switchTab 回调 onResumePoll 补首拍');
  conn.wrap.style.display = 'none';
  assert.equal(p.opts.visible(), false, '隐藏即停发');
  assert.ok(globalThis.__pxLog.fetches.includes('/api/proxy/status'), '建面板即拉一次状态');
  await flush(); await flush();
  assert.ok(globalThis.__pxLog.fetches.some(u => u.startsWith('/api/usage/summary?range=')), '挂载即拉用量');
  // 单例：再开只切回
  mod.buildProxyTab();
  assert.equal(Object.keys(globalThis.__pxConns).length, 1);
  assert.equal(globalThis.__pxLog.switched.at(-1), conn.portId);
  // 关 tab：停轮询、卸载根
  assert.ok(globalThis.__pxLog.disposedLen0 >= 1, '关 tab 钩子已登记');
  globalThis.__pxLog.disposed.forEach(fn => fn(conn));
  assert.equal(p.stops, 1);
  assert.equal(globalThis.__pxRoots[0].unmounted, 1);
  // onResumePoll：切回补一拍 / 重启已停的轮询
  conn._poller = null;
  conn.onResumePoll();
  const p2 = globalThis.__pxLog.polls.at(-1);
  assert.equal(globalThis.__pxLog.polls.length, 2, 'poller 不在时重建');
  conn.onResumePoll();
  assert.equal(p2.pokes, 2, '在跑的 poller 再切回只补一拍不重建');
});

test('mountConnectWizard：读表失败/空表写 host；成功挂 React 根（flushSync）；提交走接口并回调 onDone', async () => {
  // 真 ctl（fetch 假）+ 组件桩：createRoot/flushSync 换成记录器
  const mk = 'data:text/javascript,' + encodeURIComponent(
    'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\nexport const jsxs = jsx;\nexport const Fragment = "Fragment";');
  const reactStub = 'data:text/javascript,' + encodeURIComponent('export function useSyncExternalStore(sub, get) { return get(); } export function useEffect() {} export function useRef(v) { return { current: v }; }');
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { const r = { el, renders: [], unmounted: 0, render(n) { this.renders.push(n); }, unmount() { this.unmounted++; } }; (globalThis.__pxRoots = globalThis.__pxRoots || []).push(r); return r; }');
  const domMod = 'data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { globalThis.__pxLog.mounted++; return fn(); }');
  const src = read('sys/api-connect.js')
    .split('"react/jsx-runtime"').join(JSON.stringify(mk))
    .split('"react-dom/client"').join(JSON.stringify(rootMod))
    .split('"react-dom"').join(JSON.stringify(domMod))
    .split('"react"').join(JSON.stringify(reactStub));
  globalThis.__pxRoots = [];
  globalThis.__pxLog.mounted = 0;
  const mod = await loadSource(src + '\n// ' + Math.random(), 'sys/api-connect.js');
  const host = { innerHTML: '', __aiwRoot: null, isConnected: true };
  let table = { ok: true, providers: [] };
  let connectResp = { json: async () => ({ ok: true, name: 'A', verified: true }) };
  globalThis.fetch = async (u, o) => (String(u).endsWith('/providers') ? { json: async () => table } : connectResp);
  await mod.mountConnectWizard(host, {});
  assert.ok(host.innerHTML.includes('没有可选的服务商'));
  table = { ok: true, providers: [{ id: 'a', name: 'A', flagship: 'f', fast: 'q' }], default: 'a', configured: false };
  const done = [];
  await mod.mountConnectWizard(host, { onDone: (h) => done.push(h) });
  assert.equal(host.innerHTML, '', '清空 host 后交给 React');
  assert.equal(globalThis.__pxRoots.length, 1);
  assert.equal(globalThis.__pxRoots[0].el, host);
  assert.equal(globalThis.__pxRoots[0].renders.length, 1);
  assert.equal(globalThis.__pxLog.mounted, 1, '经 flushSync 同步挂');
  assert.ok(!host.style || host.style.display === undefined || host.style.display === '', '宿主（整张向导卡）自身样式没被改');
  assert.equal(/host\.style|host\.classList/.test(read('sys/api-connect-ctl.js')), false, '控制器不碰宿主的样式与类名');
  // 宿主脱离文档（设置页重渲 / 切分区）→ 观察器卸载根
  const mo = globalThis.__pxMO;
  assert.ok(mo && mo.target === document.body && mo.opts && mo.opts.subtree === true && mo.opts.childList === true, '挂了脱离文档的观察器');
  host.isConnected = false;
  mo.cb();
  assert.equal(globalThis.__pxRoots[0].unmounted, 1, '宿主脱离文档即卸载根');
  assert.equal(mo.disconnected, true, '卸载后自断观察器');
  const hostB = { innerHTML: '', __aiwRoot: null, isConnected: true };
  globalThis.__pxRoots.length = 0;
  await mod.mountConnectWizard(hostB, { onDone: (h) => done.push(h) });
  // 提交：空密钥拦；填了密钥走接口，成功回调 onDone(host) 并清密钥框
  const ctlInst = globalThis.__pxRoots[0].renders[0].props.ctl;
  await ctlInst.connect(true);
  assert.equal(ctlInst.store.get().state.msg, '请先粘贴密钥');
  ctlInst.setKey('  sk-1 ');
  await ctlInst.connect(true);
  assert.equal(ctlInst.store.get().state.msg, '已连接到「A」——模型已配好，新开的会话就能用');
  assert.equal(ctlInst.store.get().key, '');
  assert.equal(done[0], hostB);
  // 失败且 why=unreachable 才给「跳过验证」
  connectResp = { json: async () => ({ ok: false, why: 'unreachable', err: '连不上' }) };
  ctlInst.setKey('sk-1');
  await ctlInst.connect(true);
  assert.equal(ctlInst.store.get().skipShown, true);
  assert.equal(ctlInst.store.get().state.bad, true);
  // 切到免密钥模板：连接不带密钥
  table = { ok: true, providers: [{ id: 'b', name: 'B', no_key: true, flagship: 'f', fast: 'q' }], default: 'b', configured: false };
  const host2 = { innerHTML: '', __aiwRoot: null };
  await mod.mountConnectWizard(host2, {});
  const c2 = globalThis.__pxRoots[1].renders[0].props.ctl;
  let sent = null;
  globalThis.fetch = async (u, o) => { if (o && o.method === 'POST') sent = JSON.parse(o.body); return { json: async () => ({ ok: true, name: 'B', verified: false }) }; };
  await c2.connect(true);
  assert.deepEqual(sent, { id: 'b', key: '', verify: true });
  // 读表失败：写进 host
  globalThis.fetch = async () => ({ json: async () => ({ ok: false, err: '坏了' }) });
  const host3 = { innerHTML: '' };
  await mod.mountConnectWizard(host3, {});
  assert.ok(host3.innerHTML.includes('服务商列表读取失败：坏了'));
});

test('mountProfileModels：同一 host 重挂先卸载旧根再挂新根；保存成功清 host 并通知 onSaved；删默认行默认落到下一行', async () => {
  // 根路径：图标签在 core/icons.js（它不受 stubWeb 管），照真实模块加载
  const iconsUrl = JSON.stringify('data:text/javascript;base64,' + Buffer.from(read('core/icons.js'), 'utf8').toString('base64'));
  const src = read('sys/profile-models.js');
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { const r = { el, renders: [], unmounted: 0, render(n) { this.renders.push(n); }, unmount() { this.unmounted++; } };'
    + ' (globalThis.__pmRoots = globalThis.__pmRoots || []).push(r); return r; }');
  globalThis.__pmRoots = [];
  globalThis.__pxLog.banners.length = 0;
  globalThis.fetch = async (u, o) => ({ json: async () => ({ ok: true }) });
  const panelSrc = read('sys/profile-models-panel.js')
    .split('"react-dom/client"').join(JSON.stringify(rootMod))
    .split('"react-dom"').join(JSON.stringify('data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { return fn(); }')))
    .split('"../core/icons.js"').join(iconsUrl);
  assert.ok(src.includes("'./profile-models-panel.js'"), '导入路径');
  const mod = await loadSource(
    src.replace("'./profile-models-panel.js'", JSON.stringify('data:text/javascript,' + encodeURIComponent(panelSrc)))
       + '\n// ' + Math.random(), 'sys/profile-models.js');
  const host = { innerHTML: '', __pmRoot: null, isConnected: true };
  const p = { name: 'A', models: [{ id: 'a1', ctx: 1000000, default: true }, { id: 'a2', ctx: 256000 }] };
  let dirty = 0, saved = 0;
  mod.mountProfileModels(host, p, () => { saved++; }, () => { dirty++; });
  assert.equal(globalThis.__pmRoots.length, 1);
  assert.equal(globalThis.__pmRoots[0].renders[0].type.name, 'ProfileModels');
  assert.ok(globalThis.__pxMO && globalThis.__pxMO.target === host, '模型表根盯着宿主 hidden 属性（收起即卸载）');
  // 收起：盒还连着页面但 hidden=true + 清空 innerHTML → 观察器卸载根并自断
  host.hidden = true; host.innerHTML = '';
  globalThis.__pxMO.cb();
  assert.equal(globalThis.__pmRoots[0].unmounted, 1, '收起即卸载根');
  assert.equal(host.__pmRoot, null);
  assert.equal(globalThis.__pxMO.disconnected, true);
  const ctl = globalThis.__pmRoots[0].renders[0].props.ctl;
  // 仓库初始行：显示归过档、orig 记原值
  assert.deepEqual(ctl.store.get().rows, [{ id: 'a1', ctx: '1M', orig: '1000000', dflt: true, vision: false },
                                          { id: 'a2', ctx: '256K', orig: '256000', dflt: false, vision: false }]);
  // 删默认行（第 0 行）：默认落到下一行（原第 1 行，删后成第 0 行）
  ctl.del(0);
  assert.deepEqual(ctl.store.get().rows, [{ id: 'a2', ctx: '256K', orig: '256000', dflt: true, vision: false }]);
  assert.equal(dirty, 1);
  // 只剩一行再删：清空不删行，鼠标放回模型名框
  ctl.del(0);
  assert.deepEqual(ctl.store.get().rows, [{ id: '', ctx: '', orig: '', dflt: true, vision: false }]);
  assert.equal(ctl.store.get().focus.idx, 0);
  // 加行并聚焦
  ctl.add();
  assert.equal(ctl.store.get().rows.length, 2);
  assert.equal(ctl.store.get().focus.idx, 1);
  assert.equal(ctl.store.get().focus.n, 2);
  // 改值通知 dirty
  ctl.edit(0, 'id', 'b1'); ctl.edit(0, 'ctx', '1M'); ctl.edit(1, 'id', 'c1');
  assert.equal(dirty, 6);
  // 同一 host 重挂：host 已重新展开（hidden=false），挂新根
  host.hidden = false;
  mod.mountProfileModels(host, p, () => { saved++; }, () => { dirty++; });
  assert.equal(globalThis.__pmRoots.length, 2);
  assert.equal(host.__pmRoot, globalThis.__pmRoots[1]);
  // 保存：body 对、成功清 host、卸载根并通知 onSaved
  const ctl2 = host.__pmRoot.renders[0].props.ctl;
  await ctl2.save();
  assert.equal(saved, 1);
  assert.equal(host.innerHTML, '');
  assert.equal(globalThis.__pmRoots[1].unmounted, 1, '保存成功卸载当前根');
  assert.match(globalThis.__pxLog.banners.at(-1), /模型表已保存/);
  // 保存出错：banner + 聚焦出错行 + 通知 onSaved 不调
  const h2 = { innerHTML: '', __pmRoot: null };
  let s2 = 0;
  mod.mountProfileModels(h2, { name: 'A', models: [] }, () => { s2++; }, () => {});
  const c2 = h2.__pmRoot.renders[0].props.ctl;
  await c2.save();   // 空 id 行
  assert.match(globalThis.__pxLog.banners.at(-1), /第 1 行还没填模型名/);
  assert.equal(s2, 0);
  assert.equal(c2.store.get().focus.idx, 0);
  // _pmRead 从 host 读：无行时给空
  assert.equal(typeof mod.pmCollect, 'function');
});

test('api-connect：fetchProviders 失败抛错；挂向导时失败写进 host', async () => {
  // 直接用真 ctl 模块（不经替身）：fetch 用假的
  globalThis.fetch = async () => ({ json: async () => ({ ok: false, err: '坏了' }) });
  await assert.rejects(() => aic.fetchProviders(), /坏了/);
  const host = { innerHTML: '' };
  await aic.mountConnectWizard(host, {});
  assert.ok(host.innerHTML.includes('服务商列表读取失败：坏了'));
});
