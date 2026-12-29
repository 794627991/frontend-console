// 会话内切思考档位（harness/chatctl.js 的 applyThink）：只给后端发 { sid, think }，档位按后端落下的来；
// 被拒就回滚并提示；快速连切时后发先到，先发那趟迟到不覆盖；在途时切到别的会话，回来不动眼前会话的档位；
// 没能当场生效（后端回 note）照它提示。会话还没建时档位是建会话的参数：记下、说一声，不发请求。
// 末尾几条：思考弹层画哪几档（composer/model.js 的 modelLevels / thinkView）——当前模型的档位取不到时
// 退到默认模型那一行，不退回写死的四档；带着窗口后缀的模型名也落得到表里那一行。
// 每条带变异对照（把过期判定、回滚或 note 分支拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadSource, web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const SRC = readWeb('harness/chatctl.js');

function applyThinkRig(src) {
  const fns = cut(src, '  const _thinkReq = guard();', '\n') + '\n' +
              cut(src, '  function applyThink(lv) {', '\n  }\n') + '\n' +
              cut(src, '  function _thinkName(lv) {', '}\n');
  const fx = fakeFetch();
  const HG = { sid: 's1', thinkLv: 'medium' };
  const banners = [];
  const apply = run(fns, {
    _HG: HG, guard, fetch: fx.fetch,
    _HG_THINKS: { low: '低', medium: '中', high: '高', xhigh: '最高', max: '最高', disabled: '关', enabled: '开' },
    showBanner: (t) => banners.push(String(t)),
  }, 'return applyThink;');
  return { fx, HG, banners, apply };
}
const ok = (think, extra) => Object.assign({ ok: true, conn: '', model: 'm', think }, extra || {});

test('切档位：只发 { sid, think }，空串是方案默认；档位先按点的改、以后端落下的为准', async () => {
  const r = applyThinkRig(SRC);
  r.apply('high');
  assert.equal(r.fx.queue.length, 1);
  assert.deepEqual([r.fx.queue[0].url, JSON.parse(r.fx.queue[0].body)],
    ['/api/harness/set_model', { sid: 's1', think: 'high' }], '不带模型与方案：只切档位');
  assert.equal(r.HG.thinkLv, 'high', '等结果的这会儿芯片先按点的画');
  await r.fx.reply(0, ok('high'));
  assert.equal(r.HG.thinkLv, 'high');
  assert.equal(r.banners.length, 1);
  assert.ok(r.banners[0].includes('思考等级已设为「高」'), '回执写清设成了哪一档');
  assert.ok(r.banners[0].includes('下一条消息起按它走') && !r.banners[0].includes('各档等价'),
    '各档真有差别：回执里不再说「各档等价」');
  r.banners.length = 0;
  r.apply('');
  assert.deepEqual(JSON.parse(r.fx.queue[1].body), { sid: 's1', think: '' }, '空串原样发下去（后端认成方案默认）');
  await r.fx.reply(1, ok(''));
  assert.equal(r.HG.thinkLv, null);
  assert.ok(r.banners[0].includes('「默认」'));
  // 后端落下的与点的不同（比如档位被规范化）：界面上是后端那个
  r.apply('max');
  await r.fx.reply(2, ok('low'));
  assert.equal(r.HG.thinkLv, 'low', '以后端落下的为准');
});

test('切档位：点的值原样发下去——只有开关的模型点「关」发 disabled，最高一档叫 xhigh 的模型点「最高」发 xhigh', async () => {
  const r = applyThinkRig(SRC);
  r.apply('disabled');
  assert.deepEqual(JSON.parse(r.fx.queue[0].body), { sid: 's1', think: 'disabled' }, '档位的原名原样发，不翻成本工程的老档位名');
  await r.fx.reply(0, ok('disabled'));
  assert.equal(r.HG.thinkLv, 'disabled');
  assert.deepEqual(r.banners, ['思考等级已设为「关」——下一条消息起按它走']);
  r.apply('xhigh');
  await r.fx.reply(1, ok('xhigh'));
  assert.equal(r.HG.thinkLv, 'xhigh');
  assert.deepEqual(r.banners.slice(1), ['思考等级已设为「最高」——下一条消息起按它走'], '界面上照「最高」写，内部值还是 xhigh');
});

test('切档位：被拒——回滚到原来的档位并提示', async () => {
  const r = applyThinkRig(SRC);
  r.apply('high');
  assert.equal(r.HG.thinkLv, 'high');
  await r.fx.reply(0, { ok: false, err: 'AI 正在回复中，回复结束后再切模型' });
  assert.equal(r.HG.thinkLv, 'medium', '芯片回到会话实际的档位');
  assert.deepEqual(r.banners, ['AI 正在回复中，回复结束后再切模型（仍用中）']);
  const net = applyThinkRig(SRC);
  net.apply('max');
  await net.fx.fail(0, new Error('网络断了'));
  assert.equal(net.HG.thinkLv, 'medium', '网络异常同样回滚');
  assert.deepEqual(net.banners, ['切换思考等级失败']);
});

test('切档位：快速连切 A、B，A 的响应迟到——档位停在 B 上，A 那趟失败也不回滚', async () => {
  const r = applyThinkRig(SRC);
  r.apply('low'); r.apply('max');
  await r.fx.reply(1, ok('max'));
  assert.equal(r.HG.thinkLv, 'max');
  await r.fx.reply(0, ok('low'));
  assert.equal(r.HG.thinkLv, 'max', 'A 那趟迟到：没被改回去');
  assert.equal(r.banners.length, 1, 'A 那趟的回执不再弹一遍');
  const f = applyThinkRig(SRC);
  f.apply('low'); f.apply('max');
  await f.fx.reply(1, ok('max'));
  await f.fx.fail(0, new Error('网络断了'));
  assert.equal(f.HG.thinkLv, 'max', 'A 那趟失败迟到：没有回滚');
  assert.equal(f.banners.length, 1);
});

test('切档位：等结果的这会儿切到了别的会话、这次失败了——眼前会话的档位不动，只提示一声', async () => {
  const r = applyThinkRig(SRC);
  r.apply('high');
  await tick();
  r.HG.sid = 's2';
  r.HG.thinkLv = 'low';                 // 眼前是乙会话自己的档位
  await r.fx.reply(0, { ok: false, err: '后端拒了' });
  assert.equal(r.HG.thinkLv, 'low', '眼前会话的档位没被改成甲会话的旧档位');
  assert.deepEqual(r.banners, ['后端拒了（那个会话仍用中）'], '结果照说，但说清是「那个会话」');
});

test('切档位：没能当场生效（后端回 note）——照它提示，不弹「已设为」', async () => {
  const r = applyThinkRig(SRC);
  r.apply('high');
  await r.fx.reply(0, ok('high', { note: '模型与档位已记下，但会话进程没能按新配置拉起来——下一条消息发送时再试' }));
  assert.equal(r.HG.thinkLv, 'high', '后端已记下，界面按记下的显示');
  assert.deepEqual(r.banners, ['模型与档位已记下，但会话进程没能按新配置拉起来——下一条消息发送时再试']);
});

test('会话还没建——档位是建会话的参数：记下、说一声，不发请求', () => {
  const r = applyThinkRig(SRC);
  r.HG.sid = null;
  r.apply('high');
  assert.deepEqual([r.fx.queue.length, r.HG.thinkLv, r.banners],
    [0, 'high', ['思考等级「高」将用于当前新会话']], 'popPick 不分情况：没建会话也走这里');
  r.apply('');
  assert.deepEqual([r.fx.queue.length, r.HG.thinkLv, r.banners[1]], [0, null, '思考等级「默认」将用于当前新会话']);
});

test('对照（变异）：拆掉过期判定、回滚、「切走不回滚」、「没会话号只记不发」、note 分支——对应断言必须红', async () => {
  const THEN = "        if (!_thinkReq.live(mine)) return;       // 之后又切过：这次的结果作废\n        if (!j.ok) {";
  const CATCH = "        if (!_thinkReq.live(mine)) return;       // 之后又切过：这次的结果作废\n        if (_HG.sid === msid) _HG.thinkLv = prev;";
  // 过期判定拆掉：先发那趟迟到会覆盖
  const late = applyThinkRig(mutant(mutant(SRC, THEN, "        if (!j.ok) {"), CATCH, "        if (_HG.sid === msid) _HG.thinkLv = prev;"));
  late.apply('low'); late.apply('max');
  await late.fx.reply(1, ok('max'));
  await late.fx.reply(0, ok('low'));
  assert.equal(late.HG.thinkLv, 'low', '变异体：档位被迟到的 A 改回去了');
  assert.equal(late.banners.length, 2, '变异体：A 的回执又弹了一遍');
  const lateFail = applyThinkRig(mutant(mutant(SRC, THEN, "        if (!j.ok) {"), CATCH, "        if (_HG.sid === msid) _HG.thinkLv = prev;"));
  lateFail.apply('low'); lateFail.apply('max');
  await lateFail.fx.reply(1, ok('max'));
  await lateFail.fx.fail(0, new Error('网络断了'));
  assert.equal(lateFail.HG.thinkLv, 'medium', '变异体：迟到的失败把档位回滚了');
  // 失败不回滚
  const noRoll = applyThinkRig(mutant(SRC, "          _HG.thinkLv = prev;    // 回滚：芯片如实反映会话的档位（它看着这个状态画）\n", ''));
  noRoll.apply('high');
  await noRoll.fx.reply(0, { ok: false, err: '后端拒了' });
  assert.equal(noRoll.HG.thinkLv, 'high', '变异体：被拒了芯片还画着新档位');
  // 切走了会话也回滚
  const rollAway = applyThinkRig(mutant(SRC, CATCH,
    "        if (!_thinkReq.live(mine)) return;\n        _HG.thinkLv = prev;"));
  rollAway.apply('high');
  await tick();
  rollAway.HG.sid = 's2';
  rollAway.HG.thinkLv = 'low';
  await rollAway.fx.fail(0, new Error('网络断了'));
  assert.equal(rollAway.HG.thinkLv, 'medium', '变异体：乙会话的档位被改成甲会话的旧档位');
  const awayThen = applyThinkRig(mutant(SRC, THEN,
    "        if (!j.ok) {\n          _HG.thinkLv = prev;\n"));
  awayThen.apply('high');
  await tick();
  awayThen.HG.sid = 's2';
  awayThen.HG.thinkLv = 'low';
  await awayThen.fx.reply(0, { ok: false, err: '后端拒了' });
  assert.equal(awayThen.HG.thinkLv, 'medium', '变异体：被拒的回执把乙会话的档位回滚了');
  // 会话没建也发请求（把「没会话号：记下就回」的 return 拆掉）
  const noWait = applyThinkRig(mutant(SRC,
    "      showBanner('思考等级「' + _thinkName(_HG.thinkLv) + '」将用于当前新会话', 2400);\n      return;\n", ''));
  noWait.HG.sid = null;
  noWait.apply('high');
  assert.equal(noWait.fx.queue.length, 1, '变异体：会话还没建就发了切换请求');
  // 没建会话时不记档位
  const noKeep = applyThinkRig(mutant(SRC, "      _HG.thinkLv = lv || null;\n      showBanner('思考等级", "      showBanner('思考等级"));
  noKeep.HG.sid = null;
  noKeep.apply('high');
  assert.equal(noKeep.HG.thinkLv, 'medium', '变异体：点了档位却没记下，建会话时带的还是旧的');
  // note 分支拆掉
  const noNote = applyThinkRig(mutant(SRC, "        if (j.note) { showBanner(j.note, 6000, true); return; }\n", ''));
  noNote.apply('high');
  await noNote.fx.reply(0, ok('high', { note: '没能拉起来' }));
  assert.equal(noNote.banners.some((t) => t === '没能拉起来'), false, '变异体：没能生效的原因被「已设为」盖掉了');
});

// ---- 思考弹层画哪几档（composer/model.js 的 modelLevels / thinkView）----

const MODEL_SRC = readWeb('harness/composer/model.js');
const modelOf = async (src) => loadSource(src + '\n//' + Math.random(), 'harness/composer/model.js');
const values = (view) => view.map((o) => o.value);
// 默认方案里：m1 三档、k 只有开关、bare 那一行没带档位；默认模型是 m1
const TABLE = { default: 'm1', groups: [{ name: '甲', active: true, models: [
  { id: 'm1', levels: ['low', 'high', 'max'] }, { id: 'k', levels: ['disabled', 'enabled'] }, { id: 'bare' }] }] };
const SUFFIXED = { default: 'fc-abc/m1[1M]', groups: [
  { name: '甲', active: true, models: [{ id: 'm1', levels: ['low', 'high', 'max'] }] },
  { name: '乙', models: [{ id: 'kimi-k2.6', levels: ['disabled', 'enabled'] }] }] };

test('思考弹层的档位：欢迎页刚打开（model 还是空的）画的是默认模型的档位；当前模型那一行没带档位、或表里没有它，也退到它', async () => {
  const M = await modelOf(MODEL_SRC);
  for (const empty of [null, undefined, '']) {
    assert.deepEqual(values(M.thinkView(empty, TABLE)), ['low', 'high', 'max'], '欢迎页瞬态：画默认模型 m1 的档位');
  }
  assert.deepEqual(values(M.thinkView('fc-abc/bare', TABLE)), ['low', 'high', 'max'], '当前模型那一行没带档位：退到默认模型那一行');
  assert.deepEqual(values(M.thinkView('no-such-model', TABLE)), ['low', 'high', 'max'], '表里没有当前模型：退到默认模型那一行');
  assert.deepEqual(M.thinkView('k', TABLE).map((o) => [o.value, o.label]), [['disabled', '关'], ['enabled', '开']],
    '当前模型自己带着档位：照它自己的画，不看默认模型');
  assert.deepEqual(M.thinkView('m1', TABLE), [
    { value: 'low', label: '低', sub: '想得少、回得快' }, { value: 'high', label: '高', sub: '想得多' },
    { value: 'max', label: '最高', sub: '想得最充分' }]);
  // 默认模型那一行也没带档位、或者模型表还没到：不画写死的四档，弹层只剩「默认」
  const poor = { default: 'bare', groups: TABLE.groups };
  assert.deepEqual(M.thinkView(null, poor), [], '默认模型那一行没带档位：不画档位');
  assert.deepEqual(M.thinkView(null, { groups: [{ name: '甲', models: [{ id: 'bare' }] }] }), [], '谁都没带档位：不画档位');
  for (const none of [null, undefined, {}, { groups: [] }]) {
    assert.deepEqual(M.thinkView('m1', none), [], '模型表没到：不画档位');
    assert.deepEqual(M.thinkView(null, none), []);
  }
  assert.deepEqual(values(M.thinkView(null, { default: 'fc-abc/k', groups: TABLE.groups })), ['disabled', 'enabled'],
    '默认模型带着供应方标识也认');
});

test('思考弹层的档位：会话选的模型带着窗口后缀（[1M]）也落到模型表里那一行；交回的档位原名不变', async () => {
  const M = await modelOf(MODEL_SRC);
  assert.deepEqual(M.modelLevels('m1[1M]', SUFFIXED), ['low', 'high', 'max'], '当前模型带后缀、表里那一行不带');
  assert.deepEqual(M.modelLevels('fc-abc/m1[1M]', SUFFIXED), ['low', 'high', 'max'], '供应方标识与窗口后缀都带着');
  assert.deepEqual(M.modelLevels('kimi-k2.6[256K]', SUFFIXED), ['disabled', 'enabled']);
  assert.deepEqual(M.modelLevels(null, SUFFIXED), ['low', 'high', 'max'], '默认模型自己带着后缀');
  // 反过来：表里那一行带着后缀、会话选的不带
  assert.deepEqual(M.modelLevels('m9', { default: 'x', groups: [{ name: '甲', models: [{ id: 'm9[1M]', levels: ['low', 'high'] }] }] }),
    ['low', 'high']);
  // 后缀只认末尾那一对方括号：名字中间带方括号的不剥
  assert.equal(M.modelLevels('weird[1M]name', { default: null, groups: [{ name: '丁', models: [{ id: 'weirdname', levels: ['low'] }] }] }),
    null, '名字中间的方括号是名字的一部分');
  // 没闭合的不是后缀：这个名字表里没有，退到默认模型 k 的档位（闭合了的会剥掉后缀落到 m1 那一行）
  const kDefault = { default: 'k', groups: [{ name: '甲', models: [
    { id: 'm1', levels: ['low', 'high', 'max'] }, { id: 'k', levels: ['disabled', 'enabled'] }] }] };
  assert.deepEqual(M.modelLevels('m1[1M', kDefault), ['disabled', 'enabled']);
  assert.deepEqual(M.modelLevels('m1[1M]', kDefault), ['low', 'high', 'max']);
  // 点下去交回的是档位的原名：最高一档叫 xhigh 的模型上还是 xhigh，界面写「最高」
  const view = M.thinkView('qwen3.8-max[1M]', { default: 'q', groups: [{ name: '丙', models: [
    { id: 'qwen3.8-max', levels: ['low', 'medium', 'xhigh'] }] }] });
  assert.deepEqual(view.map((o) => [o.value, o.label]), [['low', '低'], ['medium', '中'], ['xhigh', '最高']]);
  assert.deepEqual(M.modelLevels('fc-abc/m1[1M]', TABLE), ['low', 'high', 'max'], '原来的写法（不带后缀）照旧认得');
});

test('对照（变异）：兜底取行改坏——不退到默认模型、比对不剥窗口后缀、又退回写死的四档——对应断言必须红', async () => {
  // 不退到默认模型那一行：欢迎页瞬态、表里没有当前模型时档位全没了
  const noDefault = await modelOf(mutant(MODEL_SRC,
    '  return row(model) || row(models && models.default);\n', '  return row(model);\n'));
  assert.deepEqual(values(noDefault.thinkView(null, TABLE)), [], '变异体：model 为空时什么档位都不画');
  assert.deepEqual(values(noDefault.thinkView('no-such-model', TABLE)), []);
  assert.deepEqual(values(noDefault.thinkView('k', TABLE)), ['disabled', 'enabled'], '当前模型自己带着档位的不受影响');
  // 比对不剥窗口后缀：带着 [1M] 的当前模型落不到那一行，退到默认模型
  const noStrip = await modelOf(mutant(MODEL_SRC,
    "  const bare = (x) => String(x == null ? '' : x).replace(/\\[[^\\]]*\\]$/, '').trim();\n",
    "  const bare = (x) => String(x == null ? '' : x);\n"));
  assert.equal(noStrip.modelLevels('m1[1M]', SUFFIXED), null,
    '变异体：当前模型带着后缀落不到那一行，默认模型也带着后缀，两头都落空');
  assert.deepEqual(noStrip.modelLevels('k[256K]', TABLE), ['low', 'high', 'max'],
    '变异体：带着后缀的 k 落不到自己那一行，错拿默认模型 m1 的档位');
  assert.equal(noStrip.modelLevels('m9', { default: null, groups: [{ name: '甲', models: [{ id: 'm9[1M]', levels: ['low', 'high'] }] }] }),
    null, '变异体：表里那一行带后缀、会话选的不带，对不上');
  // 又退回写死的四档（整改前的行为）
  const four = await modelOf(mutant(MODEL_SRC,
    '  const levels = modelLevels(model, models) || [];\n',
    "  const levels = modelLevels(model, models) || ['low', 'medium', 'high', 'max'];\n"));
  assert.deepEqual(values(four.thinkView('m1', null)), ['low', 'medium', 'high', 'max'], '变异体：模型表没到又画了四档');
  assert.deepEqual(values(four.thinkView(null, { groups: [{ name: '甲', models: [{ id: 'bare' }] }] })),
    ['low', 'medium', 'high', 'max'], '变异体：谁都没带档位又画了四档');
});
