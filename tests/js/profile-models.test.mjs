// 设置页方案卡的模型表（web/js/sys/profile-models.js 的 <profile-models-rules> 段）
//
// 做法同 res-pick-rules.test.mjs：从真实的源码里按标记切出纯函数段，放进 vm 上下文真的
// 执行。只依赖 Node 内置模块，不写盘。
//
// 钉的是提交给后端之前那一步：窗口的写法认不认、哪一行有问题指不指得出来、默认模型落空
// 时取谁。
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
const CREATE_STORE_SRC = `export function createStore(init) {
  let state = init || {};
  const subs = new Set();
  return {
    get() { return state; },
    set(patch) {
      const delta = typeof patch === 'function' ? patch(state) : patch;
      let next = null;
      for (const k of Object.keys(delta)) {
        if (Object.is(delta[k], state[k])) continue;
        if (!next) next = Object.assign({}, state);
        next[k] = delta[k];
      }
      if (!next) return state;
      state = next;
      return state;
    },
    subscribe(fn, signal) {
      if (signal && signal.aborted) return () => {};
      subs.add(fn);
      return () => { subs.delete(fn); };
    },
  };
}`;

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
    const row = { id: 'm', ctx: R.pmFmtWin(n), orig: n ? String(n) : '', dflt: true };
    assert.equal(R.pmCollect('X', [row]).models[0].ctx, n, 'n=' + n);
  }
  // 原值自己就超过上限的存量行（老数据里有 1024000 / 1048576；后端现在给出来的都已压到
  // 上限）：没动也压到上限再提交，不报错——它实际就是按上限运行的
  for (const n of [1024000, 1048576, 1500000]) {
    const row = { id: 'm', ctx: R.pmFmtWin(n), orig: String(n), dflt: true };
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
  const one = (r) => R.pmCollect('X', [Object.assign({ id: 'm', dflt: true }, r)]).models[0].ctx;
  assert.equal(one({ ctx: '500K', orig: '1000000' }), 500000);     // 1M 的模型改成 500K
  assert.equal(one({ ctx: '1M', orig: '262144' }), 1000000);       // 256K 的模型改成 1M
  assert.equal(one({ ctx: '1M', orig: '' }), 1000000);
  assert.equal(one({ ctx: '1M' }), 1000000);
  assert.equal(one({ ctx: '', orig: '1000000' }), 0);              // 清空 = 未设置
});

test('正常的表：原样交给后端，默认模型 = 勾上的那一行', () => {
  const r = R.pmCollect('Kimi', [
    { id: 'kimi-k3', ctx: '1M', dflt: false },
    { id: ' kimi-k2.6 ', ctx: '256K', dflt: true },
    { id: 'kimi-k3.1-pro', ctx: '', dflt: false },
  ]);
  assert.equal(r.err, '');
  assert.equal(r.name, 'Kimi');
  assert.equal(r.default_model, 'kimi-k2.6');
  assert.deepEqual(same(r.models), [
    { id: 'kimi-k3', ctx: 1000000, vision: false },
    { id: 'kimi-k2.6', ctx: 256000, vision: false },
    { id: 'kimi-k3.1-pro', ctx: 0, vision: false },      // 窗口留空 = 0 = 未设置
  ]);
});

test('没勾默认、或勾的那一行被删了：取第一行，不让方案没有默认模型', () => {
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '', dflt: false },
                                 { id: 'b', ctx: '', dflt: false }]).default_model, 'a');
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '', dflt: false }]).default_model, 'a');
});

test('哪一行有问题就指到哪一行：没填名字、重名、窗口写法不认识、窗口小得离谱', () => {
  let r = R.pmCollect('X', [{ id: 'a', ctx: '', dflt: true }, { id: '  ', ctx: '' }]);
  assert.ok(r.err.includes('第 2 行') && r.err.includes('模型名'), r.err);
  assert.equal(r.focus, 1);

  r = R.pmCollect('X', [{ id: 'a', ctx: '' }, { id: 'A', ctx: '' }]);
  assert.ok(r.err.includes('列了两次'), r.err);
  assert.equal(r.focus, 1);

  r = R.pmCollect('X', [{ id: 'a', ctx: '1MB' }]);
  assert.ok(r.err.includes('写法不认识'), r.err);
  assert.equal(r.focus, 0);

  r = R.pmCollect('X', [{ id: 'a', ctx: '999' }]);
  assert.ok(r.err.includes('太小'), r.err);
  assert.equal(r.focus, 0);
});

test('窗口不能超过 1M（1000000）：Claude Code 认的上限——超了在这一行就说原因、指到这一行', () => {
  // 1048576 是二进制 1M（ZCode 给 Kimi 标过）：CLI 实际按 1000000 运行，所以也不收
  for (const bad of ['1.5M', '1048576', '1000001', '2000000']) {
    const r = R.pmCollect('X', [{ id: 'a', ctx: '', dflt: true }, { id: 'b', ctx: bad }]);
    assert.ok(r.err.includes('不能超过') && r.err.includes('b'), bad + ' → ' + r.err);
    assert.equal(r.focus, 1, bad);
  }
  // 上限本身可以填：简写与整数都行
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '1M', dflt: true }]).models[0].ctx, 1000000);
  assert.equal(R.pmCollect('X', [{ id: 'a', ctx: '1000000', dflt: true }]).models[0].ctx, 1000000);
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
  assert.ok(s.indexOf('const body = pmCollect(p.name, store.get().rows);') >= 0);
  assert.ok(s.indexOf("fetch('/api/claude/profiles/models', { method: 'POST',") >= 0);
  assert.ok(s.indexOf('const payload = { name: body.name, models: body.models, default_model: body.default_model,') >= 0, '保存带上 BASE_URL / 密钥');
  assert.ok(s.indexOf("base_url: String(cur.base || '').trim()") >= 0);
  // 窗口框记着后端的原值：没动的行保存时沿用它（显示的 1M / 256K 是归过档的写法）
  const pmx = read('web/js/sys/profile-models-panel.jsx');
  assert.ok(pmx.indexOf("data-orig={r.orig || ''}") >= 0);
  assert.ok(s.indexOf('orig: _pmOrigStr(m.ctx)') >= 0);
  assert.ok(s.indexOf("const keep = r.orig != null && r.orig !== '' && raw === pmFmtWin(Number(r.orig));") >= 0);
  // 保存成功后清掉表内容：设置页重渲时会把展开着的旧表原样插回来，不清的话原值还是保存前的数
  assert.ok(/host\.innerHTML = '';\s*\n\s*if \(onSaved\) onSaved\(\);/.test(s), '保存成功后要先清掉表内容再通知设置页');
  const st = read('web/js/sys/settings-profiles-ctl.js');
  assert.ok(st.indexOf("import { mountProfileModels } from './profile-models.js';") >= 0);
  assert.ok(st.indexOf('mountProfileModels(box, Object.assign({}, p, { token: tok }),') >= 0);
  assert.ok(st.indexOf("'设为默认'</button>") < 0 && st.indexOf("'设为默认'}</button>") >= 0);
  assert.ok(st.indexOf(">'应用'</button>") < 0, '方案卡的按钮应叫「设为默认」');
});

test('仓库驱动的表单：同一 host 重挂先卸载旧根再挂新根，删掉默认行后剩下的行里默认不会空', async () => {
  // 渲染层换 React 后，表单状态在每张表的仓库里（行 = {id, ctx, orig, dflt}）；控制器只暴露动作，
  // 监听器挂在 React 根里，不在 host 上——同一个 host 重挂时旧根先卸载，不叠一套监听。
  const { loadSource } = await import('./helpers/load-web.mjs');
  const src = read('web/js/sys/profile-models.js');
  assert.ok(src.indexOf('host.addEventListener(') < 0, '监听器不该挂在 host 上');
  const stub = (code) => JSON.stringify('data:text/javascript,' + encodeURIComponent(code));
  globalThis.__pmBanners = [];
  const mod = await loadSource(
    src.replace("'../core/util.js'", stub('export function showBanner(m){ globalThis.__pmBanners.push(m); }'))
       .replace("'../harness/base.js'", stub('export function _hgWinTag(n){ n = Number(n)||0; return n >= 1000000 ? Math.round(n/1000000)+"M" : n >= 1000 ? Math.round(n/1000)+"K" : (n ? String(n) : ""); }'))
       .replace("'../core/store.js'", stub(CREATE_STORE_SRC))
       .replace("'./profile-models-panel.js'", stub(
         'export function mountProfileModelsPanel(host, ctl){ const r = { host, ctl, unmounted: 0,'
         + ' unmount(){ this.unmounted++; } }; host.__ctl = ctl; host.__root = r; return r; }'))
       + '\n// ' + Math.random(), 'sys/profile-models.js');
  globalThis.__pmBanners.length = 0;
  const host = { innerHTML: '', __pmRoot: null };
  const probes = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (u, o) => {
    probes.push({ u, body: o && o.body ? JSON.parse(o.body) : null });
    return { json: async () => ({ ok: true, models: ['m1', 'm2'], default_model: 'm1' }) };
  };
  try {
  const p = { name: 'A 家', base_url: 'https://a.example.com', token: 'sk-a',
              models: [{ id: 'a1', ctx: 1000000, default: true },
                       { id: 'a2', ctx: 256000 }, { id: 'a3', ctx: 200000 }] };
  let dirty = 0;
  mod.mountProfileModels(host, p, () => {}, () => { dirty++; });
  const ctl = host.__ctl;
  assert.deepEqual(JSON.parse(JSON.stringify(ctl.store.get().rows)), [
    { id: 'a1', ctx: '1M', orig: '1000000', dflt: true, vision: false },
    { id: 'a2', ctx: '256K', orig: '256000', dflt: false, vision: false },
    { id: 'a3', ctx: '200K', orig: '200000', dflt: false, vision: false },
  ]);
  assert.equal(ctl.store.get().base, 'https://a.example.com');
  assert.equal(ctl.store.get().key, 'sk-a');
  assert.equal(ctl.store.get().showKey, false, 'API Key 默认隐藏');
  const root1 = host.__pmRoot;
  host.innerHTML = '';
  mod.mountProfileModels(host, p, () => {}, () => { dirty++; });
  assert.equal(root1.unmounted, 1, '重挂先卸载旧根');
  assert.notEqual(host.__pmRoot, root1, '挂了新根');
  const c2 = host.__ctl;
  // 删默认行（第 0 行）：默认落到下一行（原第 1 行 → 新的第 0 行）
  c2.del(0);
  assert.deepEqual(JSON.parse(JSON.stringify(c2.store.get().rows.map((r) => [r.id, r.dflt]))), [['a2', true], ['a3', false]]);
  assert.equal(dirty, 1);
  // 只剩一行时删：清空而不是删掉，原值一并抹掉，光标放回模型名框
  c2.del(0); c2.del(0);
  assert.deepEqual(JSON.parse(JSON.stringify(c2.store.get().rows)), [{ id: '', ctx: '', orig: '', dflt: true, vision: false }]);
  assert.equal(c2.store.get().focus.idx, 0);
  assert.equal(dirty, 3);
  // 加行并聚焦新行
  c2.add();
  assert.equal(c2.store.get().rows.length, 2);
  assert.equal(c2.store.get().focus.idx, 1);
  assert.equal(dirty, 4);
  // 改值：dirty 加一
  c2.edit(0, 'id', 'b1');
  assert.equal(c2.store.get().rows[0].id, 'b1');
  assert.equal(dirty, 5);
  // 视觉勾选 / 显示隐藏密钥 / 改网关密钥都记 dirty，并进保存体
  c2.setVis(0, true);
  assert.equal(c2.store.get().rows[0].vision, true);
  c2.setKey('sk-b');
  c2.toggleEye();
  assert.equal(c2.store.get().showKey, true);
  assert.equal(dirty, 7);
  // 获取模型：没填网关或密钥不探；成功后进下拉列表、写探测结果
  c2.setBase(''); c2.setKey('');
  await c2.probe();
  assert.equal(probes.length, 0, '缺 BASE_URL / API Key 不探');
  c2.setBase('https://a.example.com'); c2.setKey('sk-b');
  await c2.probe();
  assert.equal(probes.length, 1);
  assert.equal(probes[0].u, '/api/claude/models_probe');
  assert.deepEqual(probes[0].body, { base_url: 'https://a.example.com', token: 'sk-b' });
  assert.deepEqual(JSON.parse(JSON.stringify(c2.store.get().probe.list)), ['m1', 'm2']);
  assert.match(c2.store.get().probe.msg, /获取到 2 个模型/);
  // 保存：带上网关、模型表（含 vision）、密钥变了才带
  c2.edit(1, 'id', 'b2');
  await c2.save();
  const call = probes.at(-1);
  assert.equal(call.u, '/api/claude/profiles/models');
  assert.equal(call.body.base_url, 'https://a.example.com');
  assert.equal(call.body.token, 'sk-b');
  assert.deepEqual(JSON.parse(JSON.stringify(call.body.models[0])), { id: 'b1', ctx: 0, vision: true });
  assert.equal(host.innerHTML, '', '保存成功清 host');
  // 密钥没改、网关改了：保存不带 token（后端不动原密钥）
  probes.length = 0;
  const h3 = { innerHTML: '', __pmRoot: null };
  mod.mountProfileModels(h3, { name: 'A', base_url: 'https://a.example.com', token: 'sk-a',
                               models: [{ id: 'm1', ctx: 1000000, default: true }] }, () => {}, () => {});
  const c3 = h3.__ctl;
  c3.setBase('https://b.example.com');
  await c3.save();
  assert.equal(probes.at(-1).body.base_url, 'https://b.example.com');
  assert.equal(probes.at(-1).body.token, undefined);
  } finally { globalThis.fetch = realFetch; }
});


test('设置页同一时刻只展开一张模型表：点哪张都先把正展开的收起，有未保存的修改先问', async () => {
  // 对抗审计（2026-12-06）FE-P1 / P2：原先点别家的「模型」时旧的那张不收，两张同时开着
  // ——重渲只保得住文档序第一张，排在后面的那张连同没保存的修改一起被重建掉；收起其中
  // 一张之后另一张成了没人认领的「幽灵展开」。
  // 做法同上一条（收尾审计 2026-12-06：这条原来只比对源码里有没有几个字符串——把确认框
  // 的结果绕掉它照样绿）：把 settings.js 里管这件事的两段原样切出来真执行
  const st = read('web/js/sys/settings-profiles-ctl.js');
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
  const st = read('web/js/sys/settings-profiles-ctl.js');
  assert.ok(st.indexOf("if (!j2.ok) { showBanner('删除方案失败: '") >= 0);
  assert.ok(st.indexOf("} catch(e) { showBanner('删除方案失败: ' + e, 4000, true); }") >= 0);
});
