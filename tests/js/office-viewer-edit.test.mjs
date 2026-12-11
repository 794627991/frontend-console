// 文档查看器的「全功能编辑」按钮（doc/office-viewer.js）：只给 OnlyOffice 真能编辑的格式。
//
// 宏启用 / 模板 / 放映的变体（.xlsm .docm .pptm …）与基础格式同构，按基础格式的类型只读查看；
// 后端的编辑配置与保存写回不认它们——按钮留在界面上，点了要么报「不支持」，要么（没装
// OnlyOffice 的时候）弹安装指引，装了也没用。
import test from 'node:test';
import assert from 'node:assert/strict';
import { mutant, readWeb, run } from './helpers/async-rig.mjs';

const VIEWER = readWeb('doc/office-viewer.js');
const VARIANTS = ['docm', 'dotx', 'dotm', 'xlsm', 'xltx', 'xltm',
  'pptm', 'potx', 'potm', 'ppsx', 'ppsm'];
const EDITABLE = ['docx', 'doc', 'xlsx', 'xls', 'csv', 'pptx', 'ppt'];

/** 真跑查看器里认扩展名、出按钮的那几个函数（它们不碰界面）。 */
function api(src) {
  const a = src.indexOf('const _OFFICE_EXTS = {');
  const b = src.indexOf('async function openOfficeFile(');
  assert.ok(a >= 0 && b > a, '查看器里认不出名单与打开函数的位置（源码写法变了要同步这个夹具）');
  return run(src.slice(a, b), {},
    'return { kind: _officeKindOf, can: _officeEditable, btn: _ovEditBtn, ro: _ovRoTitle };');
}

/** 源码里写着「全功能编辑」按钮的那几行。 */
const buttonLines = (src) => src.split('\n').filter((l) => l.includes('<button') && l.includes('data-ov-dsedit'));

test('变体：按基础格式的类型查看，不给「全功能编辑」，只读标签说清怎么才能改', () => {
  const a = api(VIEWER);
  assert.equal((a.kind('D:/w/a.xlsm'), a.kind('D:/w/a.docm'), a.kind('D:/w/a.ppsm')), ('excel', 'word', 'ppt'));
  for (const ext of VARIANTS) {
    assert.equal(a.can('D:/w/a.' + ext), false, ext);
    assert.equal(a.btn('D:/w/a.' + ext), '', ext + '：没有按钮');
    assert.match(a.ro('D:/W/A.' + ext.toUpperCase()), /另存为普通格式/, ext + '（扩展名不分大小写）');
  }
});

test('基础格式：照旧给「全功能编辑」，只读标签指向它', () => {
  const a = api(VIEWER);
  for (const ext of EDITABLE) {
    assert.equal(a.can('D:/w/a.' + ext), true, ext);
    assert.match(a.btn('D:/w/a.' + ext), /^<button[^>]*data-ov-dsedit/, ext);
    assert.match(a.ro('D:/w/a.' + ext), /全功能编辑/, ext);
  }
});

test('界面里的「全功能编辑」按钮只从 _ovEditBtn 出，别处不许再手写一个', () => {
  const lines = buttonLines(VIEWER);
  assert.equal(lines.length, 2, '只有两处：_ovEditBtn 里那一个，和 PDF 工具栏里带条件的那一个');
  assert.ok(lines[0].includes("return '<button"), '第一个在 _ovEditBtn 里');
  assert.ok(lines[1].includes('_officeEditable(path) ?'), '第二个带着「能编辑才给」的条件');
  assert.equal((VIEWER.match(/\$\{_ovEditBtn\(path\)\}/g) || []).length, 2, '两处工具栏都是调它出按钮');
});

test('对照（变异）：可编辑的名单里混进一个变体——按钮又回到了只读格式的界面上', () => {
  const bad = mutant(VIEWER, "'csv', 'pptx', 'ppt']);", "'csv', 'pptx', 'ppt', 'pptm']);");
  const a = api(bad);
  assert.equal(a.can('D:/w/a.pptm'), true, '变异体：把 pptm 当成能编辑的');
  assert.match(a.btn('D:/w/a.pptm'), /data-ov-dsedit/);
});

test('对照（变异）：工具栏里又手写了一个不带条件的按钮', () => {
  const bad = mutant(VIEWER,
    '          ${_ovEditBtn(path)}\n        </div>\n        <div class="office-body" data-ov-body>',
    '          <button class="btn ghost" data-ov-dsedit>✎ 全功能编辑</button>\n' +
    '        </div>\n        <div class="office-body" data-ov-body>');
  assert.equal(buttonLines(bad).length, 3, '变异体：多了一个不看格式的按钮');
});

test('对照（变异）：PDF 工具栏那个按钮去掉了「能编辑才给」的条件', () => {
  const bad = mutant(VIEWER, "${conn.officeKind === 'ppt' && _officeEditable(path) ? '<button",
    "${conn.officeKind === 'ppt' ? '<button");
  assert.equal(buttonLines(bad)[1].includes('_officeEditable(path) ?'), false, '变异体：条件没了');
});
