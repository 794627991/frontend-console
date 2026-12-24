// 日志回放面板的三条请求链（打开读元信息、拖进度条定位、播放中的分页）各自怎么认「这一趟还作不作数」。
// 从真实源码里切出那一段，配上真的代次凭据与可控的假请求、假帧队列真跑。钉的是：
//   定位——迟到的上一下不许挪走后发那次的游标（播放头显示的时间与拉行的起点要对得上）；
//   打开——新日志的元信息到手之前没有时间轴，这会儿拖进度条不拿上一个日志的去定位；
//   分页——那一页属于发它的时候面板里的那一份，换了日志、重新定位过、面板关了，回来都不画。
// 每条带对照：把保护改坏，断言坏结果确实发生——对照绿了，才说明上面那条守的确实是它。
// 只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const REPLAY = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'term', 'replay.js'), 'utf8');
const META = { ok: true, first_ts: 1000, last_ts: 61000, total: 5000, dur: 60 };
const BIG = 200000;      // 行数给得足够大：一页到不了文件尾

/** 假的帧队列：什么时候到帧由测试决定（与 raf-wiring.test.mjs 同构）。 */
function frames(t) {
  const hadRaf = 'requestAnimationFrame' in globalThis, hadCaf = 'cancelAnimationFrame' in globalThis;
  const prevRaf = globalThis.requestAnimationFrame, prevCaf = globalThis.cancelAnimationFrame;
  const q = new Map();
  let seq = 0;
  globalThis.requestAnimationFrame = (fn) => { q.set(++seq, fn); return seq; };
  globalThis.cancelAnimationFrame = (id) => { q.delete(id); };
  t.after(() => {
    if (hadRaf) globalThis.requestAnimationFrame = prevRaf; else delete globalThis.requestAnimationFrame;
    if (hadCaf) globalThis.cancelAnimationFrame = prevCaf; else delete globalThis.cancelAnimationFrame;
  });
  return { flush() { const cur = [...q.values()]; q.clear(); cur.forEach((fn) => fn()); },
    pending: () => q.size };
}

const pathOf = (q) => q.url.split('?')[0];
const offsetOf = (q) => Number(/offset=(\d+)/.exec(q.url)[1]);
/** 队列是累计的（回过的请求不删）：按地址取第 nth 个，不按下标。 */
function at(fx, prefix, nth = 1) {
  let seen = 0;
  for (let i = 0; i < fx.queue.length; i++) {
    if (fx.queue[i].url.startsWith(prefix) && ++seen === nth) return i;
  }
  return assert.fail('队列里没有这个请求：' + prefix + ' #' + nth);
}

/** 删掉含这段字的那一整行（变异对照用）；同一个片段出现多次时按 nth 取第几处。 */
function dropLine(src, marker, nth = 1, total = 1) {
  const lines = src.split('\n');
  const hit = [];
  lines.forEach((l, i) => { if (l.includes(marker)) hit.push(i); });
  assert.equal(hit.length, total, '变异命中的处数变了：' + marker);
  return lines.filter((_, i) => i !== hit[nth - 1]).join('\n');
}

/** 回放面板里「打开 / 播放 / 停 / 关闭 / 定位」那一段原样跑：状态变量、这几个函数、按钮的绑定。 */
function replayRig(src) {
  const head = cut(src, 'let replayData = null, replayTimer = null', "\n$('btnReplayPlay').onclick")
    .replace(/\n\$\('btnReplayPlay'\)\.onclick$/, '\n');
  const tail = cut(src, "$('btnReplayClose').onclick", '  playReplay();\n};\n');
  const fx = fakeFetch();
  const els = {};
  // 真浏览器里写 innerHTML 会换掉全部子节点：清空就是清空
  const mk = () => {
    const e = {
      childNodes: [], html: [], text: [], value: '', max: '',
      classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      appendChild: (c) => { e.childNodes.push(c); },
      removeChild: (c) => { const i = e.childNodes.indexOf(c); if (i >= 0) e.childNodes.splice(i, 1); },
    };
    Object.defineProperty(e, 'firstChild', { get: () => e.childNodes[0] });
    Object.defineProperty(e, 'innerHTML', {
      set: (v) => { e.html.push(String(v)); if (v === '') e.childNodes.length = 0; },
      get: () => e.html[e.html.length - 1] || '',
    });
    Object.defineProperty(e, 'textContent', {
      set: (v) => { e.text.push(String(v)); },
      get: () => e.text[e.text.length - 1] || '',
    });
    return e;
  };
  const $ = (id) => els[id] || (els[id] = mk());
  const banners = [];
  const api = run(head + tail, {
    $, guard, fetch: fx.fetch, fmtTs: String, showBanner: (...a) => banners.push(a),
    document: { createElement: mk, createTextNode: (text) => ({ text }) }, replayShellApi: { flush: () => {} }, replayStore: { set: () => {} },
  }, 'return { openReplay, stopReplay };');
  return {
    api, fx, $, banners, close: () => $('btnReplayClose').onclick(),
    lines: () => $('replayBody').childNodes.map((d) => d.childNodes[1].text),
  };
}

/** 打开并让播放链走到「第一页已发出、还挂在线上」。 */
async function opened(r, meta = META) {
  const p = r.api.openReplay('a.log');
  await r.fx.reply(0, meta);
  await p;
}

test('回放：连着定位两次，先发的那下迟到——后发那次的游标不被挪走', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  await opened(r, { ...META, dur: 100, last_ts: 101000 });
  r.api.stopReplay();               // 停住播放链：下面发的请求只可能来自定位
  f.flush(); await tick();
  assert.equal(r.fx.queue.length, 1, '先证明链停着、没在拉分页（空转对照）');

  r.$('replaySeek').value = '10';
  const first = r.$('replaySeek').onchange();
  r.$('replaySeek').value = '90';
  const last = r.$('replaySeek').onchange();
  await r.fx.reply(at(r.fx, '/api/replay_seek', 2), { ok: true, row: 45000 });   // 后发的先到
  await last; await tick();
  f.flush(); await tick();                                   // 链的第一帧：从 90 秒对应的行拉一页
  const page = at(r.fx, '/api/replay_page');
  assert.equal(offsetOf(r.fx.queue[page]), 45000);
  await r.fx.reply(page, { ok: true, total: BIG, lines: [] });
  await tick();
  const sent = r.fx.queue.length;

  await r.fx.reply(at(r.fx, '/api/replay_seek', 1), { ok: true, row: 5000 });    // 先发的迟到
  await first; await tick();
  f.flush(); await tick();
  const next = r.fx.queue.slice(sent).filter((q) => pathOf(q) === '/api/replay_page');
  assert.equal(next.length, 1, '链接着走，又拉了一页');
  assert.equal(offsetOf(next[0]), 45000, '播放头在 90 秒：这一页还从 90 秒对应的行拉起');
  assert.equal(r.$('replayTime').textContent, '01:30');
});

test('对照（变异）：回放——定位回来不认凭据，先发的迟到照样落游标、把播放头挪到它那儿', async (t) => {
  const f = frames(t);
  const bad = mutant(REPLAY,
    '  if (!replayReq.live(mine)) return;\n  // 没定位成：', '  // 没定位成：');
  const r = replayRig(bad);
  await opened(r, { ...META, dur: 100, last_ts: 101000 });
  r.api.stopReplay();
  f.flush(); await tick();

  r.$('replaySeek').value = '10';
  const first = r.$('replaySeek').onchange();
  r.$('replaySeek').value = '90';
  const last = r.$('replaySeek').onchange();
  await r.fx.reply(at(r.fx, '/api/replay_seek', 2), { ok: true, row: 45000 });
  await last; await tick();
  f.flush(); await tick();
  const page = at(r.fx, '/api/replay_page');
  await r.fx.reply(page, { ok: true, total: BIG, lines: [] });
  await tick();
  const sent = r.fx.queue.length;
  await r.fx.reply(at(r.fx, '/api/replay_seek', 1), { ok: true, row: 5000 });
  await first; await tick();
  f.flush(); await tick();
  const next = r.fx.queue.slice(sent).filter((q) => pathOf(q) === '/api/replay_page');
  assert.equal(next.length, 1);
  assert.equal(offsetOf(next[0]), 5000, '变异体：时间显示停在 90 秒，内容却从 10 秒对应的行拉起');
});

test('回放：读新日志的元信息时拖了一下进度条——不拿上一个日志的时间轴去定位，元信息回来照常落地', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  await opened(r);
  r.api.stopReplay();
  f.flush(); await tick();
  const sent = r.fx.queue.length;

  const y = r.api.openReplay('y.log');            // 元信息还在路上
  r.$('replaySeek').value = '300';
  const drag = r.$('replaySeek').onchange();      // 这会儿拖了一下进度条
  assert.deepEqual(r.fx.queue.slice(sent).map(pathOf), ['/api/replay/y.log'],
    '新日志的时间轴还没到手：不发定位请求');
  await r.fx.reply(at(r.fx, '/api/replay/y.log'), { ...META, total: 400000, dur: 900, last_ts: 901000 });
  await Promise.all([y, drag]);
  assert.equal(r.$('replayTitle').textContent, '回放：y.log');
  assert.equal(r.$('replayInfo').textContent, '400000 行 · 时长 15:00', '元信息没有被刚才那一下作废');
  assert.equal(r.$('replayTotal').textContent, '15:00');
  assert.equal(r.$('replaySeek').max, 900, '进度条的范围是新日志的');
});

test('对照（变异）：回放——换日志时留着上一个日志的时间轴，拖一下进度条就把读元信息那趟作废', async (t) => {
  const f = frames(t);
  const bad = dropLine(REPLAY, 'replayData = null;');
  const r = replayRig(bad);
  await opened(r);
  r.api.stopReplay();
  f.flush(); await tick();
  const sent = r.fx.queue.length;

  const y = r.api.openReplay('y.log');
  r.$('replaySeek').value = '300';
  const late = r.$('replaySeek').onchange();     // 它在等定位的结果：先不收
  assert.deepEqual(r.fx.queue.slice(sent).map(pathOf), ['/api/replay/y.log', '/api/replay_seek'],
    '变异体：拿上一个日志的时间轴发了定位，读元信息那趟被作废');
  await r.fx.reply(at(r.fx, '/api/replay/y.log'), { ...META, total: 400000, dur: 900, last_ts: 901000 });
  await y;
  assert.equal(r.$('replayInfo').textContent, '加载中…', '变异体：新日志的元信息不落地');
  await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: true, row: 5 });
  await late;
});

test('回放：上一个日志还有一页在路上时切到新日志——那页回来不画进新日志的面板，新日志从头拉', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  const a = r.api.openReplay('a.log');
  await r.fx.reply(0, META);
  await a;
  f.flush(); await tick();
  const pa = at(r.fx, '/api/replay_page');
  assert.ok(r.fx.queue[pa].url.includes('name=a.log'));

  const b = r.api.openReplay('b.log');
  await r.fx.reply(at(r.fx, '/api/replay/b.log'), META);
  await b;
  f.flush(); await tick();
  const pb = at(r.fx, '/api/replay_page', 2);
  assert.ok(r.fx.queue[pb].url.includes('name=b.log'), '新日志不等旧的那页，自己从头拉');
  assert.equal(offsetOf(r.fx.queue[pb]), 0);

  await r.fx.reply(pa, { ok: true, total: BIG, lines: [       // 旧日志的那页迟到
    { ts: 1000, text: 'A#1' }, { ts: 1000, text: 'A#2' }, { ts: 1000, text: 'A#3' },
  ] });
  await tick(); await tick();
  assert.deepEqual(r.lines(), [], '旧日志的行不画进新日志的面板');

  await r.fx.reply(pb, { ok: true, total: BIG, lines: [
    { ts: 1000, text: 'B#1' }, { ts: 1000, text: 'B#2' }, { ts: 9999999999, text: 'B#3 还没到播放头' },
  ] });
  await tick(); await tick();
  assert.deepEqual(r.lines(), ['B#1', 'B#2']);
  f.flush(); await tick();
  assert.equal(offsetOf(r.fx.queue[at(r.fx, '/api/replay_page', 3)]), 2, '新日志的游标按它自己画了多少行走');
});

test('对照（变异）：回放——分页回来不认是哪一份，旧日志的那页画进新日志的面板、把新日志的游标推走', async (t) => {
  const f = frames(t);
  const bad = dropLine(REPLAY, 'if (!replayPages.live(mine)) return;');
  const r = replayRig(bad);
  const a = r.api.openReplay('a.log');
  await r.fx.reply(0, META);
  await a;
  f.flush(); await tick();
  const pa = at(r.fx, '/api/replay_page');
  const b = r.api.openReplay('b.log');
  await r.fx.reply(at(r.fx, '/api/replay/b.log'), META);
  await b;
  f.flush(); await tick();
  const pb = at(r.fx, '/api/replay_page', 2);
  await r.fx.reply(pa, { ok: true, total: BIG, lines: [
    { ts: 1000, text: 'A#1' }, { ts: 1000, text: 'A#2' }, { ts: 1000, text: 'A#3' },
  ] });
  await tick(); await tick();
  assert.deepEqual(r.lines(), ['A#1', 'A#2', 'A#3'], '变异体：B 的面板最前面三行是 A 的内容');
  await r.fx.reply(pb, { ok: true, total: BIG, lines: [
    { ts: 1000, text: 'B#1' }, { ts: 1000, text: 'B#2' }, { ts: 9999999999, text: 'B#3 还没到播放头' },
  ] });
  await tick(); await tick();
  f.flush(); await tick();
  assert.equal(offsetOf(r.fx.queue[at(r.fx, '/api/replay_page', 3)]), 5, '变异体：旧日志那页推了 3，新日志又画了 2');
});

test('回放：定位时已经有一页在路上——结果没到之前面板照旧，这页照常画；定位成了才清空、从定位结果那儿拉起', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  await opened(r);
  f.flush(); await tick();
  const pa = at(r.fx, '/api/replay_page');

  r.$('replaySeek').value = '30';
  const s = r.$('replaySeek').onchange();         // 重新定位：结果还没到，面板还停在原来的位置
  await r.fx.reply(pa, { ok: true, total: BIG, lines: [{ ts: 1000, text: '定位前发出去的那页' }] });
  await tick(); await tick();
  assert.deepEqual(r.lines(), ['定位前发出去的那页'], '定位结果还没到：这一页属于面板里现在这一份，照常画');

  await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: true, row: 100 });
  await s; await tick();
  assert.deepEqual(r.lines(), [], '定位成了：清空，从定位结果那儿重来');
  f.flush(); await tick();
  assert.equal(offsetOf(r.fx.queue[at(r.fx, '/api/replay_page', 2)]), 100, '链从定位结果那儿拉起');
});

test('对照（变异）：回放——分页回来不认是哪一份，定位成了之后旧的那页才回来，画进了重新定位后的面板', async (t) => {
  const f = frames(t);
  const run2 = async (src) => {
    const r = replayRig(src);
    await opened(r);
    f.flush(); await tick();
    const pa = at(r.fx, '/api/replay_page');
    r.$('replaySeek').value = '30';
    const s = r.$('replaySeek').onchange();
    await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: true, row: 100 });    // 先定位成：面板清空
    await s; await tick();
    await r.fx.reply(pa, { ok: true, total: BIG, lines: [{ ts: 1000, text: '定位前发出去的那页' }] });
    await tick(); await tick();
    return r.lines();
  };
  assert.deepEqual(await run2(dropLine(REPLAY, 'if (!replayPages.live(mine)) return;')),
    ['定位前发出去的那页'], '变异体：旧位置的行留在重新定位后的面板里');
  assert.deepEqual(await run2(REPLAY), [], '原版：不画');
});

test('回放：定位没成（后端报错 / 请求抛了）——播放头、游标、已经画出来的行都留在原地，进度条拨回去', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  await opened(r);
  f.flush(); await tick();
  await r.fx.reply(at(r.fx, '/api/replay_page'), { ok: true, total: BIG, lines: [{ ts: 1000, text: '第一行' }] });
  await tick(); await tick();
  assert.deepEqual(r.lines(), ['第一行']);
  r.api.stopReplay();                               // 停住播放链：下面发的请求只可能来自定位
  f.flush(); await tick();
  const sent = r.fx.queue.length;
  assert.equal(f.pending(), 0, '先证明链停着（空转对照）');

  r.$('replaySeek').value = '30';
  const s = r.$('replaySeek').onchange();
  await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: false, err: '索引还没建好' });
  await s; await tick();
  assert.deepEqual(r.banners, [['回放定位失败：索引还没建好', 3200, true]], '如实说没定位成');
  assert.equal(r.$('replayInfo').textContent, '5000 行 · 时长 01:00', '原因走横幅：信息行还是打开时写的那一句');
  assert.deepEqual(r.lines(), ['第一行'], '已经画出来的行还在');
  assert.equal(r.$('replaySeek').value, 0, '进度条拨回播放头的位置（还在 0 秒）');
  assert.equal(r.$('replayTime').textContent, '00:00');
  f.flush(); await tick();
  const pages = r.fx.queue.slice(sent).filter((q) => pathOf(q) === '/api/replay_page');
  assert.equal(pages.length, 0, '链还停着：没有为了追播放头去翻页');
  assert.equal(f.pending(), 0, '停着的还是停着（原来没在播）');

  // 原来在播的：定位没成也接着播，播放头没动
  const live = replayRig(REPLAY);
  await opened(live);                               // 链在跑
  f.flush(); await tick();
  live.$('replaySeek').value = '30';
  const s2 = live.$('replaySeek').onchange();
  assert.equal(f.pending(), 0, '等定位结果的时候链停着');
  await live.fx.fail(at(live.fx, '/api/replay_seek'), new Error('网络断了'));
  await s2; await tick();
  assert.deepEqual(live.banners, [['回放定位失败：请求没成功', 3200, true]], '请求抛了：没原因可说，就说「请求没成功」');
  assert.equal(f.pending(), 1, '接着播：链恢复了');
});

test('对照（变异）：回放——定位没成也当成了——播放头拨到目标、游标清零，面板从头快进', async (t) => {
  const f = frames(t);
  const bad = mutant(REPLAY, "  if (!j || !j.ok) {\n    const at = Math.max(0,", "  if (false) {\n    const at = Math.max(0,");
  const r = replayRig(bad);
  await opened(r);
  f.flush(); await tick();
  await r.fx.reply(at(r.fx, '/api/replay_page'), { ok: true, total: BIG, lines: [{ ts: 1000, text: '第一行' }] });
  await tick(); await tick();
  r.api.stopReplay();
  f.flush(); await tick();
  const sent = r.fx.queue.length;

  r.$('replaySeek').value = '30';
  const s = r.$('replaySeek').onchange();
  await r.fx.reply(at(r.fx, '/api/replay_seek'), { ok: false, err: '索引还没建好' });
  await s; await tick();
  assert.deepEqual(r.lines(), [], '变异体：面板被清空了');
  assert.equal(r.$('replayTime').textContent, '00:30', '变异体：播放头照样拨到了 30 秒');
  f.flush(); await tick();
  const pages = r.fx.queue.slice(sent).filter((q) => pathOf(q) === '/api/replay_page');
  assert.equal(pages.length, 1, '变异体：链起来了，为追播放头开始翻页');
  assert.match(pages[0].url, /offset=undefined&/, '变异体：游标被改成了失败结果里没有的行号（不再是原来的 1）');
});

test('回放：播放链已经跑起来之后点关闭——在途那页回来不画，也不再发新的', async (t) => {
  const f = frames(t);
  const r = replayRig(REPLAY);
  await opened(r);
  f.flush(); await tick();
  const pa = at(r.fx, '/api/replay_page');

  r.close();
  const sent = r.fx.queue.length;
  await r.fx.reply(pa, { ok: true, total: BIG, lines: [{ ts: 1000, text: '关了之后才回来' }] });
  await tick(); await tick();
  assert.deepEqual(r.lines(), [], '面板关了：在途那页回来不画');
  f.flush(); await tick();
  assert.equal(r.fx.queue.length, sent, '也不再发新的分页');
});

test('回放：打开日志的请求失败——信息行写明失败，不停在「加载中…」', async () => {
  const r = replayRig(REPLAY);
  const p = r.api.openReplay('a.log');
  await r.fx.fail(0, new Error('网络断了'));
  await p;                                        // 失败不许抛到外面
  assert.equal(r.$('replayInfo').textContent, '加载失败');

  const s = replayRig(REPLAY);
  const q = s.api.openReplay('b.log');
  await s.fx.reply(0, { ok: false, err: '日志不在了' });
  await q;
  assert.equal(s.$('replayInfo').textContent, '日志不在了', '后端给了原因就照它说');
});

test('对照（变异）：回放——打开的失败分支删掉，请求抛了异常没人接、信息行停在「加载中…」', async () => {
  const bad = dropLine(REPLAY, "if (!j || !j.ok) { $('replayInfo').textContent = (j && j.err) || '加载失败'; return; }");
  const r = replayRig(bad);
  const p = r.api.openReplay('a.log');
  const blew = assert.rejects(p, TypeError);     // 先挂上：它注定要抛
  await r.fx.fail(0, new Error('网络断了'));
  await blew;
  assert.equal(r.$('replayInfo').textContent, '加载中…', '变异体：信息行停在「加载中…」');
});
