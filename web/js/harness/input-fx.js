// harness input-fx.js：输入卡的 @ 提及下拉、附件上传与通用弹层的开合。下拉、输入框的衬底、弹层的内容怎么画归组件
// （pop/mention.jsx、composer/overlay.jsx、pop/ 下的内容组件），这里只往界面状态里写：mention、overlay、pop、popAnchor。
import { showBanner } from '../core/util.js';
import { raf } from '../core/raf.js';
import { tabSignal } from '../core/tabs.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';
import { _HARNESS_IMG_EXT, _HG } from './base.js';
import { guard } from '../core/guard.js';
import { mentionCandidates } from './composer/model.js';
  const _HG_MENTION_FILES = [];   // 已引用路径（overlay 高亮用）
  const _HG_MENTION_AGENTS = [];  // @ 提及过的子代理名（overlay 高亮用；只是文本记号，不派发）
  // 子代理定义名单的缓存（@ 提及的候选）：一分钟一取，管理页改完定义下一分钟内就跟着变。
  // 名单跟着会话走（项目级定义在会话工作目录下，带 ?sid= 才有）：会话换了缓存作废
  const _MENTION_AGENT_TTL = 60000;
  let _mentionAgentDefs = null;
  function _mentionAgentRows() {
    const sid = _HG.sid || '';
    if (_mentionAgentDefs && _mentionAgentDefs.sid === sid && Date.now() - _mentionAgentDefs.at < _MENTION_AGENT_TTL) {
      return _mentionAgentDefs.rows;
    }
    const q = sid ? ('?sid=' + encodeURIComponent(sid)) : '';
    fetch('/api/harness/agent_defs' + q)
      .then((r) => r.json())
      .then((j) => {
        if (!j || !j.ok) return;
        const rows = (j.custom || []).map((d) => ({ name: d.name, desc: d.desc, disabled: !!d.disabled }));
        _mentionAgentDefs = { at: Date.now(), sid, rows };
        // 这一拍正在 @ 的话把下拉重画一遍（名单晚于文件回来时原来要再敲一个字符才出现子代理候选）
        const m = _HG.mention;
        if (!m || m.sid !== sid) return;
        const fresh = mentionCandidates(rows, m.raw || [], m.query);
        if (m.raw === null && !fresh.length) return;   // 文件还没回来、名单也没命中：保持「搜索文件…」
        _HG.mention = { ...m, files: fresh };
        renderMention();
      })
      .catch(() => {});
    // 会话换了缓存作废：只把同一会话的缓存给出去
    return (_mentionAgentDefs && _mentionAgentDefs.sid === sid) ? _mentionAgentDefs.rows : null;
  }
  // 等渲染帧走公共件（挂在标签页的销毁信号上）：面板没了那一帧就不排了，不去动已经拆掉的输入框
  const nextFrame = (fn) => raf(fn, _hgConn ? tabSignal(_hgConn) : undefined);
  function _hgMentionReset() {
    _HG_MENTION_FILES.length = 0;
    _HG_MENTION_AGENTS.length = 0;
  }
  // 哪一次 @ 查询还作数：同一个 @ 上连着敲，先发的后到不许盖掉后发的——只认「@ 还在不在
  // 这个位置」拦不住它
  const _mentionReq = guard();
  function closeMention() {
    _HG.mention = null;
  }
  function updateMention() {
    const pos = nodes.input.selectionStart;
    const before = nodes.input.value.slice(0, pos);
    const at = before.lastIndexOf('@');
    if (at === -1) { closeMention(); return; }
    const query = before.slice(at + 1);
    if (query.includes(' ')) { closeMention(); return; }
    // 子代理候选排前面（用户拍板「@ 子代理提及」）：名单走缓存。初值 null（下拉画「搜索文件…」），
    // 候选与文件一起回来再落；这一拍顺手刷一遍名单缓存（过期就异步取，回来那拍或下一拍用）
    _HG.mention = { at, query, sel: -1, files: null, raw: null, sid: _HG.sid || '' };
    _mentionAgentRows();
    // 查完了下拉还没关（_HG.mention 还在）才落。补结果是整个换一份——界面状态里的对象就地改了，
    // 仓库判它没变，下拉不重画
    const mine = _mentionReq.claim();
    const cwd = (_hgConn.meta.cwd) || '';
    fetch(`/api/harness/files?cwd=${encodeURIComponent(cwd)}&q=${encodeURIComponent(query)}`)
      .then(r => r.json())
      .then(j => {
        if (!_HG.mention || !_mentionReq.live(mine)) return;
        const files = (j.ok && j.files) || [];
        _HG.mention = { ..._HG.mention, raw: files, files: mentionCandidates(_mentionAgentRows(), files, query) };
        renderMention();
      }).catch(() => {});
  }
  /** 结果到了之后判一次该不该关：没有结果就关掉。画归组件（pop/mention.jsx 按界面状态里的 mention 画）。 */
  function renderMention() {
    const m = _HG.mention;
    if (m && !(m.files || []).length && m.files !== null) closeMention();
  }
  function handleMentionKey(e) {
    const m = _HG.mention;
    const all = m ? (m.files || []) : [];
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
    const f = it;
    const before = nodes.input.value.slice(0, m.at);
    const rest = nodes.input.value.slice(m.at);
    const sp = rest.indexOf(' ');
    const after = sp !== -1 ? rest.slice(sp) : '';
    // 子代理提及（用户拍板「@ 子代理提及……只插标记显示，不直达不派发」）：插的是名字本身，
    // 发出去就是纯文本；文件插的是路径。衬底高亮各归各的表
    const token = f.agent ? f.name : f.path;
    nodes.input.value = `${before}${token} ${after}`;
    const caret = before.length + token.length + 1;
    if (f.agent) {
      if (!_HG_MENTION_AGENTS.includes(f.name)) _HG_MENTION_AGENTS.push(f.name);
    } else if (!_HG_MENTION_FILES.includes(f.path)) _HG_MENTION_FILES.push(f.path);
    closeMention();
    nodes.input.focus();
    nextFrame(() => nodes.input.setSelectionRange(caret, caret));
    renderOverlay(nodes.input.value);
  }
  function renderOverlay(text) {
    // 整个换一份：界面状态里的对象就地改了，仓库判它没变，衬底不重画
    const has = _HG_MENTION_FILES.length || _HG_MENTION_AGENTS.length;
    _HG.overlay = (text && has)
      ? { text, files: _HG_MENTION_FILES.slice(), agents: _HG_MENTION_AGENTS.slice() } : null;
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
