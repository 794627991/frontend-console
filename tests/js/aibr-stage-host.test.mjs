// AI 浏览器的舞台挂在主区域 .main 里，不挂 body（2026-12-07 用户实锤「点开的看图，
// 被 AI 浏览器挡住了」）。
//
// 起因：主区域 .main 是 position: relative + z-index: 1，自成层叠上下文。会话页里的弹层
// （看图层 .hg-lightbox 200、模态遮罩 .hg-modal-ov 40、各面板 30 起）都挂在它里面，
// z-index 只在它里面才算数。舞台原先挂 body：层级 8 压着整个 .main，用户点开看图，
// 遮罩把会话区压暗了，图片却被网页视图盖着——图片居中，正好落在分屏那一块。
//
// 做法同 ai-browser-scale.test.mjs：按标记从真实的 ai-browser.js 里切出那一段放进 vm
// 直接执行，配最小的假 document。.main 是否自成层叠上下文、CSS 里的层级数字由
// tests/test_ai_browser.py 钉（那边连 base.css 一起看）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/ai-browser.js'), 'utf8');

function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `ai-browser.js 里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}

function stageHost(doc) {
  const ctx = { document: doc };
  vm.runInNewContext(cutTag(SRC, 'aibr-stage-host') + '\nthis.f = _stageHost;', ctx);
  return ctx.f();
}

test('有主区域就挂主区域；结构不正常（找不到 .main）才退回 body', () => {
  const main = { name: '.main' }, body = { name: 'body' };
  assert.equal(stageHost({ querySelector: (sel) => (sel === '.main' ? main : null), body }), main);
  assert.equal(stageHost({ querySelector: () => null, body }), body);
});

test('建舞台时真的挂到主区域上；全文件没有「挂 body」的写法', () => {
  const a = SRC.indexOf('function _ensureStage() {');
  assert.ok(a >= 0, 'ai-browser.js 里找不到 _ensureStage');
  const body = SRC.slice(a, SRC.indexOf('\n}\n', a));
  assert.match(body, /_stageHost\(\)\.appendChild\(stage\);/);
  assert.doesNotMatch(SRC, /document\.body\.appendChild\(stage\)/);
  // 对照（变异）：改回挂 body
  const back = SRC.replace('_stageHost().appendChild(stage);', 'document.body.appendChild(stage);');
  assert.notEqual(back, SRC);
  assert.match(back, /document\.body\.appendChild\(stage\)/);
  const bb = back.slice(a, back.indexOf('\n}\n', a));
  assert.doesNotMatch(bb, /_stageHost\(\)\.appendChild/);
});

test('建舞台的整段放进去跑：舞台是主区域的孩子，不是 body 的', () => {
  // 只切到「挂上去」那一行为止（后面 _wire / _observeSlot 要真 DOM），补上函数结尾
  const a = SRC.indexOf('function _ensureStage() {');
  const stop = SRC.indexOf('_stageHost().appendChild(stage);', a);
  assert.ok(stop > a);
  const head = (SRC.slice(a, stop + '_stageHost().appendChild(stage);'.length) + '\n}').replace(
    'function _ensureStage() {', 'function _ensureStage() {\n  if (_S.stage) return;');
  const made = [];
  const mk = (tag) => ({ tag, style: {}, attrs: {}, children: [],
                         setAttribute(k, v) { this.attrs[k] = v; }, appendChild(c) { this.children.push(c); } });
  const main = mk('div'), body = mk('body');
  const ctx = {
    _S: {}, document: { createElement: mk, querySelector: (sel) => (sel === '.main' ? main : null), body },
    AIBR_PARTITION: 'persist:fc-ai-browser',
  };
  main.appendChild = (c) => { made.push(['main', c]); };
  body.appendChild = (c) => { made.push(['body', c]); };
  vm.runInNewContext(cutTag(SRC, 'aibr-stage-host') + '\n' + head + '\nthis.go = _ensureStage;', ctx);
  ctx.go();
  assert.equal(made.length, 1);
  assert.equal(made[0][0], 'main');
  assert.equal(made[0][1].className, 'hg-aibr-stage hg-aibr-bg');
  assert.equal(made[0][1].children[0].tag, 'webview');
  assert.equal(made[0][1].children[0].attrs.partition, 'persist:fc-ai-browser');
});
