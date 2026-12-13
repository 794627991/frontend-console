// 会话流里改动类工具（写文件、编辑、多处编辑）的详情体：两段旧新文本 → 带行号的行级 diff。纯函数，不碰 DOM。
//
// 比法照 ZCode 的 diff 预览（toolDiffPreview）：先裁掉公共的前后缀，只对中间逐行比对；中间太大（格子数超过
// 上限）就拿「两侧都只出现一次的行」当锚点切成小段，各段再比。整段求最长公共子序列的话，长文件只改几行
// 也要几千万次比较，页面会卡住。画出来的行数另有上限：整份写出的大文件只画开头一段，其余折叠成一行提示。
//
// 行号：给了基准（这一处编辑在文件里的起始行）就从它起数——没变的行与新增的行是改完之后的行号，删掉的行是
// 改动之前的行号（同 Git 的合并视图）；整份写出没有基准，从 1 数（就是新文件的行号）；后端没定位到的不编
// 行号——按片段自己的序号编出来的 1、2、3 不是文件里的行。
// 用户为行号不准下过令（用户拍板「完全参考 ZCode，反反复复修不好」）：有基准的行号必须是文件里的真实行号，
// 折叠掉的和没画出来的行也要照推，不许让后面的行号错位。
import { esc } from '../../core/util.js';

export const DIFF_LIMITS = Object.freeze({
  ctx: 3,             // 改动段前后各留几行没变的
  cells: 1 << 20,     // 逐行比对的格子数上限（旧行数 × 新行数），超过了先找锚点切段
  rows: 600,          // 一处编辑最多画这么多行，其余折叠成一行
  line: 2000,         // 一行最多画这么多字符（压缩过的文件一行几万字符）
});

const NONE = '(无文本差异)';

// 按行切开，行尾的回车不算内容：一侧带回车一侧不带时（Windows 下读出的文件与模型给的文本），不去掉的话
// 每一行都成了改动。空串是没有行，不是一个空行
function toLines(s) {
  const t = String(s == null ? '' : s);
  if (t === '') return [];
  return t.split('\n').map((l) => (l.endsWith('\r') ? l.slice(0, -1) : l));
}

// 两段行 → 操作序列（[操作, 文本]，操作是 '=' 没变、'+' 增、'-' 删）
function seqOps(a, b, cfg) {
  if (!a.length || !b.length) {
    const out = [];
    for (const t of a) out.push(['-', t]);
    for (const t of b) out.push(['+', t]);
    return out;
  }
  let p = 0;
  const common = Math.min(a.length, b.length);
  while (p < common && a[p] === b[p]) p++;
  let s = 0;
  while (s < common - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s++;
  const midA = a.slice(p, a.length - s);
  const midB = b.slice(p, b.length - s);
  const out = [];
  for (let i = 0; i < p; i++) out.push(['=', a[i]]);
  appendMiddle(out, midA, midB, cfg);
  for (let i = a.length - s; i < a.length; i++) out.push(['=', a[i]]);
  return out;
}

// 中间段：空了直接增删，小段求最长公共子序列，大段先找锚点切段、各段再照这个来。切出来的小段里，原先
// 出现多次的行可能只剩一次，于是又成了锚点——所以每一段都重新找，不是只找一遍
function appendMiddle(out, a, b, cfg) {
  if (!a.length || !b.length || a.length * b.length <= cfg.cells) {
    appendLcs(out, a, b);
    return;
  }
  const anchors = lineAnchors(a, b);
  if (!anchors.length) {
    for (const t of a) out.push(['-', t]);
    for (const t of b) out.push(['+', t]);
    return;
  }
  let pi = 0;
  let pj = 0;
  for (const [i, j] of anchors) {
    appendMiddle(out, a.slice(pi, i), b.slice(pj, j), cfg);
    out.push(['=', a[i]]);
    pi = i + 1;
    pj = j + 1;
  }
  appendMiddle(out, a.slice(pi), b.slice(pj), cfg);
}

// 最长公共子序列：自下而上填表再回溯
function appendLcs(out, a, b) {
  const n = a.length;
  const m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    const row = dp[i];
    const below = dp[i + 1];
    for (let j = m - 1; j >= 0; j--) {
      row[j] = a[i] === b[j] ? below[j + 1] + 1 : Math.max(below[j], row[j + 1]);
    }
  }
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) { out.push(['=', a[i]]); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(['-', a[i]]); i++; }
    else { out.push(['+', b[j]]); j++; }
  }
  while (i < n) out.push(['-', a[i++]]);
  while (j < m) out.push(['+', b[j++]]);
}

// 锚点：两侧都只出现一次的行，取其中前后次序一致的最长一串（按旧序号排好后求新序号的最长递增子序列）
function lineAnchors(a, b) {
  const at = new Map();
  a.forEach((l, i) => at.set(l, at.has(l) ? -1 : i));
  const seen = new Map();
  const pairs = [];
  b.forEach((l, j) => {
    const i = at.get(l);
    if (i === undefined || i < 0) return;
    if (seen.has(l)) { seen.set(l, -1); return; }
    seen.set(l, j);
    pairs.push([i, j]);
  });
  const uniq = pairs.filter(([i]) => seen.get(a[i]) >= 0).sort((x, y) => x[0] - y[0] || x[1] - y[1]);
  const tails = [];
  const chain = [];
  const last = [];
  for (let k = 0; k < uniq.length; k++) {
    const j = uniq[k][1];
    let lo = 0;
    let hi = tails.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (tails[mid] < j) lo = mid + 1; else hi = mid;
    }
    tails[lo] = j;
    chain[lo] = k;
    last[k] = lo > 0 ? chain[lo - 1] : -1;
  }
  const out = [];
  for (let k = chain.length ? chain[chain.length - 1] : -1; k >= 0; k = last[k]) out.push(uniq[k]);
  return out.reverse();
}

/** 两段文本 → 要画的行。文本行是 { op, text, ln }，折叠掉的没变区间是 { gap: 行数 }，没画出来的尾部是
 *  { rest: 行数 }。没有差异给空数组。给了起始行（ln0 是数字，0 算第 1 行）就从它起编行号；没给（null）不编
 *  ——编辑没定位到在文件的哪一行时，按片段自己的序号编出来的 1、2、3 不是文件里的行，不如不写。 */
export function diffRows(oldS, newS, ln0, limits) {
  const cfg = Object.assign({}, DIFF_LIMITS, limits);
  const ops = seqOps(toLines(oldS), toLines(newS), cfg);
  if (!ops.some((o) => o[0] !== '=')) return [];
  return lay(ops, typeof ln0 === 'number' && ln0 > 0 ? ln0 - 1 : 0, cfg, typeof ln0 === 'number');
}

// 按字符截：上限落在一个字符（占两个码元的表情之类）中间就少画这一个，不留半个
function clipLine(t, max) {
  const chars = Array.from(t.slice(0, max));
  const last = chars[chars.length - 1];
  if (last && last.length === 1 && last >= '\uD800' && last <= '\uDBFF') chars.pop();
  return chars.join('');
}

// 操作序列 → 行：改动段前后只留几行没变的，更长的区间折叠成一行；行号一路照推（折叠的也推），画满上限之后
// 只推不画，末尾给一行「还有多少行」。numbered 为假时照推不写（行上是 null）
function lay(ops, off, cfg, numbered) {
  const CTX = cfg.ctx;
  const MAX = cfg.rows;
  const out = [];
  let lnOld = off;
  let lnNew = off;
  let shown = 0;
  let rest = 0;
  let changed = false;
  const text = (op, t) => {
    if (op === '=') { lnNew++; lnOld++; } else if (op === '+') lnNew++; else lnOld++;
    if (shown >= MAX) { rest++; return; }
    shown++;
    const cut = t.length > cfg.line;
    out.push({ op, ln: numbered ? (op === '-' ? lnOld : lnNew) : null, text: cut ? clipLine(t, cfg.line) : t, cut });
  };
  const fold = (n) => {
    lnOld += n;
    lnNew += n;
    if (shown >= MAX) { rest += n; return; }
    shown++;
    out.push({ gap: n });
  };
  let k = 0;
  while (k < ops.length) {
    if (ops[k][0] !== '=') {
      text(ops[k][0], ops[k][1]);
      k++;
      changed = true;
      continue;
    }
    let e = k;
    while (e < ops.length && ops[e][0] === '=') e++;
    const len = e - k;
    // 开头（前面没有改动）的没变区间只留尾部几行；结尾的只留头部几行；夹在两段改动之间的两头都留
    let head = changed ? CTX : 0;
    let tail = e < ops.length ? CTX : 0;
    // 要折的不到两行就别折：提示行自己占一行，还得搭上一行没变的
    if (len - head - tail < 2) { head = len; tail = 0; }
    let x = k;
    for (; x < k + head; x++) text('=', ops[x][1]);
    if (len - head - tail > 0) fold(len - head - tail);
    for (let y = e - tail; y < e; y++) text('=', ops[y][1]);
    k = e;
  }
  if (rest) out.push({ rest });
  return out;
}

/** 行 → HTML。结构沿用 diff 自己的类名（d-add / d-del / d-ctx，行里是行号与文本两格），颜色归那套样式管。 */
export function rowsHtml(rows) {
  if (!rows.length) return '<div class="d-info">' + NONE + '</div>';
  let h = '';
  for (const r of rows) {
    if (r.gap) h += '<div class="d-info">… ' + r.gap + ' 行不变 …</div>';
    else if (r.rest) h += '<div class="d-info">… 还有 ' + r.rest + ' 行未显示 …</div>';
    else {
      const cls = r.op === '=' ? 'd-ctx' : r.op === '+' ? 'd-add' : 'd-del';
      h += '<div class="' + cls + '"><span class="d-ln">' + (r.ln || '') + '</span><span class="d-tx">'
        + (r.op === '=' ? '' : r.op + ' ') + esc(r.text) + (r.cut ? '…' : '') + '</span></div>';
    }
  }
  return h;
}

/** 一个改动类工具的各处编辑：每处给旧文本、新文本和它在文件里的起始行（没定位到是 null，画的时候不编
 * 行号）。行号由后端注入，是数组——每处编辑一个起始行；整份写出没有行号，从第 1 行起编。 */
export function diffParts(row) {
  const inp = row.input || {};
  const str = (v) => (v == null ? '' : String(v));
  if (row.tool === 'Write') return [{ old: '', neu: str(inp.content), ln: 0 }];
  const dln = row.dln;
  const one = (n) => (typeof n === 'number' && n > 0 ? n : null);       // 0 不是文件里的行
  const at = (i) => (typeof dln === 'number' ? one(dln) : one(Array.isArray(dln) ? dln[i] : NaN));
  if (row.tool === 'MultiEdit') {
    return (Array.isArray(inp.edits) ? inp.edits : []).map((e, i) => ({
      old: str(e && e.old_string), neu: str(e && e.new_string), ln: at(i) }));
  }
  return [{ old: str(inp.old_string), neu: str(inp.new_string), ln: at(0) }];
}

// 输入在投影里被截过的字段怎么说：旧文本、新文本、写入的内容；多处编辑带「第几处」
const CUT_NAMES = { old_string: '旧文本', new_string: '新文本', content: '写入的内容' };

export function cutNote(trunc) {
  const keys = Object.keys(trunc || {});
  if (!keys.length) return '';
  const said = keys.map((k) => {
    const m = /^edits\[(\d+)\]\.(\w+)$/.exec(k);
    return (m ? '第 ' + (Number(m[1]) + 1) + ' 处的' : '') + (CUT_NAMES[m ? m[2] : k] || k)
      + '（原文 ' + trunc[k] + ' 行）';
  });
  return '输入过长，这里只留了开头一段：' + said.join('、');
}

/** 改动类工具详情体的内容：被截过的先说明一声；多处编辑时每处前面有一行「第几处、从第几行起」。 */
export function diffHtmlFor(row) {
  const parts = diffParts(row);
  const note = cutNote(row.trunc);
  let h = note ? '<div class="d-cut">' + esc(note) + '</div>' : '';
  parts.forEach((p, i) => {
    if (i) h += '<div class="d-sep"></div>';
    if (parts.length > 1) {
      h += '<div class="d-head">第 ' + (i + 1) + ' 处' + (p.ln > 0 ? ' · 从第 ' + p.ln + ' 行起' : '') + '</div>';
    }
    h += rowsHtml(diffRows(p.old, p.neu, p.ln));
  });
  return h;
}
