// 工具行的展示元数据：哪些工具算查阅、类别词、行上写什么、改动增删了几行。纯函数，不碰 DOM。
import { _hCfg, _hDrawerName, _hToolLabel } from '../base.js';
import { baseName, oneLine } from './text.js';

// 查阅类 = 看一眼不留痕的工具：读文件、找文件、搜内容、网搜、抓网页，加上只读的 shell 与 codegraph。
// 连续的查阅行压成一个统计组，展开才见各行。shell 命令按「有没有写能力」判，排除清单必须齐——漏一条
// 就会把 `find -delete`、输出重定向这类改盘的命令藏进折叠里；判不出来的一律不算查阅。重定向那条对引号
// 里带「>」的搜索词会误判成写命令，方向是保守的（当普通行显示），可以接受。
// 这是全前端唯一的一份查阅判定：别的模块要用就 import 这里的，不许照着再写一份
// （tests/js/flow-model.test.mjs 按那两条正则的字面拦回潮）。
const SHELL_READ_RE =
  /\b(rg|grep|find|ls|cat|head|tail|wc|stat|pwd|which|readlink|tree|sed\s+-n|dir|type|select-string|get-content|get-childitem|get-location|get-item|gc|gci|sls)\b|(^|[;&]\s*)git\s+(status|log|show|diff)\b/i;
const SHELL_WRITE_RE =
  /\b(sed\s+-i|tee|mv|cp|rm|mkdir|touch|chmod|del|erase|out-file|move-item|copy-item|remove-item|set-content|add-content|clear-content|new-item|rename-item)\b|(^|[;&]\s*)git\s+(add|commit|rm|mv|checkout|switch|restore|reset|clean|revert|cherry-pick|merge|rebase)\b|\s-delete\b|(^|\s|;|&|\|)\s*(?:&?>|2?>|>{1,2})\s*\S|\b(python|py|node|perl|ruby|awk)\s+(-c|-e)\b/i;
const QUIET_NAMES = ['Read', 'Glob', 'Grep', 'WebSearch', 'WebFetch', 'TodoRead', 'LS'];
// MCP 只收无副作用的检索类；浏览器等其余 MCP 一律不聚
const QUIET_MCP_RE = /(^|_)codegraph_explore$/;

function shellCmd(input) {
  return String((input || {}).command || (input || {}).cmd || '');
}

export function isQuietTool(name, input) {
  const n = name || '';
  if (QUIET_NAMES.indexOf(n) >= 0) return true;
  if (QUIET_MCP_RE.test(n)) return true;
  if (n !== 'Bash' && n !== 'PowerShell') return false;
  const cmd = shellCmd(input);
  if (!cmd.trim()) return false;
  if (SHELL_WRITE_RE.test(cmd)) return false;
  return SHELL_READ_RE.test(cmd);
}

/** 查阅行的归类：统计组头按它汇总成「N 搜索 · M 列表 · K 文件 · J 命令」。 */
function quietBucket(name, input) {
  const n = name || '';
  if (n === 'Grep' || n === 'WebSearch' || QUIET_MCP_RE.test(n)) return 'search';
  if (n === 'Glob' || n === 'LS') return 'list';
  if (n === 'Read' || n === 'WebFetch' || n === 'TodoRead') return 'file';
  const cmd = shellCmd(input).toLowerCase();
  if (/(^|\s)(rg|grep|ripgrep|git\s+grep)(\s|$)/.test(cmd)) return 'search';
  if (/(^|\s)(ls|find|tree|dir)(\s|$)/.test(cmd)) return 'list';
  return 'cmd';       // 其余只读命令：看状态、看差异、数行数
}

/** 同一个目标读了两遍只算一条：统计组内按这个键去重（只比组内——隔了写操作就是另一回事了）。 */
export function quietKey(name, input) {
  const n = name || '';
  const i = input || {};
  if (n === 'Read') return 'R:' + String(i.file_path || '');
  if (n === 'Grep') return 'G:' + String(i.pattern || '');
  if (n === 'Glob') return 'O:' + String(i.pattern || '');
  if (n === 'WebSearch') return 'S:' + String(i.query || '');
  if (n === 'WebFetch') return 'F:' + String(i.url || '');
  if (QUIET_MCP_RE.test(n)) return 'E:' + String(i.query || i.prompt || '');
  if (n === 'Bash' || n === 'PowerShell') return 'C:' + shellCmd(i);
  return n + ':' + JSON.stringify(i);
}

/** 统计组头的汇总：各桶条数（按去重后的条目数）。 */
export function quietSummary(items) {
  const seen = {};
  const sum = { search: 0, list: 0, file: 0, cmd: 0 };
  for (const it of items) {
    const key = quietKey(it.row.tool, it.row.input);
    if (seen[key]) continue;
    seen[key] = 1;
    sum[quietBucket(it.row.tool, it.row.input)] += 1;
  }
  const parts = [];
  if (sum.search) parts.push(sum.search + ' 搜索');
  if (sum.list) parts.push(sum.list + ' 列表');
  if (sum.file) parts.push(sum.file + ' 文件');
  if (sum.cmd) parts.push(sum.cmd + ' 命令');
  return parts.join(' · ') || '0 项';
}

/** 提问类工具：harness 自建的 ask_user（-p 下 CLI 没有 AskUserQuestion）与 CLI 原生的那一个。 */
export function isAskTool(name) {
  return name === 'mcp__harness__ask_user' || name === 'AskUserQuestion';
}

export function isAgentTool(name) {
  const n = name || '';
  return n === 'Agent' || n === 'Task' || n === 'SendMessage';
}

/** 待办工具：写清单的那一个（读清单的 TodoRead 算查阅）。 */
export function isTodoTool(name) {
  return name === 'TodoWrite';
}

/** 工具在折叠头的三类里算哪一类：查阅、执行命令、改文件。子代理、待办和没归到这三类里的工具不算——
 *  它们单独成行，还把前后的过程切成两段（照 ZCode：子代理与未归类的工具是分段的边界，统计里也没有）。
 *
 *  **只读的 shell 命令算查阅、不算执行**（用户实锤「zcode 中执行、查阅是同级别的，有查阅也该在头内显示，
 *  但我们不是」）：`grep` / `sed -n` / `cat` / `git log` 这些看一眼不留痕的命令要数进「已查阅」。
 *  所以 isQuietTool 必须排在 bash 判据前面——排在后面的话所有 Bash 先被记成 run，只读判定永远轮不到。
 *  （段里那个查阅统计组是 buildWork 自己按 isQuietTool 分的，所以组头写得出「查阅 N 项」，
 *  段头汇总却数不到，同一个事实两处说法不一致。）改文件（diff）仍优先：Edit 的输入里带着新内容，
 *  不是「看一眼」。 */
export function summaryCategory(name, input) {
  const kind = _hCfg(name || '').kind;
  if (kind === 'diff') return 'change';
  if (isQuietTool(name, input)) return 'explore';
  if (kind === 'bash') return 'run';
  if (kind === 'file' || kind === 'search' || kind === 'web') return 'explore';
  return null;
}

/** 子代理行写什么：名字（类型，没有就写收件方，再没有写「子代理」）与派它去做的事。 */
export function agentBrief(item) {
  const row = item.row;
  const sub = item.sub;
  const inp = (row.kind === 'tool_call' && row.input) || {};
  const name = String((sub && sub.agentType) || inp.subagent_type || inp.agent_type || inp.to || row.agentType || '').trim();
  const task = oneLine(inp.description || inp.prompt || inp.message || (sub && sub.summary) || '', 160);
  return { name: name || '子代理', task };
}

/** 待办行写什么：当前做到哪一条、做完了几条；清单给展开体。TodoWrite 的每一项带 content（做这件事）与
 *  activeForm（正在做时的说法），进行中的那项用 activeForm。 */
export function todoBrief(row) {
  const todos = Array.isArray(row.input && row.input.todos) ? row.input.todos : [];
  const plan = [];
  for (const t of todos) {
    if (!t || typeof t !== 'object') continue;
    const status = t.status === 'completed' || t.status === 'in_progress' ? t.status : 'pending';
    plan.push({ status, text: oneLine(t.content || t.subject || '', 400),
      active: status === 'in_progress' && t.activeForm ? oneLine(t.activeForm, 400) : '' });
  }
  const done = plan.filter((p) => p.status === 'completed').length;
  // 当前这一条：头一条进行中的；都没有就头一条没做完的；全做完了就是最后一条（照 ZCode）
  const cur = plan.find((p) => p.status === 'in_progress') || plan.find((p) => p.status !== 'completed') || plan[plan.length - 1];
  return { plan, done, total: plan.length, current: cur ? (cur.active || cur.text) : '' };
}

const ASK_IGNORED = '（用户已忽略此提问）';       // 用户点「忽略」时后端给每个问题填的答案

/** ZCode 原生 AskUserQuestion 的结果文本（tools/handlers/ask-user-question）：开头的
 *  `User has answered your questions: ` / `… Provided answers: `，随后是 `"题"="答"` 用 `, ` 连接的若干条，
 *  每条答案后可能跟 `selected preview:` / `user notes:` 注记，句末是固定的一句收尾。input 里不一定带 answers
 *  （回答经 permission modify 合到最终输入，历史行未必保留），所以按已知的问题文本从头逐条解析：
 *  答案右边界不是见到 `", "` 就收（答案内部可能就有 `", "`），而是看引号后面是不是「下一个已知题的 key」
 *  或句尾 / 注记开头；注记段跳过不并进答案。同一题文本出现多次时按顺序各配各的。返回 [[题, 答], …]。 */
function zcodeAskPairs(out, qs) {
  const pre = /^(?:The user answered some questions and skipped \d+\. Provided answers: |User has answered your questions: )/.exec(out);
  if (!pre) return [];
  let body = out.slice(pre[0].length).replace(
    /\.\s+(?:You can now continue with the user's answers in mind\.|Continue with the provided answers and use your best judgment for the unanswered questions; do not invent user preferences\.)\s*$/, '');
  const known = qs.filter(Boolean);
  const entryAt = (s) => known.some((q) => s.startsWith('"' + q + '"="'));
  const nextEntry = (comma) => {
    if (body[comma] !== ',') return -1;
    let m = comma + 1;
    while (body[m] === ' ') m++;
    return body[m] === '"' && entryAt(body.slice(m)) ? m : -1;
  };
  const pairs = [];
  let pos = 0;
  while (pos < body.length) {
    if (body[pos] === ',' || body[pos] === ' ') { pos++; continue; }
    if (body[pos] !== '"') break;
    const eq = body.indexOf('"="', pos + 1);
    if (eq < 0) break;
    const q = body.slice(pos + 1, eq);
    const valStart = eq + 3;
    let end = -1, next = -1;
    for (let j = valStart; j < body.length; j++) {
      if (body[j] !== '"') continue;
      const tail = body.slice(j + 1);
      if (tail === '') { end = j; break; }
      if (/^ (?:selected preview:|user notes:)/.test(tail)) {
        end = j;
        for (let k = j + 1; k < body.length; k++) {
          if (body[k] === ',') { const m = nextEntry(k); if (m >= 0) { next = m; break; } }
        }
        break;
      }
      if (body[j + 1] === ',') {
        const m = nextEntry(j + 1);
        if (m >= 0) { end = j; next = m; break; }
      }
    }
    if (end < 0) { pairs.push([q, body.slice(valStart)]); break; }
    pairs.push([q, body.slice(valStart, end)]);
    if (next < 0) break;
    pos = next;
  }
  return pairs;
}

/** 提问的答案：每个问题一条（问题、答了什么）。行上的结果是后端整理过的「回答：问题 → 答案；…」；按已知的问题
 *  文本去对，对不上的留空——问题里带着分隔符时宁可显示没答，也不配一条别的题的答案。超时、出错时是一段
 *  对不上题的话：当作没答，原文留在 raw 里。没经过后端整理的原样（{问题: 答案}）也认；ZCode 原生的
 *  input.answers（问题 → 答案）与英文结果文本（见 zcodeAskPairs）也认。同一题文本出现多次时按出现次序对。 */
export function askAnswers(row) {
  const inp = row.input && typeof row.input === 'object' ? row.input : {};
  const qs = (Array.isArray(inp.questions) ? inp.questions : [])
    .map((q) => (q && typeof q === 'object' ? String(q.question || q.header || '') : ''));
  let out = String(row.output || '').trim();
  const pairs = [];
  if (inp.answers && typeof inp.answers === 'object') {
    for (const k of Object.keys(inp.answers)) pairs.push([String(k), String(inp.answers[k])]);
  }
  if (!pairs.length && row.status !== 'error' && out.indexOf('回答：') === 0) {
    out = out.slice(3);
    for (const part of out.split('；')) {
      const i = part.indexOf(' → ');
      if (i > 0) pairs.push([part.slice(0, i).trim(), part.slice(i + 3).trim()]);
    }
  } else if (!pairs.length && out[0] === '{') {
    try {
      const o = JSON.parse(out);
      if (o && typeof o === 'object') { for (const k of Object.keys(o)) pairs.push([k, String(o[k])]); out = ''; }
    } catch (e) { /* 不是 JSON：原文留着 */ }
  }
  if (!pairs.length && row.status !== 'error' && out) {
    const z = zcodeAskPairs(out, qs);
    if (z.length) { for (const p of z) pairs.push(p); out = ''; }   // 读出答案：英文原文不再当 raw 展示
  }
  const used = new Set();
  const list = qs.map((q, i) => {
    const key = q || '问题' + (i + 1);
    let hit = null;
    for (let k = 0; k < pairs.length; k++) {
      if (!used.has(k) && pairs[k][0] === key) { hit = pairs[k]; used.add(k); break; }
    }
    return { q: key, a: hit ? hit[1] : '' };
  });
  const said = list.filter((x) => x.a);
  return { list, count: list.length,
    ignored: said.length > 0 && said.every((x) => x.a === ASK_IGNORED),
    none: list.length > 0 && said.length === 0,
    raw: said.length ? '' : out };
}

/** 提问行写什么（照 ZCode）：类别词是「正在询问 / 已询问」，后面跟几个问题；都没答的写明。行里不写问题
 *  本身，点开才见。 */
function askBrief(row) {
  const running = row.status === 'running' || row.status === 'streaming_input';
  const a = askAnswers(row);
  return { word: running ? '正在询问' : '已询问',
    // 「未提供回答」只给做完了确实没答的；还在等的不算
    text: !a.count ? '' : (a.ignored ? '已忽略' : (!running && a.none ? '未提供回答' : a.count + ' 个问题')),
    title: a.raw ? oneLine(a.raw, 400) : '', plain: true };
}

/** 清单内容的签名：待办条目的行签名里没有工具输入，清单变了（输入还在逐字到达）要靠它认出来。 */
export function todoSig(row) {
  return todoBrief(row).plan.map((p) => p.status + '\u0001' + p.text + '\u0001' + p.active).join('\u0002');
}

/** 子代理的身份键：有代理号用代理号（点开窗格、实况都认它），没有就退回工具调用号。 */
export function agentKey(row, sub) {
  const aid = String((sub && sub.childTopic) || '').replace(/^sub:/, '');
  return /^[0-9a-zA-Z_-]{8,64}$/.test(aid) ? aid : String((row && row.tid) || '');
}

/** 子代理此刻的状态：派出去了以子代理行为准（工具行在派出去那一刻就成了「成功」）；还没派出去是等待。
 *  行说运行中、档案却已经结束的（settled 是档案说的结束状态：会话被打断、完成的通知丢了）以档案为准。 */
export function agentStatus(item, settled) {
  const row = item.row;
  const sub = item.sub;
  if (row.kind === 'tool_call' && !sub) return row.status === 'error' ? 'failed' : 'waiting';
  const st = (sub || row).status;
  if (st === 'running') return settled || 'running';
  if (st === 'failed' || st === 'error') return 'failed';
  if (st === 'cancelled') return 'stopped';
  return 'done';
}

/** 子代理行写什么：运行中写它最近在做什么（登记口给的实况，没有就写回传的摘要），其余时候写派它去做的事。 */
export function agentText(item, live, settled) {
  const task = agentBrief(item).task;
  const back = (item.sub && item.sub.summary) || '';
  return oneLine(agentStatus(item, settled) === 'running' ? (live || back || task) : (task || back), 140);
}

/** 状态词：只有等待、失败、停止才写——运行与做完由头像表达（照 ZCode）。 */
export function agentStateWord(status) {
  return status === 'failed' ? '失败' : (status === 'stopped' ? '已停止' : (status === 'waiting' ? '等待中' : ''));
}

/** 名字怎么写：连字符当空格、每个词的首字母大写（general-purpose → General Purpose），照 ZCode。 */
export function agentDisplayName(name) {
  return String(name || '').replace(/-/g, ' ').replace(/\b\p{L}/gu, (c) => c.toUpperCase());
}

// 前后缀等值裁剪后的行数差：够给行头的「+N −M」用；逐行的真 diff 在展开体里另算
function plusMinus(a, b) {
  const ol = String(a || '').split('\n');
  const nl = String(b || '').split('\n');
  let i = 0;
  while (i < ol.length && i < nl.length && ol[i] === nl[i]) i++;
  let j = 0;
  while (j < ol.length - i && j < nl.length - i && ol[ol.length - 1 - j] === nl[nl.length - 1 - j]) j++;
  return { add: nl.length - i - j, del: ol.length - i - j };
}

/** 改动类工具的增删行数：Edit / MultiEdit / Write 有，别的工具没有。有一侧的输入在投影里只留了开头一段
 *  （trunc 是行上带的「哪些字段被截过、原文多少行」）就算不准，不给——宁可不显示，不显示一个偏小的数。 */
export function diffStat(name, input, trunc) {
  const inp = input || {};
  const cut = trunc || {};
  if (name === 'Edit' && typeof inp.old_string === 'string' && typeof inp.new_string === 'string')
    return (cut.old_string || cut.new_string) ? null : plusMinus(inp.old_string, inp.new_string);
  if (name === 'MultiEdit' && Array.isArray(inp.edits)) {
    if (Object.keys(cut).some((k) => k.indexOf('edits[') === 0)) return null;
    let add = 0, del = 0;
    for (const e of inp.edits) {
      if (!e) continue;
      const r = plusMinus(e.old_string, e.new_string);
      add += r.add;
      del += r.del;
    }
    return { add, del };
  }
  if (name === 'Write' && typeof inp.content === 'string')
    return { add: cut.content || inp.content.split('\n').length, del: 0 };
  return null;
}

function byCfg(name, inp, cfg, word, trunc) {
  const get = cfg.get ? String(cfg.get(inp) || '') : '';
  if (cfg.kind === 'bash') {
    // 模型给这条命令写过描述的，行上写描述（用户令「执行有一个名？而不是直接暴露的命令」，照 ZCode）：描述是
    // 普通文字，与类别词同字号同字体，太长省略；命令原文留给悬停提示与点开的详情体。没写描述的照旧写命令
    const said = oneLine(String((inp && inp.description) || '').trim(), 140);
    if (said) return { word, text: said, title: get, plain: true, clip: true };
    return { word, text: oneLine(get, 140), title: get };
  }
  if (cfg.kind === 'file') return { word, text: baseName(get) || get, title: get };
  if (cfg.kind === 'search') {
    const sec = cfg.sec ? String(cfg.sec(inp) || '') : '';
    return { word, text: oneLine(get, 120), title: sec ? get + ' ' + sec : get };
  }
  if (cfg.kind === 'web') return { word, text: oneLine(get, 120), title: get };
  if (cfg.kind === 'diff') {
    const fp = String(inp.file_path || '');
    return { word, text: baseName(fp), title: fp, stat: diffStat(name, inp, trunc) };
  }
  if (typeof cfg.title === 'function') return { word, text: oneLine(cfg.title(inp), 120), title: '' };
  return { word, text: _hToolLabel(name), title: '' };
}

const statusRunning = (status) => status === 'running' || status === 'streaming_input';

// 类别词：行首那两三个字说这一行在干什么，照 ZCode 的写法用动词——做完「已执行」「已读取」，还在跑
// 「正在执行」「正在读取」。清单、提问、子代理、MCP 工具不在这几类里，照旧写自己的名字
const KIND_WORDS = { bash: ['已执行', '正在执行'], file: ['已读取', '正在读取'],
  search: ['已搜索', '正在搜索'], web: ['已抓取', '正在抓取'], diff: ['已编辑', '正在编辑'] };

/** MCP 工具的名字怎么拆（mcp__服务器__工具；服务器一段里可能再带下划线，按最后一个 __ 切）。不是 MCP 工具给 null。 */
export function mcpParts(name) {
  const m = /^mcp__(.+)__([^_].*)$/.exec(String(name || ''));
  return m ? { server: m[1], tool: m[2] } : null;
}

/** 照 ZCode 的写法：连字符、下划线当空格，首字母大写（node_repl → Node repl）。 */
function mcpWords(s) {
  const words = String(s || '').trim().replace(/[-_]+/g, ' ').replace(/\s+/g, ' ');
  return words ? words[0].toUpperCase() + words.slice(1) : String(s || '');
}

/** MCP 工具行写什么（照 ZCode）：类别词「MCP」，来源是服务器的名字，正文是调用时写的标题——没写标题才写工具名。
 *  服务器名带 plugin:<插件>:<名字> 的命名空间时只显示最后一段。 */
export function mcpBrief(name, input) {
  const p = mcpParts(name);
  const ns = p.server.split(':').filter(Boolean);
  const own = ns[0] && ns[0].toLowerCase() === 'plugin' && ns.length > 1 ? ns[ns.length - 1] : p.server;
  const said = String((input || {}).title || '').trim();
  return { word: 'MCP', source: mcpWords(own), text: oneLine(said, 140) || mcpWords(p.tool), title: said ? p.tool : '',
    plain: true, clip: true };
}

export function kindWord(name, status) {
  if (mcpParts(name)) return 'MCP';
  const kind = _hCfg(name || '').kind;
  const running = statusRunning(status);
  if (kind === 'diff' && name === 'Write') return running ? '正在写入' : '已写入';
  const pair = KIND_WORDS[kind];
  return pair ? pair[running ? 1 : 0] : _hDrawerName(name);
}

/** 工具行的一行摘要：类别词、正文、悬停全文，改动类另带增删统计。 */
export function toolBrief(row) {
  const name = row.tool || '';
  if (isAskTool(name)) return askBrief(row);
  if (mcpParts(name)) return mcpBrief(name, row.input);
  const inp = row.input || {};
  return byCfg(name, inp, _hCfg(name), kindWord(name, row.status), row.trunc);
}

function segTools(seg) {
  const out = [];
  for (const it of seg.items) {
    if (it.type === 'group') { for (const x of it.rows) out.push(x); }      // 查阅组里的只读命令也是命令
    else if (it.type === 'tool') out.push(it);
  }
  return out;
}

/** 这一段做了什么，分三类数：查阅按条数，命令按条数，修改按去重后的文件数；思考不计。子代理、待办和
 *  没归类的工具不在这段里（它们单独成行），数不到。 */
function workCount(seg) {
  const tools = segTools(seg);
  const files = {};
  const sum = { look: 0, run: 0, files: 0 };
  for (const it of tools) {
    const cat = summaryCategory(it.row.tool, it.row.input);
    if (cat === 'run') sum.run++;
    else if (cat === 'change') files[String((it.row.input || {}).file_path || it.row.tool)] = 1;
    else if (cat === 'explore') sum.look++;
  }
  sum.files = Object.keys(files).length;
  return sum;
}

/** 折叠头的汇总，照 ZCode：这一段做了什么汇成一行——「已查阅 2 项，已执行 3 命令，已修改 1 文件」
 *  （用户拍板「多个执行，修改，思考，都能整合在一行」）。只列不为零的，逗号分隔；三类都没有（这一段
 *  只有思考）写「思考」。回合停在这一段上的，最前面说明。 */
export function workSummary(seg, unit) {
  const c = workCount(seg);
  const parts = [];
  if (c.look) parts.push('已查阅 ' + c.look + ' 项');
  if (c.run) parts.push('已执行 ' + c.run + ' 命令');
  if (c.files) parts.push('已修改 ' + c.files + ' 文件');
  if (!parts.length) parts.push('思考');
  const bad = !seg.tail ? '' : (unit.stopped ? '已停止 · ' : (unit.state === 'error' ? '执行出错 · ' : ''));
  return bad + parts.join('，');
}

/** 折叠头前面的图标：这一段主要在干什么就用那类的（改文件 > 命令 > 查阅 > 思考）。 */
export function summaryIcon(seg) {
  const c = workCount(seg);
  if (c.files) return 'pencil';
  if (c.run) return 'terminal';
  if (c.look) return 'search';
  return 'brain';
}

/** 进行中的过程段此刻在干什么，段头上「正在××」跟着它走：最后一条是流出中的思考，或者是在跑的工具行
 *  （查阅组里看排在最后的那个在跑的）。都不在跑——做完了，或者想完了、下一条还没到——给 null，头写汇总。 */
export function segLive(seg) {
  const items = seg.items || [];
  const last = items[items.length - 1];
  if (!last) return null;
  if (last.type === 'think') return last.streaming ? { kind: 'think', item: last } : null;
  if (last.type === 'group') {
    for (let i = last.rows.length - 1; i >= 0; i--) {
      if (statusRunning(last.rows[i].row.status)) return { kind: 'tool', item: last.rows[i] };
    }
    return null;
  }
  return last.type === 'tool' && statusRunning(last.row.status) ? { kind: 'tool', item: last } : null;
}
