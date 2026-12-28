// 批 12（编辑器 editor/* React 迁移）的测试：editor-view.jsx / diff-viewer-view.jsx / hex-viewer-view.jsx /
// hex-diff-view.jsx 的 SSR 骨架与受控项、各仓库初值、控制器约束（壳不再 innerHTML 拼主体；
// 编辑器磁盘轮询走 poller；hex-diff 合帧走 raf）。只依赖 Node 内置模块与 vendor React，不写盘。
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

const edState = await web('editor/editor-state.js');
const edView = await web('editor/editor-view.js');
const diffState = await web('editor/diff-viewer-state.js');
const diffView = await web('editor/diff-viewer-view.js');
const hexView = await web('editor/hex-viewer-view.js');
const hxdState = await web('editor/hex-diff-state.js');
const hxdView = await web('editor/hex-diff-view.js');

test('仓库初值与挂载登记：editor / diff / hex / hex-diff', () => {
  assert.deepEqual(edState.newEditorStore().get(),
    { searchOpen: false, searchHits: [], searchActive: -1, searchCount: '', searchDone: false });
  assert.deepEqual(diffState.newDiffStore().get(),
    { inline: false, wrap: false, collapse: false, info: '对比中…', same: false, dirty: false });
  assert.deepEqual(hxdState.newHxdStore().get(), { onlyDiff: false, info: '对比中…', same: false });
  assert.equal(typeof edState.editorShellApi.mount, 'function');
  assert.equal(typeof diffState.diffShellApi.mount, 'function');
  assert.equal(typeof diffState.diffShellApi.mountPick, 'function');
  assert.equal(typeof hexView.mountHexShell, 'function');
  assert.equal(typeof hxdView.mountHxdShell, 'function');
  assert.equal(diffState.diffPickStore.get().a, '');
});

test('EditorShell SSR：默认——工具条按钮 / 下拉 / 面板骨架 / 搜索分栏隐藏 / 固定隐藏态走初始常量', () => {
  const html = render(createElement(edView.EditorShell, { store: mk(edState.newEditorStore().get()), ctl: {} }));
  assert.match(html, /class="editor"/);
  assert.match(html, /data-ed-action="save" title="Ctrl\+S"/);
  for (const act of ['saveas', 'rename', 'search', 'outline', 'links', 'exportmd']) {
    assert.ok(html.includes(`data-ed-action="${act}"`), '缺按钮 ' + act);
  }
  assert.match(html, /data-ed-slot="mdmode" style="display:contents"/);
  assert.match(html, /name="ed_enc"[^>]*data-ed-enc="" style="display:none"/);
  assert.match(html, /name="ed_lang"[^>]*data-ed-lang="" style="display:none"/);
  assert.match(html, /name="ed_mdtheme"[^>]*data-ed-mdtheme="" style="display:none"/);
  assert.match(html, /class="lv-info" data-ed-info=""/);
  assert.match(html, /class="ed-path" data-ed-path="" title=""/);
  assert.match(html, /class="ed-outline" style="display:none"/);
  assert.match(html, /class="ed-holder"><\/div>/);
  assert.match(html, /class="ed-md-preview" style="display:none"><div class="md-preview-body"><\/div><\/div>/);
  assert.match(html, /class="term-search-splitter ed-search-splitter" style="display:none"/);
  assert.match(html, /class="term-search-pane ed-search-pane" style="display:none"/);
  assert.match(html, /placeholder="查找…（回车搜索，正则支持）"/);
  assert.match(html, /placeholder="排除（多个用 \| 分隔，支持正则）"/);
  assert.ok(/保存<\/button>/.test(html), '保存按钮文案');
  assert.ok(html.includes('<option value="utf-8">UTF-8</option>'));
  assert.ok(html.includes('<option value="plaintext">纯文本</option>'));
});

test('EditorShell SSR：搜索分栏打开——结果行 / 当前命中高亮 / 计数 / 无命中文案', () => {
  const html = render(createElement(edView.EditorShell, {
    store: mk({ searchOpen: true, searchHits: [{ line: 3, text: 'foo bar' }, { line: 9, text: 'x'.repeat(210) }],
      searchActive: 1, searchCount: '命中 2 处', searchDone: true }),
    ctl: {},
  }));
  assert.match(html, /class="term-search-splitter ed-search-splitter" style="display:block"/);
  assert.match(html, /class="term-search-pane ed-search-pane" style="display:flex"/);
  assert.match(html, /class="term-search-count ed-search-count">命中 2 处</);
  assert.match(html, /class="hline" data-i="0" title="foo bar"><span class="hrow">3<\/span> foo bar</);
  assert.match(html, /class="hline active" data-i="1"/);
  assert.ok(html.includes('x'.repeat(200) + '…<'));
  assert.ok(html.includes('</span> ' + 'x'.repeat(200) + '…</div>'), '超长行显示截到 200 字符加省略号（title 仍是全文）');
  assert.match(html, />▾<\/button>/, '展开时折叠按钮显示 ▾');
  const busy = render(createElement(edView.EditorShell, {
    store: mk({ searchOpen: true, searchHits: [], searchActive: -1, searchCount: 'busy', searchDone: false }), ctl: {},
  }));
  assert.match(busy, /<span class="spin">✳<\/span> 搜索中…/);
  const none = render(createElement(edView.EditorShell, {
    store: mk({ searchOpen: true, searchHits: [], searchActive: -1, searchCount: '无命中', searchDone: true }), ctl: {},
  }));
  assert.match(none, /无命中<\/div>/);
});

test('DiffShell SSR：按钮 / 信息栏文字 / 三个激活态类 / diff-holder 容器', () => {
  const html = render(createElement(diffView.DiffShell, {
    store: mk({ inline: true, wrap: false, collapse: true, dirty: true, info: 'A: x ↔ B: y · 共 2 处差异 · +3 行 -1 行', same: true }),
    ctl: {},
  }));
  for (const act of ['swap', 'inline', 'nav-prev', 'nav-next', 'wrap', 'collapse', 'tohex', 'sync', 'save']) {
    assert.ok(html.includes(`data-diff-action="${act}"`), '缺按钮 ' + act);
  }
  assert.match(html, /class="lv-btn active" data-diff-action="save"/);
  assert.ok(html.includes('A→B 同步'));
  assert.ok(html.includes('保存 B'));
  assert.match(html, /class="lv-btn active" data-diff-action="inline"/);
  assert.match(html, /class="lv-btn" data-diff-action="wrap"/);
  assert.match(html, /class="lv-btn active" data-diff-action="collapse"/);
  assert.match(html, /class="lv-info diff-same" data-diff-info="">A: x ↔ B: y · 共 2 处差异 · \+3 行 -1 行</);
  assert.match(html, /class="diff-holder"><\/div>/);
  assert.ok(html.includes('二进制对比'));
});

test('HexShell SSR：工具条 / 跳转条与查找条初始隐藏 / 列头与画布容器 / 检视栏 / 查看方式选项', () => {
  const html = render(createElement(hexView.HexShell, {}));
  assert.match(html, /data-hx-action="save" title="Ctrl\+S"/);
  assert.match(html, /data-hx-action="goto"/);
  assert.match(html, /data-hx-action="find"/);
  assert.match(html, /data-hx-view="" title="查看方式：进制 × 位宽分组（HxD 同款）"/);
  for (const v of ['8', '16', '32', '64', 'u8', 'u16', 'u32', 'u64']) assert.ok(html.includes(`<option value="${v}"`), '缺选项 ' + v);
  assert.match(html, /data-hx-zero="" name="hg_hx_zero"/);
  assert.match(html, /data-hx-info=""/);
  assert.match(html, /class="hx-goto-bar" style="display:none"/);
  assert.match(html, /class="hx-find-bar" style="display:none"/);
  assert.match(html, /class="hx-scroll" data-hx-scroll=""/);
  assert.match(html, /data-hx-head=""/);
  assert.match(html, /data-hx-canvas=""/);
  assert.match(html, /data-hx-insp=""/);
  assert.match(html, /data-hx-find-count=""/);
  assert.ok(html.includes('小端序') && html.includes('大端序'));
  for (const a of ['gotoOk', 'gotoCancel', 'findNext', 'findAll', 'findCancel']) assert.ok(html.includes(`data-hx-action="${a}"`), '缺 ' + a);
});

test('HxdShell SSR：按钮 / 只看差异激活 / 信息栏同色标记 / 双侧侧签与画布', () => {
  const html = render(createElement(hxdView.HxdShell, {
    store: mk({ onlyDiff: true, info: '共 3 处差异 · 2 行涉及 · A 10 B ↔ B 12 B', same: false }),
    ctl: { aName: 'a.bin', bName: 'b.bin', aSize: 10, bSize: 12 },
  }));
  for (const act of ['nav-prev', 'nav-next', 'only-diff', 'totext']) assert.ok(html.includes(`data-hxd-action="${act}"`), '缺 ' + act);
  assert.match(html, /class="lv-btn active" data-hxd-action="only-diff"/);
  assert.match(html, /class="lv-info" data-hxd-info="">共 3 处差异/);
  assert.match(html, /A · a\.bin · 10 B/);
  assert.match(html, /B · b\.bin · 12 B/);
  assert.match(html, /data-hxd-scroll-a=""/);
  assert.match(html, /data-hxd-canvas-b=""/);
  const same = render(createElement(hxdView.HxdShell, {
    store: mk({ onlyDiff: false, info: '共 0 处差异', same: true }), ctl: { aName: 'x', bName: 'x', aSize: 1, bSize: 1 },
  }));
  assert.match(same, /class="lv-info diff-same"/);
});

test('接线快照（非行为证据，行为见 editor-wiring / editor-ctl）：四处壳改挂 React 根、旧 innerHTML 壳退役；轮询 / 合帧走公共件', () => {
  const ed = read('editor/editor.js');
  assert.match(ed, /import \{ editorShellApi, newEditorStore \} from '\.\/editor-state\.js';/);
  assert.match(ed, /import '\.\/editor-view\.js';/);
  assert.match(ed, /editorShellApi\.mount\(wrap, edStore, ctl\)/);
  assert.ok(ed.includes("if (!sh) throw new Error('[editor] 编辑器壳渲染层未挂载');"));
  assert.match(ed, /import \{ poller \} from '\.\.\/core\/poll\.js';/);
  assert.match(ed, /conn\.diskWatchPoller = poller\(\(\) => _edCheckDiskChanged\(conn\), \{/);
  assert.equal(/conn\.diskWatchTimer = setInterval\(/.test(ed), false, '磁盘轮询不再用原生 setInterval');
  assert.equal(/wrap\.innerHTML = `\n    <div class="editor">/.test(ed), false, '编辑器壳模板已退役');
  assert.ok(ed.includes("conn._edShell.unmount()"));
  assert.match(ed, /editorShellApi\.flush\(\(\) => _st0\.set\(\{ searchHits: hits, searchActive/);

  const dv = read('editor/diff-viewer.js');
  assert.match(dv, /diffShellApi\.mount\(wrap, conn\._diffStore, ctl\)/);
  assert.match(dv, /diffShellApi\.mountPick\(m, diffPickStore, ctl\)/);
  assert.ok(dv.includes("if (!sh) throw new Error('[diff] 对比壳渲染层未挂载');"));
  assert.ok(dv.includes('conn._shellUnmount'));
  assert.equal(/wrap\.innerHTML = `\n    <div class="editor">\n      <div class="log-viewer-toolbar">\n        <button class="lv-btn" data-diff-action="swap"/.test(dv), false);

  const hv = read('editor/hex-viewer.js');
  assert.match(hv, /hexShellApi\.mount\(wrap\)/);
  assert.ok(hv.includes("if (!sh) throw new Error('[hex] 十六进制壳渲染层未挂载');"));
  assert.ok(hv.includes('_shellUnmount: () =>'));

  const hd = read('editor/hex-diff.js');
  assert.match(hd, /hxdShellApi\.mount\(wrap, conn\._hxdStore, ctl\)/);
  assert.ok(hd.includes("if (!sh) throw new Error('[bindiff] 二进制对比壳渲染层未挂载');"));
  assert.match(hd, /import \{ raf \} from '\.\.\/core\/raf\.js';/);
  assert.ok(hd.includes('raf(() => { syncFrom = null; });'));
  assert.equal(/requestAnimationFrame/.test(hd), false, '合帧走 core/raf.js，不再裸调 requestAnimationFrame');
  assert.ok(hd.includes('conn._shellUnmount'));
});
