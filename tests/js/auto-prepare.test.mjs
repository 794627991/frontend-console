// 首启自动准备的状态卡（web/js/res/auto-prepare.js 的两个纯函数段）
//
// 做法同 res-pick-rules.test.mjs：从**真实的**源码里按标记切出纯函数段，放进 vm
// 上下文真的执行。只依赖 Node 内置模块，不写盘。
//
// 为什么测这个（2026-12-05 用户令：所有资源首启自动装、尽可能小白）：自动装是后台
// 发生的，用户唯一能看见它的地方就是这张卡。卡上说「装到哪了 / 为什么没装成 /
// 现在能点什么」必须是确定的几句话，不能把「已暂停」说成「等待安装」、不能给正在
// 装的那一行「先不装」、无网那一轮不能说成装好了。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'web/js/res/auto-prepare-pure.js'), 'utf8');
const ctlSrc = fs.readFileSync(path.join(ROOT, 'web/js/res/auto-prepare-ctl.js'), 'utf8');
const cut = (tag) => {
  const a = src.indexOf(`// <${tag}>`), b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
};
const ctx = {};
vm.runInNewContext(cut('auto-err-rules') + cut('auto-model')
                   + '\nthis.explain = explainError; this.model = autoModel; this.fmt = fmtSize;', ctx);
const model = ctx.model, explain = ctx.explain, fmt = ctx.fmt;
const same = (x) => JSON.parse(JSON.stringify(x));

// ---- 假的后端回答（与 res_prepare.snapshot / res_api.res_poll 同形）----

const WHY = { ready: '已就绪', do: '还没装', user_skipped: '你说过先不装它',
  gave_up: '已经自动试了 3 次没装成，不再自动重试',
  unsupported: '这个版本里装不了它（随安装包自带，缺了请重新安装）' };
const item = (kind, name, action, extra) => Object.assign({
  kind, name, effect: '缺了影响 ' + name, probe: action === 'ready' ? 'ok' : 'missing',
  action, why: WHY[action], tries: 0, err: '', status: '', at: '',
  user_skipped: action === 'user_skipped', download_mb: 0 }, extra || {});
const snap = (order, extra) => Object.assign(
  { ok: true, enabled: true, paused: false, net_wait: '', max_tries: 3, order,
    running: false, auto_running: false }, extra || {});
const GIT = () => item('git', 'Git', 'do', { download_mb: 56 });
const CODEGRAPH = () => item('codegraph', 'CodeGraph', 'do', { download_mb: 54 });
const NODE = () => item('node', 'Node.js / npm', 'ready');
const states = (m) => same(m.rows.map(r => r.state));
const actions = (m) => same(m.rows.map(r => r.actions));

// ---- 视图模型 ----

test('每一项的入参形状没变；什么都读不到也不崩', () => {
  assert.equal(typeof model, 'function');
  const m = model(null, null);
  assert.equal(m.head.text, '运行环境已就绪');
  assert.deepEqual(same(m.rows), []);
  assert.deepEqual(same(m.buttons), []);
});

test('都装好了：一句「已就绪」，没有行、没有按钮', () => {
  const m = model(snap([NODE(), item('git', 'Git', 'ready'), item('codegraph', 'CodeGraph', 'ready')]));
  assert.equal(m.done, true);
  assert.equal(m.head.tone, 'ok');
  assert.equal(m.head.text, '运行环境已就绪：3 项都已装好');
  assert.deepEqual(same(m.readyNames), ['Node.js / npm', 'Git', 'CodeGraph']);
  assert.deepEqual(same(m.rows), []);
  assert.deepEqual(same(m.buttons), []);
});

test('还没装、没任务在跑：说还差几项、打开工具时会自动准备，可以「现在开始」', () => {
  const m = model(snap([NODE(), GIT(), CODEGRAPH()]));
  assert.equal(m.done, false);
  assert.equal(m.head.text, '还差 2 项——打开工具时会自动准备');
  assert.deepEqual(states(m), ['等待安装', '等待安装']);
  assert.deepEqual(actions(m), [['skip'], ['skip']], '还没轮到装的可以先不装');
  assert.deepEqual(same(m.buttons), ['start']);
  assert.deepEqual(same(m.readyNames), ['Node.js / npm']);
});

test('正在自动准备：正在下载的那一行带字节进度、不给「先不装」；其余排队中；整体只能暂停', () => {
  const s = snap([GIT(), CODEGRAPH()], { running: true, auto_running: true });
  const poll = { running: true, done: false, auto: true, cur_kind: 'Git', cur_bytes: 14680064, cur_total: 58960208 };
  const m = model(s, poll);
  assert.equal(m.head.text, '正在自动准备运行环境');
  assert.equal(m.head.detail, '：Git', '跟着进度变的那一截单独给：界面只更新数字');
  assert.deepEqual(states(m), ['正在下载', '排队中']);
  assert.deepEqual(same(m.rows[0].progress), { got: 14680064, total: 58960208 });
  assert.equal(m.rows[1].progress, null);
  assert.deepEqual(actions(m), [[], []], '正在装的那一行没有动作可点');
  assert.deepEqual(same(m.buttons), ['pause']);
  // 下载完、在解包安装：没有字节进度，说「正在安装」
  const m2 = model(s, Object.assign({}, poll, { cur_bytes: 0, cur_total: 0 }));
  assert.deepEqual(states(m2), ['正在安装', '排队中']);
  assert.equal(m2.head.detail, '：Git');
});

test('只靠轮询也知道是自动准备在进行（页面上还没读到状态）', () => {
  const m = model(null, { running: true, done: false, auto: true, cur_kind: '', cur_bytes: 0, cur_total: 0 });
  assert.equal(m.auto, true);
  assert.equal(m.head.text, '正在自动准备运行环境');
  assert.deepEqual(same(m.buttons), ['pause']);
});

test('用户手点的安装（不是自动准备）：只说有任务在进行，不给暂停、行内不给动作', () => {
  const m = model(snap([GIT()], { running: true, auto_running: false }),
                  { running: true, done: false, auto: false });
  assert.equal(m.head.text, '有一个安装任务正在进行');
  assert.deepEqual(same(m.buttons), []);
  assert.deepEqual(states(m), ['等待安装'], '不说「排队中」——那不是自动准备的队');
  assert.deepEqual(actions(m), [[]], '任务在跑：行内一律不给动作');
});

test('已暂停：如实说已暂停，只能「继续」', () => {
  const m = model(snap([GIT(), CODEGRAPH()], { paused: true }));
  assert.equal(m.head.text, '自动准备已暂停——还差 2 项');
  assert.deepEqual(states(m), ['已暂停', '已暂停']);
  assert.deepEqual(same(m.buttons), ['resume']);
});

test('开关关了：如实说已关闭，没有「现在开始」', () => {
  const m = model(snap([GIT()], { enabled: false }));
  assert.equal(m.enabled, false);
  assert.equal(m.head.text, '自动准备已关闭——还差 1 项');
  assert.deepEqual(states(m), ['自动准备已关闭']);
  assert.deepEqual(same(m.buttons), []);
});

test('上次没有网络：说清是没网、下次打开会自动继续', () => {
  const m = model(snap([GIT()], { net_wait: '2026-12-05 21:30:00' }));
  assert.equal(m.head.tone, 'warn');
  assert.ok(m.head.text.startsWith('上次打开时没有网络，这次没有下载'));
  assert.deepEqual(same(m.buttons), ['start']);
  assert.ok(m.head.text.includes('现在点「现在开始」'), '有这个按钮才指路');
});

test('上次没有网络、剩下的又都是「不再自动重试」的项：不指路到一个不存在的按钮', () => {
  // 回归（对抗评审 2026-12-06）：文案说「会自动继续、可以点现在开始」，按钮列表却是空的
  const m = model(snap([item('codegraph', 'CodeGraph', 'gave_up', { tries: 3 })],
                       { net_wait: '2026-12-05 21:30:00' }));
  assert.ok(m.head.text.startsWith('上次打开时没有网络，这次没有下载'));
  assert.ok(!m.head.text.includes('现在开始'), m.head.text);
  assert.deepEqual(same(m.buttons), []);
  assert.deepEqual(actions(m), [['retry', 'skip']], '能点的是这一行自己的「重试」');
});

test('「暂停」按钮的说法必须与实际一致：马上停，不是「这一项做完再停」', () => {
  // 回归（对抗评审 2026-12-06）：后端的暂停是立刻取消正在装的那一项（已下载的部分不保留），
  // 按钮提示却写「当前这一项做完就停」——几百 MB 下到一半按下去，和用户想的不是一回事
  assert.ok(/pause:\s*\['暂停', '[^']*马上停下/.test(src), '暂停按钮的提示要说「马上停下」');
  assert.ok(!src.includes('做完就停'), '「做完就停」与实际行为不符，不许回来');
  const r = fs.readFileSync(path.join(ROOT, 'web/js/res/resources-ctl.js'), 'utf8');
  assert.ok(!r.includes('做完就停'));
});

test('失败太多次不再自动重试：说试了几次、原因翻译过，可以重试或先不装', () => {
  const m = model(snap([item('codegraph', 'CodeGraph', 'gave_up',
    { tries: 3, status: 'failed', err: '<urlopen error timed out>' })]));
  const r = m.rows[0];
  assert.equal(r.state, '试了 3 次没装成');
  assert.equal(r.tone, 'bad');
  assert.ok(r.why.startsWith('连接超时'), r.why);
  assert.deepEqual(actions(m), [['retry', 'skip']]);
  // 整体的「现在开始」不给：能装的里面没有还在自动范围内的项
  assert.deepEqual(same(m.buttons), []);
});

test('失败过一次（还会自动再试）：说上次没装成 + 原因，仍可「现在开始」', () => {
  const m = model(snap([GIT(), item('codegraph', 'CodeGraph', 'do',
                                    { tries: 1, status: 'failed', err: 'HTTPError: HTTP Error 403: Forbidden' })]));
  assert.deepEqual(states(m), ['等待安装', '上次没装成']);
  assert.deepEqual(same(m.rows.map(r => r.tone)), ['muted', 'bad']);
  assert.ok(m.rows[1].why.includes('403'), m.rows[1].why);
  assert.equal(m.rows[0].why, '', '没失败过的行没有原因可说');
  assert.deepEqual(same(m.buttons), ['start']);
});

test('用户说过先不装：说已跳过，可以恢复', () => {
  const m = model(snap([item('pandoc', 'Pandoc', 'user_skipped')]));
  assert.deepEqual(states(m), ['已跳过']);
  assert.deepEqual(actions(m), [['unskip']]);
  assert.deepEqual(same(m.buttons), [], '只剩跳过的项：没有可开始的');
});

test('这个版本装不了的：说装不了，原因照后端的原话，没有动作', () => {
  const m = model(snap([item('docenv', '文档运行时', 'unsupported')]));
  const r = m.rows[0];
  assert.equal(r.state, '装不了');
  assert.equal(r.tone, 'bad');
  assert.equal(r.why, WHY.unsupported);
  assert.deepEqual(actions(m), [[]]);
});

// ---- 失败原因的翻译：只翻译看不懂的 ----

test('没有原因就是空串', () => {
  assert.equal(explain(''), '');
  assert.equal(explain(null), '');
  assert.equal(explain(undefined), '');
});

test('英文异常原文翻译成能照着做的话', () => {
  const cases = [
    ['<urlopen error timed out>', '连接超时'],
    ['The read operation timed out', '连接超时'],
    ['HTTPError: HTTP Error 403: Forbidden', '403'],
    ['HTTPError: HTTP Error 404: Not Found', '404'],
    ['HTTPError: HTTP Error 502: Bad Gateway', 'HTTP 502'],
    ['<urlopen error [WinError 10060] 由于连接方在一段时间后没有正确答复…>', '连不上下载源'],
    ['ConnectionResetError: [WinError 10054] 远程主机强迫关闭了一个现有的连接。', '连不上下载源'],
    ['<urlopen error [Errno 11001] getaddrinfo failed>', '连不上下载源'],
    ['HTTPSConnectionPool: Max retries exceeded … SSL: CERTIFICATE_VERIFY_FAILED', '安全连接被拦住了'],
    ['PermissionError: [WinError 5] 拒绝访问: \'D:\\\\tools\\\\offline_runtime\'', '没有权限写入'],
    ['PermissionError: [WinError 32] 另一个程序正在使用此文件', '文件正被别的程序占用'],
    ['OSError: [WinError 112] There is not enough space on the disk', '磁盘空间不足'],
  ];
  for (const [raw, want] of cases) {
    const got = explain(raw);
    assert.ok(got.includes(want), raw + ' → ' + got);
    assert.ok(!/[A-Za-z]{4,}/.test(got.replace(/MB|KB|HTTP|SSL/g, '')), '译文里不该剩英文原文：' + got);
  }
  assert.equal(explain('用户取消安装'), '已取消');
});

test('安装器自己的中文文案已经说清怎么办：原样显示，不再加工', () => {
  const keep = [
    '下载失败：Git 的 3 个源都没下下来，网络需要代理的话开代理后再试，或改用离线资源包',
    'Git 的校验值不对（期望 5aa8…，实得 ab12…）——文件已丢弃，请重试',
    'Pandoc 的下载文件太小（4096 字节），不是完整的安装包——网络被劫持或源站出了问题',
    'msiexec 解包超过 30 分钟还没结束，已终止——请重试',
    'Git 装完探测未通过：git --version 没有输出',
    '解压 LibreOffice 超过 20 分钟还没结束，已终止——请重试',
  ];
  for (const s of keep) assert.equal(explain(s), s);
});

test('太长的原因截到 200 字', () => {
  const s = 'x'.repeat(500);
  const got = explain(s);
  assert.equal(got.length, 201);
  assert.ok(got.endsWith('…'));
});

test('字节格式化：B / KB / MB', () => {
  assert.equal(fmt(0), '0 B');
  assert.equal(fmt(512), '512 B');
  assert.equal(fmt(2048), '2 KB');
  assert.equal(fmt(14680064), '14.0 MB');
});

test('设置页确实挂了这张卡，并且任务开始后由它提醒分区去跟随', () => {
  const s = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings-res-ctl.js'), 'utf8');
  const jsx = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings-res.jsx'), 'utf8');
  assert.ok(s.includes("import { mountAutoPrepare } from '../res/auto-prepare.js';"));
  assert.ok(jsx.includes('id="rsAuto"'));
  assert.ok(s.includes('const autoOpts = { follow: followTask, compact: true,'));
  assert.ok(s.includes('mountAutoPrepare(autoHost, autoOpts);'));
  // 已在跟随时不再重复跟随（新跟随者一接管，日志会从头重放一遍）
  assert.ok(s.includes('const followTask = () => {\n    if (_rsFollowing) return;'));
  const r = fs.readFileSync(path.join(ROOT, 'web/js/res/resources.jsx'), 'utf8');
  assert.ok(r.includes('onPoll: _resOnPoll'), '状态卡靠它订阅任务进度，不另起轮询器');
  assert.ok(!ctlSrc.includes('setInterval('), '状态卡不许自己起任务轮询器');
  assert.ok(!ctlSrc.includes("fetch('/api/resources/poll')"), '状态卡不许自己轮询任务接口');
  // 状态读不到（后端重启 / 连接断了）不能就此卡死在「状态读取失败」：两个失败分支都要
  // 安排一次退避重读，越失败越慢、有上限；读到了恢复常速（对抗评审 2026-12-06）
  const fails = ctlSrc.split("headErr: '状态读取失败").length - 1;
  assert.equal(fails, 2, '读取失败的两个分支（回答不对 / 请求本身出错）');
  assert.equal((ctlSrc.match(/_retryLater\(\);/g) || []).length, 2, '两个失败分支各排一次重读');
  assert.ok(ctlSrc.includes('function _retryLater()'), '重读有上限：越失败越慢，最长一分钟');
  assert.ok(ctlSrc.includes('const next = Math.min(fm ? fm * 2 : 6000, 60000);'), '越失败越慢、最长一分钟');
  assert.ok(ctlSrc.includes('failMs: 0, snap: j, headErr: \'\''), '读到了恢复常速');
});
