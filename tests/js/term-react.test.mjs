// 批 13（终端 term/* React 迁移）的测试：term-shell-view / analyze-view / cmd-lib-view 的 SSR 骨架与
// 受控项、仓库初值、控制器约束（壳不再 innerHTML 拼主体）。只依赖 Node 内置模块与 vendor React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
const { createElement } = await import('react');
const render = await serverRenderer();

const shellState = await web('term/term-shell-state.js');
const shellView = await web('term/term-shell-view.js');
const assistState = await web('term/term-assist-state.js');
const analyzeView = await web('term/analyze-view.js');
const cmdView = await web('term/cmd-lib-view.js');

test('仓库初值与挂载登记：termShellApi / analyzeStore / cmdStore', () => {
  assert.deepEqual(shellState.newTermStore().get(),
    { paused: false, ts: false, searchOpen: false, searchHits: [], searchActive: -1, searchCount: '', searchDone: false });
  assert.deepEqual(assistState.newAnalyzeStore().get(),
    { cards: null, items: [], listKw: '' });
  assert.deepEqual(assistState.newCmdStore().get(),
    { lib: null, recent: false, dragFrom: -1, dropIdx: -1, dropAfter: false });
  assert.equal(typeof shellState.termShellApi.mount, 'function');
  assert.equal(typeof analyzeView.mountAnalyze, 'function');
  assert.equal(typeof cmdView.mountCmdLib, 'function');
});

test('TermShell SSR：工具栏按钮 / 搜索分栏默认隐藏 / xterm 容器 / 输出区', () => {
  const html = render(createElement(shellView.TermShell, {
    portId: 'COM3', withToolbar: true, store: mk(shellState.newTermStore().get()), ctl: {},
  }));
  for (const cls of ['term-tb-pause', 'term-tb-clear', 'term-tb-newlog', 'term-tb-ctrlc', 'term-tb-ctrld', 'term-tb-break', 'term-tb-jump', 'term-tb-ts']) {
    assert.ok(html.includes(cls), '缺按钮 ' + cls);
  }
  assert.match(html, /class="xterm-wrap" data-xterm="COM3"/);
  assert.match(html, /class="term-search-splitter" style="display:none"/);
  assert.match(html, /class="term-search-pane" style="display:none"/);
  assert.match(html, /class="term-search-input"/);
  assert.match(html, /class="term-search-exclude"/);
  assert.match(html, /placeholder="查找关键字…/);
  assert.match(html, /折叠分栏/);
  const shellHtml = render(createElement(shellView.TermShell, {
    portId: 's1', withToolbar: false, store: mk(shellState.newTermStore().get()), ctl: {},
  }));
  assert.ok(!shellHtml.includes('term-tb-pause'), 'shell 终端不渲染工具栏');
});

test('TermShell SSR：搜索分栏打开——命中行 / 当前命中 active / 计数 / 搜索中 / 无命中', () => {
  const html = render(createElement(shellView.TermShell, {
    portId: 'COM3', withToolbar: true,
    store: mk({ ...shellState.newTermStore().get(), searchOpen: true, searchHits: [{ row: 3, text: 'foo' }, { row: 9, text: 'bar' }], searchActive: 1, searchCount: '命中 2 处', searchDone: true }),
    ctl: {},
  }));
  assert.match(html, /class="term-search-splitter" style="display:block"/);
  assert.match(html, /class="term-search-pane" style="display:flex"/);
  assert.match(html, /class="hline" data-idx="0" title="foo"><span class="hrow">3<\/span> foo</);
  assert.match(html, /class="hline active" data-idx="1"/);
  assert.ok(html.includes('命中 2 处'));
  assert.match(html, />▾<\/button>/);
  const busy = render(createElement(shellView.TermShell, {
    portId: 'COM3', withToolbar: true,
    store: mk({ ...shellState.newTermStore().get(), searchOpen: true, searchCount: 'busy' }), ctl: {},
  }));
  assert.match(busy, /<span class="spin">✳<\/span> 搜索中…/);
  const none = render(createElement(shellView.TermShell, {
    portId: 'COM3', withToolbar: true,
    store: mk({ ...shellState.newTermStore().get(), searchOpen: true, searchCount: '无命中', searchDone: true }), ctl: {},
  }));
  assert.match(none, /无命中<\/div>/);
});

test('StatCards / AnalyzeList SSR 与 CmdLibrary / CmdRecent SSR', () => {
  let html = render(createElement(analyzeView.StatCards, {}));
  assert.match(html, /无活动连接/);
  html = render(createElement(analyzeView.AnalyzeList, {}));
  assert.match(html, /点击 ERROR\/WARNING\/INFO\/SUCCESS 卡片查看最近条目/);
  html = render(createElement(cmdView.CmdLibrary, {}));
  assert.match(html, /点击上方添加常用命令（支持备注名）/);
  html = render(createElement(cmdView.CmdRecent, {}));
  assert.match(html, /无活动连接/);
  // 对终端核心的不变量约束（辅助：行为面由 term-ctl 的真函数用例覆盖）
  const ed = read('term/terminal-core.js');
  assert.match(ed, /termShellApi\.mount\(wrap, termStore, ctl, \{ portId, withToolbar: !_noTb \}\)/);
  assert.ok(ed.includes("if (!sh) throw new Error('[term] 终端壳渲染层未挂载');"));
  assert.equal(/wrap\.innerHTML = `/.test(ed), false, '终端壳模板已退役');
  assert.equal(/requestAnimationFrame\s*\(/.test(ed), false, '合帧走 core/raf.js');
  assert.equal(/setInterval\(/.test(ed), false, '滚动条兜底走 core/timers.js 的 interval');
});

test('ReplayPanel SSR：面板内容骨架齐全（宿主 #replayPanel 由 index.html 提供，组件不再套一层）', async () => {
  const replayView = await web('term/replay-view.js');
  const replayState = await web('term/replay-state.js');
  assert.deepEqual(replayState.newReplayStore().get(), { open: false });
  const html = render(createElement(replayView.ReplayPanel, {}));
  for (const frag of ['id="replayTitle"', 'id="replayInfo"', 'id="btnReplayPlay"', 'id="btnReplayPause"', 'id="btnReplayClose"', 'id="replayBody"', 'id="replayTime"', 'id="replaySeek"', 'id="replayTotal"', 'id="replaySpeed"']) {
    assert.ok(html.includes(frag), '缺骨架 ' + frag);
  }
  assert.ok(!html.includes('id="replayPanel"'), '组件不能自己再渲染一层 #replayPanel（会与外层宿主重名，且 show 加不到宿主上）');
  assert.ok(!/class="replay-panel/.test(html), '组件根上不能带 replay-panel 类');
  assert.ok(html.includes('value="4"') && html.includes('value="0.5"'), '倍速选项齐全');
});

test('syncReplayHost：show 类加在宿主 #replayPanel 自身上（open 开/关）', async () => {
  const replayView = await web('term/replay-view.js');
  const classes = new Set(['replay-panel']);
  const host = { classList: { toggle: (c, v) => (v ? classes.add(c) : classes.delete(c)) } };
  replayView.syncReplayHost(host, true);
  assert.ok(classes.has('show'), '打开：宿主带 show');
  replayView.syncReplayHost(host, false);
  assert.ok(!classes.has('show'), '关闭：宿主去掉 show');
  replayView.syncReplayHost(host, true);
  replayView.syncReplayHost(host, true);
  assert.ok(classes.has('show'), '重复打开仍带 show');
});

test('bindReplayHost：订阅仓库，open 变化时宿主 #replayPanel 的 show 类同步切换', async () => {
  const replayView = await web('term/replay-view.js');
  const replayState = await web('term/replay-state.js');
  const classes = new Set(['replay-panel']);
  const host = { classList: { toggle: (c, v) => (v ? classes.add(c) : classes.delete(c)) } };
  const store = replayState.newReplayStore();
  const unsub = replayView.bindReplayHost(host, store);
  assert.ok(!classes.has('show'), '初始关');
  store.set({ open: true });
  assert.ok(classes.has('show'), 'open=true → 宿主有 show');
  store.set({ open: false });
  assert.ok(!classes.has('show'), 'open=false → 宿主去掉 show');
  unsub();
  store.set({ open: true });
  assert.ok(!classes.has('show'), '退订之后不再动宿主');
});

test('AnalyzeList：选了类别但无条目时写「无 X 条目」', () => {
  const store = assistState.analyzeStore;
  store.set({ listKw: 'error', items: [] });
  const html = render(createElement(analyzeView.AnalyzeList, {}));
  assert.match(html, /无 ERROR 条目/);
  store.set({ listKw: 'warning', items: [{ row: 1, text: 'a' }] });
  const html2 = render(createElement(analyzeView.AnalyzeList, {}));
  assert.match(html2, /cluster-item" data-idx="0" title="a">a</);
  store.set({ listKw: '', items: [] });
});
