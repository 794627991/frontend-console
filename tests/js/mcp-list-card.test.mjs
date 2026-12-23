// /mcp 的结果卡（harness/chatctl.js 的 _hgMcpCard）：列的是建会话时挂给当前会话的 MCP server。
//
// 从真实源码里切出那一个函数，配上可控的假请求真跑。钉四件事：请求带上发起时的那个会话
// （清单跟着会话的团队身份走）；卡片如实、按第一个冒号拆两列；后端失败与网络异常都给
// 「查询失败」卡；等结果的这会儿换了会话，回来不画——系统卡画在眼前，画出来的是别的会话
// 的清单。每处带变异对照（把那处改坏，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const SRC = readWeb('harness/chatctl.js');
const HEAD = '  async function _hgMcpCard() {';
const TAIL = '\n  }\n';

function cardRig(src = SRC) {
  const fx = fakeFetch();
  const HG = { sid: 's1' };
  const cards = [];                                  // 画出来的系统卡（标题、行）
  const banners = [];                                // 弹过的提示
  const show = run(cut(src, HEAD, TAIL), {
    _HG: HG, fetch: fx.fetch,
    renderSysCard: (title, rows) => cards.push({ title, rows }),
    showBanner: (t) => banners.push(String(t)),
  }, 'return _hgMcpCard;');
  return { fx, HG, cards, banners, show };
}

const LIST = { ok: true, session_known: true, output: [
  '说明: 建会话时下发挂载的 MCP server；只列清单，不探活',
  'harness: ask_mcp.py，8 个工具：ask_user、team_wait',
  'serial-console-pro: mcp_server.py，48 个工具',
].join('\n') };
// 后端里现在没有这一条会话（刚重启、还没连上）：清单按没开团队的会话列，说明里写明
const GONE = { ok: true, session_known: false, output: [
  '说明: 建会话时下发挂载的 MCP server；只列清单，不探活。这条会话后端里现在没有（刚重启或还没连上），harness 的工具按没开团队的会话列',
  'harness: ask_mcp.py，1 个工具：ask_user',
  'serial-console-pro: mcp_server.py，48 个工具',
].join('\n') };

test('/mcp：请求带上当前会话；卡片如实，每行按第一个冒号拆成两列', async () => {
  const r = cardRig();
  r.show();
  assert.equal(r.fx.queue.length, 1);
  assert.equal(r.fx.queue[0].url, '/api/harness/mcp_list?sid=s1', '清单跟着会话走：不带会话后端只能按没开团队的会话列');
  await r.fx.reply(0, LIST);
  assert.deepEqual(r.cards, [{ title: 'MCP 服务器（当前会话挂载的）', rows: [
    ['说明', '建会话时下发挂载的 MCP server；只列清单，不探活'],
    ['harness', 'ask_mcp.py，8 个工具：ask_user、team_wait'],
    ['serial-console-pro', 'mcp_server.py，48 个工具'],
  ] }]);
  assert.equal(r.banners.length, 0);
  assert.equal(/claude mcp list|实时状态/.test(r.cards[0].title), false, '标题不再冒充 CLI 的连接状态');
});

test('/mcp：会话号里的特殊字符按查询串转义', async () => {
  const r = cardRig();
  r.HG.sid = 'a b&c';
  r.show();
  assert.equal(r.fx.queue[0].url, '/api/harness/mcp_list?sid=a%20b%26c');
  await r.fx.reply(0, LIST);
  assert.equal(r.cards[0].title, 'MCP 服务器（当前会话挂载的）');
});

test('/mcp：没有活动会话时不带会话，标题如实', async () => {
  const r = cardRig();
  r.HG.sid = '';
  r.show();
  assert.equal(r.fx.queue[0].url, '/api/harness/mcp_list');
  await r.fx.reply(0, { ...LIST, session_known: false });
  assert.equal(r.cards[0].title, 'MCP 服务器（没有活动会话，按没开团队的会话列）');
});

test('/mcp：带了会话号、后端说这条会话现在不在——标题如实，不再说「当前会话挂载的」', async () => {
  const r = cardRig();
  r.show();
  await r.fx.reply(0, GONE);
  assert.equal(r.cards[0].title, 'MCP 服务器（这条会话后端里现在没有，按没开团队的会话列）',
    '标题照后端的 session_known 选：与第一行的说明是同一个说法');
  assert.equal(r.cards[0].rows[0][1].includes('这条会话后端里现在没有'), true);
});

test('对照（变异）：标题按「带没带会话号」猜——带了就说当前会话挂载的', async () => {
  const r = cardRig(mutant(cut(SRC, HEAD, TAIL),
    "const title = j.session_known ? 'MCP 服务器（当前会话挂载的）'",
    "const title = msid ? 'MCP 服务器（当前会话挂载的）'"));
  r.show();
  await r.fx.reply(0, GONE);
  assert.equal(r.cards[0].title, 'MCP 服务器（当前会话挂载的）', '变异体：标题与第一行说明对不上');
});

test('/mcp：后端报错、网络异常——给「查询失败」卡，不画清单', async () => {
  const bad = cardRig();
  bad.show();
  await bad.fx.reply(0, { ok: false, err: '后端挂了' });
  assert.deepEqual(bad.cards, [{ title: 'MCP 服务器', rows: [['查询失败', '后端挂了']] }]);

  const net = cardRig();
  net.show();
  await net.fx.fail(0, new Error('网络断了'));
  assert.deepEqual(net.cards, [{ title: 'MCP 服务器', rows: [['查询失败', '网络错误']] }]);
});

test('/mcp：等结果的这会儿换了会话——不画卡，提示一声', async () => {
  const r = cardRig();
  r.show();
  await tick();
  r.HG.sid = 's2';
  await r.fx.reply(0, LIST);
  assert.deepEqual(r.cards, [], '甲会话的清单没有画到乙会话的界面上');
  assert.equal(r.banners.length, 1);
  assert.ok(r.banners[0].includes('/mcp'), r.banners[0]);

  // 发起时还没有会话、等结果的这会儿切到了一个：同样不画
  const fresh = cardRig();
  fresh.HG.sid = '';
  fresh.show();
  await tick();
  fresh.HG.sid = 's2';
  await fresh.fx.reply(0, LIST);
  assert.deepEqual(fresh.cards, []);
  assert.equal(fresh.banners.length, 1);
});

test('对照（变异）：请求不带会话——清单还是按没开团队的会话列的', async () => {
  const WITH = "'/api/harness/mcp_list' + (msid ? '?sid=' + encodeURIComponent(msid) : '')";
  const r = cardRig(mutant(cut(SRC, HEAD, TAIL), WITH, "'/api/harness/mcp_list'"));
  r.show();
  assert.equal(r.fx.queue[0].url, '/api/harness/mcp_list', '变异体：没带会话，后端列不出这个会话的团队工具');
});

test('对照（变异）：换了会话也画——甲会话的清单画到了乙会话的界面上', async () => {
  // 对切出来的这一个函数做变异：整份源码里同一句在切模型那段也有（缩进更深），整份去换会换到别处
  const r = cardRig(mutant(cut(SRC, HEAD, TAIL), '    if (_HG.sid !== msid) {\n', '    if (false) {\n'));
  r.show();
  await tick();
  r.HG.sid = 's2';
  await r.fx.reply(0, LIST);
  assert.equal(r.cards.length, 1, '变异体：换了会话照样画卡');
  assert.equal(r.banners.length, 0, '变异体：也没有提示');
});

test('对照（变异）：标题写回「claude mcp list 实时状态」', async () => {
  const r = cardRig(mutant(cut(SRC, HEAD, TAIL),
    "j.session_known ? 'MCP 服务器（当前会话挂载的）'",
    "j.session_known ? 'MCP 服务器（claude mcp list 实时状态）'"));
  r.show();
  await r.fx.reply(0, LIST);
  assert.equal(r.cards[0].title, 'MCP 服务器（claude mcp list 实时状态）');
  assert.equal(/claude mcp list|实时状态/.test(r.cards[0].title), true, '变异体：标题冒充了 CLI 的连接状态');
});

test('/help 清单里 /mcp 的说明不再提 CLI', () => {
  const line = SRC.split('\n').find((s) => s.includes("['/mcp',"));
  assert.ok(line, '源码里找不到 /mcp 的说明行');
  assert.equal(/claude/.test(line), false, line);
  assert.ok(line.includes('只列清单，不探活'), line);
  // 对照：同一句话改回旧说法，上面的判据认得出来
  assert.equal(/claude/.test(mutant(line, '当前会话挂载的 MCP 服务器（只列清单，不探活）',
    'MCP 服务器列表与连接状态（代跑 claude mcp list）')), true);
});
