// 结论附件卡片：从一整个回合的助手正文里抽出文件引用、照 ZCode 的规则组装成卡片候选。纯函数，不碰 DOM、不碰网络。
//
// 规则（对照 ZCode 的 assistantFileReferences / assistantPreviewCards）：
//   · 候选从整回合所有助手正文拼起来的文本里抽；顺序是 Markdown 链接 → file:// URL →
//     引号 / 反引号包着的带后缀路径 → 角括号整段包着的路径 → 正文里的裸路径；前面抽过的位置保护起来，
//     后面的规则不再命中（错配的引号同样保护，不能从里面再捞出一条路径来）。
//   · 引号里的内容带全角标点（`"out/a.docx，out/b.docx"`）时按标点切开各段各自认，整段照旧留作候选；
//     裸路径本来就按全角标点切段。只按标点切、不按汉字切（见 pathsFromInner）。
//   · 类型只有 md / docx / xlsx / pptx / pdf 与图片（用户原话「图片或者文档md，word等等」）；
//     ZCode 的 html / 视频 / 音频在本仓库文档面板没有打开通路，不出卡。
//   · 正文引用不按类型分（任意类型都参与抽取），但所有候选统一过「本回合创建 / 修改过」这道门
//     （用户拍板「当前回合的会话创建/修改过的才算」）：写类工具行、后端记录的变更集、stat 的
//     mtime 落回合时间窗三路任一命中才算（见 turnGate / madeInTurn）。本回合改过的文件即使正文
//     没提到，也直接从变更集成卡（用户拍板「本轮会话所有创建/修改过的文件的路径可以直接记录下来，
//     会话结束后做成附件」）。
//   · 按出现位置从正文末尾往前排、按归一化路径去重、候选最多 15 张；存在性校验后可见最多 10 张。
//   · 相对路径按会话项目目录解析；`~/` 开头的路径不认（那是给用户看的 shell 写法）。
//   · 路径里的反斜杠是目录分隔符；只有 Markdown 链接目的地里的 `\(` `\)` `\\` 才是转义，只在那条来路还原——
//     对所有来路还原会把 `D:\资料\(归档)\报告.docx` 的分隔符吃掉、把 `\\server\share` 的 UNC 写法拆掉。
//   · `#` 之后是锚点（`方案.md#实施步骤`、`report.pdf#page=3`），判型与解析都先剥掉；`%23` 是文件名里的字面 #。
//   · 存在性结论缓存 60 秒，只记「明确在 / 明确不在」：查询失败（网络错误、非 JSON 的错误页、后端重启窗口）
//     这一次按不在出卡、不记进缓存——瞬时失败不会把这一回合的卡片锁 60 秒。缓存过期后回合被虚拟列表卸载再
//     挂载，上一次那份结论先画出来，重查回来再刷新，不先空一帧再回填。
//   · 边界有歧义时（紧贴汉字「已修改a.md」vs「年度总结2024.docx」、含空格的相对路径、
//     引号里的整句）同一处给出多个候选，由后续的存在性校验（/api/doc/stat）挑出真正在盘上的
//     那一个——抽取本身不做猜测性二选一。所有扫描都是线性的（逐字符状态机 / 按段），
//     不做带回溯的整段正则；候选上限按归一化路径去重后计。

export const MAX_CANDIDATES = 15;
export const MAX_VISIBLE = 10;
const MAX_CANDS = 1200;     // 单组候选硬上限（头 1160 按长度序、尾 40 最短后缀；实测合法构造最多约 1010，覆盖留有余量）
export const WRITE_TOOLS = new Set(['Write', 'Edit', 'MultiEdit', 'NotebookEdit']);

/** 出卡的类型表。只收文档面板打得开的类型（`EXT_KIND` 里的），否则点了卡片没有反应；
 *  认哪些扩展名只在这张表里写——切段、判型都从它派生。 */
export const TYPES = [
  { exts: ['.md'], kind: 'markdown', sub: '文档 · MD' },
  { exts: ['.docx'], kind: 'docx', sub: '文档 · DOCX' },
  { exts: ['.xlsx'], kind: 'xlsx', sub: '表格 · XLSX' },
  { exts: ['.pptx'], kind: 'pptx', sub: '演示文稿 · PPTX' },
  { exts: ['.pdf'], kind: 'pdf', sub: '文档 · PDF' },
  { exts: ['.png'], kind: 'image', sub: '图片 · PNG' },
  { exts: ['.jpg', '.jpeg'], kind: 'image', sub: '图片 · JPG' },
  { exts: ['.gif'], kind: 'image', sub: '图片 · GIF' },
  { exts: ['.webp'], kind: 'image', sub: '图片 · WEBP' },
  { exts: ['.bmp'], kind: 'image', sub: '图片 · BMP' },
  { exts: ['.ico'], kind: 'image', sub: '图片 · ICO' },
  { exts: ['.svg'], kind: 'image', sub: '图片 · SVG' },
];

const OTHER_QUOTES = '"\'`“”‘’';
const FILE_URL_RE = /\bfile:\/\/[^\s<>()[\]`"'*“”‘’（），。！？；：、【】《》「」…—～]+/gi;
const FILE_URL_IN = /file:\/\/[^\s<>()[\]`"'“”‘’（），。！？；：、【】《》「」…—～]+/gi;
const DRIVE_IN = /(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s<>()[\]`"'“”‘’（），。！？；：、【】《》「」…—～]*/g;
const DRIVE_AT = /(?<![A-Za-z0-9])[A-Za-z]:[\\/]/;
const UNC_AT = /\\\\/;
const UNC_IN = /\\\\[^\s<>()[\]`"'“”‘’（），。！？；：、【】《》「」…—～]*/g;
// 裸路径 token：不含空白、引号、全角标点与常见半角标点；括号留在段内，两端由 stripParens 剥掉
const BARE_TOKEN_RE = /[^\s"'`“”‘’（），。！？；：、【】《》「」\[\]{}<>|*,;!?…—～]+/gu;
const TOKEN_RE = /\S+/g;
// 句子里的全角标点：取的是裸路径 token 分隔符里全角的那一段（两处要一起改）。引号里的内容按空白切词，全角标点
// 不算空白——`out/a.docx，out/b.docx` 整段只认得出一条带逗号的假路径，两份都丢。只按标点切、不按汉字切：
// 路径后面紧跟别的字而中间没有标点的（`out/a.docx请查收`）照旧不认
const FW_PUNCT = '（），。！？；：、【】《》「」…—～';
const FW_RUN = new RegExp('[' + FW_PUNCT + ']+', 'g');
const FW_EDGE = new RegExp('^(?:[' + FW_PUNCT + ']+)|(?:[' + FW_PUNCT + ']+)$', 'g');
const MAX_BARE_LEN = 512;
const MAX_TOKEN_LEN = 1024;
const HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/;
const isWord = (c) => typeof c === 'string' && c.length === 1 && /[A-Za-z0-9]/.test(c);
/** 一行里的单引号怎么算：'（撇号，不算引号）与其余单引号（由 scanQuotedLine 按贪心回退 5 配对）。
 *  缩写（前后都是字母数字：It's）是撇号；前是字母数字、后不是、且前词长度 > 1 且不含路径字符
 *  （`teams'`、`users'`）是「软撇号」；其余（词含路径的 `file.docx'`、`'hello'` 的收尾、开引号）
 *  都按引号。非缩写、非路径撇号的单引号总数为奇数时，其中第一个软撇号视作所有格撇号
 *  （`'The teams' report …'` 句首开引号与末尾闭引号成对；`"Click 'Save All Changes' …"` 两处成对）。 */
function scanSingles(s) {
  const apos = new Set();
  const soft = [];
  const rest = [];
  for (let i = 0; i < s.length; i++) {
    if (s[i] !== "'") continue;
    const prev = i > 0 ? s[i - 1] : '';
    const next = i + 1 < s.length ? s[i + 1] : '';
    if (isWord(prev) && isWord(next)) { apos.add(i); continue; }          // It's
    if (isWord(prev) && !isWord(next)) {
      let j = i - 1;
      while (j >= 0 && /[A-Za-z0-9./\\:]/.test(s[j])) j--;
      const word = s.slice(j + 1, i);
      if (word.length > 1 && !/[./\\:]/.test(word)) { soft.push(i); rest.push(i); continue; }
    }
    rest.push(i);
  }
  if (rest.length % 2 === 1 && soft.length) apos.add(soft[0]);
  return { apos, soft, rest: rest.length };
}

/** 去掉路径尾巴上的标点与 `:行[:列]` 行号后缀。 */
export function cleanCandidate(raw) {
  return String(raw || '')
    .trim()
    .replace(/[.,;!?，。！？；：、]+$/, '')
    .replace(/:\d+(?::\d+)?$/, '');
}

/** 已解析的路径认哪种附件（md / docx / xlsx / pptx / pdf / 图片）；认不出返回 null。
 *  只给解析完的路径用：路径里已经没有锚点，`%23` 还原出来的 `#` 是文件名里的字面字符，不剥。 */
export function typeOfPath(path) {
  const low = cleanCandidate(String(path || '')).toLowerCase();
  return TYPES.find((t) => t.exts.some((e) => low.endsWith(e))) || null;
}

/** 一段引用原文认哪种附件；认不出返回 null。
 *  `#` 之后是锚点，判型前先剥——各条抽取规则都是先问它、再交给 resolvePath，在这里剥一次就够。
 *  解析出来的路径不能再问它（会把 `a#b.docx` 这种文件名判没），用 typeOfPath。 */
export function typeOf(path) {
  return typeOfPath(String(path || '').replace(/#.*$/, ''));
}

/** 路径归一化成正斜杠形态（比较与展示都用它）：合并重复斜杠、消掉 `.` / `..`。 */
export function normalizePath(p) {
  const raw = String(p || '').trim().replaceAll('\\', '/');
  if (!raw) return '';
  const unc = raw.startsWith('//');
  const body = (unc ? raw.slice(2) : raw).replace(/\/+/g, '/');
  const leading = unc ? '//' : (body.startsWith('/') ? '/' : '');
  const parts = [];
  const rest = unc ? body : body.slice(leading.length);
  for (const seg of rest.split('/')) {
    if (!seg || seg === '.') continue;
    if (seg === '..') { if (parts.length) parts.pop(); continue; }
    parts.push(seg);
  }
  return leading + parts.join('/');
}

const keyOf = (p) => normalizePath(p).toLowerCase();
const isAbs = (p) => /^[A-Za-z]:[\\/]/.test(p) || /^\\\\/.test(p) || /^\//.test(p);

function parseFileUrl(raw) {
  try {
    const u = new URL(raw);
    if (u.protocol !== 'file:') return null;
    let p = u.pathname;
    try { p = decodeURI(p); } catch (_) {}
    if (/^\/[A-Za-z]:\//.test(p)) return p.slice(1);
    if (u.hostname && u.hostname !== 'localhost') return '//' + u.hostname + p;
    return p;
  } catch (_) {
    return null;
  }
}

function joinUnderCwd(rel, cwd) {
  const base = normalizePath(cwd);
  if (!base) return null;
  const abs = normalizePath(base + '/' + rel.replace(/^[\\/]+/, ''));
  const bl = base.toLowerCase();
  const al = abs.toLowerCase();
  if (al !== bl && !al.startsWith(bl + '/')) return null;   // 逃出会话目录的相对引用不认
  return abs;
}

/** 正文里的一小段路径文本 → 绝对路径（归一化成正斜杠）。认不出 / 解析不了返回 null。 */
export function resolvePath(raw, cwd) {
  let s = String(raw || '').trim().replace(/^<|>$/g, '');
  if (!s) return null;
  // Markdown 链接里的转义括号由 scanMarkdownLinks 在调到这里之前还原：这里不还原，反斜杠一律当分隔符
  if (/^file:\/\//i.test(s)) {
    const p = parseFileUrl(s);
    return p ? normalizePath(p) : null;
  }
  s = s.replace(/#.*$/, '');                  // 锚点先剥：%23 是文件名里的字面 #
  if (/%[0-9A-Fa-f]{2}/.test(s)) {
    try { s = decodeURIComponent(s); } catch (_) {}
  }
  s = cleanCandidate(s);
  if (!s) return null;
  if (/^(?:https?|mailto):/i.test(s)) return null;
  if (s === '~' || /^~[\\/]/.test(s) || /^~[^\\/]+[\\/]/.test(s)) return null;
  if (isAbs(s)) return normalizePath(s);
  return joinUnderCwd(s.replace(/^\.\//, ''), cwd);
}

// protectedRanges 按起点升序、两两不重叠：查询二分（线性扫全表在长正文里是平方级）
function overlaps(start, end, ranges) {
  let lo = 0, hi = ranges.length - 1, idx = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (ranges[mid][0] < end) { idx = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return idx >= 0 && ranges[idx][1] > start;
}

function protect(ranges, s, e) {
  if (overlaps(s, e, ranges)) return false;
  const last = ranges[ranges.length - 1];
  if (!last || last[1] <= s) { ranges.push([s, e]); return true; }   // 顺序推进的常见情形 O(1)
  let lo = 0, hi = ranges.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ranges[mid][0] < s) lo = mid + 1; else hi = mid;
  }
  ranges.splice(lo, 0, [s, e]);
  return true;
}

// 并入一段保护区间：与已有区间重叠或相邻的直接合并，表保持按起点升序、两两不重叠
function protectUnion(ranges, s, e) {
  if (e <= s) return;
  let lo = 0, hi = ranges.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ranges[mid][1] < s) lo = mid + 1; else hi = mid;
  }
  let ns = s, ne = e;
  let i = lo;
  while (i < ranges.length && ranges[i][0] <= ne) {
    ns = Math.min(ns, ranges[i][0]);
    ne = Math.max(ne, ranges[i][1]);
    i++;
  }
  ranges.splice(lo, i - lo, [ns, ne]);
}

/** 剥掉段两端不配平的括号：`(out/a.docx)` → `out/a.docx`，`(out/a.docx` → `out/a.docx`。 */
function stripParens(s) {
  let a = 0, b = s.length;
  let open = 0, close = 0;
  for (let i = 0; i < s.length; i++) {
    if (s[i] === '(') open++;
    else if (s[i] === ')') close++;
  }
  const outerPair = () => {
    let d = 0;
    for (let i = a; i < b; i++) {
      if (s[i] === '(') d++;
      else if (s[i] === ')') { d--; if (d === 0 && i < b - 1) return false; }
    }
    return d === 0;
  };
  while (b - a > 1) {
    if (s[a] === '(' && open > close) { a++; open--; continue; }
    if (s[b - 1] === ')' && close > open) { b--; close--; continue; }
    if (s[a] === '(' && s[b - 1] === ')' && outerPair()) { a++; b--; open--; close--; continue; }
    break;
  }
  return s.slice(a, b);
}

/** 贴汉字的前缀可能剥掉的起点偏移：首段里每个汉字之后的非空后缀都是候选起点，全部给出
 *  （切点数 = 首段汉字数；调用方受 MAX_BARE_LEN 512 约束，最终由 buildCards 的 MAX_CANDS 截断）——长前缀中文句
 *  「已经成功为您生成了report.docx」能切出 `report.docx`，长中文文件名「已生成年度工作总结报告2024.docx」
 *  能切出 `年度工作总结报告2024.docx`，超长中文文件名也不靠窗口近似；汉字后紧接 `.` 的位置
 *  （「图.png」）不切。剥离结果与整段都留作候选，存在性定夺。 */
function hanCuts(raw) {
  if (DRIVE_AT.test(raw) || UNC_AT.test(raw)) return [];
  const seg = (raw.match(/^[^\/]+/) || [''])[0];
  const all = [];
  for (let i = 0; i < seg.length; i++) {
    if (!HAN.test(seg[i])) continue;
    const c = i + 1;
    if (c >= raw.length || raw[c] === '.') continue;
    all.push(c);
  }
  return all;                                // 升序：切点靠前 = 后缀越长
}

/** 按空白切词：剥两端不配平的括号，再剥两端的引号 / 撇号（嵌套引号里的 `'out/my`、`file.docx'`），
 *  偏移按剥后的串算准。 */
function tokensOf(s) {
  const out = [];
  const re = new RegExp(TOKEN_RE.source, 'g');
  let m;
  while ((m = re.exec(s)) !== null) {
    const full = m[0];
    const stripped = stripParens(full);
    if (!stripped) continue;
    let at = m.index + full.indexOf(stripped);
    let raw = stripped.replace(/^["'‘’“”`]+/, '');
    at += stripped.length - raw.length;
    raw = raw.replace(/["'‘’“”`]+$/, '');
    if (!raw) continue;
    out.push({ raw, at, e: at + raw.length });     // e：剥引号后的原文终点
  }
  return out;
}

const isTilde = (r) => /^~[\\/]/.test(r) || /^~[^\\/]+[\\/]/.test(r);

/** 按全角标点把一段内容切开：[{text, at}]（非空的各段；at 相对这段内容的开头）。 */
function fwPieces(s) {
  const out = [];
  let at = 0;
  for (const m of s.matchAll(FW_RUN)) {
    if (m.index > at) out.push({ text: s.slice(at, m.index), at });
    at = m.index + m[0].length;
  }
  if (at < s.length) out.push({ text: s.slice(at), at });
  return out;
}

/** 引号里的一段内容 → 候选 [{raw, at, g, alt?}]（at 是相对内容开头的偏移；g 是组内子源编号：
 *  同一处引用的不同读法归一组，存在性校验时组里挑第一个在盘上的）。
 *  带全角标点的内容认两路，哪一路是真的由存在性定夺：整段（去掉首尾的标点）照旧认一遍，它在组里最长、排在各段
 *  前面——文件名里带全角括号的（`报告（终稿）.docx`、`out/my file（终稿）.docx`）只有整段认得出；再按标点切开，
 *  各段各自认——`"out/a.docx，out/b.docx"` 两份都出、`"，out/a.docx"` 的前导逗号不再粘进路径。 */
function pathsFromInner(inner) {
  const lead = inner.length - inner.trimStart().length;
  const s = inner.trim();
  if (!s) return [];
  const pieces = fwPieces(s);
  if (pieces.length === 1 && pieces[0].text === s) return pathsOfSpan(s, lead);
  const core = s.replace(FW_EDGE, '');
  const out = [];
  const seen = new Set();
  const take = (list) => {
    for (const p of list) {
      const k = p.at + '\u0000' + p.raw;
      if (seen.has(k)) continue;
      seen.add(k);
      out.push(p);
    }
  };
  if (core) take(pathsOfSpan(core, lead + s.indexOf(core)));
  for (const pc of pieces) take(pathsOfSpan(pc.text, lead + pc.at));
  return out;
}

/** 一段内容 → 候选：调用方已把首尾的全角标点剥掉，中间的按空白切词；lead 是它在引号内容里从哪儿起
 *  （偏移照旧相对引号内容的开头）。 */
function pathsOfSpan(s, lead) {
  const out = [];
  const seen = new Set();
  let g = 0;                                    // 每组一个子源编号
  const push = (raw, at, alt, grp, e) => {
    const r = String(raw || '');
    if (!r || r.length > MAX_BARE_LEN || isTilde(r) || !typeOf(r)) return;
    if (/["`“”‘’]/.test(r) || r.startsWith("'") || r.endsWith("'")) return;   // 粘着引号的串不是路径；文件名里的撇号（John's）保留
    const k = (at + lead) + '\u0000' + r;
    if (seen.has(k)) return;
    seen.add(k);
    const item = { raw: r, at: at + lead, g: grp === undefined ? 0 : grp };
    item.e = e !== undefined ? e + lead : at + lead + r.length;
    if (alt) item.alt = true;
    out.push(item);
  };
  // 硬起点（file://、盘符、UNC）：三类匹配归并排序（同起点 FILE > DRIVE > UNC），游标跳过重叠
  const hardAll = [];
  const collectHard = (re, prio) => {
    for (const m of s.matchAll(re)) hardAll.push([m.index, m.index + m[0].length, m[0], prio]);
  };
  collectHard(FILE_URL_IN, 0);
  collectHard(DRIVE_IN, 1);
  collectHard(UNC_IN, 2);
  hardAll.sort((x, y) => x[0] - y[0] || x[3] - y[3]);
  const hardHits = [];
  let hardEnd = -1;
  for (const [st, en, txt] of hardAll) {
    if (st < hardEnd) continue;
    hardEnd = en;
    hardHits.push([st, en]);
    push(txt.replace(/[.,;:!?，。！？；：、]+$/g, ''), st, false, ++g);
  }
  // hardHits 按起点升序、两两不重叠：二分查某个偏移是否落在段内
  const inHard = (at) => {
    let lo = 0, hi = hardHits.length - 1, idx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (hardHits[mid][0] <= at) { idx = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return idx >= 0 && at < hardHits[idx][1];
  };
  const startedHard = hardHits.length > 0 && hardHits[0][0] === 0;
  const addRel = (raw, at, alt, grp, e) => {
    if (!raw || isTilde(raw)) return;
    const gr = grp === undefined ? ++g : grp;
    const forms = (r, isAlt) => {
      if (typeOf(r)) {
        push(r, at, isAlt, gr, e);
        for (const cut of hanCuts(r)) push(r.slice(cut), at + cut, true, gr, e);
      } else {
        for (const cut of hanCuts(r)) push(r.slice(cut), at + cut, true, gr, e);
      }
    };
    forms(raw, !!alt);
    const norm = raw.replace(/\s+/g, ' ');          // 原文词间多空格的单空格归一形态（偏移仍指原文跨度）
    if (norm !== raw && typeOf(norm)) {
      push(norm, at, true, gr, e);
      // 归一形态只切首段与最后一个 `/` 之后的文件名段，中间目录段不切：多段目录路径盘上只有中间段剥掉前缀的
      // 文件名时不出卡，属边界
      const slash = norm.lastIndexOf('/');
      const segs = slash > 0 ? [hanCuts(norm), hanCuts(norm.slice(slash + 1)).map((c) => slash + 1 + c)] : [hanCuts(norm)];
      for (const cut of segs.flat()) push(norm.slice(cut), at + cut, true, gr, e);
    }
  };
  const hasSpace = /\s/.test(s);
  if (!hasSpace) {
    // 引号紧贴包住的路径带不配平括号（`"out/a.docx)"`、`"(out/a.docx)"`）：剥掉后再认
    const sp = stripParens(s);
    const off = sp ? s.indexOf(sp) : 0;
    if (!hardHits.length && sp) addRel(sp, off);
    return out;
  }
  // 带空白：无汉字句子的整段、或从 0 起的硬起点整段（不含并列连接词）都作候选
  if (!hardHits.length && !HAN.test(s) && typeOf(s)) push(s, 0, false, ++g);
  if (startedHard && hardHits.length === 1 && typeOf(s) && !/\s(?:和|与|及|或|以及|and|or)\s/.test(s)) push(s, 0, false, ++g);
  const tokens = tokensOf(s);
  // 引号内「路径 + 尾部说明词」（`out/a.docx 2024`、`报告 2024.docx v2`、`out/my file.docx:12`）：
  // 去掉尾部 1~2 个词后若是附件路径、且首词像路径起点或汉字词，作为候选
  for (let drop = 1; drop <= 2 && drop < tokens.length; drop++) {
    const tail = tokens[tokens.length - drop - 1];
    const head = tokens[0];
    const cand = s.slice(head.at, tail.e);
    if (!typeOf(cand)) continue;
    const firstRaw = head.raw.endsWith(':') ? head.raw.replace(/:\d+$/, '') : head.raw;
    const looksPath = /[\/]/.test(firstRaw) || DRIVE_AT.test(firstRaw) || UNC_AT.test(firstRaw)
      || typeOf(firstRaw) !== null || HAN.test(firstRaw);
    if (looksPath) push(cand, head.at, false, ++g, tail.e);
  }
  for (const tk of tokens) {
    if (tk.raw.length > MAX_BARE_LEN) continue;
    addRel(tk.raw, tk.at, false, ++g, tk.e);
  }
  // 从带后缀的词（不在硬段内的）往前拼出各长度候选：带空格的相对路径（`out/my file.docx`）
  // 与硬起点后带空格的绝对路径（`C:/Program Files/App/report.docx`）。拼出的串取原文跨度
  // （从首个 token 的起点到末个 token 的终点），偏移与原文切片一致
  const firstHardIn = (x) => {
    let hit = null;
    for (const re of [DRIVE_IN, UNC_IN, FILE_URL_IN]) {
      re.lastIndex = 0;
      const mm = re.exec(x);
      re.lastIndex = 0;
      if (mm && (!hit || mm.index < hit.index)) hit = mm;
    }
    return hit;
  };
  for (let k = 0; k < tokens.length; k++) {
    if (!typeOf(tokens[k].raw)) continue;
    if (inHard(tokens[k].at)) continue;
    const gr = ++g;
    for (let n = 1; n <= Math.min(k, 6); n++) {
      const first = tokens[k - n];
      const mid = tokens.slice(k - n, k);
      if (mid.some((t) => typeOf(t.raw) !== null || /^(?:and|or|和|与|及|或|以及)$/i.test(t.raw))) continue;
      const end = tokens[k].e;
      const span = s.slice(first.at, end);
      if (!/[\\/]/.test(span)) continue;
      if (!typeOf(span)) continue;
      // 候选里若夹着硬起点（`See D:/My Documents/x.docx`），从硬起点起切才是真路径
      const hit = firstHardIn(span);
      if (hit && hit.index > 0) {
        addRel(span.slice(hit.index), first.at + hit.index, false, gr, end);
        continue;
      }
      // 首词得像是路径的起点（带分隔符 / 硬起点 / 自带后缀）：前面粘着普通单词（`See out/...`、`and out/...`）的不算一条
      const looksPath = /[\\/]/.test(first.raw) || DRIVE_AT.test(first.raw) || UNC_AT.test(first.raw) || typeOf(first.raw) !== null;
      if (!looksPath) continue;
      addRel(span, first.at, false, gr, end);
    }
  }
  // file:// 后带空格：`file:///D:/my docs/a.pdf`。tokens 按位置升序：二分找第一个覆盖 st 的 token，向后最多 4 个
  for (const m of s.matchAll(FILE_URL_IN)) {
    const st = m.index;
    let lo = 0, hi = tokens.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (tokens[mid].e <= st) lo = mid + 1; else hi = mid;
    }
    if (lo >= tokens.length) continue;
    const at0 = tokens[lo].at > st ? tokens[lo].at : st;
    let best = null;
    for (let j = lo; j < tokens.length && j <= lo + 4; j++) {
      if (tokens[j].at - at0 > MAX_BARE_LEN) break;
      const raw = s.slice(at0, tokens[j].e);
      if (typeOf(raw)) best = { raw, at: at0, e: tokens[j].e };
    }
    if (best) push(best.raw, best.at, false, ++g, best.e);
  }
  return out;
}

/** 一段引号内容里其它引号是否成对（撇号不算，数字前 `"` 是否是英寸与 scanQuotedLine 同口径用 digitClosesPath 判）：
 *  `He said 'out/a.docx' and ...` 平衡；`broken/x.docx' ...` 不平衡。 */
function quoteBalancedInner(inside) {
  const single = scanSingles(inside);
  const normals = [];
  for (let i = 0; i < inside.length; i++) if (inside[i] === '"' && !(i > 0 && /[0-9]/.test(inside[i - 1]))) normals.push(i);
  let sq = 0;
  let dq = 0, bq = 0, cl = 0, cr = 0, sl = 0, sr = 0;
  for (let i = 0; i < inside.length; i++) {
    const ch = inside[i];
    if (ch === "'") { if (!single.apos.has(i)) sq++; continue; }
    if (ch === '"') {
      if (!(i > 0 && /[0-9]/.test(inside[i - 1]) && !digitClosesPath(inside, normals, i))) dq++;
      continue;
    }
    else if (ch === '`') bq++;
    else if (ch === '“') cl++;
    else if (ch === '”') cr++;
    else if (ch === '‘') sl++;
    else if (ch === '’') sr++;
  }
  if (sq % 2 || dq % 2 || bq % 2 || cl !== cr || sl !== sr) return false;
  return true;
}

/** 数字前的 `"` 是英寸（`15"`）还是引号（`"out/a.docx:12"` 的闭引号）：普通 `"`（前非数字）一律是引号；
 *  数字前的看它前面最近一个普通 `"` 到它之间的内容（`ins`）：
 *  · 去掉末尾 `:12` / `:12:3` 后是附件路径 → 引号（`"out/a.docx:12"`）；
 *  · 后面同行还有普通 `"`：仅当 `ins` 去掉末尾一个词后是附件路径才算引号（`"out/a.docx 12"`、`"报告 2024.docx 第 12"`），
 *    否则是英寸（`"out/a.docx on a 15" monitor and "out/b.docx` 里的 `15"`）；
 *  · 后面没有普通 `"`（句尾）：`ins` 里抽得出附件路径就算引号（`"See out/a.docx on a 15" monitor`、
 *    `"out/my file.docx 15"`），否则是英寸（错配句句尾 `… "good/a.docx" on a 15" monitor` 里 `ins = " on a 15"`）。
 *  英寸不进配对表，否则未闭合开引号之后 / 错配句句尾的英寸会搅乱配对。`normals` 是这一行普通 `"` 的升序位置表。 */
function digitClosesPath(seg, normals, q) {
  let lo = 0, hi = normals.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (normals[mid] < q) lo = mid + 1; else hi = mid; }
  const p = lo > 0 ? normals[lo - 1] : -1;
  const after = lo < normals.length && normals[lo] > q;
  if (p < 0) return false;
  const ins = seg.slice(p + 1, q);
  if (ins.length > MAX_BARE_LEN + 16) return false;      // 超长的「路径 + 说明词」不可能是一条附件路径
  if (/["`“”‘’]/.test(ins)) return false;
  if (typeOf(ins.replace(/:\d+(?::\d+)?$/, ''))) return true;
  if (after) {
    const words = ins.trim().split(/\s+/);
    if (words.length < 2) return false;
    return typeOf(words.slice(0, -1).join(' ')) !== null;
  }
  return pathsFromInner(ins).length > 0;
}

/** 文本里的裸路径 token（按空白与标点切开，紧贴汉字的 `和out/a.docx` 也在后缀处切开；带原文起止偏移）：
 *  落单引号句里数引号内先写了几个路径，并定位第一条路径的末尾。 */
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
/** 扩展名之后是连接词、非字母数字或串尾就算一段的尽头。扩展名从 TYPES 派生（加一种类型只改那张表）；
 *  手写一份的话漏了新类型，`a.<新类型>和b.docx` 这种紧贴的复合 token 不切分，静默少一张卡。 */
const EXT_END_RE = new RegExp('\\.(?:' + TYPES.flatMap((t) => t.exts).map((e) => escapeRe(e.slice(1))).join('|')
  + ')(?=(?:and|then|or)|[^A-Za-z0-9]|$)', 'gi');
const CONNECTIVE_HEAD = /^(?:以及|然后|接着|还有|并且|或者|和|与|及|或|and|then|or)/i;
/** 按扩展名把一串文本切成段：[{at, e}]。`a.md.docx` 是一段（扩展名后跟 `.` 的不切）；
 *  `broken/x.docx和out/a.docx` 是两段。 */
function splitByExt(t) {
  const out = [];
  let from = 0;
  EXT_END_RE.lastIndex = 0;
  let em;
  while ((em = EXT_END_RE.exec(t)) !== null) {
    const end = em.index + em[0].length;
    if (end > from && t[end] !== '.') {
      out.push({ at: from, e: end });
      from = end;
      EXT_END_RE.lastIndex = end;
    }
  }
  return out;
}
function barePathTokens(s) {
  const out = [];
  const re = /[^\s"'`“”‘’（），。！？；：、【】《》「」\[\]{}<>|*,;!?…—～]+/gu;
  let m;
  while ((m = re.exec(s)) !== null) {
    const stripped = stripParens(m[0]);
    const t = stripped.replace(/[.,;:!?，。！？；：、]+$/, '');
    if (!t || !typeOf(t)) continue;
    const base = m.index + m[0].indexOf(t);
    for (const sp of splitByExt(t)) out.push({ at: base + sp.at, e: base + sp.e });
  }
  return out;
}

const CONNECTIVE_END = /(?:以及|然后|接着|还有|并且|或者|和|与|及|或|——|—|and|then|or)$/i;
/** 一段引号内容像错配外层（`"broken/x.docx 以及"good/a.docx`、`"broken/x.docx然后"good/a.docx`、
 *  `"broken/x.docx 和 "good/a.docx)`）：以空白 / 连接标点 / 开括号收尾，或「路径 + 连接词 / 破折号」收尾
 *  （不是「路径 + 一个尾词」的完整引用）。 */
function misOuterTail(inside) {
  if (/[ \t，：、；,;（({\[<「【《]$/.test(inside)) return true;
  const s = inside.trimEnd();
  const m = CONNECTIVE_END.exec(s);
  if (!m) return false;
  const pre = s.slice(0, m.index).trimEnd();
  return pre !== '' && typeOf(pre) !== null;
}

/** 把一段引号内容里已配的内层区间挖空，返回外层自己的那部分文字。 */
function outsideOf(inside, a, inner) {
  if (!inner.length) return inside;
  let x = '';
  let at = 0;
  for (const [pa, pb] of inner) {
    x += inside.slice(at, pa - a - 1) + ' '.repeat(pb - pa + 1);
    at = pb - a;
  }
  return x + inside.slice(at);
}

/** 外层自己的那部分文字以附件路径开头、后面还有别的字（`"broken/x.docx 和 "good/a.docx" 都已生成"`）→ 错配外层。
 *  开头那个词在全角标点处再切一刀，标点后面的字同样算「后面还有别的字」：`broken/x.docx，请看` 与
 *  `broken/x.docx 请看` 同判——引号里的内容既然按标点切开认得出这条路径，错配外层的判据就得跟上，
 *  否则带逗号的旧路径会从外层漏出来。 */
function outerLeadsPath(outside) {
  const ot = outside.trim();
  const m = /^(\S+)/.exec(ot);
  if (!m) return false;
  const cut = m[1].search(FW_RUN);
  const head = cut < 0 ? m[1] : m[1].slice(0, cut);
  return typeOf(head) !== null && ot.slice(head.length).trim() !== '';
}

/** 错配外层让位的二级判据（`misOuterTail` 成立之后）：闭引号后夹着带引号的引号词 / 英寸
 *  （`"broken/x.docx "mid 15" c 和 "good/a.docx"`、`"broken/x.docx "draft v2" 然后 "good/a.docx"`），
 *  或紧贴文字、到下一个引号之间隔着普通词（不是 `and`/`or`/`then` 这类连接词），
 *  后面还有路径对或裸路径（`"broken/x.docx "mid 15" c 和 out/a.docx`）→ 让位。
 *  闭引号后紧贴引号是夹层引号词 / 空夹层（`"broken/x.docx ""quoted"" 和 "good/a.docx"`、`"broken/x.docx "" and out/a.docx"`）：
 *  跳过连续引号后取夹层内容，夹层后还有路径就同样让位——空夹层后跟 `and`/`or`/`then` 与中文连接词同判
 *  （完整引用 `"out/a.docx"` 不以空白收尾，进不了本判据，无需在此拦英文连接词）。 */
function innerGapYields(seg, b, n, list, bi, used, isPathPair) {
  for (let j = bi + 1; j <= bi + 6 && j + 1 < list.length; j++) {
    if (used.has(j) || used.has(j + 1)) continue;
    if (seg.slice(b + 1, list[j]).includes('"') && isPathPair(j, j + 1)) return true;
  }
  if (b + 1 >= n || /\s/.test(seg[b + 1])) return false;
  if (seg[b + 1] === '"') {
    let qStart = b + 1;
    while (qStart < n && (seg[qStart] === '"' || /\s/.test(seg[qStart]))) qStart++;
    const nq = seg.indexOf('"', qStart);
    const gap = (nq < 0 ? seg.slice(qStart) : seg.slice(qStart, nq)).trim();
    return !!(barePathTokens(seg.slice(b + 1)).length && gap && !CONNECTIVE_END.test(gap));
  }
  const nq = seg.indexOf('"', b + 1);
  const gap = (nq < 0 ? seg.slice(b + 1) : seg.slice(b + 1, nq)).trim();
  return !!(gap && !CONNECTIVE_END.test(gap) && !/^(?:and|or|then)\b/i.test(gap) && barePathTokens(seg.slice(b + 1)).length);
}

/** 引号 / 反引号的一段：按引号类型栈配对（内层对先处理）——线性。
 *  同种开闭字符（" `）按开闭栈配对：嵌套 `"He said "out/…" done"` 内层成对、外层配到整句末尾；
 *  成对的内容平衡时抽路径（已落在内层保护段里的路径跳过，不重复认）；不平衡或抽不出路径的整段并入保护；
 *  落单的引号（外层只开不闭：`“broken/x.docx 和 “good/a.docx”`、`"broken/x.md'`）保护到下一个引号之前（不含它）。
 *  内层先处理：`“他说 “out/my file.docx”，请查收”` 内层路径被认领，外层抽不出时整段并入保护也不影响它。 */
function scanQuotedLine(seg, lineStart, protectedRanges, add) {
  const n = seg.length;
  if (!n) return;
  const singles = scanSingles(seg);
  const other = (i) => OTHER_QUOTES.includes(seg[i]);
  const pairs = [];
  const sorted = [];          // pairs 按起点升序的副本（二分找内层配对，不线性扫全表）
  const addPair = (a, b) => {
    pairs.push([a, b]);
    let lo = 0, hi = sorted.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid][0] < a) lo = mid + 1; else hi = mid; }
    sorted.splice(lo, 0, [a, b]);
  };
  const innerRanges = (a, b) => {
    // 落在 (a,b) 之内的已配对区间：从起点 > a 的第一个开始向后扫
    let lo = 0, hi = sorted.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid][0] <= a) lo = mid + 1; else hi = mid; }
    const out = [];
    for (let i = lo; i < sorted.length && sorted[i][0] < b; i++) {
      if (sorted[i][1] < b) out.push(sorted[i]);
    }
    return out;
  };
  const skip = [];            // [a, b) 不认的区间；b === -1 表示「保护到下一个引号之前」
  // 同字符引号（" ` '，撇号已剔除）：贪心就近配对——每个闭引号位置向前最多回退 5 处未用引号，
  // 找「内容平衡、且已配区间之外仍有路径」的一处配对（嵌套 `"He said "out/…" done"` 内层被认；
  // 外层整句 `'Check 'out/a.docx' and teams' report at out/my file.docx'` 的路径在区外也算）；
  // 余下未配的引号（外层只开不闭 / 错配句的旧路径）保护到下一个引号之前、不认
  for (const ch of ['"', '`', "'"]) {
    const list = [];
    const normals = [];        // 普通 `"`（前非数字）的升序位置：判数字前的 `"` 是英寸还是闭引号用
    if (ch === '"') for (let q = 0; q < n; q++) if (seg[q] === '"' && !(q > 0 && /[0-9]/.test(seg[q - 1]))) normals.push(q);
    for (let q = 0; q < n; q++) {
      if (seg[q] !== ch) continue;
      if (ch === "'" && singles.apos.has(q)) continue;
      if (ch === '"' && q > 0 && /[0-9]/.test(seg[q - 1]) && !digitClosesPath(seg, normals, q)) continue;   // 英寸不进配对表
      list.push(q);
    }
    // 一对引号是否像真正的附件引用：平衡、含 `.`、抽得出路径（前瞻用，带缓存）
    const pairCache = new Map();
    const isPathPair = (i, j) => {
      const key = i + ':' + j;
      if (pairCache.has(key)) return pairCache.get(key);
      const a = list[i], b = list[j];
      let ok = false;
      if (b - a >= 4) {
        const ins = seg.slice(a + 1, b);
        if (ins.includes('.') && quoteBalancedInner(ins) && pathsFromInner(ins).length) ok = true;
      }
      pairCache.set(key, ok);
      return ok;
    };
    // 无路径引号词（`'Open'`、`"Save As"`）：单个词或 ≤4 词短语、不含引号与点，整对保护但不当落单
    const wordPair = (ins) => {
      if (ins.length > 40 || /["'`“”‘’]/.test(ins) || ins.includes('.')) return false;
      const s = ins.trim();
      return !!s && s.split(/\s+/).length <= 4;
    };
    const used = new Set();
    const loneHead = new Set();    // 错配外层让出的闭引号位置：本身没配上，但不能再走落单的整段保护（否则会罩住后面的裸路径）
    const yieldedOpen = new Set(); // 错配外层让出的开引号位置：不再参与后续配对（否则会被更远的闭引号配上、把错配段认回来）
    const wordPairs = new Set();   // 已作为「无路径引号词」保护的位置：不当落单处理，但仍可参与后面的路径对回退
    for (let bi = 1; bi < list.length; bi++) {
      if (used.has(bi)) continue;
      const b = list[bi];
      for (let back = 1; back <= 5 && bi - back >= 0; back++) {
        const ai = bi - back;
        if (used.has(ai) || yieldedOpen.has(ai)) continue;
        const a = list[ai];
        if (b - a < 4) continue;                    // 短于 "a.b" 的区间不可能是附件路径
        const inside = seg.slice(a + 1, b);
        if (!inside.includes('.')) continue;        // 没有扩展名：不可能是附件路径（省掉长区间扫描）
        if (!quoteBalancedInner(inside)) continue;
        const softIn = scanSingles(inside).soft.length > 0;
        const nextPath = bi + 1 < list.length && !used.has(bi + 1) && isPathPair(bi, bi + 1);
        // 区间内有软撇号（成对单引号词 / 所有格）、且紧跟的下一对是真正的路径对：除"闭引号在前一句尾"的真实对
        // （如 `"He said 'hi' then "out/a.docx"`——下一对内容是带引号夹着的路径）以外，本对视为错配外层（旧路径），
        // 让下一对认领（`"broken… and 'Open' … 和 "good/a.docx"`）；下一对不是路径对（`"Click 'Open' then out/…" and then "oops`）本对照认
        if (ch !== "'" && softIn && nextPath) { loneHead.add(bi); yieldedOpen.add(ai); continue; }
        // 无软撇号、无英寸的错配外层让位（`"broken/x.docx 和 "good/a.docx"`、`"broken/x.docx and "out/a.docx`、
        // `"broken/x.docx 以及"good/a.docx`）：区间以空白 / 连接标点 / 开括号收尾，或路径后接连接词收尾
        // （不是「路径 + 一个尾词」的完整引用），且下一对是路径对、或闭引号后紧邻另一条路径 → 本对照不认，
        // 旧路径留在引号里被保护；闭引号本身落到 loneHead（不配时不走落单的整段保护，后面的裸路径照认）
        if (!softIn && !/[0-9]"/.test(inside) && misOuterTail(inside)) {
          const adj = /^["'`“‘([<{（【《「]*([^\s"'`“”‘’（），。！？；：、【】《》「」\[\]{}<>|*,;!?…—～]+)/.exec(seg.slice(b + 1));
          const adjRaw = adj ? cleanCandidate(stripParens(adj[1])) : '';
          if (nextPath || (adjRaw && typeOf(adjRaw) !== null)) { loneHead.add(bi); yieldedOpen.add(ai); continue; }
          if (innerGapYields(seg, b, n, list, bi, used, isPathPair)) { loneHead.add(bi); yieldedOpen.add(ai); continue; }
        }
        // 已配对的内层区间之外还得有路径；只有内层路径的外层配对视为错配
        const inner = innerRanges(a, b);
        const outside = outsideOf(inside, a, inner);
        if (!outside.includes('.') || !pathsFromInner(outside).length) {
          // 平衡但没有路径的引号对（`'Open'`）：整对保护（闭引号不再向后保护吞掉后续裸路径），
          // 但不占 used——外层嵌套句（`"He said "out/…"`）还要靠回退跨过它配对
          if (wordPair(inside) && quoteBalancedInner(inside) && !wordPairs.has(bi)) { wordPairs.add(ai); wordPairs.add(bi); skip.push([a, b + 1]); }
          continue;
        }
        // 外层（里面有已配内层）的区外部分：开头就是路径、后面还有别的字（`"broken/x.docx 和 "good/a.docx" 都已生成"`）→ 错配外层，不认
        if (inner.length && outerLeadsPath(outside)) { loneHead.add(bi); yieldedOpen.add(ai); continue; }
        addPair(a, b); used.add(ai); used.add(bi);
        break;
      }
    }
    // 余下的成对无路径引号词（`'Open'`、`"Save As"`）：标记已用并保护整对，闭引号不再向后保护吞掉后续裸路径。
    // 已入 wordPairs 的位置不再参与——否则会被拿去配后面的错配开引号（`"Open" "broken/x.docx' and "good/a.docx"`）
    for (let t = 0; t < list.length; t++) {
      if (used.has(t) || wordPairs.has(t)) continue;
      for (let u = t + 1; u < list.length; u++) {
        if (used.has(u)) continue;
        const a = list[t], b = list[u];
        const ins = seg.slice(a + 1, b);
        if (!wordPairs.has(u) && wordPair(ins) && quoteBalancedInner(ins)) {
          wordPairs.add(t); wordPairs.add(u); skip.push([a, b + 1]);
        }
        break;
      }
    }
    for (let t = 0; t < list.length; t++) {
      if (used.has(t) || wordPairs.has(t) || loneHead.has(t)) continue;
      const a = list[t];
      let m = a + 1;
      while (m < n && !other(m)) m++;
      if (m < n) skip.push([a, m]);               // 保护到下一个引号之前（内层配对照认）
      else {
        // 落单在句尾 / 行尾的开引号后面写了多个路径（`"broken/x.docx and out/a.docx`、`"broken/x.docx：out/a.docx`）：
        // 引号里先写的那条多半是旧路径，只保护到第一条路径末尾，后面仍留裸路径照认
        // （只写了一条路径的 `"out/a.docx done` 不保护，照认）。紧贴在词后的引号（`file.docx'`）是收尾不是开引号，不在此列
        const toks = barePathTokens(seg.slice(a + 1));
        if (toks.length >= 2 && (a === 0 || !isWord(seg[a - 1]))) skip.push([a, a + 1 + toks[0].e]);
        // 词后紧贴的收尾引号（`file.docx'` 类）后面紧跟整段无空格路径才保护；句首 / 空白后的开引号（`"out/a.docx`）是漏闭引号的文件引用，照认
        else if (isWord(seg[a - 1]) && !/\s/.test(seg.slice(a + 1)) && typeOf(seg.slice(a + 1))) skip.push([a, n]);
      }
    }
  }
  // 弯引号：开闭栈配对
  for (const [op, cl] of [['“', '”'], ['‘', '’']]) {
    const opens = [];
    for (let q = 0; q < n; q++) {
      if (seg[q] === op) opens.push(q);
      else if (seg[q] === cl) {
        if (opens.length) addPair(opens.pop(), q);
        else skip.push([q, -1]);
      }
    }
    for (const q of opens) skip.push([q, -1]);
  }
  pairs.sort((x, y) => (x[1] - x[0]) - (y[1] - y[0]) || x[0] - y[0]);   // 内层（区间短）先处理
  for (const [a, b] of pairs) {
    const inside = seg.slice(a + 1, b);
    // 弯引号外层：区外部分以路径开头、后面还有别的字（`“broken/x.docx 和 “good/a.docx” 都已生成”`）→ 错配外层，不认
    const inner = innerRanges(a, b);
    const mism = inside && inner.length && outerLeadsPath(outsideOf(inside, a, inner));
    if (!inside || (!mism && quoteBalancedInner(inside))) {
      for (const p of inside ? pathsFromInner(inside) : []) {
        const st = lineStart + a + 1 + p.at;
        const en = lineStart + a + 1 + p.e;
        if (overlaps(st, en, protectedRanges)) continue;      // 内层已认领
        add(p.raw, st, en, p.alt);
      }
    }
    protectUnion(protectedRanges, lineStart + a, lineStart + b + 1);
  }
  for (const [a, b] of skip) {
    if (b === -1) {
      let m = a + 1;
      while (m < n && !other(m)) m++;
      if (m < n) protectUnion(protectedRanges, lineStart + a, lineStart + m);
    } else if (b > a + 1) {
      protectUnion(protectedRanges, lineStart + a, lineStart + b);
    }
  }
}

function scanQuoted(text, protectedRanges, add) {
  let lineStart = 0;
  for (const line of text.split('\n')) {
    if (!line) { lineStart += 1; continue; }
    scanQuotedLine(line, lineStart, protectedRanges, add);
    lineStart += line.length + 1;
  }
}

const ANGLE_RE = /<([^<>\n]+)>/g;
/** 带空白的一串像不像一条路径的起点：首词带分隔符、是硬起点（盘符 / UNC）或自带附件后缀。
 *  没有空白的一串（`<D:/x/y.docx>`）直接算。 */
function looksPathStart(s) {
  if (!/\s/.test(s)) return true;
  const first = s.split(/\s+/)[0];
  return /[\\/]/.test(first) || DRIVE_AT.test(first) || UNC_AT.test(first) || typeOf(first) !== null;
}

/** 角括号整段包着的路径（`<out/b doc.docx>`、`<D:/x/y.docx>`）：先整体认一次并保护起来。
 *  裸路径规则按空白切段、又把 `<` `>` 当分隔符，带空格的会被切成「out/b」与「doc.docx」两段，只剩尾段出错卡。
 *  带空格的只认首词像路径起点的，HTML 标签（`<img src=x.png>`）不认。
 *  Markdown 链接里的 `<…>` 目的地已由 scanMarkdownLinks 认下并保护，这里与保护段重叠的跳过。 */
function scanAngleBrackets(text, protectedRanges, add) {
  for (const m of text.matchAll(ANGLE_RE)) {
    const fullStart = m.index;
    const fullEnd = fullStart + m[0].length;
    const inner = m[1];
    const lead = inner.length - inner.trimStart().length;
    const s = inner.trim();
    if (!s || !typeOf(s) || !looksPathStart(s)) continue;
    if (overlaps(fullStart, fullEnd, protectedRanges)) continue;
    if (!protect(protectedRanges, fullStart, fullEnd)) continue;
    const start = fullStart + 1 + lead;
    add(s, start, start + s.length, false);
  }
}

/** Markdown 链接：[文字](href "标题"/'标题')；文件名里成对的括号、转义括号、尖括号包的空格、%XX 编码都认。
 *  每行先预扫一遍括号配对（一行一个栈），再找 `](` 时直接查配对表——线性。 */
function scanMarkdownLinks(text, protectedRanges, add) {
  let lineStart = 0;
  for (const line of text.split('\n')) {
    if (!line) { lineStart += 1; continue; }
    const pair = new Map();
    const stack = [];
    for (let q = 0; q < line.length; q++) {
      const c = line[q];
      if (c === '\\' && q + 1 < line.length) { q++; continue; }
      if (c === '(') stack.push(q);
      else if (c === ')') { const o = stack.pop(); if (o !== undefined) pair.set(o, q); }
    }
    let openLb = -1;
    let k = 0;
    while (k < line.length) {
      const c = line[k];
      if (c === '[') { openLb = k; k++; continue; }
      if (c === ']' && line[k + 1] === '(' && openLb >= 0) {
        const i = k;
        const j = pair.get(i + 1);
        if (j === undefined) { k = i + 1; continue; }
        const lb = openLb;
        openLb = -1;
        const fullStart = lineStart + lb;
        const fullEnd = lineStart + j + 1;
        k = j + 1;
        if (overlaps(fullStart, fullEnd, protectedRanges)) continue;
        let raw = line.slice(i + 2, j).trim();
        const tm = /^(.*?)\s+("[^"]*"|'[^']*'|\([^()]*\))\s*$/.exec(raw);
        if (tm) raw = tm[1].trim();
        if (raw.startsWith('<') && raw.endsWith('>')) raw = raw.slice(1, -1).trim();
        const inner = raw.replace(/\\([()\\])/g, '$1');
        if (!inner) continue;
        const at = line.indexOf(raw, i + 2);
        const start = at >= 0 && at < j ? lineStart + at : fullStart;
        if (!protect(protectedRanges, fullStart, fullEnd)) continue;
        // 交出去的是还原后的目的地（resolvePath 不再还原转义）；位置仍按原文算，覆盖转义写法
        add(inner, start, start + raw.length, false);
        continue;
      }
      k++;
    }
    lineStart += line.length + 1;
  }
}

/** 从一段正文里抽附件引用：[{start, end, kind, path, raw, alt}]，按位置升序。
 *  alt=true 的是有歧义处的备选候选（如紧贴汉字时剥掉前缀的形态）：入卡时排在所有首选之后。 */
export function extractReferences(content, cwd) {
  const text = String(content || '');
  if (!text.trim()) return [];
  const refs = [];
  const protectedRanges = [];
  const add = (raw, start, end, alt) => {
    const path = resolvePath(raw, cwd);
    const def = path ? typeOfPath(path) : null;
    if (!path || !def) return;
    const r = { start, end, kind: def.kind, path, raw: String(raw) };
    if (alt) r.alt = true;
    refs.push(r);
  };

  scanMarkdownLinks(text, protectedRanges, add);

  for (const m of text.matchAll(FILE_URL_RE)) {
    const raw = String(m[0] || '').replace(/(?:[*_]+|[.,;:!?，。！？；：、]+)+$/g, '');
    const start = m.index || 0;
    const end = start + m[0].length;
    if (!raw || overlaps(start, end, protectedRanges)) continue;
    if (!typeOf(raw)) continue;               // 没到头（后面还有空格）的截断段不保护，交给引号规则
    protect(protectedRanges, start, end);
    add(raw, start, start + raw.length, false);
  }

  scanQuoted(text, protectedRanges, add);
  scanAngleBrackets(text, protectedRanges, add);

  for (const m of text.matchAll(BARE_TOKEN_RE)) {
    const full = String(m[0] || '');
    if (!full || full.length > MAX_TOKEN_LEN) continue;
    const stripped = stripParens(full);
    if (!stripped) continue;
    const base = (m.index || 0) + full.indexOf(stripped);
    const hm = DRIVE_AT.exec(stripped);
    const um = UNC_AT.exec(stripped);
    const cands = [];
    if (hm) cands.push({ raw: stripped.slice(hm.index), at: base + hm.index });
    else if (um) cands.push({ raw: stripped.slice(um.index), at: base + um.index });
    else {
      cands.push({ raw: stripped, at: base });
      for (const cut of hanCuts(stripped)) cands.push({ raw: stripped.slice(cut), at: base + cut, alt: true });
      // 紧贴连接词的复合 token（`broken/x.docx和out/a.docx`）：按扩展名切开各段都作候选（段首汉字前缀也剥）
      const segs = splitByExt(stripped);
      if (segs.length >= 2) {
        for (const sp of segs) {
          const segRaw = stripped.slice(sp.at, sp.e);
          cands.push({ raw: segRaw, at: base + sp.at, alt: true });
          for (const cut of hanCuts(segRaw)) cands.push({ raw: segRaw.slice(cut), at: base + sp.at + cut, alt: true });
          const cm = CONNECTIVE_HEAD.exec(segRaw);
          if (cm && cm[0].length < segRaw.length && typeOf(segRaw.slice(cm[0].length))) {
            cands.push({ raw: segRaw.slice(cm[0].length), at: base + sp.at + cm[0].length, alt: true });
          }
        }
      }
    }
    cands.forEach((c, idx) => {
      if (!c.raw || c.raw.length > MAX_BARE_LEN) return;
      if (!typeOf(c.raw)) return;
      const start = c.at;
      const end = start + c.raw.length;
      if (overlaps(start, end, protectedRanges)) return;
      if (/^~[\\/]/.test(c.raw)) return;                    // 裸的 `~/...` 是给用户看的 shell 路径
      add(c.raw, start, end, c.alt === true || idx > 0);
    });
  }

  return refs.sort((a, b) => a.start - b.start || a.end - b.end);
}

/** 这一行是不是「写文件类工具成功终态」：出错的、被用户停（cancelled）、还在跑（running / streaming_input）的都不算，
 *  带了文件路径才算。本回合改过了哪些文件（changedFromRows）与「这个回合有没有改过文件可供出卡」
 *  （model.js 给没有正文的回合定卡片挂点）认的是同一个判据。主投影里代表子代理调用的行（kind 是 subagent）不算；
 *  子代理自己的投影里工具行的 kind 就是 tool_call，窗格里没有正文的子代理回合同样靠它带上卡片挂点。 */
export function wroteRow(row) {
  if (!row || row.kind !== 'tool_call' || !WRITE_TOOLS.has(row.tool) || row.status !== 'success') return false;
  const inp = row.input || {};
  return !!String(inp.file_path || inp.notebook_path || '').trim();
}

/** 本回合被写文件类工具改过的文件（绝对路径，归一化）。只认成功终态的写调用（判据见 wroteRow）。
 *  脚本写的文件不在工具输入里，靠后端 stat 的 mtime 落回合窗来判（见 madeInTurn）。 */
export function changedFromRows(rows, cwd) {
  const out = [];
  for (const row of rows || []) {
    if (!wroteRow(row)) continue;
    const fp = String(row.input.file_path || row.input.notebook_path || '').trim();
    const abs = isAbs(fp) ? normalizePath(fp) : joinUnderCwd(fp, cwd);
    if (abs && !out.some((p) => keyOf(p) === keyOf(abs))) out.push(abs);
  }
  return out;
}

/** 整回合的助手正文（非空文本以空行连接）——卡片候选从这一份里抽。 */
export function turnText(rows) {
  return (rows || [])
    .filter((r) => r && r.kind === 'assistant_text')
    .map((r) => String(r.text || ''))
    .filter((t) => t.trim().length > 0)
    .join('\n\n');
}

/** 路径末尾的文件名。 */
export function leafOf(path) {
  const parts = normalizePath(path).replace(/\/+$/, '').split('/').filter(Boolean);
  return parts[parts.length - 1] || String(path || '');
}

function cardOf(path) {
  const def = typeOfPath(path);
  if (!def) return null;
  const key = keyOf(path);
  return { id: def.kind + ':' + key, kind: def.kind, title: leafOf(path), subtitle: def.sub, path };
}

/** 整回合正文 → 候选组（每组一张卡，最多 MAX_CANDIDATES 组；正文末尾提到的排前面）。
 *  同一条引用的不同读法（紧贴汉字的整段/剥前缀、含空格路径的各段）属同一组（组键是它在正文里的结束位置）：
 *  组内按候选串长度降序（更长的路径形态优先），存在性校验时组内挑第一个在盘上的
 *  （见 visibleKnown / resolveVisibleCards）。查看界面拿到的是 path 为组内首选的那张卡的视图。
 *  `changed`（本回合改过的路径，写类工具行 + 后端记录的变更集）里正文没提到、类型认得出的文件
 *  直接成卡，排在正文引用之后（最近的在前）——用户拍板「本轮会话所有创建/修改过的文件的路径
 *  可以直接记录下来，会话结束后做成附件」：结论不逐个点名也要出卡。
 *  `changed` 只给候选，不在这里做门控：出不出卡由可见阶段按「本回合改过」判（见 turnGate）。 */
export function buildCards({ text, cwd, changed }) {
  const content = String(text || '');
  const refs = content.trim() ? extractReferences(content, cwd) : [];
  const list = [];
  for (const ref of refs) {
    list.push({ ref, path: ref.path, len: String(ref.raw).length });
  }
  const groupPos = new Map();
  const buckets = new Map();
  for (const it of list) {
    const g = it.ref.end;
    let b = buckets.get(g);
    if (!b) { b = []; buckets.set(g, b); }
    b.push(it);
    const pos = groupPos.get(g);
    if (pos === undefined || it.ref.start > pos) groupPos.set(g, it.ref.start);
  }
  const groupOrder = [...groupPos.keys()].sort((x, y) => groupPos.get(y) - groupPos.get(x));
  const cards = [];
  const seen = new Set();
  let gUsed = 0;
  for (const g of groupOrder) {
    if (gUsed >= MAX_CANDIDATES) break;
    let members = buckets.get(g).sort((a, b) => b.len - a.len || b.ref.start - a.ref.start);
    if (members.length > MAX_CANDS) members = members.slice(0, MAX_CANDS - 40).concat(members.slice(-40));
    const cands = [];
    for (const it of members) {
      const key = keyOf(it.path);
      if (seen.has(key)) continue;
      const def = typeOfPath(it.path);
      if (!def) continue;
      seen.add(key);
      cands.push({ id: def.kind + ':' + key, kind: def.kind, title: leafOf(it.path),
                   subtitle: def.sub, path: it.path });
    }
    if (!cands.length) continue;
    gUsed += 1;
    const c0 = cands[0];
    cards.push({ id: c0.id, kind: c0.kind, title: c0.title, subtitle: c0.subtitle, path: c0.path,
                 group: g, candidates: cands });
  }
  // 变更集里正文没提到的：最近的改动排前面；上限与正文共用
  const extra = [];
  for (let i = (changed || []).length - 1; i >= 0; i--) {
    const raw = String(changed[i] || '').trim();
    if (!raw) continue;
    const abs = isAbs(raw) ? normalizePath(raw) : joinUnderCwd(raw, cwd);
    if (!abs) continue;
    if (/^\/\//.test(abs)) continue;            // UNC 网络路径 /api/doc/stat 按安全策略拒绝，不建卡
    const key = keyOf(abs);
    if (seen.has(key)) continue;
    const c = cardOf(abs);
    if (!c) continue;
    seen.add(key);
    extra.push(c);
  }
  for (const c of extra) {
    if (cards.length >= MAX_CANDIDATES) break;
    cards.push(c);
  }
  return cards;
}

// ---- 回合门控：本回合创建 / 修改过的文件才出卡 ----
// 判据三路，任一命中即算「本回合改过」：写类工具行成功终态（changedFromRows）、后端从 CLI 结果
// 里记下的变更集（turn_header.changedFiles）、文件 stat 的 mtime 落在回合时间窗内（脚本改的文件
// 没有工具清单，只能靠文件系统真值判）。文件系统时钟与事件时钟可能有小幅偏差，窗两端各放一点余量
// （容差越小，相邻回合末尾改过的文件越不易被误算成下一回合改过；取 1 秒）。
// 正文引用的旧文件（本回合没改过）同样过这一道门：用户拍板「当前回合的会话创建/修改过的才算」。

export const TURN_SLACK_MS = 1000;

/** 时间窗的规范键：缓存里的 mtime 结论只在同一个时间窗内复用（换了回合要重问 stat）。 */
export function winKeyOf(win) {
  if (!win) return null;
  if (typeof win === 'string') return win;
  return Number(win.from) + ':' + Number(win.to);
}

/** 把回合的判据收成查询结构；不传 turn 时返回 null（纯函数取可见卡照旧只看存在性）。
 *  没有终态时间窗（from / to 缺一个）或没有变更集时对应那一路不生效。 */
export function turnGate(turn) {
  if (turn === undefined || turn === null) return null;
  const keys = new Set();
  for (const p of (turn.changed || [])) {
    if (p) keys.add(keyOf(p));
  }
  const win = turn.win || {};
  const from = Number(win.from) > 0 ? Number(win.from) : 0;
  const to = Number(win.to) > 0 ? Number(win.to) : 0;
  return { keys, win: (from && to && to >= from) ? { from, to } : null };
}

function madeInTurn(path, gate, rec) {
  if (!gate) return true;                       // 不给门控信息时保持旧行为（纯函数取可见卡）
  if (gate.keys.has(keyOf(path))) return true;
  const w = gate.win;
  if (!w || !rec || typeof rec.mtime !== 'number' || !isFinite(rec.mtime)) return false;
  return rec.mtime >= w.from - TURN_SLACK_MS && rec.mtime <= w.to + TURN_SLACK_MS;
}

// ---- 存在性缓存：卡片的文件是不是真的在盘上 ----
// 校验结果按归一化路径缓存一小会儿（同一回合反复渲染不重复打接口）；没查过的返回 null。
// 只记明确的结论（在 / 不在）：查询失败不记，下一次照常再问。mtime 毫秒一起记：窗门控要用它。
// 条目另记查询时用的时间窗 winKey：带门控的查询只在同一时间窗内复用（同一文件在别的回合被改过，
// 旧 mtime 结论会让本回合漏卡或误卡），换了时间窗视作没查过、重新 stat。

const EXISTS_TTL = 60000;
const EXISTS_MAX = 20480;
const existsMemo = new Map();

/** 记一条明确的存在性结论（ok 必须是布尔；mtimeMs 可选，毫秒；win 可选，写入时用的时间窗
 *  {from,to} 或它的规范键，不带门控写入为 null）。「没问到」不调这里——当成「不在」记下去，
 *  一次瞬时失败就会让这一回合的卡片 60 秒内不出、滚走再滚回也不出。 */
export function rememberExists(path, ok, now, mtimeMs, win) {
  const key = keyOf(path);
  existsMemo.delete(key);          // 重新插到末尾：超上限时先丢最久没写过的
  const mt = typeof mtimeMs === 'number' && isFinite(mtimeMs) ? mtimeMs : null;
  existsMemo.set(key, { ok: !!ok, at: typeof now === 'number' ? now : Date.now(),
                        mtime: ok ? mt : null, winKey: winKeyOf(win) });
  while (existsMemo.size > EXISTS_MAX) existsMemo.delete(existsMemo.keys().next().value);
}

function recIn(map, key, now, gate) {
  const e = map.get(key);
  if (!e) return null;
  if (now !== undefined && e.at !== undefined && now - e.at > EXISTS_TTL) return null;
  // 带门控的查询换了时间窗：旧 mtime 结论不跨回合复用
  if (gate && gate.win && e.winKey !== winKeyOf(gate.win)) return null;
  return e;
}

/** 缓存里的结论（60 秒内有效）：true / false，没查过或已过期返回 null。 */
export function knownExists(path, now) {
  const at = typeof now === 'number' ? now : Date.now();
  const e = existsMemo.get(keyOf(path));
  if (!e) return null;
  if (at - e.at > EXISTS_TTL) return null;
  return e.ok;
}

function recAny(path, gate) {
  const e = existsMemo.get(keyOf(path));
  if (!e) return null;
  if (gate && gate.win && e.winKey !== winKeyOf(gate.win)) return null;
  return e;
}

/** 按给定的判定（路径 → {ok, mtime} | null）挑出可见卡片：每组一张（组内按顺序第一个在盘上且本回合
 *  改过的候选），最多 MAX_VISIBLE 张。 */
function pickVisible(cards, recOf, gate) {
  const out = [];
  for (const c of cards || []) {
    if (!c.candidates) {
      const rec = recOf(c.path, gate);
      if (!rec || rec.ok !== true || !madeInTurn(c.path, gate, rec)) continue;
      out.push(c);
    } else {
      let hit = null;
      for (const x of c.candidates) {
        const rec = recOf(x.path, gate);
        if (rec && rec.ok === true && madeInTurn(x.path, gate, rec)) { hit = x; break; }
      }
      if (!hit) continue;
      out.push(Object.assign({ group: c.group }, hit));
    }
    if (out.length >= MAX_VISIBLE) break;
  }
  return out;
}

/** 每一组都有结论（有一个候选在盘上且本回合改过，或全部候选都定了但都不出）时给出可见卡片；
 *  还有悬着的组返回 null（等查完再一并画，免得先闪一批再被替换）。 */
function settledBy(cards, recOf, gate) {
  const list = cards || [];
  if (!list.length) return [];
  for (const c of list) {
    const ps = c.candidates ? c.candidates.map((x) => x.path) : [c.path];
    for (const p of ps) {
      const rec = recOf(p, gate);
      if (rec === null) return null;                 // 还没查过：不能跳过它直接用靠后的结论
      if (rec.ok === true && madeInTurn(p, gate, rec)) break;   // 这一组定了
    }
  }
  return pickVisible(list, recOf, gate);
}

/** 组内有结论时挑出可见卡片；结论取 60 秒内的缓存。
 *  产品代码不调它——组件初值走 settledKnown（没查完不画半份），可见卡走 resolveVisibleCards；
 *  导出它是为了能按一份写定的缓存直接取可见卡（测试里把存在性逐条记进去再取）。 */
export function visibleKnown(cards, now, turn) {
  const at = typeof now === 'number' ? now : Date.now();
  return pickVisible(cards, (p, g) => recIn(existsMemo, keyOf(p), at, g), turnGate(turn));
}

export function settledKnown(cards, now, turn) {
  const at = typeof now === 'number' ? now : Date.now();
  return settledBy(cards, (p, g) => recIn(existsMemo, keyOf(p), at, g), turnGate(turn));
}

/** 同 settledKnown，但不看结论新不新：缓存里每一组都查过就给出那一份（可能已经过了 60 秒）。
 *  给组件当初值用——回合被虚拟列表卸载再挂载时缓存多半已过期，先画上一次的结论，
 *  重挂载后的重查回来再换成新的；不这么做首帧是空的，查完再回填会把滚动位置顶一下。 */
export function settledCached(cards, turn) {
  return settledBy(cards, recAny, turnGate(turn));
}

/** 把悬着的组查一遍：每轮只问各组第一个没结论的候选（并行的），组里有一条在盘上且本回合改过就停——
 *  常见情形（每组首选就在盘上）每组只问一次；全不在时才逐轮问完所有候选。再给出可见卡片。
 *  check(path) → 是否存在的 Promise，结果是布尔，或 {ok, mtime}（mtime 毫秒，可缺）才算问到；
 *  抛错或回了别的算没问到——那一条这一次按「不在」出卡，但不记进缓存（下一次还会再问）。 */
export async function resolveVisibleCards(cards, check, now, turn) {
  const at = typeof now === 'number' ? now : Date.now();
  const gate = turnGate(turn);
  const wkey = winKeyOf(gate && gate.win);
  const local = new Map();                   // 本轮结论另存一份：全局缓存超过上限会淘汰旧条，本轮的不能丢
  const get = (p) => {
    const k = keyOf(p);
    return local.has(k) ? local.get(k) : recIn(existsMemo, k, at, gate);
  };
  const asked = new Set();
  for (;;) {
    const need = [];
    for (const c of cards || []) {
      const ps = c.candidates ? c.candidates.map((x) => x.path) : [c.path];
      let unknown = null;
      for (const p of ps) {
        const rec = get(p);
        if (rec === null) { unknown = p; break; }
        if (rec.ok === true && madeInTurn(p, gate, rec)) break;
      }
      if (unknown === null) continue;
      const key = keyOf(unknown);
      if (asked.has(key)) continue;
      asked.add(key);
      need.push(unknown);
    }
    if (!need.length) break;
    const got = await Promise.all(need.map((p) => Promise.resolve()
      .then(() => check(p)).then(normAnswer, () => null)));
    const stamp = typeof now === 'number' ? now : Date.now();
    got.forEach((rec, i) => {
      local.set(keyOf(need[i]), rec);          // null：没问到。本轮当作不在，但不进缓存
      if (rec !== null) rememberExists(need[i], rec.ok, stamp, rec.mtime, wkey);
    });
  }
  return pickVisible(cards, get, gate);
}

/** check 的回包：布尔或 {ok, mtime}；其它一律 null（没问到）。 */
function normAnswer(ans) {
  if (typeof ans === 'boolean') return { ok: ans, mtime: null };
  if (!ans || typeof ans !== 'object' || typeof ans.ok !== 'boolean') return null;
  const m = Number(ans.mtime);
  return { ok: ans.ok, mtime: ans.ok && isFinite(m) && m > 0 ? m : null };
}
