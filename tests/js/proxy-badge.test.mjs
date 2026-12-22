// 会话页顶栏的代理状态徽标（web/js/harness/shell.js 的 hgProxyRefreshState）。
//
// 从真实源码里切出这个函数，配上可控的假请求真跑。钉的是启动时序：worker 进程比页面晚就绪的
// 那一阵，/api/proxy/status 回的是 503——那不是「代理没运行」，徽标不能照着 503 的应答显示
// 「未运行」并且不再问；要标成「启动中」、2 秒后再问，就绪后照常显示运行态。请求超时 / 网络
// 失败照旧标「状态未知」并重试；后端正常回答「没运行」时显示未运行、不重试。带变异对照。
// 只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, fakeFetch, mutant, readWeb, run } from './helpers/async-rig.mjs';

const SHELL = readWeb('harness/shell.js');
const NOT_READY = { ok: false, err: 'Claude 后端未就绪（worker 未启动）' };
const response = (status, payload) => ({ ok: status === 200, status, json: async () => payload });

/** 徽标那个函数 + 一个假界面状态仓库 + 可控的请求；定时器只记不跑（看排了什么、没排什么）。
 *  徽标的文案与类写在 _UI.proxy（{ txt, cls }，cls 带前导空格），由 page/frame.jsx 的 ProxyBtn 画。 */
function badgeRig(src) {
  const fn = cut(src, 'function hgProxyRefreshState() {', '\n}\n');
  const fx = fakeFetch();
  const ui = { state: {}, set(patch) { Object.assign(this.state, typeof patch === 'function' ? patch(this.state) : patch); } };
  const timers = [];
  const quiet = { warn() {} };
  const refresh = run(fn, {
    _UI: ui,
    setTimeout: (f, ms) => { timers.push({ fn: f, ms }); return timers.length; },
    clearTimeout() {},
    fetch: fx.fetch, AbortController, console: quiet, window: { console: quiet },
  }, 'return hgProxyRefreshState;');
  return { fx, ui, timers, refresh, last: () => fx.queue.length - 1,
           badge: () => ui.state.proxy || {},
           retries: () => timers.filter((t) => t.ms === 2000 && t.fn === refresh).length };
}

test('worker 还没就绪：徽标标「启动中」、2 秒后再问；就绪后显示运行态', async () => {
  const r = badgeRig(SHELL);
  const p = r.refresh();
  assert.equal(r.retries(), 0);
  await r.fx.raw(0, response(503, NOT_READY));
  await p;
  assert.equal(r.badge().txt, '· 启动中', '没就绪不等于没运行');
  assert.equal(r.retries(), 1, '2 秒后再问一次');

  const p2 = r.refresh();
  await r.fx.raw(r.last(), response(200, { ok: true, running: true }));
  await p2;
  assert.equal('hg-proxy-state' + r.badge().cls, 'hg-proxy-state on', '就绪之后：运行态');
  assert.equal(r.retries(), 1, '运行态：不再排新的重试');
});

test('对照（变异）：不看应答状态——worker 没就绪时徽标显示「未运行」且不再问', async () => {
  const bad = mutant(SHELL, 'if (!r.ok) {', 'if (false) {');
  const r = badgeRig(bad);
  const p = r.refresh();
  await r.fx.raw(0, response(503, NOT_READY));
  await p;
  assert.equal(r.badge().txt, '· 未运行', '变异体：把「还没就绪」显示成了「没运行」');
  assert.equal(r.retries(), 0, '变异体：也不再问');
});

test('请求超时 / 网络失败：标「状态未知」并 2 秒后重试', async () => {
  const r = badgeRig(SHELL);
  const p = r.refresh();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.badge().txt, '· 状态未知');
  assert.equal(r.retries(), 1);
});

test('后端正常回答没运行：显示未运行，不重试', async () => {
  const r = badgeRig(SHELL);
  const p = r.refresh();
  await r.fx.raw(0, response(200, { ok: true, running: false }));
  await p;
  assert.equal(r.badge().txt, '· 未运行');
  assert.equal('hg-proxy-state' + r.badge().cls, 'hg-proxy-state off');
  assert.equal(r.retries(), 0);
});
