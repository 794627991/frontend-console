// ============================================================
// 侧栏「搜索」sheet（对标 VSCode 资源管理器搜索）
// ------------------------------------------------------------
// 引擎：后端 /api/tree/search（vendor rg.exe SSE 流式，见
// src/editor/tree_search.py）。前端 fetch streaming 消费（POST 不能用
// EventSource），渐进上屏；AbortController 取消。
// 结果树：文件组头（相对根路径 + N 命中）→ 命中行（行号 + snippet +
// <mark> 高亮）；点击命中行 → openFileSmart({line,col}) 落点光标；
// 点击组头 → 切文件树 sheet + treeReveal 定位。
// 渲染限额：DOM 最多 ~600 节点（200 match × 3），超出仅计数（红线）。
// ============================================================
// 对外表面仅 tsSearchIn（tree-fileops 菜单 action 回调，运行时）。
import { esc } from '../core/util.js';
import { smartOpen } from '../core/file-open.js';
import { _TV, treeReveal } from './file-tree.js';
import { guard } from '../core/guard.js';
  const $s = (sel) => document.querySelector(sel);
  const qEl = document.querySelector('[data-ts-q]');
  const caseEl = document.querySelector('[data-ts-case]');
  const wordEl = document.querySelector('[data-ts-word]');
  const rexEl = document.querySelector('[data-ts-rex]');
  const fnEl = document.querySelector('[data-ts-fn]');
  const scopeEl = document.querySelector('[data-ts-scope]');
  const resEl = document.querySelector('[data-ts-results]');
  const statEl = document.querySelector('[data-ts-stat]');

  const runReq = guard();   // 重搜竞态：旧 run 收尾不得覆写新状态
  let lastTruncated = false;
  const st = {
    scope: '',          // '' = 全部根
    caseOn: false, wordOn: false, regexOn: false, fnOn: false,
    ctrl: null,         // AbortController
    files: 0, hits: 0, domMatches: 0,
  };
  const DOM_CAP = 200;   // 命中行渲染上限（超出只计数）
  const BS = String.fromCharCode(92);

  function roots() { return (_TV && _TV.roots) || []; }
  function relPath(p) {
    const np = String(p).split(BS).join('/');
    for (const r of roots()) {
      const rp = String(r.path).split(BS).join('/');
      if (np.startsWith(rp + '/')) return np.slice(rp.length + 1);
      if (np === rp) return r.name || rp;
    }
    return np;
  }
  // 高亮必须在**原文**上定位、再对每一段单独转义。
  // 别先 esc 再匹配：esc 后 `&`→`&amp;`、`<`→`&lt;`，
  // 字符坐标与原文不同构，匹配点会落进实体内部——查 `a` 时 `&amp;` 里的
  // `a` 也被标成 <mark>，实体被劈开，浏览器把 `&` 渲染成裸 `&` 再补字面
  // `mp;`，整行显示错乱。C 代码里 `&`、`&&`、`<`、`>`、字符串高频，命中面大。
  // 做法：先按原文求出所有命中区间 → 逐段 esc 后拼起来，标记插在区间两侧。
  function _escChunks(text, spans) {
    let out = '', at = 0;
    for (const [s, e] of spans) {
      out += esc(text.slice(at, s)) + '<mark>' + esc(text.slice(s, e)) + '</mark>';
      at = e;
    }
    return out + esc(text.slice(at));
  }

  // 前端必须与后端 smart-case 同口径：后端 `smart_case = not case`，
  // 未勾 Aa 时不传 --case-sensitive，rg 走 smart-case——**模式含大写即
  // 区分大小写**。只按开关判定会让查 `Memcpy` 时前端把行内先出现的
  // `memcpy` 也标上，与后端命中点错位。
  const _ci = (q) => !st.caseOn && !/[A-Z]/.test(q || '');

  function _findSpans(text, q) {
    const spans = [];
    if (!q) return spans;
    if (st.wordOn) {
      // 全词：复刻 rg -w 的边界。用 Unicode 词类近似（\p{L}\p{N}_）——
      // 与 rg 的 Alphabetic+Mark+Decimal_Number+Connector 仍有细微差异
      // （组合符/½/Ⅳ 等），但那属于极端字符；宁可少标也不要错位。
      const re = new RegExp('(^|[^\\p{L}\\p{N}_])(' +
        q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') +
        ')(?![\\p{L}\\p{N}_])', 'gu' + (_ci(q) ? 'i' : ''));
      let m;
      while ((m = re.exec(text)) !== null) {
        const start = m.index + m[1].length;
        spans.push([start, start + m[2].length]);
        // 零宽保证不会死循环：m[2] 至少一个字符；但仍显式防呆
        if (re.lastIndex <= m.index) re.lastIndex = m.index + 1;
      }
      return spans;
    }
    // 字面：直接在原文上扫，忽略大小写时用 lower 同长偏移（ASCII 安全）
    if (_ci(q)) {
      const lt = text.toLowerCase(), lq = q.toLowerCase();
      let i = 0;
      while ((i = lt.indexOf(lq, i)) >= 0) {
        spans.push([i, i + q.length]);
        i += Math.max(1, q.length);
      }
    } else {
      let i = 0;
      while ((i = text.indexOf(q, i)) >= 0) {
        spans.push([i, i + q.length]);
        i += Math.max(1, q.length);
      }
    }
    return spans;
  }

  function highlight(text, q) {
    // 字面高亮（正则/函数模式退化为不高亮——col 已可跳转）
    if (st.regexOn || st.fnOn || !q) return esc(text);
    try {
      return _escChunks(String(text), _findSpans(String(text), q));
    } catch (_) {
      // 正则构造失败（含孤立代理对等）不能让整行消失——退回纯转义
      return esc(text);
    }
  }

  // ---- 工具条交互（条件变化立即重搜——VSCode 语义，无需回车确定）----
  function bindToggle(el, key) {
    if (!el) return;   // WebView2 持久缓存的旧 index.html 可能没有这些按钮
    el.onclick = () => {   // 处理器内不能抛错拖垮整个模块（否则搜索功能全挂）
      st[key] = !st[key]; el.classList.toggle('on', st[key]);
      if (qEl.value.trim()) run();   // 已有关键词：切换即按新模式重搜
    };
  }
  bindToggle(caseEl, 'caseOn');
  bindToggle(wordEl, 'wordOn');
  bindToggle(rexEl, 'regexOn');
  bindToggle(fnEl, 'fnOn');
  // fn 与 \b 后端互斥（-w 会让 fn 的正则恒 0 命中）——开了 fn
  // 就把 \b 视觉置灰，避免用户以为「全词 + 函数」双条件生效。
  let _wordAutoOff = false;   // syncFnWord 自动关掉全词时置真，由 rexEl 处理器补一次重搜
  function syncFnWord() {
    if (!wordEl) return;
    // 正则模式下 `-w` 后端仍生效（只与 fn 互斥），但前端 regexOn 时不做高亮，
    // 用户看不到任何标记、也不知道 -w 把边界语义改掉了（如查 `foo)` 时 -w
    // 会额外检查尾部字符，结果与直觉相反）。只把按钮置灰还不够：`st.wordOn`
    // 仍为 true 并随请求发出去，用户看到结果变少却没有可关闭的入口（按钮
    // disabled 点不动，必须先关正则）。进入正则时直接强制关掉全词，
    // 让可见状态与生效状态一致。
    if (st.regexOn && st.wordOn) {
      st.wordOn = false;
      wordEl.classList.remove('on');
      _wordAutoOff = true;   // 告知调用方：生效条件已变，需要重搜一次
    }
    const off = st.fnOn || st.regexOn;
    wordEl.disabled = off;
    wordEl.style.opacity = off ? '0.35' : '';
    wordEl.title = st.fnOn
      ? '函数模式已自带定义边界，全词匹配此处不生效'
      : st.regexOn
        ? '正则模式与全词互斥（已自动关闭全词）'
        : '全词匹配（同 VSCode \\b：ddr_rank 不匹配 ddr_rank_a）';
  }
  if (fnEl) {
    const _origFnToggle = fnEl.onclick;
    fnEl.onclick = () => { _origFnToggle(); syncFnWord(); };
  }
  if (rexEl) {
    const _origRexToggle = rexEl.onclick;
    rexEl.onclick = () => {
      _origRexToggle();
      _wordAutoOff = false;
      syncFnWord();
      // 全词被自动关掉时，本次点击只关了它，模式切换本身还没触发搜索——
      // 补一次（_origRexToggle 里的 run 用的是旧 wordOn）。
      if (_wordAutoOff) { _wordAutoOff = false; if (qEl.value.trim()) run(); }
    };
  }
  syncFnWord();
  // 输入防抖 400ms 自动搜（VSCode 同款即时感；Enter 仍可立即触发、Esc 取消）
  let _deb = 0;
  qEl.addEventListener('input', () => {
    clearTimeout(_deb);
    _deb = setTimeout(() => { if (qEl.value.trim()) run(); }, 400);
  });
  scopeEl.onclick = () => {
    st.scope = '';
    scopeEl.textContent = '范围：全部根';
    scopeEl.title = '点击重置为全部根';
    if (qEl.value.trim()) run();   // 重置即重搜
  };

  // 对外入口：右键「在此文件夹中搜索」预填范围并聚焦（tree-fileops 扩展点）
  const tsSearchIn = function (dirPath) {
    st.scope = dirPath || '';
    scopeEl.textContent = '范围：' + (dirPath ? relPath(dirPath) : '全部根');
    scopeEl.title = '范围：' + dirPath + '（点击重置为全部根）';
    // 切到搜索 sheet
    const tab = document.querySelector('.sidebar-sheet-tab[data-sheet="search"]');
    if (tab) tab.click();
    qEl.focus(); qEl.select();
  };

  // ---- SSE 消费（fetch streaming）----
  async function run() {
    const q = qEl.value.trim();
    if (!q) { resEl.innerHTML = '<div class="ts-empty">输入关键词回车搜索</div>'; return; }
    cancel();
    st.ctrl = new AbortController();
    st.files = 0; st.hits = 0; st.domMatches = 0;
    lastTruncated = false;
    const mine = runReq.claim();
    st.errMsg = '';
    clearTimeout(_deb);   // 立即 run 前清残留防抖，否则同词双搜
    resEl.innerHTML = '';
    statEl.textContent = '搜索中…';
    statEl.classList.add('run');
    const t0 = Date.now();
    // 逐根搜索（scope 空时循环全部根；有 scope 单根）
    const scopes = st.scope ? [st.scope] : roots().map(r => r.path);
    if (!scopes.length) { statEl.textContent = '未登记任何根目录（文件树先添加文件夹）'; statEl.classList.remove('run'); return; }
    let aborted = false;
    st.ctrl.signal.addEventListener('abort', () => { aborted = true; });
    try {
      // 多根并行：rg 各自独立子进程，并行只受 IO 上限（逐根 await 串行
      // 会 N 根=N 倍总时长），与 VSCode 全仓搜索同语义
      await Promise.all(scopes.map(sc => one(sc, q, () => aborted)));
    } catch (e) {
      // one() 把失败记进 st.errMsg、不往外抛，所以平时到不了这里——拼请求那一步同步炸了
      //（没有 fetch 之类）才走这条。过期的失败不许碰 errMsg：它是共享的，会跟着现在在途的
      // 那一趟一起显示出来
      if (!runReq.live(mine)) return;
      st.errMsg = st.errMsg || String(e);
    }
    if (!runReq.live(mine)) return;   // 已被更新搜索取代——不覆写新状态
    statEl.classList.remove('run');
    statEl.textContent = st.errMsg ? ('错误：' + st.errMsg) : ((aborted ? '已取消 · ' : '') +
      st.files + ' 文件 / ' + st.hits + ' 命中 · ' +
      ((Date.now() - t0) / 1000).toFixed(1) + 's' +
      (lastTruncated ? '（已达限额截断）' : ''));
  }

  function one(scope, q, isAborted) {
    return new Promise((resolve) => {
      fetch('/api/tree/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ q, scope, case: st.caseOn, regex: st.regexOn, word: st.wordOn, mode: st.fnOn ? 'function' : 'text' }),
        signal: st.ctrl.signal,
      }).then(r => {
        if (!r.ok) {   // 400/5xx 非 SSE 被静默吞
          // 只写 statEl 文案无效——run 尾会无条件重写 statEl（同一轮
          // 微任务，中间无 paint），终态仍「0 命中」。错误必须走 st.errMsg 让
          // run 尾以「错误：HTTP xxx」呈现
          st.errMsg = 'HTTP ' + r.status;
          statEl.textContent = '部分根搜索失败: HTTP ' + r.status;
          return resolve();
        }
        const reader = r.body.getReader();
        const dec = new TextDecoder();
        let buf = '';
        const pump = () => reader.read().then(({ done, value }) => {
          if (done || isAborted()) { resolve(); return; }
          buf += dec.decode(value, { stream: true });
          let i;
          while ((i = buf.indexOf('\n\n')) >= 0) {
            const line = buf.slice(0, i).trim();
            buf = buf.slice(i + 2);
            if (line.startsWith('data: ')) {
              try { onEvent(JSON.parse(line.slice(6)), q); } catch (_) {}
            }
          }
          pump();
        }).catch((e) => {
          // 流读到一半断了：与 HTTP 错误同一条通道。静默当成「这个根 0 命中」的话，终态是一句
          // 正常的「N 文件 / 0 命中」，用户以为真的没有。被取消、被新搜索取代而断的不算错
          if (!isAborted()) st.errMsg = st.errMsg || String((e && e.message) || e);
          resolve();
        });
        pump();
      }).catch((e) => {
        // 网络级失败（断网、后端没起）：同上
        if (!isAborted()) st.errMsg = st.errMsg || String((e && e.message) || e);
        resolve();
      });
    });
  }

  let curFileEl = null, curFileHead = null, curFilePath = '', curFileCount = 0;   // head 独立引用（curFileEl 链式插入后变 hit 行，querySelector 计数失效→恒 1）
  function onEvent(ev, q) {
    if (ev.type === 'error') { st.errMsg = ev.err; return; }   // run 尾统一展示
    if (ev.type === 'progress') {
      // 冷 IO 扫描期心跳：避免白屏死等（可点取消）
      if (st.ctrl) statEl.textContent = '扫描中… ' + ev.files + ' 文件 · ' + st.hits + ' 命中';
      return;
    }
    if (ev.type === 'file') {
      // 组头无封顶会让万级文件=万级 DOM（200 承诺被打穿）
      if (st.domMatches >= DOM_CAP && resEl.children.length >= DOM_CAP) { st.files++; return; }
      st.files++;
      curFilePath = ev.path; curFileCount = 0;
      const head = document.createElement('div');
      head.className = 'ts-file';
      head.innerHTML = '<span class="ts-fpath" title="' + esc(ev.path) + '">' +
        esc(relPath(ev.path)) + '</span><span class="ts-fn">0</span>';
      head.onclick = () => {
        // 切树 sheet + reveal 定位
        const tab = document.querySelector('.sidebar-sheet-tab[data-sheet="tree"]');
        if (tab) tab.click();
        // 必须走包装版 treeReveal（file-tree 导出的这个）——内部
        // _treeRevealRaw 不带并发序号，快速连点多个文件头时先发慢完成的会把
        // 高亮覆盖回旧目标。
        treeReveal(ev.path);
      };
      resEl.appendChild(head);
      curFileEl = head; curFileHead = head;
      return;
    }
    if (ev.type === 'match') {
      st.hits++; curFileCount++;
      const fn = curFileHead && curFileHead.querySelector('.ts-fn');
      if (fn) fn.textContent = curFileCount;
      if (st.domMatches >= DOM_CAP) {
        if (st.domMatches === DOM_CAP) {
          const more = document.createElement('div');
          more.className = 'ts-more';
          more.textContent = '… 结果过多，仅渲染前 ' + DOM_CAP + ' 条（其余计数）';
          resEl.appendChild(more);
          st.domMatches++;
        }
        return;
      }
      st.domMatches++;
      const row = document.createElement('div');
      row.className = 'ts-hit';
      row.innerHTML = '<span class="ts-ln">' + ev.line + '</span>' +
        '<span class="ts-txt">' + highlight(ev.text, q) + '</span>';
      const p = ev.path || curFilePath;
      row.onclick = () => {
        // 经文件分发注册表的智能打开入口（editor.js 登记）
        if (smartOpen)
          smartOpen(p, 'auto', { line: ev.line, col: ev.col || 1 });
      };
      // 追加到当前文件组（组头后）
      if (curFileEl && curFileEl.parentElement === resEl) {
        resEl.insertBefore(row, curFileEl.nextSibling);
        curFileEl = row;   // 链式插入保持组内顺序
      } else {
        resEl.appendChild(row);
      }
      return;
    }
    if (ev.type === 'summary') {
      if (ev.truncated) lastTruncated = true;   // run 尾部统一拼，避免被状态行整行覆盖
    }
  }

  function cancel() {
    if (st.ctrl) { try { st.ctrl.abort(); } catch (_) {} st.ctrl = null; }
    statEl.classList.remove('run');
  }

  qEl.addEventListener('keydown', e => {
    e.stopPropagation();
    if (e.key === 'Enter') { e.preventDefault(); run(); }
    else if (e.key === 'Escape') { cancel(); qEl.blur(); }
  });
  statEl.onclick = () => { if (st.ctrl) cancel(); };   // 搜索中点击状态条取消

  // Ctrl+Alt+G：全局唤起搜索 sheet（Ctrl+Alt+F 已被笔记搜索占用）
  document.addEventListener('keydown', e => {
    if (e.ctrlKey && e.altKey && (e.key === 'g' || e.key === 'G')) {
      e.preventDefault();
      tsSearchIn('');
    }
  });

// 对外表面改为 ES module 导出
export { tsSearchIn };
