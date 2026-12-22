// harness ask-md.js：AI 消息气泡的 markdown 渲染（mdBubble）、代码块增强、Lightbox、附件 chip。
// 提问卡不在这里（在 ask/ 目录：model.js 视图模型、card.jsx 组件、host.js 状态与提交）。
import { shell } from '../core/shell.js';
import { ICO16 } from '../core/icons.js';
import { esc } from '../core/util.js';
import { __newWindow } from '../net/web-panel.js';
import { DocView } from '../doc/view/index.js';
import { nodes } from './domrefs.js';

import { _harnessMdInstance, _hgNormalizeFences } from './base.js';
import { blockStarts } from './flow/mdstream.js';

let _codeIO = null;   // 代码块懒高亮的 IntersectionObserver（只本模块用；建面板时 resetCodeIO 清掉旧的）

  // 高亮缓存池（对照 ZCode shikiHighlighter.ts:56 的指纹 key + 结果
  // 缓存）：key=语言:长度:首100:尾100（不存全文防 key 本身膨胀）；命中直接
  // innerHTML 回填跳过 hljs 解析（流式/lazy IO/重渲三路重复高亮同一代码块
  // 是 CPU 大户）。Map 插入序即 LRU 序，上限 500 逐出最老（ZCode 同款上限）
  // tokensCache 无淘汰是 renderer 内存增长点——这里不重蹈）。
  const _hlCache = new Map();
  const _HL_CACHE_MAX = 500;
  function _hlKey(lang, raw) {
    return lang + ':' + raw.length + ':' + raw.slice(0, 100)
           + ':' + (raw.length > 100 ? raw.slice(-100) : '');
  }
  function codeBlockEnhance(container, noHl) {
    // markdown-it 产物里的 pre > code：套 ChatGPT 式容器（语言标签+复制钮）。
    // noHl：只套壳、不高亮——还在长的代码块每拍都要重画，高亮等它稳定下来再做
    container.querySelectorAll('pre > code').forEach(code => {
      const pre = code.parentElement;
      if (pre.parentElement && pre.parentElement.classList.contains('hg-code')) return;  // 已处理
      const raw = code.textContent.replace(/\n$/, '');
      const m = /language-(\S+)/.exec(code.className || '');
      const lang = m ? m[1] : '';
      const box = document.createElement('div');
      box.className = 'hg-code';
      const head = document.createElement('div');
      head.className = 'hg-code-head';
      head.innerHTML = `<span>${esc(lang || 'text')}</span>`;
      const cp = document.createElement('button');
      cp.className = 'hg-code-copy'; cp.textContent = '复制'; cp.title = '复制代码';
      // 点击由正文容器的 onClick（items.jsx 的 mdClick）与分屏页体的 subBodyClick 接（盒子被整个换掉的时候，行内绑定会跟着丢）
      head.appendChild(cp);
      pre.replaceWith(box);
      box.appendChild(head);
      box.appendChild(pre);
      if (!noHl && window.hljs && lang && hljs.getLanguage(lang)) {
        try {
          const k = _hlKey(lang, raw);
          const hit = _hlCache.get(k);
          if (hit !== undefined) {
            code.innerHTML = hit; code.classList.add('hg-hl');
          } else {
            hljs.highlightElement(code); code.classList.add('hg-hl');
            _hlCache.set(k, code.innerHTML);
            if (_hlCache.size > _HL_CACHE_MAX)
              _hlCache.delete(_hlCache.keys().next().value);
          }
        } catch(_) {}
      }
    });
  }
  function copyText(t) {
    return new Promise(res => {
      let ok = false;
      try {
        navigator.clipboard.writeText(t).then(() => res(true)).catch(() => res(false));
        ok = true;   // async 路径已接管
      } catch(_) {}
      if (!ok) {
        try { const ta = document.createElement('textarea'); ta.value = t;
          document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); res(true); }
        catch(_) { res(false); }
      }
    });
  }
  function renderMd(text) {
    const md = _harnessMdInstance();
    if (md) {
      const html = md.render(_hgNormalizeFences(text || ''));
      const t = document.createElement('div');
      t.innerHTML = html;
      // 文档路径可点。必须在下面拦截 http
      // 链接之前做——改写后的 <a> 已经没有 href，不会被那条规则误伤。
      // **就地改 DOM**（linkifyNode），不往返 innerHTML——往返会丢掉已绑的监听。
      try {
        if (DocView && DocView.linkifyNode) DocView.linkifyNode(t);
      } catch (_) {}
      // 一律拦截就地导航——http(s) 链接转系统浏览器打开（后端
      // /api/open_url），其余（相对路径/伪协议）只提示。WebView 一旦离开
      // 应用页面整个工具就被错误页替换且无返回入口（用户实锤）
      t.querySelectorAll('a[href]').forEach(a => {
        const href = a.getAttribute('href') || '';
        a.addEventListener('click', e => {
          e.preventDefault();
          if (/^https?:/i.test(href)) {
            // 壳形态开网页 tab（init.js 全局拦截同款分支）
            if (shell.available && __newWindow) { __newWindow(href); return; }
            fetch('/api/open_url', {method: 'POST',
              headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({url: href})}).catch(() => {});
          }
        });
        a.title = /^https?:/i.test(href) ? '在系统浏览器中打开' : '工具内不支持跳转内部链接';
      });
      _hgImgReserve(t);   // 已知尺寸的图片立即占位（防重渲后图载入高度突跳=抽搐根源之一）
      return t.innerHTML;
    }
    return '<p>' + esc(text).replace(/\n/g, '<br>') + '</p>';
  }
  // 流出中的正文按块稳定（flow/mdstream.js）要找顶层块：用页面那一份 Markdown 实例解析，与 renderMd 同一套归一化。
  // 没有实例就当作只有一个块
  function mdBlockStarts(text) {
    const md = _harnessMdInstance();
    return md ? blockStarts(md.parse(_hgNormalizeFences(text || ''), {})) : [];
  }
  // （用户实锤「滚动条抽搐」根源之二）：图片尺寸缓存——img 首次装载
  // 后记 src→宽高；重渲（扩段/收缩/切会话整体重建 DOM）时同图立即按
  // aspect-ratio 占位，不再「先 0 高、载完弹开 200+px」把贴底判定和滚动
  // 位置弹飞。监听挂 document 捕获 phase（img 的 load 不冒泡）
  const _hgImgSizeCache = {};
  function _hgImgReserve(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll('img').forEach(im => {
      const c = _hgImgSizeCache[im.getAttribute('src') || ''];
      if (c) im.style.aspectRatio = c[0] + ' / ' + c[1];
    });
  }
  document.addEventListener('load', (e) => {
    const t = e.target;
    if (t && t.tagName === 'IMG' && t.naturalWidth > 0) {
      const k = t.getAttribute('src') || '';
      if (k && !_hgImgSizeCache[k]) _hgImgSizeCache[k] = [t.naturalWidth, t.naturalHeight];
    }
  }, true);
  // 缩略图加载失败（原件已删/路径失效）：藏掉 img，露出垫在下面的相机图标，不出破图框。
  // 挂在 document 捕获相上，和上面记尺寸的监听成对——节点换了一茬也不用重挂
  document.addEventListener('error', (e) => {
    const t = e.target;
    if (t && t.tagName === 'IMG' && t.classList && t.classList.contains('hg-att-thumb')) t.style.display = 'none';
  }, true);
  function mdBubble(text) {
    const b = document.createElement('div');
    b.className = 'h-bubble';
    b.innerHTML = renderMd(text);
    codeBlockEnhance(b);
    return b;
  }
  /** 面板重建时清掉旧的懒高亮观察器（旧的 observer 还记着上一个面板的节点）。 */
  function resetCodeIO() {
    if (_codeIO && _codeIO.disconnect) _codeIO.disconnect();
    _codeIO = null;
  }
  function _codeLazyEnhance(container) {
    const codes = container.querySelectorAll('pre > code');
    if (!codes.length) return;
    if (typeof IntersectionObserver === 'undefined') { codeBlockEnhance(container); return; }
    if (!_codeIO) {
      _codeIO = new IntersectionObserver((ents) => {
        ents.forEach(en => {
          if (!en.isIntersecting) return;
          _codeIO.unobserve(en.target);
          const pre = en.target.parentElement;
          if (pre && pre.isConnected) codeBlockEnhance(pre.parentElement || pre);
        });
      }, { rootMargin: '200px' });   // 视口外 200px 提前量，滚动时亮得无感
    }
    codes.forEach(c => _codeIO.observe(c));
  }
  function attChipsHtml(images, files) {
    let h = '';
    // data-img 走 /api/harness/file 只读接口——原来直接塞本地绝对路径
    // （C:\Users\...），WebView 安全策略禁止 http 页面加载本地文件，Lightbox
    // 弹了也是裂图（用户实锤「无法弹出显示」）。title 保留完整路径供核对。
    // （用户最后定调，复原）：chip 恒用 name=（上传目录原件，新旧后端
    // 都能回源）—— 的 path= 依赖新路由，未重启后端时点开全裂
    (images || []).forEach(p => {
      const name = String(p).split(/[\\/]/).pop();
    // （用户实锤「拖 Y:\nfs\1.png 点了无法预览」）：chip 改走 path= 回源——拖入的是原路径
    // （网络盘/桌面/工程目录），不落上传目录，name= 只查 _UPLOAD_DIR 必 404；path= 白名单
    // 三覆盖（上传目录/CLI Temp images/任意存在图片路径）拖路径正中第三条
    // （用户令「占位没有了，参考 zcode」）：图片不再只给一个相机图标加文件名，直接铺缩略图卡片。
    // 卡片里只有图；原件已删/路径失效时 img 被下面那条 error 捕获监听藏掉，卡片里露出相机图标，
    // 不出破图框。文件名留作 title（悬停看），不占版面
      const url = '/api/harness/file?path=' + encodeURIComponent(p);
      h += `<span class="hg-att-mini hg-att-pic" data-img="${url}" title="${esc(p)}">`
        + `<span class="hg-att-thumbw"><span class="hg-att-ico">${ICO16.camera}</span>`
        + `<img class="hg-att-thumb" src="${url}" alt="" loading="lazy" data-name="${esc(name)}" title="${esc(name)}"></span>`
        + `</span>`;
    });
    (files || []).forEach(p => { h += `<span class="hg-att-mini">${ICO16.file} ${esc(String(p).split(/[\\/]/).pop())}</span>`; });
    return h;
  }
  function openLightbox(src) {
    const ov = document.createElement('div');
    ov.className = 'hg-lightbox';
    ov.innerHTML = `<img src="${esc(src)}" alt=""><button class="hg-lightbox-x" title="关闭 (Esc)">✕</button>`;
    // （用户需求）：原图已删除/路径失效 → 取后端 err 文案显提醒层
    // （后端 404=「文件不存在或已删除：<路径>」，其他失败回落通用文案）
    const _im = ov.querySelector('img');
    _im.onerror = async () => {
      let msg = '图片无法加载（文件可能已不存在或已删除）';
      try { const j = await (await fetch(src)).json(); if (j && j.err) msg = j.err; } catch (_) {}
      const tip = document.createElement('div');
      tip.className = 'hg-lightbox-err';
      tip.textContent = msg;
      _im.replaceWith(tip);
    };
    ov.addEventListener('click', (e) => { if (e.target === ov || e.target.classList.contains('hg-lightbox-x')) ov.remove(); });
    ov.addEventListener('keydown', () => {});
    const escFn = (e) => { if (e.key === 'Escape') { ov.remove(); document.removeEventListener('keydown', escFn); } };
    document.addEventListener('keydown', escFn);
    nodes.wrap.appendChild(ov);
  }
  // （用户实测问题2）：位置键开合记忆（_hgPathKey/_hgSaveOpen/
  // _hgApplyOpen）整体退役——键按 DOM 位置索引链编，跨 DOM 代际（抽屉
  // ↔ 时间线结构差、回滚截断、扩段窗移）同键指向不同元素，旧记录误开
  // 新行还误标 userToggled（用户实锤「终端默认全部不收起」）。重建统一默认
  // 收起；开合在当前 DOM 生命周期内有效，用户意图经快照 dataset（userToggled）
  // 忠实序列化。段体系的 _hgSubSaveOpen 与 sub: 折叠键已随段退役删除

export { _codeLazyEnhance, attChipsHtml, codeBlockEnhance, copyText, mdBubble, openLightbox, resetCodeIO };
export { mdBlockStarts, renderMd };
