// 代次凭据（core/guard.js）的迁移——后端日志面板（core/backend-log.js）：拉日志的那一趟属于
// 哪一次「会话」。关闭再打开、点了「清空」都换一次会话，上一次会话还在途的响应回来必须丢弃，
// 否则会把刚清掉的行「复活」、或者让游标回退。
//
// 从真实源码里切出显示、隐藏、拉取三个函数，配上可控的假请求真跑。断言只用可观察的行为，
// 带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const FILE = 'core/backend-log.js';

function logRig(src) {
  const decl = src.match(/^  (?:let gen = 0;|const req = guard\(\);).*$/m);
  assert.ok(decl, '找不到会话代际的声明');
  const fns = ['show()', 'hide()', 'refresh()'].map((s) => cut(src, '  function ' + s + ' {', '\n  }\n')).join('\n');
  const fx = fakeFetch();                          // 每一趟请求，由测试决定谁先回来
  const renders = [];                              // 重绘次数
  const meta = el('span');                         // 面板顶部的容量行
  const timers = [];                               // 退避续拉的定时器
  const hasReq = src.includes('const req = guard();');
  // 「清空」按钮对拉取做的那一段（按钮在界面搭建里，这一段赋值语句可以单独拿出来跑）
  const clearSrc = cut(src, "panel.querySelector('[data-bl=\"clear\"]').onclick = ", '        .catch(() => {});\n    };');
  const api = run([
    'let panel = null;', 'let timer = null;', 'let lastSeq = 0;', 'let autoScroll = true;',
    'let allRows = [];', 'let droppedLocal = false;', 'let inFlight = false;', 'let catchUpMs = 0;',
    'let tagEvicted = false;', "let _verLabel = '';",
    decl[0], fns,
    // 假面板：真面板是一大段界面搭建，这里只留拉取会摸到的两样
    'function ensurePanel() { if (!panel) panel = { style: { display: \'none\' }, querySelector: () => meta }; }',
    'function _wireClear() {\n' + clearSrc + '\n}',
  ].join('\n'), {
    guard, fetch: fx.fetch, meta, render: () => { renders.push(1); },
    syncTagOptions() {}, restorePos() {}, fmtBytes: (n) => n + 'B',
    FIRST_LIMIT: 20000, LOCAL_MAX: 50000,
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); },
    setInterval: () => 777, clearInterval() {},
  }, `
    return {
      show, hide, refresh,
      rows: () => allRows.map(x => x.seq),
      cursor: () => lastSeq,
      // 「清空」按钮对拉取做的事：换会话 + 同步复位（按钮本身在界面搭建那一段里，没法单独跑）
      clear: () => { ${hasReq ? 'req.revoke();' : 'gen++;'} inFlight = false; catchUpMs = 0; allRows = []; lastSeq = 0; droppedLocal = false; render(); },
      // 真的「清空」按钮：同步复位 + 请后端清空 + 落地后再换一次会话
      clickClear: () => { ensurePanel(); _wireClear(); return panel.querySelector('[data-bl="clear"]').onclick(); },
    };`);
  const at = (nth = 0) => fx.queue.map((q, i) => (q.url.startsWith('/api/backend_log?') ? i : -1)).filter((i) => i >= 0)[nth];
  return { ...api, fx, renders, timers, meta, at };
}

const PAGE = (lines, last_seq, extra) => Object.assign({ ok: true, lines, last_seq, entries: last_seq }, extra || {});
const line = (seq) => ({ seq, level: 'info', text: '行' + seq });

test('后端日志：关闭再打开——上一次会话在途的响应回来丢弃，不往新会话里塞旧行', async () => {
  const r = logRig(readWeb(FILE));
  r.show();
  const old = r.at();
  r.hide();
  r.show();
  assert.equal(r.at(1) > old, true, '新会话自己发了一趟');
  await r.fx.reply(r.at(1), PAGE([line(1), line(2)], 2));
  assert.deepEqual(r.rows(), [1, 2]);
  await r.fx.reply(old, PAGE([line(7), line(8)], 8));
  assert.deepEqual(r.rows(), [1, 2], '上一次会话的响应迟到：没有塞进来');
  assert.equal(r.cursor(), 2, '游标没有被旧响应带走');
});

test('后端日志：拉取在途时点了「清空」——这一趟回来丢弃，清掉的行没有复活', async () => {
  const r = logRig(readWeb(FILE));
  r.show();
  await r.fx.reply(r.at(), PAGE([line(1), line(2), line(3)], 3));
  assert.deepEqual(r.rows(), [1, 2, 3]);
  r.refresh();                                     // 再发一趟（增量），让它停在途中
  const stale = r.at(1);
  r.clear();
  assert.deepEqual(r.rows(), []);
  await r.fx.reply(stale, PAGE([line(4), line(5)], 5));
  assert.deepEqual(r.rows(), [], '清空之前发的那一趟：没有把行带回来');
  assert.equal(r.cursor(), 0, '游标没有前进');
  r.refresh();
  await r.fx.reply(r.at(2), PAGE([line(9)], 9));
  assert.deepEqual(r.rows(), [9], '清空之后照常从头拉');
});

test('后端日志：一路正常——追加、游标前进、容量行更新；后端没给完就退避续拉；在途时不重复发', async () => {
  const r = logRig(readWeb(FILE));
  r.refresh();
  assert.equal(r.at(), undefined, '面板没显示：不发');
  r.show();
  r.refresh();
  assert.equal(r.fx.queue.filter((q) => q.url.startsWith('/api/backend_log?')).length, 1, '在途时不重复发');
  await r.fx.reply(r.at(), PAGE([line(1), line(2)], 2, { truncated: true, used_chars: 10, capacity_chars: 100 }));
  assert.deepEqual(r.rows(), [1, 2]);
  assert.equal(r.cursor(), 2);
  assert.equal(r.timers.length, 1, '后端没给完：安排续拉');
  assert.match(r.meta.textContent, /10B 字符 \/ 100B/);
  r.timers[0].fn();
  assert.ok(r.fx.queue[r.at(1)].url.includes('since=2'), '续拉从游标处接着要');
  await r.fx.reply(r.at(1), PAGE([line(3)], 3));
  assert.deepEqual(r.rows(), [1, 2, 3]);
  assert.equal(r.timers.length, 1, '给完了：不再续拉');
  r.hide();
  assert.equal(r.renders.length >= 2, true);
});

test('后端日志：响应失败或不是有效结果——游标不动、下次照常', async () => {
  const r = logRig(readWeb(FILE));
  r.show();
  await r.fx.reply(r.at(), { ok: false });
  assert.deepEqual(r.rows(), []);
  r.refresh();
  await r.fx.fail(r.at(1), new Error('网络断了'));
  assert.deepEqual(r.rows(), []);
  r.refresh();
  assert.equal(r.at(2) >= 0, true, '失败之后背压解除，能再发');
});

test('后端日志：点清空到后端落地之间，追赶链以 since=0 拉到清空前的整批——落地时再换一次会话，这一批作废', async () => {
  const r = logRig(readWeb(FILE));
  r.show();
  await r.fx.reply(r.at(), PAGE([line(1), line(2), line(3)], 3, { truncated: true }));
  assert.deepEqual(r.rows(), [1, 2, 3]);
  const clearAt = r.fx.queue.length;
  r.clickClear();                                   // 真按钮：同步复位 + 请后端清空
  assert.deepEqual(r.rows(), [], '点了就清');
  assert.equal(r.fx.queue[clearAt].url, '/api/backend_log/clear');
  r.timers[0].fn();                                 // 追赶链的那一拍：后端还没清完，拉到清空前的整批
  const raced = r.at(1);
  assert.ok(r.fx.queue[raced].url.includes('since=0'), '以新会话、从头拉');
  await r.fx.raw(clearAt, {});                      // 清空在后端落地
  await tick();
  assert.deepEqual(r.rows(), [], '落地：再复位一次');
  assert.equal(r.at(2), undefined, '落地：追赶链那一趟还在途，不叠着发');
  await r.fx.reply(raced, PAGE([line(1), line(2), line(3)], 3));   // 追赶链那一批这才回来
  assert.deepEqual(r.rows(), [], '清空前的整批：作废，没有滞留');
  assert.equal(r.cursor(), 0);
  r.refresh();                                      // 在途的回来了：下一次轮询照常
  assert.ok(r.at(2) >= 0, '丢弃的那一趟没有把背压卡死');
  await r.fx.reply(r.at(2), PAGE([line(9)], 9));
  assert.deepEqual(r.rows(), [9], '之后拉到的照常落地');
});

test('对照（变异）：清空落地后不再换会话——追赶链拉到的清空前那一批滞留下来', async () => {
  const src = readWeb(FILE);
  const i = src.indexOf("fetch('/api/backend_log/clear'");      // 只删落地之后的那一处
  const bad = src.slice(0, i) + src.slice(i).replace('          req.revoke();\n', '');
  assert.notEqual(bad, src, '变异没有命中');
  const r = logRig(bad);
  r.show();
  await r.fx.reply(r.at(), PAGE([line(1), line(2), line(3)], 3, { truncated: true }));
  r.clickClear();
  r.timers[0].fn();
  const raced = r.at(1);
  await r.fx.raw(r.fx.queue.findIndex((q) => q.url === '/api/backend_log/clear'), {});
  await tick();
  await r.fx.reply(raced, PAGE([line(1), line(2), line(3)], 3));
  assert.deepEqual(r.rows(), [1, 2, 3], '变异体：清掉的行又回来了');
  assert.equal(r.cursor(), 3);
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须红 ----
// 「清空」的两处换会话各有独立用处，但按钮本身在界面搭建那一段里没法单独跑，只有形态断言：
// 第一处之后要等后端落地才重拉；第二处碰上背压（此刻有请求在途）时拉取不会发出。打开面板时的
// 那一句没有独立效果——紧接着的拉取一定取新号，旧响应照样作废，所以没有它的对照。

const LIVE = '        if (!req.live(mine)) return;';

test('对照（变异）：拉取不认会话——关闭再打开后，上一次会话的响应塞了进来', async () => {
  const src = readWeb(FILE);
  assert.ok(src.includes(LIVE), '对照的锚要对上新写法');
  const r = logRig(mutant(src, LIVE, ''));
  r.show();
  const old = r.at();
  r.hide();
  r.show();
  await r.fx.reply(r.at(1), PAGE([line(1), line(2)], 2));
  await r.fx.reply(old, PAGE([line(7), line(8)], 8));
  assert.deepEqual(r.rows(), [1, 2, 7, 8], '变异体：旧行塞进了新会话');
  assert.equal(r.cursor(), 8, '变异体：游标被旧响应带走');
});

test('对照（变异）：拉取不认会话——清空之前发的那一趟把清掉的行带回来', async () => {
  const src = readWeb(FILE);
  const r = logRig(mutant(src, LIVE, ''));
  r.show();
  await r.fx.reply(r.at(), PAGE([line(1), line(2), line(3)], 3));
  r.refresh();
  r.clear();
  await r.fx.reply(r.at(1), PAGE([line(4), line(5)], 5));
  assert.deepEqual(r.rows(), [4, 5], '变异体：清掉的行复活了');
  assert.equal(r.cursor(), 5, '变异体：游标被带走');
});

test('「清空」按钮的两处换会话在源码里（界面搭建那一段没法单独跑，按形态认）；自己记的号不再有', () => {
  const src = readWeb(FILE);
  assert.equal(src.split('req.revoke();').length - 1, 3, '打开面板、清空的同步处、清空落地之后——三处换会话');
  const i = src.indexOf("fetch('/api/backend_log/clear'");
  assert.ok(i > 0);
  assert.match(src.slice(i - 500, i), /req\.revoke\(\);\s*inFlight = false;\s*catchUpMs = 0;\s*allRows = \[\];\s*lastSeq = 0;/,
    '清空：先换会话，再同步复位');
  assert.match(src.slice(i, i + 700), /req\.revoke\(\);\s*allRows = \[\];\s*lastSeq = 0;/, '清空落地之后再换一次');
  assert.equal(src.includes('gen++'), false);
  assert.equal(src.includes('myGen'), false);
});
