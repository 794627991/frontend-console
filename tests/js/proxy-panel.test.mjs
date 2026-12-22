// 代理面板统计卡的失败数口径（web/js/net/proxy-panel.js 的 _renderStats）：
// 网关请求体护栏主动拒掉的请求不是放弃（没消耗额度，CLI 会压缩后重试），不计入「失败」。
// 从真实源码里切出 _renderStats 真跑，带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, mutant, readWeb, run } from './helpers/async-rig.mjs';

const SRC = readWeb('net/proxy-panel.js').replace(/\r\n/g, '\n');

function statsRig(src) {
  const fn = cut(src, '  function _renderStats(snap) {', '\n  }\n');
  const statsEl = { innerHTML: '' };
  const render = run(fn, {
    statsEl,
    _pxFnum: (n) => String(n == null || n === false ? 0 : n),
    _pxTok: (n) => String(n == null || n === false ? 0 : n),
  }, 'return _renderStats;');
  return { render, html: () => statsEl.innerHTML };
}

const card = (html, k) => {
  const m = html.match(new RegExp('<div class="px-card-k">' + k + '</div><div class="px-card-v">([^<]*)</div>'));
  return m ? m[1] : null;
};

test('护栏拒掉的请求（total_body_refused）不计入失败，也不进成功率分母：拒→压缩→重试成功显示 0 失败、成功率 100%', () => {
  const r = statsRig(SRC);
  // 真实统计形态：护栏拒掉的请求先计了 total_requests 再计 total_body_refused，
  // 压缩后重试成功再计一次成功 → 总请求 2、成功 1、护栏拒 1
  r.render({ total_requests: 2, total_success: 1, total_body_refused: 1,
             total_giveups: 0, total_client_gone: 0, total_overloads: 0, total_retries: 0,
             uptime_seconds: 5 });
  assert.equal(card(r.html(), '总请求'), '2', '总请求照实显示');
  assert.equal(card(r.html(), '失败'), '0', '护栏拒掉的请求不是失败');
  assert.equal(card(r.html(), '成功率'), '100.0%', '成功率分母剔掉护栏拒量：1 成功 / 1 有效 = 100%');
  // 真放弃 / 客户端断开照算失败
  r.render({ total_requests: 3, total_success: 1, total_giveups: 1, total_client_gone: 1 });
  assert.equal(card(r.html(), '失败'), '2');
  // 边界：无请求（既有占位约定 100.0%）、全被护栏拒（没有有效请求 → '—'，不是 100.0%）
  r.render({ total_requests: 0, total_success: 0 });
  assert.equal(card(r.html(), '成功率'), '100.0%', '无请求沿用既有占位');
  r.render({ total_requests: 2, total_success: 0, total_body_refused: 2 });
  assert.equal(card(r.html(), '成功率'), '—', '全拒：没有有效请求，不显示 100%');
  assert.equal(card(r.html(), '失败'), '0');
  // 对照（变异①）：把 total_body_refused 加回失败数
  const bad = mutant(SRC,
    'const fails = (snap.total_giveups || 0) + (snap.total_client_gone || 0);',
    'const fails = (snap.total_giveups || 0) + (snap.total_client_gone || 0) + (snap.total_body_refused || 0);');
  const rb = statsRig(bad);
  rb.render({ total_requests: 2, total_success: 1, total_body_refused: 1 });
  assert.equal(card(rb.html(), '失败'), '1', '变异体：护栏拒掉的算进了失败');
  // 对照（变异②）：成功率分母用含护栏拒量的 total → 1/2 = 50%
  const badRate = SRC.replace(
    "const rate = total ? ((total - (snap.total_body_refused || 0)) > 0 ? (succ * 100 / (total - (snap.total_body_refused || 0))).toFixed(1) : '—') : '100.0';",
    "const rate = total ? (succ * 100 / total).toFixed(1) : '100.0';");
  assert.notEqual(badRate, SRC, '变异没命中');
  const rr = statsRig(badRate);
  rr.render({ total_requests: 2, total_success: 1, total_body_refused: 1 });
  assert.equal(card(rr.html(), '成功率'), '50.0%', '变异体：成功率分母含护栏拒量');
});
