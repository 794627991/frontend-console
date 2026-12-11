// 标签栏右上的「全部标签」按钮（core/tabs.js 的 checkOverflow）：什么时候显示、上面的数字是什么、
// 内容什么时候重写；以及右缘三个按钮（工具面板、网页收藏夹、全部标签）的尺寸与住处。
//
// 用户拍板「平铺模式反而没有红框的下拉，然后该下拉明显大小和另外两个不一致」：原先它只在标签栏
// 溢出、或抽屉模式下才显示，内容是「⋮ 数字」的文字——高度比旁边两个装 SVG 的矮、宽度还随位数变。
// 三个按钮住进同一个贴右容器是顺着这条查出来的：各自贴右的话互不推让，标签一多就叠成一摞。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { cut, mutant, readWeb, run } from './helpers/async-rig.mjs';
import { projectRoot } from './helpers/load-web.mjs';

const TABS = readWeb('core/tabs.js');
const CSS = fs.readFileSync(path.join(projectRoot, 'web', 'style', 'base.css'), 'utf8');
const HTML = fs.readFileSync(path.join(projectRoot, 'web', 'index.html'), 'utf8');

/** 假按钮：记下每次往里写文字的次数（内容重写会让正按着的那一下 click 丢掉）。 */
function mkButton() {
  const b = { style: {}, title: '所有标签页', textContent: '⋮', textWrites: 0 };
  Object.defineProperty(b, 'textContent', {
    set: (v) => { b.textWrites++; b._text = v; }, get: () => b._text, configurable: true,
  });
  return b;
}

/** 真跑 checkOverflow（连同它取按钮文字的 _tabOverflowLabel）：连接表、按钮、平铺模式下一个
 *  标签都放得下的标签栏。 */
function rig(src, mode = 'flat') {
  const btn = mkButton();
  const connections = {};
  const check = run(cut(src, 'function _tabOverflowLabel(count) {', '\n}\n') + '\n' +
    cut(src, 'function checkOverflow() {', '\n  }\n'), {
    btn, connections, _tabMode: mode,
    tabsEl: { scrollWidth: 100, clientWidth: 800, querySelectorAll: () => [] },
    document: { createElement: () => { throw new Error('这一版不该造元素'); } },
  }, 'return checkOverflow;');
  return { check, btn, connections };
}
const open = (r, n) => { for (let i = 0; i < n; i++) r.connections['p' + i] = { tab: {} }; };

test('「全部标签」：一个标签都没有时不显示；有标签就显示，数字是打开的标签数', () => {
  const r = rig(TABS);
  r.check();
  assert.equal(r.btn.style.display, 'none', '空标签栏：没有东西可列');
  open(r, 3);
  r.check();
  assert.equal(r.btn.style.display, '', '显示出来');
  assert.equal(r.btn.textContent, '⋮ 3');
  assert.equal(r.btn.title, '所有标签页（3）');
  r.connections.p1 = null;                             // 关掉一个：出册是把连接置空
  r.check();
  assert.equal(r.btn.textContent, '⋮ 2', '数字跟着变');
  assert.equal(r.btn.title, '所有标签页（2）');
});

test('「全部标签」：平铺模式下标签都放得下也显示——它就是「全部标签」的入口，不只是溢出时的兜底', () => {
  const r = rig(TABS, 'flat');                          // 标签栏 800 宽、内容 100：没有溢出
  open(r, 1);
  r.check();
  assert.equal(r.btn.style.display, '', '平铺模式同样显示');
  const d = rig(TABS, 'drawer');
  open(d, 1);
  d.check();
  assert.equal(d.btn.style.display, '', '抽屉模式照旧');
});

test('「全部标签」：数字没变就不重写内容——正按着按钮的那一下赶上定时重写，click 就丢了', () => {
  const r = rig(TABS);
  open(r, 2);
  r.check();
  assert.equal(r.btn.textWrites, 1, '第一次写了一份');
  r.check(); r.check(); r.check();
  assert.equal(r.btn.textWrites, 1, '数字没变：一下都没再写');
  open(r, 3);
  r.check();
  assert.equal(r.btn.textWrites, 2, '数字变了才重写');
});

test('「全部标签」：数字过百封在 99——按钮宽度是定死的，三位数贴着边框；确切的数目在 title 里', () => {
  const r = rig(TABS);
  open(r, 99);
  r.check();
  assert.equal(r.btn.textContent, '⋮ 99', '刚好九十九个：照实写');
  open(r, 100);
  r.check();
  assert.equal(r.btn.textContent, '⋮ 99', '一百个：封顶');
  assert.equal(r.btn.title, '所有标签页（100）');
  open(r, 1200);
  r.check();
  assert.equal(r.btn.textContent, '⋮ 99');
  assert.equal(r.btn.title, '所有标签页（1200）');
});

test('对照（变异）：平铺模式只在标签栏溢出时才显示——标签都放得下就没有这个下拉', () => {
  const bad = mutant(TABS, "    btn.style.display = count > 0 ? '' : 'none';",
    "    btn.style.display = (tabsEl.scrollWidth > tabsEl.clientWidth) || (_tabMode === 'drawer' && count > 0) ? '' : 'none';");
  const r = rig(bad, 'flat');
  open(r, 2);
  r.check();
  assert.equal(r.btn.style.display, 'none', '变异体：平铺模式下看不到「全部标签」');
});

test('对照（变异）：每次都重写内容', () => {
  const bad = mutant(TABS, '    if (btn._count === count) return;', '');
  const r = rig(bad);
  open(r, 2);
  r.check();
  assert.equal(r.btn.textWrites, 1);
  r.check(); r.check();
  assert.equal(r.btn.textWrites, 3, '变异体：数字没变也重写');
});

test('对照（变异）：数字照实写——三四位数把定宽的按钮撑破', () => {
  const bad = mutant(TABS, "'⋮ ' + (count > 99 ? 99 : count)", "'⋮ ' + count");
  const r = rig(bad);
  open(r, 1200);
  r.check();
  assert.equal(r.btn.textContent, '⋮ 1200', '变异体：照实写了四位数');
});

// ---- 尺寸与住处：三个按钮同出一条规则（读真实的样式表与页面标记） ----

const BTN_RULE = /(?:^|\n)\.tab-overflow-btn \{[\s\S]*?\n?\}/;
const PINNED = /position: sticky; right: 0/g;

test('三个按钮同一个尺寸：工具面板、网页收藏夹、全部标签共用一条规则，宽高写死、内容居中，自己不贴右', () => {
  const rule = (CSS.match(BTN_RULE) || [''])[0];
  assert.doesNotMatch(rule, /padding: 3px 8px/, '按内容撑开的内边距不许回来');
  assert.match(rule, /display: inline-flex; align-items: center; justify-content: center;/,
    '不定尺寸的话，装 SVG 的两个与装文字的那个各按内容撑开');
  assert.match(rule, /width: 34px; height: 27px;/, '宽高写死');
  assert.doesNotMatch(rule, /position: sticky/, '按钮自己钉右缘就会和左邻叠在一起');
  for (const id of ['aiPanelBtn', 'tabFavBtn', 'tabOverflowBtn']) {
    assert.ok(HTML.includes('<button class="tab-overflow-btn" id="' + id + '"'), id + ' 用的是同一个类');
  }
});

test('右缘三个按钮住在同一个贴右容器里：全工程钉右缘的只有它，带着不透明的底', () => {
  // 标签多到溢出时，被裁的标签从这个容器下面过去；组员各自贴右的话互不推让，会叠成一摞
  assert.equal((CSS.match(PINNED) || []).length, 1, '钉右缘的规则只许有一条');
  const box = cut(CSS, '.tab-bar-actions { position: sticky; right: 0; z-index: 5;', 'rgba(0,0,0,.45); }');
  assert.match(box, /background: var\(--bg-panel\)/, '底不透明才遮得住被裁的标签');
  assert.match(CSS, /\.tabs\.drawer-mode \.tab-bar-actions \{ position: static; box-shadow: none;/,
    '抽屉模式下整组不再钉');
  assert.equal(insideGroup(HTML), true, '三个按钮都在 .tab-bar-actions 里');
});

/** 标签栏那一段标记里，三个按钮是不是都住在 .tab-bar-actions 的开闭标签之间——容器之外
 *  一个按钮都不许有（往组里加第四个不算坏，只要还住在里面）。 */
function insideGroup(html) {
  const seg = cut(html, '<div class="tabs" id="tabs">', '<div class="term-area"');
  const openAt = seg.indexOf('<div class="tab-bar-actions">');
  const closeAt = seg.indexOf('</div>', openAt);
  if (openAt < 0 || closeAt < 0) return false;
  if (/<button/.test(seg.slice(0, openAt) + seg.slice(closeAt))) return false;
  return ['aiPanelBtn', 'tabFavBtn', 'tabOverflowBtn'].every(id => {
    const p = seg.indexOf('<button class="tab-overflow-btn" id="' + id + '"');
    return p > openAt && p < closeAt;
  });
}

test('对照（变异）：按钮搬回容器外——各自贴右，溢出时叠成一摞', () => {
  const moved = mutant(HTML, '<div class="tab-bar-actions">\n        <button',
    '<div class="tab-bar-actions"></div>\n        <button');
  const closed = mutant(moved, '⋮</button>\n      </div>', '⋮</button>');
  assert.equal(insideGroup(closed), false, '变异体：按钮不在容器里');
  const pinned = mutant(CSS, '\n.tab-overflow-btn {\n  background: var(--bg-panel);',
    '\n.tab-overflow-btn { position: sticky; right: 0; z-index: 5;\n  background: var(--bg-panel);');
  assert.equal((pinned.match(PINNED) || []).length, 2, '变异体：按钮自己又钉右缘了');
  assert.match(pinned.match(BTN_RULE)[0], /position: sticky/, '变异体：按钮规则里多了贴右');
});
