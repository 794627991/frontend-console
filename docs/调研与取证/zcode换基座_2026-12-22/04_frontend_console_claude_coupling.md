# 04 · frontend-console 对 Claude CLI 的耦合面盘点与换基座改造地图

> 只读调研，2026-12-22。对象：`D:\AI_PROJECT\frontend-console`（`src/harness/` 44 文件 29,144 行 + `src/eventlog/` 8 文件 1,983 行 + 前端 `web/js/harness/` 约 19,979 行）。
> ZCode 侧只核对了与本报告结论直接相关的几处（见第 7 节），深度以 ZCode 侧专项报告为准。
> 行号均为本次调研时的 `git status` 工作区现状；未读逐行，大文件按 docstring、入口、关键词命中定位。
> 注意：工作区里有并行会话的未提交改动（`session.py` / `routes.py` / `transcript.py` / `v4feed.py` / `v4rebuild.py` / `main.js` / `subpane.js` 等，修改时间 23:11-23:14），本调研未触碰任何文件，行号以含这些改动的工作区为准。

---

## 0. 一页结论

1. **本工程的投影层本来就是 ZCode 的移植件。** `v4proto.py`（docstring 2-13 行）、`v4feed.py`（2-25）、`v4hub.py`、`v4rebuild.py`、`subagent_projection.py` / `subagent_readmodel.py` / `subagent_watch.py`、`eventlog/types.py`（33-36「对照 ZCode SessionEventType」）、前端 `v4proto.js` / `v4store.js` 全部自述「对照 ZCode xxx.ts」「用户拍板『全盘抄 ZCode，不要自己造轮子』」。**真正建在 Claude 形态上的只有「怎么起进程、怎么读它吐的帧、怎么刮它落的盘」三件事。**
2. **前端不消费任何 Claude 原始事件。** `web/js/harness/` 里没有一处 `kind==='event'` / `cli_stream` / `stream_event` / `parent_tool_use_id` 的消费点，唯一数据面是 SSE `/api/harness/v4/stream`（`v4store.js:116`）与 `/api/harness/v4/older`（`v4store.js:346`）。前端的 Claude 语义只剩「工具名表、斜杠命令表、接口路径、`mcp__服务器__工具` 命名、usage 字段名」这类浅层映射。唯一一处字段形态依赖是 `fx.js:203-231` 的容量环：它借 Claude 的 usage 字段名（`input_tokens` / `cache_read_input_tokens` / `modelUsage[].contextWindow`）当内部适配形状，值其实来自后端自有的 `/api/harness/ctx`（`fx.js:364-367` 是唯一调用方）。
3. **最硬的不是协议，是盘。** 转写 `~/.claude/projects/*.jsonl` 是全工程的「第二真源」：历史重建、回滚、救援、容量读数、peer 回传、子代理三源——约 5,100 行代码靠扫 jsonl 文件。ZCode 会话库是 SQLite 且文档明说表结构不是稳定 API（`06-sessions.md:28`），这一组**没有翻译层可做，只能换数据源**。
4. **ZCode 有两条进程面**：`--prompt --output-format stream-json`（一次一进程的 NDJSON，源码注释自称「CLI 私有输出格式」）与 `app-server --stdio`（长驻子进程，stdout 是严格 ZCode Protocol NDJSON 帧，v4 主题帧同管道复用）。后者才与 Claude 的双向 stream-json 对位。
5. **推荐路线：A′（app-server 协议子进程 + 保留现有 v4 投影管线）**。保留量最大（后端约 34% 零改 + 轻耦合件只需改入口；前端约 95% 不动数据面），且 jsonl 这块最硬的耦合「由构造消失」。路线 B（前端直接吃 ZCode 服务）长期最薄，但等于换 UI 底座，工期约为 A′ 的 2-3 倍。

---

## 1. 耦合面规模

| 档位 | 文件数 | 行数 | 占比 | 说明 |
|---|---|---|---|---|---|
| 基座无关 | 23 | 9,777 | 34% | 投影协议/枢纽、任务板、MCP、AI 浏览器、截图、生命周期 |
| 轻耦合 | 10 | 5,984 | 21% | 归入此档的大文件只有一小段要动（见第 2 节「实际要动」列） |
| 强耦合 | 15 | 13,383 | 46% | 核心逻辑建在 Claude 进程形态 / jsonl / env 键上 |
| 合计 | 48 | 29,144 | 100% | |

harness 域之外另有约 3,800 行与之配套（`net/proxy.py` 1,834、`net/proxy_core.py` 1,505、`res/catalog.py` 422、`lanzi/gateway.py` 84）以及 `doc/doc_tools.py`、`build.py`、组装根的零散引用，见第 4 节。

关键词命中（`src/harness`，含注释）：`claude` 344 次/28 文件、`.claude` 101 次/18 文件、`jsonl` 127 次/12 文件、`ANTHROPIC` 81 次/8 文件、`--settings` 10 次/2 文件、`--resume` 12 次/3 文件、`stream-json` 8 次/4 文件。`control_request` / `control_response` / `canUseTool`：**0 命中**——本工程不使用任何控制协议。

---

## 2. `src/harness/` 逐文件职责表

档位：○ 基座无关 / ◐ 轻耦合 / ● 强耦合。「实际要动」只对 ◐ 档有意义。

| 文件 | 行 | 职责 | 档 | 关键耦合点（文件:行） |
|---|---|---|---|---|
| `session.py` | 3045 | `HarnessSession`：进程生命周期、stdin 发送、输入账本与泵、读线程事件层、容量判定、peer 注册 | ● | `start()` 406-549；stdin 写 1085-1093；`_reader_loop` 2017-2204；init/adopt 2367-2391；stream 2401-2438；ctx 读数 2900-3045；peer 1857-1969、2755-2806 |
| `routes.py` | 2887 | `/api/harness/*` 34 条路由 + 回滚/救援/恢复/子代理解析 | ● | `_jsonl_path_for` 247-250；`_rewind_*` 328-546；`/rescue` 562-766；`/rewind` 766-832；`/recover*` 2002-2160；`_agent_defs` 2445-2451；`/mcp_list` 2186 |
| `v4feed.py` | 2074 | `V4Feed`：信封事件 → 行 delta 归约 + delta log + 订阅帧 | ◐ | 仅三处碰 Claude 帧：`_reduce_cli` 1109-1234、`_stream_step` 1349-1368、`feed_jsonl_line` 1624-1765；usage 口径 173-251。实际要动约 600 行 |
| `ai_browser.py` | 1991 | AI 浏览器蓝图 `/api/ai_browser/*`（CDP） | ○ | 零耦合；`:140` 读的 `claude_worker.json` 只是 worker 端口档案的文件名 |
| `mcp_server.py` | 1987 | stdio MCP server `serial-console-pro`：串口/SSH/日志/文档/浏览器工具 | ○ | 标准 MCP stdio（主循环 1872-1985，`_TOOLS` 1195-1710）；docstring 15-24 是 Claude 配置示例，代码不依赖 |
| `claude_default.py` | 1626 | 铺设 `~/.claude/settings.json`、statusline、自注册 MCP、方案表存取与切换 | ● | `_claude_dir` 59-68；模板 73-113；`provision_defaults` 263-365；`_register_self_mcp` 365-466；`_preaccept_onboarding` 527-557；方案表 769-870、1208-1297 |
| `skills_repo.py` | 1604 | skills.sh 适配、安装/卸载/禁用、离线包、汉化缓存 | ◐ | `_SKILLS_DIR` 39、`_RAW_PATHS` 450、安装 826（三处 `~/.claude/skills`）；UA 伪装 38。实际要动 <10 行 |
| `team_routes.py` | 1390 | Agent Teams HTTP 面：`/call /poll /overview /roster /direct /mode` | ◐ | `_start_member` 400-424（`HarnessSession(...).start()`）；其余是任务板业务 |
| `transcript.py` | 1240 | jsonl → 回放气泡行；子代理三源转写解析；痕迹/回滚标记 | ● | `transcript_for` 253-742；`_subagent_rows_from_jsonl` 791-949；三源候选 951-974 |
| `subagent_projection.py` | 709 | 子代理冷查询投影（纯函数） | ● | docstring 17-30 钉死 Claude 落盘事实形态：`Agent/Task/SendMessage` tool_use、ACK 文本、task-notification XML、`agent-<id>.meta.json` |
| `claude_setup.py` | 702 | Win 运行时安装：npm 装 `@anthropic-ai/claude-code`、shim、PATH | ● | `_claude_pkg_dir` 128-143；`_npm_install_global` 378-460；`_make_npm_shims` 577-613；`_verify_claude_runs` 659-676 |
| `ai_providers.py` | 672 | 供应商模板、密钥验证、模型探测、一键配好 | ● | `PROVIDERS` 51-125（全是 Anthropic 兼容端点）；`plan_env` 208-241；UA 274；`verify` 314-354（POST `/v1/messages`） |
| `devtools_cdp.py` | 665 | CDP 直连客户端 + 9222 闸门 | ○ | 零耦合 |
| `ai_browser_refs.py` | 658 | 页面快照与可操作性引擎 | ○ | 零耦合 |
| `v4rebuild.py` | 635 | 主投影冷建：日志重放 + jsonl 合成 | ● | `rebuild_main` 138-156；`_Synth`/`synthesize_history` 420-625（从 `transcript_for` 的行合成信封） |
| `v4hub.py` | 625 | 主/子 feed 注册中心、冷建、watcher 挂接桥 | ○ | 不直接碰 Claude；hydrate 路径由调用方给（373-402） |
| `team/service.py` | 481 | 任务板服务层 | ○ | — |
| `model_table.py` | 441 | 方案模型表纯函数 | ● | `SLOT_KEYS` 27-30（`ANTHROPIC_*_MODEL`）；`WINDOW_KEYS` 31；`CLI_WINDOW_MAX` 39；`[1M]` 后缀 43-48 |
| `v4proto.py` | 408 | v4 行模型 + 封闭五操作 + apply/coalesce | ○ | ZCode `zcode-protocol-v4` 的移植（docstring 4-13） |
| `snip.py` | 404 | 内置截图+标注 | ○ | — |
| `subagent_readmodel.py` | 372 | 子代理冷查询读模型（IO 层） | ● | projects 根 86-87；meta 扫描 118-148；三源候选 150-165 |
| `ask_mcp.py` | 338 | 每会话 MCP server：`ask_user` + 团队工具 | ○ | 标准 MCP；身份靠 env `HARNESS_SID/PERM/TEAM_ROLE`（43-47） |
| `team/roster.py` | 329 | 编队岗位表推导 | ○ | — |
| `launch_cfg.py` | 324 | 方案模型表 → 会话启动配置（`--settings` 覆盖文件） | ● | `launch_env` 226-276；`resolve_route` 288-308；`/r/<标签>` 52 |
| `subagent_watch.py` | 318 | 子代理转写 watcher | ● | 扫描循环 221-310（subagents 257-270、Temp tasks 283-305） |
| `team/mcp.py` | 279 | 团队工具定义/裁剪 | ○ | — |
| `team/store.py` | 273 | 任务板落盘 | ○ | — |
| `skills_routes.py` | 268 | `/api/skills/*` + `/api/claude/version` | ◐ | `:239-257` 跑 `claude --version`；其余路由无关 |
| `team/types.py` | 254 | 任务板数据类型 | ○ | — |
| `bridges.py` | 228 | 会话引导词（ask / confirm / AI 浏览器 / 团队）与指纹 | ◐ | 工具全名 `mcp__harness__ask_user` 19-30、`mcp__serial-console-pro__browser_*` 70-75、`mcp__harness__team_*` 123；confirm 文案里的工具名 43-47 |
| `claude_sessions.py` | 196 | 会话导出（jsonl → 行）+ 技能清单 | ● | `_projects_dir` 14-15；`export_session_transcript` 74-144；`list_skills` 150-172 |
| `team/marks.py` | 182 | 团队两张卡的持久记录 | ○ | — |
| `version.py` | 178 | harness 自身版本（git/盖章） | ○ | 与 Claude 二进制版本无关 |
| `team/graph.py` | 174 | 任务板依赖图推导 | ○ | — |
| `claude_conn.py` | 170 | claude 可执行解析、信任位、ConPTY | ● | `_resolve_claude_exe` 59-126；`_trust_workspace` 140-170（写 `~/.claude.json`）。`_get_pty` 20-30 被 term 域复用，与基座无关 |
| `lifecycle.py` | 147 | 闲置回收 GC、按 sid 复活、watcher 启动 | ○ | — |
| `team/archetypes.py` | 123 | 成员原型：身份说明 + 硬禁工具 | ◐ | `disallowed_tools` 116（给 `--disallowedTools`，工具名是 Claude 的） |
| `snip_routes.py` | 120 | `/api/snip/*` | ○ | — |
| `proc_tree.py` | 118 | 按进程树认「哪个会话在调 MCP」 | ◐ | 前提是「MCP 进程 ← CLI 进程 ← 会话」的父子链（docstring 2-8） |
| `meta.py` | 114 | 会话元数据持久化 | ○ | — |
| `plugin.py` | 108 | 三个插件声明 + `EXPORTS` | ◐ | 插件名/蓝图名带 `claude_*`（55-108），只是改名 |
| `mcp_routes.py` | 90 | `/api/ai/mcp_info`、`mcp_report` | ○ | — |
| `askmcp.py` | 71 | 写每会话 `--mcp-config` 文件 | ◐ | 16-61（标准 `mcpServers` JSON）；64-71 拼 `--allowedTools` 用的 `mcp__harness__*` |
| `models.py` | 46 | 可选模型列表 | ● | 23-40 读 `~/.claude/settings.json` 的 `ANTHROPIC_*` |
| `consts.py` | 46 | 常量与单例 | ○ | — |
| `team/__init__.py` / `__init__.py` | 34 | 说明 | ○ | — |

配套的 `src/eventlog/`（1,983 行：`log.py` 86、`store.py` 471、`journal.py` 269、`types.py` 183、`truncate.py` 108、`ui_routes.py` 815）：harness 自有事件日志与信封，**基座无关**；唯一的 Claude 痕迹是 `types.py:43` 的 `CLI_STREAM`（data 里放原始 NDJSON）。

---

## 3. 耦合点清单

### a) 进程启动与 CLI 参数（`session.py`）

| 项 | 位置 | 内容 |
|---|---|---|
| 可执行解析 | `session.py:414` → `claude_conn.py:59-126` | `SERIAL_CLAUDE_EXE` → `offline_runtime/claude` → `which claude.exe` → npm 包内 `bin/claude.exe` → `.cmd` shim 中转 |
| argv | `session.py:418-423` | `-p --input-format stream-json --output-format stream-json --verbose --include-partial-messages --permission-mode auto` |
| MCP 挂载 | `session.py:443-450` | `--mcp-config <harness_ask/<sid16>.json>`（`askmcp.py:16-61` 写）+ `--allowedTools mcp__harness__ask_user,mcp__harness__team_*` |
| 系统提示 | `session.py:451-461, 480-481` | `--append-system-prompt` = 语言铁律 + token 规则 + 团队身份 + ask/confirm/AI 浏览器引导（`bridges.py`）；指纹 `bridge_fp` 变了就 kill+resume 热更（988-995） |
| 配置覆盖 | `session.py:463-474, 385-403, 551-562` | `--settings <STATE_DIR>/harness_ask/<sid16>_launch.json`，内容 `{"env": launch_env(...)}`；start 覆写、kill 删、崩溃残留由 `sweep_launch_files` 38-65 清 |
| 硬禁工具 | `session.py:477-479` | `--disallowedTools`（团队成员按原型） |
| 寻址名 | `session.py:482-483` | `--name`（peer 网络） |
| 续上下文 | `session.py:484-486` | `--resume <session_id>`（仅复活时带） |
| 模型 | `session.py:487-492` | `--model`，argv 剥 `[1M]` 后缀、`self.model` 保留全名 |
| env | `session.py:493-504` | `CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1`、`MAX_THINKING_TOKENS`（low/medium/high/max → 4096/10240/20480/31999） |
| 信任位 | `session.py:505` → `claude_conn.py:140-170` | 写 `~/.claude.json` 的 `projects[cwd].hasTrustDialogAccepted=true` |
| 起进程 | `session.py:514-520` | `subprocess.Popen(argv, cwd, env, stdin/stdout/stderr=PIPE, CREATE_NO_WINDOW)` |
| 发消息 | `session.py:1054-1093` | stdin 写一行 `{"type":"user","message":{"role":"user","content":[image base64 块, text]}}`；busy 置位在锁内、写在锁外 |
| 中断 | `session.py:1141-1162` | **= kill 进程**（注释：「claude 中断语义无 stdin 通道」），下次发送 `--resume` 复活 |
| 回收/复活 | `session.py:564-609, 716-739` | 闲置 15 分钟杀（`consts.py:14`）；`revive_if_dead` |
| 超窗续命 | `session.py:856-925` | 导出旧会话文本（`claude_sessions.export_session_transcript`）→ 开新 session → 旧 id 入 `lineage` |

### b) `~/.claude` 文件系统依赖（全库）

| 路径 | 读/写 | 位置 | 用途 |
|---|---|---|---|
| `~/.claude/settings.json` | 读 | `session.py:2524, 3020-3029`；`models.py:23-40`；`routes.py:2676-2700`（`_llm_translate_batch`） | 窗口键 `CLAUDE_CODE_MAX_CONTEXT_TOKENS/AUTO_COMPACT_WINDOW`、`ANTHROPIC_*` 模型、翻译用的端点 |
| | 读改写 | `claude_default.py:248-262, 284, 449`；`net/proxy.py:133-208`（`BaseUrlManager` 只动 `env.ANTHROPIC_BASE_URL`）；`claude_default.py:1208-1297`（切方案整份写回） | 默认方案真源 |
| `~/.claude.json` | 读改写 | `claude_conn.py:153-168`（信任位）；`claude_default.py:401-447, 482-499`（`mcpServers`）；`claude_default.py:534-557`（onboarding 确认位） | MCP 条目、免确认 |
| `~/.claude/sessions/<pid>.json` | 读/删 | `session.py:2755-2806`（`_peer_reg_path` / `_cleanup_peer_reg`，按 `sessionId`/`pid` 匹配） | 杀进程后摘 peer 注册，防幽灵会话 |
| `~/.claude/projects/*/<sid>.jsonl` | 读 | `transcript.py:272`；`claude_sessions.py:14-15, 83`；`session.py:1881-1882, 2918-2919`；`routes.py:247-250, 1177-1178, 1685-1686, 1828-1832, 2124-2131`；`subagent_readmodel.py:86-87, 112` | 主转写：回放、导出、ctx 读数、peer 回传、回滚、恢复 |
| | **写（改写文件）** | `routes.py:549`（`_rewind_write`）；`/rewind` 766-832、`/rescue` 562-766 | 回滚=截断/重排 jsonl 行后原子替换 |
| `~/.claude/projects/<proj>/<sid>/subagents/agent-<id>.jsonl` + `.meta.json` | 读 | `transcript.py:970-973`；`subagent_readmodel.py:118-148, 162`；`subagent_watch.py:257-270`；`routes.py:1189-1196` | 子代理转写源③、父子链接 |
| `~/.claude/projects/<proj>/<agentId>.jsonl` | 读 | `transcript.py:962-963` | 子代理转写源①（旧版 CLI） |
| `%LOCALAPPDATA%\Temp\claude\<proj>\<sid>\tasks\<id>.output` | 读（mtime/内容） | `transcript.py:964-969`；`subagent_readmodel.py:154-159`；`subagent_watch.py:283-305`；`session.py:1689-1704`（`_bg_alive_probe`） | 子代理转写源②（2.1.267+）、后台活性 |
| `~/.claude/skills/<s>/SKILL.md` | 读 | `claude_sessions.py:155`；`skills_repo.py:39, 450` | 技能清单、安装目标 |
| `<cwd>/.claude/skills` | 读 | `claude_sessions.py:157` | 项目级技能 |
| `~/.claude/plugins/*/skills/*/SKILL.md` | 读 | `claude_sessions.py:158, 166` | 插件技能 |
| `~/.claude/agents/*.md` | 读 | `routes.py:2445-2451`（`_agent_defs`）→ `/agent_models` 2487、`/agent_model_fix` 2560 | 子代理定义的 frontmatter `model` |
| `~/.claude/statusline.py` | 写 | `claude_default.py:67-68, 116-193, 275-281` | Claude TUI 状态栏 |
| 工具目录 `offline_runtime/claude/` | 读 | `claude_conn.py:43-56`；`claude_setup.py:128-143` | 随包的那份 CLI |
| harness 域外 | 写 | `doc/doc_tools.py:485`（内置技能同步到 `~/.claude/skills`）；`main.py:674-675`（启动即自注册 MCP） | — |

### c) stream-json 事件协议消费

读线程 `session.py:2017-2204` 是唯一的帧入口；之后经 `emit()`（2467-2478，`kind:"event", data:<原始帧>` → `eventlog` 盖章 → `v4hub.v4_ingest_main`）进投影。

| Claude 帧 / 字段 | 消费位置 |
|---|---|
| `system/init`（`session_id`） | `session.py:2051-2052, 2367-2383`（认会话号；第 2 个 init 起 = CLI 自发回合，补置 busy） |
| `system/thinking_tokens` | `session.py:2041-2042`（丢弃） |
| `system/status compacting` | `session.py:1985-1986`（ctx 读数归零）；`v4feed.py:1196-1197`（进 A 区 state） |
| `system/task_started` / `task_notification`（`tool_use_id, task_id, subagent_type, is_backgrounded, description, owned_by_subagent, parent_task_id`） | `session.py:2115-2120 → _emit_task_mirror 1501-1660`（合成 `subagent_started/subagent_result/bg_shell_started` 镜像事件） |
| `stream_event`（`message_start / content_block_start / content_block_delta.delta.{text,thinking} / content_block_stop / ping`） | `session.py:2401-2438`（按 50ms 窗攒）→ `v4feed.py:1331-1391`（`stream/_stream_step/_stream_flush`，只推进投影不进日志） |
| `assistant`（`message.content[].{text,thinking,tool_use{id,name,input}}`、`message.model`、`message.usage`、`parent_tool_use_id`） | `session.py:2097-2111, 2454-2465`（timing）；`v4feed.py:1115-1120, 1236-1291`；`v4feed.py:1034-1050`（`_is_sub_mirror`） |
| `user`（`message.content[].tool_result{tool_use_id,content,is_error}`、`isMeta`、`<task-notification>` 文本） | `session.py:2084-2096, 805-824`；`v4feed.py:1121-1190`（ACK 文本判据 `is_bg_ack` 90、SendMessage 续派 1164-1167、ask_user 回答美化 1173-1182） |
| `result`（`is_error, duration_ms, usage, modelUsage[].contextWindow, ttft_ms, ttft_stream_ms`） | `session.py:2067-2083, 2123-2153`（busy 回落 / hold / turn_complete）；`v4feed.py:1204-1233`；`_settle_result_usage` 194-251 |
| 子代理判据 | `parent_tool_use_id` / `isSidechain` / `isMeta` / `owned_by_subagent` / `agent_id`：`session.py:767, 808, 1508, 1988, 2405`；`v4feed.py:1112` |
| usage 口径 | 单次请求输入侧 = `input_tokens + cache_read_input_tokens + cache_creation_input_tokens`（`v4feed.py:173-187`）；`result.usage` 是整回合累加不得当「当前已用」（`v4feed.py:201-208`） |
| stderr | `session.py:2216-2238`（过滤 `unrecognized_model` / `claude-code:` warning） |
| 权限 / 交互控制 | **无控制协议**。权限 = `--permission-mode auto` + `--allowedTools` 预授权（`session.py:423, 450`）；「变更前确认」靠提示词（`bridges.py:34-49`）；提问靠自建 MCP `ask_user`（`ask_mcp.py`，经 `--mcp-config`）；`settings.json permissions.allow` 预授权自带 MCP（`claude_default.py:79-83, 450-464`） |

### d) 会话存储与历史重建

| 功能 | 位置 | 建在什么之上 |
|---|---|---|
| 回放行解析 | `transcript.py:253-742` | jsonl 行字段：`uuid`（去重 295-299）、`isSynthetic/parent_tool_use_id`（301）、`isCompactSummary`（306-310 → renew 分割线）、`isMeta`（325/334/434）、`promptSource/origin.kind`（423-424）、`"Another Claude session sent a message"` + `<cross-session-message>`（348-371）、`<agent-message>` / `[Subagent hand-back]`（378-392, 456-471）、`tool_result`（472-500）、`[Image: source:]` 回显（523-527） |
| 导出 | `claude_sessions.py:74-144` | 同上，50MB/20 万行护栏 |
| 主投影冷建 | `v4rebuild.py:95-156` | 持久日志可重放多少（`untrusted` 80-92）；分界=日志里第一次 `turn_started` |
| 历史合成 | `v4rebuild.py:420-625` | 把回放行合成信封再喂同一个归约器；`rewound` 日志换代（113-119） |
| 回滚 | `routes.py:247-546, 766-832` | 三种锚点（回合数 / 时间戳 / 文本锚）**直接截断 jsonl 后替换文件**（549）；随后 `log.bump_epoch()`、`bump_generation` |
| 救援 | `routes.py:562-766` | 保留首尾回合、丢中部最大回合；按 `isCompactSummary` 边界估 token（594-598）；元数据行类型表 570-572 |
| 恢复孤儿会话 | `routes.py:2002-2160` | 扫 projects 目录找无注册的 jsonl，读其 `cwd` |
| ctx 读数 | `session.py:2900-2985` | jsonl 尾 1MB 倒扫 assistant 行 usage；`isCompactSummary` 归零；`timestamp` 对 `ctx_reset_at` |
| 窗口判定 | `session.py:2997-3045` | settings 窗口键 → `modelUsage.contextWindow` → `[1M]` 后缀 → 262144 |
| compact 边界 | `transcript.py:36`（文案）、`routes.py:594-598`、`session.py:2934-2938` | 同一标记 `"isCompactSummary":true` |
| journal / plan | `v4rebuild.py:95-123`、`eventlog/journal.py` | harness 自有（基座无关） |
| 子代理回放 | `transcript.py:791-993` | 三源候选（951-974）：同目录 jsonl / Temp tasks `.output` / `subagents/agent-*.jsonl`；`SubagentHandback` 的 input 当报告（880-888） |

### e) 多方案 / 模型 / 窗口 / 用量 / 重试代理

| 项 | 位置 | 内容 |
|---|---|---|
| 覆盖文件生成 | `launch_cfg.py:226-276` | 产出 Claude env：七档位键（`ANTHROPIC_MODEL` / `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU,FABLE,FLASH}_MODEL` / `CLAUDE_CODE_SUBAGENT_MODEL`，进 env 前剥后缀）、`ANTHROPIC_BASE_URL/AUTH_TOKEN/API_KEY`、窗口三键、`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`（90%）、`DISABLE_AUTO_COMPACT`（bili 链） |
| 档位键 / 窗口上限 | `model_table.py:27-48` | `CLI_WINDOW_MAX=1000000`；`WINDOW_1M`；`FALLBACK_WINDOW=262144`；`_SUFFIX_RE=[…]` |
| 压缩线 | `model_table.py:337, 363, 393` | `compact_line` / `compact_pct` / `warn_pct`（按 Claude Code 算压缩线的办法，注释 323） |
| 指纹热更 | `launch_cfg.py:279-283`；`session.py:2594-2617` | env 指纹变了就 kill+resume（`send_message` 988-1046） |
| 方案表存储 | `claude_default.py:769-870`（`STATE_DIR/claude_profiles.json`，每方案整份 settings 快照）；`_apply_profile_locked` 1208-1297 | 切方案唯一入口 |
| 重试代理路由 | `launch_cfg.py:288-308`（`resolve_route`）；`session.py:357-383`（`_launch_plan`）；`net/proxy_core.py:66-78, 755-817`（`/r/<标签>` 逐请求换上游）、`:354`（`x-anthropic-*` 头透传）、`:289-291`（路径里取模型名） | 协议是 Anthropic Messages |
| 供应商验证 | `ai_providers.py:51-125, 208-250, 274, 314-354, 379-417` | 只收 Anthropic 兼容端点；UA 伪装 `claude-cli/2.0.0 (external, cli)`（网关按 UA 白名单）；`/v1/messages` 最小请求 |
| 默认铺设 | `claude_default.py:73-113, 263-365` | settings 模板（`outputStyle/language/theme/autoCompactEnabled/permissions`）、statusline |
| 安装 | `claude_setup.py:378-460, 493-530, 577-613, 659-676`；`res/catalog.py:59-76, 213, 245`；`build.py:729-770, 1204-1219` | npm `@anthropic-ai/claude-code` 2.1.337、离线包、镜像 |
| 上下文窗口实报 | `session.py:2908-2913, 3031-3038`（`modelUsage[].contextWindow`）；`_ctx_window_hwm` 2487 | — |

### f) 技能 / MCP / Ask / 命令

| 模块 | 耦合 | 位置 |
|---|---|---|
| `skills_repo.py` | 轻 | 只有目标目录 `~/.claude/skills`（39、450、826）；skills.sh 适配、离线包、汉化缓存与基座无关 |
| `skills_routes.py` | 轻 | `/api/claude/version` 239-257 跑 `claude --version`（60s 缓存） |
| `claude_sessions.list_skills` | 强 | 150-172 扫三处 Claude 技能目录的 `SKILL.md` frontmatter |
| `mcp_server.py` | 无 | 标准 MCP stdio；被 Claude 以 `serial-console-pro` 登记（`claude_default.py:365-466`） |
| `ask_mcp.py` | 无 | 标准 MCP stdio；身份靠 env |
| `askmcp.py` | 轻 | 写 `mcpServers` JSON；配合 `--mcp-config` 与 `--allowedTools mcp__harness__*`（64-71） |
| `bridges.py` | 轻 | 引导词里写死工具全名（Claude 的 `mcp__<server>__<tool>` 命名）；confirm 文案列 `Edit/Write/MultiEdit/NotebookEdit/Bash/Read/Grep/Glob` |
| `proc_tree.py` | 轻 | 靠「MCP 进程是 CLI 的子进程」认会话 |
| `snip.py` / `snip_routes.py` | 无 | Electron 壳截图 |
| 内置技能 | 轻 | `skills/ai-browser/SKILL.md` 等随会话启动同步到用户技能目录（`doc/doc_tools.py:485`） |

### g) 子代理与团队

| 模块 | 消费 Claude 的什么 |
|---|---|
| `subagent_projection.py`（纯） | 主 jsonl 行：`Agent/Task` 派发（`input.description/subagent_type/run_in_background`）、`SendMessage` 续派；`tool_result` 的 ACK 文本 `agentId: xxx (internal ID…)` 与 `resumedAgentId`；task-notification XML（`<task-id>/<tool-use-id>/<status>/<summary>`）；`agent-<id>.meta.json`（`toolUseId`、`requestShape`） |
| `subagent_readmodel.py`（IO） | 按字节水位增量吸主 jsonl（102-114）；三源候选尾探 64KB（150-165）；meta 扫描（118-148）；`FRESH_WINDOW_MS` 代锚点对 `session._proc_started_ms` |
| `subagent_watch.py` | 1s 一轮扫新鲜子代理转写（mtime 120s 内）→ `v4hub.v4_sub_ingest` |
| `v4feed.feed_jsonl_line`（1624-1765） | 子代理 jsonl 行 → 子投影：`uuid` 去重、`timestamp`、`result`、`isApiErrorMessage`、`SubagentHandback` |
| `session.py` | `_emit_task_mirror` 1501-1660（system 帧字段）；`_tool_track` 759-803（`Bash.run_in_background`）；`_bg_tasks` / `turn_hold`（2068-2129：子代理在飞不许结束大回合）；`_check_peer_lines` 1857-1969 |
| `team/*`（service/mcp/roster/store/marks/graph/types） | **不消费**：任务板、编队、依赖图都是自有 HTTP + MCP，落 `STATE_DIR/team/`。`store.py:5` 的注释解释了原因：「会话日志是 Claude Code 的 jsonl，写不进去」 |
| `team/archetypes.py` | `disallowed_tools`（116）给 `--disallowedTools`，工具名是 Claude 的 |
| `team_routes.py` | `_start_member` 400-424：成员 = 另一个 `HarnessSession` + `--disallowedTools` + 身份提示；通知经 `queue_machine` 回负责人收件箱 |

### h) 版本 / 兼容性探测

| 项 | 位置 | 说明 |
|---|---|---|
| `version.py` | 全文 | **是 harness 自身版本**（git 提交号 aNNN / 打包盖章），不是 Claude 二进制版本；基座无关 |
| `claude --version` | `skills_routes.py:239-257`；`claude_setup.py:659-676`；`net/proxy.py:559, 619`；`res_install.py:505`；`build.py:145` | 顶栏悬浮版本、安装硬验证 |
| 包版本 | `claude_setup.py:117-127`（package.json） | 升级提示对比 |
| 可执行解析 | `claude_conn.py:59-126` | 五级回退 |
| 版本实测散注 | `claude_default.py:119`（2.1.239 statusline schema）、`launch_cfg.py:23`（2.1.323 起默认 1M）、`model_table.py:323`（2.1.325 压缩线）、`transcript.py:796, 953-954` / `subagent_watch.py:12`（2.1.267 Agent 工具）、`subagent_projection.py:17`（2.1.293 落盘形态） | 子代理三源、压缩线、窗口默认值都是按 CLI 版本实测出来的——**没有运行时探测，只有注释里的版本坐标** |

### i) AI 浏览器与 harness 的关系

**独立于基座。** `ai_browser.py`（1991）、`ai_browser_refs.py`（658）、`devtools_cdp.py`（665）三件对 Claude 零命中（`claude`/`.claude`/`--settings`/`jsonl` 全为 0）。它们依赖的是 Electron 壳的 9222 CDP（`electron/main.js:33`）与后端 `endpoint.json`，经 MCP `browser_*` 工具暴露给模型。仅有的间接耦合：
- `bridges.py:55-75` 的引导词告诉模型「工具前缀是 `mcp__serial-console-pro__browser_`」（命名约定属 Claude）；
- `proc_tree.py` 靠进程树把 MCP 调用归到会话（前提：MCP 进程是 CLI 的后代）；
- `ai_browser.py:140` 读 `DATA_DIR/claude_worker.json`（只是文件名）。

### j) 前端 `web/js/harness/**`（约 19,979 行）

**消费「后端投影后的统一格式」（基座无关，约 95%）**：
- 协议双端：`v4proto.js` 185（`v4proto.py` 的 JS 孪生，黄金夹具 `tests/v4_golden/golden.json`）、`v4store.js` 385（SSE 订阅、ack resume/snapshot、epoch）、`v4main.js` 381、`v4paint.js` 110；
- 行渲染：`flow/**` 6,400（回合头/正文/思考/工具行/子代理行/peer 行/marker）；`subpane.js` + `subpane/**` 775（子投影）；
- harness 自有事件的界面：`ask/**` 453（提问卡）、`composer/**` 944（队列）、`capsule/**` 163、`page/**` 348、`pop/**` 752；
- 任务板：`teampanel.js` 473、`teamdirect.js` 160、`teampane/**` 646、`teamroster.js`、`roster-model.js`；
- 会话/技能/浏览器：`sessions.js` 348、`skills.js` + `skills/**` 1,131、`ai-browser.js` 711、`snip.js`、`mcp-pop.js`。

**直接依赖 Claude 语义（浅层，可表驱动替换）**：

| 语义 | 位置 |
|---|---|
| 内置工具名表 | `base.js:43-54`（图标：`TodoWrite/TodoRead/AskUserQuestion/Bash/Read/Grep/Glob/Agent`）；`flow/toolmeta.js`（19 处 `input.file_path/command/pattern/...` 字段形态）；`flow/ledger.js`（`TodoWrite/Task/Agent/SendMessage`）；`flow/diff.js`（`Write/MultiEdit` 的 `old_string/new_string`）；`flow/cardrefs.js`（`Write/Edit/MultiEdit/NotebookEdit`）；`subpane.js`（7 处） |
| `mcp__<server>__<tool>` 命名 | `base.js:63-67, 178-179`（拆服务器名与工具名） |
| 子代理类型字段 | `base.js:78-92`（`subagent_type / agent_type`，数据来自 `/api/harness/agent_models` → `~/.claude/agents`） |
| 斜杠命令表 | `chatctl.js:191-220`（`/compact /rescue /rewind /mcp /exit /hooks /plugins /export`）；本地执行分支 256、367-380、426-449；`main.js:344-351`（菜单说明：「harness 跑的是 claude -p headless」） |
| ctx 用量来源标记 | `fx.js:133, 257`（`src==='jsonl'` 为权威真值）；字段来自 `/api/harness/ctx` 的 `usedSource`（`routes.py:924-967`，取值 `jsonl` / `lastResult` / `none`——语义本身来自后端的 jsonl 尾扫） |
| usage 字段名当内部形状 | `fx.js:203-231`（`renderCtxRing`：`usage.input_tokens/cache_read_input_tokens/cache_creation_input_tokens`、`modelUsage[].contextWindow`）；唯一调用方 `fx.js:364-367` 把 `/api/harness/ctx` 的返回重新包成这个形状 |
| 接口路径 | `/api/harness/{rewind,rescue,recoverable,recover,ctx,subagent_tail,subagent_resolve,agents,agent_models,mcp_list}`；`/api/claude/*`：`sys/settings.js`、`sys/api-connect.js`、`sys/profile-models.js`、`net/proxy-panel.js`、`init.js`（`/api/claude/version`）、`workerbase.js` |
| 改动类工具行号 | `v4feed.py:58`（`_EDIT_TOOLS = Edit/MultiEdit`）与前端 `flow/diff.js` 同口径 |
| 界面文案 | `main.js:90-124`、`shell.js:103-109`（「Claude 对话」标签页与顶栏按钮）、`base.js:2-5` |

---

## 4. harness 域之外的配套耦合

| 域 / 文件 | 行 | 耦合内容 |
|---|---|---|
| `net/proxy.py` | 1834 | `CLAUDE_DIR` 100；`BaseUrlManager` 133-208 读写 `~/.claude/settings*.json`；方案快照路径 308；`ensure_proxy_for_claude` 969；`route_entry` 1194；`set_route_resolver` 1133；`claude --version` 559/619 |
| `net/proxy_core.py` | 1505 | 本机重试代理：`/r/<标签>` 路由 66-78/755-817；`x-anthropic-*`/`anthropic-*` 头 354；`Accept-Encoding: identity`；从路径取模型名 289-291；用量统计按 route 分桶 474-525 |
| `lanzi/gateway.py` | 84 | `MODELS` 15-25：`ANTHROPIC_*_MODEL` → `Lanz-*` 映射 |
| `res/catalog.py` | 422 | 下载项 `claude` 59-76（`@anthropic-ai/claude-code-win32-x64` 2.1.337）；`AUTO_ORDER` 213、`OFFLINE_ORDER` 220；镜像 245。另有 `res/mirrors.py:234`、`res_install.py:505, 871-873`、`res_prepare.py:212` |
| `doc/doc_tools.py` | — | 485：内置技能同步目标 `~/.claude/skills` |
| `build.py` | — | 356、729-770（离线 claude-code 刷新）、839-851、1111、1204-1219（打包离线资源） |
| `main.py` / `worker_app.py` / `server.py` | — | `main.py:674-675`（启动自注册 MCP）；`worker_app.py:11, 118, 193, 382`（harness 蓝图、watcher 启动）；`server.py:414, 1184-1222`（`/api/claude/*` 中继） |
| `core/plugin.py`、`lanzi/api.py`、`lanzi/bot.py` | — | 环境变量名 `CLAUDE_INLINE / CLAUDE_OFFLOAD / CLAUDE_WORKER_PORT`：**只是名字**，功能与 CLI 无关 |
| `skills/` | — | 内置技能（ai-browser、docx、pdf…）按 Claude 技能格式写，随会话同步到用户技能目录 |
| 测试 | — | `tests/` 184 个文件中 35 个直接依赖 Claude 形态（jsonl 夹具、`--settings`、`_resolve_claude_exe`、`ANTHROPIC_*`）；`tests/js/flow-*.test.mjs` 约 20 个是行渲染契约（基座无关） |

---

## 5. 改造地图初判

### 5.1 四档归类（行数为粗估，大文件跨档时按段拆）

| 档位 | 模块 | 约行数 | 占 harness | 备注 |
|---|---|---|---|---|
| **可直接保留** | `v4proto.py`、`v4hub.py`、`v4rebuild.rebuild_main/journal_plan`（日志重放段）、`eventlog/*`、`team/*`（除 archetypes 的工具名）、`ask_mcp.py`、`mcp_server.py`、`mcp_routes.py`、`snip*`、`ai_browser*`、`devtools_cdp.py`、`lifecycle.py`、`meta.py`、`consts.py`、`version.py`、`v4feed` 的归约/订阅/快照段（约 1,400）、`session.py` 的队列账本/团队通知/ask/hold 段（约 1,000） | ≈ 13,800 | 47% | 前端对应：`v4*`、`flow/**`、`subpane*`、`ask`、`composer`、`team*`、`skills*`、`ai-browser` 约 19,000 行（95%） |
| **换协议翻译层即可** | `session.start/send/kill/revive/interrupt`（406-740、926-1162，约 700）、读线程事件层（2017-2240、2367-2465，约 450）、`_emit_task_mirror`（1501-1660）、`v4feed._reduce_cli/_stream_step`（1109-1234、1349-1368，约 250）、`askmcp.py`、`bridges.py`、`team/archetypes.py`、`proc_tree.py`、`plugin.py`、`skills_repo.py` 路径、`skills_routes.py` 版本路由、`team_routes._start_member` | ≈ 2,100 受影响 + 新增翻译层 400-600 | 7% | 翻译层 = 「ZCode 帧 → harness 信封（`cli_stream` / stream 帧 / `subagent_*` 镜像）」，`V4Feed` 之后一行不动；前端只需换表：`flow/toolmeta.js` 等的工具名与 `input` 字段表、`chatctl.js:191-220` 斜杠命令表、`base.js:63-67` MCP 命名、`fx.js:203-231` usage 字段名 |
| **需重写** | ① jsonl 家族：`transcript.py` 1,240、`claude_sessions.py` 196、`routes._rewind_*/rescue/recover/subagent_*` 约 1,300、`v4rebuild._Synth` 205、`v4feed.feed_jsonl_line` 140、`subagent_projection/readmodel/watch` 1,399、`session` 的 ctx/peer 段约 450；② 多方案家族：`launch_cfg.py` 324、`model_table.py` 441、`ai_providers.py` 672、`claude_default.py` 1,626、`claude_conn.py` 170、`models.py` 46；③ harness 外：`net/proxy.py` 的 settings 读写段、`net/proxy_core.py` 的 Anthropic 头/路径段、`res/catalog.py` 的 claude 项、`lanzi/gateway.py` | ≈ 8,300 | 29% | ① 换数据源（ZCode 会话查询/快照/回滚），② 换配置面（ZCode provider 配置文件） |
| **可废弃** | `claude_setup.py`（npm shim 那套，702）、`claude_default.STATUSLINE_SRC`（116-193）、`_trust_workspace`（140-170）、`_peer_reg_path/_cleanup_peer_reg`（2755-2806）、`_bg_alive_probe` 的 Temp 扫描（1689-1704）、`session.start` 里的 Claude 专有开关（`MAX_THINKING_TOKENS`、`CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP`、`--name`，约 80）、`models.py` | ≈ 1,300 | 4% | ZCode 无对应物或已有原生能力 |

四档合计与 29,144 的差额在 `routes.py` / `session.py` 的保留段里（路由壳、容量判定框架）。

### 5.2 路线 A：ZCode CLI 事件 → 现有 v4 投影管线之间做翻译层

后端仍「一进程一 NDJSON 流」，投影层几乎不动。按 ZCode 的两种进程面再分两档：

**A（`--prompt --output-format stream-json`）**
- 形态：`zcode --prompt <文本> --cwd <dir> --resume <sid> --mode yolo --output-format stream-json`。**一次调用一个进程、一个回合**（`06-sessions.md:13-16`）；结果行 `type:"result"`（`02-cli-reference.md:54`）。
- 与现状的差异：现在是 stdin 常开多回合 + `system/init` 计数判回合；A 下每回合都是新进程，`busy` 判定、`_adopt_turn`、闲置回收、hold（后台子代理在飞进程不退）都要重定；`--resume` 从「复活时才带」变成「每回合都带」。
- 要动的文件：`session.py`（start 406-549、send 926-1121、reader 2017-2240、init/adopt 2367-2391、kill/revive 564-740、interrupt 1141-1162）、新增翻译层、`v4feed.py`（1109-1234、1349-1368）、`askmcp.py`、`bridges.py`、`launch_cfg.py`/`model_table.py`/`ai_providers.py`（→ 配置文件）、`claude_conn.py`/`claude_setup.py`（→ zcode 可执行与安装）、`res/catalog.py`、第 5.1「需重写」全部。
- 风险：源码注释明写 stream-json 是「CLI 私有输出格式」（`apps/zcode-cli/packages/cli/src/headless-workflow.ts:58`），文档也说「具体字段可随构建变化」（`02-cli-reference.md:42`）；且 `--settings`、`--model`、`--allowed-tools`、`--permission-mode` 明确不支持（`02-cli-reference.md:38`）。

**A′（`zcode app-server --stdio`）——推荐**
- 形态：长驻子进程，stdin/stdout 是 ZCode Protocol NDJSON 帧（`apps/zcode-cli/packages/cli/src/main.ts:44`、`protocol-console.ts:6`）；通知集含 `session.created/resumed/updated`、`turn.started/steerQueued/completed/failed`、`message.upserted`、`part.started/delta/upserted`、`tool.updated`、`permission.requested/resolved`、`userInput.requested/resolved`、`checkpoint.created`、`rewind.triggered`（`packages/shared/src/zcode-protocol/index.ts:1548-1572`）；v4 主题帧经同一 stdout 管道的 notification 下发（`bootstrap/src/zcode-protocol/v4-bridge.ts:8-16`）。
- 与现状的对位：`turn.started/completed/failed` ↔ `system/init` + `result`；`part.delta` ↔ `stream_event.content_block_delta`；`tool.updated` ↔ `tool_use/tool_result`；`permission.requested` / `userInput.requested` ↔ 现在靠 MCP `ask_user` + 提示词凑出来的交互；`rewind.triggered` / `checkpoint.created` ↔ 现在直接改写 jsonl。**每一样都有原生通道**，harness 的信封类型本来就是「对照 ZCode SessionEventType」。
- 要动的文件：与 A 相同清单，差别在——
  - 翻译层更薄（协议有 zod schema，不是私有格式）；
  - ① jsonl 家族改调 ZCode 的会话查询/快照/回滚，而不是重写解析器（`subagent-session-query.ts` 正是 `subagent_projection.py` 自述的对位原件）；
  - 多方案改写 `~/.zcode/v2/provider_config.json`（`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 可指到每会话一份的临时文件，`03-config.md:14, 57`），模型切换不再是进程参数；
  - 重试代理可保留（`api.baseUrl` 指向代理入口即可），但供应商协议从「只收 Anthropic」扩到 `openai-chat-completions / openai-responses / anthropic-messages / google-*`（`03-config.md:55`）。

### 5.3 路线 B：前端投影层重写为直接消费 ZCode 事件 / 会话库

- 形态：`zcode serve`（`packages/zcode-server-cli/src/cli.ts:187`，HTTP + WebSocket）对外提供 v4 主题 `conversation/<id>`、`sessions-index/`（`packages/shared/src/zcode-protocol-v4/transport.ts:206-245`）；前端控制台的壳或前端直接做它的客户端，或引入 ZCode 的 `packages/client` / `packages/ui`。
- 要动的文件：后端 `session.py`、`v4feed.py`、`v4hub.py`、`v4rebuild.py`、`transcript.py`、`claude_sessions.py`、`subagent_*`、`routes.py` 的大部分**整体退役**（约 13,000 行）；`launch_cfg/model_table/ai_providers/claude_default` 退役，改由 ZCode 配置面承担；`team/*` + `team_routes.py` + `ask_mcp.py` + `mcp_server.py` 保留（自有 HTTP + MCP，与基座无关）。前端 `v4proto.js` / `v4store.js` / `v4main.js` / `v4paint.js`（约 1,060 行）换成 ZCode 客户端包；`flow/**` 6,400 行视 ZCode `toolCallRow` 等行 schema 的兼容度决定保留还是换 ZCode UI；harness 自有的行（提问卡、队列、团队卡、续命/压缩 marker、peer 通知）需经 ZCode 插件/扩展口（`packages/plugin-api`）注入成 v4 行，否则只能走旁路通道。
- 代价与收益：丢弃/重写量约 20,000 行以上，是 A′ 的 2-3 倍工期；换来的是不再维护一套投影移植件、子代理/回滚/恢复全部用 ZCode 原生实现。

### 5.4 推荐与顺序

推荐 **A′**，理由三条：保留量最大；最硬的 jsonl 耦合「由构造消失」（数据源换成 ZCode 自己的会话查询）；不押注私有输出格式。A 可作为 A′ 之前的打通验证（一周量级，只验「起进程、读帧、出第一行」）。B 建议作为 A′ 稳定后的二期选项，届时前端 `flow/**` 是否保留由 v4 行 schema 的兼容度实测决定。

落地顺序建议：① `claude_conn`/`claude_setup`/`res/catalog` 换可执行与安装（最小、独立）；② `launch_cfg`/`model_table`/`ai_providers` 换配置面（次独立，前端 `sys/settings.js` 等只换接口路径与字段）；③ `session.start/send/reader` + 翻译层（主战场）；④ jsonl 家族换数据源（回滚、救援、恢复、ctx、子代理三源）；⑤ 清理可废弃段与改名。

---

## 6. 最硬的五个耦合点

1. **`~/.claude/projects/*.jsonl` 是第二真源。** 历史重建（`transcript.transcript_for` → `v4rebuild._Synth`）、回滚（`/rewind` 直接截断文件，`routes.py:549`）、救援（`/rescue`）、容量读数（`_session_ctx_used`）、peer 回传扫描（`_check_peer_lines`）全建在 Claude 的行形态上（`uuid`、`isCompactSummary`、`isSidechain`、`isMeta`、`promptSource`、`origin.kind`、ISO 时间戳）。ZCode 是 SQLite 且声明表结构非稳定 API——**这一组没有翻译层可做**，只能换数据源；约 5,100 行。
2. **多方案的 `--settings` 覆盖文件。** `launch_env` 产出的是 Claude Code 的 env 键全集（七档位 `ANTHROPIC_*`、窗口三键、压缩百分比、子代理模型），模型名 `[1M]` 后缀、`CLI_WINDOW_MAX=1000000`、「CLI 从 2.1.323 起默认按 1M」都是 Claude Code 的语义。ZCode 不支持 `--settings`/`--model`，模型走 provider 配置文件；「会话的模型自带方案」这条铁律要换载体重做。
3. **子代理数据源全是刮盘。** `subagent_projection/readmodel/watch` + `transcript` 三源候选 + `v4feed.feed_jsonl_line` 靠扫 Claude 落盘的子代理转写（三处路径随 CLI 版本变：2.1.267 前后、`SendMessage` 续派形态）与主 jsonl 的 `Agent/Task/SendMessage` 调用、ACK 文本、task-notification XML。Claude 没给官方事件通道，工程靠版本实测拼出来；ZCode 有 `subagent-session-query.ts` 原件，应整体替换而不是适配。
4. **长驻进程形态。** `-p --input-format stream-json` stdin 常开多回合：回合起止靠 `system/init` 计数（2381-2383）与 assistant 帧补置（2064-2066）、中断 = kill、闲置回收 + `--resume` 复活、后台子代理在飞时进程不退 → `turn_hold`（2068-2129）。换基座后「回合是什么、忙怎么判、怎么停」全要重定；A′ 下 `turn.started/completed` 直给，反而更简单。
5. **权限与交互没有协议、靠参数和提示词凑。** `--permission-mode auto` + `--allowedTools mcp__harness__*` 预授权 + 提示词版「变更前确认」+ 自建 MCP `ask_user`。ZCode 不支持这两个参数（有 `--mode yolo|guarded|...`），且有原生 `permission.requested` / `userInput.requested`——现有做法可以简化，但 `ask_mcp` / `team/mcp` 的挂载与预授权要重接，`bridges.py` 里写死的工具全名要跟着换。

附带的次硬点：重试代理与密钥验证只认 Anthropic Messages（`x-anthropic-*` 头、`/v1/messages`、UA 伪装 `claude-cli/2.0.0`）——ZCode 支持四种 provider 协议后，代理要重审；`proc_tree.py` 靠「MCP 进程是 CLI 后代」认会话，进程树一变就失效。

---

## 7. 待 ZCode 侧核实（本报告只浅查了以下几处）

| 本报告引用的 ZCode 事实 | 出处 | 需确认 |
|---|---|---|
| `--prompt` 一次一进程；`--resume` 恢复 | `apps/zcode-cli/docs/usage/06-sessions.md:5-16` | app-server 下回合与会话的生命周期（创建/常驻/回收）怎么定 |
| 不支持 `--print/--model/--settings/--max-turns/--allowed-tools/--permission-mode` | `02-cli-reference.md:38` | MCP 工具的预授权/权限在 ZCode 里怎么做（`permission.requested` 的应答契约） |
| `app-server --stdio` stdout 是 ZCode Protocol NDJSON | `packages/cli/src/main.ts:44`、`protocol-console.ts:6` | 请求/响应/通知的完整方法表、版本协商、是否可多个宿主同时连同一会话库 |
| 通知集（turn.*/part.*/tool.updated/permission.*/userInput.*/rewind.triggered/checkpoint.created） | `packages/shared/src/zcode-protocol/index.ts:1548-1572` | 各通知的字段 schema、流式分片的粒度、usage 的口径（是否区分单次请求与回合累加） |
| v4 主题帧与旧事件同管道 | `bootstrap/src/zcode-protocol/v4-bridge.ts:8-16` | v4 行 schema 与本工程 `v4proto.ROW_KINDS` 的差异（`tool_call` 的 `input`/`output` 形态、`turn_header.origin` 词表） |
| 会话库 `~/.zcode/cli/db/db.sqlite`，表结构非稳定 API | `06-sessions.md:28` | 历史读取、回滚、导出、子代理查询各自走哪个协议方法；Windows 上路径与重定向变量 |
| 模型配置 `~/.zcode/v2/provider_config.json`，可用 `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 指定 | `03-config.md:8-14, 57` | 「每会话一份临时配置文件」是否被支持并发；模型窗口/压缩线在 ZCode 里怎么声明 |
| MCP 工具命名约定 | 未查到（本工程 `base.js:63` 注释引 `toolConfigs.ts formatToolName`） | 是否同为 `mcp__<server>__<tool>` |
| `stream-json` 是 CLI 私有格式 | `packages/cli/src/headless-workflow.ts:58` | — |
