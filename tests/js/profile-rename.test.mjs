// 设置页方案卡的「点方案名改名」（web/js/sys/settings.js 的 renderProfiles）。
//
// 整个 renderProfiles 包在 _stRenderApiPane 的闭包里，切不出整段来执行。能切的两段
// （切换轮询的回调、改名前「模型表有没保存的修改」那一问）从真实源码里按文本切出来
// 放进 vm 真的跑；其余钉写法。每条都带变异对照：把源码改回「修好之前的写法」，
// 断言必须红——不是读源码做做样子的文本断言。
//
// 为什么要钉（2026-12-07 审计）：
//  · 切换未稳定时每秒重渲一次方案列表。重渲是整段 innerHTML，会把正在改名的输入框
//    冲掉——敲到一半的名字没了；节点被移除时浏览器再派一次失焦的话，还会把它当成
//    确认提交出去。所以轮询看到「正在改名」要让路。
//  · 这个方案的模型表正展开着、有没保存的修改时，改名后那张表要按新名字重新载入
//    （它记着挂载时的方案名，保存要用），修改跟着没了——先问。收起那张表也是这个规矩。
//  · 方案名是个真正的按钮：可点的文字动作用 button；悬停下划线用事件绑定——全工程
//    界面代码里没有内联 on*= 属性的先例。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings.js'), 'utf8');
const HEAD = '  const renderProfiles = async () => {';
const TAIL = '\n  renderProfiles();\n';

/** renderProfiles 的函数体：从它的定义到定义之后的第一句调用。 */
function renderProfilesBody(src) {
  src = src === undefined ? SRC : src;
  const a = src.indexOf(HEAD);
  const b = src.indexOf(TAIL, a);
  assert.ok(a >= 0 && b > a, 'settings.js 里找不到 renderProfiles');
  assert.equal(src.indexOf(HEAD, a + 1), -1, 'renderProfiles 不止一处');
  return src.slice(a, b);
}

/** 切出「切换未稳定的轮询」设的那个回调（箭头函数原文），用于执行。 */
function pollCallback(src) {
  const body = renderProfilesBody(src);
  const m = /profListEl\._swT = setTimeout\((\(\) => \{[\s\S]*?\n\s*\}), 1000\);/.exec(body);
  assert.ok(m, 'settings.js 里找不到切换轮询的回调');  assert.equal(body.indexOf('profListEl._swT = setTimeout('),
    body.lastIndexOf('profListEl._swT = setTimeout('), '设置轮询的地方不止一处');
  return m[1];
}

/** 改名提交前「模型表有没保存的修改」那一问：源码里的原文（整个 if 块）。 */
function askText(src) {
  const body = renderProfilesBody(src);
  const a = body.indexOf('            if (_stApiModelsOpen === old) {');
  const b = body.indexOf('\n            try {', a);
  assert.ok(a >= 0 && b > a, 'settings.js 里找不到改名前问模型表的那一段');
  return body.slice(a, b);
}

/** 把那一问包成函数，用于执行（块里有 await，所以是 async）。 */
function askFn(src) {
  return '(async (old) => {\n' + askText(src) + '\n})';
}

test('方案名是个按钮：type="button"、带改名标记，整行没有内联事件属性', () => {
  const body = renderProfilesBody();
  const row = /<button type="button" data-profrename="\$\{esc\(p\.name\)\}"[^>]*>\$\{esc\(p\.name\)\}<\/button>/;
  assert.match(body, row);
  assert.doesNotMatch(row.exec(body)[0], /\son[a-z]+=/i, '方案名上写了内联事件属性');
  // 整个 renderProfiles 的模板里都不许有内联事件属性（全工程界面代码没有这种写法）
  assert.doesNotMatch(body, /\son[a-z]+="[^"]*"/i);
  // 悬停下划线是绑上去的
  const hover = /b\.onmouseenter = \([^\n]*\n\s*b\.onmouseleave = \([^\n]*\n/;
  assert.match(body, hover);
  // 对照（变异）：改回「粗体文本 + 内联事件」，上面必须红
  const asBold = body.replace(row,
    '<b data-profrename="${esc(p.name)}" onmouseover="this.style.x=1">${esc(p.name)}</b>');
  assert.notEqual(asBold, body);
  assert.doesNotMatch(asBold, row);
  assert.match(asBold, /\son[a-z]+="[^"]*"/i);
  const noHover = body.replace(hover, '');
  assert.notEqual(noHover, body);
  assert.doesNotMatch(noHover, /b\.onmouseenter = /);
});

test('切换轮询：正在改名时这一轮不重渲，改完了才补上', () => {
  // 轮询回调从真实源码里切出来执行：假 profListEl 的 querySelector 只认「正在改名的输入框」
  const fire = (src, editing) => {
    const calls = { rendered: 0, asked: [] };
    const ctx = {
      profListEl: { querySelector: (sel) => { calls.asked.push(sel); return editing ? {} : null; } },
      renderProfiles: () => { calls.rendered += 1; },
    };
    vm.createContext(ctx);
    vm.runInContext('(' + pollCallback(src) + ')', ctx)();
    return calls;
  };
  assert.deepEqual(fire(SRC, true), { rendered: 0, asked: ['[data-profrename-edit]'] });
  assert.deepEqual(fire(SRC, false), { rendered: 1, asked: ['[data-profrename-edit]'] });
  // 进编辑态时输入框要带上这个标记，轮询才认得出
  assert.match(renderProfilesBody(), /inp\.dataset\.profrenameEdit = '1';/);
  // 对照（变异）：改回「到点就重渲」——带让路判断的回调在源码里找不到了，上面切出来
  // 执行的那条也就无从谈起（切取函数对变异后的源码必须报找不到）
  const yields = /setTimeout\(\(\) => \{\s*if \(!profListEl\.querySelector\('\[data-profrename-edit\]'\)\) renderProfiles\(\);\s*\}, 1000\);/;
  assert.match(SRC, yields);
  const always = SRC.replace(yields, 'setTimeout(renderProfiles, 1000);');
  assert.notEqual(always, SRC);
  assert.doesNotMatch(always, yields);
  assert.throws(() => pollCallback(always), /找不到切换轮询的回调/);
});

test('改名前：这个方案的模型表正展开、有没保存的修改 → 先问；其余情况不问', async () => {
  const run = async (src, open, dirty, answer) => {
    const calls = { asked: 0, rendered: 0 };
    const ctx = {
      _stApiModelsOpen: open,
      _pmOpenBox: () => ({ dataset: dirty ? { dirty: '1' } : {} }),
      _ddConfirm: async () => { calls.asked += 1; return answer; },
      renderProfiles: () => { calls.rendered += 1; },
    };
    vm.createContext(ctx);
    await vm.runInContext(askFn(src), ctx)('甲');
    return calls;
  };
  // 展开着、有没保存的修改：问。取消 → 到此为止（重渲恢复列表）；确认 → 往下走
  assert.deepEqual(await run(SRC, '甲', true, false), { asked: 1, rendered: 1 });
  assert.deepEqual(await run(SRC, '甲', true, true), { asked: 1, rendered: 0 });
  // 展开着但没有没保存的修改：不必问，直接往下（那张表按新名字重新载入，没损失）
  assert.deepEqual(await run(SRC, '甲', false, false), { asked: 0, rendered: 0 });
  // 展开的是别的方案的模型表：与这次改名无关
  assert.deepEqual(await run(SRC, '乙', true, false), { asked: 0, rendered: 0 });
  // 对照（变异）：把这一问拿掉——切取函数对变异后的源码必须报找不到（上面那两条
  // 「问过了」的结果正是靠这一段才成立）
  const noAsk = SRC.replace(askText(SRC), '');
  assert.notEqual(noAsk, SRC);
  assert.throws(() => askText(noAsk), /找不到改名前问模型表的那一段/);
  assert.doesNotMatch(noAsk, /_ddConfirm\('模型表有未保存的修改', '改名后/);
});
