// AI 浏览器脚本工具的运行器（src/harness/ai_browser_script/worker.cjs）：真跑。脚本在 node:vm 的受限上下文里执行，
// 动作经 io.call 交给这里写的假后端——不连 CDP、不连 HTTP、不写盘。
//
// 钉住的面：脚本里有哪些全局、上下文里拿不到任何一个宿主函数（拿得到就能顺着 .constructor 出去）、定位器只拼
// 选择器串且与 Playwright 的内部写法一致、每个动作发给后端的参数形状、等待压在预算以内、失败的错带 code / step
// 且接得住、给模型的栈里没有运行器自己、语法错误的行号指回脚本；宿主在它自己的调用栈上直接执行沙箱代码的
// 时刻只有脚本的同步段、错误栈的格式化（那个回调锁成沙箱自己写的一个函数、主上下文里设的也进不来）和读一条没被接住
// 的拒绝的说明；桥接点不执行脚本能换掉的代码，沙箱交来的是序列化好的文本。
//
// 每条带变异对照（改坏运行器的一处重新加载，同一组断言必须红）。只依赖 Node 内置模块。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const WORKER = path.join(ROOT, 'src', 'harness', 'ai_browser_script', 'worker.cjs');
const SRC = fs.readFileSync(WORKER, 'utf8');
const worker = load();

/** 按源码加载运行器（变异后的源码也这么加载）；不给它跑 main 的机会（module 不是 require.main）。 */
function load(mutate) {
  const mod = { exports: {} };
  new Function('require', 'module', 'exports', '__filename', '__dirname',
    mutate ? mutate(SRC) : SRC)(createRequire(WORKER), mod, mod.exports, WORKER, path.dirname(WORKER));
  return mod.exports;
}
/** 改坏运行器的一处；没命中说明对照自己失效了。 */
function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + from);
  return load(() => bad);
}
/** 跑一个「必须失败」的对照：不抛、抛的不是断言错，都说明这条用例没在测那段逻辑。 */
async function mustGoRed(fn) {
  await assert.rejects(fn, (e) => e && e.code === 'ERR_ASSERTION');
}

/** 假后端：handler(请求) 交回答复；记下每一条请求与日志。 */
function rig(mod, handler) {
  const calls = [], logs = [];
  return {
    calls, logs,
    run: (script, extra = {}) => mod.run(
      { script, budgetMs: extra.budgetMs ?? 60000, maxLen: extra.maxLen ?? 4000 },
      {
        emit: (m) => { if (m.type === 'log') logs.push(m); },
        // 留一份纯数据：深比较比的是内容
        call: async (raw) => { const req = JSON.parse(JSON.stringify(raw)); calls.push(req); return handler ? handler(req) : ok(null); },
      }),
  };
}
const ok = (value) => ({ ok: true, result: value });
const fail = (code, message, extra = {}) => ({ ok: false, err: { code, message, ...extra } });
/** 文本类动作的桩：后端把文本放在 text 里，运行器只把 text 交给脚本 */
const textish = (req) => ['snapshot', 'console', 'network', 'downloads'].includes(req.op)
  ? ok({ text: 'T:' + req.op }) : ok(null);
/** 脚本 return 的值（已解开 JSON）。 */
async function value(script, handler, extra) {
  const done = await rig(worker, handler).run(script, extra);
  assert.equal(done.ok, true, JSON.stringify(done));
  return done.result === null ? undefined : JSON.parse(done.result);
}
/** 脚本没跑完时的错误说明。 */
async function failure(script, handler, extra) {
  const done = await rig(worker, handler).run(script, extra);
  assert.equal(done.ok, false, JSON.stringify(done));
  return done.error;
}

// ---------------- 跑得起来 ----------------

test('脚本可以顶层 await、顶层 return：动作按顺序交给后端，返回值原样解开', async () => {
  const r = rig(worker, (req) => ok(req.op === 'url' ? 'https://x.test/a' : 3));
  const done = await r.run(`
const u = await page.url();
const n = await page.getByRole('button', { name: '登录' }).count();
return { u, n, twice: n * 2 };`);
  assert.equal(done.type, 'done');
  assert.equal(done.ok, true);
  assert.deepEqual(JSON.parse(done.result), { u: 'https://x.test/a', n: 3, twice: 6 });
  assert.equal(done.steps, 2);
  assert.equal(done.truncated, null);
  assert.deepEqual(r.calls.map((c) => c.id), [1, 2]);
  assert.deepEqual(r.calls.map((c) => c.op), ['url', 'loc_count']);
  assert.deepEqual(r.calls[1].params, { ref: { selector: 'internal:role=button[name="登录"i]', label: 'button "登录"' } });
  // 对照：答复不按 JSON 解开——脚本拿到的是一串文本，不是数字
  const bad = mutant('undefined : parse(result); },', 'undefined : result; },');
  const rb = rig(bad, (req) => ok(3));
  const got = await rb.run('return await page.getByRole("button").count();');
  assert.equal(JSON.parse(got.result), '3');
});

test('脚本返回 undefined 是 null；函数、Symbol 这类转不成 JSON 的也是 null', async () => {
  assert.equal(await value('return undefined;'), undefined);
  assert.equal(await value('return (() => 1);'), undefined);
  assert.equal(await value('return Symbol("s");'), undefined);
  assert.deepEqual(await value('return [1, "a", null, true, { k: [2] }];'), [1, 'a', null, true, { k: [2] }]);
});

test('返回值太长：带回截断标记（全长加前面一截），不把整段塞给后端', async () => {
  const done = await rig(worker).run("return 'x'.repeat(200);", { maxLen: 50 });
  assert.equal(done.ok, true);
  assert.equal(done.result, null);
  assert.equal(done.truncated.total, 202);           // JSON 文本的全长（含两端的引号）
  assert.equal(done.truncated.head.length, 50);
  assert.ok(done.truncated.head.startsWith('"xxxx'));
  const fit = await rig(worker).run("return 'x'.repeat(48);", { maxLen: 50 });
  assert.equal(fit.truncated, null);
  assert.equal(fit.result, '"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"');
});

test('返回值转不成 JSON（循环引用）：说清楚要返回纯数据', async () => {
  const e = await failure('const o = {}; o.self = o; return o;');
  assert.equal(e.code, 'return');
  assert.match(e.message, /纯数据/);
});

// ---------------- 定位器只拼选择器串 ----------------

const S = (body) => 'return [' + body.join(',\n  ') + '];';

test('定位器入口拼出的选择器串与 Playwright 的内部写法一致，拼的时候不找后端', async () => {
  const r = rig(worker);
  const done = await r.run(S([
    "page.getByRole('button', { name: '登录' }).toString()",
    "page.getByRole('button', { name: '登录', exact: true }).toString()",
    "page.getByRole('button', { name: 'Say \"hi\"' }).toString()",
    "page.getByRole('button', { name: /lo?go/i }).toString()",
    "page.getByRole('checkbox', { checked: true }).toString()",
    "page.getByRole('heading', { level: 2 }).toString()",
    "page.getByRole('option', { includeHidden: true, selected: false }).toString()",
    "page.getByRole('textbox', { disabled: true, expanded: true, pressed: true }).toString()",
    "page.getByText('完成').toString()",
    "page.getByText('完成', { exact: true }).toString()",
    "page.getByText(/完成|好了/).toString()",
    "page.getByLabel('用户名').toString()",
    "page.getByLabel('用户名', { exact: true }).toString()",
    "page.getByPlaceholder('搜索').toString()",
    "page.getByAltText('logo').toString()",
    "page.getByTitle('关闭').toString()",
    "page.getByTestId('save').toString()",
    "page.locator('#save').toString()",
    "page.locator('e12').toString()",
    "page.locator('[ref=e12]').toString()",
    "page.locator('text=你好').toString()",
    "page.locator('e12').toString() === page.locator('[ref=e12]').toString()",
  ]));
  assert.deepEqual(JSON.parse(done.result), [
    'internal:role=button[name="登录"i]',
    'internal:role=button[name="登录"s]',
    'internal:role=button[name="Say \\"hi\\""i]',
    'internal:role=button[name=/lo?go/i]',
    'internal:role=checkbox[checked=true]',
    'internal:role=heading[level=2]',
    'internal:role=option[selected=false][include-hidden=true]',
    'internal:role=textbox[disabled=true][expanded=true][pressed=true]',
    'internal:text="完成"i',
    'internal:text="完成"s',
    'internal:text=/完成|好了/',
    'internal:label="用户名"i',
    'internal:label="用户名"s',
    'internal:attr=[placeholder="搜索"i]',
    'internal:attr=[alt="logo"i]',
    'internal:attr=[title="关闭"i]',
    'internal:testid=[data-testid="save"s]',
    '#save',
    'ref=e12',
    'ref=e12',
    'text=你好',
    true,
  ]);
  assert.equal(r.calls.length, 0, '拼选择器不该找后端');
  // 对照：裸引用号不当成 ref=（当成标签名叫 e12 的 CSS 选择器）
  const bad = mutant("if (/^e\\d+$/.test(sel)) return 'ref=' + sel;", 'if (false) return sel;');
  assert.equal((await rig(bad).run("return page.locator('e12').toString();")).result, '"e12"');
});

test('组合：first / last / nth / filter；页级 locator 带过滤条件；正则与属性值里的特殊字符转义', async () => {
  const got = await value(S([
    "page.locator('li').first().toString()",
    "page.locator('li').last().toString()",
    "page.locator('li').nth(2).toString()",
    "page.locator('ul > li').filter({ hasText: '确定' }).toString()",
    "page.locator('ul > li').filter({ hasText: /确\\d/ }).toString()",
    "page.locator('ul').filter({ has: page.getByRole('link') }).toString()",
    "page.locator('ul').filter({ hasNot: page.getByRole('link') }).toString()",
    "page.locator('li').filter({ hasNotText: '删除' }).toString()",
    "page.locator('li').filter({ visible: true }).toString()",
    "page.locator('ul', { hasText: '菜单', visible: true }).toString()",
    "page.getByText(/a>>b\"c/).toString()",
    "page.getByPlaceholder('a\"b\\\\c').toString()",
    "page.locator('e12').first().toString()",
    "page.locator('.card').locator('a').toString()",
    "page.locator('.card').locator('a', { hasText: '丙' }).first().toString()",
    "page.getByRole('list').locator(page.getByRole('link')).toString()",
  ]));
  assert.deepEqual(got, [
    'li >> nth=0',
    'li >> nth=-1',
    'li >> nth=2',
    'ul > li >> internal:has-text="确定"i',
    'ul > li >> internal:has-text=/确\\d/',
    'ul >> internal:has="internal:role=link"',
    'ul >> internal:has-not="internal:role=link"',
    'li >> internal:has-not-text="删除"i',
    'li >> visible=true',
    'ul >> internal:has-text="菜单"i >> visible=true',
    'internal:text=/a\\>\\>b\\"c/',
    'internal:attr=[placeholder="a\\"b\\\\c"i]',
    'ref=e12 >> nth=0',
    '.card >> a',
    '.card >> a >> internal:has-text="丙"i >> nth=0',
    'internal:role=list >> internal:role=link',
  ]);
  // 定位器上再往下找：名字说清是「谁里面的谁」，给界面上看的人
  const r2 = rig(worker);
  await r2.run("await page.locator('.card').locator('a').click(); return 1;");
  assert.deepEqual(r2.calls[0].params, { ref: { selector: '.card >> a', label: '.card 里的 a' }, double: false, timeout: 3 });
  // 对照：locator.locator 不再往下串——拼出来只剩子选择器
  const bad2 = mutant("return this._sub(this._s + ' >> ' + child._s, this._n + ' 里的 ' + child._n);", 'return child;');
  const rb2 = rig(bad2);
  const got2 = await rb2.run("return page.locator('.card').locator('a').toString();");
  assert.equal(got2.result, '"a"');
  // nth 的下标：非负整数，别的报参数错
  const e = await failure("return page.locator('li').nth(-1);");
  assert.equal(e.code, 'argument');
  assert.match(e.message, /非负整数/);
  assert.equal(await value("return page.locator('li').nth(1.9).toString();"), 'li >> nth=1');
  const e3 = await failure("return page.locator('li').filter({ has: '#a' });");
  assert.equal(e3.code, 'argument');
  assert.match(e3.message, /has 要给一个定位器/);
});

// ---------------- 动作发给后端的参数 ----------------

test('定位器动作：落点是 {selector, label}，等待按秒、默认 3 秒、至多 30 秒', async () => {
  const r = rig(worker, (req) => (req.op === 'loc_option' ? ok(1) : ok(null)));
  const done = await r.run(`
const b = page.getByRole('button', { name: '登录' });
await b.click();
await b.click({ button: 'right', double: true, timeout: 5000 });
await b.click({ timeout: 999999 });
await b.click({ timeout: -5 });
await b.dblclick();
await b.fill('hi');
await b.fill('hi', { timeout: 250 });
await b.type('abc');
await b.press('Enter');
await b.check(); await b.uncheck(); await b.setChecked(true); await b.setChecked(0);
await b.hover(); await b.scrollIntoViewIfNeeded();
await b.selectOption('v');
await b.selectOption({ index: 1 }, { timeout: 800 });
await b.selectOption({ label: '二' }, { timeout: 1500 });
await page.getByRole('link').dragTo(page.getByRole('link', { name: '2' }));
await page.getByRole('link').dragTo({ x: 5, y: 6 });
return 1;`);
  assert.equal(done.ok, true, JSON.stringify(done));
  assert.deepEqual(r.calls.map((c) => c.op), [
    'click', 'click', 'click', 'click', 'click', 'type', 'type', 'type', 'press', 'check', 'check', 'check', 'check',
    'hover', 'scroll', 'select', 'loc_option', 'select', 'select', 'drag', 'drag']);
  const p = r.calls.map((c) => c.params);
  const REF = { selector: 'internal:role=button[name="登录"i]', label: 'button "登录"' };
  assert.deepEqual(p[0], { ref: REF, double: false, timeout: 3 });
  assert.deepEqual(p[1], { ref: REF, button: 'right', double: true, timeout: 5 });
  assert.equal(p[2].timeout, 30);              // 给得再大也只等 30 秒
  assert.equal(p[3].timeout, 3);               // 给负数：按缺省
  assert.deepEqual(p[4], { ref: REF, double: true, timeout: 3 });
  assert.deepEqual(p[5], { ref: REF, text: 'hi', clear: true, timeout: 3 });
  assert.deepEqual(p[6], { ref: REF, text: 'hi', clear: true, timeout: 0.25 });
  assert.deepEqual(p[7], { ref: REF, text: 'abc', clear: false, slow: true, timeout: 3 });
  assert.deepEqual(p[8], { ref: REF, key: 'Enter', timeout: 3 });
  assert.deepEqual(p[9], { ref: REF, checked: true, timeout: 3 });
  assert.deepEqual(p[10], { ref: REF, checked: false, timeout: 3 });
  assert.deepEqual(p[11], { ref: REF, checked: true, timeout: 3 });
  assert.deepEqual(p[12], { ref: REF, checked: false, timeout: 3 });
  assert.deepEqual(p[13], { ref: REF, timeout: 3 });
  assert.deepEqual(p[14], { ref: REF, timeout: 3 });
  assert.deepEqual(p[15], { ref: REF, value: 'v', label: 'v', timeout: 3 });      // 字符串：值与文字一起给
  assert.deepEqual(p[16], { ref: REF, index: 1, timeout: 0.8 });
  assert.deepEqual(p[17], { ref: REF, value: 1, timeout: 0.8 });                  // 第二步带着第一步读回的值
  assert.deepEqual(p[18], { ref: REF, label: '二', timeout: 1.5 });
  assert.deepEqual(p[19], { ref: { selector: 'internal:role=link', label: 'link' },
                            to_ref: { selector: 'internal:role=link[name="2"i]', label: 'link "2"' } });
  assert.deepEqual(p[20], { ref: { selector: 'internal:role=link', label: 'link' }, to_x: 5, to_y: 6 });
  // 对照：fill 默认不清空 / 多选数组被悄悄只选第一项
  const e = await failure("await page.locator('#s').selectOption(['a', 'b']);");
  assert.equal(e.code, 'argument');
  assert.match(e.message, /一次只选一项/);
  const bad = mutant('clear: true, timeout: cap(o && o.timeout, ACTION_MAX, 3000) });', 'clear: false, timeout: cap(o && o.timeout, ACTION_MAX, 3000) });');
  const rb = rig(bad);
  await rb.run("await page.locator('#a').fill('x');");
  assert.equal(rb.calls[0].params.clear, false);
});

test('等待压在这份脚本剩下的预算以内：给了再长的等待也不许超过总预算', async () => {
  const r = rig(worker);
  await r.run(`
await page.getByRole('button').click({ timeout: 30000 });
await page.goto('https://x.test', { timeout: 60000 });
await page.waitForTimeout(99999);
await page.locator('#a').waitFor({ state: 'visible', timeout: 30000 });
return 1;`, { budgetMs: 2000 });
  assert.deepEqual(r.calls.map((c) => c.op), ['click', 'goto', 'wait', 'loc_wait']);
  for (const c of [r.calls[0], r.calls[1], r.calls[3]]) {
    assert.ok(c.params.timeout > 1 && c.params.timeout <= 2, '等待应压到剩余预算（约 2 秒）以内，实际 ' + c.params.timeout);
  }
  assert.ok(r.calls[2].params.ms > 1000 && r.calls[2].params.ms <= 2000, '固定等待也压到剩余预算以内');
  // 对照：不压（给了多少就是多少）
  const bad = mutant('return Math.max(50, Math.min(t, left)) / 1000;', 'return Math.max(50, t) / 1000;');
  const rb = rig(bad);
  await rb.run("await page.getByRole('button').click({ timeout: 30000 });", { budgetMs: 2000 });
  assert.equal(rb.calls[0].params.timeout, 30);
});

test('定位器读取与等待：不等的读取不带 timeout；evaluate 把页面函数的原文与参数交给后端', async () => {
  const r = rig(worker);
  const done = await r.run(`
const l = page.locator('li');
await l.count();
await l.allTextContents();
await l.allInnerTexts();
await l.textContent();
await l.innerText({ timeout: 1000 });
await l.getAttribute('href');
await l.inputValue(); await l.isChecked(); await l.isEnabled();
await l.isVisible();
await l.evaluate(el => el.tagName);
await l.evaluate((el, x) => x + 1, 41);
await l.evaluateAll(els => els.length);
await l.waitFor();
await l.waitFor({ state: 'hidden', timeout: 1000 });
return 1;`);
  assert.equal(done.ok, true, JSON.stringify(done));
  const REF = { selector: 'li', label: 'li' };
  assert.deepEqual(r.calls.map((c) => [c.op, c.params]), [
    ['loc_count', { ref: REF }],
    ['loc_all', { ref: REF, what: 'textContent' }],
    ['loc_all', { ref: REF, what: 'innerText' }],
    ['loc_read', { ref: REF, what: 'textContent', timeout: 3 }],
    ['loc_read', { ref: REF, what: 'innerText', timeout: 1 }],
    ['loc_read', { ref: REF, what: 'getAttribute', arg: 'href', timeout: 3 }],
    ['loc_read', { ref: REF, what: 'inputValue', timeout: 3 }],
    ['loc_read', { ref: REF, what: 'isChecked', timeout: 3 }],
    ['loc_read', { ref: REF, what: 'enabled', timeout: 3 }],
    ['loc_read', { ref: REF, what: 'visible' }],
    ['loc_eval', { ref: REF, fn: 'el => el.tagName', timeout: 3 }],
    ['loc_eval', { ref: REF, fn: '(el, x) => x + 1', arg: 41, timeout: 3 }],
    ['loc_eval', { ref: REF, fn: 'els => els.length', all: true }],
    ['loc_wait', { ref: REF, state: 'visible', timeout: 3 }],
    ['loc_wait', { ref: REF, state: 'hidden', timeout: 1 }],
  ]);
  // 对照：isVisible 不该带 timeout（它不等待）
  const bad = mutant("isVisible() { return this._call('loc_read', { what: 'visible' }); }",
    "isVisible() { return this._call('loc_read', { what: 'visible', timeout: 3 }); }");
  const rb = rig(bad);
  await rb.run("await page.locator('li').isVisible();");
  assert.equal(rb.calls[0].params.timeout, 3);
  // evaluate 要的是函数：不是函数的字符串报参数错
  const e = await failure("return await page.locator('li').evaluate('不是函数');");
  assert.equal(e.code, 'argument');
  assert.match(e.message, /要给一个函数/);
});

test('page 级动作：导航、读页面、等待、坐标与键盘、页级快捷的参数形状', async () => {
  const r = rig(worker, (req) => req.op === 'screenshot' ? ok({ path: 'D:/shot.png' }) : textish(req));
  const done = await r.run(`
await page.goto('https://x.test/a');
await page.goto('https://x.test/a', { waitUntil: 'domcontentloaded', timeout: 20000 });
await page.goto('https://x.test/a', { waitUntil: 'networkidle' });
await page.back(); await page.forward();
await page.reload(); await page.reload({ waitUntil: 'domcontentloaded' });
const snap = await page.snapshot();
const con = await page.console({ tail: 5, level: 'error', liveSeconds: 2 });
const net = await page.network({ seconds: 3, filter: 'api' });
const dl = await page.downloads({ wait: 5 });
await page.evaluate(() => document.title);
await page.evaluate('document.title');
await page.evaluate((a) => a);
await page.waitForSelector('text=完成');
await page.waitForSelector('e3', { state: 'attached', timeout: 5000 });
await page.waitForURL('**/dashboard', { timeout: 1500 });
await page.waitForLoadState('domcontentloaded');
await page.waitForLoadState('networkidle');
await page.waitForFunction(() => window.ready, undefined, { timeout: 900 });
await page.waitForFunction(n => document.querySelector('.p')?.textContent === String(n), 3);
await page.waitForTimeout(500);
await page.mouse.click(3, 4, { button: 'right' });
await page.mouse.move(1, 2);
await page.mouse.wheel(0, 300);
await page.keyboard.press('Enter');
await page.keyboard.type('ab');
await page.keyboard.insertText('ab');
await page.drag(page.getByRole('img'), { x: 9, y: 8 });
const shot = await page.screenshot({ full: true });
await page.click('#a');
await page.fill('#a', 'x');
await page.press('#a', 'Tab');
await page.hover('#a'); await page.check('#c'); await page.uncheck('#c');
await page.selectOption('#s', 'v');
await page.dblclick('#a');
return { snap, con, net, dl, shot };`);
  assert.equal(done.ok, true, JSON.stringify(done));
  assert.deepEqual(JSON.parse(done.result), {
    snap: 'T:snapshot', con: 'T:console', net: 'T:network', dl: 'T:downloads', shot: { path: 'D:/shot.png' } });
  assert.deepEqual(r.calls.map((c) => [c.op, c.params]), [
    ['goto', { url: 'https://x.test/a', timeout: 10 }],
    ['goto', { url: 'https://x.test/a', waitUntil: 'domcontentloaded', timeout: 20 }],
    ['goto', { url: 'https://x.test/a', waitUntil: 'networkidle', timeout: 10 }],     // 不认识的交给后端报
    ['back', {}], ['forward', {}],
    ['reload', { timeout: 10 }], ['reload', { waitUntil: 'domcontentloaded', timeout: 10 }],
    ['snapshot', {}],
    ['console', { tail: 5, level: 'error', live_seconds: 2 }],
    ['network', { seconds: 3, filter: 'api' }],
    ['downloads', { wait: 5 }],
    ['page_eval', { fn: '() => document.title' }],
    ['page_eval', { expr: 'document.title' }],
    ['page_eval', { fn: '(a) => a' }],                                               // 没给参数就不带
    ['page_wait_selector', { selector: 'text=完成', label: 'text=完成', state: 'visible', timeout: 3 }],
    ['page_wait_selector', { selector: 'ref=e3', label: '引用 e3', state: 'attached', timeout: 5 }],
    ['page_wait_url', { url: '**/dashboard', timeout: 1.5 }],
    ['page_wait_load', { state: 'domcontentloaded', timeout: 3 }],
    ['page_wait_load', { state: 'networkidle', timeout: 3 }],
    ['page_wait_function', { fn: '() => window.ready', timeout: 0.9 }],               // undefined 的参数不传
    ['page_wait_function', { fn: "n => document.querySelector('.p')?.textContent === String(n)", arg: 3, timeout: 3 }],
    ['wait', { ms: 500 }],
    ['click', { x: 3, y: 4, button: 'right' }],
    ['hover', { x: 1, y: 2 }],
    ['scroll', { dx: 0, dy: 300, x: 1, y: 2 }],          // 滚在鼠标刚被放到的位置
    ['press', { key: 'Enter' }],
    ['type', { text: 'ab', slow: true }],
    ['type', { text: 'ab' }],
    ['drag', { ref: { selector: 'internal:role=img', label: 'img' }, to_x: 9, to_y: 8 }],
    ['screenshot', { full: true }],
    ['click', { ref: { selector: '#a', label: '#a' }, double: false, timeout: 3 }],
    ['type', { ref: { selector: '#a', label: '#a' }, text: 'x', clear: true, timeout: 3 }],
    ['press', { ref: { selector: '#a', label: '#a' }, key: 'Tab', timeout: 3 }],
    ['hover', { ref: { selector: '#a', label: '#a' }, timeout: 3 }],
    ['check', { ref: { selector: '#c', label: '#c' }, checked: true, timeout: 3 }],
    ['check', { ref: { selector: '#c', label: '#c' }, checked: false, timeout: 3 }],
    ['select', { ref: { selector: '#s', label: '#s' }, value: 'v', label: 'v', timeout: 3 }],
    ['click', { ref: { selector: '#a', label: '#a' }, double: true, timeout: 3 }],
  ]);
  // 对照：字符串的 evaluate 当表达式发（expr），不是包成函数
  const bad = mutant("if (typeof fn === 'string' && !looksLikeFn(fn)) return fc.call('page_eval', { expr: fnSrc(fn, 'evaluate', true) });",
    "if (false) return null;");
  const rb = rig(bad);
  const got2 = await rb.run("try { await page.evaluate('document.title'); return 'ok'; } catch (e) { return 'err:' + e.code; }");
  assert.equal(got2.ok, true, JSON.stringify(got2));
  assert.equal(JSON.parse(got2.result), 'err:argument');
  assert.equal(rb.calls.length, 0);
});

test('mouse.wheel 滚在鼠标最近一次所在的位置：挪过的坐标、定位器点过与悬停过的落点都算；哪儿都没放过就不带坐标', async () => {
  const spots = { click: [50, 70], hover: [60, 80] };
  const backend = (req) => (spots[req.op] ? ok({ x: spots[req.op][0], y: spots[req.op][1], text: 'T' }) : ok(null));
  const script = `
await page.mouse.wheel(0, 10);
await page.mouse.move(1, 2);
await page.mouse.wheel(0, 20);
await page.locator('#a').click();
await page.mouse.wheel(0, 30);
await page.getByRole('link').first().hover();
await page.mouse.wheel(5, 40);
return 'done';`;
  const r = rig(worker, backend);
  const done = await r.run(script);
  assert.equal(done.ok, true, JSON.stringify(done));
  assert.deepEqual(r.calls.filter((c) => c.op === 'scroll').map((c) => c.params), [
    { dx: 0, dy: 10 }, { dx: 0, dy: 20, x: 1, y: 2 }, { dx: 0, dy: 30, x: 50, y: 70 }, { dx: 5, dy: 40, x: 60, y: 80 }]);
  // 坐标动作没成功（后端报错、脚本接住了）：不算放过，滚轮还是不带坐标
  const r3 = rig(worker, (req) => (req.op === 'hover' ? fail('blocked', '被盖住') : ok(null)));
  const got3 = await r3.run("try { await page.mouse.move(1, 2); } catch (e) {} await page.mouse.wheel(0, 30); return 1;");
  assert.equal(got3.ok, true, JSON.stringify(got3));
  assert.deepEqual(r3.calls.filter((c) => c.op === 'scroll').map((c) => c.params), [{ dx: 0, dy: 30 }]);
  // 对照两处：定位器的落点不记了；坐标动作的位置不记了——同一个脚本的后几次滚轮都不带坐标
  const whereAt = "if (r && typeof r.x === 'number' && typeof r.y === 'number') S.mouseAt = [r.x, r.y];";
  const rb = rig(mutant(whereAt, 'void 0;'), backend);
  await rb.run(script);
  assert.deepEqual(rb.calls.filter((c) => c.op === 'scroll').map((c) => c.params),
    [{ dx: 0, dy: 10 }, { dx: 0, dy: 20, x: 1, y: 2 }, { dx: 0, dy: 30, x: 1, y: 2 }, { dx: 5, dy: 40, x: 1, y: 2 }]);
  const rb2 = rig(mutant('return p.then(function (r) { S.mouseAt = [Number(x), Number(y)]; return r; });',
    'return p;'), backend);
  await rb2.run(script);
  assert.deepEqual(rb2.calls.filter((c) => c.op === 'scroll').map((c) => c.params),
    [{ dx: 0, dy: 10 }, { dx: 0, dy: 20 }, { dx: 0, dy: 30, x: 50, y: 70 }, { dx: 5, dy: 40, x: 60, y: 80 }]);
});

// ---------------- 错误 ----------------

test('动作失败抛的错带 code / step / op；脚本接得住接着往下走', async () => {
  const failClick = (req) => (req.op === 'click' ? fail('timeout', '等了 3 秒', { step: 7, op: 'click' }) : ok(1));
  const got = await value(`
let got = null;
try { await page.getByRole('button').click(); }
catch (e) { got = { name: e.name, code: e.code, step: e.step, op: e.op, msg: e.message,
                    isErr: e instanceof Error, plain: e.constructor === Error, str: String(e) }; }
const after = await page.url();
return { got, after };`, failClick);
  assert.deepEqual(got, { got: {
    name: 'BrowserError', code: 'timeout', step: 7, op: 'click', msg: '等了 3 秒',
    isErr: true, plain: false, str: 'BrowserError: 等了 3 秒' }, after: 1 });
  // 没给 step / code：step 补这条动作的序号，code 归 page
  const got2 = await value("try { await page.url(); } catch (e) { return [e.code, e.step]; }",
    () => ({ ok: false, err: { message: '炸了' } }));
  assert.deepEqual(got2, ['page', 1]);
  // 参数错在运行器里就抛（不等后端）
  for (const [script, re] of [
    ["page.getByRole('button').fill('  ');", /非空字符串/],
    ["page.goto('');", /非空字符串/],
    ["page.locator('').count();", /非空字符串/],
    ["page.getByRole('');", /非空字符串/],
  ]) {
    const e = await failure('await ' + script);
    assert.equal(e.code, 'argument', script);
    assert.match(e.message, re);
  }
});

test('没接住的失败：交回 code / step / op 与脚本自己的栈；栈里没有运行器的文件', async () => {
  const handler = (req) => (req.op === 'click' ? fail('timeout', 'boom', { op: 'click' }) : ok(1));
  const e = await failure("const u = await page.url();\nawait page.getByRole('button').click();\nreturn u;", handler);
  assert.equal(e.name, 'BrowserError');
  assert.equal(e.code, 'timeout');
  assert.equal(e.step, 2);
  assert.equal(e.op, 'click');
  assert.equal(e.message, 'boom');
  assert.match(e.stack, /^BrowserError: boom\n\s+at .*script\.js:2:\d+/);
  assert.ok(!/\.cjs|fc-sandbox/.test(e.stack), e.stack);
  // 脚本自己抛的：同步抛、await 之后再抛、抛字符串
  const a = await failure("function inner() { throw new Error('x'); }\nfunction outer() { inner(); }\nouter();");
  assert.equal(a.name, 'Error');
  assert.equal(a.code, null);
  assert.match(a.stack, /^Error: x\n\s+at inner \(script\.js:1:\d+\)\n\s+at outer \(script\.js:2:\d+\)\n\s+at script\.js:3:\d+$/);
  const b = await failure("await page.url();\nthrow new TypeError('后来才炸');");
  assert.equal(b.name, 'TypeError');
  assert.match(b.stack, /^TypeError: 后来才炸\n\s+at .*script\.js:2:\d+/);
  const c = await failure("throw '就是一段文字';");
  assert.deepEqual([c.name, c.code, c.message, c.stack], ['Throw', 'throw', '就是一段文字', '']);
  // 对照：不过滤栈（运行器的帧与路径原样带出去）
  const bad = mutant("if (/^\\s+at .*script\\.js:\\d+:\\d+/.test(l)) { out.push(l); n++; }",
    "if (/^\\s+at /.test(l)) { out.push(l); n++; }");
  const rb = rig(bad);
  const done = await rb.run("function inner() { throw new Error('x'); }\nfunction outer() { inner(); }\nouter();");
  assert.match(done.error.stack, /node:vm|eval at load|fc-sandbox/, '变异后运行器自己的帧进了栈：' + done.error.stack);
});

test('动作失败的那个错在微任务里造：它的调用栈上没有运行器的函数（同步段里脚本自造的错才带着）', async () => {
  // 同步段跑在运行器的调用栈上（runInContext 之下）：脚本在那里造的错，栈里带着运行器的帧。其余时候——答复到达后的
  // 续体、定时器回调——栈上没有运行器的函数
  const SCRIPT = `
const HOST = /eval at load|worker\\.cjs|node:vm/;
const out = { syncOwn: HOST.test(new Error('同步段').stack) };
try { await page.getByRole('button').click(); } catch (e) { out.action = HOST.test(e.stack); }
await page.url();
try { throw new TypeError('后来才炸'); } catch (e) { out.asyncOwn = HOST.test(e.stack); }
out.timer = '还没跑';
setTimeout(() => { try { throw new TypeError('定时器里'); } catch (e) { out.timer = HOST.test(e.stack); } }, 5);
await new Promise((r) => setTimeout(r, 40));
return out;`;
  const got = await value(SCRIPT, (req) => (req.op === 'click' ? fail('timeout', 'boom') : ok(1)));
  assert.deepEqual(got, { syncOwn: true, action: false, asyncOwn: false, timer: false });
  // 对照：定时器回调回到运行器的调用栈上执行（tick 里直接调）——同一个回调里造的错就带上了运行器的帧
  const bad = mutant('if (due.length) later(function () { runDue(due); });', 'runDue(due);');
  const rb = rig(bad, () => ok(1));
  const done = await rb.run(SCRIPT);
  assert.equal(JSON.parse(done.result).timer, true);
});

test('错误栈的格式化回调（Error.prepareStackTrace）锁成沙箱自己写的一个函数：脚本设它不生效，主上下文里设的也进不来', async () => {
  // V8 取这个回调的规矩：错误所属那一套 Error 上它是函数就用，不是函数就退回整个进程共用的那一个（主上下文的）。两个方向
  // 都得堵——脚本设得上，运行器每读一次任何错误的 stack 都会在自己的调用栈上执行脚本的函数；锁成 undefined，主上下文里
  // 谁设过，沙箱读栈时执行的就是那个函数，它交回来的宿主对象原样落到脚本手里
  const LOCK_OBJ = '{ value: stackFormat, writable: false, configurable: false, enumerable: false }';
  const LOCK_LINE = "  Object.defineProperty(Error, 'prepareStackTrace', " + LOCK_OBJ + ");\n";
  const hostPS = Error.prepareStackTrace;
  const got = await value(`
const out = { locked: typeof Error.prepareStackTrace, sandboxOwn: Error.prepareStackTrace.constructor === Function,
  enumerable: Object.getOwnPropertyDescriptor(Error, 'prepareStackTrace').enumerable };
Error.prepareStackTrace = (e, sites) => sites;                      // 非严格模式下赋值：静默不生效
out.afterAssign = typeof Error.prepareStackTrace;
out.stackType = typeof new Error('x').stack;
try { Object.defineProperty(Error, 'prepareStackTrace', { value: (e, s) => s }); out.redefine = '成了'; }
catch (e) { out.redefine = e.name; }                                 // 重新定义：抛
try { Function('Error', '"use strict"; Error.prepareStackTrace = 1;')(Error); out.strictAssign = '成了'; }
catch (e) { out.strictAssign = e.name; }                             // 严格模式下赋值：抛
class X extends Error {}
X.prepareStackTrace = (e, s) => s;                                   // 子类上设了也白设：V8 只认全局那一个
out.subStackType = typeof new X('x').stack;
out.deleteOk = delete Error.prepareStackTrace;
return out;`);
  assert.deepEqual(got, { locked: 'function', sandboxOwn: true, enumerable: false, afterAssign: 'function', stackType: 'string',
    redefine: 'TypeError', strictAssign: 'TypeError', subStackType: 'string', deleteOk: false });
  assert.equal(Error.prepareStackTrace, hostPS);                      // 宿主这边：没被脚本动过
  // 对照：锁那一行不写 enumerable——属性是取样那次赋值建的，可枚举是 true，Object.keys(Error) 里就多一个键
  const loose = await rig(mutant(LOCK_OBJ, LOCK_OBJ.replace(', enumerable: false', '')))
    .run("return Object.getOwnPropertyDescriptor(Error, 'prepareStackTrace').enumerable;");
  assert.equal(JSON.parse(loose.result), true);
  // 反向：主上下文里有人把回调设成「交回一个宿主对象」——沙箱读栈拿到的必须还是字符串，那个函数一次都不该被调
  const REV = `
const a = new Error('x').stack, b = new TypeError('t').stack;
let esc = 'none';
try { const C = a && a.hostBox && a.hostBox.constructor; esc = C ? (C === Object ? 'sandbox Object' : 'FOREIGN') : 'no hostBox'; }
catch (x) { esc = 'threw ' + x.name; }
return [typeof a, esc, typeof b].join(' / ');`;
  const withHost = async (mod) => {
    const saved = Error.prepareStackTrace;
    let calls = 0;
    Error.prepareStackTrace = () => { calls++; return { hostBox: { a: 1 } }; };
    try {
      const d = await rig(mod).run(REV);
      return [JSON.parse(d.result), calls];
    } finally { Error.prepareStackTrace = saved; }                    // 对照把进程级的回调换掉了：还原
  };
  assert.deepEqual(await withHost(worker), ['string / no hostBox / string', 0]);
  assert.deepEqual(await withHost(mutant(LOCK_OBJ, '{ value: undefined, writable: false, configurable: false, enumerable: false }')),
    ['object / FOREIGN / object', 2]);                                // 对照：锁成 undefined 就进来了
  // 对照：锁去掉——同一个脚本就把回调设上了，错误栈变成了帧数组，运行器的帧（同步段跑在它的调用栈上）进得了脚本。
  // 帧上的函数、this 交不交得出是 V8 的行为，版本边界写在这里：Node 24.19.0（V8 13.6）上实测的规矩是「从第一个严格模式
  // 函数帧起（含）截断」——读栈函数自己是严格的话连第 0 帧也交不出；跨 context 不是过滤条件（主上下文里非严格的宿主函数
  // 照样交得出沙箱的非严格函数）。修前没漏，是因为脚本紧邻的 start、node:vm 的 runInContext、运行器的 execute / run
  // 都是严格函数。所以下面不断言「哪几帧是 undefined」——那会把本版本 V8 的行为写成预期——只断言版本无关的那一条：
  // 交得出的函数、对象里没有沙箱以外的
  const done = await rig(mutant(LOCK_LINE, '')).run(`
Error.prepareStackTrace = (e, sites) => sites;
const sites = new Error().stack;
// 拿到的东西属于哪一套：构造器的构造器还是沙箱的 Function，就是脚本自己的。只做比较，不调用拿到的任何东西
const foreign = (v) => { try { return !!(v && v.constructor && v.constructor.constructor !== Function); } catch (x) { return 'threw ' + x.name; } };
const fn = (s) => { let f; try { f = s.getFunction(); } catch (x) { f = undefined; } return f === undefined ? 'undefined' : (foreign(f) ? 'FOREIGN' : 'sandbox'); };
const self = (s) => { let t; try { t = s.getThis(); } catch (x) { t = undefined; } return t === undefined ? false : foreign(t); };
return { set: typeof Error.prepareStackTrace, isArray: Array.isArray(sites), n: sites.length,
  files: sites.map((s) => String(s.getFileName()).split(/[\\\\/]/).pop()),
  fns: sites.map(fn), thises: sites.map(self) };`);
  const open = JSON.parse(done.result);
  assert.deepEqual([open.set, open.isArray, open.n > 3], ['function', true, true], done.result);
  assert.ok(open.files.some((f) => /worker\.cjs|eval at load|node:vm/.test(f)), done.result);
  // 任何一帧都交不出沙箱以外的函数、对象。上一条说的是「没有」，得有凭据证明这个读法看得见「有」：Node 24.19.0 上读栈
  // 那一帧（脚本自己的函数）交得出函数。换了 node 这一条红、上面几条没红，是 V8 的截断行为变了，不是运行器坏了
  assert.ok(open.fns.every((x) => x === 'undefined' || x === 'sandbox'), done.result);
  assert.ok(open.thises.every((x) => x === false), done.result);
  assert.ok(open.fns.includes('sandbox'), done.result);
});

test('锁定的那个格式化函数借调用污染不了：脚本拿它当普通函数调、塞进自己的假帧，之后真实的栈照常', async () => {
  // 脚本读得到这个函数，也就调得了它。「帧怎么转成字符串」是环境装起来的时候取的样（那时上下文里还没有脚本的代码），
  // 不从调用参数里记；错误对象上的取值函数也不调——这个函数可能跑在运行器的调用栈上
  const SCRIPT = `
const f = Error.prepareStackTrace;
let threw = 'no';
try { f(new Error('a'), [{ toString() { return 'POLLUTED'; } }]); } catch (e) { threw = e.name; }
let hit = 0;
const e2 = new Error('m');
Object.defineProperty(e2, 'name', { get() { hit++; return 'Leaky'; } });
const first = String(e2.stack).split('\\n')[0];
return [threw, String(new Error('b').stack).split('\\n').slice(1, 3), first, hit];`;
  const got = await value(SCRIPT);
  assert.equal(got[0], 'TypeError');                                  // V8 自己的那个不认脚本造的假帧
  assert.match(got[1][0], /^ {4}at script\.js:9:\d+$/);
  assert.match(got[1][1], /^\s+at start \(fc-sandbox\.js:\d+:\d+\)$/);
  assert.deepEqual(got.slice(2), ['Error: m', 0]);                     // 首行是 Error 不是 Leaky：那个取值函数没被调
  // 对照：取样那一行去掉、改成格式化时从参数里记——同一个假帧就顶替了 V8 的
  const LOOP = "    for (var i = 0; i < sites.length; i++) push.call(lines, '    at ' + (siteToString ? siteToString.call(sites[i]) : '<没有栈>'));";
  const out = load((src) => {
    const a = src.replace(/^  void new Error\(\)\.stack;.*\n/m, '');
    assert.notEqual(a, src);
    const b = a.replace(LOOP, "    for (var i = 0; i < sites.length; i++) { if (!siteToString) siteToString = sites[0].toString; push.call(lines, '    at ' + siteToString.call(sites[i])); }");
    assert.notEqual(b, a);
    return b;
  });
  const d = await rig(out).run(SCRIPT);
  assert.deepEqual(JSON.parse(d.result).slice(0, 2), ['no', ['    at POLLUTED', '    at POLLUTED']], d.result);
});

test('桥接点（答复到达、取消息、定时器、中止）上运行器不执行脚本能换掉的代码', async () => {
  // 过了第一个 await 之后，把沙箱里这些全局 / 原型方法全换成「一被调到就抛」的：它们要是在运行器的调用栈上
  // （答复到达、取消息、定时器到点、中止）被调到，脚本就走不到头。桥接点用的是脚本跑起来之前记下的引用
  const BOMB = `
await page.url();
const boom = (name) => function () { throw new Error('沙箱的 ' + name + ' 被调到了'); };
JSON.parse = boom('JSON.parse'); Array.prototype.splice = boom('Array.prototype.splice');
Promise.prototype.then = boom('Promise.prototype.then'); Promise.resolve = boom('Promise.resolve');
Map.prototype.get = boom('Map.prototype.get'); Map.prototype.set = boom('Map.prototype.set'); Map.prototype.delete = boom('Map.prototype.delete');
Date.now = boom('Date.now'); Error.captureStackTrace = boom('Error.captureStackTrace');
`;
  const got = await value(BOMB + `
let fired = 0;
setTimeout(() => { fired++; }, 5);
const u = await page.url();
log('一行日志');
await new Promise((r) => setTimeout(r, 40));
return [u, fired];`, (req) => ok('U:' + req.id));
  assert.deepEqual(got, ['U:2', 1]);
  const r = rig(worker, (req) => (req.id === 2 ? { ok: false, fatal: true, err: { code: 'steps', message: '超过上限' } } : ok(1)));
  const done = await r.run(BOMB + "\nawait page.url();\nreturn '没抛';");
  assert.deepEqual([done.ok, done.error.code, done.error.step], [false, 'steps', 2]);
  // 对照：哪个桥接点退回「直接用沙箱的全局 / 原型」，同一个脚本就在那里炸
  const script = BOMB + "\nlet fired = 0;\nsetTimeout(() => { fired++; }, 5);\nconst u = await page.url();\n" +
    "await new Promise((r) => setTimeout(r, 40));\nreturn [u, fired];";
  const back = [
    ['答复到达', 'p.give(ok ? result : undefined, ok ? undefined : errJson);',
      "p.give(ok ? (result === undefined ? undefined : JSON.parse(result)) : undefined, ok ? undefined : JSON.parse(errJson));", 'runner'],
    ['答复到达（查在途的表）', 'var p = mapGet.call(pending, id);', 'var p = pending.get(id);', 'runner'],
    ['定时器', 'if (due.length) later(function () { runDue(due); });', 'if (due.length) Promise.resolve().then(function () { runDue(due); });', 'runner'],
    ['取消息', 'const box = fc.outbox, taken = [];\n    for (let i = 0; i < box.length; i++) taken.push(box[i]);\n    box.length = 0;',
      'const taken = fc.outbox.splice(0);', 'rejected'],
  ];
  for (const [where, from, to, want] of back) {
    const out = await rig(mutant(from, to)).run(script).then((d) => d.error && d.error.code, (e) => 'rejected ' + e.message);
    assert.equal(want === 'runner' ? out : String(out).slice(0, 8), want, where);
  }
});

test('沙箱内部不在桥接点上的两处——结束消息的序列化、定时器的登记——也用记下的内建：脚本换掉之后伤不到自己的结束消息与定时器', async () => {
  // 这两处跑在脚本的调用链或微任务栈上，不是安全问题。用内建的当前值的话，脚本自己换掉之后结束消息丢掉、定时器不登记，
  // 结果是「不出声、预算用完」，而不是一句清晰的说明
  const SCRIPT = `
await page.url();
const boom = (name) => function () { throw new Error('沙箱的 ' + name + ' 被调到了'); };
JSON.stringify = boom('JSON.stringify'); Array.prototype.push = boom('Array.prototype.push');
let fired = 0;
setTimeout(() => { fired++; }, 5);
await new Promise((r) => setTimeout(r, 40));
return [fired];`;
  assert.deepEqual(await value(SCRIPT, (req) => ok(1)), [1]);
  // 对照（两处各退回一处，脚本只换对应的那个内建）：退回的那一处调到了脚本的函数，伤的是脚本自己
  const stringifyLine = '    try { text = value === undefined ? null : stringify(value); }';
  const a = await rig(mutant(stringifyLine, '    try { text = value === undefined ? null : JSON.stringify(value); }'), (req) => ok(1))
    .run("await page.url();\nJSON.stringify = function () { throw new Error('沙箱的 JSON.stringify 被调到了'); };\nreturn 1;");
  assert.deepEqual([a.ok, a.error.code, /沙箱的 JSON\.stringify 被调到了/.test(a.error.message)], [false, 'return', true]);
  const b = await rig(mutant('    push.call(S.timers, t);', '    S.timers.push(t);')).run(`
Array.prototype.push = function () { throw new Error('沙箱的 Array.prototype.push 被调到了'); };
let threw = '没抛';
try { setTimeout(() => {}, 5); } catch (e) { threw = e.message; }
return threw;`);
  assert.equal(JSON.parse(b.result), '沙箱的 Array.prototype.push 被调到了');
});

test('脚本换掉数组原型上的 filter 再 clearTimeout：定时器表换不成别的东西，宿主到点那一拍不会在自己的调用栈上执行脚本的取值函数', async () => {
  // 取消定时器原先是「S.timers = S.timers.filter(…)」整张表重建：filter 是内建的当前值，脚本换掉它、再取消一次，就把表换成
  // 了自己控制的对象。宿主每拍调 tick() 读这张表的 length、下标、at——读的全是脚本的取值函数，那就是在运行器的调用栈上
  // 执行脚本。现在就地删（记下的 splice），表从头到尾是那一张数组；tick 另有一道：表不是数组就不读（判数组用记下的 isArray）
  const SCRIPT = `
const out = { hits: [], threw: 'no', fired: 0 };
// 这一次读表是不是宿主的 tick() 读的：看调用栈里有没有它（V8 把它显示成 Object.tick）。脚本在同步段里读也带着运行器的帧，
// 按文件名分不出来
const BY_TICK = /at (?:Object\\.)?tick /;
const rogue = { get length() { out.hits.push(['length', BY_TICK.test(new Error().stack)]); return 0; }, set length(v) {} };
setTimeout(() => { out.fired++; }, 0);            // 立刻就到点：同步段结束后宿主的第一拍 tick() 该把它挑出来
Array.prototype.filter = function () { return rogue; };
clearTimeout(999);                                 // 表里没有这个号：原先也照样整张表重建
try { setTimeout(() => {}, 5); } catch (e) { out.threw = e.name; }
return out;`;
  // 脚本在同步段里做完就 return：结束消息要到微任务里才拼，宿主在那一拍调 tick()。fired 是 tick() 真跑过的凭据；
  // hits 一条都没有：表没被换成 rogue，谁都没读到它的取值函数
  assert.deepEqual(await value(SCRIPT, (req) => ok(1)), { hits: [], threw: 'no', fired: 1 });
  // 对照（同一份脚本）：逐处退回去。它们同时是上面那条「一条都没有」的凭据——这个读法认得出是谁读的表
  const UNDO = "    for (var i = S.timers.length - 1; i >= 0; i--) if (S.timers[i].id === id) splice.call(S.timers, i, 1);";
  const BACK = "    S.timers = S.timers.filter(function (t) { return t.id !== id; });";
  const GUARD = "      var timers = ownData(S, 'timers');\n      if (!isArray(timers)) return;\n";
  const variant = (pairs) => {
    let t = SRC;
    for (const [from, to] of pairs) {
      assert.notEqual(t.replace(from, 'x'), t, '变异没有命中：' + from);      // 没命中说明对照自己失效了
      t = t.replace(from, to);
    }
    return rig(load(() => t));
  };
  // 一：取消退回「整张表重建」——表被换成 rogue，之后登记定时器就读到了它的取值函数（这一次是脚本自己读的，不是 tick）
  const a = await variant([[UNDO, BACK]]).run(SCRIPT);
  assert.deepEqual(JSON.parse(a.result), { hits: [['length', false]], threw: 'no', fired: 0 });
  // 二：重建退回去、tick 里「不是数组就不读」也去掉——多出来的那一条是宿主的 tick() 读的：脚本的取值函数在运行器的调用栈上执行了
  const b = await variant([[UNDO, BACK], [GUARD, '      var timers = S.timers;\n']]).run(SCRIPT);
  assert.deepEqual(JSON.parse(b.result), { hits: [['length', false], ['length', true]], threw: 'no', fired: 0 });
  // 三：守卫在，但判数组用的是内建的当前值——脚本把 Array.isArray 也换掉，守卫形同虚设
  const SPOOF = SCRIPT.replace('clearTimeout(999);', 'Array.isArray = function () { return true; };\nclearTimeout(999);');
  const c = await variant([[UNDO, BACK], ['if (!isArray(timers)) return;', 'if (!Array.isArray(timers)) return;']]).run(SPOOF);
  assert.deepEqual(JSON.parse(c.result), { hits: [['length', false], ['length', true]], threw: 'no', fired: 0 });
});

test('沙箱交给宿主的每一条都是它自己序列化好的 JSON 文本：宿主拿到的请求是它自己的对象，参数上的取值函数、toJSON 只在脚本的续体里被调', async () => {
  const script = `
await page.url();
const HOST = /eval at load|worker\\.cjs|node:vm/;
const hits = [];
const arg = { get k() { hits.push(['getter', HOST.test(new Error().stack)]); return 1; },
              toJSON() { hits.push(['toJSON', HOST.test(new Error().stack)]); return { k: 1 }; } };
await page.evaluate(() => 1, arg);
return hits;`;
  const raws = [];
  const run = (mod) => mod.run({ script, budgetMs: 60000, maxLen: 4000 },
    { emit: () => {}, call: async (raw) => { raws.push(raw); return ok(1); } });
  const done = await run(worker);
  assert.deepEqual(JSON.parse(done.result), [['toJSON', false]]);      // 只在脚本的续体里被调了一次，栈里没有运行器
  assert.ok(raws.length === 2);
  for (const raw of raws) {                                            // 宿主拿到的是宿主自己的对象
    assert.equal(Object.getPrototypeOf(raw), Object.prototype);
    assert.equal(Object.getPrototypeOf(raw.params), Object.prototype);
  }
  assert.deepEqual(raws[1].params.arg, { k: 1 });
  // 对照：动作请求不在沙箱里序列化、以对象进 outbox，留到宿主取消息时再转——参数上那个 toJSON 是脚本的函数，
  // 这一来就在运行器的调用栈上被调了
  const bad = load((src) => {
    let s = src.replace("line = stringify({ type: 'call', id: id, op: op, params: params || {} });",
      "line = { type: 'call', id: id, op: op, params: params || {} };");
    assert.notEqual(s, src);
    const t = s.replace("if (typeof line !== 'string') continue;", '');
    assert.notEqual(t, s);
    s = t.replace('try { m = JSON.parse(line); } catch (e) { continue; }',
      "try { m = JSON.parse(typeof line === 'string' ? line : JSON.stringify(line)); } catch (e) { continue; }");
    assert.notEqual(s, t);
    return s;
  });
  raws.length = 0;
  const d2 = await run(bad);
  assert.deepEqual(JSON.parse(d2.result), [['toJSON', true]]);
});

test('本文件与沙箱的每一段都是严格模式：脚本换掉的内建即使在运行器的调用栈上被调到，caller 也交不出调用者', async () => {
  // 这不是本实现的防线（桥接点已经不直接调沙箱的全局与原型，见上面那条），是「严格模式这一行别去掉」的凭据：
  // V8 不经 caller / callee 交出严格模式的调用者。它同时也是错误栈帧 API 的墙：Node 24.19.0 上实测，从第一个严格模式函数帧起
  // getFunction / getThis 就交不出东西——沙箱六段的首行与运行器文件的严格模式叠起来，宿主帧才全是 undefined（见前面
  // 「格式化回调」那条的对照）。锁之后防线不靠它，但去掉任何一行 strict，这面墙就矮一截
  assert.ok(SRC.startsWith("'use strict';\n"));
  for (const f of worker.SB_PARTS) assert.match(f.toString().split('\n')[1], /^\s*'use strict';$/, f.name);
  // 对照（退回旧写法：答复到达时直接调沙箱全局的 JSON.parse）下看一眼：替换函数里读自己的 caller，得到 null
  const old = mutant('p.give(ok ? result : undefined, ok ? undefined : errJson);',
    "p.give(ok ? (result === undefined ? undefined : JSON.parse(result)) : undefined, ok ? undefined : JSON.parse(errJson));");
  const done = await rig(old, () => ok(1)).run(`
await page.url();
let seen = '没被调到';
JSON.parse = function () {
  let c; try { c = arguments.callee.caller; } catch (x) { c = 'threw ' + x.name; }
  seen = c === null ? 'null' : (typeof c === 'function' ? 'function ' + (c.constructor === Function ? '(sandbox)' : '(FOREIGN)') : typeof c);
  return 1;
};
await page.url();
return seen;`);
  assert.equal(JSON.parse(done.result), 'null');
});

test('assert：条件不成立、两边不相等都抛 AssertionError（code=assert）', async () => {
  const e = await failure("assert(1 === 2, '值不对');");
  assert.equal(e.name, 'AssertionError');
  assert.equal(e.code, 'assert');
  assert.equal(e.message, '值不对');
  const e2 = await failure("assert.equal('a', 'b', '标题');", undefined, {});
  assert.equal(e2.message, '标题：期望 "b"，实际 "a"');
  const e3 = await failure('assert(false);');
  assert.equal(e3.message, '断言失败');
  assert.equal(await value("assert.equal(2, 2, '不该到这'); assert(true); return 'ok';"), 'ok');
  const caught = await value("try { assert(false, '能接住'); } catch (e) { return e.code; }");
  assert.equal(caught, 'assert');
});

test('成员名写错：抛参数错并列出可用成员，不是「undefined is not a function」', async () => {
  const got = await value(`
const out = {};
try { page.foo(); } catch (e) { out.page = [e.code, e.message]; }
try { page.getByRole('button').foo(); } catch (e) { out.loc = [e.code, e.message]; }
try { page.mouse.foo(); } catch (e) { out.mouse = [e.code, e.message]; }
try { page.keyboard.foo(); } catch (e) { out.kb = [e.code, e.message]; }
return out;`);
  for (const k of ['page', 'loc', 'mouse', 'kb']) {
    assert.equal(got[k][0], 'argument', k);
    assert.match(got[k][1], /不存在。可用：.*\b(click|press)\b/, k);
  }
  assert.match(got.page[1], /^page\.foo 不存在。可用：.*\bgoto\b.*\bsnapshot\b/);
  assert.match(got.loc[1], /^定位器\.foo 不存在。可用：.*\bfill\b.*\bfirst\b/);
  assert.match(got.mouse[1], /^page\.mouse\.foo 不存在/);
  // 对照：不报错，悄悄回 undefined
  const bad = mutant("return function () { throw err(title + '.' + k + ' 不存在。可用：' + names, 'argument'); };",
    "return function () { return undefined; };");
  const rb = rig(bad);
  const done = await rb.run("try { page.foo(); } catch (e) { return 'threw'; }\nreturn 'no-throw';");
  assert.equal(JSON.parse(done.result), 'no-throw');
});

test('运行器中止（预算、步数）与通信失败', async () => {
  // fatal：这类错脚本接不住
  const r = rig(worker, () => ({ ok: false, fatal: true, err: { code: 'steps', message: '超过上限' } }));
  const done = await r.run("try { await page.click('#a'); } catch (e) { return '接住了'; }\nreturn '没抛';");
  assert.equal(done.ok, false);
  assert.equal(done.error.code, 'steps');
  assert.equal(done.error.message, '超过上限');
  assert.equal(done.error.step, 1);
  // 与后端的通信坏了：脚本收到 cdp 错
  const e = await failure("await page.url();", () => { throw new Error('管道断了'); });
  assert.equal(e.code, 'cdp');
  assert.match(e.message, /与后端通信失败：管道断了/);
});

test('第一个 await 之前有停不下来的同步代码：被打断并说明', async () => {
  const e = await failure('while (true) {}', undefined, { budgetMs: 1500 });
  assert.equal(e.code, 'sync-loop');
  assert.match(e.message, /死循环/);
  const e2 = await failure("for (;;) {}", undefined, { budgetMs: 1500 });
  assert.equal(e2.code, 'sync-loop');
  // 对照：认不出「执行超时」这种异常（归成了运行器错误）
  const bad = mutant("const timedOut = ownData(e, 'code') === 'ERR_SCRIPT_EXECUTION_TIMEOUT';", 'const timedOut = false;');
  const rb = rig(bad);
  const got = await rb.run('while (true) {}', { budgetMs: 1500 });
  assert.equal(got.error.code, 'runner');
});

test('语法错误：指明脚本的行号与那一行；报在包装尾巴上的指回脚本的最后一行', async () => {
  const e = await failure('const a = 1;\nconst x = ;\nreturn x;');
  assert.equal(e.code, 'syntax');
  assert.equal(e.name, 'SyntaxError');
  assert.match(e.stack, /^script\.js:2\nconst x = ;\n\s+\^\n\nSyntaxError: Unexpected token ';'/);
  assert.ok(!/\sat /.test(e.stack), e.stack);
  const e2 = await failure('\n\nreturn (');
  assert.match(e2.message, /^脚本到最后一句还没有结束（少了个右括号、引号或花括号没配对）：/);
  assert.match(e2.stack, /^script\.js:3\nreturn \(\n\s+\^\n\nSyntaxError: /);
  const e3 = await failure("await page.url();\nconst o = { a: 1\nreturn o;");
  assert.match(e3.stack, /^script\.js:3\nreturn o;\n/);
  // 对照：行号偏移错（报在第 3 行而不是第 2 行）
  const bad = mutant("filename: 'script.js', lineOffset: -1,", "filename: 'script.js', lineOffset: 0,");
  const rb = rig(bad);
  const got = await rb.run('const a = 1;\nconst x = ;\nreturn x;');
  assert.match(got.error.stack, /^script\.js:3\n/);
});

// ---------------- 上下文里有什么 ----------------

test('脚本上下文里没有 require / process / fetch / 宿主的类；顺着任何函数的 constructor 也出不去', async () => {
  const got = await value(`
const out = {
  require: typeof require, process: typeof process, fetch: typeof fetch, Buffer: typeof Buffer,
  global: typeof global, WebSocket: typeof WebSocket, XMLHttpRequest: typeof XMLHttpRequest,
  Worker: typeof Worker, proxy: typeof Proxy,
  viaFn: Function('return typeof process')(),
  viaCtor: page.click.constructor('return typeof process')(),
  viaArrow: (() => 1).constructor('return typeof require')(),
  same: page.click.constructor === Function,
  viaEval: eval('typeof fetch'),
  globals: Object.getOwnPropertyNames(globalThis).filter((k) => /^__/.test(k) || /^(require|process|fetch|Buffer|global|module|exports)$/.test(k)).sort(),
};
return out;`);
  assert.deepEqual(got, {
    require: 'undefined', process: 'undefined', fetch: 'undefined', Buffer: 'undefined',
    global: 'undefined', WebSocket: 'undefined', XMLHttpRequest: 'undefined',
    Worker: 'undefined', proxy: 'function',
    viaFn: 'undefined', viaCtor: 'undefined', viaArrow: 'undefined', viaEval: 'undefined',
    same: true,
    globals: ['__fn', '__start'],
  });
  // 对照：把 process 挂进上下文
  const bad = load((src) => {
    const s = src.replace("fc.setup(cfg.maxLen | 0, cfg.budgetMs);",
      "ctx.process = process; fc.setup(cfg.maxLen | 0, cfg.budgetMs);");
    assert.notEqual(s, src);
    return s;
  });
  const rb = rig(bad);
  const done = await rb.run("return typeof process;");
  assert.equal(JSON.parse(done.result), 'object');
  // 对照：运行器的入口重新挂回全局
  const bad2 = load((src) => {
    const s = src.replace('  G.log = log;\n}', '  G.log = log;\n  G.__fc = S.fc;\n}');
    assert.notEqual(s, src);
    return s;
  });
  const r2 = rig(bad2);
  const d2 = await r2.run("return typeof globalThis.__fc;");
  assert.equal(JSON.parse(d2.result), 'object');
});

test('沙箱里够得着的每一个函数都是沙箱自己的（宿主的函数一个都不在里面）', async () => {
  const got = await value(`
const foreign = [], seen = new Set();
function walk(o, where, depth) {
  if (!o || depth > 5 || seen.has(o)) return;
  seen.add(o);
  for (const k of Reflect.ownKeys(o)) {
    let v; try { v = o[k]; } catch (e) { continue; }
    if (typeof v === 'function') {
      let ctor; try { ctor = v.constructor; } catch (e) { continue; }
      if (ctor !== Function) foreign.push(where + '.' + String(k));
      if (!seen.has(v)) { seen.add(v); walk(v, where + '.' + String(k), depth + 1); walk(v.prototype, where + '.' + String(k) + '.prototype', depth + 1); }
    } else if (typeof v === 'object' && v && !seen.has(v)) {
      walk(v, where + '.' + String(k), depth + 1);
    }
  }
}
walk(page, 'page', 0);
walk({ console, assert, setTimeout, setInterval, clearTimeout, clearInterval, Object, Promise, JSON }, 'g', 0);
return { foreign, n: seen.size };`);
  assert.deepEqual(got.foreign, []);
  assert.ok(got.n > 60, '遍历要真的走到东西：' + got.n);
  // 对照：往 page 上挂一个宿主的函数
  const bad = load((src) => {
    const s = src.replace("fc.setup(cfg.maxLen | 0, cfg.budgetMs);",
      "vm.runInContext('page', ctx).hostFn = () => 1; fc.setup(cfg.maxLen | 0, cfg.budgetMs);");
    assert.notEqual(s, src);
    return s;
  });
  const rb = rig(bad);
  const done = await rb.run(`
const foreign = [];
for (const k of Object.keys(page)) { if (typeof page[k] === 'function' && page[k].constructor !== Function) foreign.push(k); }
return foreign;`);
  assert.deepEqual(JSON.parse(done.result), ['hostFn']);
});

test('import() 与脚本里没有的宿主全局：点了就说明去向，不留成「xxx is not defined」', async () => {
  const got = await value(`
const out = {};
try { await import('node:fs'); out.import = '进来了'; } catch (e) { out.import = [e.name, e.message]; }
try { await import('./x.js'); } catch (e) { out.import2 = e.name; }
try { document.title; } catch (e) { out.document = [e.code, e.message]; }
try { window.location; } catch (e) { out.window = [e.code, e.message]; }
try { location.href; } catch (e) { out.location = [e.code, e.message]; }
try { navigator.userAgent; } catch (e) { out.navigator = [e.code, e.message]; }
try { localStorage.getItem('k'); } catch (e) { out.localStorage = [e.code, e.message]; }
try { new URL('https://x'); } catch (e) { out.URL = [e.code, e.message]; }
try { new URLSearchParams('a=1'); } catch (e) { out.URLSearchParams = [e.code, e.message]; }
try { new TextEncoder(); } catch (e) { out.TextEncoder = [e.code, e.message]; }
try { new TextDecoder(); } catch (e) { out.TextDecoder = [e.code, e.message]; }
return out;`);
  assert.match(got.import[0], /Error$/);           // 是个 Error（不是字符串、不是 undefined）
  assert.match(got.import[1], /import/i);        // 接住时说的是「不许 import」
  assert.ok(!('then' in got) && got.import !== '进来了');
  assert.match(got.import2, /Error$/);
  // 没接住：交回后端的错误说明是人话（code=scope）
  const e = await failure("await import('node:fs');");
  assert.equal(e.code, 'scope');
  assert.match(e.message, /不能 import\(\)/);
  for (const k of ['document', 'window', 'location', 'navigator', 'localStorage', 'URL', 'URLSearchParams', 'TextEncoder', 'TextDecoder']) {
    assert.equal(got[k][0], 'scope', k);
    assert.ok(got[k][1].length > 12, k);
  }
  assert.match(got.document[1], /page\.snapshot\(\)/);
  assert.match(got.window[1], /page\.evaluate/);
  assert.match(got.location[1], /page\.url\(\)/);
  assert.match(got.URL[1], /page\.url\(\)/);
  // 对照：宿主的类进了上下文（顺着它的 constructor 就能拿到宿主的 Function，再往下就是 process）
  const bad = load((src) => {
    const s = src.replace("fc.setup(cfg.maxLen | 0, cfg.budgetMs);",
      "Object.defineProperty(vm.runInContext('globalThis', ctx), 'URL', { value: URL, configurable: true, writable: true });\n" +
      "fc.setup(cfg.maxLen | 0, cfg.budgetMs);");
    assert.notEqual(s, src);
    return s;
  });
  const rb = rig(bad);
  const done = await rb.run("try { return typeof new URL('https://x').constructor.constructor('return process')(); } catch (e) { return 'threw ' + e.code; }");
  assert.equal(JSON.parse(done.result), 'object');
});

test('按真实方式起的运行器进程：import() 一律被拒、交回的错属于沙箱、没有实验警告，退出码 0', async () => {
  const { spawnSync } = await import('node:child_process');
  const script = [
    'const out = {};',
    "try { await import('node:fs'); out.import = '进来了'; } catch (e) { out.import = [e.name, e.code, e.message, e.stack]; }",
    // 交回的错得是沙箱自己的：原型属于沙箱的 Error，顺着它的 constructor.constructor 出不去
    "try { await import('node:fs'); } catch (e) {",
    '  out.own = [e.constructor === Error, e instanceof Error];',
    "  try { out.own.push(typeof e.constructor.constructor('return process')()); } catch (x) { out.own.push('threw:' + (x instanceof ReferenceError)); }",
    '}',
    'out.require = typeof require; out.process = typeof process;',
    'return out;',
  ].join('\n');
  // 与后端拉起运行器用的是同一串开关（Python 那边的用例拿 driver.WORKER_FLAGS 逐项对拍这里）
  const flags = ['--experimental-vm-modules', '--disable-warning=ExperimentalWarning', '--max-old-space-size=256'];
  const r = spawnSync(process.execPath, ['--permission', ...flags, WORKER],
    { input: JSON.stringify({ script, budgetMs: 20000, maxLen: 4000 }) + '\n', encoding: 'utf8', timeout: 20000 });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stderr, '');
  const lines = r.stdout.split('\n').filter(Boolean).map((l) => JSON.parse(l));
  assert.equal(lines.length, 1);
  assert.equal(lines[0].type, 'done');
  assert.equal(lines[0].ok, true);
  const out = JSON.parse(lines[0].result);
  assert.equal(out.import[0], 'Error');
  assert.equal(out.import[1], 'scope');
  assert.match(out.import[2], /不能 import\(\)/);
  assert.equal(out.import[3], 'Error: ' + out.import[2]);
  assert.deepEqual(out.own, [true, true, 'threw:true']);
  assert.equal(out.require, 'undefined');
  assert.equal(out.process, 'undefined');
  // 对照一：少一个开关，Node 自己拒绝，话说得没人看得懂
  const r2 = spawnSync(process.execPath, ['--permission', WORKER],
    { input: JSON.stringify({ script, budgetMs: 20000, maxLen: 4000 }) + '\n', encoding: 'utf8', timeout: 20000 });
  const out2 = JSON.parse(JSON.parse(r2.stdout.split('\n').filter(Boolean)[0]).result);
  assert.match(out2.import[2], /dynamic import callback/i);
  // 对照二：拒绝的错改回在宿主那个回调里造——同一个脚本就顺着 constructor 拿到了宿主的 process。
  // 回调只在带开关的进程里才被调用，所以变异后的运行器放进一个带开关的子进程里跑（内联脚本，不写盘）
  const ownScript = "let o; try { await import('x'); } catch (e) { o = [e.constructor === Error, e instanceof Error];" +
    " try { o.push(typeof e.constructor.constructor('return process')()); } catch (x) { o.push('threw'); } } return o;";
  const inline = [
    "const fs = require('node:fs'), path = require('node:path'), { createRequire } = require('node:module');",
    'const W = ' + JSON.stringify(WORKER) + ';',
    "const src = fs.readFileSync(W, 'utf8');",
    "const needle = 'importModuleDynamically: () => fc.refuseImport(),';",
    "if (!src.includes(needle)) throw new Error('变异没有命中');",
    "const bad = src.replace(needle, \"importModuleDynamically: () => { const e = new Error('x'); e.code = 'scope'; e.stack = 'Error: x'; throw e; },\");",
    "const mod = { exports: {} };",
    "new Function('require', 'module', 'exports', '__filename', '__dirname', bad)(createRequire(W), mod, mod.exports, W, path.dirname(W));",
    'mod.exports.run({ script: ' + JSON.stringify(ownScript) + ', budgetMs: 20000, maxLen: 4000 },',
    "  { emit: () => {}, call: async () => ({ ok: true, result: null }) })",
    "  .then((d) => process.stdout.write(JSON.stringify(d)), (e) => process.stdout.write(JSON.stringify({ probeError: String(e) })));",
  ].join('\n');
  const r3 = spawnSync(process.execPath, [...flags, '-e', inline], { encoding: 'utf8', timeout: 20000 });
  assert.equal(r3.status, 0, r3.stderr);
  const d3 = JSON.parse(r3.stdout.trim().split('\n').pop());
  assert.deepEqual(JSON.parse(d3.result), [false, false, 'object']);
});

test('答复与中止的说明里只有原始值进得了脚本领得到的错误：对象、函数一概不留', async () => {
  // 后端那边哪天把对象、函数写进说明里（这里直接递宿主的对象，比真实链路更坏）
  const host = { fn: () => 1, obj: { deep: [1] } };
  const reply = () => ({ ok: false, err: { code: host.fn, message: host.obj, step: host.obj, op: host.fn, extra: host.obj } });
  const got = await value(`
let out = '没抛';
try { await page.locator('#a').click(); } catch (e) {
  out = { own: e.constructor.constructor === Function, inst: e instanceof Error, name: e.name, code: e.code,
    message: e.message, step: e.step, op: e.op, extra: e.extra, keys: Object.keys(e).sort() };
}
return out;`, reply);
  assert.deepEqual(got, { own: true, inst: true, name: 'BrowserError', code: 'page', message: '[object Object]', step: 1,
    keys: ['code', 'name', 'step'] });            // message 是 Error 自己装的属性，不可枚举
  const fatal = await rig(worker, () => Object.assign(reply(), { fatal: true })).run("return await page.locator('#a').click();");
  assert.equal(fatal.ok, false);
  assert.deepEqual(JSON.parse(JSON.stringify(fatal.error)),
    { name: 'BrowserError', message: '[object Object]', stack: 'BrowserError: [object Object]', code: 'page', step: 1, op: null });
  // 对照：两道闸一起撤（说明不 JSON 化直接递对象、错误类不筛原始值）——同一个脚本就拿到了宿主的 process
  const bad = load((src) => {
    let s = src.replace('rep && rep.err ? JSON.stringify(rep.err) : undefined);', 'rep && rep.err);');
    assert.notEqual(s, src);
    s = s.replace("\n          var info = errJson === undefined ? {} : parse(errJson);", "\n          var info = errJson === undefined ? {} : errJson;");
    assert.notEqual(s, src);
    s = s.replace("this.code = str(info.code) || 'page';", "this.code = info.code || 'page';");
    assert.notEqual(s, src);
    return s;
  });
  const d2 = await rig(bad, reply).run("try { await page.locator('#a').click(); } catch (e) { return typeof e.code.constructor.constructor('return process')(); }\nreturn '没抛';");
  assert.equal(JSON.parse(d2.result), 'object');
});

test('运行器自己出了问题：只交回一条结束消息', async () => {
  const collect = (mod, handler) => {
    const all = [];
    return { all, run: (script) => mod.run({ script, budgetMs: 20000, maxLen: 4000 },
      { emit: (m) => { all.push(m); }, call: handler }) };
  };
  // 主循环里抛了异常：兜底接管，带回一条 runner 结束消息
  const bad = load((src) => {
    const s = src.replace('        busy = true;\n', "        throw new Error('注入的异常');\n");
    assert.notEqual(s, src);
    return s;
  });
  const r = collect(bad, () => ok(1));
  const done = await r.run("return await page.url();");
  assert.equal(done.error.code, 'runner');
  assert.match(done.error.message, /注入的异常/);
  assert.deepEqual(r.all.filter((m) => m.type === 'done').length, 1);
  // 对照：兜底里直接写出——同一个结束消息写了两次（后端取第一条，第二条没人读）
  const worse = load((src) => {
    let s = src.replace('        busy = true;\n', "        throw new Error('注入的异常');\n");
    const bail = "      done = { type: 'done', ok: false, steps: 0, error: { name: 'Error', code: 'runner',\n" +
      "        message: '脚本运行环境出了问题：' + (typeof ownData(e, 'message') === 'string' ? ownData(e, 'message') : ''), stack: '', step: null, op: null } };";
    assert.ok(s.includes(bail), '兜底分支的源码变了');
    s = s.replace(bail, bail.replace('done = {', 'done = emit({').replace('op: null } };', 'op: null } });'));
    return s;
  });
  const r2 = collect(worse, () => ok(1));
  await r2.run("return await page.url();");
  assert.deepEqual(r2.all.filter((m) => m.type === 'done').length, 2);
});

test('沙箱环境分成六段，每一段都在函数长度上限以内（单段不超过 150 行）', () => {
  const sizes = Object.fromEntries(worker.SB_PARTS.map((f) => [f.name, f.toString().split('\n').length]));
  assert.deepEqual(Object.keys(sizes), ['sbBase', 'sbSelector', 'sbBridge', 'sbLocator', 'sbPage', 'sbEnv']);
  for (const [name, n] of Object.entries(sizes)) assert.ok(n <= 150, name + ' 有 ' + n + ' 行');
  // 对照：把一段原样接上一段（两段并成一段的做法）就超线——这条上限不是量空了
  const joined = worker.SB_PARTS[3].toString() + worker.SB_PARTS[4].toString();
  assert.ok(joined.split('\n').length > 150);
});

// ---------------- 日志、定时器、不 await 的动作 ----------------

test('console / log 进日志：级别分开、对象 JSON 化、一行太长截断并说明', async () => {
  const r = rig(worker);
  const done = await r.run(`
console.log('a', { b: 1 });
console.error('e1');
log('x', [1, 2]);
console.warn(new Error('w'));
console.info(undefined, null);
console.log('y'.repeat(3000));
const o = {}; o.self = o; console.log(o);
return 1;`);
  assert.equal(done.ok, true);
  const lines = r.logs.map((l) => [l.level, l.text]);
  assert.deepEqual(lines.slice(0, 5), [
    ['log', 'a {"b":1}'], ['error', 'e1'], ['log', 'x [1,2]'], ['warn', 'Error: w'], ['info', 'undefined null']]);
  assert.equal(lines[5][0], 'log');
  assert.ok(lines[5][1].length < 2100 && lines[5][1].includes('已截断') && lines[5][1].includes('全长 3000'), lines[5][1]);
  assert.equal(lines[6][1], '[object Object]');
});

test('沙箱里的定时器：setTimeout / setInterval / clear 都能用（由运行器逐拍驱动）', async () => {
  const t0 = Date.now();
  const got = await value(`
const order = [];
await new Promise((r) => setTimeout(r, 120));
order.push('timeout:' + (Date.now() - ${t0} >= 100));
let n = 0;
await new Promise((r) => { const id = setInterval(() => { if (++n >= 3) { clearInterval(id); r(); } }, 20); });
order.push('interval:' + n);
let fired = false;
const id = setTimeout(() => { fired = true; }, 20);
clearTimeout(id);
await new Promise((r) => setTimeout(r, 60));
order.push('cleared:' + !fired);
let late = 0;
setTimeout(() => { late = 1; }, 100000);
order.push('pending:' + late);
return order;`);
  assert.deepEqual(got, ['timeout:true', 'interval:3', 'cleared:true', 'pending:0']);
  assert.ok(Date.now() - t0 >= 200);
});

test('不 await 的动作不保证执行：脚本先结束的，还在排队的动作直接丢掉', async () => {
  const r = rig(worker);
  const done = await r.run('page.url(); page.title(); return 1;');
  assert.equal(done.ok, true);
  assert.equal(r.calls.length, 0);
  assert.equal(done.steps, 0);
});

test('一条在途：上一条答复之前下一条不发出（顺序执行，不叠）', async () => {
  const seen = [];
  const r = rig(worker, async (req) => {
    seen.push('start:' + req.op);
    await new Promise((res) => setTimeout(res, 5));
    seen.push('end:' + req.op);
    return ok(1);
  });
  await r.run('await page.url(); await page.title(); await page.url(); return 1;');
  assert.deepEqual(seen, ['start:url', 'end:url', 'start:title', 'end:title', 'start:url', 'end:url']);
});
