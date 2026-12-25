// 批 11（文档查看器 doc/view React 迁移）「打开文件」伪 tab 控制器行为：ensureDocOpenTab 挂 React 根（替身）、
// 拖放原生监听挂在面板容器且随销毁信号摘除、说明条警告 3.5s 后恢复（连闪两次时第一次的恢复不提前清掉第二次）、
// onDestroy 作废信号 / 卸根 / 清仓库、旧 tab 迟到的警告不落到新面板。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { stubWeb, web } from './helpers/load-web.mjs';
import { tick } from './helpers/async-rig.mjs';

function mkEl(tag) {
  const e = {
    tagName: (tag || 'div').toUpperCase(), className: '', textContent: '', innerHTML: '', isConnected: true,
    style: {}, dataset: {}, children: [], listeners: {}, parentNode: null,
    classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } },
    appendChild(c) { e.children.push(c); c.parentNode = e; return c; },
    remove() { e.isConnected = false; if (e.parentNode) e.parentNode.children = e.parentNode.children.filter((x) => x !== e); },
    addEventListener(t, fn, o) {
      const it = { fn, dead: false };
      (e.listeners[t] = e.listeners[t] || []).push(it);
      if (o && o.signal) {
        if (o.signal.aborted) it.dead = true;
        else o.signal.addEventListener('abort', () => { it.dead = true; }, { once: true });
      }
    },
    removeEventListener(t, fn) { e.listeners[t] = (e.listeners[t] || []).filter((x) => x.fn !== fn); },
    fire(t, ev) { for (const it of (e.listeners[t] || []).slice()) if (!it.dead) it.fn(Object.assign({ preventDefault() {}, stopPropagation() {} }, ev)); },
    live(t) { return (e.listeners[t] || []).filter((x) => !x.dead).length; },
    querySelector() { return null; },
  };
  return e;
}
globalThis.window = globalThis.window || {};
globalThis.document = {
  body: mkEl('body'), visibilityState: 'visible',
  createElement: (tag) => mkEl(tag),
  querySelector: (sel) => (sel === '[data-hg-subbody]' ? globalThis.__subBodyEl : null),
  addEventListener() {}, removeEventListener() {},
};
globalThis.fetch = async () => ({ ok: true, json: async () => ({ ok: true }) });

globalThis.__subBodyEl = mkEl('div');
const S = { tabs: {}, order: [], active: null };
const reg = { mount: 0, unmount: 0, activated: [] };
stubWeb('core/shell.js', `export const shell = { available: false, has: () => false, raw: null };`);
stubWeb('doc/view/index.js', `export const DocView = { openInHarness: (...a) => globalThis.__openInHarness(...a) };`);
stubWeb('harness/base.js', `export const _HG = { sid: 's1' };`);
stubWeb('harness/panel.js', `export function _subDrop(tid) { globalThis.__dropped.push(tid); }`);
stubWeb('harness/subpane.js', `
export const _sub = globalThis.__S;
export function _subActivate(tid) { globalThis.__reg.activated.push(tid); }
export function _subShow() {}
export function _subTabsPaint() {}
export function _subUserOpenGet() { return false; }
export function _subUserOpenMark() {}
`);
stubWeb('harness/main.js', `export function buildClaudeHarnessTab() {}`);
stubWeb('doc/view/core.js', `export async function mount() { throw new Error('不该真挂'); }`);
stubWeb('doc/view/pane-view.js', `
import { docOpenApi } from './pane-state.js';
docOpenApi.mount = (host, store, ctl) => {
  globalThis.__reg.mount += 1;
  if (globalThis.__mountFails) throw new Error('渲染层崩了');
  globalThis.__lastCtl = ctl;
  return { root: {}, unmount() { globalThis.__reg.unmount += 1; } };
};
docOpenApi.flush = (fn) => fn();
`);
globalThis.__S = S;
globalThis.__reg = reg;
globalThis.__dropped = [];
globalThis.__openInHarness = async () => { throw new Error('不该真打开'); };

const pane = await web('doc/view/harness-pane.js');
const paneState = await web('doc/view/pane-state.js');
const DROP1 = { dataTransfer: { types: ['Files'], files: [{}] } };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test('ensureDocOpenTab：建 .hg-docopen-msgs、挂 React 根、拖放监听挂在面板容器（dragover 置 hot / 离开清 hot）', () => {
  const tb = pane.ensureDocOpenTab();
  assert.ok(tb && S.tabs['__docopen__'] === tb);
  assert.equal(tb.sc.className, 'hg-sub-msgs hg-docopen-msgs');
  assert.equal(reg.mount, 1);
  assert.equal(tb.sc.live('dragover'), 1);
  assert.equal(tb.sc.live('drop'), 1);
  tb.sc.fire('dragover', { dataTransfer: { types: ['Files'] } });
  assert.equal(paneState.docOpenStore.get().hot, true);
  tb.sc.fire('dragleave', { relatedTarget: null });
  assert.equal(paneState.docOpenStore.get().hot, false);
});

test('拖放拿不到路径：说明条变警示，3.5s 后恢复默认文字（不抛 TypeError）', async () => {
  const tb = S.tabs['__docopen__'];
  let threw = null;
  try {
    tb.sc.fire('drop', DROP1);
  } catch (e) { threw = e; }
  assert.equal(threw, null, 'Flash 用的必须是信号不是控制器（timeout 要 AbortSignal）');
  assert.equal(paneState.docOpenStore.get().note, '拖放拿不到文件路径，请用「选择文件」按钮');
  assert.equal(paneState.docOpenStore.get().noteWarn, true);
  await sleep(3650);
  assert.equal(paneState.docOpenStore.get().note, paneState.OPEN_NOTE, '3.5s 后恢复默认文字');
  assert.equal(paneState.docOpenStore.get().noteWarn, false);
});

test('连闪两次：第一次的恢复定时器被清掉，第二次的警示亮满 3.5s', async () => {
  const tb = S.tabs['__docopen__'];
  tb.sc.fire('drop', DROP1);
  await sleep(400);
  tb.sc.fire('drop', DROP1);
  await sleep(3300);                                 // 距第一次 3.7s（第一次的恢复本应已到点）、距第二次 3.3s
  assert.equal(paneState.docOpenStore.get().noteWarn, true, '第二次的警示没被第一次的定时器提前清掉');
  await sleep(400);                                  // 距第二次 3.7s
  assert.equal(paneState.docOpenStore.get().note, paneState.OPEN_NOTE);
  assert.equal(paneState.docOpenStore.get().noteWarn, false);
});

test('onDestroy：作废信号（拖放监听失效、迟到的恢复不写）、卸 React 根、清仓库；旧 tab 迟到的警告不写仓库', async () => {
  const tb = S.tabs['__docopen__'];
  tb.sc.fire('drop', DROP1);
  assert.equal(paneState.docOpenStore.get().noteWarn, true);
  const u0 = reg.unmount;
  tb.onDestroy();
  assert.equal(reg.unmount, u0 + 1, '卸载 React 根');
  assert.equal(paneState.docOpenStore.get().note, paneState.OPEN_NOTE, '仓库清回默认');
  assert.equal(tb.sc.live('dragover'), 0, '拖放监听随信号摘除');
  assert.equal(tb.sc.live('drop'), 0);
  // 迟到的恢复不写：销毁后仓库被别的原因改成别的文字，等过 3.5s 仍是它（旧 tab 的恢复回调没抢写）
  paneState.docOpenStore.set({ note: '别的说明', noteWarn: true });
  await sleep(3650);
  assert.equal(paneState.docOpenStore.get().note, '别的说明', '销毁后旧恢复定时器不写仓库');
  assert.equal(paneState.docOpenStore.get().noteWarn, true);
  delete S.tabs['__docopen__'];
});

test('旧 tab 迟到的打开失败不写到新面板（_docOpenAlive 闸门）', async () => {
  const tbOld = pane.ensureDocOpenTab();
  let rejectOpen;
  globalThis.__openInHarness = () => new Promise((_, rej) => { rejectOpen = rej; });
  globalThis.__lastCtl.openRecent('D:/w/x.md');          // 挂起在 await openInHarness
  await tick();
  tbOld.onDestroy();
  delete S.tabs['__docopen__'];
  const tbNew = pane.ensureDocOpenTab();
  assert.equal(paneState.docOpenStore.get().note, paneState.OPEN_NOTE);
  rejectOpen(new Error('读取失败'));
  await tick(); await tick(); await tick();
  assert.equal(paneState.docOpenStore.get().note, paneState.OPEN_NOTE, '新面板不出现旧打开的失败提示');
  assert.equal(paneState.docOpenStore.get().noteWarn, false);
  // 对照：新面板自己的失败照常闪出警示
  globalThis.__openInHarness = async () => { throw new Error('读取失败'); };
  globalThis.__lastCtl.openRecent('D:/w/y.md');
  await tick(); await tick(); await tick();
  assert.equal(paneState.docOpenStore.get().note, '打开失败：读取失败');
  assert.equal(paneState.docOpenStore.get().noteWarn, true);
  tbNew.onDestroy();
  delete S.tabs['__docopen__'];
});

test('重建：再建挂在新的根上（不重复挂旧根），新面板照常工作', () => {
  const m0 = reg.mount;
  const tb2 = pane.ensureDocOpenTab();
  assert.equal(reg.mount, m0 + 1);
  assert.equal(S.tabs['__docopen__'], tb2);
  tb2.sc.fire('drop', DROP1);
  assert.equal(paneState.docOpenStore.get().noteWarn, true);
  tb2.onDestroy();
  delete S.tabs['__docopen__'];
});

test('挂渲染层失败：不留坏 tab 占着 DOCOPEN，下次 ensure 还能重试', () => {
  globalThis.__mountFails = true;
  const order0 = S.order.length;
  const body0 = globalThis.__subBodyEl.children.length;
  try {
    assert.throws(() => pane.ensureDocOpenTab(), /渲染层崩了/);
    assert.equal(S.tabs['__docopen__'], undefined, '失败的那次没有登记进 S.tabs');
    assert.equal(S.order.length, order0, '也没有登记进 S.order');
    assert.equal(globalThis.__subBodyEl.children.length, body0, '没有留下悬空的 DOM');
  } finally { globalThis.__mountFails = false; }
  const tb = pane.ensureDocOpenTab();
  assert.ok(tb, '恢复后可重试');
  tb.onDestroy();
  delete S.tabs['__docopen__'];
});
