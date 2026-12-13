// harness subblk.js：工具行的头与各类详情体的 HTML 工厂，右侧子代理窗格的时间线在用。

  // ==================== 共用工具行工厂 ====================

import { ICO, ICO16 } from '../core/icons.js';
import { esc } from '../core/util.js';
import { _hToolIco, _hToolLabel } from './base.js';
import { renderMd } from './ask-md.js';
import { diffHtml } from './diffview.js';
  function _subToolHeadHtml(name, summary, slotsHtml, opts) {
    // opts.sec（Grep/Glob 的 in path 等次级信息）并入 title 悬浮——头行保持
    // 单行摘要不被挤爆；opts.copy（Bash/PowerShell）产出复制钮：head 本体是
    // <button>，嵌套 button 非法，用 span+role 复用既有 .h-tool-copy 样式与委托
    const o = opts || {};
    const title = summary && o.sec ? summary + ' · ' + o.sec : (summary || o.sec || '');
    return `<button class="h-tool-head"><span class="h-chev">▸</span>` +
      `<span class="h-tool-name">${_hToolIco(name)} ${esc(_hToolLabel(name))}</span>` +
      (summary ? `<span class="h-tool-arg" title="${esc(title)}">${esc(summary)}</span>` : '') +
      (o.copy ? `<span class="h-tool-copy" role="button" title="复制命令">复制</span>` : '') +
      (slotsHtml != null ? `<span class="h-tslots">${slotsHtml}</span>` : '') +
      `</button>`;
  }
  function todoHtml(todos) {
    const _TODO_ST = { completed: ICO.check, in_progress: ICO.refresh, pending: ICO.square };
    return (todos || []).map(t =>
      `<div class="t-item"><span>${_TODO_ST[t.status] || ICO.square}</span><span>${esc(t.activeForm || t.content || t.subject || '')}</span></div>`).join('');
  }
  function _toolInputBodyHtml(cfg, v) {
    // v.dln（转写权威行号）到位时 diff 行号从真实行起数
    if (cfg.kind === 'diff') return `<div class="h-diff">${diffHtml(v && v.old, v && v.neu,
      (v && typeof v.dln === 'number') ? v.dln : undefined)}</div>`;
    if (cfg.kind === 'todo') return todoHtml(v && v.todos || v);
    if (cfg.kind === 'question') return (v || []).map(_hgQ =>
      `<div class="t-item"><span>${ICO16.help}</span><span><b>${esc(_hgQ.header || '')}</b> ${esc(_hgQ.question || '')}${(_hgQ.options || []).map(o => `<span class="q-opt">${esc(typeof o === 'string' ? o : o.label)}</span>`).join('')}</span></div>`).join('');
    // 命令是代码不是 markdown（用户实锤「bash 复制的内容 __init__ 变 init」）：
    // md 渲染把 __x__ 解析成粗体（textContent 丢下划线）、# 变标题、* 变斜体，
    // 展示与复制（取 DOM 文本）双坏。bash 族走纯文本 pre
    if (cfg.kind === 'bash')
      return `<pre class="h-tool-body h-tool-cmd">${esc(String(v || ''))}</pre>`;
    return `<div class="h-tool-body">${renderMd(String(v))}</div>`;
  }

export { _subToolHeadHtml, _toolInputBodyHtml };
