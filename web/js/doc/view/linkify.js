// ============================================================
// docview / linkify —— 聊天流里的文档路径识别与改写
//
// 规则表：
//   形态                              识别
//   Markdown 链接 [文字](路径)          是（可带 #锚点）
//   行内代码里的路径                    是（支持反斜杠、空格）
//   裸路径 正斜杠 含目录分隔符/./开头     是
//   裸路径 反斜杠 盘符开头               是（**ZCode 不认，我方必须认**）
//   UNC \\服务器\共享\…                仅行内代码或引号里
//   带空格的路径                        仅行内代码或引号里
//   裸文件名，不带目录                   否（误报太多）
//   代码块里的路径                      否
//   已有的 <a href>                     不动
//
// 后缀：行号 :12 / :12:5 剥掉；锚点 #p:12 / #slide:3 保留当定位参数。
// 扩展名判断**先剥 # 后缀再比**（ZCode 拿整串比，带锚点的链接不生成卡片）。
//
// 防注入：路径只经 data-doc-open 传（encodeURIComponent），元素一律
// 用 createElement + textContent 组装，不拼 HTML 字符串——注入面为零。
// 只接受白名单扩展名。
// ============================================================

// 用户令：md / txt / json 也进文档面板，这里跟着认（否则 AI 回复里的
// `docs/报告.md` 仍不可点）。与 doc/view/anchor.js 的 EXT_KIND、src/doc/doc_anchor.py
// 的 EXT_KIND 与 split_anchor 正则逐项对应——四处都是手写名单，加一种类型四处一起改
const EXT = 'docx|doc|docm|dotx|dotm|pdf|xlsx|xls|xlsm|xltx|xltm|csv|pptx|ppt|pptm|potx|potm|ppsx|ppsm|png|jpe?g|gif|webp|bmp|ico|svg|md|txt|json';
const EXT_RE = new RegExp('\\.(?:' + EXT + ')$', 'i');

/**
 * 裸路径正则。只认：
 *   **盘符开头且斜杠紧跟其后**（D:\... / D:/...）
 *   或 **相对路径前缀**（./  ../  .\  ..\  \  /）
 * 不认裸文件名。
 *
 * **盘符那段必须带边界断言**：裸写 `[A-Za-z]:[\\/]` 时，`https://example.com/x.docx`
 * 里的 `s:/` 正好命中——实测 `findBarePaths('见 https://example.com/x.docx 那个')`
 * 返回 `["s://example.com/x.docx"]`，网址被当成盘符路径去打开。
 * 所以盘符前面不许是字母/数字/冒号/斜杠（`(?<![A-Za-z0-9:/\\])`），
 * 并且盘符后只允许**一个**分隔符后紧跟非分隔符（`D:\x` 可以，`s://x` 不行）。
 *
 * **相对路径不能只写 `\.{0,2}[\\/]`**：零个点时它匹配任意斜杠，`docs\report.docx`
 * 会被截成 `\report.docx`（目录名丢了），所以拆成两条明确的前缀。
 */
// 允许的字符：非空白、非这些「明显不属于路径」的标点。中文、括号、空格不在
// 裸路径里出现（空格路径只认行内代码/引号形态）。
// 锚点段 `#p:12` 必须整体吃进匹配（否则链接文本会停在 # 前面、锚点被拆到外面）。
// 路径片段允许的字符：非空白、非分隔符、非明显标点、**非全角括号引号**。
// 全角标点必须排除，否则 `（D:\a\b.docx）` 的 `（` 会被吃进路径里
// （实测返回 `（D:\a\b.docx`）。
const PSEG = '[^\\\\/\\s<>"\'`|?*（）【「『《〈]';

const BARE_START = '(?<![A-Za-z0-9:/\\\\.])' +            // 起点前必须是边界（含 `.`）
  '(?:' +
  '[A-Za-z]:[\\\\/](?![\\\\/])' +                          // 盘符：D:\ D:/ ，后面不能紧跟斜杠
  '|\\.{1,2}[\\\\/]' +                                      // ./ ../ .\ ..\
  // 只有**单个**反斜杠开头才算根路径；单个正斜杠开头不收——`//host/x.docx`
  // 是协议相对网址，`https://x/y.docx` 里的 `//` 也长这样。
  '|[\\\\](?![\\\\])' +
  // POSIX 绝对路径（/home/u/a.pdf）。`//` 开头是协议相对网址，靠 `(?!/)` 挡掉。
  '|\\/(?!\\/)' +
  ')?' +
  // 目录名序列（允许零段：`D:\a.docx` 合法）。**这一段必须有**，否则
  // `docs\report.docx` 会从 `\` 起算，把目录名丢掉。
  '(?:' + PSEG + '+[\\\\/])*';
const BARE_RE = new RegExp(
  BARE_START +
  // 主体**不含分隔符**：不排 `\\/` 时 `https://example.com/x.docx` 能整段被
  // 当成一个路径（目录段吃 `https:/`，主体接着吃 `//example.com/x.docx`）。
  // 排除后网址整段起不了匹配。
  PSEG + '+?\\.(?:' + EXT + ')' +                                 // 主体 + 扩展名
  // 可选行号后缀（`docs/a.docx:12` / `:12:5`，上游认这种写法）。
  // 放在锚点之前——`:12` 与 `#p:3` 不会同时出现。
  '(?::\\d+(?::\\d+)?)?' +
  '(?:#[-\\w:.!/]+)?' +                                           // 可选锚点（含 #slide:3/shape:7）
  '(?=[\\s,，。；;、)）\\]】"\'`「」『』《》！？：]|$)',                    // 右边界（含全角标点）
  'gi');

/** 行号后缀：:12 或 :12:5（剥掉）。 */
function stripLineNo(s) {
  return String(s).replace(/:\d+(?::\d+)?$/, '');
}

/**
 * 判断一段文本是不是一个完整的、该被链接化的文档路径。
 * 用于行内代码与 Markdown 链接（这两处允许空格与 UNC）。
 * @returns {{path, at, ok}}
 */
export function asDocPath(text) {
  let s = String(text == null ? '' : text).trim();
  if (!s) return { path: '', at: '', ok: false };
  // 去掉包裹的引号
  s = s.replace(/^["'`](.*)["'`]$/, '$1').trim();
  if (!s) return { path: '', at: '', ok: false };
  // **带协议的绝不当本地路径**（规则表「已有的 <a href> 不动」）：
  // https://example.com/x.docx 的扩展名也命中白名单，不排掉就会把网页链接
  // 改成本地文档链接、还把 href 删了（实测踩到）。
  if (/^[a-z][a-z0-9+.-]*:/i.test(s) && !/^[a-z]:[\\/]/i.test(s)) {
    return { path: '', at: '', ok: false };
  }
  // 只接受白名单扩展名（先剥 # 后缀再比）
  const hashAt = s.indexOf('#');
  const bare = hashAt < 0 ? s : s.slice(0, hashAt);
  const at = hashAt < 0 ? '' : s.slice(hashAt + 1);
  const stripped = stripLineNo(bare);
  if (!EXT_RE.test(stripped)) return { path: '', at: '', ok: false };
  // 裸文件名（不含任何目录分隔符）不接受
  if (!/[\\/]/.test(stripped)) return { path: '', at: '', ok: false };
  return { path: stripped, at, ok: true };
}

/** 能命中的一定有的形态：「.」紧跟白名单扩展名。
 *
 *  大正则的前缀全是可选的、主体又是懒惰的，文本的每个位置都会进去试一遍；中文正文没有空格、标点也算路径
 *  字符，一次尝试要扫到行尾——整段正文扫下来是平方级的。所以先花一眼的工夫看有没有这个形态，没有就不跑
 *  它。这道预筛以固定的「.」开头，每个位置一眼能否掉；它只可能多放（放进去的照旧由大正则判），不会漏：
 *  凡是大正则能命中的，串里一定有这个形态 */
const EXT_HIT = new RegExp('\\.(?:' + EXT + ')', 'i');
export function mayHaveDocPath(text) {
  return EXT_HIT.test(String(text || ''));
}

const WORD = /\S+/g;

/**
 * 在纯文本里找裸路径。返回 [{ index, length, path, at, alt? }]：alt 是路径前面紧贴的汉字被剥掉之前的
 * 那一个整段（见 hanLead），打开的时候当备选。
 * 供文本节点切片用。
 *
 * 按空白切成词、逐词找，不拿大正则扫整段（为什么整段扫是平方级的见 mayHaveDocPath）：能命中的串里没有
 * 空白（路径字符就不含它），词首的前一个字符是空白或者没有、词尾的后一个字符也是，所以大正则两头的断言
 * 在词上与在整段上一个意思——逐词找出来的和整段找出来的一字不差。词里连「. + 扩展名」都没有的，正则不跑。
 */
// 路径的硬起点：盘符、./ ../、根路径。匹配串以这些开头，前面就没有汉字可剥
const HARD_START = /^(?:[A-Za-z]:[\\/]|[.\\/\\])/;
const HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/;

/**
 * 相对路径（前面没有硬起点）紧贴着前面的汉字时，汉字被当成了第一段目录名吃进来：「报告在docs/审计/报告.md」
 * 整个成了路径，点开找不到。第一段里汉字后面还跟着一段的，从那里起算（「docs/审计/报告.md」）；第一段最后
 * 一个字就是汉字的照旧当中文目录名（「文档/报告.md」「第3章/说明.md」）。两种写法语法上分不开——目录真叫
 * 「我的docs」时会被切成「docs」，所以没切之前的整个形态留给打开的时候当备选。返回起点该往后挪几个字符。
 */
function hanLead(raw) {
  if (HARD_START.test(raw)) return 0;
  const seg = (raw.match(/^[^\\/]+/) || [''])[0];
  let last = -1;
  for (let i = 0; i < seg.length; i++) if (HAN.test(seg[i])) last = i;
  return last >= 0 && last < seg.length - 1 ? last + 1 : 0;
}

export function findBarePaths(text) {
  const s = String(text || '');
  const out = [];
  WORD.lastIndex = 0;
  let w;
  while ((w = WORD.exec(s)) !== null) {
    const word = w[0];
    if (!mayHaveDocPath(word)) continue;
    BARE_RE.lastIndex = 0;
    let m;
    while ((m = BARE_RE.exec(word)) !== null) {
      let raw = m[0];
      let index = m.index;
      let alt = '';
      const skip = hanLead(raw);
      if (skip) { alt = raw; raw = raw.slice(skip); index += skip; }
      // 再校验一次（正则宽松，可能吃到句尾标点）
      const hashAt = raw.indexOf('#');
      const bare = stripLineNo(hashAt < 0 ? raw : raw.slice(0, hashAt));
      const at = hashAt < 0 ? '' : raw.slice(hashAt + 1);
      if (!EXT_RE.test(bare) || !/[\\/]/.test(bare)) continue;
      const hit = { index: w.index + index, length: raw.length, path: bare, at };
      if (alt) hit.alt = stripLineNo(alt.split('#')[0]);
      out.push(hit);
    }
  }
  return out;
}

/**
 * 把一段 HTML 字符串里的文档路径改写成可点链接。
 * @param {string} html 已经过 markdown-it 渲染的 HTML
 * @returns {string}
 */
export function linkifyHtml(html) {
  if (!html || typeof html !== 'string') return html || '';
  let doc;
  try {
    doc = new DOMParser().parseFromString('<div id="dv-root">' + html + '</div>', 'text/html');
  } catch (_) { return html; }
  const root = doc.getElementById('dv-root');
  if (!root) return html;
  linkifyNode(root);
  return root.innerHTML;
}

/**
 * 就地改写一个**已在页面里**的 DOM 子树（不重新序列化，保住已绑的事件）。
 * ask-md 的 renderMd 用这个——先拿到容器再就地改，避免 innerHTML 往返。
 */
export function linkifyNode(root) {
  if (!root || !root.querySelectorAll) return root;
  const doc = root.ownerDocument || document;

  // ① 已有 <a href> 的：命中可点路径的改写（去掉原点击行为）
  root.querySelectorAll('a[href]').forEach((a) => {
    const href = a.getAttribute('href') || '';
    // **必须先解码**（中文链接）：
    // markdown-it 输出时把中文与反斜杠百分号编码，`[报告](D:\work\报告.docx)`
    // 得到 href="D:%5Cwork%5C%E6%8A%A5%E5%91%8A.docx"。asDocPath 看到
    // `D:%` 会把 `/^[a-z][a-z0-9+.-]*:/` 当成 URL 协议而拒收——中文路径的
    // Markdown 链接因此全失效。解码失败（文件名里真有裸 `%`）就用原文。
    let raw = href;
    try { raw = decodeURIComponent(href); } catch (_) { raw = href; }
    const r = asDocPath(raw);
    if (!r.ok) return;   // http(s) / 其它协议 / javascript: 一律不动
    a.setAttribute('data-doc-open', encodeURIComponent(r.path));
    if (r.at) a.setAttribute('data-doc-at', encodeURIComponent(r.at));
    a.classList.add('hg-doclink');
    // **删掉 href、改用 role=link + tabindex**。
    // 保留 href="#" 会让合成 click 走「默认动作」路径而跳过监听器（实测：
    // dispatchEvent 连元素自身的 click 监听都不触发、defaultPrevented 却为
    // true）。删掉 href 后它是普通元素，事件正常冒泡；键盘可达性靠 tabindex
    // 与 role 补回来。
    a.removeAttribute('href');
    a.setAttribute('role', 'link');
    if (!a.hasAttribute('tabindex')) a.setAttribute('tabindex', '0');
  });

  // ② 文本节点：切裸路径。跳过 <a>、<pre>、<code>
  // 用 DOM 操作组装（不用 innerHTML 拼）——节点内容本来就是纯文本，再走一遍
  // HTML 字符串既多余又会二次转义（& 变成 &amp;amp;）
  const walk = (node) => {
    const kids = [...node.childNodes];
    for (const n of kids) {
      if (n.nodeType === 3) {
        const hits = findBarePaths(n.nodeValue);
        if (!hits.length) continue;
        const frag = doc.createDocumentFragment();
        let last = 0;
        for (const h of hits) {
          if (h.index > last) frag.appendChild(doc.createTextNode(n.nodeValue.slice(last, h.index)));
          const a = doc.createElement('a');
          a.className = 'hg-doclink';
          // 不设 href（见上：href="#" 会让合成 click 跳过监听器）；
          // role/tabindex 补键盘可达性
          a.setAttribute('role', 'link');
          a.setAttribute('tabindex', '0');
          a.setAttribute('data-doc-open', encodeURIComponent(h.path));
          if (h.at) a.setAttribute('data-doc-at', encodeURIComponent(h.at));
          if (h.alt) a.setAttribute('data-doc-open-alt', encodeURIComponent(h.alt));
          a.textContent = n.nodeValue.slice(h.index, h.index + h.length);
          frag.appendChild(a);
          last = h.index + h.length;
        }
        if (last < n.nodeValue.length) frag.appendChild(doc.createTextNode(n.nodeValue.slice(last)));
        n.parentNode.replaceChild(frag, n);
      } else if (n.nodeType === 1) {
        const tag = n.tagName;
        if (tag === 'A' || tag === 'PRE' || tag === 'CODE' || tag === 'SCRIPT' || tag === 'STYLE') continue;
        walk(n);
      }
    }
  };
  walk(root);

  // ③ 行内代码：整个文本就是一个路径的，包起来（上一步跳过了 CODE）
  root.querySelectorAll('code').forEach((c) => {
    // 只处理不在 <pre> 里的行内代码
    if (c.closest('pre')) return;
    if (c.querySelector('.hg-doclink')) return;
    const r = asDocPath(c.textContent || '');
    if (!r.ok) return;
    const a = doc.createElement('a');
    a.className = 'hg-doclink';
    a.setAttribute('data-doc-open', encodeURIComponent(r.path));
    if (r.at) a.setAttribute('data-doc-at', encodeURIComponent(r.at));
    a.textContent = c.textContent;
    c.textContent = '';
    c.appendChild(a);
  });

  return root;
}
