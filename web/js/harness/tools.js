// harness tools.js：右侧子代理窗格的时间线还在用的几样——查阅类的判定与分组、汇总文字、行号定位的存档、
// 结论与短题是不是同一句的判别、子代理实况的写入口。主会话流的工具行由 React 层画（flow/work.jsx）。
import { agentLiveTo } from './agentslot.js';
  // 只读命令：解释器执行（python -c / node -e 等）不在内，PowerShell 的读 cmdlet 在内；复合命令里的 git 只读
  //（`cd x && git status`——行首锚不到）
  const _HG_EXP_READ_RE =
    /\b(rg|grep|find|ls|cat|head|tail|wc|stat|pwd|which|readlink|tree|sed\s+-n|dir|type|select-string|get-content|get-childitem|get-location|get-item|gc|gci|sls)\b|(^|[;&]\s*)git\s+(status|log|show|diff)\b/i;
  // 写能力全集——`find -delete`、输出重定向（>/>>/2>/&>）、`sed -i`、PS 写 cmdlet
  const _HG_EXP_WRITE_RE =
    /\b(sed\s+-i|tee|mv|cp|rm|mkdir|touch|chmod|del|erase|out-file|move-item|copy-item|remove-item|set-content|add-content|clear-content|new-item|rename-item)\b|(^|[;&]\s*)git\s+(add|commit|rm|mv|checkout|switch|restore|reset|clean|revert|cherry-pick|merge|rebase)\b|\s-delete\b|(^|\s|;|&|\|)\s*(?:&?>|2?>|>{1,2})\s*\S|\b(python|py|node|perl|ruby|awk)\s+(-c|-e)\b/i;
  // MCP 只读探索白名单——只收无副作用的检索类（codegraph_explore）；浏览器等其余 MCP 一律不聚组
  const _HG_EXP_MCP_RE = /(^|_)codegraph_explore$/;
  function _hgIsExplore(name, input) {
    const n = name || '';
    if (['Read', 'Glob', 'Grep', 'WebSearch', 'WebFetch', 'TodoRead', 'LS'].includes(n)) return true;
    if (_HG_EXP_MCP_RE.test(n)) return true;
    if (n !== 'Bash' && n !== 'PowerShell') return false;
    const cmd = String((input || {}).command || (input || {}).cmd || '');
    if (!cmd.trim()) return false;
    if (_HG_EXP_WRITE_RE.test(cmd)) return false;
    return _HG_EXP_READ_RE.test(cmd);
  }
  function _hgExpBucket(name, input) {
    const n = name || '';
    if (n === 'Grep' || n === 'WebSearch' || _HG_EXP_MCP_RE.test(n)) return 'search';
    if (n === 'Glob' || n === 'LS') return 'list';
    if (n === 'Read' || n === 'WebFetch' || n === 'TodoRead') return 'file';
    const cmd = String((input || {}).command || (input || {}).cmd || '').toLowerCase();
    if (/(^|\s)(rg|grep|ripgrep|git\s+grep)(\s|$)/.test(cmd)) return 'search';
    if (/(^|\s)(ls|find|tree|dir)(\s|$)/.test(cmd)) return 'list';
    return 'file';
  }
  function _hgExpKey(name, input) {
    const n = name || '';
    const i = input || {};
    if (n === 'Read') return 'R:' + String(i.file_path || '');
    if (n === 'Grep') return 'G:' + String(i.pattern || '');
    if (n === 'Glob') return 'O:' + String(i.pattern || '');
    if (n === 'WebSearch') return 'S:' + String(i.query || '');
    if (n === 'WebFetch') return 'F:' + String(i.url || '');
    if (_HG_EXP_MCP_RE.test(n)) return 'E:' + String(i.query || i.prompt || '');
    if (n === 'Bash' || n === 'PowerShell') return 'C:' + String(i.command || i.cmd || '');
    return '';
  }
  function _hgExpLiveTxt(name, input) {
    const n = name || '';
    if (n === 'Read') {
      const f = String((input || {}).file_path || '').split(/[\\/]/).pop();
      return f ? '读取 ' + f : '读取文件';
    }
    if (n === 'Grep') return '搜索 ' + String((input || {}).pattern || '').slice(0, 30);
    if (n === 'Glob') return '匹配 ' + String((input || {}).pattern || '').slice(0, 30);
    if (n === 'WebSearch') return '网搜 ' + String((input || {}).query || '').slice(0, 30);
    if (n === 'WebFetch') return '抓取 ' + String((input || {}).url || '').slice(0, 30);
    if (_HG_EXP_MCP_RE.test(n))
      return '探索 ' + String((input || {}).query || (input || {}).prompt || '').slice(0, 30);
    if (n === 'Bash' || n === 'PowerShell')
      return String((input || {}).command || '').trim().slice(0, 40);
    return '';
  }
  function _hgExpSumTxt(sum) {
    const parts = [];
    if (sum.search) parts.push(sum.search + ' 搜索');
    if (sum.list) parts.push(sum.list + ' 列表');
    if (sum.file) parts.push(sum.file + ' 文件');
    return '· ' + (parts.join(' · ') || '0 项');
  }
  // 编辑的行号定位存档：>4000² 的 diff 走另一套画法（行号按原串位置编号），回填与它不同构——不存档不回填。
  // MultiEdit 没有 old_string 字段，要用各处编辑的 old 拼起来数行
  function _hgDiffLineMemo(row, name, input) {
    if (!row || !input) return;
    if (name !== 'Edit' && name !== 'MultiEdit') return;
    const _news = name === 'MultiEdit'
      ? (Array.isArray(input.edits) ? input.edits : []).map(e => e && e.new_string || '')
      : [input.new_string || ''];
    const _ol = (name === 'MultiEdit'
      ? (Array.isArray(input.edits) ? input.edits : []).map(e => e && e.old_string || '').join('\n')
      : String(input.old_string || '')).split('\n').length;
    const _nl = _news.join('\n').split('\n').length;
    if (_ol * _nl > 4000 * 4000) return;
    row._dfp = String(input.file_path || '');
    row._dnews = _news;
  }
  // 结论与短题是不是同一句（互为前缀）：是的话窗格头不再另写结论
  function _hgBriefDupDesc(desc, brief) {
    const ds = String(desc || '').replace(/\s+/g, ' ').trim();
    const bs = String(brief || '').replace(/\s+/g, ' ').trim();
    if (!bs || !ds) return false;
    return bs === ds || ds.indexOf(bs) === 0 || bs.indexOf(ds) === 0;
  }
  // 子代理实况写进主窗里它那一行：行是 React 画的，只交给登记的写入口（没登记就什么都不做）
  function _subLivePaint(pid, txt) {
    agentLiveTo(pid, txt);
  }

export { _hgBriefDupDesc, _hgDiffLineMemo, _hgExpBucket, _hgExpKey, _hgExpLiveTxt, _hgExpSumTxt, _hgIsExplore, _subLivePaint };
