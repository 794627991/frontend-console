// 其余面板接入公共拖动器的接线（第二批）：编辑器查找分栏、Markdown 分栏、串口搜索分栏、
// 侧栏分隔条、后端日志浮动面板、TFTP 面板分隔条，以及四条关闭链怎么收口。
//
// 每处都是把那个函数从真实的源码里切出来，配上真的拖动器（core/drag.js、core/splitter.js
// 经 helpers/load-web.mjs 加载）与假宿主真跑——守的是各处自己的几何与判定；怎么拖（合帧、
// 死区、四条收尾路）由 drag.test.mjs 守。每条关键行为带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { ev, install, liveDragListeners, Target } from './helpers/fake-dom.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, rel), 'utf8');
const ED = read('web/js/editor/editor.js');
const SEARCH = read('web/js/term/search.js');
const SBRES = read('web/js/term/sidebar-resize.js');
const BLOG = read('web/js/core/backend-log.js');
const TFTP = read('web/js/net/tftp-ctl.js');
const SHELL = read('web/js/harness/shell.js');
const SIDEBAR = read('web/js/term/sidebar.jsx');
const TCORE = read('web/js/term/terminal-core.js');
const { dragable } = await web('core/drag.js');
const { vSplitter } = await web('core/splitter.js');

/** 从函数头切到同一个缩进的右花括号。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`), b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, '源码里找不到标记段 <' + tag + '>');
  return src.slice(a, b);
}
/** 变异对照：没换到就是测试自己失效了。 */
const mutateSrc = (src, from, to) => {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
};
const mkHandle = () => { const el = new Target(); el.style = {}; el.setPointerCapture = () => {}; return el; };
const down = (el, x, y, more = {}) => el.fire('pointerdown', ev({ clientX: x, clientY: y, button: 0, pointerId: 1, ...more }));
const up = (w) => w.doc.fire('pointerup', ev({}));
/** 按下 → 拖到 (x1, y1) → 跑掉排着的那一帧（不松手）。 */
const drag = (w, el, x0, y0, x1, y1, more = {}) => {
  down(el, x0, y0, more);
  w.doc.fire('pointermove', ev({ clientX: x1, clientY: y1 }));
  w.flush();
};
const onButton = { closest: () => ({}) };            // 「按在把手里的按钮上」的那个 target
const onBlank = { closest: () => null };
const world = (t) => { const w = install(); t.after(() => w.restore()); return w; };

// ---- 编辑器查找分栏、串口搜索分栏：同一种几何，直接用纵向分隔条 ----

function vSplitWorld(t, src, name, extra = {}) {
  const w = world(t);
  const ac = new AbortController();
  const h = mkHandle();
  const pane = { style: {}, offsetHeight: 300 };
  const conn = { ...extra, termSearchPane: pane,
    wrap: { clientHeight: 800, querySelector: (sel) => (sel.endsWith('splitter') ? h : pane) } };
  new Function('vSplitter', 'tabSignal', 'conn', src + '\n' + name + '(conn);')(vSplitter, () => ac.signal, conn);
  return { ...w, h, pane, conn, ac };
}

test('编辑器查找分栏、串口搜索分栏：分隔条交给纵向分隔条、挂标签页的销毁信号；串口拖完重量一次尺寸', (t) => {
  const ED_FN = cutFn(ED, 'function initEdSplitter(conn)');
  const TM_FN = cutFn(SEARCH, 'function initTermSplitter(conn)');
  for (const [fn, name] of [[ED_FN, 'initEdSplitter'], [TM_FN, 'initTermSplitter']]) {
    assert.ok(!/document\.addEventListener\('(mousemove|mouseup)'/.test(fn), name + ' 不再手写拖动');
    assert.ok(fn.includes('signal: tabSignal(conn)'), name + ' 的分隔条挂在标签页的销毁信号上');
  }
  assert.match(ED, /import \{ vSplitter \} from '\.\.\/core\/splitter\.js';/);
  assert.match(SEARCH, /import \{ vSplitter \} from '\.\.\/core\/splitter\.js';/);

  const ed = vSplitWorld(t, ED_FN, 'initEdSplitter');
  drag(ed, ed.h, 5, 500, 5, 400);
  assert.equal(ed.pane.style.height, '400px', '编辑器查找分栏：往上拖 100，300 → 400');
  up(ed);
  ed.restore();

  let fits = 0;
  const tm = vSplitWorld(t, TM_FN, 'initTermSplitter', { fit: { fit: () => { fits++; } } });
  down(tm.h, 5, 500);
  up(tm);
  assert.equal(fits, 0, '高度没变：不用重量');
  drag(tm, tm.h, 5, 500, 5, 700);
  assert.equal(tm.pane.style.height, '100px', '串口搜索分栏：往下拖 200，钳在 60 到「宿主高减 100」之间');
  up(tm);
  assert.equal(fits, 1, '拖完终端重量一次尺寸');
  tm.ac.abort();
  assert.equal(tm.h.count('pointerdown') + tm.h.count('mousedown'), 0, '标签页作废：把手上的监听跟着摘');
  tm.restore();

  const loose = vSplitWorld(t, mutateSrc(ED_FN, ', { signal: tabSignal(conn) }', ''), 'initEdSplitter');
  loose.ac.abort();
  assert.equal(loose.h.count('pointerdown') + loose.h.count('mousedown'), 2, '变异体：信号作废了，把手上的监听还在');
});

// ---- Markdown 分栏 ----

function mdWorld(t, src) {
  const w = world(t);
  const h = mkHandle();
  const preview = { style: {}, getBoundingClientRect: () => ({ width: 500 }) };
  const main = { getBoundingClientRect: () => ({ width: 1200 }) };
  const wrap = { querySelector: (sel) => (sel === '.ed-md-splitter' ? h : sel === '.ed-md-preview' ? preview : main) };
  new Function('dragable', 'wrap', src + '\n_mdBindSplitter(wrap);')(dragable, wrap);
  return { ...w, h, preview };
}

test('Markdown 分栏：只看横向；预览列宽 = 拖动前的宽度减横向位移，钳在两列总宽的 15%~85%', (t) => {
  const FN = cutFn(ED, 'function _mdBindSplitter(wrap)');
  const w = mdWorld(t, FN);
  drag(w, w.h, 100, 100, 100, 400);
  assert.equal(w.frames.size, 0, '只看横向：竖着拖不算拖');
  up(w);
  drag(w, w.h, 100, 100, 0, 100);
  assert.equal(w.preview.style.width, '600px', '往左拖分隔条左移、预览变宽：拖动前的 500 + 100');
  assert.equal(w.preview.style.flexShrink, '0', '拖出来的宽度不许再被压缩');
  up(w);
  drag(w, w.h, 100, 100, -900, 100);
  assert.equal(w.preview.style.width, '1020px', '最宽到两列总宽的 85%（1200 × 0.85）');
  up(w);
  drag(w, w.h, 100, 100, 900, 100);
  assert.equal(w.preview.style.width, '180px', '最窄到两列总宽的 15%');
  up(w);
  assert.equal(liveDragListeners(w, w.h), 0, '松手后拖动监听全摘');
  w.restore();

  const bad = mdWorld(t, mutateSrc(FN, "startW - dx)) + 'px'", "startW + dx)) + 'px'"));
  drag(bad, bad.h, 100, 100, 0, 100);
  assert.equal(bad.preview.style.width, '400px', '变异体：方向反了，往左拖它往右');
  up(bad);
});

// ---- 侧栏分隔条 ----

test('侧栏分隔条：按在手柄按钮上不拖；拖完落盘，失焦 / Esc 也落盘；mini 态不落盘', (t) => {
  const a = SBRES.indexOf('  let startW = 0;');
  const b = SBRES.indexOf('\n  });\n', a);
  assert.ok(a >= 0 && b > a, 'sidebar-resize.js 里找不到拖动那一段');
  const CALL = SBRES.slice(a, b + '\n  });'.length);
  assert.match(SBRES, /import \{ dragable \} from '\.\.\/core\/drag\.js';/);
  const posts = [];
  const mk = (mini, call = CALL) => {
    const w = world(t);
    w.doc.body.classList = { contains: (c) => c === 'sb-mini' && !!mini };
    const bar = mkHandle();
    bar.classList = { add: (c) => { bar.cls = c; }, remove: () => { bar.cls = ''; } };
    const sb = { style: {} };
    Object.defineProperty(sb, 'offsetWidth', { get: () => parseFloat(sb.style.width) || 300 });
    new Function('dragable', 'bar', 'sb', 'apply', 'fetch', call)(
      dragable, bar, sb, (px) => { sb.style.width = px + 'px'; },
      (url, init) => { posts.push([url, JSON.parse(init.body)]); });
    return { ...w, bar, sb };
  };

  let w = mk(false);
  w.bar.fire('pointerdown', ev({ clientX: 300, clientY: 10, button: 0, pointerId: 1, target: onButton }));
  w.doc.fire('pointermove', ev({ clientX: 400, clientY: 10 }));
  assert.equal(w.frames.size, 0, '按在收放手柄上：不发起拖动（它自己有点击）');
  drag(w, w.bar, 300, 10, 450, 10, { target: onBlank });
  assert.equal(w.sb.style.width, '450px', '拖宽 150：侧栏 300 → 450');
  assert.equal(w.bar.cls, 'dragging', '拖动期间把手带着类');
  up(w);
  assert.equal(w.bar.cls, '');
  assert.deepEqual(posts, [['/api/theme', { sidebar_w: 450 }]], '松手落盘');
  posts.length = 0;
  drag(w, w.bar, 300, 10, 230, 10, { target: onBlank });     // 从上一轮的 450 再拖窄 70
  w.win.fire('blur', ev({}));
  assert.deepEqual(posts, [['/api/theme', { sidebar_w: 380 }]], '失焦收场：宽度照样落盘');
  w.restore();

  posts.length = 0;
  w = mk(true);
  drag(w, w.bar, 300, 10, 450, 10, { target: onBlank });
  up(w);
  assert.equal(posts.length, 0, 'mini 态拖不出视觉变化：不把 44 存进配置');
  w.restore();

  const SKIP = "    skip: (e) => !!(e.target.closest && e.target.closest('button')),   // 收放手柄是条里的按钮\n";
  const grabs = mk(false, mutateSrc(CALL, SKIP, ''));
  grabs.bar.fire('pointerdown', ev({ clientX: 300, clientY: 10, button: 0, pointerId: 1, target: onButton }));
  assert.equal(liveDragListeners(grabs, grabs.bar), 6, '变异体：按在手柄上也发起了拖动');
});

// ---- 后端日志浮动面板 ----

test('后端日志浮动面板：标题栏里的按钮与筛选框不拖；拖动钳在视口内；哪一路结束都落盘位置', (t) => {
  const FN = cutFn(BLOG, 'function makeDraggable(el)');
  assert.match(BLOG, /import \{ dragable \} from '\.\/drag\.js';/);
  const mk = (src = FN) => {
    const w = world(t);
    w.win.innerWidth = 1920; w.win.innerHeight = 1040;
    const head = mkHandle();
    let saved = 0;
    const el = { style: {}, offsetWidth: 400,
      getBoundingClientRect: () => ({ left: 100, top: 50, width: 400, height: 300 }),
      querySelector: (sel) => (sel === '.bl-head' ? head : null) };
    new Function('dragable', 'savePos', 'el', src + '\nmakeDraggable(el);')(dragable, () => { saved++; }, el);
    return { ...w, head, el, saved: () => saved };
  };
  const geometry = (w) => [w.el.style.left, w.el.style.top];

  let w = mk();
  assert.equal(w.head.style.cursor, 'move');
  const md = ev({ button: 0, target: onButton });
  w.head.fire('mousedown', md);
  w.head.fire('pointerdown', ev({ clientX: 10, clientY: 10, button: 0, pointerId: 1, target: onButton }));
  w.doc.fire('pointermove', ev({ clientX: 200, clientY: 200 }));
  assert.equal(md.prevented(), 0, '按在标题栏的按钮上：不拦默认动作（按钮要能点）');
  assert.equal(w.frames.size, 0, '按在按钮上不发起拖动');
  drag(w, w.head, 200, 200, 300, 250, { target: onBlank });
  assert.deepEqual([geometry(w), w.el.style.width, w.el.style.height], [['200px', '100px'], '400px', '300px'],
    '按下时先把当前几何固化，再按位移写（右 100、下 50）');
  up(w);
  assert.equal(w.saved(), 1, '松手落盘');
  drag(w, w.head, 200, 200, -5000, -5000, { target: onBlank });
  assert.deepEqual(geometry(w), ['-340px', '0px'], '左上：至少留 60 像素标题栏在视口里、顶边不出视口');
  up(w);
  drag(w, w.head, 200, 200, 5000, 5000, { target: onBlank });
  assert.deepEqual(geometry(w), ['1860px', '1000px'], '右下：留 60 / 40 像素在视口里');
  w.win.fire('blur', ev({}));
  assert.equal(w.saved(), 3, '窗口失焦收场：位置照样落盘');
  assert.equal(liveDragListeners(w, w.head), 0);
  w.restore();

  const SKIP = "      skip: (e) => !!(e.target.closest && e.target.closest('button, select')),   // 标题栏里的按钮与筛选框不拖\n";
  const grabs = mk(mutateSrc(FN, SKIP, ''));
  grabs.head.fire('pointerdown', ev({ clientX: 10, clientY: 10, button: 0, pointerId: 1, target: onButton }));
  assert.equal(liveDragListeners(grabs, grabs.head), 6, '变异体：按在按钮上也发起了拖动');
});

// ---- TFTP 面板分隔条 ----

test('TFTP 面板分隔条：上下限跟父容器走；拖到阈值以下预览贴标题栏、松手折叠；纯点击展开；失焦不作数', (t) => {
  const SEG = cutTag(TFTP, 'tftp-resize');
  const load = (src = SEG) => new Function('dragable', src + '\nreturn tftpDrag;')(dragable);
  const tftp = load();
  const mk = (bounds = [60, 900], collapsed = false, impl = tftp) => {
    const w = world(t);
    const calls = [];
    const resizer = mkHandle();
    const pane = { style: {}, offsetHeight: 300,
      querySelector: (sel) => (sel === '.tftp-head' ? { offsetHeight: 34 } : null) };
    let inside = collapsed;
    impl(resizer, pane, { bounds: () => bounds, isCollapsed: () => inside,
      setCollapsed: (on) => { calls.push(on ? '折叠' : '展开'); inside = on; },
      setDragging: (on) => calls.push(on ? '拖动开始' : '拖动结束'), save: () => calls.push('保存') });
    return { ...w, calls, resizer, pane };
  };
  const CALLS = ['拖动开始', '拖动结束'];

  let w = mk();
  drag(w, w.resizer, 5, 500, 5, 400);
  assert.equal(w.pane.style.height, '400px', '往上拖 100：300 → 400');
  up(w);
  assert.deepEqual(w.calls, [...CALLS, '保存'], '正常拖完：保存');
  w.restore();

  w = mk();
  drag(w, w.resizer, 5, 500, 5, -2000);
  assert.equal(w.pane.style.height, '900px', '不超过上限');
  up(w);
  w.restore();
  w = mk([200, 900]);                                // 下限高于折叠阈值时才钳得到下限
  drag(w, w.resizer, 5, 500, 5, 680);                // 拖到 120：过了阈值、不到下限
  assert.equal(w.pane.style.height, '200px', '不低于下限');
  up(w);
  w.restore();

  w = mk();
  drag(w, w.resizer, 5, 500, 5, 760);                // 拖到 40：低于 90 的阈值
  assert.equal(w.pane.style.height, '34px', '拖动中：预览贴标题栏（标题栏 34 像素）');
  up(w);
  assert.deepEqual(w.calls, [...CALLS, '折叠'], '松手：折叠，不保存');
  w.restore();

  w = mk([60, 900], true);
  down(w.resizer, 5, 500);
  up(w);
  assert.deepEqual(w.calls, [...CALLS, '展开'], '折叠态轻点分隔条 = 展开');
  w.restore();

  w = mk();
  down(w.resizer, 5, 500);
  up(w);
  assert.deepEqual(w.calls, CALLS, '展开态轻点：什么都不做');
  w.restore();

  w = mk(null);                                      // 父容器不可测
  drag(w, w.resizer, 5, 500, 5, 400);
  assert.equal(w.pane.style.height, undefined, '量不到上下限：这一帧跳过');
  up(w);
  w.restore();

  w = mk();
  drag(w, w.resizer, 5, 500, 5, 760);
  w.win.fire('blur', ev({}));
  assert.deepEqual(w.calls, CALLS, '失焦：这次拖动不作数（不折叠、不保存）');
  down(w.resizer, 5, 500, { button: 2 });
  w.doc.fire('pointermove', ev({ clientX: 5, clientY: 100 }));
  assert.equal(w.frames.size, 0, '只认主键');
  w.restore();

  // 对照（变异）三处，上面各有一条断言红
  w = mk([60, 900], false, load(mutateSrc(SEG, "if (reason !== 'up') return;", '')));
  drag(w, w.resizer, 5, 500, 5, 760);
  w.win.fire('blur', ev({}));
  assert.deepEqual(w.calls, [...CALLS, '折叠'], '变异体：失焦也把面板折叠了');
  w.restore();
  w = mk([60, 900], true, load(mutateSrc(SEG, 'if (!moved) {', 'if (false) {')));
  down(w.resizer, 5, 500);
  up(w);
  assert.deepEqual(w.calls, [...CALLS, '保存'], '变异体：轻点被当成拖动，折叠态点不出展开');
  w.restore();
  w = mk([60, 900], false, load(mutateSrc(SEG, 'if (raw < COLLAPSE_TH) {', 'if (false) {')));
  drag(w, w.resizer, 5, 500, 5, 760);
  assert.equal(w.pane.style.height, '60px', '变异体：拖到阈值以下不预览贴标题栏，只是钳到下限');
  up(w);
  assert.deepEqual(w.calls, [...CALLS, '保存'], '变异体：拖到底也不折叠');
});

// ---- 四条关闭链怎么收口 ----

test('四条关闭链：通知都在拆 DOM 之前，出册都走 removeConn；分隔条的监听不再手删', () => {
  const order = (fn, notify, teardown, what) => {
    const a = fn.indexOf(notify), b = fn.indexOf(teardown);
    assert.ok(a > 0 && b > a, '先通知、后拆 DOM（' + what + '）');
  };
  const ED_CLOSE = cutFn(ED, 'function _edCloseNow(conn)');
  order(ED_CLOSE, 'runTabDisposed(conn);', 'conn.wrap.remove()', '编辑器族');
  assert.ok(ED_CLOSE.includes('removeConn(conn);') && !/delete connections\[/.test(ED_CLOSE));
  const HG = cutFn(SHELL, 'function _harnessClose(portId)');
  order(HG, 'runTabDisposed(_hgConn);', '_hgConn.wrap.remove()', '会话页');
  assert.ok(HG.includes('removeConn(_hgConn);') && !/delete connections\[/.test(HG));
  const CC = cutFn(SIDEBAR, 'function closeConnection(portId)');
  order(CC, 'runTabDisposed(conn);', 'conn.wrap.remove()', '终端与面板的通用关闭');
  assert.ok(CC.includes('removeConn(conn);') && !/delete connections\[/.test(CC));

  assert.ok(!/_edSplitMove|_edSplitUp/.test(ED), '编辑器不再手删分隔条监听');
  assert.ok(!/termSplitMove|termSplitUp/.test(SIDEBAR) && !/termSplitMove|termSplitUp/.test(TCORE),
    '串口搜索分栏不再手删监听、不再留字段');
  for (const [name, src] of [['editor.js', ED], ['shell.js', SHELL], ['sidebar.js', SIDEBAR]]) {
    assert.match(src, /import \{[^}]*\bremoveConn\b[^}]*\} from '\.\.\/core\/tabs\.js';/, name + ' 的 removeConn 从 core/tabs.js 来');
  }
  // 对照：换回自己删连接表的项，上面那条断言就不是恒真
  assert.ok(CC.replace('removeConn(conn);', 'delete connections[portId];').includes('delete connections['));
});
