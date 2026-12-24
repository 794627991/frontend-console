// AI 同屏终端（web/js/harness/ai-term.js）的分流与建 tab 逻辑：从真实源码切出 _fromOther / _labelOf 与
// open 的决策段放进函数上下文真跑（碰界面/后端的依赖换成只记调用的替身）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/ai-term.js'), 'utf8').replace(/\r\n/g, '\n');

function cut(sig) {
  const a = SRC.indexOf(sig);
  assert.ok(a >= 0, 'ai-term.js 里找不到 ' + sig);
  return SRC.slice(a, SRC.indexOf('\n}\n', a) + 3);
}

const BODY = [
  'const _recs = new Map();',
  cut('function _fromOther(sid) {'),
  cut('function _labelOf(portId, meta) {'),
  cut('function open(d) {'),
].join('\n');

function rig(who, body = BODY) {
  const log = [];
  const _sub = { tabs: {}, order: [], manual: false, resetting: false, active: null };
  const deps = {
    _HG: { sid: who },
    _sub,
    _subShow: (tid, user) => log.push(['show', tid, user]),
    _subActivate: (tid) => log.push(['act', tid]),
    _subPseudoOnRebuild: (tid, fn) => log.push(['rebuildReg', tid, typeof fn]),
    _subTabsPaint: () => log.push(['paint']),
    _subIsPseudo: () => true,
    buildClaudeHarnessTab: () => log.push(['tab']),
    _ensureLeftTab: (pid, meta) => log.push(['left', pid, meta && meta.kind]),
    _ensurePane: () => { log.push(['pane']); return true; },
    _destroy: () => log.push(['destroy']),
    console: { warn: (...a) => log.push(['warn', ...a]) },
  };
  const api = new Function(...Object.keys(deps), body + '\nreturn { fromOther: _fromOther, labelOf: _labelOf, open, _recs };')(...Object.values(deps));
  return { ...api, log, _sub };
}

test('labelOf：终端 tab 标题带端口/主机名', () => {
  const r = rig('mine');
  assert.equal(r.labelOf('COM3', { kind: 'serial', label: 'COM3' }), '终端 · COM3');
  assert.equal(r.labelOf('ssh:h:22', { kind: 'ssh', label: 'u@h' }), '终端 · u@h');
  assert.equal(r.labelOf('COM3', {}), '终端 · COM3');
});

test('当前会话的 AI 开终端：左侧 tab 若没有就后台建，切到 Claude 页、展开分屏、激活伪 tab', () => {
  const r = rig('mine');
  r.open({ port_id: 'COM3', tid: '__aiterm__COM3__mine', meta: { kind: 'serial', label: 'COM3' }, sid: 'mine' });
  assert.equal(r.log[0][0], 'left', '先后台建左侧 tab');
  assert.ok(r.log.some((x) => x[0] === 'tab'), '再切到 Claude 对话页');
  assert.ok(r.log.some((x) => x[0] === 'pane'));
  assert.ok(r.log.some((x) => x[0] === 'show' && x[1] === '__aiterm__COM3__mine'));
  assert.ok(r.log.some((x) => x[0] === 'act' && x[1] === '__aiterm__COM3__mine'));
  assert.equal(r._sub.manual, true, 'AI 在操作：回合终结不自动收起');
  assert.ok(r.log.some((x) => x[0] === 'rebuildReg' && x[1] === '__aiterm__COM3__mine'), '登记切回会话时的重建函数');
});

test('别的会话的 AI 开终端：只后台建左侧 tab（不切走），不在当前会话的分屏里弹', () => {
  const r = rig('mine');
  r.open({ port_id: 'COM3', tid: '__aiterm__COM3__other', meta: { kind: 'serial', label: 'COM3' }, sid: 'other' });
  assert.deepEqual(r.log, [['left', 'COM3', 'serial']]);
});

test('帧不带会话号（认不出发起者）：照旧在当前会话展开', () => {
  const r = rig('mine');
  r.open({ port_id: 'COM3', tid: '__aiterm__COM3__', meta: { kind: 'ssh', label: 'u@h' } });
  assert.ok(r.log.some((x) => x[0] === 'pane'));
  assert.ok(r.log.some((x) => x[0] === 'show'));
});

test('同一 tid 再来一次：复用已有登记（不重复登记重建函数）', () => {
  const r = rig('mine');
  const d = { port_id: 'COM3', tid: '__aiterm__COM3__mine', meta: { kind: 'serial', label: 'COM3' }, sid: 'mine' };
  r.open(d);
  r.open(d);
  assert.equal(r.log.filter((x) => x[0] === 'rebuildReg').length, 1);
  assert.equal(r.log.filter((x) => x[0] === 'left').length, 2, '每次仍确保左侧 tab 在');
});

test('对照（变异）：把别的会话也当成本会话 → 会在当前会话分屏里弹', () => {
  const bad = cut('function _fromOther(sid) {').replace('return !!(sid && sid !== _HG.sid);', 'return false;');
  assert.notEqual(bad, cut('function _fromOther(sid) {'));
  const r = rig('mine', ['const _recs = new Map();', bad, cut('function _labelOf(portId, meta) {'), cut('function open(d) {')].join('\n'));
  r.open({ port_id: 'COM3', tid: '__aiterm__COM3__other', meta: { kind: 'serial' }, sid: 'other' });
  assert.ok(r.log.some((x) => x[0] === 'pane'), '变异体：别的会话的终端弹进了当前分屏');
});
