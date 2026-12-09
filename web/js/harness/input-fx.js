// harness input-fx.js (v3.0 自 buildClaudeHarnessTab 拆出,定义体零改动,缩进保持原样)
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _hgAttsEl, _hgConn, _hgInput, _hgMentionEl, _hgOverlayEl, _hgWrap } from './state.js';
import { _HARNESS_IMG_EXT, _HG } from './base.js';
import { openLightbox } from './ask-md.js';
import { applyPostMention, atMentionable, mayDirect, mentionList, mentionPosts, parseDirect,
  rosterNames, rosterPosts } from './teamdirect.js';
  const _HG_MENTION_FILES = [];   // 已引用路径（overlay 高亮用）
  let _hgTeam = null;             // 上一次输入事件带来的团队位置：高亮层标「会被送达的 @ 记号」要用
  function _hgMentionReset() {
    _HG_MENTION_FILES.length = 0;
    _hgTeam = null;               // 换了会话：上个会话的团队位置不能带过来
  }
  function closeMention() {
    // a656：页面早期/切换会话时 _hgMentionEl 可能尚未构建（黑匣子实锤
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
    // Agent Teams：@ 在行首或空白后面时，编队里的岗位也当候选（排在文件前面）。
    // 岗位表带缓存；这一格 @ 已经关了或挪了位的迟到响应丢掉
    if (team && team.role === 'lead' && atMentionable(before, at)) {
      rosterPosts().then(posts => {
        if (!_HG.mention || _HG.mention.at !== at) return;
        _HG.mention.posts = mentionPosts(posts, query, new Set(team.members.map(m => m.team_name)));
        renderMention();
      }).catch(() => {});
    }
    const cwd = (_hgConn.meta.cwd) || '';
    fetch(`/api/harness/files?cwd=${encodeURIComponent(cwd)}&q=${encodeURIComponent(query)}`)
      .then(r => r.json())
      .then(j => {
        if (!_HG.mention || _HG.mention.at !== at) return;   // 闭包校验防过期响应
        _HG.mention.files = (j.ok && j.files) || [];
        renderMention();
      }).catch(() => {});
    renderMention(true);   // 立即显示 loading
  }
  function renderMention(loading) {
    const m = _HG.mention;
    if (!m) { closeMention(); return; }
    // a657：与 closeMention 同款空引用保护——页面早期/切换期元素未构建时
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
    // v3.5.136（用户实锤「拖拽进来的图片无法点击预览」）：拖拽附件的 path
    // 是磁盘绝对路径（桌面/任意盘），旧拼法 ?name=basename 只查上传目录必
    // 404 → 缩略图 onerror 隐藏、点击目标消失。改按 path 整路径回源（后端
    // harness_file 白名单已扩图片扩展名任意路径）；上传/贴图附件同为绝对
    // 路径，命中各自白名单行为不变。拖拽入队链路零改动。
    const p = String(a.path || '');
    return '/api/harness/file?' + (/[\\/]/.test(p)
      ? 'path=' + encodeURIComponent(p)
      : 'name=' + encodeURIComponent(p));
  }
  function renderAtts() {
    // a657：面板未构建时跳过（早期切换竞态；与 closeMention/renderMention 同款）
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
  async function uploadFiles(list) {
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
        _HG.atts.push({name: j.name, path: j.path, size: j.size, isImg: _HARNESS_IMG_EXT.test(j.name)});
        renderAtts();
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
    // v2.27.1：kind 落到 class（.hg-pop.slash 等样式选择器一直依赖它，
    // 此前漏加导致斜杠菜单紧凑样式从未生效、技能热替换也查不到 .hg-pop.skill）
    p.className = 'hg-pop ' + kind;
    p.innerHTML = html;
    // v3.4.64：挂点改回 .hg-card-wrap——v3.4.61 给 .hg-input-card 加了
    // position:relative（ask dock 锚定），挂按钮父级时弹层包含块变成
    // input-card，而下方 left/bottom 一直按 card-wrap 矩形算，宽窗口下
    // 水平偏差=card-wrap 到居中输入卡的空距（数百 px），弹层整体飞到
    // 右侧贴边（用户实锤「选择项目/思考等级下拉位置错乱」）。挂回坐标
    // 参照系本身，包含块与数学合一，z-30 仍盖过 dock 的 z-20。
    // 例外：slash 仍挂 anchor.parentElement（.hg-input-stack，自身定位
    // 元素）——15-chatctl slashMenuUpdate 在 openPop 返回后按 stack 坐标
    // 系覆盖 left:0/right:0/bottom:calc(100%+6px)，挂 card-wrap 会让菜
    // 单横贯全宽飘进消息区（轻审 FAIL 实锤）。
    const wrEl = _hgWrap.querySelector('.hg-card-wrap');
    (kind === 'slash' ? anchor.parentElement : wrEl).appendChild(p);
    const ar = anchor.getBoundingClientRect(), wr = wrEl.getBoundingClientRect();
    p.style.left = Math.max(6, Math.min(ar.left - wr.left, wr.width - p.offsetWidth - 6)) + 'px';
    // v2.20：菜单底部贴 anchor 上缘悬浮。原来 CSS 写死 bottom:calc(100% - 2px)
    // 相对整个 card-wrap——菜单弹到输入区整体的上方（改版后那里直接是聊天流），
    // 用户反馈「不是悬浮贴着显示，跑上面显示了」。改内联按 anchor 实际位置算。
    p.style.bottom = (wr.bottom - ar.top + 6) + 'px';
    return p;
  }

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { _hgMentionReset, clearAtts, closeMention, closePop, handleMentionKey, openPop, renderAtts, renderOverlay };
export { selectMention, updateMention, uploadFiles };
