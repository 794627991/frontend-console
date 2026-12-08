// ============================================================
// Claude Harness 界面化会话 v2.1（微信式多会话 + claudecodeui 抄作业）。
// 与内嵌终端（claude.js connectClaude，ConPTY xterm 保真）平行的另一条
// 通道：后端 src/claude_harness.py spawn `claude -p --input/output-format
// stream-json`，NDJSON 事件原样透传，本文件负责全部渲染与会话管理。
// v2.1 移植清单（源：siteboon/claudecodeui，仅借鉴交互设计，代码重写）：
//   - 工具调用配置注册表（toolConfigs）+ 单行/折叠两种渲染 + 状态徽章
//   - 连续同名工具自动分组折叠（x3 + preview）
//   - Bash 命令行：$ 前缀 + 输出折叠 + 行数提示
//   - 代码块：hljs 高亮 + 语言标签 + 复制按钮（ChatGPT 式）
//   - thinking 折叠展示（流式展开、结束自动收起、计时）
//   - @ 文件引用（触发下拉/键盘选择/高亮 overlay）
//   - 输入历史（↑ 回溯 ↓ 前进，localStorage 按会话分桶）
//   - 图片内联预览 + Lightbox
//   - 活动指示（v2.19：行内胶囊，动词轮换 + 计时，与上下文环并排）
//   - 单行 ```x``` 折叠成 `x`（normalizeInlineCodeFences）
// 设计文档：docs/规范/CLAUDE_CODE_INTEGRATION.md §8.6
// ============================================================

import { ICO16 } from '../core/icons.js';
let _harnessMd = null;
function _harnessMdInstance() {
  if (_harnessMd === null)
    // v2.27.22：linkify 关闭——linkify-it 把裸词当域名（.py/.js 等都是合法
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

// ---- 工具图标（a261：emoji 全数换全站 SVG 图标库；✦ 星符为用户定调的
//      全站约定保留）----
const _H_TOOL_ICO = {
  Read: ICO16.book, Write: ICO16.pencil, Edit: ICO16.pencil, MultiEdit: ICO16.pencil, NotebookEdit: ICO16.note,
  Bash: ICO16.terminal, PowerShell: ICO16.terminal, Grep: ICO16.search, Glob: ICO16.folderOpen,
  WebFetch: ICO16.globe, WebSearch: ICO16.search, Task: '✦', Agent: '✦',   // v3.3.12：机器人 emoji 太丑（用户定调），换中性星符 ✦（文本符号保留）
  TodoWrite: ICO16.note, TodoRead: ICO16.log, AskUserQuestion: ICO16.help,
  mcp__harness__ask_user: ICO16.help,   // v4.0.0-a46：harness 交互提问（归一 V3 配置卡）
  TaskCreate: ICO16.pin, TaskUpdate: ICO16.pin, TaskList: ICO16.pin, TaskGet: ICO16.pin,
  Skill: ICO16.puzzle, EnterPlanMode: ICO16.map, ExitPlanMode: ICO16.map, exit_plan_mode: ICO16.map,
};
function _hToolIco(name) {
  const n = name || '';
  const ico = _H_TOOL_ICO[n] || (n.indexOf('mcp__') === 0 ? ICO16.plug : ICO16.gear);
  // '✦' 等纯文本星符原样返回；SVG 图标包 inline 对齐 span（行头文本基线）
  return ico.charCodeAt(0) === 60   // '<'
    ? '<span style="vertical-align:-2.5px">' + ico + '</span>' : ico;
}
// mcp__server__tool → tool (server)（源 toolConfigs.ts formatToolName；server 名可含 _，取最后一个 __ 切）
function _hToolLabel(name) {
  const n = name || '';
  if (n === 'mcp__harness__ask_user') return '提问';   // a46：中文短名（归一配置卡头部）
  const i = n.indexOf('mcp__') === 0 ? n.lastIndexOf('__') : -1;
  return i > 4 ? `${n.slice(i + 2)} (${n.slice(5, i)})` : n;
}

// ---- 工具调用注册表（源 toolConfigs.ts，vanilla 简化版）----
// mode: 'one-line'（单行）| 'collapsible'（折叠组）| 'hidden'（不渲染 input）
// result: 'hide'（成功时藏）| 'inline'（结果并入折叠组）| 'none'（不渲染结果）

// 2026-12-08（用户实锤「没显示子代理名」）：子代理段头带模型。通用子代理
// （general-purpose / 无定义文件的 Task）的模型经会话 env 下发，面板
// _hgAgentModelsFetch 存进 _HG.agentModelsGeneric；定义文件代理走
// _HG.agentModels[type]（/api/harness/agent_models 扫 ~/.claude/agents 的
// frontmatter）。读的都是 _HG 自身字段——不引 panel（成环）、不引 sessions
// （同因），类型名保留原文 general-purpose / Task。缓存晚到时不回填已渲染
// 的行：下一个子代理行起就有（行是短命对象，不值得为此加重排）。
function _hgAgentModelFor(type) {
  const ty = String(type || '').trim();
  return (_HG.agentModels || {})[ty] ||
    (/general-purpose|^Task$/i.test(ty) ? _HG.agentModelsGeneric : '') || '';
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
  // a49：harness 交互提问——归一 V3 配置卡（kind:'askcard' 分流到
  // tools.js _hgAskCardBuildV3=a42 UI 原件：❓提问+题干摘要头，体=题目+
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
  // v2.39：CLI 新版（2.1.267+）把子代理工具 Task 改名 Agent——此前照抄旧
  // Task 配置时多了 result:'hide'，完成报告被隐藏，主窗口看不到回传摘要
  // （旧 CLI 的 Task 路径正常，用户实锤「另一台电脑完全不一样」）。与 Task
  // 对齐：完成后报告摘要直显、全文收折叠体。
  Agent:     { mode: 'collapsible', kind: 'agent', badge: '子代理', title: _agentTitle, get: i => i.prompt || '' },
  // v2.21：派子代理显性化——紫色「子代理」徽章 + 运行秒表 + 完成后报告
  // 摘要（悬停看更多），报告全文收折叠体（完成有内容自动走 renderOneToolResult）
  Task:      { mode: 'collapsible', kind: 'agent', badge: '子代理', title: _agentTitle, get: i => i.prompt || '' },
  // a84（用户实锤「SendMessage 渲染成裸 JSON」）：续派行=子代理同款单行卡
  //（kind:'agent' 走 _hgAgentRowBuild；描述在 tools.js hgToolCard 合成自
  // message 首行——档案 desc 同源，目录/卡片/窗格三处一致）。此前落 Default
  // 配置=JSON.stringify 截 80 字符裸串
  SendMessage: { mode: 'collapsible', kind: 'agent', badge: '子代理',
    title: i => ['续派', String(i.message || '').split('\n')[0].trim().slice(0, 60)].filter(Boolean).join(' · ') || '子代理续派',
    get: i => String(i.message || '') },
  // a92S（用户实锤「{} 卡」）：ZCode 会话消息工具族——ListAgents 列 peer
  // 会话（入参恒空，此前落 Default=JSON.stringify({})={} 卡）；结果正文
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
      // a92S：空入参不渲染成 '{}' 裸串（未注册的无参工具=标题只有工具名）
      if (!i || !Object.keys(i).length) return '';
      try { return JSON.stringify(i).slice(0, 80); } catch(_) { return ''; }
    }, get: i => { if (!i || !Object.keys(i).length) return ''; try { return JSON.stringify(i, null, 2); } catch(_) { return String(i); } } },
};
function _hCfg(name) {
  if (_H_TOOL_CFG[name]) return _H_TOOL_CFG[name];
  // a263（用户实锤：MCP 工具行显示截断的入参 JSON 很难看）——未注册的
  // mcp__server__tool 标题改用工具名（mcp__serial__send_burst →
  // 「serial · send_burst」），入参摘要不再当标题（点开卡片看完整入参，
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

// ---- 多模态标记（v2.20）：描边眼睛 SVG。emoji 👁 随系统字形走，用户嫌丑；
// SVG 跟随文字色（currentColor），尺寸/粗细可控。 ----
const _HG_EYE = '<svg class="hg-eye" viewBox="0 0 24 24" aria-hidden="true">' +
  '<path d="M2.2 12S6 5.6 12 5.6 21.8 12 21.8 12 18 18.4 12 18.4 2.2 12 2.2 12z"/>' +
  '<circle cx="12" cy="12" r="3.1"/></svg>';

// ---- 组件状态 ----
const _HG = {
  conn: null, sid: null, dirty: false,
  model: null, models: null,
  // v4.1：后端权威窗口（/ctx 的 window，含 settings.json 的
  // CLAUDE_CODE_MAX_CONTEXT_TOKENS）——网关实报缺失时前端画环以它为准，
  // 不再按模型名里的 [1m] 猜（切过 API 后会残留）。
  // **按 sid 存**：窗口是会话属性，全局单值会把 A 会话的 1M 带给 B 会话
  ctxWinBy: {},
  // v4.1：坏数据判据阈值（模型真实能力，max(settings, 网关实报)）。与显示
  // 分母解耦——settings 配 500K 而模型实为 1M 时，500K~1M 的合法用量不能
  // 被当成坏数据丢弃/归零。按 sid 存，切会话不串味
  ctxBadMaxBy: {},
  // v4.1：/ctx 亲自回报的会话模型名（配置名，routes.py 的 s.model or default）。
  // 恢复路径的归属判据用它，不用 sessions 列表里的 s.model——列表会被
  // refreshSessions 与 set_model 的时序并发读到旧值（sync_meta 在 POST 之后），
  // 陈旧值会把同一模型判成 mismatch 假清 0。按 sid 存
  modelBySid: {},
  skills: null,
  sessions: [],
  seq: 0,
  epoch: null,          // v3.0：日志代际水位（/rewind 换代即失效，SSE/轮询双通道校验）
  lastFrameAt: 0,       // v3.0：最近一帧（含 ka 心跳）到达时刻——20s 无帧看门狗强制重连
  proj: null,           // v3.1：前端事件投影（23-reducer 维护，进程面板/回合摘要的状态源）
  cacheWarm: {},        // v3.1：keep-warm 延迟销毁定时器（sid -> timer，切回即取消）
  cwd: null,            // v2.7：项目目录（新会话 cwd；null=默认 ~）
  perm: 'auto',         // v2.20：权限模式 auto|confirm（新会话 connect 带上）
  thinkLv: null,        // v2.20：思考等级 null|low|medium|high|max（勿与 think 思考段混淆）
  cache: {},            // sid -> {html, seq}（气泡快照）
  busy: false, alive: false,
  atts: [],
  pop: null,            // 'skill' | 'model' | 'file' | null
  rowById: {},          // tool_use_id -> 工具行 DOM（挂结果用；批4：subRows/subBlk 随段退役删除）
  uidN: 0,              // 无 id tool_use 的兜底计数
  run: null,            // 当前同名工具 run {name, head, rows, pending}（源 toolGrouping：run≥2 折叠）
  think: null,          // 当前活动思考段 {seg, grp}（v2.18：分段条目制）
  grp: null,            // 当前消息组（v2.18：抽屉随组走，替代 drawer/drawerThink 单例）
  asstText: false,      // 本轮 AI 是否已输出文本（占位动画/思考组头判据）
  histNav: null,        // 输入历史导航 {history, index, draft, recalled}
  mention: null,        // @ 引用状态 {at, files, sel}
  HIST_PAGE: 50,        // v2.24 多段式历史：每段渲染条数（大会话 DOM 瘦身，懒抽屉后再砍一档）
  lastTs: 0,            // v2.24.5 微信式时间条：上一条时间（>5min 才插新条）
  // v3.2.10（用户定调「绝对不允许封顶」）：HIST_CAP 置 Infinity——任何会话
  // 都可完整翻阅到第一条。DOM 防爆不靠封顶，靠三件套：回合默认折叠（头+
  // 结论行）+ 工具/思考懒抽屉（点开才渲染）+ 上滑渐进加载（不翻不载）；
  // 回合间快速定位走左缘回合导航轨（hg-rail，ZCode ConversationTurnNavigator
  // 同款——刻度悬停预览、点击跳转、未渲染回合先扩窗再定位）
  HIST_CAP: Infinity,
  histAll: null,        // 当前会话全量 transcript 行（多段渲染源）
  histStart: 0,         // 已渲染起点 index（0=全量）
  histLive: false,      // v2.35.2：histAll 是否经窗口渲染建立 DOM 对应（快照恢复的懒填不算——滚动扩收的放行门）
  archivedTurns: 0,     // v3.5.61：主窗口已归档轮数（归档提示文案用，切会话清零重算）
  hold: false,          // v3.5.123：大回合保活旗——后台子代理在飞时后端发 turn_hold，
                        // busy 保持工作中（中间 result 不落 busy），turn_complete 清
  holdRes: null,        // v3.5.130：hold 期中间 result 帧存档（真收尾 turn_complete
                        // 补收尾序列用：冻结工时/中断标记/ctx 环数据）
  histBuilding: false,  // v3.2.13：原子渲染（游离缓冲）进行中——isConnected 判据的缓冲期豁免（grpEnsure/_tlPlace/_tlExpFlush）
  activity: null,       // 活动指示 {start, verbTimer, tickTimer}
  actStart: 0,
  echoFast: null,       // 已退役（纯 ZCode 式无乐观渲染）——字段保留防旧快照读取炸
  queues: {},           // v2.20：消息排队 sid -> [{text, images, files}]
  qTimer: null,         // 排队泵去抖 timer
  compacting: false,    // v2.20：压缩进行中（分割线只插一次，恢复时补「完成」）
  compactT0: 0,         // 压缩开始时刻（动态秒表）
  compactUsed: 0,       // 压缩开始时的上下文规模（分割线里展示规模用）
  compactTimer: null,   // 秒表 tick
  dyn: null,            // v2.32 右侧面板派生态 {acts,turns,turnN,turnTools,todoSeen,todoRowId}（_hgDyn 惰建，切会话/关 tab 置 null）
  initN: 0,             // v2.35：本 SSE 流已见的 system/init 数——第 2 个起=CLI 自发新回合（后台任务通知/协作回传），前端即时亮运行态
  agentModels: null,    // v2.35：/agent_models 缓存 {类型: 模型名}（Task 起跑时预显示子代理模型；实跑模型以子代理事件 message.model 覆盖）
  peerNames: {},        // v2.37（P1-F①）：task_id/原始名 → 友好名映射（task_started 的 subagent_type 翻译；协作行显示用，完整 id 收 title）
  tasks: null,          // v3.5.22：后台任务档案 tid→{desc,t0,done,doneAt,err,cancelled,result,el}
                        // 与 agents 彻底分离（后台 shell 无转写，不进子代理体系）
  peerSent: null,       // v2.39：SendMessage tool_use_id → to 映射（task_notification 按 tool_use_id 反查原转交线名，修回传气泡配不上线）
  scheme: '',           // v3.5.98：当前激活 API 方案名（refreshSessions 刷新；会话卡对比标注 ⇄ 异方案）
  schemeWindow: 0,      // v4.1.0-a608：当前方案窗口 tokens——异方案标注只在「会话窗口更大」时标红
                        // 多方案并存（2026-12-06 用户令）：会话卡徽章不再对比「当前方案」——窗口是
                        // 每个会话自己的模型的属性，预警改成「已用量接近窗口」。这两个字段仍随后端
                        // 下发保留（/sessions 的 scheme / schemeWindow），只是徽章不再读
  connBySid: null,      // 多方案并存：sid → 这个会话选的方案名（'' = 默认方案）。模型菜单给「当前
                        // 用的是哪一家的哪个模型」打标——同名模型可能好几家都有，光比模型名定不了
                        // （上面的 conn 是 SSE 连接对象，与此无关——别再拿 conn 当方案名用）
  vendor: '',           // 多方案并存：当前面板会话选的方案名（'' = 默认方案）。新会话还没建时
                        // = 在模型菜单里为它选的方案，ensureSession 建会话时带上
  onIdle: null,         // 多方案并存：回合结束后要做的一次性动作（「先压缩再切」：压缩回合结束
                        // 后重试切换）。setBusy(false) 取走并执行，只触发一次
  compactBase: 90,      // 当前面板会话的方案自己设的压缩线（窗口的百分之几；没设 = 90）。
                        // 预警线（_hgWarnPct）跟着它走。后端随 /ctx 的 compactPct 下发
                        // （fx.js 的 _hgCtxPoll 写），切会话时先取会话列表里那一项的
  modelSeq: 0,          // 切模型的请求序号（chatctl.js 的 applyModel）：回调只认最后一次
};

// <model-pick-rules>
// 多方案并存（2026-12-06 用户令）的两条界面判据，纯函数。tests/js/model-menu.test.mjs 按
// 标记切出这一段直接测行为；tests/test_scheme_capacity.py 钉着调用处的源码。

// 常规窗口档位（名义值，单位 K），大档在前。用户令（2026-12-06）：现在的常规大小是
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

// 模型菜单里这一行是不是「当前在用」。菜单一行一行地问，所以要告诉它是哪一行的哪个模型：
//   groups  后端的方案分组 [{name, active, models: [{id}]}]
//   name    这一行所属的方案名；id = 这一行的模型名
//   cur     会话当前模型；vendor = 会话选的方案（'' = 没选过 = 默认方案）
// 模型名对得上只是第一步：同名模型可能好几家都有，这时只有「会话用的那一家」的那一行算——
// 会话选了方案就看选的，没选过就看默认方案。只有一家有这个模型时不用看方案。
function _hgModelIsCurrent(groups, name, id, cur, vendor) {
  if (!cur || id !== cur) return false;
  const owners = (groups || []).filter(g => (g.models || []).some(m => m.id === id));
  if (owners.length <= 1) return true;
  const want = vendor || ((owners.find(g => g.active) || {}).name || '');
  return !!want && name === want;
}

// 「快满了」的预警线（窗口的百分比）：八成。压缩线在窗口的 90%（所有档位一致，用户令
// 2026-12-06；后端 model_table.compact_pct 按窗口换算）——预警要落在它前面才有用。
// 小窗口档位的压缩线被 Claude Code 封顶在「窗口 − 33000」（128K 只压在 74.8%），预警线
// 跟着下移到压缩线下方 5 个点，不然用量在预警亮起之前就被自动压缩归零（对抗审计
// 2026-12-06）。会话卡徽章、圆环、胶囊、侧栏详情、容量卡变橙都按它；后端
// model_table.warn_pct 是同一套规则（两边用同一批样例在 tests/js/model-menu.test.mjs 与
// tests/test_launch_cfg.py 各钉一遍）
// base：这个会话的方案自己设的压缩线（窗口的百分之几；没给或不合法 = 90）。方案把阈值
// 设成 75 时压缩线就在 75%，预警线跟着落到 70（收尾审计 2026-12-06：对抗审计只修了
// 默认这一档）。圆环 / 胶囊 / 容量卡 / 侧栏详情读 _HG.compactBase（后端随 /ctx 下发，
// fx.js 的 _hgCtxPoll 写；切会话时先取会话列表里那一项的），会话卡徽章读列表里那一项
// 自己的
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

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { _HARNESS_IMG_EXT, _HG, _HG_EYE, _H_DENIAL, _H_KIND_COLOR, _H_TOOL_CFG, _hCfg, _hDrawerName, _hgAgentModelFor };
export { _hToolIco, _hToolLabel, _harnessMdInstance, _harnessRelTime, _hgBadgeNear, _hgHistAppend,
  _hgHistRead, _hgModelIsCurrent, _hgNormalizeFences, _hgWarnPct, _hgWinTag };
