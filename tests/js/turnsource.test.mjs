// 回合头的来源（web/js/harness/turnsource.js）：这一回合是谁开的。
//
// 纯函数直接按 ES 模块加载真的它来测，每条带变异对照（改坏一处源码再加载，对应断言
// 必须红）。接线读源码钉住：会话流的展示模型只走这一个判据、来源头的文案也从这里出；
// 旧消息流回放入画时按回合边界处理——真界面上的表现另由浏览器验证（会话流里被叫醒的
// 回合画成什么样见 flow-turn.test.mjs）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const ROOT = projectRoot;
const flat = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8').replace(/\r\n/g, '\n');
const SRC = flat('web/js/harness/turnsource.js');
const src = await web('harness/turnsource.js');
const { ICO16 } = await web('core/icons.js');
const MODEL = flat('web/js/harness/flow/model.js');
const HIST = flat('web/js/harness/hist.js');
const GROUPS = flat('web/js/harness/groups.js');
const PANEL = flat('web/js/harness/panel.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad);
}

test('用户开口的回合不算被叫醒，其余来源都算', () => {
  for (const o of [undefined, null, '', 'userInput']) {
    assert.equal(src.isWokenTurn(o), false, String(o));
  }
  for (const o of ['team_notice', 'backgroundResult', 'renew', '以后新加的']) {
    assert.equal(src.isWokenTurn(o), true, o);
  }
});

test('对照：把「不是用户开口」这一条去掉，用户回合也被当成被叫醒', async () => {
  const bad = await mutant("!!origin && origin !== 'userInput'", '!!origin');
  assert.equal(bad.isWokenTurn('userInput'), true);
});

test('每个来源有自己的文案，没跟上的来源也不许露出 undefined', () => {
  const texts = Object.keys(src.TURN_SOURCE_TEXT).map(k => src.turnSourceText(k));
  assert.equal(new Set(texts).size, texts.length, '两个来源的文案撞了');
  for (const t of texts) assert.ok(t && !/undefined/.test(t), t);
  assert.equal(src.turnSourceText('以后新加的'), '系统唤起了这一回合');
  assert.equal(src.turnSourceText(undefined), '系统唤起了这一回合');
});

test('对照：去掉兜底，没跟上的来源文案是空的', async () => {
  const bad = await mutant(" || '系统唤起了这一回合'", '');
  assert.ok(!bad.turnSourceText('以后新加的'));
});

test('每个来源的图标名都在图标库里（UI 不许出彩色 emoji，图标只认这一套）', () => {
  for (const k of Object.keys(src.TURN_SOURCE_TEXT)) {
    const name = src.turnSourceIcon(k);
    assert.ok(ICO16[name], k + ' 的图标 ' + name + ' 不在 ICO16 里');
  }
  assert.ok(ICO16[src.turnSourceIcon('以后新加的')]);
});

test('对照：图标名写错一个字就查不到', async () => {
  const bad = await mutant("team_notice: 'users'", "team_notice: 'usersX'");
  assert.equal(ICO16[bad.turnSourceIcon('team_notice')], undefined);
});

// ---- 接线（读源码钉住）----

test('会话流认「被叫醒的回合」只走这一个判据，来源头的文案也从这里出', () => {
  const check = (model) => {
    assert.match(model, /import \{ isWokenTurn, turnSourceText \} from '\.\.\/turnsource\.js';/, '从来源模块取');
    assert.match(model, /unit\.woken = isWokenTurn\(unit\.origin\);/, '展示单元上的记号');
    assert.match(model, /return turnSourceText\(unit\.origin\);/, '来源头的文案');
  };
  check(MODEL);
  // 对照：下面每一条拿掉，上面的断言都必须报（变异没命中不算——那是对照自己失效了）
  const fails = (who, fn) => assert.throws(fn,
    (e) => e.code === 'ERR_ASSERTION' && !/变异没有命中/.test(e.message), who + '：拿掉之后断言没有报');
  fails('不从来源模块取', () => check(mutate(MODEL, "import { isWokenTurn, turnSourceText } from '../turnsource.js';",
    "const isWokenTurn = (o) => !!o && o !== 'userInput';\nconst turnSourceText = () => '';")));
  fails('记号', () => check(mutate(MODEL, 'unit.woken = isWokenTurn(unit.origin);', 'unit.woken = false;')));
  fails('文案', () => check(mutate(MODEL, 'return turnSourceText(unit.origin);', "return '';")));
});

/** 改坏一段源码；没命中就说明对照自己失效了。 */
function mutate(text, from, to) {
  assert.notEqual(text.replace(from, to), text, '变异没有命中：' + String(from).slice(0, 60));
  return text.replace(from, to);
}

test('回放入画遇到来源行按回合边界处理，且不把它算作活动', () => {
  assert.match(HIST, /l\.role === 'turn_source'[\s\S]{0,200}renderTurnSource\(l\.origin, _ts, !!l\.live\)/);
  assert.match(HIST, /l\.role !== 'user' && l\.role !== 'turn_source'\) _HG\.histActTs = _ts/);
});

test('来源行先走回合边界（与用户消息同一个入口），再画弱化的系统行', () => {
  const cut = GROUPS.slice(GROUPS.indexOf('function renderTurnSource('),
                           GROUPS.indexOf('function renderUser('));
  assert.match(cut, /turnBoundary\(tsMs, live\);[\s\S]*className = 'h-switch hg-turnsrc'/);
  const user = GROUPS.slice(GROUPS.indexOf('function renderUser('),
                            GROUPS.indexOf('function renderUser(') + 200);
  assert.match(user, /turnBoundary\(tsMs, live\);/, '用户消息也要走同一个边界入口');
});

test('并回机制不留残迹：面板里没有只给它用的记账函数', () => {
  assert.ok(!PANEL.includes('_hgTurnMend'), 'panel.js 还有 _hgTurnMend');
});
