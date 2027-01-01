// ============================================================
// Claude Harness 界面化会话（微信式多会话）。
// 后端 src/claude_harness.py spawn `claude -p --input/output-format
// stream-json`，NDJSON 事件原样透传，本文件负责全部渲染与会话管理。
// 功能清单（交互设计借鉴 siteboon/claudecodeui，代码重写）：
//   - 工具调用配置注册表（toolConfigs）+ 单行/折叠两种渲染 + 状态徽章
//   - 连续同名工具自动分组折叠（x3 + preview）
//   - Bash 命令行：$ 前缀 + 输出折叠 + 行数提示
//   - 代码块：hljs 高亮 + 语言标签 + 复制按钮（ChatGPT 式）
//   - thinking 折叠展示（流式展开、结束自动收起、计时）
//   - @ 文件引用（触发下拉/键盘选择/高亮 overlay）
//   - 输入历史（↑ 回溯 ↓ 前进，localStorage 按会话分桶）
//   - 图片内联预览 + Lightbox
//   - 动态胶囊（会话状态词，消息区右上角那一枚；用户定调「状态唯一面=胶囊」）
//   - 单行 ```x``` 折叠成 `x`（normalizeInlineCodeFences）
// ============================================================

import { ICO16 } from '../core/icons.js';
import { createStore } from '../core/store.js';
let _harnessMd = null;
function _harnessMdInstance() {
  if (_harnessMd === null)
    // linkify 关闭——linkify-it 把裸词当域名（.py/.js 等都是合法
    // 顶级域）自动补 http:// 前缀，代码引用 proxy.py 变成可点外链，点击后
    // WebView 就地导航离开工具页面（ERR_NAME_NOT_RESOLVED 占满窗口，
    // 用户实锤"退不出去"）。显式 markdown 链接 [x](url) 不受影响
    _harnessMd = window.markdownit ? window.markdownit({ html: false, linkify: false, typographer: false, breaks: false }) : false;
  return _harnessMd;
}

// 单行 ```x``` 折叠成 `x`（防模型输出的伪行内代码破坏渲染；源 chatFormatting.ts）
function _hgNormalizeFences(text) {
  if (!text) return text;
  return text.replace(/```[ \t]*([^\n\r]+?)[ \t]*```/g, '`$1`');
}

// ---- 工具图标（emoji 全数换全站 SVG 图标库；✦ 星符为用户定调的
//      全站约定保留）----
const _H_TOOL_ICO = {
  Read: ICO16.book, Write: ICO16.pencil, Edit: ICO16.pencil, MultiEdit: ICO16.pencil, NotebookEdit: ICO16.note,
  Bash: ICO16.terminal, PowerShell: ICO16.terminal, Grep: ICO16.search, Glob: ICO16.folderOpen,
  WebFetch: ICO16.globe, WebSearch: ICO16.search, Task: '✦', Agent: '✦',   // 机器人 emoji 太丑（用户定调），换中性星符 ✦（文本符号保留）
  TodoWrite: ICO16.note, TodoRead: ICO16.log, AskUserQuestion: ICO16.help,
  mcp__harness__ask_user: ICO16.help,   // harness 交互提问
  TaskCreate: ICO16.pin, TaskUpdate: ICO16.pin, TaskList: ICO16.pin, TaskGet: ICO16.pin,
  Skill: ICO16.puzzle, EnterPlanMode: ICO16.map, ExitPlanMode: ICO16.map, exit_plan_mode: ICO16.map,
};
/** 工具的图标本体，不带对齐：会话流的新画法用它——那边的图标槽自己居中，套上按文字基线对齐的那层反而会偏。 */
function _hToolIcon(name) {
  const n = name || '';
  if (_H_TOOL_ICO[n]) return _H_TOOL_ICO[n];
  // 浏览器脚本那一台 MCP 用方框里的指针（照 ZCode），其余 MCP 都是插头
  if (n.indexOf('mcp__node_repl__') === 0) return ICO16.pointerBox;
  return n.indexOf('mcp__') === 0 ? ICO16.plug : ICO16.gear;
}

function _hToolIco(name) {
  const ico = _hToolIcon(name);
  // '✦' 等纯文本星符原样返回；SVG 图标包 inline 对齐 span（行头文本基线）
  return ico.charCodeAt(0) === 60   // '<'
    ? '<span style="vertical-align:-2.5px">' + ico + '</span>' : ico;
}
// mcp__server__tool → tool (server)（源 toolConfigs.ts formatToolName；server 名可含 _，取最后一个 __ 切）
function _hToolLabel(name) {
  const n = name || '';
  if (n === 'mcp__harness__ask_user') return '提问';   // 中文短名（归一配置卡头部）
  const i = n.indexOf('mcp__') === 0 ? n.lastIndexOf('__') : -1;
  return i > 4 ? `${n.slice(i + 2)} (${n.slice(5, i)})` : n;
}

// ---- 工具调用注册表（源 toolConfigs.ts，vanilla 简化版）----
// mode: 'one-line'（单行）| 'collapsible'（折叠组）| 'hidden'（不渲染 input）
// result: 'hide'（成功时藏）| 'inline'（结果并入折叠组）| 'none'（不渲染结果）

// （用户实锤「没显示子代理名」）：子代理段头带模型。内置的 general-purpose
// 没有定义文件：它起跑时用哪个模型看管理页「内置」行的手设，面板
// _hgAgentModelsFetch 存进 _HG.agentModelsGeneric（没手设为空）；定义文件代理走
// _HG.agentModels[type]（/api/harness/agent_models 扫 ~/.claude/agents 的
// frontmatter）。读的都是 _HG 自身字段——不引 panel（成环）、不引 sessions
// （同因），类型名保留原文 general-purpose / Task。缓存晚到时不回填已渲染
// 的行：下一个子代理行起就有（行是短命对象，不值得为此加重排）。
// 定义文件里写的模型不在该会话方案的模型表里（/agent_models 单列出来，存在 _HG.agentModelsInvalid）：CLI 派
// 这个子代理时直接拿它去派、不经方案表，上游多半不认识，派出去就失败（用户实测「审计子代理模型不对、
// 无法使用」）。名字照显示——看得出定义里写的是什么——后面标上「不可用」
function _hgAgentModelFor(type) {
  const ty = String(type || '').trim();
  const bad = (_HG.agentModelsInvalid || {})[ty] ? '（不可用）' : '';
  return ((_HG.agentModels || {})[ty] ||
    (/general-purpose|^Task$/i.test(ty) ? _HG.agentModelsGeneric : '') || '') + bad;
}
function _agentTitle(i) {
  const ty = String(i.subagent_type || i.agent_type || 'Agent');
  const mdl = _hgAgentModelFor(ty);
  return [ty, mdl, i.description].filter(Boolean).join(' · ') || '子代理';
}

const _H_TOOL_CFG = {
  Bash:      { mode: 'one-line', kind: 'bash',   get: i => i.command || i.cmd || '' },
  PowerShell:{ mode: 'one-line', kind: 'bash',   get: i => i.command || i.cmd || '' },
  Read:      { mode: 'one-line', kind: 'file',   get: i => i.file_path || '', result: 'hide' },
  Write:     { mode: 'collapsible', kind: 'diff', title: i => (i.file_path || '').split(/[\\/]/).pop() || '文件', badge: '新建', get: i => ({ old: '', neu: i.content || '' }) },
  Edit:      { mode: 'collapsible', kind: 'diff', title: i => (i.file_path || '').split(/[\\/]/).pop() || '文件', badge: '编辑', get: i => ({ old: i.old_string || '', neu: i.new_string || '' }) },
  MultiEdit: { mode: 'collapsible', kind: 'diff', title: i => (i.file_path || '').split(/[\\/]/).pop() || '文件', badge: '编辑', get: i => ({ old: (i.edits || []).map(e => e.old_string || '').join('\n'), neu: (i.edits || []).map(e => e.new_string || '').join('\n') }) },
  NotebookEdit:{ mode: 'one-line', kind: 'file', get: i => i.notebook_path || i.file_path || '' },
  Grep:      { mode: 'one-line', kind: 'search', get: i => i.pattern || '', sec: i => i.path ? `in ${i.path}` : '' },
  Glob:      { mode: 'one-line', kind: 'search', get: i => i.pattern || '', sec: i => i.path ? `in ${i.path}` : '' },
  WebSearch: { mode: 'one-line', kind: 'web',    get: i => i.query || '' },
  WebFetch:  { mode: 'one-line', kind: 'web',    get: i => i.url || '' },
  // harness 交互提问——归一配置卡（kind:'askcard' 分流到
  // tools.js _hgAskCardBuildV3 UI 原件：❓提问+题干摘要头，体=题目+
  // 选项(含说明)+回答区）。defaultOpen 让回放路 renderHistTool 把 result
  // 传进构造（一次成型含回答）
  mcp__harness__ask_user: { mode: 'collapsible', kind: 'askcard',
    defaultOpen: true,
    title: i => { const q = (Array.isArray(i && i.questions) && i.questions[0]) || {};
      return String(q.question || q.header || '提问')
        .replace(/\s+/g, ' ').slice(0, 50); },
    get: i => (i && Array.isArray(i.questions)) ? i.questions : [] },
  TodoWrite: { mode: 'collapsible', kind: 'todo', title: i => {
      const todos = Array.isArray(i?.todos) ? i.todos : [];
      if (!todos.length) return '更新清单';
      const done = todos.filter(t => t?.status === 'completed').length;
      const act = todos.find(t => t?.status === 'in_progress');
      if (act) return `${act.activeForm || act.content} — ${done}/${todos.length}`;
      return done === todos.length ? `完成 — ${done}/${todos.length}` : `${done}/${todos.length} 完成`;
    }, get: i => ({ todos: i.todos || [] }), result: 'hide' },
  TodoRead:  { mode: 'one-line', kind: 'todo', get: () => '读取清单' },
  TaskCreate:{ mode: 'collapsible', kind: 'task', title: i => i.subject || '创建任务',
    get: i => [i.description && '描述：' + i.description,
               i.activeForm && '进行时显示：' + i.activeForm].filter(Boolean).join('\n'),
    result: 'hide' },
  TaskUpdate:{ mode: 'collapsible', kind: 'task',
    title: i => [i.taskId ? '#' + i.taskId : '', i.status || '', i.subject ? `"${i.subject}"` : ''].filter(Boolean).join(' → ') || '更新任务',
    get: i => i.description || (i.status ? '状态 → ' + i.status : ''), result: 'hide' },
  TaskList:  { mode: 'one-line', kind: 'task', get: () => '列出任务' },
  TaskGet:   { mode: 'one-line', kind: 'task', get: i => i.taskId ? '#' + i.taskId : '查看任务' },
  // CLI 新版（2.1.267+）把子代理工具 Task 改名 Agent，配置必须与 Task 一致
  // ——result 不 'hide'（完成后报告摘要直显、全文收折叠体），否则主窗口
  // 看不到回传摘要（用户实锤「另一台电脑完全不一样」）。
  Agent:     { mode: 'collapsible', kind: 'agent', badge: '子代理', title: _agentTitle, get: i => i.prompt || '' },
  // 派子代理显性化——紫色「子代理」徽章 + 运行秒表 + 完成后报告
  // 摘要（悬停看更多），报告全文收折叠体（完成有内容自动走 renderOneToolResult）
  Task:      { mode: 'collapsible', kind: 'agent', badge: '子代理', title: _agentTitle, get: i => i.prompt || '' },
  // （用户实锤「SendMessage 渲染成裸 JSON」）：续派行=子代理同款单行卡
  //（kind:'agent' 走 _hgAgentRowBuild；描述在 tools.js hgToolCard 合成自
  // message 首行——档案 desc 同源，任务管理的子智能体分栏/卡片/窗格三处一致）
  SendMessage: { mode: 'collapsible', kind: 'agent', badge: '子代理',
    title: i => ['续派', String(i.message || '').split('\n')[0].trim().slice(0, 60)].filter(Boolean).join(' · ') || '子代理续派',
    get: i => String(i.message || '') },
  // （用户实锤「{} 卡」）：ZCode 会话消息工具族——ListAgents 列 peer
  // 会话（入参恒空）；结果正文
  //（会话清单）走 result 渲染原有链
  ListAgents:  { mode: 'one-line', kind: 'task', get: () => '列出 peer 会话' },
  AskUserQuestion: { mode: 'collapsible', kind: 'question', title: i => {
      const qs = Array.isArray(i?.questions) ? i.questions : [];
      if (qs.length === 1) return `${qs[0]?.header || '问题'}${i?.answers?.[qs[0]?.question] ? ' — ' + i.answers[qs[0].question] : ''}`;
      return qs.length + ' 个问题';
    }, get: i => i.questions || [], result: 'hide' },
  ExitPlanMode: { mode: 'collapsible', kind: 'plan', title: () => '实施计划', get: i => String(i?.plan || '').replace(/\\n/g, '\n'), result: 'hide' },
  exit_plan_mode: { mode: 'collapsible', kind: 'plan', title: () => '实施计划', get: i => String(i?.plan || '').replace(/\\n/g, '\n'), result: 'hide' },
  Skill:     { mode: 'one-line', kind: 'skill', get: i => i.skill || '' },
  // Default：未注册工具走参数摘要（按键优先级抽 80 字符，不千篇一律 Parameters）
  Default:   { mode: 'collapsible', kind: 'default', title: i => {
      for (const k of ['command', 'file_path', 'pattern', 'query', 'url', 'path', 'skill', 'name', 'prompt'])
        if (typeof i?.[k] === 'string' && i[k]) return i[k].slice(0, 80);
      // 空入参不渲染成 '{}' 裸串（未注册的无参工具=标题只有工具名）
      if (!i || !Object.keys(i).length) return '';
      try { return JSON.stringify(i).slice(0, 80); } catch(_) { return ''; }
    }, get: i => { if (!i || !Object.keys(i).length) return ''; try { return JSON.stringify(i, null, 2); } catch(_) { return String(i); } } },
};
function _hCfg(name) {
  if (_H_TOOL_CFG[name]) return _H_TOOL_CFG[name];
  // （用户实锤：MCP 工具行显示截断的入参 JSON 很难看）——未注册的
  // mcp__server__tool 标题用工具名（mcp__serial__send_burst →
  // 「serial · send_burst」），入参摘要不当标题（点开卡片看完整入参，
  // Default.get 展开体不变）。已注册工具（Bash/Read 等含 MCP 端 ask_user
  // 显式注册项）不受影响——bash 保持既有风格
  if (/^mcp__/i.test(name)) {
    const pretty = name.replace(/^mcp__/i, '').split('__').filter(Boolean).join(' · ');
    return Object.assign({}, _H_TOOL_CFG.Default, { title: () => pretty });
  }
  return _H_TOOL_CFG.Default;
}

// 工具类别 → 折叠组左边框色（源 CollapsibleDisplay borderColorMap）
const _H_KIND_COLOR = {
  diff: 'var(--h-amber, #d29922)', bash: 'var(--h-green, #3fb950)',
  search: 'var(--muted)', web: 'var(--h-sky, #58a6ff)', todo: 'var(--h-violet, #8957e5)',
  task: 'var(--h-violet, #8957e5)', agent: 'var(--h-purple, #a371f7)',
  plan: 'var(--h-indigo, #6e7ee8)', question: 'var(--h-sky, #58a6ff)',
  file: 'var(--muted)', default: 'var(--border)', skill: 'var(--accent)',
};

// 拒绝语义（源 ToolRenderer deriveToolStatus）：denied 橙 vs error 红
const _H_DENIAL = ['user denied tool use', 'tool disallowed by settings',
                   'permission request timed out', 'permission request cancelled'];

function _harnessRelTime(ts) {
  if (!ts) return '';
  const d = Date.now() - ts;
  if (d < 60e3) return '刚刚';
  if (d < 3600e3) return Math.floor(d / 60e3) + ' 分钟前';
  if (d < 86400e3) return Math.floor(d / 3600e3) + ' 小时前';
  if (d < 7 * 86400e3) return Math.floor(d / 86400e3) + ' 天前';
  const dt = new Date(ts);
  return (dt.getMonth() + 1) + '月' + dt.getDate() + '日';
}

const _HARNESS_IMG_EXT = /\.(png|jpe?g|gif|webp|bmp)$/i;

// ---- 组件状态 ----
// 界面状态仓库：_HG 上受管的那几个字段落在这一份快照里（字段表就是这里的初值），界面按字段盯它、
// 值变了才重画。受管的字段只放标量，或者改内容就整个换掉的对象、数组（core/store.js 开头说的那条）
const _UI = createStore({
  title: '新会话',      // 顶栏的会话标题
  hdrCwd: '',           // 顶栏显示的会话项目目录（当前会话的；新会话要开在哪个目录是下面的 cwd）
  busy: false,          // 回合进行中
  alive: false,         // 会话进程活着
  ctxRing: null,        // 上下文圆环的数据 { used, max, live }（max = 0 是分母还不知道；null = 还没有这个会话的数；live = 这个数是实时链给的）
  compactBase: 90,      // 当前面板会话的方案自己设的压缩线（窗口的百分之几；没设 = 90）。预警线（_hgWarnPct）跟着它走。
                        // 后端随 /ctx 的 compactPct 下发（fx.js 的 _hgCtxPoll 写），切会话时先取会话列表里那一项的
  perm: 'auto',         // 工具执行权限 auto | confirm（新会话参数；经 uistate.js 的 harnessPerm 写）
  thinkLv: null,        // 思考等级 null | 档位名（新会话参数）。档位名是基座的写法，各模型不一样：low / medium / high /
                        // xhigh / max，只有开关的模型是 disabled / enabled；弹层只画当前模型真有的（composer/model.js 的 thinkView）
  model: null,          // 会话用的模型名（null = 模型表里的默认那个）
  models: null,         // 模型表（/api/harness/models 的应答；没拉到是 null）
  mcpOn: null,          // MCP 后端在不在：true 在 / false 不在 / null 还不知道
  narrow: 0,            // 输入卡有多窄：0 宽 / 1 窄（不到 600 像素）/ 2 极窄（不到 300）
  cwd: null,            // 项目目录（新会话开在哪个目录；null = 默认 ~）。输入卡头的项目 chip 看着它
  atts: [],             // 没发出去的附件（附件条看着它）。增删一律整个换一份，不就地改
  quote: null,          // 引用 { who, text }（引用条看着它；null = 没有）
  sessions: [],          // 会话列表（/api/harness/sessions 的应答；refreshSessions 整份换）
  sessionsReady: false,  // 会话列表拿到过没有：后端没就绪（刚启动那几秒接口 503）时列表是空的，不是因为「没有会话」
  queues: {},            // 消息排队：会话号（没建会话时是 _new）→ [{ id, text, images, files }]。改内容只经 sessions.js 的 setQueue / dropQueue
  sid: null,             // 当前会话（没建会话时是 null）。侧栏的高亮盯着它
  sideKw: '',            // 侧栏搜索框里的字（composer/side.jsx 写，列表按它筛）
  askCards: [],          // 提问卡：当前会话的卡，按来的先后排 [{ reqId, seq, questions, done, submitting, leaving, answer, sent }]
                        //（切会话清空）。读写在 ask/host.js
  askDrafts: {},         // 提问卡的草稿，按会话分桶：会话号 → { 请求号: { sel, page, extra } }（切会话不清）。读写在 ask/host.js
  subOpen: false,        // 右侧分屏开着没（subpane.js、panel.js 的开合处写）。胶囊的样子、任务管理面板、分屏自己的早退都读它，不去读节点上的 display
  subActive: null,       // 右侧分屏里激活的标签号（_subActivate 等处写）。胶囊看它是不是任务管理
  subTabs: [],           // 右侧分屏 tab 条的快照（subpane.js 的 _subTabsPaint 写）。每项 { tid, pseudo, label, replay, tip, cls, ico, xTip }；
                         // 内容没变不换引用，画它的是 subpane/tabs.jsx
  capsuleRev: 0,         // 会话动态胶囊的刷新计数：状态可能变了的地方给它加一（panel.js 的 capsuleDirty），画胶囊的组件盯着它重取
  pop: null,            // 开着的弹层是哪一种：null | perm | think | model | skill | mcp | proj | slash（画在 pop/layer.jsx）
  popAnchor: null,      // 弹层贴着哪个节点开：输入卡上的那颗 chip、窄屏的「⋯」钮、输入框（斜杠菜单）。只当句柄用——弹层量它的矩形定位置
  skills: null,         // 技能表（/api/harness/skills 的应答里的 skills；没拉过是 null）
  skillZh: {},          // 技能的中文说明，键是归一化后的技能名
  slash: null,          // 斜杠菜单 { list, sel }：输入框里是「/ 加命令前缀」时才有。改选中项、换列表都是整个换一份
  mention: null,        // @ 引用下拉 { at, query, sel, files }（files 是 null = 文件那一组还没回来）。补结果是整个换一份
  overlay: null,        // 输入框衬底要画的高亮 { text, files }（画在 composer/overlay.jsx；null = 不画）
  cwdHist: [],          // 项目目录下拉里的目录（当前的排第一，其后是最近用过的；开下拉时写）
  mcpInfo: null,        // MCP 弹层的数据 { on, url, tools, calls }（弹层挂着时拉；null = 还没取到）
  mcpSheet: 'tools',    // MCP 弹层开着哪个页签：tools | calls
  vendor: '',           // 多方案并存：当前面板会话选的方案名（'' = 默认方案）。新会话还没建时 = 在模型菜单里为它选的方案，
                        // ensureSession 建会话时带上；模型菜单靠它认「当前在用」的是哪一家
  tps: null,            // 速度与缓存统计 { last, avg, all, sub, hit, liveToks, ttft, live, liveAt }（随流式与 result 帧整份换；容量卡看着它）。null = 还没有
  ctxBreakdown: null,   // 容量卡「估算占比」的数据（/api/harness/ctx_breakdown 的应答：基座估算的上下文组成）。fx.js 开容量卡时拉、
                        // 卡开着且回合结束时再拉。null = 还没有这一份，占比块不出
  reqStats: null,       // 容量卡「速度」那几行的数据（/api/harness/request_stats 的应答：基座自己记的请求级计时——最近请求、近 N 次均速、
                        // 首字延迟）。拉取时机同上。null = 还没有这一份，速度块只可能出「实时」那一行
  proxy: { txt: '检测中…', cls: '' },   // 左栏 Proxy 钮的状态文案与样式后缀（.{txt, cls}，cls 带前导空格如 ' on' / ' off' / ' err'；
                        // shell.js 的 hgProxyRefreshState 写，page/frame.jsx 的 ProxyBtn 画）
  welcome: false,       // 消息区的欢迎页（没有会话时）：sessions.js 的 showWelcome 写 true，切到会话时清；page/welcome.jsx 画
  sysCards: [],         // 斜杠命令的本地结果卡（/help、/mcp、/status…）：[{ title, rows }]，整份换引用；chatctl.js 的 renderSysCard 写，
                        // 切会话 / 新建清空；page/syscards.jsx 画在消息区末尾
  ctxMenu: null,        // 右键消息的迷你菜单 { x, y, who, text }（null = 没开）：main.js 的 flowAct.quoteMenu 写，page/ctxmenu.jsx 画
  taskTodos: null,      // 任务管理「待办任务」的数据（taskpanel.js 取数时写；面板关了清回 null）：null = 还没有这一份（读取中）；
                        // { items: [{content,status,priority,position}] } 是取到的清单（空数组 = 没有待办）；带 err 是这一趟没取到——
                        // 手里有上一份就留着 items 并标上 err，一份都没有就只有 err
  taskUi: { subMore: false, todoMore: false, open: '' },   // 任务管理面板的开合：子智能体 / 待办两栏展没展开折叠、待办里点开的是哪一条
                        // （按内容认）。改哪一项都整个换一份（taskpanel.js 写；面板关了复位）
  focusSub: null,       // 子代理主区详情（焦点视图）的状态 { key, type, label, desc, tid, model }（model 是这个子代理实际在用的模型名）；null = 不在焦点（v4main 的 v4FocusSub / v4FocusMain 写；
                        // page/frame.jsx 按它换消息区、composer/topbar.jsx 按它画面包屑、chatctl.js 按它拦发送）
  steerMode: (() => { try { return localStorage.getItem('hg-steer-mode') === 'queue' ? 'queue' : 'steer'; } catch (_) { return 'steer'; } })(),
                        // 回合进行中按回车的含义：'steer' 插话（交给当前回合，下一次调模型时带上）| 'queue' 排队（这一回合结束后再发）。
                        // 输入卡底栏那颗 chip 切它（sessions.js 的 setSteerMode，记在 localStorage），chatctl.js 的 send 读它
});
// _HG 上的受管字段：读走仓库的快照，写进仓库——各处照旧写 _HG.字段，值没变不算改
function _uiKey(k) {
  return { enumerable: true, get() { return _UI.get()[k]; }, set(v) { _UI.set({ [k]: v }); } };
}
const _HG = Object.defineProperties({
  conn: null, dirty: false,
  // 后端权威窗口（/ctx 的 window，含 settings.json 的
  // CLAUDE_CODE_MAX_CONTEXT_TOKENS）——网关实报缺失时前端画环以它为准，
  // 不按模型名里的 [1m] 猜（切过 API 后会残留）。
  // **按 sid 存**：窗口是会话属性，全局单值会把 A 会话的 1M 带给 B 会话
  ctxWinBy: {},
  // 坏数据判据阈值（模型真实能力，max(settings, 网关实报)）。与显示
  // 分母解耦——settings 配 500K 而模型实为 1M 时，500K~1M 的合法用量不能
  // 被当成坏数据丢弃/归零。按 sid 存，切会话不串味
  ctxBadMaxBy: {},
  // /ctx 亲自回报的会话模型名（配置名，routes.py 的 s.model or default）。
  // 恢复路径的归属判据用它，不用 sessions 列表里的 s.model——列表会被
  // refreshSessions 与 set_model 的时序并发读到旧值（sync_meta 在 POST 之后），
  // 陈旧值会把同一模型判成 mismatch 假清 0。按 sid 存
  modelBySid: {},
  histNav: null,        // 输入历史导航 {history, index, draft, recalled}
  actStart: 0,          // 活动计时的起点（毫秒时间戳；0 = 没有回合在跑）。面板的秒表从它算（胶囊不画计时）
  compacting: false,    // 压缩进行中（分割线只插一次，恢复时补「完成」）
  compactT0: 0,         // 压缩开始时刻（动态秒表）
  compactUsed: 0,       // 压缩开始时的上下文规模（分割线里展示规模用）
  dyn: null,            // 会话页的派生账 { agentsRpl }：子智能体的回放档，任务管理面板的「子智能体」分栏列历史子代理靠它（_hgDyn 惰建，切会话/关 tab 置 null）
  agentModels: null,    // /agent_models 缓存 {类型: 模型名}（Task 起跑时预显示子代理模型；实跑模型以子代理事件 message.model 覆盖）
  agentModelsInvalid: null,   // 其中模型名不在该会话方案模型表里的 {类型: 模型名}（定义文件里写错了，派出去会失败）
  connBySid: null,      // 多方案并存：sid → 这个会话选的方案名（'' = 默认方案）。模型菜单给「当前
                        // 用的是哪一家的哪个模型」打标——同名模型可能好几家都有，光比模型名定不了
                        // （上面的 conn 是 SSE 连接对象，与此无关——别再拿 conn 当方案名用）
  onIdle: null,         // 多方案并存：回合结束后要做的一次性动作（「先压缩再切」：压缩回合结束
                        // 后重试切换）。setBusy(false) 取走并执行，只触发一次
}, Object.fromEntries(Object.keys(_UI.get()).map((k) => [k, _uiKey(k)])));

// <model-pick-rules>
// 多方案并存（用户令）的两条界面判据，纯函数。tests/js/model-menu.test.mjs 按
// 标记切出这一段直接测行为；tests/test_scheme_capacity.py 钉着调用处的源码。

// 常规窗口档位（名义值，单位 K），大档在前。用户令：现在的常规大小是
// 256K / 500K / 1M，标签按这些写。各家报窗口的进位不统一——同是 1M，智谱 / DeepSeek /
// qwen 报 1000000，豆包报 1024000，Kimi 报 1048576；同是 256K，Kimi 报 262144、豆包报
// 256000。只认一种进位就会话卡上出 977K / 1000K / 250K（用户实锤「会话卡不对」）
const _HG_WIN_TIERS = [2000, 1500, 1000, 500, 400, 256, 200, 128];

// 窗口大小写成人看的样子：先归到常规档位（每种进位都认：k×1000、k×1024、k/1000 个
// 二进制 M），档位外的整 M / 整 K 照写（两种进位都认），都不是的取整到 K 或两位小数的 M；
// 0 或读不到返回空串。后端 model_table.window_tag 是同一套规则，改一处必须改另一处
// （tests/js/model-menu.test.mjs 与 tests/test_launch_cfg.py 用同一批样例各钉一遍）
function _hgWinTag(n) {
  n = Math.round(Number(n) || 0);
  if (n <= 0) return '';
  for (const k of _HG_WIN_TIERS) {
    if (n === k * 1000 || n === k * 1024 || n === Math.round(k * 1048576 / 1000)) {
      return k >= 1000 ? (k / 1000) + 'M' : k + 'K';
    }
  }
  if (n % 1048576 === 0) return (n / 1048576) + 'M';
  if (n % 1000000 === 0) return (n / 1000000) + 'M';
  // 1M 以上不是整 M 的：是二进制 0.25M 的整数倍就按二进制 M 写（1310720 → 1.25M），
  // 其余按十进制写两位小数（1050000 → 1.05M）
  if (n >= 1000000) return Number(((n % 262144 === 0 ? n / 1048576 : n / 1000000)).toFixed(2)) + 'M';
  if (n % 1024 === 0) return (n / 1024) + 'K';
  if (n % 1000 === 0) return (n / 1000) + 'K';
  return Math.max(1, Math.round(n / 1000)) + 'K';
}

// 模型名怎么写、怎么认——界面上只认模型名本身，这一处是唯一的还原规则，显示模型名的地方都从这里取。
// 后端把基座实报的模型翻成「供应方/模型名」时，供应方是本工程给 ZCode 建的 provider
// （fc-<方案的标签>，如 fc-90fd8f044d/glm-5.3-flash）：内部记号，用户没给它起过名字。后端翻译层
// 出给界面的已经是模型名本身；这里兜住还会带着它来的几路——读会话库补回来的子代理行、换基座
// 之前落盘的行、换模型那一行的文字。别的斜杠不碰（用户手填的 OpenRouter 式名字
// deepseek/DeepSeek-V3 原样）；只认「fc- + 1~64 个标签字符 + 斜杠、后面还有字」。
const _HG_MODEL_REF = /^fc-([0-9A-Za-z_-]{1,64})\/(?=[^/])/;
function _hgModelParts(ref) {
  const s = String(ref == null ? '' : ref);
  const m = _HG_MODEL_REF.exec(s);
  return m ? { tag: m[1], name: s.slice(m[0].length) } : { tag: '', name: s };
}
// 模型名本身：带着供应方标识的就剥掉，其余原样（空值给空串）
function _hgModelName(ref) {
  return _hgModelParts(ref).name;
}
// 模型名里带着的供应方标识（方案的路由标签）；没有给空串
function _hgModelTag(ref) {
  return _hgModelParts(ref).tag;
}
// 换模型那一行的文字「原模型 → 新模型」：两头各自还原成模型名本身
function _hgModelArrow(text) {
  return String(text == null ? '' : text).split(' → ').map(_hgModelName).join(' → ');
}

// 模型菜单里这一行是不是「当前在用」。菜单一行一行地问，所以要告诉它是哪一行的哪个模型：
//   groups  后端的方案分组 [{name, tag, active, models: [{id}]}]
//   name    这一行所属的方案名；id = 这一行的模型名
//   cur     会话当前模型（带着供应方标识的写法也认）；vendor = 会话选的方案（'' = 没选过 = 默认方案）
// 模型名对得上只是第一步：同名模型可能好几家都有，这时只有「会话用的那一家」的那一行算——
// 会话选了方案就看选的；没选过、可名字里自己带着供应方标识，就按标识里的标签认是哪家
// （分组的 tag 就是它）；都没有看默认方案。只有一家有这个模型时不用看方案。
function _hgModelIsCurrent(groups, name, id, cur, vendor) {
  const ref = _hgModelParts(cur);
  if (!ref.name || id !== ref.name) return false;
  const owners = (groups || []).filter(g => (g.models || []).some(m => m.id === id));
  if (owners.length <= 1) return true;
  const want = vendor || ((owners.find(g => ref.tag && g.tag === ref.tag) || {}).name || '')
    || ((owners.find(g => g.active) || {}).name || '');
  return !!want && name === want;
}

// 「快满了」的预警线（窗口的百分比）：八成。压缩线在窗口的 90%（所有档位一致，用户令；
// 后端 model_table.compact_pct 按窗口换算）——预警要落在它前面才有用。
// 小窗口档位的压缩线被 Claude Code 封顶在「窗口 − 33000」（128K 只压在 74.8%），预警线
// 跟着下移到压缩线下方 5 个点，不然用量在预警亮起之前就被自动压缩归零。
// 会话卡徽章、圆环、胶囊、侧栏详情、容量卡变橙都按它；后端
// model_table.warn_pct 是同一套规则（两边用同一批样例在 tests/js/model-menu.test.mjs 与
// tests/test_launch_cfg.py 各钉一遍）
// base：这个会话的方案自己设的压缩线（窗口的百分之几；没给或不合法 = 90）。方案把阈值
// 设成 75 时压缩线就在 75%，预警线跟着落到 70。圆环 / 胶囊 / 容量卡 / 侧栏详情读
// _HG.compactBase（后端随 /ctx 下发，fx.js 的 _hgCtxPoll 写；切会话时先取会话列表里
// 那一项的），会话卡徽章读列表里那一项自己的
function _hgWarnPct(win, base) {
  win = Number(win) || 0;
  if (!(win > 0)) return 80;
  base = Number(base);
  if (!(base > 0 && base < 100)) base = 90;
  // 压缩线（token，取整）：大窗口档正好在 base，小窗口档是 CLI 的封顶（与 compact_line
  // 同一个上限）。算回百分比时补 1 个 token：线取整后离「窗口的百分之几」差不到 1 个
  // token，不补会无故掉一个点（二进制 1M 的 85% 是 891289.6，线在 891289）——后端同样补
  const line = Math.floor(Math.min(win * base / 100, win - 33000));
  return Math.min(80, Math.max(5, Math.floor((line + 1) / win * 100) - 5));
}

// 会话卡徽章的预警：已用量到了预警线（取整口径与圆环、胶囊一致：百分比先四舍五入再比，
// 不然 79.5%~80% 这一段会话卡不亮而圆环已橙）。used / win 任一读不到（0）都不预警——
// 不制造无依据的标记
function _hgBadgeNear(used, win, base) {
  used = Number(used) || 0;
  win = Number(win) || 0;
  return used > 0 && win > 0 && Math.round(used / win * 100) >= _hgWarnPct(win, base);
}
// </model-pick-rules>

// ---- 抽屉：工具名 → 展示名（用户口径：bash*n read*m grep*x 编辑*y）----
const _H_DRAWER_NAME = {
  Bash: 'Bash', PowerShell: 'Bash',
  Read: 'Read', Grep: 'Grep', Glob: 'Glob',
  Edit: '编辑', MultiEdit: '编辑', NotebookEdit: '编辑',
  Write: '新建', WebSearch: '搜索', WebFetch: '网页',
  Agent: '子代理', Task: '子代理', Skill: '技能',
  TodoWrite: '清单', TodoRead: '清单',
  TaskCreate: '任务', TaskUpdate: '任务', TaskList: '任务', TaskGet: '任务',
};
function _hDrawerName(tool) {
  if (_H_DRAWER_NAME[tool]) return _H_DRAWER_NAME[tool];
  return (tool || '').indexOf('mcp__') === 0
    ? (tool.slice(tool.lastIndexOf('__') + 2) || '工具') : (tool || '工具');
}

// ---- 输入历史（源 useInputHistory.ts：localStorage 按会话分桶，100 条/100 桶 LRU）----
const _HG_HIST_KEY = 'hg-input-history';
function _hgHistRead(scope) {
  if (!scope) return [];
  try {
    const store = JSON.parse(localStorage.getItem(_HG_HIST_KEY) || '{}');
    return Array.isArray(store[scope]) ? store[scope].filter(x => typeof x === 'string') : [];
  } catch(_) { return []; }
}
function _hgHistAppend(scope, text) {
  if (!scope || !text.trim()) return;
  try {
    const store = JSON.parse(localStorage.getItem(_HG_HIST_KEY) || '{}');
    const entries = (Array.isArray(store[scope]) ? store[scope] : []);
    if (entries[entries.length - 1] === text) return;
    delete store[scope];
    store[scope] = [...entries, text].slice(-100);
    const keys = Object.keys(store);
    for (const k of keys.slice(0, Math.max(0, keys.length - 100))) delete store[k];
    localStorage.setItem(_HG_HIST_KEY, JSON.stringify(store));
  } catch(_) {}
}

export { _HARNESS_IMG_EXT, _HG, _H_DENIAL, _H_KIND_COLOR, _H_TOOL_CFG, _UI, _hCfg, _hDrawerName,
  _hgAgentModelFor };
export { _hToolIcon, _hToolIco, _hToolLabel, _harnessMdInstance, _harnessRelTime, _hgBadgeNear, _hgHistAppend,
  _hgHistRead, _hgModelArrow, _hgModelIsCurrent, _hgModelName, _hgModelTag, _hgNormalizeFences, _hgWarnPct, _hgWinTag };
