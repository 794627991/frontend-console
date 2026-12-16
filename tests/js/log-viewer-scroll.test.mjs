// log-viewer 滚动映射纯函数单测
//
// 为什么测这两个：超大日志的搜索结果列表走「线性缩放映射」分支——命中几万
// 条时滚动条高度会被浏览器钳制，代码用比例映射绕开。这是纯数学，改错了
// 表现是「跳转落错位 / 尾部滚不到」，而且日志一大才复现，人工测极难覆盖。
//
// 这两个函数与常量在 web/js/editor/log-viewer-pure.js（纯模块，顶层不碰界面），直接加载真模块。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';

const { resScrollToHit, resHitToScroll } = await web('editor/log-viewer-pure.js');

/** 造一个 conn：只带这两个函数需要的东西。 */
function conn(total, viewH) {
  return {
    logState: { searchTotal: total },
    searchResults: { clientHeight: viewH },
  };
}

test('未超限：scrollTop 直接按行高换算', () => {
  const c = conn(100, 400);
  assert.equal(resScrollToHit(c, 0), 0);
  assert.equal(resScrollToHit(c, 40), 2);
  assert.equal(resScrollToHit(c, 399), 19);
  assert.equal(resHitToScroll(c, 2), 40);
});

test('未超限：命中序号换算与行高一致（往返自洽）', () => {
  const c = conn(1000, 400);
  for (const hit of [0, 1, 7, 99, 500]) {
    const top = resHitToScroll(c, hit);
    assert.equal(resScrollToHit(c, top), hit, `hit=${hit} 往返不一致`);
  }
});

test('超限分支：映射到 [0, maxHit] 且不越界', () => {
  const total = 600_000;
  const viewH = 400;
  const c = conn(total, viewH);
  const maxHit = total - Math.ceil(viewH / 20);
  assert.equal(resScrollToHit(c, 0), 0);
  const maxScroll = 10_000_000 - viewH;
  assert.equal(resScrollToHit(c, maxScroll), maxHit);
  assert.equal(resScrollToHit(c, maxScroll * 2), maxHit);
});

test('超限分支：反向映射把 hit 钳到 maxHit', () => {
  const total = 600_000;
  const viewH = 400;
  const c = conn(total, viewH);
  const maxScroll = 10_000_000 - viewH;
  assert.equal(resHitToScroll(c, 0), 0);
  assert.equal(resHitToScroll(c, total), maxScroll);
});

test('边界：零命中 / 零视口高度不炸', () => {
  assert.equal(resScrollToHit(conn(0, 400), 0), 0);
  assert.equal(resHitToScroll(conn(0, 400), 0), 0);
  const c = conn(10, 0);
  assert.ok(Number.isFinite(resScrollToHit(c, 100)));
  assert.ok(Number.isFinite(resHitToScroll(c, 5)));
});

test('超限分支往返：命中序号经双向映射后落在原命中附近', () => {
  const total = 600_000;
  const viewH = 400;
  const c = conn(total, viewH);
  const maxHit = total - Math.ceil(viewH / 20);
  let prev = -1;
  for (const ratio of [0, 0.25, 0.5, 0.75, 1]) {
    const hit = Math.floor(ratio * maxHit);
    const top = resHitToScroll(c, hit);
    const back = resScrollToHit(c, top);
    assert.ok(back >= prev, '映射必须单调');
    assert.ok(Math.abs(back - hit) <= 1, `hit=${hit} 回到 ${back}，偏差过大`);
    prev = back;
  }
});
