// harness input-fx.js：输入卡的 @ 提及下拉、附件上传与通用弹层的开合。下拉、输入框的衬底、弹层的内容怎么画归组件
// （pop/mention.jsx、composer/overlay.jsx、pop/ 下的内容组件），这里只往界面状态里写：mention、overlay、pop、popAnchor。
import { showBanner } from '../core/util.js';
import { raf } from '../core/raf.js';
import { tabSignal } from '../core/tabs.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';
import { _HARNESS_IMG_EXT, _HG } from './base.js';
import { applyPostMention, atMentionable, mayDirect, mentionList, mentionPosts, parseDirect,
  rosterNames, rosterPosts } from './teamdirect.js';
import { guard } from '../core/guard.js';
  const _HG_MENTION_FILES = [];   // 已引用路径（overlay 高亮用）
  let _hgTeam = null;             // 上一次输入事件带来的团队位置：高亮层标「会被送达的 @ 记号」要用
  // 等渲染帧走公共件（挂在标签页的销毁信号上）：面板没了那一帧就不排了，不去动已经拆掉的输入框
  const nextFrame = (fn) => raf(fn, _hgConn ? tabSignal(_hgConn) : undefined);
  function _hgMentionReset() {
    _HG_MENTION_FILES.length = 0;
    _hgTeam = null;               // 换了会话：上个会话的团队位置不能带过来
  }
  // 哪一次 @ 查询还作数：同一个 @ 上连着敲，先发的后到不许盖掉后发的——只认「@ 还在不在
  // 这个位置」拦不住它
  const _mentionReq = guard();
  function closeMention() {
    _HG.mention = null;
  }
  /** team 是当前会话在团队里的位置（teampanel.teamOf）：只有「团队开着的负责人」
   *  才带岗位候选——成员会话的输入框是禁用的，@ 岗位也只在负责人的输入框里有意义。 */
  function updateMention(team) {
    _hgTeam = team || null;
    const pos = nodes.input.selectionStart;
    const before = nodes.input.value.slice(0, pos);
    const at = before.lastIndexOf('@');
    if (at === -1) { closeMention(); return; }
    const query = before.slice(at + 1);
    if (query.includes(' ')) { closeMention(); return; }
    _HG.mention = { at, query, sel: -1, files: null, posts: null };
    // 文件与岗位两路结果都属于这一次查询；查完了下拉还没关（_HG.mention 还在）才落。补结果是整个换一份——
    // 界面状态里的对象就地改了，仓库判它没变，下拉不重画
    const mine = _mentionReq.claim();
    // Agent Teams：@ 在行首或空白后面时，编队里的岗位也当候选（排在文件前面）。
    // 岗位表带缓存
    if (team && team.role === 'lead' && atMentionable(before, at)) {
      rosterPosts().then(posts => {
        if (!_HG.mention || !_mentionReq.live(mine)) return;
        _HG.mention = { ..._HG.mention, posts: mentionPosts(posts, query, new Set(team.members.map(m => m.team_name))) };
        renderMention();
      }).catch(() => {});
    }
    const cwd = (_hgConn.meta.cwd) || '';
    fetch(`/api/harness/files?cwd=${encodeURIComponent(cwd)}&q=${encodeURIComponent(query)}`)
      .then(r => r.json())
      .then(j => {
        if (!_HG.mention || !_mentionReq.live(mine)) return;
        _HG.mention = { ..._HG.mention, files: (j.ok && j.files) || [] };
        renderMention();
      }).catch(() => {});
  }
  /** 一路结果到了之后判一次该不该关：两路都没有结果、文件那一组也已经回来了（不是还在等），就关掉——关了之后另一路
   *  迟到的响应就没人接了。画归组件（pop/mention.jsx 按界面状态里的 mention 画）。 */
  function renderMention() {
    const m = _HG.mention;
    if (m && !(m.files || []).length && !(m.posts || []).length && m.files !== null) closeMention();
  }
  function handleMentionKey(e) {
    const m = _HG.mention;
    const all = m ? mentionList(m) : [];
    if (!m || !all.length) return false;
    // 选中项是界面状态里的字段：换个值也是整个换一份
    const move = (sel) => { _HG.mention = { ...m, sel }; };
    if (e.key === 'ArrowDown') { e.preventDefault(); move(m.sel < all.length - 1 ? m.sel + 1 : 0); return true; }
    if (e.key === 'ArrowUp') { e.preventDefault(); move(m.sel > 0 ? m.sel - 1 : all.length - 1); return true; }
    if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing)))) {
      e.preventDefault();
      selectMention(all[m.sel >= 0 ? m.sel : 0]);
      return true;
    }
    if (e.key === 'Escape') { e.preventDefault(); closeMention(); return true; }
    return false;
  }
  function selectMention(it) {
    if (!it) return;
    const m = _HG.mention;
    if (it.kind === 'post') {          // Agent Teams：插入「@岗位名 」，不走文件高亮
      const got = applyPostMention(nodes.input.value, m.at, it.name);
      nodes.input.value = got.value;
      closeMention();
      renderOverlay(got.value);        // 选中就是点名成功：当场标出来，不等下一次击键
      nodes.input.focus();
      nextFrame(() => nodes.input.setSelectionRange(got.caret, got.caret));
      return;
    }
    const f = it;
    const before = nodes.input.value.slice(0, m.at);
    const rest = nodes.input.value.slice(m.at);
    const sp = rest.indexOf(' ');
    const after = sp !== -1 ? rest.slice(sp) : '';
    nodes.input.value = `${before}${f.path} ${after}`;
    const caret = before.length + f.path.length + 1;
    if (!_HG_MENTION_FILES.includes(f.path)) _HG_MENTION_FILES.push(f.path);
    closeMention();
    nodes.input.focus();
    nextFrame(() => nodes.input.setSelectionRange(caret, caret));
    renderOverlay(nodes.input.value);
  }
  /** 这句话里会被送达的 @ 记号在原文里的位置。只有团队开着的负责人的输入框里才标——别处
   *  @ 岗位不会送达，标了就是骗人。岗位名取缓存的岗位表：取到过就当场算（每敲一个字都要
   *  重画，等不了请求）；没取到过先不标，去取一次，取回来之后名字读得到了、输入框里还是
   *  这一句才补画。「名字读得到了」这个条件不能省：补画要是又去取，就成了一圈停不下来
   *  的重画（取失败有冷却，管不到「取回来了却读不到」）。 */
  function directMarks(text, team) {
    if (!(team && team.role === 'lead') || !mayDirect(text)) return [];
    const names = rosterNames();
    if (!names) {
      rosterPosts().then(() => {
        if (nodes.input && nodes.input.value === text && rosterNames()) renderOverlay(text, team);
      });
      return [];
    }
    return parseDirect(text, names).targets;
  }
  function renderOverlay(text, team) {
    // 会被送达的「@岗位名」记号标另一种底色（用户拍板「只有满足条件的，要标记不同颜色，
    // 让用户知道，我真的@成功了」）。team 省略时用上一次输入事件带来的那个
    const marks = directMarks(text, team === undefined ? _hgTeam : team);
    // 整个换一份：界面状态里的对象就地改了，仓库判它没变，衬底不重画
    _HG.overlay = (text && (_HG_MENTION_FILES.length || marks.length))
      ? { text, files: _HG_MENTION_FILES.slice(), marks } : null;
  }
  function clearAtts() { _HG.atts = []; }   // 整个换一份：界面状态里的数组改内容必须换引用
  // 在途的上传。贴图、选文件之后立刻回车是常事：发送前要等它传完，不然这条消息发出去时
  // 不带这个附件，它留到下一条。几批同时在传时等最后一批传完。
  // 批数与「传完的那一下」放在同一个对象里：有在途就一定带着一个还没完成的等待点——
  // 分开记的话，万一两者对不上，等它的那个循环等到的永远是「已经完了」，会把页面转死
  let _hgUploads = null;
  const attsUploading = () => !!_hgUploads;
  const attsUploaded = () => (_hgUploads ? _hgUploads.done : Promise.resolve());
  function uploadFiles(list) {
    const u = _hgUploads || (_hgUploads = { left: 0, done: null, settle: null });
    u.left++;
    if (!u.done) u.done = new Promise((res) => { u.settle = res; });
    const settle = () => {
      if (!--u.left) { _hgUploads = null; u.settle(); }
    };
    return _hgUploadAll(list).then(settle, (e) => { settle(); throw e; });
  }
  async function _hgUploadAll(list) {
    // 附件记到发起上传时的那个会话名下：传完之前切走了会话，不许落进眼前这个会话的附件条
    //（会被它下一条消息带走）——进原来那个会话的暂存，切回去还在
    const sid0 = _HG.sid;
    for (const f of list) {
      if (f.size > 20 * 1024 * 1024) { showBanner(`「${f.name}」超过 20MB，跳过`, 3000, true); continue; }
      try {
        const b64 = await new Promise((res, rej) => {
          const fr = new FileReader();
          fr.onload = () => res(String(fr.result).split(',')[1] || '');
          fr.onerror = rej;
          fr.readAsDataURL(f);
        });
        const j = await (await fetch('/api/harness/upload', {method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({name: f.name, data_b64: b64})})).json();
        if (!j.ok) { showBanner(`上传「${f.name}」失败：${j.err}`, 3000, true); continue; }
        const att = {name: j.name, path: j.path, size: j.size, isImg: _HARNESS_IMG_EXT.test(j.name)};
        if (sid0 && _HG.sid !== sid0) (_HG.attsBy[sid0] || (_HG.attsBy[sid0] = [])).push(att);
        else _HG.atts = _HG.atts.concat(att);   // 同上：不就地 push
      } catch(e) { showBanner(`上传「${f.name}」失败：${e}`, 3000, true); }
    }
  }
  // 弹层的开合只写界面状态（pop 是哪一种、popAnchor 贴着哪个节点开），画与定位归 pop/layer.jsx。锚点是输入卡上的那颗
  // chip、窄屏的「⋯」钮或者输入框（斜杠菜单），只当句柄用；开另一种弹层直接盖掉上一种。openPop 先写锚点再写种类：
  // 盯着种类挂出来的弹层，第一眼量到的就得是这一次的锚点
  function closePop() {
    _HG.pop = null; _HG.popAnchor = null;
  }
  function openPop(kind, anchor) {
    _HG.popAnchor = anchor || null;
    _HG.pop = kind;
  }

export { _hgMentionReset, clearAtts, closeMention, closePop, handleMentionKey, openPop, renderOverlay };
export { attsUploaded, attsUploading, selectMention, updateMention, uploadFiles };
