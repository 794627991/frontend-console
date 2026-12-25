// 批 11（文档查看器 doc/view React 迁移）的测试：面板壳（core-view.jsx）与「打开文件」伪 tab 面板（pane-view.jsx）
// 的 SSR 骨架与受控项、共享仓库初值、控制器约束（渲染层不再 innerHTML 拼壳；周期轮询 / 合帧 / 定时器走公共件）。
// 只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });

const state = await web('doc/view/core-state.js');
const paneState = await web('doc/view/pane-state.js');
const coreView = await web('doc/view/core-view.js');
const paneView = await web('doc/view/pane-view.js');
const { createElement } = await import('react');
const render = await serverRenderer();

test('core-state / pane-state：渲染层登记表与仓库初值', () => {
  assert.equal(typeof state.docShellApi.flush, 'function');
  assert.equal(typeof paneState.docOpenApi.flush, 'function');
  const s = paneState.docOpenStore.get();
  assert.deepEqual(s.recents, []);
  assert.equal(s.note, paneState.OPEN_NOTE);
  assert.equal(s.noteWarn, false);
  assert.equal(s.hot, false);
});

test('DocShell SSR：默认快照——顶栏 / 查找条隐藏 / 说明条隐藏 / 内容区容器 / 缩放浮层', () => {
  const html = render(createElement(coreView.DocShell, {
    store: mk({ path: 'D:/a/b.md', title: 'b.md', nameFlash: '', pos: '', findOpen: false, findN: '', note: null, zoomPct: 100, zoomOn: false }),
    ctl: {},
  }));
  assert.match(html, /class="dv-root"/);
  assert.match(html, /class="dv-name" title="D:\/a\/b\.md">b\.md</);
  assert.match(html, /class="dv-pos"><\/span>/);
  assert.match(html, /class="dv-find-wrap" hidden=""/);
  assert.match(html, /<input class="dv-find" type="search" placeholder="查找" spellcheck="false"\/>/i, '查找框属性齐全（HTML 里属性名大小写与拼写）');
  assert.match(html, /class="btn ghost dv-find-prev" title="上一个（Shift\+Enter）">上</);
  assert.match(html, /class="btn ghost dv-find-next" title="下一个（Enter）">下</);
  assert.match(html, /class="btn ghost dv-find-btn" title="面板内查找">查找</);
  assert.match(html, /class="btn ghost dv-open-tab" title="在主界面标签页打开（唯一的编辑入口在那里）">在主界面打开</);
  assert.match(html, /class="dv-note" hidden=""/);
  assert.match(html, /class="dv-body"><\/div>/);
  assert.match(html, /class="dv-zoom-toast">100%</);
  assert.doesNotMatch(html, /dv-zoom-toast on/, '默认不亮');
});

test('DocShell SSR：受控项——位置 / 查找计数 / 打开查找 / 说明条 / 复制路径闪烁 / 缩放提示点亮', () => {
  const html = render(createElement(coreView.DocShell, {
    store: mk({ path: 'D:/a/b.pdf', title: 'b.pdf', nameFlash: '已复制路径', pos: '第 2 页，共 9 页',
      findOpen: true, findN: '1/3', note: { text: '看这里 <x>' }, zoomPct: 120, zoomOn: true }),
    ctl: {},
  }));
  assert.match(html, /class="dv-name" title="D:\/a\/b\.pdf">已复制路径</, '闪烁文字替代文件名');
  assert.match(html, /class="dv-pos">第 2 页，共 9 页</);
  assert.doesNotMatch(html, /class="dv-find-wrap" hidden=""/, '查找条已展开');
  assert.match(html, /class="dv-find-n">1\/3</);
  assert.doesNotMatch(html, /class="dv-note" hidden=""/, '说明条可见');
  assert.match(html, /class="dv-note-t">看这里 &lt;x&gt;</);
  assert.match(html, /class="dv-note-x" title="关闭说明">✕</);
  assert.match(html, /class="dv-zoom-toast on">120%/);
});

test('DocShell 渲染层约束：交互交回 ctl，不写 innerHTML 拼壳', () => {
  const src = read('doc/view/core-view.jsx');
  for (const cb of ['ctl.copyPath()', 'ctl.toggleFind()', 'ctl.findInput(', 'ctl.findStep(', 'ctl.findEsc()',
    'ctl.findNext()', 'ctl.findPrev()', 'ctl.openMain()', 'ctl.closeNote()']) {
    assert.ok(src.includes(cb), '缺回调 ' + cb);
  }
  assert.ok(src.includes('onKeyDown'), '查找框回车 / Esc 走受控键盘事件');
  assert.equal(src.includes('dangerouslySetInnerHTML'), false, '壳体不注入 HTML');
  assert.match(src, /export function mountDocShell/);
  assert.match(read('doc/view/core-state.js'), /mountShell: null/);
});

test('DocOpenPane SSR：默认快照——按钮 / 提示 / 拖放区 / 最近列表隐藏 / 说明条', () => {
  const html = render(createElement(paneView.DocOpenPane, {
    store: mk({ recents: [], note: paneState.OPEN_NOTE, noteWarn: false, hot: false }),
    ctl: {},
  }));
  assert.match(html, /class="hg-docopen-pane"/);
  assert.match(html, /class="dv-open-pick" data-dv-pick=""/);
  assert.match(html, /class="dv-open-pick-t">选择文件…</);
  assert.match(html, /class="dv-open-hint">支持 Word、PDF、Excel、PowerPoint、Markdown、文本（txt \/ json）与常见图片；也可以把文件直接拖到这里</);
  assert.match(html, /class="dv-open-drop" data-dv-drop=""/);
  assert.match(html, /class="dv-open-drop-t">拖放文件到此处</);
  assert.match(html, /class="dv-open-sec" data-dv-recent-sec="" hidden=""/);
  assert.match(html, /class="dv-open-note">打开后文档会出现在右侧标签里，AI 也能直接读取它的内容。</);
});

test('DocOpenPane SSR：最近列表行 / 拖放高亮 / 说明条警示态', () => {
  const html = render(createElement(paneView.DocOpenPane, {
    store: mk({ recents: [{ path: 'D:/w/a b.md', name: 'a b.md', kind: 'md' }, { path: 'D:/w/c.pdf', name: 'c.pdf', kind: 'pdf' }],
      note: '打开失败：x', noteWarn: true, hot: true }),
    ctl: {},
  }));
  assert.doesNotMatch(html, /class="dv-open-sec" data-dv-recent-sec="" hidden=""/, '有最近项时列表可见');
  assert.match(html, /data-dv-path="D%3A%2Fw%2Fa%20b.md" title="D:\/w\/a b\.md"/);
  assert.match(html, /class="dv-open-row-n">a b\.md</);
  assert.match(html, /class="dv-open-row-k">md</);
  assert.match(html, /class="dv-open-row-k">pdf</);
  assert.equal((html.match(/class="dv-open-row"/g) || []).length, 2);
  assert.match(html, /class="dv-open-drop hot"/);
  assert.match(html, /class="dv-open-note warn">打开失败：x</);
});

test('DocOpenPane 渲染层约束：不写 innerHTML 拼壳，图标走 ICO16；控制器清掉了旧骨架串', async () => {
  // 行为断言：渲染结果里图标是内联 SVG（来自 ICO16），不是空标签
  const { ICO16 } = await web('core/icons.js');
  const html = render(createElement(paneView.DocOpenPane, {
    store: mk({ recents: [], note: paneState.OPEN_NOTE, noteWarn: false, hot: false }),
    ctl: {},
  }));
  assert.ok(ICO16.folderOpen && ICO16.folderOpen.includes('<svg'), 'ICO16.folderOpen 是 SVG 串');
  assert.ok(html.includes(ICO16.folderOpen), '图标经 dangerouslySetInnerHTML 注入渲染结果');
  assert.ok(html.includes(ICO16.file), '文件图标经 dangerouslySetInnerHTML 注入渲染结果');
  const src = read('doc/view/pane-view.jsx');
  // 图标对象按字符串缓存成模块常量（React 按引用比较，避免重渲染重建 SVG）
  assert.match(src, /const _icoObj = new Map\(\)/, '图标对象按字符串缓存成常量');
  const ctl = read('doc/view/harness-pane.js');
  assert.equal(/_SKELETON/.test(ctl), false, '旧 innerHTML 骨架串已退役');
  assert.match(ctl, /import \{[^}]*docOpenStore[^}]*\} from '\.\/pane-state\.js';/);
  assert.match(ctl, /import '\.\/pane-view\.js';/);
  assert.match(ctl, /docOpenApi\.mount\(host, docOpenStore, ctl\)/);
  assert.match(ctl, /docOpenApi\.flush\(\(\) => docOpenStore\.set\(\{ recents \}\)\)/);
  assert.equal(/sc\.querySelector\('\[data-dv-pick\]'\)/.test(ctl), false, '选择文件按钮不再手绑 DOM onclick');
  assert.equal(/box\.innerHTML = _recentDocs\.map/.test(ctl), false, '最近列表不再手拼 innerHTML');
});

test('core.js 控制器约束：壳挂 React 根；滚动合帧 rafSlot；变更轮询走 poller（不再原生 setInterval）', () => {
  const src = read('doc/view/core.js');
  assert.match(src, /import \{ poller \} from '\.\.\/\.\.\/core\/poll\.js';/);
  assert.match(src, /import \{ rafSlot \} from '\.\.\/\.\.\/core\/raf\.js';/);
  assert.match(src, /import \{ timeout \} from '\.\.\/\.\.\/core\/timers\.js';/);
  assert.match(src, /import \{ createStore \} from '\.\.\/\.\.\/core\/store\.js';/);
  assert.match(src, /import '\.\/core-view\.js';/);
  assert.match(src, /docShellApi\.mountShell\(this\.container, this\._store, ctl\)/);
  assert.match(src, /_posSlot = rafSlot\(\(\) => this\._updatePos\(\), this\._signal\)/);
  assert.match(src, /this\._poller = poller\(\(\) => this\._pollOnce\(\), \{/);
  assert.match(src, /visible: \(\) => !this\._destroyed && this\._active && document\.visibilityState !== 'hidden'/);
  assert.match(src, /signal: this\._signal/);
  assert.equal(/setInterval\s*\(/.test(src), false, '原生周期定时器已换成 poller');
  assert.equal(/const root = document\.createElement\('div'\);\n    root\.className = 'dv-root';/.test(src), false, '旧 innerHTML 骨架已退役');
  assert.ok(src.includes("if (this.kind === 'xlsx') return;"), 'Ctrl+滚轮排除 xlsx 保留');
  assert.ok(src.includes('_ac.abort()'), 'destroy 时作废实例销毁信号');
  assert.ok(src.includes("if (!shell) throw new Error('[docview] 面板壳渲染层未挂载');"), '渲染层缺失显报，不静默空转');
  assert.match(read('doc/view/markdown.js'), /inst\.setNote\(msg, 3000\)/, '说明条走实例 setNote');
});
