// 设置页方案卡的模型表（web/js/sys/profile-models.js 的 <profile-models-rules> 段）
//
// 做法同 res-pick-rules.test.mjs：从真实的源码里按标记切出纯函数段，放进 vm 上下文真的
// 执行。只依赖 Node 内置模块，不写盘。
//
// 钉的是提交给后端之前那一步：窗口的写法认不认、哪一行有问题指不指得出来、默认模型落空
// 时取谁、识图三态怎么变成 true / false / null。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function cut(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}

// 设置页的窗口显示直接调 harness/base.js 的 _hgWinTag（全应用只有那一份实现），所以把
// 那边的 <model-pick-rules> 段也切进来，放进同一个 vm 上下文真的执行
const ctx = {};
vm.runInNewContext(cut(read('web/js/harness/base.js'), 'model-pick-rules') + '\n' +
                   cut(read('web/js/sys/profile-models.js'), 'profile-models-rules') +
                   '\nthis.R = { pmCollect, pmFmtWin, pmParseWin, _hgWinTag };', ctx);
const R = ctx.R;
// vm 上下文里造出来的对象原型不同，严格 deepEqual 会失败：比较前做一次 JSON 往返
const same = (x) => JSON.parse(JSON.stringify(x));

test('三个函数都在', () => {
  for (const k of ['pmCollect', 'pmFmtWin', 'pmParseWin']) assert.equal(typeof R[k], 'function', k);
});

test('窗口写法：tokens 整数、1M、256K、500K、1.5M、带下划线的千分位都认（简写按 1000 进位）', () => {
  assert.equal(R.pmParseWin('1048576'), 1048576);      // 纯数字照原样存
  assert.equal(R.pmParseWin('1M'), 1000000);
  assert.equal(R.pmParseWin('1m'), 1000000);
  assert.equal(R.pmParseWin('256K'), 256000);
  assert.equal(R.pmParseWin('500K'), 500000);
  assert.equal(R.pmParseWin('1.5M'), 1500000);
  assert.equal(R.pmParseWin('1_000_000'), 1000000);
  assert.equal(R.pmParseWin(' 200000 '), 200000);
  assert.equal(R.pmParseWin(262144), 262144);
});

test('窗口留空 = 未设置（0）；不认识的写法回 -1，不悄悄当成没填', () => {
  assert.equal(R.pmParseWin(''), 0);
  assert.equal(R.pmParseWin(null), 0);
  assert.equal(R.pmParseWin(undefined), 0);
  for (const bad of ['abc', '1MB', '256 kbps', '-5', '1.2.3', '很大', '1e6']) {
    assert.equal(R.pmParseWin(bad), -1, bad);
  }
});

test('窗口显示：按常规档位写，与会话卡是同一个标签（1000000 / 1024000 / 1048576 都是 1M）', () => {
  for (const n of [262144, 256000, 500000, 512000, 524288, 1000000, 1024000, 1048576, 200000, 204800, 786432]) {
    assert.equal(R.pmFmtWin(n), R._hgWinTag(n), 'n=' + n);
  }
  assert.equal(R.pmFmtWin(1000000), '1M');
  assert.equal(R.pmFmtWin(256000), '256K');
  assert.equal(R.pmFmtWin(0), '');
  assert.equal(R.pmFmtWin(null), '');
});

test('归过档的写法照字面读回去不是原来的数：所以窗口框没动的行沿用后端原值，不改写', () => {
  // 显示 1M 的原值有三种，照字面读只得到 1000000——没改过的行不能因此被存成别的数
  assert.notEqual(R.pmParseWin(R.pmFmtWin(1048576)), 1048576);
  for (const n of [1000000, 256000, 262144, 200000, 204800, 202752, 786432, 0]) {
    const row = { id: 'm', ctx: R.pmFmtWin(n), orig: n ? String(n) : '', vision: '', dflt: true };
    assert.equal(R.pmCollect('X', [row]).models[0].ctx, n, 'n=' + n);
  }
  // 原值自己就超过上限的存量行（老数据里有 1024000 / 1048576；后端现在给出来的都已压到
  // 上限）：没动也压到上限再提交，不报错——它实际就是按上限运行的
  for (const n of [1024000, 1048576, 1500000]) {
    const row = { id: 'm', ctx: R.pmFmtWin(n), orig: String(n), vision: '', dflt: true };
    const r = R.pmCollect('X', [row]);
    assert.equal(r.err, '', 'n=' + n);
    assert.equal(r.models[0].ctx, 1000000, 'n=' + n);
  }
  // 照着显示的样子重打一遍，保存后再打开看到的还是同一个标签
  for (const n of [1000000, 1024000, 1048576, 262144, 500000, 202752]) {
    assert.equal(R.pmFmtWin(R.pmParseWin(R.pmFmtWin(n))), R.pmFmtWin(n), 'n=' + n);
  }
});

test('窗口框改了就按写的算：盖掉原值；新加的行（没有原值）也一样', () => {
  const one = (r) => R.pmCollect('X', [Object.assign({ id: 'm', vision: '', dflt: true }, r)]).models[0].ctx;
  assert.equal(one({ ctx: '500K', orig: '1000000' }), 500000);     // 1M 的模型改成 500K
  assert.equal(one({ ctx: '1M', orig: '262144' }), 1000000);       // 256K 的模型改成 1M
  assert.equal(one({ ctx: '1M', orig: '' }), 1000000);
  assert.equal(one({ ctx: '1M' }), 1000000);
  assert.equal(one({ ctx: '', orig: '1000000' }), 0);              // 清空 = 未设置
});

test('正常的表：原样交给后端，默认模型 = 勾上的那一行', () => {
  const r = R.pmCollect('Kimi', [
    { id: 'kimi-k3', ctx: '1M', vision: 'yes', dflt: false },
    { id: ' kimi-k2.6 ', ctx: '256K', vision: '', dflt: true },
    { id: 'kimi-k3.1-pro', ctx: '', vision: 'no', dflt: false },
  ]);
  assert.equal(r.err, '');
  assert.equal(r.name, 'Kimi');
  assert.equal(r.default_model, 'kimi-k2.6');
  assert.deepEqual(same(r.models), [
    { id: 'kimi-k3', ctx: 1000000, vision: true },
    { id: 'kimi-k2.6', ctx: 256000, vision: null },      // 「未设置」= null = 交给自动判定
    { id: 'kimi-k3.1-pro', ctx: 0, vision: false },      // 窗口留空 = 0 = 未设置
  ]);
});

test('没勾默认、或勾的那一行被删了：取第一行，不让方案没有默认模型', () => {
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '', vision: '', dflt: false },
                                 { id: 'b', ctx: '', vision: '', dflt: false }]).default_model, 'a');
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '', vision: '', dflt: false }]).default_model, 'a');
});

test('哪一行有问题就指到哪一行：没填名字、重名、窗口写法不认识、窗口小得离谱', () => {
  let r = R.pmCollect('X', [{ id: 'a', ctx: '', vision: '', dflt: true }, { id: '  ', ctx: '', vision: '' }]);
  assert.ok(r.err.includes('第 2 行') && r.err.includes('模型名'), r.err);
  assert.equal(r.focus, 1);

  r = R.pmCollect('X', [{ id: 'a', ctx: '', vision: '' }, { id: 'A', ctx: '', vision: '' }]);
  assert.ok(r.err.includes('列了两次'), r.err);
  assert.equal(r.focus, 1);

  r = R.pmCollect('X', [{ id: 'a', ctx: '1MB', vision: '' }]);
  assert.ok(r.err.includes('写法不认识'), r.err);
  assert.equal(r.focus, 0);

  r = R.pmCollect('X', [{ id: 'a', ctx: '999', vision: '' }]);
  assert.ok(r.err.includes('太小'), r.err);
  assert.equal(r.focus, 0);
});

test('窗口不能超过 1M（1000000）：Claude Code 认的上限——超了在这一行就说原因、指到这一行', () => {
  // 1048576 是二进制 1M（ZCode 给 Kimi 标过）：CLI 实际按 1000000 运行，所以也不收
  for (const bad of ['1.5M', '1048576', '1000001', '2000000']) {
    const r = R.pmCollect('X', [{ id: 'a', ctx: '', vision: '', dflt: true }, { id: 'b', ctx: bad, vision: '' }]);
    assert.ok(r.err.includes('不能超过') && r.err.includes('b'), bad + ' → ' + r.err);
    assert.equal(r.focus, 1, bad);
  }
  // 上限本身可以填：简写与整数都行
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '1M', vision: '', dflt: true }]).models[0].ctx, 1000000);
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '1000000', vision: '', dflt: true }]).models[0].ctx, 1000000);
  // 解析函数照旧认各种写法（显示、读回原值都靠它）；拦超限的是 pmCollect
  assert.equal(R.pmParseWin('1.5M'), 1500000);
});

test('一行都没有：不能提交（方案的模型菜单里得有东西可选）', () => {
  const r = R.pmCollect('X', []);
  assert.ok(r.err.includes('至少留一个模型'), r.err);
  assert.deepEqual(same(r.models), []);
});

test('设置页确实在用这份规则、保存走方案模型表接口（不是另写一套）', () => {
  const s = read('web/js/sys/profile-models.js');
  assert.ok(s.indexOf('const body = pmCollect(p.name, _pmRead(host));') >= 0);
  assert.ok(s.indexOf("fetch('/api/claude/profiles/models', { method: 'POST',") >= 0);
  assert.ok(s.indexOf('JSON.stringify({ name: body.name, models: body.models, default_model: body.default_model })') >= 0);
  // 窗口框记着后端的原值：没动的行保存时沿用它（显示的 1M / 256K 是归过档的写法）
  assert.ok(s.indexOf('data-orig="${esc(_pmOrigStr(r.ctx))}"') >= 0);
  assert.ok(s.indexOf("orig: ctxEl.dataset.orig || ''") >= 0);
  assert.ok(s.indexOf('const keep = r.orig != null && r.orig !== \'\' && raw === pmFmtWin(Number(r.orig));') >= 0);
  // 保存成功后清掉表内容：设置页重渲时会把展开着的旧表原样插回来，不清的话原值还是保存前的数
  assert.ok(s.indexOf("host.innerHTML = '';\n      if (onSaved) onSaved();") >= 0, '保存成功后要先清掉表内容再通知设置页');
  const st = read('web/js/sys/settings.js');
  assert.ok(st.indexOf("import { mountProfileModels } from './profile-models.js';") >= 0);
  assert.ok(st.indexOf('mountProfileModels(box, p,') >= 0);
  assert.ok(st.indexOf("'设为默认'</button>") < 0 && st.indexOf("'设为默认'}</button>") >= 0);
  assert.ok(st.indexOf(">'应用'</button>") < 0, '方案卡的按钮应叫「设为默认」');
});

// 极简的元素替身：够 mountProfileModels 用——innerHTML 不解析、querySelector 按选择器惰性给
// 子元素、监听器按事件名记在元素自己身上（与真实 DOM 一样：清空 innerHTML 不会摘掉它们）
function el() {
  const kids = new Map();
  const e = {
    dataset: {}, value: '', checked: false, hidden: false, isConnected: true, html: '',
    ls: {}, children: [], focused: 0, parent: null,
    addEventListener(ev, fn) { (e.ls[ev] = e.ls[ev] || []).push(fn); },
    fire(ev, target) { for (const fn of e.ls[ev] || []) fn({ target: target || e }); },
    querySelector(sel) { if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); },
    querySelectorAll(sel) { assert.equal(sel, '[data-pm-i]'); return e.children.slice(); },
    focus() { e.focused++; },
    remove() { e.parent.children.splice(e.parent.children.indexOf(e), 1); e.isConnected = false; },
    insertAdjacentHTML(where) { assert.equal(where, 'beforeend'); const r = el(); r.parent = e; e.children.push(r); },
    get lastElementChild() { return e.children[e.children.length - 1]; },
    set innerHTML(h) { e.html = h; kids.clear(); },
    get innerHTML() { return e.html; },
  };
  return e;
}

test('监听器挂在每次挂载新建的表上：同一个 host 重挂不叠加，删掉默认行后剩下的行里默认不会空', () => {
  // 对抗审计（2026-12-06）FE-P2：保存成功后 host.innerHTML 清空、设置页重渲时又拿同一个
  // host 重挂。监听器原先挂在 host 上，每保存一次叠一套——点一下「删行」被处理多遍，
  // 剩下的行里默认单选钮就空了
  const src = read('web/js/sys/profile-models.js').replace(/^import .*$/gm, '').replace(/^export \{.*$/gm, '');
  assert.ok(src.indexOf('host.addEventListener(') < 0, '监听器不该挂在 host 上');
  const c = { esc: (s) => String(s == null ? '' : s), showBanner: (m) => assert.fail(m),
    _hgWinTag: (n) => (n ? String(n) : ''), fetch: async () => { throw new Error('不该联网'); } };
  vm.runInNewContext(src + '\nthis.mount = mountProfileModels;', c);
  const host = el();
  const p = { name: 'A 家', models: [{ id: 'a1', ctx: 1000000, vision: true, default: true },
                                    { id: 'a2', ctx: 256000 }, { id: 'a3', ctx: 200000 }] };
  let dirty = 0;
  c.mount(host, p, () => {}, () => { dirty++; });
  host.innerHTML = '';                       // 保存成功后…
  c.mount(host, p, () => {}, () => { dirty++; });   // …设置页重渲，拿同一个 host 重挂
  assert.equal((host.ls.click || []).length, 0, 'host 上不该有监听器');
  const table = host.querySelector('[data-pm-host]');
  assert.deepEqual(Object.keys(table.ls).sort(), ['change', 'click', 'input']);
  assert.equal(table.ls.click.length, 1);
  const rows = host.querySelector('[data-pm-rows]');
  // 初始行是按 innerHTML 的字符串渲染的，替身不解析 HTML：照方案的数据把三行摆出来
  p.models.forEach((m, i) => {
    const r = el();
    r.parent = rows;
    r.dataset.pmI = String(i);
    r.querySelector('[data-pm-id]').value = m.id;
    r.querySelector('[data-pm-ctx]').value = String(m.ctx);
    r.querySelector('[data-pm-ctx]').dataset.orig = String(m.ctx);
    r.querySelector('[data-pm-dflt]').checked = !!m.default;
    rows.children.push(r);
  });
  assert.equal(rows.children.length, 3);
  const clickDel = (row) => {                // 点这一行的「删行」按钮
    const btn = { closest: (sel) => (sel === '[data-pm-del]' ? btn : sel === '[data-pm-i]' ? row : null) };
    table.fire('click', btn);
  };
  // 点第一行（默认那一行）的「删行」：只处理一遍，默认落到下一行
  const row0 = rows.children[0];
  clickDel(row0);
  assert.equal(rows.children.length, 2);
  assert.equal(row0.isConnected, false);
  assert.deepEqual(rows.children.filter((r) => r.querySelector('[data-pm-dflt]').checked).map((r) => r.dataset.pmI), ['0']);
  assert.deepEqual(rows.children.map((r) => r.dataset.pmI), ['0', '1']);
  assert.equal(dirty, 1);
  // 只剩一行时点「删行」：清空而不是删掉，窗口框上记的原值一并抹掉
  clickDel(rows.children[0]);
  clickDel(rows.children[0]);
  assert.equal(rows.children.length, 1);
  const last = rows.children[0];
  assert.equal(last.querySelector('[data-pm-id]').value, '');
  assert.equal(last.querySelector('[data-pm-ctx]').dataset.orig, undefined);
  assert.equal(last.querySelector('[data-pm-id]').focused, 1);   // 光标放回模型名框
  table.fire('input');
  assert.equal(dirty, 4);
});

test('设置页同一时刻只展开一张模型表：点哪张都先把正展开的收起，有未保存的修改先问', async () => {
  // 对抗审计（2026-12-06）FE-P1 / P2：原先点别家的「模型」时旧的那张不收，两张同时开着
  // ——重渲只保得住文档序第一张，排在后面的那张连同没保存的修改一起被重建掉；收起其中
  // 一张之后另一张成了没人认领的「幽灵展开」。
  // 做法同上一条（收尾审计 2026-12-06：这条原来只比对源码里有没有几个字符串——把确认框
  // 的结果绕掉它照样绿）：把 settings.js 里管这件事的两段原样切出来真执行
  const st = read('web/js/sys/settings.js');
  const seg = (fromMark, toMark) => {
    const a = st.indexOf(fromMark), b = st.indexOf(toMark, a);
    assert.ok(a >= 0 && b > a, 'settings.js 里找不到：' + fromMark);
    return st.slice(a, b);
  };
  const helpers = seg('const _pmOpenBox = () =>', 'const renderProfiles = async () => {');
  // 「模型」按钮的 onclick（forEach 到它的闭合）；终止标记本身也是这段的一部分
  const buttons = seg("profListEl.querySelectorAll('[data-profmodels]').forEach(b => {", '\n      });')
    + '\n      });';
  assert.ok(st.indexOf("[data-profbox]:not([hidden])") < 0, '只认正展开着的那一个方案的盒，不按文档序取第一个');

  const mkBox = (name) => ({ dataset: { profbox: name }, hidden: false, html: '表的内容',
    set innerHTML(h) { this.html = h; }, get innerHTML() { return this.html; } });
  let boxes, asks, answer, renders;
  const btn = { A: { dataset: { profmodels: 'A' } }, B: { dataset: { profmodels: 'B' } } };
  const profListEl = { querySelectorAll: (sel) => (sel === '[data-profbox]' ? boxes : [btn.A, btn.B]) };
  const c = {
    profListEl,
    _ddConfirm: async (...a) => { asks.push(a); return answer; },
    renderProfiles: async () => { renders.push(c.T.open); },
  };
  vm.runInNewContext("let _stApiModelsOpen = 'A';\n" + helpers + buttons
    + '\nthis.T = { _pmOpenBox, _pmCollapse, get open() { return _stApiModelsOpen; },'
    + '  set open(v) { _stApiModelsOpen = v; } };', c);
  const T = c.T;
  const reset = () => {
    boxes = [mkBox('A'), mkBox('B')];
    boxes[1].hidden = true;                 // 一开始展开的是 A
    asks = []; renders = []; answer = true;
    T.open = 'A';
  };

  reset();
  assert.equal(T._pmOpenBox(), boxes[0]);
  await btn.B.onclick();                    // 点别家的「模型」：旧的先收起，再展开新的
  assert.equal(boxes[0].hidden, true);
  assert.equal(boxes[0].innerHTML, '');
  assert.deepEqual(renders, ['B']);
  assert.equal(T.open, 'B');

  reset();
  await btn.A.onclick();                    // 点的是正展开的这张：只是收起，不重渲
  assert.equal(boxes[0].hidden, true);
  assert.deepEqual(renders, []);
  assert.equal(T.open, null);

  reset();
  boxes[0].dataset.dirty = '1';             // 有未保存的修改：先问；用户选了不收——什么都不动
  answer = false;
  await btn.B.onclick();
  assert.equal(asks.length, 1);
  assert.match(asks[0][0], /未保存/);
  assert.equal(boxes[0].hidden, false);
  assert.equal(boxes[0].innerHTML, '表的内容');
  assert.equal(boxes[0].dataset.dirty, '1');
  assert.deepEqual(renders, []);
  assert.equal(T.open, 'A');

  reset();
  boxes[0].dataset.dirty = '1';             // 选了收：旧表收起、修改作废、新的展开
  answer = true;
  await btn.B.onclick();
  assert.equal(asks.length, 1);
  assert.equal(boxes[0].hidden, true);
  assert.equal(boxes[0].dataset.dirty, undefined);
  assert.deepEqual(renders, ['B']);

  reset();
  boxes[1].hidden = false;                  // 坏状态：两张其实都开着——只认 _stApiModelsOpen 指的那张
  assert.equal(T._pmOpenBox(), boxes[0]);
  await btn.A.onclick();
  assert.equal(boxes[0].hidden, true);
  assert.equal(boxes[1].hidden, false, '没人认领的那张不归这里管');

  reset();
  T.open = '已经删掉的方案';                 // 指着的方案不在了：没有盒可收，照常往下走
  assert.equal(T._pmOpenBox(), null);
  assert.equal(await T._pmCollapse(), true);
  assert.equal(T.open, null);
});

test('删除方案被后端拒绝时要说原因（不是让卡片原样留着）', () => {
  const st = read('web/js/sys/settings.js');
  assert.ok(st.indexOf("if (!j2.ok) { showBanner('删除方案失败: '") >= 0);
  assert.ok(st.indexOf("} catch(e) { showBanner('删除方案失败: ' + e, 4000, true); }") >= 0);
});
