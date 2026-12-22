// 代次凭据（core/guard.js）的迁移——网页控件这一域：阅读模式取正文（net/web-panel-ctl.js）。
//
// 从真实源码里切出那一段，配上可控的假请求真跑。钉的是「乱序回来」：阅读态下连点后退 / 前进会连着重取
// 正文，先发的那趟迟到不许覆盖新的；退出阅读之后在途的回来不许写；标签页关了之后回来不许写。
// 断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const WEB = 'net/web-panel-ctl.js';

function readerRig(src) {
  const fn = cut(src, 'function _webReaderToggle(on, skipRestore, c) {', '\n}\n');
  const hasReq = src.includes('function _webReaderReq(c) {');
  const reqFn = hasReq ? cut(src, 'function _webReaderReq(c) {', '\n}\n') + '\n' : '';
  const fx = fakeFetch();                         // 每一趟取正文，由测试决定谁先回来
  const rd = el('div'), host = el('div'), btn = el('button');
  const ctl = [];                                 // 发给控件的动作
  const ac = new AbortController();               // 标签页的销毁信号
  const c = { _nav: { stack: ['https://a/1', 'https://a/2', 'https://a/3'], idx: 0 },
              _ui: { reader: false, zoom: 1, rseq: 0 } };
  c.wrap = { querySelector: (sel) => ({ '[data-web-reader]': rd, '.web-host': host, '[data-web="read"]': btn })[sel] };
  const toggle = run(reqFn + fn, {
    guard, tabSignal: () => ac.signal,
    _webCur: () => c, ICO16: { book: '[书]' }, esc: (s) => String(s).replace(/</g, '&lt;'),
    _webReconcileVis() {}, _webCtl: (cc, m) => { ctl.push(m.act); },
    _webSyncUI() {}, webShortUrl: (u) => u, fetch: fx.fetch,
  }, 'return _webReaderToggle;');
  const at = (i) => { c._nav.idx = i; return toggle(true, false, c); };
  return {
    fx, rd, ctl, c, at, close: () => ac.abort(),
    on: () => c._ui.reader,
    off: () => toggle(false, false, c),
    text: () => rd.html[rd.html.length - 1] || '',
  };
}

const hit = (i, title) => (r) => r.fx.reply(i, { ok: true, title, text: '正文' + title });

test('阅读模式：阅读态下连着后退两次——正文是后一次的；前一次迟到不覆盖', async () => {
  const r = readerRig(readWeb(WEB));
  r.at(0);
  r.at(1);
  r.at(2);
  await hit(2, '第三页')(r);
  assert.match(r.text(), /第三页/);
  await hit(0, '第一页')(r);
  await hit(1, '第二页')(r);
  assert.match(r.text(), /第三页/, '先发的两趟迟到：正文没被换');
});

test('阅读模式：退出阅读之后在途的取正文回来，不写；再进阅读照常', async () => {
  const r = readerRig(readWeb(WEB));
  r.at(0);
  r.off();
  assert.equal(r.on(), false);
  await hit(0, '第一页')(r);
  assert.match(r.text(), /正在取正文…/, '退出之后回来：没写正文');
  r.at(1);
  await hit(1, '第二页')(r);
  assert.match(r.text(), /第二页/);
});

test('阅读模式：最新那趟失败照常提示；过期的失败不覆盖新正文；取回的标题转义', async () => {
  const r = readerRig(readWeb(WEB));
  r.at(0);
  r.at(1);
  await r.fx.reply(1, { ok: true, title: '<b>第二页', text: 'x' });
  assert.match(r.text(), /&lt;b>第二页/, '标题里的尖括号转义了');
  await r.fx.fail(0, new Error('网络断了'));
  assert.match(r.text(), /第二页/, '过期的失败：正文没被换成失败提示');
  r.at(2);
  await r.fx.reply(2, { ok: false, err: '超时' });
  assert.match(r.text(), /取正文失败：超时/, '最新那趟失败：照常提示');
});

test('阅读模式：标签页关了之后取正文才回来，不写', async () => {
  const r = readerRig(readWeb(WEB));
  r.at(0);
  r.close();
  await hit(0, '第一页')(r);
  assert.match(r.text(), /正在取正文…/, '标签页已经关了：没写');
});

// ---- 对照（变异）：把过期判定拆掉（退回只看「阅读态还在不在」），对应的断言必须红 ----

const LIVE_THEN = "if (!c._ui.reader || !_webReaderReq(c).live(mine)) return;";
const LIVE_CATCH = "if (c._ui.reader && _webReaderReq(c).live(mine))";

test('对照（变异）：阅读模式不认过期——先发的那趟迟到把正文换了回去', async () => {
  const r = readerRig(mutant(readWeb(WEB), LIVE_THEN, 'if (!c._ui.reader) return;'));
  r.at(0);
  r.at(1);
  r.at(2);
  await hit(2, '第三页')(r);
  await hit(0, '第一页')(r);
  assert.match(r.text(), /第一页/, '变异体：先发的那趟迟到把正文换了回去');
});

test('对照（变异）：阅读模式的 catch 不认过期——过期的失败把新正文换成失败提示', async () => {
  const r = readerRig(mutant(readWeb(WEB), LIVE_CATCH, 'if (c._ui.reader)'));
  r.at(0);
  r.at(1);
  await r.fx.reply(1, { ok: true, title: '第二页', text: 'x' });
  await r.fx.fail(0, new Error('网络断了'));
  assert.match(r.text(), /取正文失败/, '变异体：过期的失败写了提示');
});
