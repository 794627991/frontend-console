// 会话页域四处「异步回来没有过期保护 / 在途没挡住」的缺口，从真实源码里切出那一段、配上可控的
// 假请求真跑。断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
//
//   建会话（harness/chatctl.js 的 ensureSession）：建会话的请求还没回来又发了一条——共用同一趟
//   @ 下拉（harness/input-fx.js 的 updateMention）：同一个 @ 上连着敲，先发的后到不许盖掉后发的
//   附件（input-fx.js 的 uploadFiles + chatctl.js 的 send）：附件还在上传时按了回车——传完再发
//   技能详情（harness/skills.js 的 skOpenDetail / skOpenLocal）：连点两个、等详情时回了首页
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

// 下拉是组件按界面状态画的（pop/mention.jsx）；这里断言「状态长什么样」——用视图模型照组件的画法拼成串
const { mentionItems } = await web('harness/composer/model.js');
const dropHtml = (m) => {
  if (!m) return '';
  const rows = mentionItems(m);
  if (!rows.length) return m.files === null ? '搜索文件…' : '';
  return rows.filter((r) => !r.head).map((r) => '<b>' + esc(r.name) + '</b>').join('');
};

const { guard } = await web('core/guard.js');
const CHAT = readWeb('harness/chatctl.js');
const INPUT = readWeb('harness/input-fx.js');
const SKILLS = readWeb('harness/skills.js');
const TD_PURE = cut(readWeb('harness/teamdirect.js'), '// <team-direct>', '// </team-direct>');
const HDR_FN = cut(readWeb('harness/uistate.js'), 'function harnessTitle(text) {', '\n}\n');
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

/** 源码里有这个声明就带上（没有就当它不存在，照旧切出来跑）。 */
const decl = (src, re) => (src.match(re) || [''])[0];
/** 从 from 起、到其后第一处 end 为止，切出一段源码，去掉末尾那个 end（只要它前面的）。 */
const until = (src, from, end) => {
  const seg = cut(src, from, end);
  return seg.slice(0, seg.length - end.length);
};
/** 改坏第 nth 处（从 0 数）——同一句话在文件里出现好几处时，只拆要看的那一处。 */
function mutantNth(src, from, to, nth) {
  let i = -1;
  for (let k = 0; k <= nth; k++) {
    i = src.indexOf(from, i + 1);
    assert.ok(i >= 0, '变异没有命中第 ' + k + ' 处：' + from.slice(0, 50));
  }
  return src.slice(0, i) + to + src.slice(i + from.length);
}

// ==================== 建会话 ====================

function sessionRig(src) {
  const fx = fakeFetch();
  const banners = [], switched = [], refreshed = [];
  const hg = { sid: null, model: 'm', cwd: 'D:/w', perm: 'auto', thinkLv: '', vendor: '', models: { groups: [] } };
  const api = run(HDR_FN + '\n' + until(src, '  function _hgConnForModel(m) {',
    src.includes('restoreInput, atts) {') ? '  async function dispatch(text, images, files, restoreInput, atts) {'
      : '  async function dispatch(text, images, files, restoreInput) {'), {
    _HG: hg, fetch: fx.fetch, fetchModels: async () => {}, showBanner: (...a) => banners.push(a),
    _hgSaveCwd() {}, dispatchUi() {},
    _hgConn: null,
    V4Main: { switch: (...a) => switched.push(a) }, refreshSessions: () => refreshed.push(1),
  }, 'return { ensureSession };');
  return { ...api, fx, banners, switched, refreshed, hg,
    connects: () => fx.queue.filter((q) => q.url === '/api/harness/connect') };
}

const OK = (sid, cwd) => ({ ok: true, sid, cwd: cwd || 'D:/w', conn: '丙' });

test('建会话：请求还没回来又有人来要——共用同一趟，不建第二个会话', async () => {
  const r = sessionRig(CHAT);
  const p1 = r.ensureSession();
  const p2 = r.ensureSession();
  assert.equal(r.connects().length, 1, '只发了一次建会话');
  await r.fx.reply(0, OK('s1'));
  assert.equal(await p1, 's1');
  assert.equal(await p2, 's1', '两条消息落进同一个会话');
  assert.equal(r.hg.sid, 's1');
  assert.equal(await r.ensureSession(), 's1', '有了会话号：直接给，不再发');
  assert.equal(r.connects().length, 1);
  assert.equal(r.hg.title, '新会话', '顶栏的标题进了界面状态（之前停在上一场的标题）');
});

test('对照（变异）：建会话后不写顶栏标题——顶栏停在原来的标题上', async () => {
  const r = sessionRig(mutant(CHAT, "    harnessTitle('新会话');\n", ''));
  r.hg.title = '上一场';
  const p = r.ensureSession();
  await r.fx.reply(0, OK('s1'));
  assert.equal(await p, 's1');
  assert.equal(await r.ensureSession(), 's1');
  assert.equal(r.hg.title, '上一场', '变异体：没人写顶栏标题');
});

test('建会话：共用的一趟失败了——来要的都拿到空，下一次来要重新发', async () => {
  const r = sessionRig(CHAT);
  const p1 = r.ensureSession();
  const p2 = r.ensureSession();
  assert.equal(r.connects().length, 1, '只发了一次建会话');
  await r.fx.reply(0, { ok: false, err: '未检测到 claude' });
  assert.equal(await p1, null);
  assert.equal(await p2, null);
  assert.equal(r.banners.length, 1, '失败提示只弹一次');
  const p3 = r.ensureSession();
  assert.equal(r.connects().length, 2, '在途的那一趟已经结束：重新发');
  await r.fx.reply(1, OK('s2'));
  assert.equal(await p3, 's2');
});

test('建会话：请求本身抛错——来要的都收到这个错，下一次来要重新发', async () => {
  const r = sessionRig(CHAT);
  const p1 = r.ensureSession();
  const p2 = r.ensureSession();
  assert.equal(r.connects().length, 1, '只发了一次建会话');
  const e1 = p1.then(() => 'ok', (e) => e.message);
  const e2 = p2.then(() => 'ok', (e) => e.message);
  await r.fx.fail(0, new Error('网络断了'));
  assert.deepEqual([await e1, await e2], ['网络断了', '网络断了']);
  const p3 = r.ensureSession();
  assert.equal(r.connects().length, 2, '在途的那一趟已经结束：重新发');
  await r.fx.reply(1, OK('s3'));
  assert.equal(await p3, 's3');
});

test('建会话：上次的项目目录没了——清记录、重试一次；共用着的都拿到重试的结果', async () => {
  const r = sessionRig(CHAT);
  const p1 = r.ensureSession();
  const p2 = r.ensureSession();
  await r.fx.reply(0, { ok: false, err: '目录不存在' });
  assert.equal(r.connects().length, 2, '自己重试了一次，不用别人再催');
  assert.equal(r.hg.cwd, null, '没了的目录不再留着');
  await r.fx.reply(1, OK('s4', 'D:/home'));
  assert.equal(await p1, 's4');
  assert.equal(await p2, 's4', '重试期间来要的也拿到同一趟的结果，不会各自再发');
  assert.equal(r.connects().length, 2);
});

// ==================== @ 下拉 ====================

function mentionRig(src, value, team) {
  const heads = ['  function closeMention() {', '  function updateMention(team) {', '  function renderMention() {',
    '  function handleMentionKey(e) {', '  function selectMention(it) {'];
  const fns = heads.map((h) => cut(src, h, '\n  }\n')).join('\n');
  const fx = fakeFetch();
  const rosters = [];                               // 每次要岗位表都挂起，测试决定谁先回来
  const input = { value, selectionStart: value.length, style: {}, focus() {}, setSelectionRange() {} };
  const pop = el('div');
  const hg = { mention: null };
  const api = run('const _HG_MENTION_FILES = []; let _hgTeam = null;\n' +
    decl(src, /^  const _mentionReq = guard\(\);.*$/m) + '\n' + TD_PURE + '\n' + fns, {
    guard, nodes: { input }, _hgConn: { meta: { cwd: 'D:/w' } }, _hgMentionEl: pop, _HG: hg,
    fetch: fx.fetch, rosterPosts: () => new Promise((res) => { rosters.push(res); }),
    esc, renderOverlay() {}, nextFrame: (fn) => fn(),
  }, 'return { updateMention, renderMention, handleMentionKey, selectMention, closeMention };');
  const type = (v) => { input.value = v; input.selectionStart = v.length; api.updateMention(team); };
  const enter = () => api.handleMentionKey({ key: 'Enter', shiftKey: false, isComposing: false, preventDefault() {} });
  return { ...api, fx, rosters, input, pop, hg, type, enter,
    files: () => fx.queue.filter((q) => q.url.startsWith('/api/harness/files')) };
}

const file = (name) => ({ name, path: 'D:/w/' + name });

test('@ 下拉：同一个 @ 上连着敲——先发的后到，下拉与回车插进去的都是后发那一趟的', async () => {
  const r = mentionRig(INPUT, '@a', null);
  r.type('@a');
  r.type('@ab');
  assert.deepEqual(r.files().map((q) => decodeURIComponent(q.url.split('q=')[1])), ['a', 'ab']);
  await r.fx.reply(1, { ok: true, files: [file('ab.js')] });
  assert.match(dropHtml(r.hg.mention), /<b>ab\.js<\/b>/);
  await r.fx.reply(0, { ok: true, files: [file('a.js'), file('ab.js')] });   // 「a」那一趟迟到了
  assert.match(dropHtml(r.hg.mention), /<b>ab\.js<\/b>/);
  assert.doesNotMatch(dropHtml(r.hg.mention), /<b>a\.js<\/b>/, '旧查询的结果不许盖回来');
  assert.equal(r.enter(), true);
  assert.equal(r.input.value, 'D:/w/ab.js ', '回车插进去的是后发那一趟的路径');
});

test('@ 下拉：输入法合成中的回车不选中候选（React 合成事件读 nativeEvent.isComposing、原生事件读 e.isComposing）；变异退回旧写法要报', async () => {
  const r = mentionRig(INPUT, '@a', null);
  r.type('@a');
  await r.fx.reply(0, { ok: true, files: [file('a.js')] });
  assert.match(dropHtml(r.hg.mention), /<b>a\.js<\/b>/, '前提：下拉里有候选');
  const comp = (ev) => {
    let pd = 0;
    const out = r.handleMentionKey(Object.assign({ key: 'Enter', shiftKey: false, preventDefault() { pd++; } }, ev));
    return [out, pd];
  };
  assert.deepEqual(comp({ nativeEvent: { isComposing: true } }), [false, 0], '合成中（合成事件形态）：不拦不选');
  assert.deepEqual(comp({ isComposing: true }), [false, 0], '合成中（原生事件形态）：同样不拦不选');
  assert.equal(r.input.value, '@a', '输入框没被插进路径');
  assert.deepEqual(comp({ nativeEvent: { isComposing: false } }), [true, 1], '非合成回车：选中并拦默认');
  assert.equal(r.input.value, 'D:/w/a.js ');
  // 对照（变异）：退回只读顶层 isComposing——合成事件形态下把候选选走了
  const oldBug = mentionRig(mutant(INPUT, '!(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))', '!e.isComposing'), '@a', null);
  oldBug.type('@a');
  await oldBug.fx.reply(0, { ok: true, files: [file('a.js')] });
  assert.equal(oldBug.handleMentionKey({ key: 'Enter', shiftKey: false, nativeEvent: { isComposing: true }, preventDefault() {} }), true,
    '变异体：只读顶层 isComposing，合成事件形态拦不住');
  // 对照（变异）：只认 nativeEvent——原生事件形态拦不住
  const half = mentionRig(mutant(INPUT, '!(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))', '!(e.nativeEvent && e.nativeEvent.isComposing)'), '@a', null);
  half.type('@a');
  await half.fx.reply(0, { ok: true, files: [file('a.js')] });
  assert.equal(half.handleMentionKey({ key: 'Enter', shiftKey: false, isComposing: true, preventDefault() {} }), true,
    '变异体：只认 nativeEvent，原生形态拦不住');
});

test('@ 下拉：@ 挪了位、或者下拉已经关了——旧的那趟回来不动', async () => {
  const moved = mentionRig(INPUT, '@a', null);
  moved.type('@a');
  moved.type('xx @a');
  await moved.fx.reply(1, { ok: true, files: [file('new.js')] });
  await moved.fx.reply(0, { ok: true, files: [file('old.js')] });
  assert.match(dropHtml(moved.hg.mention), /<b>new\.js<\/b>/);
  assert.doesNotMatch(dropHtml(moved.hg.mention), /old\.js/);
  const shut = mentionRig(INPUT, '@a', null);
  shut.type('@a');
  shut.closeMention();
  assert.equal(shut.hg.mention, null);
  await shut.fx.reply(0, { ok: true, files: [file('a.js')] });
  assert.equal(shut.hg.mention, null, '下拉关了：迟到的结果不把它重新打开');
  assert.equal(shut.hg.mention, null);
});

test('@ 下拉：岗位那一组同样认这一趟——先发的后到不多出不该有的岗位', async () => {
  const team = { role: 'lead', members: [] };
  const r = mentionRig(INPUT, '@审', team);
  r.type('@审');
  r.type('@审核');
  assert.equal(r.rosters.length, 2);
  const posts = [{ name: '审核' }, { name: '审视' }];
  r.rosters[1](posts);
  await tick(); await tick();
  await r.fx.reply(1, { ok: true, files: [] });
  assert.match(dropHtml(r.hg.mention), /@审核/);
  assert.doesNotMatch(dropHtml(r.hg.mention), /@审视/, '「审核」对不上「审视」');
  r.rosters[0](posts);                               // 「审」那一趟迟到了：它本来能对上两个
  await tick(); await tick();
  assert.doesNotMatch(dropHtml(r.hg.mention), /@审视/, '旧查询的岗位不许盖回来');
});

// ==================== 附件还在上传时发送 ====================

function sendRig(srcInput, srcChat, text) {
  const uploadHead = srcInput.includes('  async function uploadFiles(list) {')
    ? '  async function uploadFiles(list) {' : '  function uploadFiles(list) {';
  const uploadPart = [
    decl(srcInput, /^  let _hgUploads.*$/m),
    srcInput.includes('  async function _hgUploadAll(list) {')
      ? cut(srcInput, '  async function _hgUploadAll(list) {', '\n  }\n') : '',
    cut(srcInput, uploadHead, '\n  }\n'),
    decl(srcInput, /^  const attsUploading = .*$/m),
    decl(srcInput, /^  const attsUploaded = .*$/m),
    decl(srcInput, /^  function clearAtts\(\) \{.*$/m),       // 单行函数
  ].join('\n');
  const fx = fakeFetch();
  const reads = [];                                  // 每个文件的「读盘」都挂起，测试决定谁先读完
  const sent = [], queued = [], banners = [];
  const input = { value: text, style: {}, selectionStart: 0 };
  const hg = { sid: 's1', busy: false, atts: [], attsBy: {}, quote: null };
  class FileReader {
    readAsDataURL(f) { f.read().then((data) => { this.result = 'data:x;base64,' + data; this.onload(); }); }
  }
  const api = run(uploadPart + '\n' +
    cut(srcChat, '  function sendRefusedByTeam(sid) {', '\n  }\n') + '\n' +
    cut(srcChat, '  async function send() {', '\n  }\n'), {
    _HG: hg, nodes: { input }, fetch: fx.fetch, FileReader, showBanner: (...a) => banners.push(a),
    renderOverlay() {}, _HARNESS_IMG_EXT: /\.(png|jpg)$/i, ICO16: {},
    teamOf: () => ({ role: 'none' }), TEAM_MEMBER_NO_SEND: '成员会话不能发',
    mayDirect: () => false, sendDirect: async () => false, setQuote() {},
    HG_SLASH: [], HG_SLASH_DEAD: [], execSlash() {},
    queuePush: (item) => queued.push(item),
    dispatch: (...a) => { sent.push(a); return Promise.resolve(true); },
  }, 'return { send, uploadFiles };');
  return { ...api, fx, reads, sent, queued, banners, input, hg,
    uploads: () => fx.queue.filter((q) => q.url === '/api/harness/upload') };
}

/** 造一个文件：它的「读盘」挂起，测试经 rig.reads 里对应的那个函数放它读完。 */
function pendingFile(rig, name) {
  return { name, size: 10, read: () => new Promise((res) => { rig.reads.push(() => res(name)); }) };
}

test('附件：还在上传时按了回车——等它传完再发，这条消息带上它', async () => {
  const r = sendRig(INPUT, CHAT, '看看这张图');
  const img = pendingFile(r, 'a.png');
  r.uploadFiles([img]);
  r.send();
  await tick();
  assert.equal(r.sent.length, 0, '还在读盘：没发');
  r.reads[0]();
  await tick(); await tick();
  assert.equal(r.uploads().length, 1, '读完了：开始上传');
  assert.equal(r.sent.length, 0, '还在上传：没发');
  assert.equal(r.input.value, '看看这张图', '等的时候不动输入框');
  await r.fx.reply(0, { ok: true, name: 'a.png', path: 'D:/up/a.png', size: 10 });
  await tick(); await tick();
  assert.equal(r.sent.length, 1, '传完了：发了');
  assert.equal(r.sent[0][0], '看看这张图');
  assert.deepEqual(r.sent[0][1], ['D:/up/a.png'], '这条消息带上了刚传完的图');
  assert.equal(r.input.value, '');
});

test('附件：等上传的时候又按了回车——只发一次；这会儿切走了会话——不发了，输入框不动', async () => {
  const twice = sendRig(INPUT, CHAT, '两次回车');
  twice.uploadFiles([pendingFile(twice, 'a.png')]);
  twice.send();
  twice.send();
  twice.reads[0]();
  await tick(); await tick();
  await twice.fx.reply(0, { ok: true, name: 'a.png', path: 'D:/up/a.png', size: 10 });
  await tick(); await tick();
  assert.equal(twice.sent.length, 1, '只发了一次');
  const gone = sendRig(INPUT, CHAT, '切走前的草稿');
  gone.uploadFiles([pendingFile(gone, 'b.png')]);
  gone.send();
  gone.hg.sid = 's2';                                // 等上传的这会儿切到了别的会话
  gone.reads[0]();
  await tick(); await tick();
  await gone.fx.reply(0, { ok: true, name: 'b.png', path: 'D:/up/b.png', size: 10 });
  await tick(); await tick();
  assert.equal(gone.sent.length, 0, '没发到切过去的那个会话里');
  assert.equal(gone.input.value, '切走前的草稿', '输入框没被动');
});

test('附件：上传失败——文字照发（不带它），失败原因已经提示过；没有上传在途时发送不等待', async () => {
  const bad = sendRig(INPUT, CHAT, '图没传上去');
  bad.uploadFiles([pendingFile(bad, 'big.png')]);
  bad.send();
  bad.reads[0]();
  await tick(); await tick();
  await bad.fx.reply(0, { ok: false, err: 'too large' });
  await tick(); await tick();
  assert.equal(bad.sent.length, 1, '文字照发');
  assert.deepEqual(bad.sent[0][1], []);
  assert.equal(bad.banners.length, 1);
  assert.match(bad.banners[0][0], /too large/);
  const plain = sendRig(INPUT, CHAT, '没有附件');
  plain.send();
  assert.equal(plain.sent.length, 1, '没有上传在途：当场就发，不等任何东西');
  plain.hg.busy = true;
  plain.input.value = '回复中再发一条';
  plain.send();
  assert.equal(plain.queued.length, 1, '忙时照旧排队');
  assert.equal(plain.sent.length, 1);
});

test('附件：传完之前切走了会话——它记到原来那个会话的暂存里，不落进眼前这个会话的附件条', async () => {
  const r = sendRig(INPUT, CHAT, '');
  r.uploadFiles([pendingFile(r, 'b.png')]);
  r.reads[0]();
  await tick(); await tick();
  r.hg.sid = 's2'; r.hg.atts = [];                    // 上传在途时切到别的会话：眼前是它自己的（空）附件条
  await r.fx.reply(0, { ok: true, name: 'b.png', path: 'D:/up/b.png', size: 10 });
  await tick(); await tick();
  assert.deepEqual(r.hg.atts, [], '眼前这个会话的附件条不多出一张图');
  assert.deepEqual(r.hg.attsBy.s1.map((a) => a.name), ['b.png'], '回到发起上传的那个会话名下：切回去还在');
});

test('对照（变异）：传完的附件不分会话——落进切过去的那个会话的附件条', async () => {
  const bad = mutant(INPUT,
    '        if (sid0 && _HG.sid !== sid0) (_HG.attsBy[sid0] || (_HG.attsBy[sid0] = [])).push(att);\n        else _HG.atts = _HG.atts.concat(att);   // 同上：不就地 push',
    '        _HG.atts = _HG.atts.concat(att);');
  const r = sendRig(bad, CHAT, '');
  r.uploadFiles([pendingFile(r, 'b.png')]);
  r.reads[0]();
  await tick(); await tick();
  r.hg.sid = 's2'; r.hg.atts = [];
  await r.fx.reply(0, { ok: true, name: 'b.png', path: 'D:/up/b.png', size: 10 });
  await tick(); await tick();
  assert.deepEqual(r.hg.atts.map((a) => a.name), ['b.png'], '变异体：图进了另一个会话的附件条');
});

test('接线：发送从输入卡那个模块取「还有没有附件在传」；进附件的几条路照旧调 uploadFiles', () => {
  assert.ok(CHAT.includes("import { attsUploaded, attsUploading, clearAtts, closePop, openPop, renderOverlay } from './input-fx.js';"));
  assert.ok(INPUT.includes('export { attsUploaded, attsUploading, selectMention, updateMention, uploadFiles };'));
  const MAIN = readWeb('harness/main.js');
  assert.equal(MAIN.split('uploadFiles(').length - 1, 2, '选文件、粘贴两处');
});

test('附件：两批同时在传——先传完的那批不算完，等的是最后一批', async () => {
  const r = sendRig(INPUT, CHAT, '两批附件');
  r.uploadFiles([pendingFile(r, 'a.png')]);
  r.uploadFiles([pendingFile(r, 'b.png')]);
  r.send();
  r.reads[1]();                                   // 第二批先读完、先上传
  await tick(); await tick();
  await r.fx.reply(0, { ok: true, name: 'b.png', path: 'D:/up/b.png', size: 10 });
  await tick(); await tick();
  assert.equal(r.sent.length, 0, '第一批还在传：没发');
  r.reads[0]();
  await tick(); await tick();
  await r.fx.reply(1, { ok: true, name: 'a.png', path: 'D:/up/a.png', size: 10 });
  await tick(); await tick();
  assert.equal(r.sent.length, 1, '两批都传完：发了');
  assert.deepEqual(r.sent[0][1].slice().sort(), ['D:/up/a.png', 'D:/up/b.png'], '两个附件都带上了');
});

// ==================== 技能详情 ====================

function skillRig(src) {
  const fx = fakeFetch();
  const fns = ['function _skFetch(url, opts) {', 'function skOpenDetail(key) {', 'function skShowHome() {',
    'function skOpenLocal(name) {', 'function skBodyZhAuto() {'].map((h) => cut(src, h, '\n}\n')).join('\n');
  const body = el('div'), search = Object.assign(el('input'), { blur() {} });
  const SK = { det: null, homeScroll: 0,
    root: { querySelector: (sel) => ({ '#skBody': body, '#skSearch': search })[sel] } };
  // 详情视图 / 详情数据 / 失败占位都在界面状态仓库：替身按真值收下，断言读它
  const ui = { view: 'home', det: null, detErr: null, detWait: null, detZh: false };
  const SK_UI = { get: () => ui, set(patch) { Object.assign(ui, typeof patch === 'function' ? patch(ui) : patch); } };
  const painted = [];
  const api = run(decl(src, /^const _skDetReq = guard\(\);.*$/m) + '\n' + fns, {
    guard, SK, SK_UI, _skAc: null, fetch: fx.fetch,
    skRenderDetail: () => { painted.push('detail:' + (SK.det ? SK.det.key : '')); if (SK.det) ui.det = Object.assign({}, SK.det); },
    skInstZhPatch: () => {},
  }, 'return { skOpenDetail, skShowHome, skOpenLocal };');
  return { ...api, fx, body, SK, ui, painted,
    // 后台翻译与详情走同一个请求队列：按地址认请求，别用固定下标
    at: (prefix, nth = 0) => fx.queue.map((q, i) => (q.url.startsWith(prefix) ? i : -1)).filter((i) => i >= 0)[nth],
    detail: (key, md) => ({ ok: true, detail: { key, md: md || '正文', name: key } }),
    translates: () => fx.queue.filter((q) => q.url === '/api/skills/translate') };
}

test('技能详情：连点两个技能——先发的后到，界面上留的是后点的那个', async () => {
  const r = skillRig(SKILLS);
  const D = '/api/skills/detail';
  r.skOpenDetail('o/r/a');
  r.skOpenDetail('o/r/b');
  await r.fx.reply(r.at(D, 1), r.detail('o/r/b', '乙的正文'));
  assert.equal(r.ui.det.key, 'o/r/b');
  await r.fx.reply(r.at(D, 0), r.detail('o/r/a', '甲的正文'));   // 先点的那个迟到了
  assert.equal(r.ui.det.key, 'o/r/b', '没被换成先点的那个');
  assert.equal(r.SK.det.key, 'o/r/b');
  assert.deepEqual(r.painted, ['detail:o/r/b']);
});

test('技能详情：等详情的这会儿回了首页——失败的不把首页盖成「拉取失败」，成功的也不去动它', async () => {
  const fail = skillRig(SKILLS);
  fail.skOpenDetail('o/r/a');
  fail.skShowHome();
  assert.equal(fail.ui.view, 'home');
  await fail.fx.reply(fail.at('/api/skills/detail'), { ok: false, err: '网络请求失败' });
  assert.equal(fail.ui.view, 'home', '首页没被盖掉');
  assert.equal(fail.ui.detErr, null, '失败占位也没写进来');
  const ok = skillRig(SKILLS);
  ok.skOpenDetail('o/r/a');
  ok.skShowHome();
  await ok.fx.reply(ok.at('/api/skills/detail'), ok.detail('o/r/a'));
  assert.equal(ok.ui.view, 'home');
  assert.equal(ok.translates().length, 0, '人已经回了首页：不去给它后台翻译');
  assert.equal(ok.SK.det, null);
});

test('技能详情：本地已安装的技能同一个毛病——连点两个、等的时候回首页', async () => {
  const L = '/api/skills/local_detail';
  const local = (name) => ({ ok: true, name, md: '本地正文', desc: '' });
  const two = skillRig(SKILLS);
  two.skOpenLocal('甲');
  two.skOpenLocal('乙');
  await two.fx.reply(two.at(L, 1), local('乙'));
  assert.equal(two.ui.det.key, 'local:乙');
  await two.fx.reply(two.at(L, 0), local('甲'));
  assert.equal(two.ui.det.key, 'local:乙', '没被换成先点的那个');
  const home = skillRig(SKILLS);
  home.body.scrollTop = 240;
  home.skOpenLocal('丙');
  home.skShowHome();
  // 回首页时把点进前的位置交进界面状态（列表挂出来之后由首页组件恢复）；每次回首页换一个新的，位置没变也重做
  assert.equal(home.ui.homeAt.top, 240, '带着点进详情前的滚动位置');
  const homeAt = home.ui.homeAt;
  home.skShowHome();
  assert.notEqual(home.ui.homeAt, homeAt, '位置没变也换新对象');
  await home.fx.reply(home.at(L), { ok: false, err: '读取失败' });
  assert.equal(home.ui.view, 'home', '首页没被盖掉');
  assert.equal(home.ui.detErr, null, '失败占位也没写进来');
});

test('技能详情：装完之后刷新当前这一篇——照常重新拉、重新画', async () => {
  const r = skillRig(SKILLS);
  const D = '/api/skills/detail';
  r.skOpenDetail('o/r/a');
  await r.fx.reply(r.at(D, 0), r.detail('o/r/a', '旧的正文'));
  r.skOpenDetail('o/r/a');
  await r.fx.reply(r.at(D, 1), r.detail('o/r/a', '新的正文'));
  assert.equal(r.ui.det.key, 'o/r/a');
  assert.deepEqual(r.painted, ['detail:o/r/a', 'detail:o/r/a']);
});

// ==================== 对照（变异）：把某一道保护拆掉，坏结果必须发生 ====================

const SHARE = '    if (!_hgSessionReq) {';
const RETRY = '        return _hgSessionNew();';
const MENTION_LIVE = '        if (!_HG.mention || !_mentionReq.live(mine)) return;';
const MENTION_LIVE_OFF = '        if (!_HG.mention) return;';
const WAIT_ATTS = '    if (attsUploading()) {';
const SID_MOVED = '        if (_HG.sid !== sid0) return;';
const COUNT_UP = "    const u = _hgUploads || (_hgUploads = { left: 0, done: null, settle: null });";
const DET_LIVE = '    if (!_skDetReq.live(my)) return;';
const HOME_REVOKE = '  _skDetReq.revoke();';

test('对照（变异）：建会话不共用——在途时又有人来要，发了两次、建出两个会话', async () => {
  const r = sessionRig(mutant(CHAT, SHARE, '    {'));
  const p1 = r.ensureSession();
  const p2 = r.ensureSession();
  assert.equal(r.connects().length, 2, '变异体：各发各的');
  await r.fx.reply(0, OK('first'));
  await r.fx.reply(1, OK('second'));
  assert.equal(await p1, 'first');
  assert.equal(await p2, 'second', '变异体：两条消息落进两个会话');
});

test('对照（变异）：重试也经在途标记——在途的就是自己，自己等自己，永远等不到结果', async () => {
  const r = sessionRig(mutant(CHAT, RETRY, '        return ensureSession();'));
  let done = undefined;
  r.ensureSession().then((v) => { done = v; }, () => { done = 'err'; });
  await r.fx.reply(0, { ok: false, err: '目录不存在' });
  assert.equal(r.connects().length, 1, '变异体：重试的请求根本没发出去——在途标记里就是自己');
  for (let i = 0; i < 10; i++) await tick();
  assert.equal(done, undefined, '变异体：外面等的那一趟永远没完');
});

test('对照（变异）：@ 下拉的文件一路不认凭据——旧查询的结果盖了回来，回车插进错的路径', async () => {
  const r = mentionRig(mutantNth(INPUT, MENTION_LIVE, MENTION_LIVE_OFF, 1), '@a', null);   // 第 2 处是文件那一路
  r.type('@a');
  r.type('@ab');
  await r.fx.reply(1, { ok: true, files: [file('ab.js')] });
  await r.fx.reply(0, { ok: true, files: [file('a.js')] });
  r.enter();
  assert.equal(r.input.value, 'D:/w/a.js ', '变异体：输入的是「@ab」，插进去的是「a」那一趟的路径');
});

test('对照（变异）：@ 下拉的岗位一路不认凭据——旧查询的岗位盖了回来', async () => {
  const team = { role: 'lead', members: [] };
  const r = mentionRig(mutantNth(INPUT, MENTION_LIVE, MENTION_LIVE_OFF, 0), '@审', team);   // 第 1 处是岗位那一路
  r.type('@审');
  r.type('@审核');
  const posts = [{ name: '审核' }, { name: '审视' }];
  r.rosters[1](posts);
  await tick(); await tick();
  await r.fx.reply(1, { ok: true, files: [] });
  assert.doesNotMatch(dropHtml(r.hg.mention), /@审视/);
  r.rosters[0](posts);
  await tick(); await tick();
  assert.match(dropHtml(r.hg.mention), /@审视/, '变异体：「审核」对不上的岗位冒了出来');
});

test('对照（变异）：发送不等附件——图还在读盘，消息就发出去了，没带上它', async () => {
  const r = sendRig(INPUT, mutant(CHAT, WAIT_ATTS, '    if (false) {'), '看看这张图');
  r.uploadFiles([pendingFile(r, 'a.png')]);
  r.send();
  await tick();
  assert.equal(r.sent.length, 1, '变异体：没等');
  assert.deepEqual(r.sent[0][1], [], '变异体：这条消息不带图');
});

test('对照（变异）：上传不记在途——发送看不到「还有附件没传完」', async () => {
  const r = sendRig(mutant(INPUT, COUNT_UP, '    const u = { left: 0, done: null, settle: null };'), CHAT, '看看这张图');
  r.uploadFiles([pendingFile(r, 'a.png')]);
  r.send();
  await tick();
  assert.equal(r.sent.length, 1, '变异体：没等');
});

test('对照（变异）：等附件时切走了会话照样发——草稿发到了切过去的那个会话里', async () => {
  const r = sendRig(INPUT, mutant(CHAT, SID_MOVED, ''), '切走前的草稿');
  r.uploadFiles([pendingFile(r, 'b.png')]);
  r.send();
  r.hg.sid = 's2';
  r.reads[0]();
  await tick(); await tick();
  await r.fx.reply(0, { ok: true, name: 'b.png', path: 'D:/up/b.png', size: 10 });
  await tick(); await tick();
  assert.equal(r.sent.length, 1, '变异体：发出去了');
});

test('对照（变异）：远程详情不认凭据——后点的被先点的盖掉', async () => {
  const r = skillRig(mutantNth(SKILLS, DET_LIVE, '', 0));
  const D = '/api/skills/detail';
  r.skOpenDetail('o/r/a');
  r.skOpenDetail('o/r/b');
  await r.fx.reply(r.at(D, 1), r.detail('o/r/b'));
  await r.fx.reply(r.at(D, 0), r.detail('o/r/a'));
  assert.equal(r.ui.det.key, 'o/r/a', '变异体：留的是先点的那个');
});

test('对照（变异）：本地详情不认凭据——后点的被先点的盖掉', async () => {
  const r = skillRig(mutantNth(SKILLS, DET_LIVE, '', 1));
  const L = '/api/skills/local_detail';
  const local = (name) => ({ ok: true, name, md: '本地正文', desc: '' });
  r.skOpenLocal('甲');
  r.skOpenLocal('乙');
  await r.fx.reply(r.at(L, 1), local('乙'));
  await r.fx.reply(r.at(L, 0), local('甲'));
  assert.equal(r.ui.det.key, 'local:甲', '变异体：留的是先点的那个');
});

test('对照（变异）：回首页不作废——迟到的失败把首页盖成「详情拉取失败」', async () => {
  const r = skillRig(mutant(SKILLS, HOME_REVOKE, ''));
  r.skOpenDetail('o/r/a');
  r.skShowHome();
  await r.fx.reply(r.at('/api/skills/detail'), { ok: false, err: '网络请求失败' });
  assert.equal(r.ui.view, 'detail', '变异体：迟到的失败把首页换成了详情视图');
  assert.equal(r.ui.detErr, '详情拉取失败', '变异体：失败占位写了进来');
});

test('对照（变异）：回首页不带滚动位置——首页组件无从恢复', () => {
  const HOME_AT = ', homeAt: { top: SK.homeScroll || 0 }';
  const r = skillRig(mutant(SKILLS, HOME_AT, ''));
  r.body.scrollTop = 240;
  r.skOpenLocal('丙');
  r.skShowHome();
  assert.equal(r.ui.homeAt, undefined, '变异体：界面状态里没有滚动位置');
});
