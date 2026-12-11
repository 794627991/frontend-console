// harness input-fx.js：输入卡的 @ 提及下拉、附件条、文件上传与通用弹层 openPop。
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _hgAttsEl, _hgConn, _hgInput, _hgMentionEl, _hgOverlayEl, _hgWrap } from './state.js';
import { _HARNESS_IMG_EXT, _HG } from './base.js';
import { openLightbox } from './ask-md.js';
import { applyPostMention, atMentionable, mayDirect, mentionList, mentionPosts, parseDirect,
  rosterNames, rosterPosts } from './teamdirect.js';
import { guard } from '../core/guard.js';
  const _HG_MENTION_FILES = [];   // 已引用路径（overlay 高亮用）
  let _hgTeam = null;             // 上一次输入事件带来的团队位置：高亮层标「会被送达的 @ 记号」要用
  function _hgMentionReset() {
    _HG_MENTION_FILES.length = 0;
    _hgTeam = null;               // 换了会话：上个会话的团队位置不能带过来
  }
  // 哪一次 @ 查询还作数：同一个 @ 上连着敲，先发的后到不许盖掉后发的——只认「@ 还在不在
  // 这个位置」拦不住它
  const _mentionReq = guard();
  function closeMention() {
    // 页面早期/切换会话时 _hgMentionEl 可能尚未构建（黑匣子实锤
    // newChat→switchTo→closeMention 必抛 Cannot read properties of
    // undefined (reading 'style')）——空引用保护。
    if (_hgMentionEl) _hgMentionEl.style.display = 'none';
    _HG.mention = null;
  }
  /** team 是当前会话在团队里的位置（teampanel.teamOf）：只有「团队开着的负责人」
   *  才带岗位候选——成员会话的输入框是禁用的，@ 岗位也只在负责人的输入框里有意义。 */
  function updateMention(team) {
    _hgTeam = team || null;
    const pos = _hgInput.selectionStart;
    const before = _hgInput.value.slice(0, pos);
    const at = before.lastIndexOf('@');
    if (at === -1) { closeMention(); return; }
    const query = before.slice(at + 1);
    if (query.includes(' ')) { closeMention(); return; }
    _HG.mention = { at, query, sel: -1, files: null, posts: null };
    // 文件与岗位两路结果都属于这一次查询；查完了下拉还没关（_HG.mention 还在）才画
    const mine = _mentionReq.claim();
    // Agent Teams：@ 在行首或空白后面时，编队里的岗位也当候选（排在文件前面）。
    // 岗位表带缓存
    if (team && team.role === 'lead' && atMentionable(before, at)) {
      rosterPosts().then(posts => {
        if (!_HG.mention || !_mentionReq.live(mine)) return;
        _HG.mention.posts = mentionPosts(posts, query, new Set(team.members.map(m => m.team_name)));
        renderMention();
      }).catch(() => {});
    }
    const cwd = (_hgConn.meta.cwd) || '';
    fetch(`/api/harness/files?cwd=${encodeURIComponent(cwd)}&q=${encodeURIComponent(query)}`)
      .then(r => r.json())
      .then(j => {
        if (!_HG.mention || !_mentionReq.live(mine)) return;
        _HG.mention.files = (j.ok && j.files) || [];
        renderMention();
      }).catch(() => {});
    renderMention(true);   // 立即显示 loading
  }
  function renderMention(loading) {
    const m = _HG.mention;
    if (!m) { closeMention(); return; }
    // 与 closeMention 同款空引用保护——页面早期/切换期元素未构建时
    // 直接放弃本次渲染（下一条 mention 输入会重建）。
    if (!_hgMentionEl) { _HG.mention = null; return; }
    const files = m.files || [];
    const posts = m.posts || [];
    // 文件那一组还没回来（files 是 null）时算还在等：岗位先到了也不能当成「什么都没有」
    // 把下拉关掉——关了之后文件那一组的迟到响应就没人接了
    const waiting = loading || m.files === null;
    if (!files.length && !posts.length && !waiting) { closeMention(); return; }
    _hgMentionEl.style.display = 'block';
    if (!files.length && !posts.length) {
      _hgMentionEl.innerHTML = '<div class="hg-pop-empty">搜索文件…</div>';
      return;
    }
    const all = mentionList(m);
    const item = (i, name, sub) =>
      `<div class="hg-mention-item${i === m.sel ? ' sel' : ''}" data-mi="${i}"><b>${esc(name)}</b><span>${esc(sub)}</span></div>`;
    // 两组都在时各带一行组名；只有文件一组时维持原样（不加组名）
    const group = posts.length && files.length;
    _hgMentionEl.innerHTML =
      (posts.length
        ? (group ? '<div class="hg-mention-group">团队角色</div>' : '')
          + posts.map((p, i) => item(i, '@' + p.name, p.seated ? '已就位' : '还没就位，@ 它的时候自动拉起')).join('')
        : '')
      + (files.length
        ? (group ? '<div class="hg-mention-group">文件</div>' : '')
          + files.map((f, i) => item(posts.length + i, f.name, f.path)).join('')
        : (posts.length ? '' : '<div class="hg-pop-empty">无匹配文件</div>'));
  }
  function handleMentionKey(e) {
    const m = _HG.mention;
    const all = m ? mentionList(m) : [];
    if (!m || !all.length) return false;
    if (e.key === 'ArrowDown') { e.preventDefault(); m.sel = m.sel < all.length - 1 ? m.sel + 1 : 0; renderMention(); return true; }
    if (e.key === 'ArrowUp') { e.preventDefault(); m.sel = m.sel > 0 ? m.sel - 1 : all.length - 1; renderMention(); return true; }
    if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !e.isComposing)) {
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
      const got = applyPostMention(_hgInput.value, m.at, it.name);
      _hgInput.value = got.value;
      closeMention();
      renderOverlay(got.value);        // 选中就是点名成功：当场标出来，不等下一次击键
      _hgInput.focus();
      requestAnimationFrame(() => _hgInput.setSelectionRange(got.caret, got.caret));
      return;
    }
    const f = it;
    const before = _hgInput.value.slice(0, m.at);
    const rest = _hgInput.value.slice(m.at);
    const sp = rest.indexOf(' ');
    const after = sp !== -1 ? rest.slice(sp) : '';
    _hgInput.value = `${before}${f.path} ${after}`;
    const caret = before.length + f.path.length + 1;
    if (!_HG_MENTION_FILES.includes(f.path)) _HG_MENTION_FILES.push(f.path);
    closeMention();
    _hgInput.focus();
    requestAnimationFrame(() => _hgInput.setSelectionRange(caret, caret));
    renderOverlay(_hgInput.value);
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
        if (_hgInput.value === text && rosterNames()) renderOverlay(text, team);
      });
      return [];
    }
    return parseDirect(text, names).targets;
  }
  function renderOverlay(text, team) {
    // 会被送达的「@岗位名」记号标另一种底色（用户拍板「只有满足条件的，要标记不同颜色，
    // 让用户知道，我真的@成功了」）。team 省略时用上一次输入事件带来的那个
    const marks = directMarks(text, team === undefined ? _hgTeam : team);
    if (!text || (!_HG_MENTION_FILES.length && !marks.length)) { _hgOverlayEl.innerHTML = ''; return; }
    const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const sorted = [..._HG_MENTION_FILES].sort((a, b) => b.length - a.length);
    const re = sorted.length ? new RegExp(`(${sorted.map(escRe).join('|')})`, 'g') : null;
    const files = (seg) => re
      ? seg.split(re).map(p => sorted.includes(p) ? `<span class="hg-mention-hl">${esc(p)}</span>` : esc(p)).join('')
      : esc(seg);
    let html = '', at = 0;
    for (const m of marks) {
      html += files(text.slice(at, m.start)) + `<span class="hg-mention-post">${esc(text.slice(m.start, m.end))}</span>`;
      at = m.end;
    }
    _hgOverlayEl.innerHTML = html + files(text.slice(at));
  }
  function _attUrl(a) {
    // （用户实锤「拖拽进来的图片无法点击预览」）：拖拽附件的 path 是磁盘
    // 绝对路径（桌面/任意盘），按 basename 查上传目录必 404——按 path 整
    // 路径回源（后端 harness_file 白名单已扩图片扩展名任意路径）；上传/
    // 贴图附件同为绝对路径，命中各自白名单。
    const p = String(a.path || '');
    return '/api/harness/file?' + (/[\\/]/.test(p)
      ? 'path=' + encodeURIComponent(p)
      : 'name=' + encodeURIComponent(p));
  }
  function renderAtts() {
    // 面板未构建时跳过（早期切换竞态；与 closeMention/renderMention 同款）
    if (!_hgAttsEl) return;
    if (!_HG.atts.length) { _hgAttsEl.style.display = 'none'; _hgAttsEl.innerHTML = ''; return; }
    _hgAttsEl.style.display = 'flex';
    _hgAttsEl.innerHTML = _HG.atts.map((a, i) => {
      const url = a.isImg ? _attUrl(a) : '';
      return `<span class="hg-att-chip">` + (a.isImg
        ? `<img class="hg-att-thumb" src="${esc(url)}" alt="" title="${esc(a.name)}" data-img="${esc(url)}" onerror="this.style.display='none'">`
        : `<span class="hg-att-ico">${ICO16.file}</span>`) +
        `<span class="hg-att-name" title="${esc(a.name)}">${esc(a.name)}</span>` +
        `<button class="hg-att-x" data-i="${i}" title="移除">✕</button></span>`;
    }).join('');
    _hgAttsEl.querySelectorAll('[data-img]').forEach(t => t.onclick = () => openLightbox(t.dataset.img));
  }
  function clearAtts() { _HG.atts = []; renderAtts(); }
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
        else { _HG.atts.push(att); renderAtts(); }
      } catch(e) { showBanner(`上传「${f.name}」失败：${e}`, 3000, true); }
    }
  }
  function closePop() {
    if (_HG.pop) { const p = _hgWrap.querySelector('.hg-pop'); if (p) p.remove(); _HG.pop = null; }
  }
  function openPop(kind, anchor, html) {
    closePop();
    _HG.pop = kind;
    const p = document.createElement('div');
    // kind 落到 class（.hg-pop.slash 等样式选择器依赖它；漏加则斜杠菜单
    // 紧凑样式不生效、技能热替换也查不到 .hg-pop.skill）
    p.className = 'hg-pop ' + kind;
    p.innerHTML = html;
    // 弹层挂 .hg-card-wrap（坐标参照系本身）：.hg-input-card 有
    // position:relative（ask dock 锚定），挂按钮父级时弹层包含块变成
    // input-card，而下方 left/bottom 按 card-wrap 矩形算，宽窗口下
    // 水平偏差=card-wrap 到居中输入卡的空距（数百 px），弹层整体飞到
    // 右侧贴边（用户实锤「选择项目/思考等级下拉位置错乱」）。挂 card-wrap
    // 让包含块与数学合一，z-30 仍盖过 dock 的 z-20。
    // 例外：slash 仍挂 anchor.parentElement（.hg-input-stack，自身定位
    // 元素）——chatctl 的 slashMenuUpdate 在 openPop 返回后按 stack 坐标
    // 系覆盖 left:0/right:0/bottom:calc(100%+6px)，挂 card-wrap 会让菜
    // 单横贯全宽飘进消息区（实测实锤）。
    const wrEl = _hgWrap.querySelector('.hg-card-wrap');
    (kind === 'slash' ? anchor.parentElement : wrEl).appendChild(p);
    const ar = anchor.getBoundingClientRect(), wr = wrEl.getBoundingClientRect();
    p.style.left = Math.max(6, Math.min(ar.left - wr.left, wr.width - p.offsetWidth - 6)) + 'px';
    // 菜单底部贴 anchor 上缘悬浮（内联按 anchor 实际位置算）：走 CSS 相对
    // 整个 card-wrap 的 bottom 会让菜单弹到输入区整体的上方（那里是聊天流），
    // 用户反馈「不是悬浮贴着显示，跑上面显示了」。
    p.style.bottom = (wr.bottom - ar.top + 6) + 'px';
    return p;
  }

export { _hgMentionReset, clearAtts, closeMention, closePop, handleMentionKey, openPop, renderAtts, renderOverlay };
export { attsUploaded, attsUploading, selectMention, updateMention, uploadFiles };
