// 子代理模型面板（web/js/harness/managers.js）问后端「按哪一家方案算」的那一步。
//
// 做法同 team-panel.test.mjs：从真实的源码里切出函数放进 vm 上下文真的执行，每条带
// 变异对照（把源码改回「修好之前的写法」，断言必须红）；接线读源码钉住。只依赖 Node
// 内置模块，不写盘。
//
// 钉的是 a734 审计 P2-13 的前端一半：还没发消息的新会话在模型菜单里预选了别家方案时，
// 面板要按那一家读、按那一家写——不带方案问后端，拿到的是默认方案那一份，直接保存
// 就写进了用户没给这个会话选的那一家。后端一半（会话不在内存时按档案里的方案算）在
// tests/test_subagent_model_panel.py。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const MGR = read('web/js/harness/managers.js');

function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
const load = (src) => {
  const ctx = {};
  vm.runInNewContext(src + '\nthis.f = _subagentQuery;', ctx);
  return ctx.f;
};
const Q = cutFn(MGR, 'function _subagentQuery(vendor, sid, picked)');

test('问哪一家：面板选的 > 当前会话 > 新会话预选的；都没有就不带参数', () => {
  const f = load(Q);
  assert.equal(f('Kimi', 'sid-1', '智谱'), '?name=Kimi');
  assert.equal(f('', 'sid-1', 'Kimi'), '?sid=sid-1', '有会话号：后端按会话所属的方案算');
  assert.equal(f('', '', 'Kimi'), '?name=Kimi', '还没发消息的新会话：按它在模型菜单里预选的方案');
  assert.equal(f('', null, 'Kimi'), '?name=Kimi');
  assert.equal(f('', '', ''), '');
  assert.equal(f('', '', null), '');
  assert.equal(f('Kimi', '', ''), '?name=Kimi', '只有面板选的');
  // 方案名里的特殊字符要编码：不能把查询串拼坏
  assert.equal(f('A&B 会社', '', ''), '?name=A%26B%20%E4%BC%9A%E7%A4%BE');
  assert.equal(f('', '', 'x?name=y'), '?name=x%3Fname%3Dy');
  assert.equal(f('', 'a/b', ''), '?sid=a%2Fb');
});

test('问哪一家：对照（变异）——去掉新会话预选的那一行，新会话的断言必须红', () => {
  const f = load(Q);
  const bad = Q.replace("return picked ? ('?name=' + encodeURIComponent(picked)) : '';", "return '';");
  assert.notEqual(bad, Q, '变异没有命中');
  const g = load(bad);
  assert.equal(f('', '', 'Kimi'), '?name=Kimi');
  assert.equal(g('', '', 'Kimi'), '', '变异体不再按预选的方案问');
  // 变异体在其余几种情况下与原版一致：证明上面那条断言盯的正是这一行
  assert.equal(g('Kimi', 'sid-1', '智谱'), f('Kimi', 'sid-1', '智谱'));
  assert.equal(g('', 'sid-1', 'Kimi'), f('', 'sid-1', 'Kimi'));
  assert.equal(g('', '', ''), f('', '', ''));
});

test('接线：面板入口带上新会话预选的方案；保存照后端答的方案名与 is_default 走', () => {
  const open = cutFn(MGR, 'async function openSubagentCfg(vendor)');
  assert.match(open, /const q = _subagentQuery\(vendor, _HG\.sid, _HG\.vendor\);/,
    '三个来源都要带上：面板选的、当前会话号、新会话预选的方案');
  assert.ok(open.indexOf('const q = _subagentQuery(vendor, _HG.sid, _HG.vendor);')
    < open.indexOf("fetch('/api/harness/subagent_model' + q)"), '先定方案再发请求');
  assert.ok(!/\?sid=' \+ encodeURIComponent\(_HG\.sid\) \) : ''/.test(open), '老的「没有会话号就不带参数」不在了');
  // 读到的是哪一家，保存就写哪一家：is_default 为 false（别的方案）时带 name，否则写全局
  assert.match(open, /const scoped = j\.is_default === false;/);
  assert.match(open, /const body = scoped \? \{name: j\.name, subagent_model: saved\.subagent_model\} : saved;/);
});
