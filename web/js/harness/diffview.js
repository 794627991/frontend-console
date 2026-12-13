// 改动的行级 diff：两段旧新文本 → 带行号的 diff 片段（HTML）。纯函数，不碰 DOM。
// 消息流里的改动类工具行（Edit / MultiEdit / Write）展开体用它；只算差异，怎么定皮由调用方的样式表管。
import { esc } from '../core/util.js';

export function diffHtml(oldS, newS, ln0) {
  // 真 LCS 行 diff：未变行作为上下文暗显，折叠展示改动段全貌；改动段外
  // 超 3 行的未变区间折叠成「… N 行不变」（交集着色会把未变行整段吞掉）
  const ol = String(oldS || '').split('\n'), nl = String(newS || '').split('\n');
  const n = ol.length, m = nl.length;
  // 权威行号：ln0=转写行携带的真实起始行——计数器
  // 初值=ln0-1（Edit 原位替换新旧同偏移）；缺省 0=相对行号（live 回填
  // 前的过渡态）。计数器与列模板必须前置声明（fallback 分支也要用——
  // 挪用后置声明会 TDZ ReferenceError，被渲染 catch 吞掉=Edit 卡空体）
  const _off = (typeof ln0 === 'number' && ln0 > 0) ? (ln0 - 1) : 0;
  // 折叠未变区间也必须推进计数器，否则折叠段之后的行号整体偏小「折叠行数」
  let lnOld = _off;
  let lnNew = _off;
  const ln = num => `<span class="d-ln">${num || ''}</span>`;
  // LCS 动态规划（O(n*m) 内存；Edit 的 old/new 一般几十行，可承受，
  // 超大输入（>4000 行）退回旧交集法防卡顿）
  if (n * m > 4000 * 4000) {
    let h = '';
    nl.forEach(l => {
      if (!ol.includes(l)) { lnNew++; h += `<div class="d-add">${ln(lnNew)}<span class="d-tx">+ ${esc(l)}</span></div>`; }
      else lnNew++;
    });
    ol.forEach(l => {
      if (!nl.includes(l)) { lnOld++; h += `<div class="d-del">${ln(lnOld)}<span class="d-tx">- ${esc(l)}</span></div>`; }
      else lnOld++;
    });
    return h || '<div class="d-info">(无文本差异)</div>';
  }
  const dp = Array.from({length: n + 1}, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i][j] = ol[i] === nl[j] ? dp[i+1][j+1] + 1 : Math.max(dp[i+1][j], dp[i][j+1]);
  // 回溯产出 op 序列：'=' 上下文 / '+' 增 / '-' 删
  const ops = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (ol[i] === nl[j]) { ops.push(['=', ol[i]]); i++; j++; }
    else if (dp[i+1][j] >= dp[i][j+1]) { ops.push(['-', ol[i]]); i++; }
    else { ops.push(['+', nl[j]]); j++; }
  }
  while (i < n) { ops.push(['-', ol[i++]]); }
  while (j < m) { ops.push(['+', nl[j++]]); }
  // 改动段外的长未变区间折叠（≤3 行直显，>3 行收成一行摘要）
  // 行号列：+/= 显示新文件行号，- 显示旧文件行号（GitHub unified 惯例）；
  // 折叠段不 emit 行但计数器照推；ln0 到位时行号族直接从文件真实行起数
  //（Edit 原位替换旧新同位，两侧同偏移）；缺席保持相对。
  let h = '';
  const CTX = 3;
  let k = 0;
  const mark = (op, line) => {
    if (op === '=') { lnOld++; lnNew++;
      h += `<div class="d-ctx">${ln(lnNew)}<span class="d-tx">${esc(line)}</span></div>`;
    } else if (op === '+') { lnNew++;
      h += `<div class="d-add">${ln(lnNew)}<span class="d-tx">+ ${esc(line)}</span></div>`;
    } else { lnOld++;
      h += `<div class="d-del">${ln(lnOld)}<span class="d-tx">- ${esc(line)}</span></div>`;
    }
  };
  while (k < ops.length) {
    // 当前位置往前/后各留 CTX 行上下文；中间的长等值段折叠
    if (ops[k][0] === '=') {
      // 量出这段等值长度
      let e = k;
      while (e < ops.length && ops[e][0] === '=') e++;
      const len = e - k;
      const prevIsChange = k > 0;                      // 前面是改动段 → 头部留 CTX
      const nextIsChange = e < ops.length;             // 后面是改动段 → 尾部留 CTX
      if (prevIsChange && nextIsChange && len > CTX * 2) {
        for (let x = k; x < k + CTX; x++) mark('=', ops[x][1]);
        h += `<div class="d-info">… ${len - CTX * 2} 行不变 …</div>`;
        lnOld += len - CTX * 2; lnNew += len - CTX * 2;   // 折叠段计数器照推
        for (let x = e - CTX; x < e; x++) mark('=', ops[x][1]);
      } else if (prevIsChange && !nextIsChange && len > CTX) {
        for (let x = k; x < k + CTX; x++) mark('=', ops[x][1]);
        h += `<div class="d-info">… ${len - CTX} 行不变 …</div>`;
        lnOld += len - CTX; lnNew += len - CTX;
      } else if (!prevIsChange && nextIsChange && len > CTX) {
        h += `<div class="d-info">… ${len - CTX} 行不变 …</div>`;
        lnOld += len - CTX; lnNew += len - CTX;
        for (let x = e - CTX; x < e; x++) mark('=', ops[x][1]);
      } else {
        for (let x = k; x < e; x++) mark('=', ops[x][1]);
      }
      k = e;
    } else { mark(ops[k][0], ops[k][1]); k++; }
  }
  return h || '<div class="d-info">(无文本差异)</div>';
}
