// AI 浏览器的视口预设与显示缩放（2026-12-01 用户需求：「zcode 的 AI 浏览器是自动缩放的，
// 但是我们的 AI 浏览器是整个铺开了」；用户定：默认 1280×720，缩放 = 适应窗口 / 平铺 /
// 百分比，地址栏下加「预设」「缩放」两个下拉，选择会记住）
//
// 做法同 doc-dispatch.test.mjs：从**真实的** ai-browser.js 里切出相关几段（常量、_S、
// _validView、_queueSync、_sync、_fit、两个下拉的绘制与偏好读写），放进 vm 上下文真的
// 执行，配最小的假 DOM。只依赖 Node 内置模块，不需要 node_modules，不落盘。
//
// 钉住的行为：
//   · 适应窗口：视口固定为预设尺寸，缩到刚好放进占位框（四周留 16、只缩不放），居中
//   · 平铺：网页视图 = 占位框，1:1
//   · 百分比：固定倍数，放得下时居中；放不下时贴左上角（超出部分被舞台裁掉）
//   · 两个下拉的选项、选中值；平铺时预设下拉禁用
//   · 偏好只读一次；形状不对的不用、不存
// CSS transform 对 <webview> 的显示 / 视口 / 点击映射是另在隔离的 Electron 45.4.1 上
// 实测的（见 AIBR_PRESETS 上面的注释），这里测不到，只钉样式里的几处关键写法。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/ai-browser.js'), 'utf8');
const CSS = fs.readFileSync(path.join(ROOT, 'web/style/harness.css'), 'utf8');

/** 从 `sig` 起，到 `close` 为止。 */
function cut(sig, close = '\n}\n') {
  const a = SRC.indexOf(sig);
  assert.ok(a >= 0, 'ai-browser.js 里找不到 ' + sig);
  return SRC.slice(a, SRC.indexOf(close, a) + close.length);
}

/** 单行的常量：从 `sig` 起到行尾（行尾带注释，不能按「分号加换行」找结尾）。 */
function cutLine(sig) {
  const a = SRC.indexOf(sig);
  assert.ok(a >= 0, 'ai-browser.js 里找不到 ' + sig);
  return SRC.slice(a, SRC.indexOf('\n', a) + 1);
}

const CODE = [
  cut('const AIBR_PRESETS = [', '\n];\n'),
  cutLine('const AIBR_ZOOMS = '),
  cutLine('const AIBR_PAD = '),
  cutLine('const AIBR_VIEW_MIN = '),
  cutLine('const AIBR_VIEW_LIMITS = '),
  cutLine('const AIBR_VIEW_DEFAULT = '),
  cut('const _S = {', '\n};\n'),
  cut('function _validView(v) {'),
  cut('function _queueSync() {'),
  cut('function _sync() {'),
  cut('function _fit(w, h) {'),
  cut('function _ensureOption(sel, value, label) {'),
  cut('function _paintViewbar() {'),
  cut('function _paintViewbar() {'),
  cut('function _afterViewChange() {'),
  cut('function _loadView() {'),
  cut('function _saveView() {'),
].join('\n');

/** 从 transform 里取出 [dx, dy, k]。 */
const TF = (t) => {
  const m = /^translate\(([-\d.e]+)px,([-\d.e]+)px\) scale\(([-\d.e]+)\)$/.exec(t);
  assert.ok(m, 'transform 的写法变了：' + t);
  return m.slice(1).map(Number);
};

function near(a, b, eps = 1e-9, msg = '') {
  assert.ok(Math.abs(a - b) < eps, msg || `${a} ≠ ${b}`);
}

/** vm 上下文里建的对象原型不同，deepStrictEqual 会因此失败——按内容比。 */
const sameJson = (a, b, msg) => assert.equal(JSON.stringify(a), JSON.stringify(b), msg);

function style() {
  const m = new Map();
  return Object.assign(Object.create(null), {
    setProperty(k, v) { m.set(k, String(v)); },
    removeProperty(k) { m.delete(k); },
    _vars: m,
  });
}
function el() { return { className: '', style: style(), isConnected: true, blurred: 0, blur() { this.blurred += 1; } }; }

/** 假 <select>：innerHTML 写入时重建 options；insertBefore 补的 option 也进 options（_ensureOption 用）。
 *  writes 记 innerHTML 被写的次数——同一节点重复绘制不该再写（会把用户正展开的原生下拉关掉）。 */
function select() {
  const s = el();
  let html = '';
  const opts = [];
  const parse = (h) => {
    opts.length = 0;
    for (const m of String(h).matchAll(/<option value="([^"]*)">([^<]*)<\/option>/g)) {
      opts.push({ value: m[1], textContent: m[2] });
    }
  };
  Object.defineProperties(s, {
    innerHTML: {
      get() { return html; },
      set(h) { html = String(h); parse(html); s.writes += 1; },
    },
    options: { get() { return opts; } },
    firstChild: { get() { return opts[0] || null; } },
  });
  s.writes = 0;
  s.value = '';
  s.disabled = false;
  s.querySelector = (q) => {
    const m = /^option\[value="([^"]*)"\]$/.exec(q);
    if (!m) return null;
    return opts.find((o) => o.value === m[1]) || null;
  };
  s.insertBefore = (o, ref) => {
    const i = ref ? opts.indexOf(ref) : -1;
    if (i < 0) opts.push(o); else opts.splice(i, 0, o);
    return o;
  };
  return s;
}

/** 搭一个舞台 + 占位框 + 两个下拉，返回可调的一组句柄。fetch 是记录桩。 */
function setup(rect, { reply } = {}) {
  const stage = el(), wv = el(), fx = el(), presetEl = select(), zoomEl = select();
  const slot = { isConnected: true };
  const setRect = (r) => { slot.getBoundingClientRect = () => r; };
  setRect(rect);
  let reaps = 0;
  const calls = [];
  const ctx = {
    requestAnimationFrame: (fn) => { ctx.__raf = fn; },
    _touchReap: () => { reaps += 1; },
    window: { addEventListener() {} },
    fetch: async (url, opt) => {
      calls.push({ url, method: (opt && opt.method) || 'GET', body: opt && opt.body ? JSON.parse(opt.body) : null });
      return { json: async () => (reply ? reply(url, opt) : {}) };
    },
  };
  vm.createContext(ctx);
  // _S 是 const（词法声明不成为上下文属性），要经全局对象取出来
  vm.runInContext(CODE + '\nglobalThis.__S = _S;', ctx);
  const S = ctx.__S;
  assert.ok(S && typeof S === 'object', '没取出 _S：切片的位置可能变了');
  Object.assign(S, { stage, wv, fx, slot, cursor: el(), presetEl, zoomEl });
  // 真实流程是 _queueSync() 登记一帧、下一帧跑 _sync；这里同步走完这两步
  const sync = () => { ctx._queueSync(); ctx.__raf(); };
  return { S, stage, wv, fx, slot, presetEl, zoomEl, setRect, ctx, sync, calls, reaps: () => reaps };
}

/** 把内联样式整理成普通对象（直接赋值的属性 + setProperty 的变量）。 */
function inline(st) {
  const out = {};
  for (const k of Object.keys(st)) out[k] = st[k];
  for (const [k, v] of st._vars) out[k] = v;
  return out;
}

// ---------------- 适应窗口（默认） ----------------

test('默认：1280×720 + 适应窗口；占位框 600×900 → 缩到 568 宽、居中', () => {
  const h = setup({ left: 300, top: 120, width: 600, height: 900 });
  h.sync();
  assert.deepEqual([h.S.view.mode, h.S.view.w, h.S.view.h], ['fit', 1280, 720]);
  assert.deepEqual([h.stage.style.left, h.stage.style.top, h.stage.style.width, h.stage.style.height],
    ['300px', '120px', '600px', '900px']);                 // 舞台 = 占位框
  assert.equal(h.wv.style.width, '1280px');                // 视口固定为预设尺寸
  assert.equal(h.wv.style.height, '720px');
  const [dx, dy, k] = TF(h.wv.style.transform);
  near(k, Math.min(1, (600 - 32) / 1280, (900 - 32) / 720));  // 四周留 16、只缩不放
  near(dx, (600 - 1280 * k) / 2);                             // 居中
  near(dy, (900 - 720 * k) / 2);
  near(dx, 16);                                              // 宽度方向刚好贴着 16 的留白
  assert.ok(dy > 200, '窄高的占位框：上下各留一大截');
  // 指示层与网页视图同尺寸同变换：坐标不用换算
  assert.equal(h.fx.style.width, '1280px');
  assert.equal(h.fx.style.height, '720px');
  assert.equal(h.fx.style.transform, h.wv.style.transform);
  const fx = inline(h.fx.style);
  near(Number(fx['--aibr-ik']) * k, 1);                      // 光标 / 涟漪的大小补回来
  assert.equal(fx.right, 'auto');
  assert.equal(fx.bottom, 'auto');
  near(h.S.scale, k);
});

test('占位框比视口大：不放大，1:1 居中', () => {
  const h = setup({ left: 0, top: 0, width: 2000, height: 1200 });
  h.sync();
  const [dx, dy, k] = TF(h.wv.style.transform);
  assert.equal(k, 1);
  assert.deepEqual([dx, dy], [360, 240]);                  // (2000-1280)/2, (1200-720)/2
});

test('占位框刚好比视口大 32（四周各 16）：缩放 1、位移各 16', () => {
  const h = setup({ left: 0, top: 0, width: 1312, height: 752 });
  h.sync();
  assert.deepEqual(TF(h.wv.style.transform), [16, 16, 1]);
});

test('极窄的占位框：缩放系数有下限，不会缩成 0', () => {
  const h = setup({ left: 0, top: 0, width: 24, height: 40 });
  h.sync();
  assert.equal(TF(h.wv.style.transform)[2], 0.05);
});

// ---------------- 平铺 ----------------

test('平铺：网页视图 = 占位框，1:1，不缩放', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.S.view = { ...h.S.view, mode: 'fill' };
  h.sync();
  assert.equal(h.wv.style.width, '600px');
  assert.equal(h.wv.style.height, '900px');
  assert.equal(h.wv.style.transform, '');
  assert.equal(h.fx.style.transform, '');
  assert.equal(inline(h.fx.style)['--aibr-ik'], '1');
  assert.equal(h.S.scale, 1);
});

// ---------------- 百分比 ----------------

test('百分比放不下时贴左上角（不把左上角的内容挤出去）；只有一个方向放不下时另一个方向仍居中', () => {
  // 2026-12-01 隔离 Electron 实测：原来一律居中裁切，150% 下左边被裁掉 660px，
  // 页面左上角的按钮点不到
  const a = setup({ left: 0, top: 0, width: 600, height: 900 });
  a.S.view = { mode: 100, w: 1280, h: 720 }; a.sync();      // 宽放不下（1280 > 600）、高放得下
  assert.deepEqual(TF(a.wv.style.transform), [0, 90, 1]);
  const b = setup({ left: 0, top: 0, width: 600, height: 900 });
  b.S.view = { mode: 150, w: 1280, h: 720 }; b.sync();     // 两个方向都放不下
  assert.deepEqual(TF(b.wv.style.transform), [0, 0, 1.5]);
  near(Number(inline(b.fx.style)['--aibr-ik']), 1 / 1.5);
  const c = setup({ left: 0, top: 0, width: 2000, height: 900 });
  c.S.view = { mode: 150, w: 1280, h: 720 }; c.sync();     // 宽放得下、高放不下
  assert.deepEqual(TF(c.wv.style.transform), [40, 0, 1.5]);
});

test('百分比放得下时居中：50% 在 800×900 的占位框里', () => {
  const h = setup({ left: 0, top: 0, width: 800, height: 900 });
  h.S.view = { mode: 50, w: 1280, h: 720 }; h.sync();
  assert.deepEqual(TF(h.wv.style.transform), [80, 270, 0.5]);
});

// ---------------- 预设 ----------------

test('预设切换到手机 390×844：窄高的占位框里放得下，1:1 居中', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.S.view = { mode: 'fit', w: 390, h: 844 }; h.sync();
  assert.equal(h.wv.style.width, '390px');
  assert.equal(h.wv.style.height, '844px');
  assert.deepEqual(TF(h.wv.style.transform), [105, 28, 1]);
});

test('预设清单：第一项是 AI 默认的 1280×720，其余与 ZCode 的设备预设相同尺寸', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.ctx._paintViewbar();
  const opts = [...h.presetEl.innerHTML.matchAll(/<option value="(\d+)x(\d+)">([^<]+)<\/option>/g)]
    .map((m) => [+m[1], +m[2], m[3]]);
  assert.deepEqual(opts, [
    [1280, 720, '桌面 1280×720'],
    [390, 844, '手机 390×844'],
    [834, 1112, '平板 834×1112'],
    [1440, 900, '大桌面 1440×900'],
    [1920, 1080, '宽屏 1920×1080'],
  ]);
});

test('各种占位框 × 各种预设与缩放：放得下时居中，放不下时贴左上；适应窗口不出占位框、不放大', () => {
  const views = [['fit', 1280, 720], ['fit', 390, 844], ['fit', 1440, 900], ['fit', 1920, 1080],
                 [75, 1280, 720], [100, 1280, 720], [200, 390, 844]];
  for (const [w, hgt] of [[360, 700], [480, 1000], [720, 500], [1280, 720], [2000, 1300]]) {
    for (const [mode, vw, vh] of views) {
      const h = setup({ left: 0, top: 0, width: w, height: hgt });
      h.S.view = { mode, w: vw, h: vh }; h.sync();
      const [dx, dy, k] = TF(h.wv.style.transform);
      const where = `${w}×${hgt} ${mode} ${vw}×${vh}`;
      const cx = (w - vw * k) / 2, cy = (hgt - vh * k) / 2;
      near(dx, Math.max(0, cx), 1e-6, where + '：水平位置不对');
      near(dy, Math.max(0, cy), 1e-6, where + '：垂直位置不对');
      assert.ok(dx >= 0 && dy >= 0, where + '：不该有负位移（左上角的内容会被挤出去）');
      if (mode === 'fit') {
        assert.ok(vw * k <= w - 32 + 1e-6 && vh * k <= hgt - 32 + 1e-6 && k <= 1,
          where + '：适应窗口却超出了占位框或放大了');
      }
    }
  }
});

test('拖动占位框：适应窗口跟着重算；视口尺寸不变（网页不重排）', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.sync();
  const k1 = h.S.scale;
  h.setRect({ left: 0, top: 0, width: 500, height: 900 });
  h.sync();
  assert.ok(h.S.scale < k1);
  assert.equal(h.wv.style.width, '1280px');
  assert.equal(h.wv.style.height, '720px');
});

// ---------------- 转后台 ----------------

test('转后台：视口钉在预设尺寸（不是样式表的 1280×800）、不缩放；偏好保留', () => {
  // 2026-12-01 对抗审计 P1：原来清回样式表的固定 1280×800——用户选了手机预设
  // 后收起分屏，AI 的 click / screenshot 跑在用户没见过的桌面布局上（视口固定
  // 只在面板前台成立）。后台不显示给用户、不需要缩放，但布局尺寸必须=预设。
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.S.view = { mode: 150, w: 390, h: 844 };
  h.sync();
  h.setRect({ left: 0, top: 0, width: 0, height: 0 });       // 窗格关了
  h.sync();
  assert.equal(h.stage.className, 'hg-aibr-stage hg-aibr-bg');
  assert.equal(h.stage.style.width, '');
  assert.equal(h.wv.style.width, '390px');
  assert.equal(h.wv.style.height, '844px');
  assert.equal(h.wv.style.transform, '');
  assert.equal(h.fx.style.width, '390px');
  assert.equal(h.fx.style.height, '844px');
  assert.equal(inline(h.fx.style)['--aibr-ik'], '1');
  assert.equal(h.S.scale, 1);
  assert.equal(h.wv.blurred, 1);
  sameJson(h.S.view, { mode: 150, w: 390, h: 844 }, '偏好不受影响');
});

test('后台 → 前台往返：按当前偏好重新写回尺寸与缩放', () => {
  const h = setup({ left: 10, top: 20, width: 600, height: 900 });
  h.S.view = { mode: 'fit', w: 1280, h: 720 };
  h.sync();
  const before = h.wv.style.transform;
  h.setRect({ left: 0, top: 0, width: 0, height: 0 }); h.sync();       // 转后台
  assert.equal(h.wv.style.width, '1280px');
  assert.equal(h.wv.style.transform, '');
  h.setRect({ left: 10, top: 20, width: 600, height: 900 }); h.sync(); // 回前台
  assert.equal(h.wv.style.width, '1280px');
  assert.equal(h.wv.style.height, '720px');
  assert.equal(h.wv.style.transform, before);
  assert.equal(h.fx.style.transform, before);
});

test('舞台还没建（没有 webview）时对齐不报错', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.S.wv = null; h.S.fx = null;
  assert.doesNotThrow(() => h.sync());
  assert.equal(h.stage.style.width, '600px');
});

// ---------------- 两个下拉 ----------------

test('下拉：预设按宽高选中；缩放按方式选中；平铺时预设禁用', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.ctx._paintViewbar();
  assert.equal(h.presetEl.value, '1280x720');
  assert.equal(h.presetEl.disabled, false);
  assert.equal(h.zoomEl.value, 'fit');
  assert.deepEqual(
    [...h.zoomEl.innerHTML.matchAll(/<option value="([^"]+)">([^<]+)<\/option>/g)].map((m) => [m[1], m[2]]),
    [['fit', '适应窗口'], ['fill', '平铺'], ['50', '50%'], ['75', '75%'], ['100', '100%'],
     ['125', '125%'], ['150', '150%'], ['200', '200%']]);
  h.S.view = { mode: 'fill', w: 390, h: 844 };
  h.ctx._paintViewbar();
  assert.equal(h.presetEl.value, '390x844');
  assert.equal(h.presetEl.disabled, true);                   // 平铺时视口跟随分屏
  assert.equal(h.zoomEl.value, 'fill');
  h.S.view = { mode: 75, w: 1440, h: 900 };
  h.ctx._paintViewbar();
  assert.equal(h.presetEl.disabled, false);
  assert.equal(h.presetEl.value, '1440x900');
  assert.equal(h.zoomEl.value, '75');
});

test('同一节点重复绘制不重写选项（AI 每步操作都会走 _paintViewbar，重写会关掉用户正展开的原生下拉）', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.ctx._paintViewbar();
  assert.equal(h.presetEl.options.length, 5);
  assert.equal(h.zoomEl.options.length, 8);
  const pw = h.presetEl.writes, zw = h.zoomEl.writes;
  h.ctx._paintViewbar();
  h.S.view = { mode: 50, w: 390, h: 844 };
  h.ctx._paintViewbar();
  assert.equal(h.presetEl.writes, pw, '预设下拉被重写了');
  assert.equal(h.zoomEl.writes, zw, '缩放下拉被重写了');
});

test('面板重建（换了一组新的 select）后选项齐全、选中正确——不能因为「建过一次」就留空', () => {
  // 回归（用户截图：预设只显示「1280×720」、缩放是空框）：切会话 / 关页签后分屏
  // body 被清场，_ensurePane 重建面板得到的是两个全新的空 select；若靠进程级
  // 标志记「选项建过了」，新节点就不再填——预设只被 _ensureOption 补出
  // 当前值那一个（没有「桌面」前缀），缩放没有百分比数字时什么也不补
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.ctx._paintViewbar();
  assert.equal(h.presetEl.options.length, 5);
  h.S.presetEl = select(); h.S.zoomEl = select();       // 模拟重建后的新节点
  h.S.view = { mode: 'fit', w: 1280, h: 720 };
  h.ctx._paintViewbar();
  assert.deepEqual(h.S.presetEl.options.map((o) => [o.value, o.textContent]), [
    ['1280x720', '桌面 1280×720'], ['390x844', '手机 390×844'], ['834x1112', '平板 834×1112'],
    ['1440x900', '大桌面 1440×900'], ['1920x1080', '宽屏 1920×1080']]);
  assert.equal(h.S.presetEl.value, '1280x720');
  assert.deepEqual(h.S.zoomEl.options.map((o) => o.value),
    ['fit', 'fill', '50', '75', '100', '125', '150', '200']);
  assert.equal(h.S.zoomEl.value, 'fit');
  // 新节点上重复绘制同样不再重写
  const w0 = h.S.presetEl.writes;
  h.ctx._paintViewbar();
  assert.equal(h.S.presetEl.writes, w0);
});

test('改了之后：重画下拉、排队对齐、存偏好', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.sync();
  const n = h.calls.length;
  h.S.view = { mode: 'fill', w: 1280, h: 720 };
  h.ctx._afterViewChange();
  assert.equal(h.presetEl.disabled, true);
  assert.equal(h.calls.length, n + 1);
  assert.deepEqual(h.calls[n], { url: '/api/theme', method: 'POST',
    body: { aibr_view: { mode: 'fill', w: 1280, h: 720 } } });
  assert.equal(typeof h.ctx.__raf, 'function');              // 对齐已排队
});

// ---------------- 偏好：校验、读取、保存 ----------------

test('形状校验：合法的三种方式；字符串、布尔、超范围、缺字段都不合法', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  const ok = h.ctx._validView;
  for (const v of [{ mode: 'fit', w: 1280, h: 720 }, { mode: 'fill', w: 390, h: 844 },
                   { mode: 50, w: 320, h: 3840 }, { mode: 300, w: 1920, h: 1080 }]) {
    assert.equal(ok(v), true, JSON.stringify(v));
  }
  for (const v of [null, 'fit', {}, { mode: 'fit' }, { mode: 'fit', w: 1280 },
                  { mode: '75', w: 1280, h: 720 }, { mode: true, w: 1280, h: 720 },
                  { mode: 49, w: 1280, h: 720 }, { mode: 301, w: 1280, h: 720 },
                  { mode: 75.5, w: 1280, h: 720 }, { mode: NaN, w: 1280, h: 720 },
                  { mode: 'fit', w: 319, h: 720 }, { mode: 'fit', w: 3841, h: 720 },
                  { mode: 'fit', w: '1280', h: 720 }, { mode: 'fit', w: 1280.5, h: 720 },
                  { mode: 'fit', w: 1280, h: true }]) {
    assert.equal(ok(v), false, JSON.stringify(v));
  }
});

test('读偏好：只读一次；合法的用上并重新对齐；形状不对的不用', async () => {
  const replies = [];
  const h = setup({ left: 0, top: 0, width: 600, height: 900 },
    { reply: () => replies.shift() });
  h.sync();
  const n = h.calls.length;
  replies.push({ ok: true, aibr_view: { mode: 100, w: 390, h: 844 } });
  h.ctx._loadView();
  assert.equal(h.calls[n].url, '/api/theme');
  await new Promise((r) => setTimeout(r, 0));
  sameJson(h.S.view, { mode: 100, w: 390, h: 844 });
  assert.equal(h.presetEl.value, '390x844');
  assert.equal(h.zoomEl.value, '100');
  assert.equal(typeof h.ctx.__raf, 'function');
  // 再调不重复读
  h.calls.length = 0;
  h.ctx._loadView();
  assert.equal(h.calls.length, 0);
  // 坏值：不动当前偏好。宽高要挑**预设里有的**——否则会被后面「宽高必须是预设之一」
  // 那一道挡回去，这里就考不到形状校验了
  for (const bad of [{ mode: '乱写', w: 390, h: 844 }, { mode: 75.5, w: 390, h: 844 },
                     { mode: 'fit', w: '390', h: 844 }, null]) {
    const g = setup({ left: 0, top: 0, width: 600, height: 900 },
      { reply: () => ({ ok: true, aibr_view: bad }) });
    g.ctx._loadView();
    await new Promise((r) => setTimeout(r, 0));
    sameJson(g.S.view, { mode: 'fit', w: 1280, h: 720 }, JSON.stringify(bad));
  }
});

test('读偏好：宽高不是预设之一的，回默认预设、缩放方式保留', async () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 },
    { reply: () => ({ ok: true, aibr_view: { mode: 150, w: 1000, h: 1000 } }) });
  h.ctx._loadView();
  await new Promise((r) => setTimeout(r, 0));
  sameJson(h.S.view, { mode: 150, w: 1280, h: 720 });
});

test('存偏好：形状不对的不发', () => {
  const h = setup({ left: 0, top: 0, width: 600, height: 900 });
  h.S.view = { mode: '乱写', w: 1280, h: 720 };
  h.ctx._saveView();
  assert.equal(h.calls.length, 0);
});

test('面板事件：预设按「宽x高」解析；缩放把 fit / fill 留作字符串、其余转数字', () => {
  // _ensurePane 依赖整套分屏 DOM，这里只钉事件处理的写法
  assert.ok(SRC.includes("const m = /^(\\d+)x(\\d+)$/.exec(_S.presetEl.value);"));
  assert.ok(SRC.includes("_S.view = { ..._S.view, w: +m[1], h: +m[2] };"));
  assert.ok(SRC.includes(
    "_S.view = { ..._S.view, mode: (z === 'fit' || z === 'fill') ? z : +z };"));
  assert.equal(SRC.split('_afterViewChange();').length - 1, 2, '两个下拉改完都要走 _afterViewChange');
  // 面板里有这两个下拉
  assert.ok(SRC.includes('<select class="hg-aibr-sel" data-aibr-preset'));
  assert.ok(SRC.includes('<select class="hg-aibr-sel" data-aibr-zoom'));
});

// ---------------- 样式 ----------------

test('样式：缩放原点、光标与涟漪的补偿、下拉的样式', () => {
  assert.ok(/\.hg-aibr-stage > webview \{[^}]*transform-origin: 0 0;/.test(CSS), 'webview 的缩放原点必须是左上角');
  assert.ok(/\.hg-aibr-fx \{[^}]*transform-origin: 0 0;/.test(CSS), '指示层的缩放原点必须是左上角');
  assert.ok(SRC.includes(
    "_S.cursor.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(var(--aibr-ik, 1))';"));
  assert.ok(CSS.includes('scale(calc(.4 * var(--aibr-ik, 1)))') && CSS.includes('scale(calc(5 * var(--aibr-ik, 1)))'),
    '涟漪的关键帧要乘 --aibr-ik');
  assert.ok(/\.hg-aibr-viewbar \{/.test(CSS) && /\.hg-aibr-sel:disabled \{/.test(CSS));
});
