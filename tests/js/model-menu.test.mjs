// 多方案并存（2026-12-06 用户令）的界面判据：模型菜单哪一行是「当前」、会话卡徽章何时预警、
// 窗口怎么写成人看的样子（harness/base.js 的 <model-pick-rules> 段）。
//
// 做法同 res-pick-rules.test.mjs：从真实的源码里按标记切出纯函数段，放进 vm 上下文真的
// 执行。只依赖 Node 内置模块，不写盘。
//
// 为什么要测行为：原来「当前」只比模型名。多家方案之后同名模型可能好几家都有，光比名字
// 会把别家的同一行也点亮，用户看着以为在用 B 家、实际跑的是 A 家。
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

const ctx = {};
vm.runInNewContext(cut(read('web/js/harness/base.js'), 'model-pick-rules') +
                   '\nthis.R = { _hgModelIsCurrent, _hgBadgeNear, _hgWinTag, _hgWarnPct };', ctx);
const R = ctx.R;

// 两家方案：A 家是默认方案；model-x 两家都有
const G = (name, active, ids) => ({ name, active, models: ids.map(id => ({ id, ctx: 1048576 })) });
const GROUPS = [G('A 家', true, ['a1', 'model-x']), G('B 家', false, ['b1', 'model-x'])];
const cur = (...a) => R._hgModelIsCurrent(GROUPS, ...a);

test('三条判据都在，且是函数', () => {
  for (const k of ['_hgModelIsCurrent', '_hgBadgeNear', '_hgWinTag', '_hgWarnPct']) assert.equal(typeof R[k], 'function', k);
});

test('只属于一家的模型：名字对上就是当前，不用看会话选的方案', () => {
  assert.equal(cur('A 家', 'a1', 'a1', ''), true);
  assert.equal(cur('A 家', 'a1', 'a1', 'B 家'), true);      // 会话档案与方案表暂时对不上也不误灭
  assert.equal(cur('B 家', 'b1', 'b1', 'B 家'), true);
});

test('两家都有的同名模型：只点亮会话用的那一家', () => {
  // 会话在 B 家
  assert.equal(cur('B 家', 'model-x', 'model-x', 'B 家'), true);
  assert.equal(cur('A 家', 'model-x', 'model-x', 'B 家'), false);
  // 会话在 A 家
  assert.equal(cur('A 家', 'model-x', 'model-x', 'A 家'), true);
  assert.equal(cur('B 家', 'model-x', 'model-x', 'A 家'), false);
});

test('两家都有、会话没选过方案：默认方案那一行是当前', () => {
  assert.equal(cur('A 家', 'model-x', 'model-x', ''), true);
  assert.equal(cur('B 家', 'model-x', 'model-x', ''), false);
  // 方案表里没有谁是默认（读不到 active）：定不了是哪家，两行都不点亮，不猜
  const noActive = [G('A 家', false, ['model-x']), G('B 家', false, ['model-x'])];
  assert.equal(R._hgModelIsCurrent(noActive, 'A 家', 'model-x', 'model-x', ''), false);
  assert.equal(R._hgModelIsCurrent(noActive, 'B 家', 'model-x', 'model-x', ''), false);
});

test('会话选的方案里没有这个模型（数据不一致）：不点亮别家的行', () => {
  assert.equal(cur('A 家', 'model-x', 'model-x', 'C 家'), false);
  assert.equal(cur('B 家', 'model-x', 'model-x', 'C 家'), false);
});

test('名字对不上、会话还没有模型：都不是当前', () => {
  assert.equal(cur('A 家', 'a1', 'model-x', ''), false);
  assert.equal(cur('A 家', 'a1', '', ''), false);
  assert.equal(cur('A 家', 'a1', null, ''), false);
  assert.equal(cur('A 家', '', '', ''), false);
});

test('后端没给分组也不崩：只剩模型名可比', () => {
  assert.equal(R._hgModelIsCurrent(undefined, 'A 家', 'a1', 'a1', ''), true);
  assert.equal(R._hgModelIsCurrent([], 'A 家', 'a1', 'a1', ''), true);
  assert.equal(R._hgModelIsCurrent([{ name: 'A 家' }], 'A 家', 'a1', 'a1', ''), true);   // 没有 models 键
});

// 预警线的样例——与后端 model_table.warn_pct 同一批（tests/test_launch_cfg.py）
const WARN = [[131072, 69], [128000, 69], [200000, 78], [204800, 78], [262144, 80], [256000, 80],
              [500000, 80], [1000000, 80], [1048576, 80], [2000000, 80]];

test('预警线：八成；小窗口档位的压缩线被 Claude Code 封顶在不到八成时，跟着下移到压缩线下方', () => {
  // 压缩线在窗口的九成，128K 档却被封顶在「窗口 − 33000」（74.8%）：预警线还是八成的话，
  // 用量在预警亮起之前就被自动压缩归零，四条预警一条都不出现
  for (const [n, pct] of WARN) assert.equal(R._hgWarnPct(n), pct, 'n=' + n);
  for (const bad of [0, null, undefined, '', 'abc', -1]) assert.equal(R._hgWarnPct(bad), 80);
});

test('会话卡徽章：到了预警线才预警，取整口径与圆环一致；读不到就不预警', () => {
  const W = 262144;
  assert.equal(R._hgBadgeNear(W, W), true);
  assert.equal(R._hgBadgeNear(Math.ceil(W * 0.795), W), true);      // 79.5% 四舍五入到 80：与圆环同档
  assert.equal(R._hgBadgeNear(Math.floor(W * 0.795) - 1, W), false); // 线下一点
  assert.equal(R._hgBadgeNear(0, W), false);                      // 没读到已用量
  assert.equal(R._hgBadgeNear(1000, 0), false);                   // 不知道窗口
  assert.equal(R._hgBadgeNear(null, W), false);
  assert.equal(R._hgBadgeNear(undefined, undefined), false);
  const S = 131072;                                               // 128K 档：预警线在 69%
  assert.equal(R._hgBadgeNear(89000, S), false);                   // 67.9%
  assert.equal(R._hgBadgeNear(91000, S), true);                    // 69.4%
  assert.equal(R._hgBadgeNear(98072, S), true);                    // 压缩线本身：早就预警了
});

// 自定义压缩阈值的样例——与后端 model_table.warn_pct 的 test_warn_line_stays_below_a_
// compact_line_the_vendor_sets_itself 同一批（tests/test_launch_cfg.py）
const CUSTOM = [[1000000, '75', 70], [1000000, '85', 80], [1000000, '60', 55], [1000000, '50', 45],
                [1000000, '99', 80],
                [1024000, '75', 70], [1024000, '85', 80], [1024000, '60', 55],
                [1048576, '75', 70], [1048576, '85', 80], [1048576, '60', 55], [1048576, '99', 80],
                [500000, '75', 70], [500000, '85', 80], [512000, '60', 55],
                [262144, '75', 70], [262144, '85', 80], [262144, '60', 55], [262144, '50', 45]];

test('预警线跟着方案自己设的压缩阈值走：阈值 75 时落在 70，不然用量在预警亮起之前又被压缩归零', () => {
  // 收尾审计（2026-12-06）：对抗审计只修了默认 90% 这一档
  for (const [n, base, pct] of CUSTOM) {
    assert.equal(R._hgWarnPct(n, base), pct, 'n=' + n + ' base=' + base);
    assert.ok(pct * n / 100 < Math.min(n * Number(base) / 100, n - 33000) + 1, '必须在压缩线前面');
  }
  // 二进制 1M 的 85% 是 891289.6：线取整到 token 后占窗口 84.9999%，不补那不到 1 个 token
  // 预警线会无故掉成 79——后端同样补（两边同屏不许一个亮一个不亮）
  assert.equal(R._hgWarnPct(1048576, '85'), 80);
  // 没给、读不懂、不在 (0, 100) 里：按 90 算，与不传一样
  for (const bad of [undefined, null, '', 'abc', 0, 100, -5, 150]) {
    assert.equal(R._hgWarnPct(1000000, bad), R._hgWarnPct(1000000), 'base=' + String(bad));
  }
  // 徽章吃列表项自己的压缩基准
  const W = 1000000;
  assert.equal(R._hgBadgeNear(Math.ceil(W * 0.71), W, '75'), true);    // 71%：阈值 75 的方案该预警了
  assert.equal(R._hgBadgeNear(Math.ceil(W * 0.71), W), false);         // 默认 90 的方案还早
});

// 窗口标签的样例——与后端 model_table.window_tag 是同一套规则、同一批样例
// （tests/test_launch_cfg.py 的 test_window_tag_writes_the_regular_size_like_the_frontend），
// 改一处必须改另一处
const WIN = [
  [262144, '256K'], [256000, '256K'],                 // Kimi 报 262144，豆包报 256000
  [500000, '500K'], [512000, '500K'], [524288, '500K'],
  [1000000, '1M'], [1024000, '1M'], [1048576, '1M'],  // 智谱 / 豆包 / Kimi 各报各的
  [200000, '200K'], [204800, '200K'],
  [128000, '128K'], [131072, '128K'],
  [1500000, '1.5M'], [1572864, '1.5M'],
  [2000000, '2M'], [2097152, '2M'],
  [3000000, '3M'], [786432, '768K'],                     // 档位外：整 M / 整 K 照写
  [1310720, '1.25M'], [2500000, '2.5M'],                  // 1M 以上不整的：最多两位小数
  [450000, '450K'], [1234567, '1.23M'], [1050000, '1.05M'], [1040000, '1.04M'], // 都不整：取整
  [512, '1K'],
  // 带 .5 的：两边都是「四舍五入、.5 向上」。Python 的 round 是银行家舍入（262144.5 → 262144），
  // 后端曾因此与前端差 1 个 token（对抗审计 2026-12-06 W3；收尾审计指出这处修复没有样例钉）
  [262144.5, '262K'], [1048576.5, '1.05M'], [128000.5, '128K'], [500000.5, '500K'],
];

test('窗口标签：按常规档位写（256K / 500K / 1M），各家报的进位不同也算同一档', () => {
  // 用户实锤（2026-12-06）：只认 1024 进位时，1M 的模型在会话卡上显示 977K / 1000K、
  // 256K 的显示 250K
  for (const [n, tag] of WIN) assert.equal(R._hgWinTag(n), tag, 'n=' + n);
  for (const bad of [0, null, undefined, '', 'abc', -1]) assert.equal(R._hgWinTag(bad), '');
  assert.equal(R._hgWinTag('1000000'), '1M');          // 后端给的是字符串也认
});

test('菜单与徽章确实在用这几条判据（不是另写一套）', () => {
  const m = read('web/js/harness/composer/model.js');          // 模型菜单的视图模型（原先拼在 main.js 里）
  assert.ok(m.indexOf("_hgModelIsCurrent(groups, g.name, m.id, cur, vendor || '')") >= 0);
  assert.ok(read('web/js/harness/pop/model.jsx').indexOf("attrs={{ 'data-model': m.id, 'data-conn': g.name }}") >= 0);   // 条目带上它属于哪个方案
  const s = read('web/js/harness/sessions.js');
  // 徽章的预警线吃这一项自己的压缩基准（后端随列表下发 compactPct）
  assert.ok(s.indexOf('const near = _hgBadgeNear(used, sw, s.compactPct);') >= 0);
  assert.ok(s.indexOf('const used = Number(s.ctxUsed) || 0;') >= 0);
  assert.ok(s.indexOf('_HG.schemeWindow) || 0') < 0, '徽章不该再拿「当前方案窗口」来比');
  // 窗口标签全应用只有这一份：会话卡、模型菜单、容量卡、侧栏详情、设置页模型表都调它
  assert.ok(s.indexOf('const lbl = _hgWinTag(sw);') >= 0);
  assert.ok(m.indexOf('win: _hgWinTag(m.ctx), def: !!m.default,') >= 0);
  assert.ok(m.indexOf("ctxCardFmt(used) + '/' + _hgWinTag(max)") >= 0);
  assert.ok(read('web/js/harness/subpane/model.js').indexOf("(base / 1000).toFixed(1) + 'K/' + _hgWinTag(mx);") >= 0);
  const pm = read('web/js/sys/profile-models.js');
  assert.ok(pm.indexOf("import { _hgWinTag } from '../harness/base.js';") >= 0);
  assert.ok(pm.indexOf('function pmFmtWin(n) {\n  return _hgWinTag(n);\n}') >= 0, '设置页的窗口显示不该另写一套');
});

test('变橙的那条线全应用只有一份：圆环、容量卡、胶囊、侧栏详情都调 _hgWarnPct，不再写死 80', () => {
  const fx = read('web/js/harness/fx.js'), pn = read('web/js/harness/subpane/model.js');
  // 四处都带上当前会话的压缩基准（_HG.compactBase）：方案自己设了压缩阈值的，预警线跟着落
  // 圆环与容量卡的那两份在 composer/model.js（都是 React 画的）：压缩基准由组件从界面状态里取出来交给它
  // 胶囊的那一份在 capsule/model.js（胶囊是 React 画的）：压缩基准由宿主经视图模型的输入交进来
  const model = read('web/js/harness/composer/model.js'), foot = read('web/js/harness/composer/foot.jsx');
  const cap = read('web/js/harness/capsule/model.js');
  assert.ok(model.indexOf("const warnAt = _hgWarnPct(max, base);") >= 0);
  assert.ok(model.indexOf("warn: full && band >= warnAt,") >= 0);
  assert.ok(foot.indexOf("const base = useUi(store, 'compactBase');") >= 0 && foot.indexOf("ringView(ring, base)") >= 0);
  assert.ok(model.indexOf(": band >= _hgWarnPct(max, base) ? 'var(--neon-orange, #d29922)'") >= 0);
  assert.ok(cap.indexOf("ctx.warn = Math.round(p) >= _hgWarnPct(max, inp.compactBase);") >= 0);
  assert.ok(pn.indexOf("ctxWarn = Math.round(_p2) >= _hgWarnPct(mx, i.compactBase);") >= 0);
  assert.ok(fx.indexOf('>= 80 ?') < 0 && pn.indexOf('>= 80;') < 0 && cap.indexOf('>= 80') < 0
    && model.indexOf('>= 80') < 0, '判色不许再写死八成');
  // 压缩基准的来路只有两条：/ctx 下发（fx.js）与会话列表里当前那一项（切会话、列表刷新）
  assert.ok(fx.indexOf('if (j.compactPct) _HG.compactBase = Number(j.compactPct) || 90;') >= 0);
  assert.equal((fx.match(/_HG\.compactBase = /g) || []).length, 1, 'fx.js 只许在 /ctx 回来时写它');
  const sn = read('web/js/harness/sessions.js');
  assert.ok(sn.indexOf('_HG.compactBase = Number(me && me.compactPct) || 90;') >= 0);   // 切会话
  assert.ok(sn.indexOf('if (me && Number(me.compactPct)) _HG.compactBase = Number(me.compactPct);') >= 0);
});

test('快速连切：回调只认最后一次（先点 A 再点 B，A 的响应晚到不许把界面改回去）', () => {
  const c = read('web/js/harness/chatctl.js');
  const body = c.slice(c.indexOf('function applyModel(m, conn, retry) {'),
                       c.indexOf("} else { _HG.vendor = conn || ''; showBanner('模型 '"));
  assert.ok(body.length > 0, '找不到 applyModel');
  assert.ok(body.indexOf('const mine = _modelReq.claim();') >= 0);
  // 两处：then 的入口（成功与失败都先过它）与 catch
  assert.equal((body.match(/if \(!_modelReq\.live\(mine\)\) return;/g) || []).length, 2,
    'then 入口与 catch 都要有');
  // 「先压缩再切」：压缩没发出去时说清楚没有切换，不再静默
  assert.ok(c.indexOf("showBanner('压缩没有发出去——「' + name + '」没有切换，仍用 ' + (prev || '默认')") >= 0);
});

test('模型菜单：名字可收缩出省略号，窗口 / 默认标签不被挤掉', () => {
  const css = read('web/style/harness.css');
  assert.ok(css.indexOf('.hg-pop.model { max-width: min(420px, calc(100vw - 24px)); }') >= 0);
  assert.ok(css.indexOf('.hg-pop.model .hg-pop-item b { flex-shrink: 1; min-width: 0; overflow: hidden;') >= 0);
  assert.ok(css.indexOf('.hg-pop.model .hg-pop-item span { flex-shrink: 0; white-space: nowrap; }') >= 0);
});
