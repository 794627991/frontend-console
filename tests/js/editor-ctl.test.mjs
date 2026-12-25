// 批 12（编辑器 editor/* React 迁移）控制器行为：搜索分栏开合写仓库（渲染层订阅）、
// 二进制对比「只看差异」切换写仓库并按紧凑槽位重算画布高度、合帧通过 core/raf.js。
// 用 cut 从真实源码切出函数、配假节点真跑。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, readWeb, run } from './helpers/async-rig.mjs';

const { createStore } = await web('core/store.js');
const { newEditorStore } = await web('editor/editor-state.js');
const ed = readWeb('editor/editor.js');

test('edToggleSearchPane：开合写仓库 searchOpen（渲染层订阅到），展开了才聚焦输入框', () => {
  const store = newEditorStore();
  const seen = [];
  store.subscribe((s) => seen.push(s.searchOpen));
  let focused = 0;
  const q = { focus() { focused++; } };
  const conn = { _edStore: store, wrap: { querySelector: (s) => (s === '.ed-search-q' ? q : null) } };
  const flush = (fn) => fn();
  const fn = run(cut(ed, 'function edToggleSearchPane(conn, show) {', '\n}\n') + '\nreturn edToggleSearchPane;',
    { editorShellApi: { flush } }, 'return edToggleSearchPane;');
  fn(conn);
  assert.deepEqual(seen, [true]);
  assert.equal(focused, 1, '展开时聚焦查找输入框');
  fn(conn, false);
  assert.deepEqual(seen, [true, false]);
  assert.equal(focused, 1, '关闭时不抢焦点');
  fn(conn, true);
  assert.equal(store.get().searchOpen, true);
});

test('_hxdAction only-diff：切只看差异写仓库 onlyDiff，画布高度换成紧凑槽位行数', () => {
  const store = createStore({ onlyDiff: false, info: '', same: false });
  const mkSide = (rows, slots) => ({
    rows, slots, renderedFrom: 0, renderedTo: 0,
    canvas: { style: {} }, scroll: { scrollTop: 0, clientHeight: 100 },
  });
  const sideA = mkSide(10, [{ row: 0 }, { row: 3 }]);
  const sideB = mkSide(12, [{ row: 0 }, { row: 5 }, { row: 7 }]);
  const renderedAt = [];
  const conn = { portId: 'p', _hxdStore: store, _hxdBlocks: [{ a_start: 0, a_end: 1, b_start: 0, b_end: 1 }], sideA, sideB, _navIdx: -1, onlyDiff: false };
  const hd = readWeb('editor/hex-diff.js');
  const a0 = hd.indexOf('function _hxdAction(conn, act) {');
  const src = hd.slice(a0, hd.indexOf('\nfunction _hxdJumpToBlock(conn, k) {', a0));
  const fn = run(src + '\nreturn _hxdAction;', {
    _hxdJumpToBlock() {}, _hxdRenderSide: (s) => renderedAt.push(s), tabClose() {}, tabKindApi: () => null,
  }, 'return _hxdAction;');
  fn(conn, 'only-diff');
  assert.equal(conn.onlyDiff, true);
  assert.equal(store.get().onlyDiff, true, '按钮激活态写仓库（React 重渲染跟手）');
  assert.equal(sideA.canvas.style.height, (2 * 22) + 'px', 'A 侧按紧凑槽位行数');
  assert.equal(sideB.canvas.style.height, (3 * 22) + 'px', 'B 侧按紧凑槽位行数');
  assert.equal(renderedAt.length, 2, '两侧重画');
  fn(conn, 'only-diff');
  assert.equal(store.get().onlyDiff, false);
  assert.equal(sideA.canvas.style.height, (10 * 22) + 'px', '切回按原始行数');
  assert.equal(sideB.canvas.style.height, (12 * 22) + 'px');
});
