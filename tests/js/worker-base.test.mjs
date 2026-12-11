// 页面与 worker 进程之间的直连层（web/js/workerbase.js，页面头部第二个脚本、不是 ES 模块）。
//
// 它改写页面全局的 fetch / EventSource：harness 族的请求直连 worker 进程。worker 是后台拉起的，
// 常常比页面晚就绪——这时注入的基址是空串，它靠轮询 /api/worker_endpoint 等基址。这里把它当脚本
// 跑在一个假的 window 上，定时器由测试推进（想等 10 秒还是 10 分钟都一瞬间），钉的是：worker 晚
// 就绪也等到为止、之后请求恢复直连；未分离时不白等；不归 worker 的请求原样发。每条关键行为带
// 变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { projectRoot } from './helpers/load-web.mjs';
import { mutant, tick } from './helpers/async-rig.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'workerbase.js'), 'utf8');
const NOT_YET = { ok: true, offload: true, base: '' };
const READY = { ok: true, offload: true, base: 'http://127.0.0.1:54321' };

/** 假的时钟 + 定时器队列：advance 推进时间，到点的定时器挨个跑（跑的时候新排的留到它到点）。 */
function clock() {
  let now = 0;
  const q = [];
  return {
    setTimeout: (fn, ms) => { q.push({ at: now + ms, fn }); return q.length; },
    async advance(ms) {
      const end = now + ms;
      for (let guard = 0; guard < 100000; guard++) {
        q.sort((a, b) => a.at - b.at);
        const t = q[0];
        if (!t || t.at > end) break;
        q.shift();
        now = t.at;
        t.fn();
        await tick(); await tick();
      }
      now = end;
    },
  };
}

/**
 * 跑一份 workerbase.js。answers：每次问「worker 就绪了吗」怎么答（按次序取，用完一直取最后一个；
 * 放一个 Error 表示这一次请求失败）。记录：问过几次（asked）、经过页面 fetch 发出去的地址（sent，
 * 改写之后的）、EventSource 打开的地址（opened）。
 */
function world(src, answers, injected) {
  const clk = clock();
  const asked = [], sent = [], opened = [];
  const pending = answers.slice();
  const poll = (url) => {
    asked.push(String(url));
    const j = pending.length > 1 ? pending.shift() : pending[0];
    return j instanceof Error ? Promise.reject(j) : Promise.resolve({ json: async () => j });
  };
  function ES(url) { opened.push(url); }
  ES.CLOSED = 2;
  const window = {
    __HG_WORKER__: (injected && injected.base) || '',
    __HG_WFAM__: 'proxy',
    fetch: (input) => { sent.push(String((input && input.url) || input)); return Promise.resolve({ ok: true }); },
    EventSource: ES,
  };
  vm.runInNewContext(src, { window, setTimeout: clk.setTimeout, fetch: poll, Request, EventSource: ES });
  return { window, asked, sent, opened, advance: (ms) => clk.advance(ms) };
}

test('worker 晚就绪：等到它为止，之后的请求直连 worker', async () => {
  // 前 40 次都说没就绪（6 秒的快轮询问，之后每 2 秒一次），第 41 次才就绪
  const w = world(SRC, [...Array(40).fill(NOT_YET), READY]);
  await w.advance(10000);             // 早过了「前 20 次、约 6 秒」那一段
  assert.ok(w.asked.length > 20, `先证明它还在等（已经问了 ${w.asked.length} 次）`);
  w.window.fetch('/api/harness/sessions');
  assert.deepEqual(w.sent, ['/api/harness/sessions'], '还没就绪：请求原样发，由主进程兜底转发');
  await w.advance(60000);
  const askedAtReady = w.asked.length;
  assert.ok(askedAtReady >= 41, `等到就绪为止（问了 ${askedAtReady} 次）`);
  w.window.fetch('/api/harness/sessions');
  assert.deepEqual(w.sent.slice(-1), ['http://127.0.0.1:54321/api/harness/sessions'], '就绪之后：直连 worker');
  await w.advance(30000);
  assert.equal(w.asked.length, askedAtReady, '就绪之后不再问');
});

test('对照（变异）：轮询 20 次就停——worker 晚就绪时请求一直绕主进程', async () => {
  const bad = mutant(SRC, 'if (B || _tries >= 450) return;', 'if (B || _tries >= 20) return;');
  const w = world(bad, [...Array(40).fill(NOT_YET), READY]);
  await w.advance(70000);
  w.window.fetch('/api/harness/sessions');
  assert.deepEqual(w.sent, ['/api/harness/sessions'], '变异体：worker 就绪了也不直连，还是原样发');
});

test('未分离：后端说没有 worker 可等，问一次就不问了', async () => {
  const w = world(SRC, [{ ok: true, offload: false, base: '' }]);
  await w.advance(60000);
  assert.equal(w.asked.length, 1, '不白等');
  w.window.fetch('/api/harness/sessions');
  assert.deepEqual(w.sent, ['/api/harness/sessions']);
});

test('对照（变异）：不认「未分离」——没有 worker 也一直问', async () => {
  const bad = mutant(SRC, 'if (offload === false || (offload !== true && _tries >= 20)) return;',
                     'if (offload !== true && _tries >= 20) return;');
  const w = world(bad, [{ ok: true, offload: false, base: '' }]);
  await w.advance(60000);
  assert.equal(w.asked.length, 20, '变异体：没有 worker 也问满了 20 次');
});

test('后端没说分不分离：只等前 20 次', async () => {
  const w = world(SRC, [{ ok: true, base: '' }]);
  await w.advance(60000);
  assert.equal(w.asked.length, 20);
});

test('问就绪的请求失败一次：不算数，接着问', async () => {
  const w = world(SRC, [new Error('网络抖动'), NOT_YET, NOT_YET, READY]);
  await w.advance(3000);
  assert.ok(w.asked.length >= 4, `失败之后还在问（问了 ${w.asked.length} 次）`);
  w.window.fetch('/api/proxy/status');
  assert.deepEqual(w.sent, ['http://127.0.0.1:54321/api/proxy/status'], '拿到基址了：直连');
});

test('页面加载时 worker 已经就绪：不问，直接直连', () => {
  const w = world(SRC, [], { base: 'http://127.0.0.1:54321' });
  w.window.fetch('/api/harness/sessions');
  assert.deepEqual(w.asked, []);
  assert.deepEqual(w.sent, ['http://127.0.0.1:54321/api/harness/sessions']);
});

test('不归 worker 的请求不改写；归 worker 的事件流同样直连', async () => {
  const w = world(SRC, [READY]);
  await w.advance(1000);
  w.window.fetch('/api/serial/send_raw', { method: 'POST' });
  w.window.fetch('/api/proxy/status');
  w.window.fetch('/api/claude/providers');
  new w.window.EventSource('/api/harness/v4/stream?sid=1');
  new w.window.EventSource('/api/term/stream?port=1');
  assert.deepEqual(w.sent, ['/api/serial/send_raw',
                            'http://127.0.0.1:54321/api/proxy/status',
                            'http://127.0.0.1:54321/api/claude/providers']);
  assert.deepEqual(w.opened, ['http://127.0.0.1:54321/api/harness/v4/stream?sid=1', '/api/term/stream?port=1']);
});
