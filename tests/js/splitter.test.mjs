// 面板分隔条（web/js/core/splitter.js）：纵向拖改旁边面板的高度。
//
// 直接按 ES 模块加载真的它来测（它自己 import 真的 core/drag.js；helpers/load-web.mjs），
// 假宿主装在全局上（helpers/fake-dom.mjs）。变异对照：把源码改坏的那一份用 data: 地址
// 加载，它的那一行 import 换成从 globalThis 取真的 dragable。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { ev, install, Target } from './helpers/fake-dom.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'core', 'splitter.js'), 'utf8');
const { dragable } = await web('core/drag.js');
const { vSplitter } = await web('core/splitter.js');

function world(t, mod = vSplitter) {
  const w = install();
  t.after(() => w.restore());
  const handle = new Target();
  handle.setPointerCapture = () => {};
  const pane = { style: {}, offsetHeight: 300 };
  const host = { clientHeight: 800 };
  const calls = [];
  const unbind = mod(handle, pane, host, {
    onMove: () => calls.push('move'),
    onEnd: () => calls.push('end'),
  });
  const drag = (dy) => {
    handle.fire('pointerdown', ev({ clientX: 10, clientY: 500, button: 0, pointerId: 1 }));
    w.doc.fire('pointermove', ev({ clientX: 10, clientY: 500 + dy }));
    w.doc.fire('pointerup', ev({}));
  };
  return { ...w, handle, pane, host, calls, unbind, drag };
}

/** 把源码改坏一处再加载；它那一行 import 换成从 globalThis 取真的 dragable。 */
async function mutant(t, from, to) {
  const changed = SRC.replace(from, to);
  assert.notEqual(changed, SRC, '变异没有命中：' + String(from).slice(0, 60));
  const bad = changed.replace("import { dragable } from './drag.js';", 'const dragable = globalThis.__dragable;');
  assert.ok(bad.includes('globalThis.__dragable'), '变异体没把 import 换掉');
  globalThis.__dragable = dragable;
  t.after(() => { delete globalThis.__dragable; });
  return (await loadSource(bad)).vSplitter;
}

test('往上拖面板变高、往下拖变矮：高度写进 pane.style.height', (t) => {
  const w = world(t);
  w.drag(-120);
  assert.equal(w.pane.style.height, '420px');
  w.drag(50);
  assert.equal(w.pane.style.height, '250px', '每次按下都从当时的高度起算');
});

test('钳制：最矮 60px，最高「宿主高 − 100px」', (t) => {
  const w = world(t);
  w.drag(-5000);
  assert.equal(w.pane.style.height, '700px', '800 − 100');
  w.drag(5000);
  assert.equal(w.pane.style.height, '60px');
  w.host.clientHeight = 140;
  w.drag(5000);
  assert.equal(w.pane.style.height, '60px', '宿主比上下限之和还矮时仍是 60，不会出负数');
});

test('onMove 每写下一次高度调一次；onEnd 只在拖过之后调，按住没动就松手的不算', (t) => {
  const w = world(t);
  w.drag(-30);
  assert.deepEqual(w.calls, ['move', 'end']);
  w.calls.length = 0;
  w.drag(0);
  assert.deepEqual(w.calls, [], '没出死区：高度没改，也不调 onEnd');
  w.handle.fire('pointerdown', ev({ clientX: 10, clientY: 500, button: 0, pointerId: 1 }));
  w.handle.fire('lostpointercapture');
  assert.deepEqual(w.calls, [], '没拖过的取消：不调 onEnd');
});

test('给销毁信号：作废即解绑', (t) => {
  const w = install();
  t.after(() => w.restore());
  const handle = new Target();
  const ac = new AbortController();
  vSplitter(handle, { style: {}, offsetHeight: 300 }, { clientHeight: 800 }, { signal: ac.signal });
  assert.equal(handle.count('pointerdown'), 1);
  ac.abort();
  assert.equal(handle.count('pointerdown') + handle.count('mousedown'), 0);
});

test('对照（变异）：方向写反——往上拖面板反而变矮', async (t) => {
  const bad = await mutant(t, 'startH - dy', 'startH + dy');
  const w = world(t, bad);
  w.drag(-120);
  assert.equal(w.pane.style.height, '180px', '变异体把方向写反了');
});

test('对照（变异）：去掉下限——面板能被拖没', async (t) => {
  const bad = await mutant(t, 'Math.max(MIN_H, Math.min(startH - dy, host.clientHeight - BOTTOM_GAP))',
    'Math.min(startH - dy, host.clientHeight - BOTTOM_GAP)');
  const w = world(t, bad);
  w.drag(5000);
  assert.equal(w.pane.style.height, '-4700px', '变异体没有下限');
});
